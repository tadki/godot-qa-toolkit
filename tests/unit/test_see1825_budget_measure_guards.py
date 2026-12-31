"""§SPEC-069 测量脚本采样与统计自证判别测试（16 条 ≤18，零 skip，零子进程，零仓库文件读取）。

纯函数注入合成进程快照 dict / 合成 costs dict / 合成校准与报告 dict，覆盖：
① exe 身份分类（拒绝 cmdline 子串匹配，含 python3 -m godot_qa_toolkit.cli 反例、engine_orphan 单列）；
② channel/already_fresh 原样披露与 noop/空跑拒绝；
③ 本次执行批数差分与 renew-unit-costs 历史累计分列（含 noop+历史 costs 反例）；
④ 普通/变异分段独立统计、CPU/RSS/USS 全分位均值与样本数、公式输入只取普通负载引擎代表值；
⑤ smaps_rollup 读取失败跳过计 read_failures、不混 0.0；非编排器 Python 工人有效性逐项核验
   （含 PSS=0 却有非零 CPU 假工人反例）。
"""
from __future__ import annotations

import pytest

from tests.support.budget_measure_guards import (
    build_formula_inputs,
    calibration_source_report_path,
    check_calibration_traceability,
    check_worker_memory_both_views,
    classify_process,
    diff_batch_counts,
    gqt_cpu_cores_sum,
    is_godot_executable,
    is_python_process,
    memory_summary,
    merge_python_workers,
    metric_summary,
    normal_batch_checks,
    normal_execution_checks,
    percentile,
    process_tree_pids,
    segment_aggregate,
    aggregate_samples,
    split_python_workers_by_sample_count,
)

GODOT_EXE = "/home/jerry/gqt-probe-bin/Godot_v4.6.2-stable_linux.x86_64"
PY_EXE = "/usr/bin/python3.12"


def _snap(pid, exe, cmd, ppid=1, comm="", **mem):
    s = {"pid": pid, "ppid": ppid, "exe": exe, "cmd": cmd, "comm": comm or exe.rsplit("/", 1)[-1],
         "pss": 100.0, "uss": 90.0, "rss": 120.0, "vmhwm": 130.0, "read_failures": []}
    s.update(mem)
    return s


def _srow(kind, pid, cpu=1.0, rss=100.0, pss=80.0, uss=70.0, segment="normal", read_failures=None, is_python=True):
    return {"kind": kind, "pid": pid, "cpu": cpu, "rss": rss, "pss": pss, "uss": uss,
            "vmhwm": rss, "segment": segment, "is_python": is_python,
            "read_failures": list(read_failures or [])}


def _costs(gut_sizes, gh_sizes):
    return {
        "gut_size_sums": {str(k): [v * k, v] for k, v in gut_sizes.items()},
        "gh_size_sums": {str(k): [v * k, v] for k, v in gh_sizes.items()},
    }


def _metric(mean, p50, p95, peak, samples):
    return {"mean": mean, "p50": p50, "p95": p95, "peak": peak, "samples": samples}


def _worker_entry(pss_mean, uss_mean, samples):
    return {"pss_mib": _metric(pss_mean, pss_mean, pss_mean, pss_mean, samples),
            "uss_mib": _metric(uss_mean, uss_mean, uss_mean, uss_mean, samples),
            "cpu_cores": _metric(0.5, 0.5, 0.8, 0.8, samples), "samples": samples}


def test_classify_python_module_godot_cli_as_worker():
    # 反例一（本批铁证二）：变异主控 python3 -m godot_qa_toolkit.cli 命令行含 godot，必须是 Python worker
    cli = _snap(201, PY_EXE, "python3 -m godot_qa_toolkit.cli mutation --project-root /tmp/godot_x", ppid=100)
    assert is_python_process(cli) is True
    assert classify_process(cli, {100, 201}, 100) == "worker"
    for marker in ("godot_qa_toolkit", "godot-qa-toolkit", "/tmp/godot-project", "godot"):
        s = _snap(202, PY_EXE, f"/usr/bin/python3 {marker}/script.py --cwd godot", ppid=100)
        assert classify_process(s, {100, 202}, 100) == "worker"
    # 正例：Godot 二进制即使命令行无 godot 字样，按 exe 身份仍是引擎
    eng = _snap(203, GODOT_EXE, "/tmp/renamed --headless --path /tmp/p", ppid=100)
    assert classify_process(eng, {100, 203}, 100) == "engine"


def test_classify_by_exe_identity_and_tree_scoping():
    eng_tree = _snap(301, GODOT_EXE, f"{GODOT_EXE} --headless", ppid=300)
    eng_orphan = _snap(302, GODOT_EXE, f"{GODOT_EXE} --headless --path /tmp/other", ppid=999)
    non_godot_cmd = _snap(303, "/bin/bash", "/bin/bash /tmp/godot-helper.sh", ppid=300)
    orphan_py_godot_cmd = _snap(304, PY_EXE, "python3 /tmp/godot_runner.py", ppid=1)
    assert classify_process(eng_tree, {300, 301, 303}, 300) == "engine"
    assert classify_process(eng_orphan, {300, 301, 303}, 300) == "engine_orphan"
    assert classify_process(non_godot_cmd, {300, 301, 303}, 300) == "worker"
    assert classify_process(orphan_py_godot_cmd, {300, 301, 303}, 300) == "other"
    assert classify_process(_snap(300, PY_EXE, "python3 orchestrate.py"), set(), 300) == "self"
    # exe 不可读（进程退出/权限）且 cmd 含 godot：绝不因 cmd 子串判为引擎
    no_exe = _snap(305, "", "godot --headless", ppid=300, comm="")
    assert classify_process(no_exe, {300, 305}, 300) == "worker"
    # comm 兜底：comm 是 Godot 二进制截断名（15 字符）仍认引擎
    assert is_godot_executable("", comm="Godot_v4.6.2-st") is True
    assert is_godot_executable("/usr/bin/python3.11") is False
    tree = process_tree_pids(
        [{"pid": 300, "ppid": 1}, {"pid": 301, "ppid": 300}, {"pid": 302, "ppid": 301},
         {"pid": 399, "ppid": 999}], 300)
    assert tree == {301, 302}


def test_engine_pool_excludes_orphans_and_python_workers():
    rows = [
        _srow("engine", 11, cpu=1.0, rss=300.0, uss=280.0),
        _srow("engine", 12, cpu=1.0, rss=340.0, uss=320.0),
        _srow("engine_orphan", 77, cpu=5.0, rss=9000.0, uss=8000.0),
        _srow("worker", 88, cpu=2.0, rss=2500.0, uss=2200.0, is_python=True),
    ]
    agg = aggregate_samples(rows)
    assert agg["engine"]["rss_mib"]["mean"] == 320.0
    assert agg["engine"]["rss_mib"]["peak"] == 340.0
    assert agg["engine"]["uss_mib"]["mean"] == 300.0
    assert agg["engine"]["engine_process_count"] == 2
    # engine_orphan 单列报告，不混入 engine，也不并入 python_workers
    assert agg["engine_orphan"]["process_count"] == 1
    assert agg["engine_orphan"]["rss_mib"]["mean"] == 9000.0
    assert "77" not in agg["python_workers"]
    assert "88" in agg["python_workers"]


def test_gqt_cpu_cores_sum_excludes_orphan_and_other():
    rows = [
        {"kind": "self", "cpu": 0.5},
        {"kind": "engine", "cpu": 1.2},
        {"kind": "worker", "cpu": 0.8},
        {"kind": "engine_orphan", "cpu": 7.5},
        {"kind": "other", "cpu": 3.0},
    ]
    # 本任务 gqt 进程合计 = self+engine+worker = 2.5，孤儿 7.5 核不计入（否则会虚增 gqt_cpu_peak）
    assert round(gqt_cpu_cores_sum(rows), 3) == 2.5
    assert gqt_cpu_cores_sum([]) == 0.0


def test_engine_cpu_and_mem_stats_full_quantiles_and_counts():
    rows = [
        _srow("engine", 11, cpu=0.5, rss=200.0, uss=180.0),
        _srow("engine", 12, cpu=1.0, rss=300.0, uss=280.0),
        _srow("engine", 11, cpu=1.5, rss=400.0, uss=380.0),
        _srow("engine", 12, cpu=2.0, rss=500.0, uss=480.0),
        _srow("engine", 12, cpu=0.0, rss=500.0, uss=480.0),  # 空闲窗口不计入活跃 CPU 池
    ]
    eng = aggregate_samples(rows)["engine"]
    cpu = eng["per_lane_cpu_cores"]
    assert (cpu["mean"], cpu["p50"], cpu["p95"], cpu["peak"], cpu["samples"]) == (1.25, 1.0, 2.0, 2.0, 4)
    for field, exp in (("rss_mib", (380.0, 400.0, 500.0, 500.0, 5)),
                       ("uss_mib", (360.0, 380.0, 480.0, 480.0, 5))):
        st = eng[field]
        assert (st["mean"], st["p50"], st["p95"], st["peak"], st["samples"]) == exp
    assert eng["vmhwm_peak_mib"] == 500.0
    assert isinstance(eng["collection_method"], str) and "smaps_rollup" in eng["collection_method"]


def test_smaps_rollup_failure_skips_and_counts_read_failures():
    # 反例三（本批铁证三）：smaps_rollup 抛 OSError 时 pss/uss 为 None（非 0.0），不能进均值池
    rows = [
        _srow("worker", 41, cpu=0.8, pss=None, uss=None, read_failures=["smaps_rollup"]),
        _srow("worker", 42, cpu=0.9, pss=None, uss=None, read_failures=["smaps_rollup"]),
        _srow("worker", 43, cpu=0.7, pss=None, uss=None, read_failures=["smaps_rollup"]),
        _srow("worker", 44, cpu=0.5, pss=200.0, uss=150.0),
        _srow("worker", 44, cpu=0.5, pss=300.0, uss=250.0),
    ]
    agg = aggregate_samples(rows)
    bad = agg["python_workers"]
    # PID 41/42/43 内存样本为 0，统计字段为 None 而非 0.0 假样本
    for pid in ("41", "42", "43"):
        assert bad[pid]["pss_mib"]["samples"] == 0
        assert bad[pid]["pss_mib"]["mean"] is None
        assert bad[pid]["uss_mib"]["mean"] is None
    good = bad["44"]
    assert good["pss_mib"]["mean"] == 250.0 and good["uss_mib"]["mean"] == 200.0
    assert good["pss_mib"]["samples"] == 2 and good["uss_mib"]["samples"] == 2
    assert agg["read_failures"]["smaps_rollup"] == 3 and agg["read_failures"]["total"] >= 3
    # 反例扩展：即使调用方没填 read_failures 标签，None 值也不得入池且计入 read_failures
    s_none = memory_summary([{"pss": None}, {"pss": 120.0}, {"pss": 60.0}], "pss", "smaps_rollup")
    assert s_none["mean"] == 90.0 and s_none["samples"] == 2 and s_none["read_failures"] == 1


def test_worker_memory_both_views_rejects_zero_and_single_sample():
    fake = {
        "orchestrator": _worker_entry(394.0, 393.0, 10),
        "715571": _worker_entry(0.0, 0.0, 1),
        "744075": _worker_entry(0.0, 0.0, 1),
        "785300": _worker_entry(0.0, 0.0, 1),
    }
    res = check_worker_memory_both_views(fake)
    assert res["ok"] is False  # 旧实现 bool(dict) 会对上例判 True
    assert res["failures"]
    # 只有编排器（无真实非编排器 Python 工人）也不能过
    only_orch = check_worker_memory_both_views({"orchestrator": _worker_entry(394.0, 393.0, 10)})
    assert only_orch["ok"] is False
    # 非编排器样本数 =1（瞬时进程读数不足）也不满足 >1
    one_sample = check_worker_memory_both_views(
        {"orchestrator": _worker_entry(394.0, 393.0, 10), "50": _worker_entry(300.0, 250.0, 1)})
    assert one_sample["ok"] is False
    # 正例：编排器 + 非编排器工人各 >1 个有效非零 PSS/USS 样本
    good = check_worker_memory_both_views(
        {"orchestrator": _worker_entry(394.0, 393.0, 10), "50": _worker_entry(300.0, 250.0, 4)})
    assert good["ok"] is True and good["failures"] == []


def test_segment_aggregate_isolates_normal_and_mutation_pools():
    # 普通负载引擎样本与 99% 时长的变异负载样本混在一个大列表里时，必须按 segment 分段互不污染
    normal = [_srow("engine", 11, cpu=1.2, rss=300.0, uss=290.0, segment="normal"),
              _srow("engine", 12, cpu=0.8, rss=320.0, uss=310.0, segment="normal"),
              _srow("self", 1, cpu=0.3, pss=400.0, uss=390.0, segment="normal")]
    mutation = [_srow("engine", 51 + i, cpu=0.1, rss=2000.0, uss=1900.0, segment="mutation")
                for i in range(30)]
    seg = segment_aggregate(normal + mutation)
    assert seg["normal"]["engine"]["cpu_samples_active_windows"] == 2
    assert seg["normal"]["engine"]["per_lane_cpu_cores"]["mean"] == 1.0
    assert seg["normal"]["engine"]["uss_mib"]["mean"] == 300.0
    assert seg["normal"]["engine"]["engine_process_count"] == 2
    assert seg["mutation"]["engine"]["cpu_samples_active_windows"] == 30
    assert seg["mutation"]["engine"]["uss_mib"]["mean"] == 1900.0
    # 反例：把全池合并求均值会得到严重稀释的 CPU（远小于 1.0），分段后 normal 池必须保持 1.0
    merged = aggregate_samples(normal + mutation)["engine"]["per_lane_cpu_cores"]["mean"]
    assert merged < seg["normal"]["engine"]["per_lane_cpu_cores"]["mean"]


def test_merge_python_workers_across_segments():
    g1 = [_srow("self", 1, pss=400.0, uss=390.0), _srow("worker", 61, pss=200.0, uss=150.0, segment="normal")]
    g2 = [_srow("worker", 62, pss=500.0, uss=450.0, segment="mutation"),
          _srow("worker", 62, pss=600.0, uss=550.0, segment="mutation")]
    merged = merge_python_workers([g1, g2])
    assert set(merged) == {"orchestrator", "61", "62"}
    assert merged["62"]["pss_mib"]["mean"] == 550.0 and merged["62"]["samples"] == 2
    assert merge_python_workers([[], []]) == {}


def test_batch_diff_separates_this_run_from_historical_costs():
    # 反例一（本批铁证一）：noop 空跑时 after 与 before 完全一致，历史累计仍是 27/6，本次必须是 0/0
    before = _costs({10: 18, 5: 9}, {2: 6})
    noop_diff = diff_batch_counts(before, dict(before))
    assert noop_diff["gut_batches_this_run"] == 0 and noop_diff["gherkin_batches_this_run"] == 0
    assert noop_diff["gut_batches_history_cum_before"] == 27
    assert noop_diff["gut_batches_history_cum_after"] == 27
    assert noop_diff["gherkin_batches_history_cum_after"] == 6
    assert normal_batch_checks(noop_diff) == {
        "normal_gut_batches_ge3": False, "normal_gherkin_batches_ge3": False}
    # 正例：本次真实执行 5 批 GUT、4 批 Gherkin，累计同步增加
    after = _costs({10: 18, 5: 14}, {2: 10})
    diff = diff_batch_counts(before, after)
    assert diff["gut_batches_this_run"] == 5 and diff["gherkin_batches_this_run"] == 4
    assert diff["gut_batches_history_cum_before"] == 27 and diff["gut_batches_history_cum_after"] == 32
    assert diff["gherkin_batches_history_cum_after"] == 10
    assert normal_batch_checks(diff) == {
        "normal_gut_batches_ge3": True, "normal_gherkin_batches_ge3": True}
    # 账本缺失/空 JSON 首次建账：历史累计为 0，本次按差分计
    fresh_diff = diff_batch_counts({}, after)
    assert fresh_diff["gut_batches_this_run"] == 32 and fresh_diff["gut_batches_history_cum_before"] == 0


def test_normal_batch_checks_ignore_historical_fields():
    zero, hist = 0, 99
    fake_counts = {
        "gut_batches_this_run": zero, "gherkin_batches_this_run": zero,
        "gut_batches_history_cum_before": hist, "gut_batches_history_cum_after": hist,
        "gherkin_batches_history_cum_before": hist, "gherkin_batches_history_cum_after": hist,
    }
    # 自检只读本次字段：即使历史累计字段被改大也绝不判绿
    assert normal_batch_checks(fake_counts) == {
        "normal_gut_batches_ge3": False, "normal_gherkin_batches_ge3": False}
    assert normal_batch_checks({}) == {
        "normal_gut_batches_ge3": False, "normal_gherkin_batches_ge3": False}


def test_normal_execution_checks_reject_noop_and_already_fresh():
    # 反例：ledger_cycle.py:768 noop 短路返回结构
    noop_out = {"fresh": True, "already_fresh": True,
                "executor": {"channel": "noop"},
                "parallelism": {"shard_width": 6, "shard_width_source": "default: 6"}}
    n = normal_execution_checks(noop_out)
    assert n["channel"] == "noop" and n["already_fresh"] is True  # 原样披露
    assert n["normal_channel_not_noop"] is False and n["normal_not_already_fresh"] is False
    # 增量通道但 already_fresh=True 同样拒绝
    inc_af = normal_execution_checks({"fresh": True, "already_fresh": True, "executor": {"channel": "incremental"}})
    assert inc_af["normal_channel_not_noop"] is True and inc_af["normal_not_already_fresh"] is False
    # 缺 channel 不静默放行
    missing_ch = normal_execution_checks({"fresh": True, "already_fresh": False})
    assert missing_ch["normal_channel_not_noop"] is False
    # 正例：真实全量建账 / 增量续新
    real = normal_execution_checks({"fresh": True, "already_fresh": False, "executor": {"channel": "full_measurement"}})
    assert real["channel"] == "full_measurement"
    assert real["normal_channel_not_noop"] is True and real["normal_not_already_fresh"] is True


def test_build_formula_inputs_from_normal_engine_only():
    # 正例：per_lane_mem_mib 取普通测试引擎独占内存 USS 的稳健分位（p95），不拿单次全池最大值 4000 冒充
    uss_vals = [float(300 + 10 * i) for i in range(10)] + [float(320 + 10 * i) for i in range(9)] + [4000.0]
    rows = [_srow("engine", 100 + i, cpu=1.0 + 0.1 * i, uss=v, rss=v + 30.0) for i, v in enumerate(uss_vals)]
    rows.append(_srow("self", 1, pss=420.0, uss=400.0))
    nstats = aggregate_samples(rows)
    built = build_formula_inputs(nstats, non_gqt_pss_mean=1500.0, limit_source="sched_getaffinity")
    inputs, prov = built["inputs"], built["provenance"]
    uss_p95 = nstats["engine"]["uss_mib"]["p95"]
    assert inputs["per_lane_mem_mib"] == uss_p95
    assert inputs["per_lane_mem_mib"] < 4000.0
    assert inputs["lane_cpu_cores"] == nstats["engine"]["per_lane_cpu_cores"]["p50"]
    assert inputs["lane_cpu_p95_cores"] == nstats["engine"]["per_lane_cpu_cores"]["p95"]
    assert inputs["base_mem_mib"] == 420.0 and inputs["reserve_mem_mib"] == 0.0
    assert "p95" in prov["per_lane_mem_mib"] and str(nstats["engine"]["uss_mib"]["samples"]) in prov["per_lane_mem_mib"]
    # 反例：普通负载没有有效引擎 USS 样本时，绝不回退用变异负载池或 0.0，必须显式拒绝
    empty_eng = aggregate_samples([_srow("self", 1, pss=400.0)])
    with pytest.raises(ValueError):
        build_formula_inputs(empty_eng, non_gqt_pss_mean=100.0, limit_source="x")


def test_percentile_and_metric_summary_edge_cases():
    assert percentile([], 0.5) is None
    assert percentile([5.0], 0.95) == 5.0
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 0.5) == 3.0
    empty = metric_summary([])
    assert empty["samples"] == 0 and empty["mean"] is None and empty["peak"] is None
    # 内存无有效样本时统计量必须为 None 而非 0.0
    m = memory_summary([{"pss": 0.0}, {"pss": -1.0}], "pss", "smaps_rollup")
    assert m["samples"] == 0 and m["mean"] is None


def test_short_lived_python_workers_disclosed_not_used_for_check():
    pw = {"orchestrator": _worker_entry(394.0, 393.0, 20),
          "600": _worker_entry(250.0, 220.0, 1),
          "700": _worker_entry(500.0, 480.0, 12)}
    kept, short_lived = split_python_workers_by_sample_count(pw, min_samples=2)
    assert set(kept) == {"orchestrator", "700"}
    assert set(short_lived) == {"600"}  # 瞬时工人如实单列披露而非混入通过自检名单
    assert check_worker_memory_both_views(kept)["ok"] is True
    assert check_worker_memory_both_views(pw)["ok"] is False


def test_calibration_traceability_and_measured_at_match():
    calib = {
        "lane_cpu_cores": 1.05, "per_lane_mem_mib": 390.0, "reserve_mem_mib": 0.0,
        "base_mem_mib": 420.0, "reserve_semantics": "extra_margin",
        "measured_at": 1798716604.5,
        "source": "see1825_budget_measure report /tmp/evidence/spec066_report.json",
    }
    src_report = {
        "script": "see1825_budget_measure", "calibration_measured_at": 1798716604.5,
        "formula_inputs": {"lane_cpu_cores": 1.05, "per_lane_mem_mib": 390.0,
                           "reserve_mem_mib": 0.0, "base_mem_mib": 420.0},
    }
    assert calibration_source_report_path(calib) == "/tmp/evidence/spec066_report.json"
    ok = check_calibration_traceability(calib, src_report)
    assert ok["ok"] is True and ok["failures"] == []
    # 反例：来源报告不存在（None）
    assert check_calibration_traceability(calib, None)["ok"] is False
    # 反例：measured_at 与报告不对应
    bad_ts = dict(src_report, calibration_measured_at=1798716600.0)
    assert check_calibration_traceability(calib, bad_ts)["ok"] is False
    # 反例：校准数值与来源报告 formula_inputs 不一致
    bad_val = dict(src_report, formula_inputs=dict(src_report["formula_inputs"], per_lane_mem_mib=99.0))
    assert check_calibration_traceability(calib, bad_val)["ok"] is False
    # 反例：校准自身缺 measured_at 或 source 非本脚本产物
    assert check_calibration_traceability(dict(calib, measured_at=None), src_report)["ok"] is False
    assert check_calibration_traceability(dict(calib, source="other script"), src_report)["ok"] is False
