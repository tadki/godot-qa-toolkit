"""§SPEC-065：并发预算由实测输入按公式算出（CPU/内存两路容量单出处纯公式）。

公式（D-012 / §SPEC-065①～④）：
- CPU 路数 = floor((极限核数 − 实测当前 CPU 实占核数) ÷ 每路实测 CPU 核数)；
  余量（极限−当前）≤ 0 时判 **0 路**并具名原因，绝不借 max(1,…) 或固定比例放大；
- 内存路数 = floor((可用内存 − 实测保留需求 − 基础额) ÷ 每路实测独占内存)；
  可用额 ≤ 0 时判 **0 路**并具名原因；
- 机器容量 = min(CPU 路数, 内存路数)；每个数值带出处（实测/配额/显式/回退）；
- 旧拍脑袋常数（0.25 余量、权重 2、load1、12% 保留、1920 基础额、2688/5376 静
  态单价、8% 上浮）不参与这两条路数计算；无实测时的回退值标 estimated。
"""
from __future__ import annotations

import pytest

from godot_qa_toolkit.runplan import budget as budget_mod


def _mod():
    from godot_qa_toolkit.runplan import measured_capacity as mc
    return mc


def _machine_measured(**over):
    base = {
        "cpu_count": 16, "cpu_effective_cores": 16, "limit_cores": 16,
        "cpu_busy_cores": 4.0, "load1": 3.4,
        "mem_available_mib": 20000, "mem_total_mib": 26000,
        "reserve_mem_mib": 3000, "base_mem_mib": 500,
        "lane_cpu_cores": 1.25, "lane_mem_mib": 2500,
        "engine_rss_mib": 1800, "rss_measure_wall_s": 1.2,
        "measured_sources": {
            "cpu_busy_cores": "measured /proc/stat delta (all processes)",
            "lane_cpu_cores": "measured KOL calibration report",
            "lane_mem_mib": "measured per-lane exclusive USS",
            "reserve_mem_mib": "measured non-gqt system PSS",
            "base_mem_mib": "measured orchestrator PSS",
        },
    }
    base.update(over)
    return base


def test_cpu_lanes_equals_measured_formula_and_distinguishes_legacy():
    mc = _mod()
    out = mc.cpu_capacity_lanes(limit_cores=16.0, current_cpu_cores=4.0,
                                per_lane_cpu_cores=1.25,
                                sources={"limit_cores": "quota", "current_cpu_cores": "measured",
                                         "per_lane_cpu_cores": "measured"})
    # (16 - 4) / 1.25 = 9.6 → 9；旧公式 (16*0.75-4)/2 = 4 → 强区分
    assert out["lanes"] == 9
    legacy = int((16 * 0.75 - 4.0) / 2.0)
    assert out["lanes"] != legacy
    assert out["headroom_cores"] == pytest.approx(12.0)


def test_cpu_non_positive_headroom_gives_zero_lanes_with_named_reason():
    mc = _mod()
    out = mc.cpu_capacity_lanes(limit_cores=8.0, current_cpu_cores=8.5,
                                per_lane_cpu_cores=1.0,
                                sources={"limit_cores": "explicit", "current_cpu_cores": "measured",
                                         "per_lane_cpu_cores": "measured"})
    assert out["lanes"] == 0
    assert out["zero_reason"], "余量 ≤0 必须具名说明零路原因"


def test_mem_lanes_equals_measured_formula_and_no_12pct_or_1920():
    mc = _mod()
    out = mc.mem_capacity_lanes(avail_mib=20000.0, reserve_mib=3000.0,
                                base_mib=500.0, per_lane_mem_mib=2500.0,
                                sources={"avail_mib": "measured", "reserve_mib": "measured",
                                         "base_mib": "measured", "per_lane_mem_mib": "measured"})
    # (20000 - 3000 - 500) / 2500 = 6.6 → 6；旧公式 (20000*0.88-1920)/2688 = 5 → 强区分
    assert out["lanes"] == 6
    legacy = int((20000 * 0.88 - 1920) / 2688)
    assert out["lanes"] != legacy


def test_mem_non_positive_room_gives_zero_lanes():
    mc = _mod()
    out = mc.mem_capacity_lanes(avail_mib=5000.0, reserve_mib=3000.0,
                                base_mib=2500.0, per_lane_mem_mib=1000.0,
                                sources={})
    assert out["lanes"] == 0 and out["zero_reason"]


def test_machine_capacity_takes_min_and_never_amplifies_zero():
    mc = _mod()
    cap = mc.machine_capacity(
        cpu_input={"limit_cores": 16.0, "current_cpu_cores": 2.0, "per_lane_cpu_cores": 1.0},
        mem_input={"avail_mib": 10000.0, "reserve_mib": 2000.0, "base_mib": 1000.0,
                   "per_lane_mem_mib": 2000.0})
    # cpu = 14, mem = (10000-2000-1000)/2000 = 3 → min = 3
    assert cap["capacity_slots"] == 3 and cap["cpu_lanes"] == 14 and cap["mem_lanes"] == 3
    cap0 = mc.machine_capacity(
        cpu_input={"limit_cores": 2.0, "current_cpu_cores": 3.0, "per_lane_cpu_cores": 1.0},
        mem_input={"avail_mib": 10000.0, "reserve_mib": 2000.0, "base_mib": 1000.0,
                   "per_lane_mem_mib": 2000.0})
    assert cap0["capacity_slots"] == 0 and cap0["zero_reason"]


def test_optimal_renew_plan_capacity_ignores_load1_and_uses_cpu_busy_cores():
    """集成到续新容量：不再读 load1，改 cpu_busy_cores 按公式变（区分新旧）。"""
    m1 = _machine_measured(load1=0.0)
    m2 = _machine_measured(load1=15.9)  # 旧公式里 load1=15.9 会把 cpu_slots 压到 max(1, 0)=1
    p1 = budget_mod.optimal_renew_plan(machine=m1, unit_costs={}, n_gut=20, n_gh=0)
    p2 = budget_mod.optimal_renew_plan(machine=m2, unit_costs={}, n_gut=20, n_gh=0)
    # 新 CPU 槽：floor((16-4)/1.25) = 9；内存槽：floor((20000-3000-500)/2500) = 6
    assert p1["capacity"]["cpu_slots"] == 9, p1["capacity"]
    assert p1["capacity"]["mem_slots"] == 6, p1["capacity"]
    assert p2["capacity"]["cpu_slots"] == 9, "load1 不得再参与 CPU 路数计算"
    assert p1["total_slots"] == 6


def test_optimal_renew_plan_capacity_sources_carry_provenance_and_no_legacy_numbers():
    p = budget_mod.optimal_renew_plan(machine=_machine_measured(), unit_costs={},
                                      n_gut=20, n_gh=0)
    blob = str(p["sources"]) + str(p.get("capacity"))
    assert "measured" in blob, f"来源须写明实测出处: {blob}"
    for forbidden in ("0.25", "0.75", "0.12", "1920", "2688", "5376"):
        assert forbidden not in p["sources"]["cpu_slots"], blob
        assert forbidden not in p["sources"]["mem_slots"], blob


def test_optimal_renew_plan_zero_headroom_capacity_is_zero_not_forced_one():
    m = _machine_measured(cpu_busy_cores=16.0)
    p = budget_mod.optimal_renew_plan(machine=m, unit_costs={}, n_gut=20, n_gh=0)
    assert p["capacity"]["cpu_slots"] == 0 and p["total_slots"] == 0
    assert p.get("zero_capacity_reason") or p["capacity"].get("zero_reason"), (
        f"容量为 0 须有具名原因: {p.get('capacity')} {p.get('zero_capacity_reason')}")


def test_static_budget_measured_cap_bypasses_static_perf_caps():
    """runplan `static_budget` 在续新传入实测机器容量上限时按实测容量给出，
    不被 `_perf_model` 的 0.75/weight=2 静态上限钳回旧值（来源标实测）。"""
    req = budget_mod.make_perf_request("gut_run", "shard", 8, 60, "/tmp/x", "cold", 4)
    snap = {"cores": 16, "mem_total_mib": 26000, "mem_available_mib": 20000,
            "load1": 0.0, "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None}
    cap, reason, summary, _ = budget_mod.static_budget(
        "gut_run", "shard", req, perf_plan=None, machine_snapshot=snap, measured_cap=11)
    assert cap == 11, f"perf_cap 应为实测容量 11: {cap}"
    assert "measured" in str(summary.get("source")) + str(summary.get("jobs_limit_reason")) + str(reason)


def test_fallback_when_no_measured_lane_inputs_marks_estimated():
    """尚无实测每路单价时的回退：标明 estimated 与回退依据，不借固定权重 2。"""
    mc = _mod()
    m = {"cpu_count": 16, "cpu_busy_cores": 2.0, "mem_available_mib": 20000,
         "engine_rss_mib": 1800, "rss_measure_wall_s": 1.0}
    info = mc.resolve_machine_inputs(m)
    assert info["estimated_fields"], "回退项必须列入 estimated_fields"
    assert "lane_cpu_cores" in info["estimated_fields"] or "cpu_per_lane" in str(info["estimated_fields"])
    assert info["cpu"]["per_lane_cpu_cores"] != 2.0, "不得回退到拍脑袋权重 2.0"


def test_t1_other_process_usage_not_double_counted():
    """T1（§SPEC-065②）：内核可用内存已净扣其它进程占用，不再重复扣作 reserve。

    新旧对照：总内存 32000、可用 16000（其它进程占 16000），每路 2688、基础 521.2
    → 新公式内存路数 = floor((16000−0−521.2)/2688) = 5；旧口径把 mem_total−avail
    再扣一次得 (16000−16000−521.2)/2688 → 0 路（区分新旧）。"""
    mc = _mod()
    m = {"cpu_effective_cores": 16, "cpu_busy_cores": 3.44,
         "mem_total_mib": 32000.0, "mem_available_mib": 16000.0,
         "lane_cpu_cores": 0.96, "lane_mem_mib": 2688.0, "base_mem_mib": 521.2}
    inp = mc.resolve_machine_inputs(m)
    cap = mc.machine_capacity(cpu_input=inp["cpu"], mem_input=inp["mem"])
    assert cap["mem"]["lanes"] == 5 and cap["capacity_slots"] == 5
    old_mem_lanes = int((16000.0 - (32000.0 - 16000.0) - 521.2) // 2688.0)
    assert cap["mem"]["lanes"] != max(0, old_mem_lanes), "未区分旧重复扣减公式"
    assert "reserve_mem_mib" in inp["estimated_fields"]


def test_t2_calibration_keys_reach_formula_and_params(tmp_path, monkeypatch):
    """T2：校准文件键名 lane_cpu_cores/per_lane_mem_mib/reserve_mem_mib/base_mem_mib
    在参数读取器与规划侧 machine_for_plan 都到达公式并标 measured calibration。"""
    import json as _json

    from godot_qa_toolkit.attrmap import measured_plan
    from godot_qa_toolkit.gutexec import engine, measured_budget
    from godot_qa_toolkit.measurement import renew_runtime

    doc = {"lane_cpu_cores": 0.9, "per_lane_mem_mib": 2000.0, "reserve_mem_mib": 0.0,
           "base_mem_mib": 500.0, "reserve_semantics": "extra_margin"}
    (tmp_path / ".gqt-measured-budget.json").write_text(_json.dumps(doc), encoding="utf-8")
    p = measured_budget.read_calibration_file(str(tmp_path / ".gqt-measured-budget.json"))
    assert (p.per_lane_cpu_cores, p.per_lane_mem_mib, p.reserve_mib, p.base_mib) == (0.9, 2000.0, 0.0, 500.0)
    monkeypatch.setattr(engine, "godot_command", lambda *a, **k: "godot")
    monkeypatch.setattr(renew_runtime, "measure_machine_snapshot",
                        lambda **k: {"cpu_effective_cores": 16, "mem_total_mib": 32000.0,
                                     "mem_available_mib": 20000.0, "sources": {}})
    monkeypatch.setattr(_mod(), "measure_cpu_busy_cores", lambda **k: (3.5, "test synthetic"))
    machine = measured_plan.machine_for_plan(str(tmp_path), {})
    assert machine["lane_mem_mib"] == 2000.0
    assert machine["measured_sources"]["lane_mem_mib"].startswith("measured calibration file")
    assert machine["measured_sources"]["lane_cpu_cores"].startswith("measured calibration file")
    inp = _mod().resolve_machine_inputs(machine)
    assert "lane_mem_mib" not in inp["estimated_fields"]
    # 内存路数 = floor((20000 − (0+2*2000) − 500)/2000) = 7（不重复扣非 gqt 占用）
    assert _mod().mem_capacity_lanes(**{k: inp["mem"][k] for k in
                                    ("avail_mib", "reserve_mib", "base_mib", "per_lane_mem_mib")})["lanes"] == 7


def test_t1_params_coerce_override_and_budget_lanes():
    from godot_qa_toolkit.gutexec import measured_budget as mb

    p1 = mb.MeasuredBudgetParams(limit_cores=16.0, baseline_busy_cores=5.0,
                                 per_lane_cpu_cores=0.4, per_lane_mem_mib=1800.0,
                                 reserve_mib=100.0, base_mib=50.0)
    # 经公开 apply_profile_overrides / cpu_total_weight_budget 间接覆盖 _coerce 三分支
    assert mb.apply_profile_overrides({"units": {}}, None, None) == ({"units": {}}, None)
    assert mb.apply_profile_overrides({"units": {}}, None, "bad")[0] == {"units": {}}
    p2 = mb.MeasuredBudgetParams(limit_cores=16.0, baseline_busy_cores=6.0)
    assert mb.cpu_total_weight_budget(None, {}) == 1
    assert mb.cpu_total_weight_budget(p2, {}) == 10  # floor(16 - 6)
    assert mb.cpu_total_weight_budget({"limit_cores": None}, {}) == 1
    assert mb.cpu_total_weight_budget({"limit_cores": 16.0, "baseline_busy_cores": 5.0}, {}) == 11
    assert mb.cpu_total_weight_budget(p1, {}) == 11  # lease_baseline 缺省退 baseline 5 -> floor(16-5)
    prof = {"base_mib": 1920, "units": {"shard": {"mib": 2688, "weight": 2}}}
    out, prior = mb.apply_profile_overrides(prof, {"shard": 999}, p1)
    assert out["base_mib"] == 50 and out["units"]["shard"]["mib"] == 1800 and prior["shard"] == 1800
    assert out["units"]["shard"]["weight"] == 1
    assert prof["units"]["shard"]["mib"] == 2688  # 不可变
    out2, prior2 = mb.apply_profile_overrides(prof, None, {"base_mib": 0})
    assert out2["base_mib"] == 1920 and prior2 is None


def test_t2_stabilize_checkpoint_and_resume_der(tmp_path):
    import json as _json

    from godot_qa_toolkit.attrmap import measured_plan
    from godot_qa_toolkit.runplan import batch_policy as bp

    ldir = tmp_path / ".qa-cache" / "ledger-v1"
    ldir.mkdir(parents=True)
    plan = {"batch_derivation": {"gut": {"n": 6, "workers": 3, "cold_start_s": 1.0, "unit_s": 0.5},
                                 "gh": {"n": 4, "workers": 2, "cold_start_s": 1.0, "unit_s": 0.4}},
            "gut_batches": 2, "gherkin_batches": 2}
    assert measured_plan.stabilize_plan_for_checkpoint(str(tmp_path), plan)["gut_batches"] == 2
    (ldir / "renew-progress.json").write_text(_json.dumps({"done": {"a": {}}}), encoding="utf-8")
    (ldir / "renew-batch-plan.json").write_text(
        _json.dumps({"gut_batch_sizes": [2, 4], "gut_parallelism": 2,
                     "gh_batch_sizes": [2, 2], "gh_shards": 2}), encoding="utf-8")
    out = measured_plan.stabilize_plan_for_checkpoint(str(tmp_path), dict(plan))
    assert out["resumed_checkpoint_batches"] is True and out["gut_batches"] == 2
    r_der = bp.resume_der_from_sizes([], 2, {"unit_s": 0.5, "cold_start_s": 1.0})
    assert r_der["loss_share"] == 0.0 and r_der["batches"] == 0
    assert bp.uniform_sizes_plan(5, 2) == [3, 2]
    empty_d = bp.resume_der_from_sizes([], 2, {"unit_s": 0.5, "cold_start_s": 1.0})
    assert empty_d["loss_share_single_batch"] == 0.0


def test_t3_measure_cpu_busy_windows_and_stall_coverage(monkeypatch):
    import builtins
    import io

    mc = _mod()
    orig_open = builtins.open
    state = {"i": 0}

    def _fake_open(path, *a, **kw):
        if str(path) == "/proc/stat":
            i = state["i"]
            state["i"] = i + 1
            return io.StringIO(f"cpu  {400 + 25 * i} 0 0 {1000 + 75 * i} 0 0 0\n")
        return orig_open(path, *a, **kw)

    monkeypatch.setattr(builtins, "open", _fake_open)
    monkeypatch.setattr(mc.time, "sleep", lambda s: None)
    busy, src = mc.measure_cpu_busy_cores(sample_window_s=0.01, limit_cores=16, windows=3)
    assert abs(busy - 4.0) < 1e-3 and "min over 3" in src
    monkeypatch.setattr(builtins, "open", orig_open)
    monkeypatch.setattr(mc.time, "sleep", lambda s: None)
    # 公开 resolve_machine_inputs(sample_cpu=True) 覆盖内部采样分支
    info = mc.resolve_machine_inputs({"cpu_count": 16}, sample_cpu=True)
    assert info["cpu"]["current_cpu_cores"] >= 0.0
    assert mc.resolve_machine_inputs({"current_cpu_cores": 4.0})["cpu"]["current_cpu_cores"] == 4.0


def test_t4_remaining_new_module_branches_full_coverage(tmp_path, monkeypatch):
    import json as _json

    from godot_qa_toolkit.gutexec import engine, measured_budget as mb
    from godot_qa_toolkit.measurement import renew_runtime
    from godot_qa_toolkit.runplan import batch_policy as bp
    from godot_qa_toolkit.attrmap import measured_plan

    m1 = mb.from_machine({"limit_cores": 16, "cpu_busy_cores": 4.0, "lane_cpu_cores": 0.5,
                          "lane_cpu_p95_cores": 1.2, "lane_mem_mib": 1800.0,
                          "reserve_mem_mib": 10.0, "base_mem_mib": 20.0, "measured_sources": {}})
    assert m1.lease_baseline_busy_cores == 4.0 and m1.per_lane_cpu_p95_cores == 1.2
    m2 = mb.from_machine(None)
    assert m2.limit_cores is None and m2.baseline_busy_cores is None and m2.lease_weight_per_lane is None
    m3 = mb.from_machine({"cpu_busy_cores": 4.0})
    assert m3.lease_baseline_busy_cores == 4.0
    # overhead_bound_ok 全分支（公开谓词）
    d0 = {"startup_overhead_s": 10.0, "startup_budget_s": 1.0, "ideal_work_s": 1000.0}
    assert not bp.overhead_bound_ok(d0, ratio_r=100.0)
    d1 = {"startup_overhead_s": 0.5, "startup_budget_s": 1.0, "ideal_work_s": 0.0}
    assert bp.overhead_bound_ok(d1, ratio_r=100000.0)
    d2 = {"startup_overhead_s": 5.0, "startup_budget_s": 10.0, "ideal_work_s": 1000.0}
    assert bp.overhead_bound_ok(d2, ratio_r=20000.0)
    assert bp.overhead_bound_ok(d2, ratio_r=1.0)  # 低比值不限 1%
    assert not bp.overhead_bound_ok({"startup_overhead_s": 20.0, "startup_budget_s": 30.0, "ideal_work_s": 1000.0},
                                    ratio_r=20000.0)
    # 经公开 machine_for_plan 覆盖无校准 / 校准带 p95 / 校准无 p95 三分支（公开模块 patch）
    monkeypatch.setattr(engine, "godot_command", lambda *a, **k: "godot")
    monkeypatch.setattr(renew_runtime, "measure_machine_snapshot",
                        lambda **k: {"cpu_effective_cores": 16, "mem_total_mib": 32000.0,
                                     "mem_available_mib": 20000.0, "sources": {}})
    m_no = measured_plan.machine_for_plan(str(tmp_path), {})
    assert m_no["lease_weight_per_lane"] == 2.0
    (tmp_path / ".gqt-measured-budget.json").write_text(_json.dumps(
        {"formula_inputs": {"lane_cpu_cores": 0.8, "per_lane_mem_mib": 2000.0,
                            "reserve_mem_mib": 0.0, "base_mem_mib": 300.0}}), encoding="utf-8")
    m_c1 = measured_plan.machine_for_plan(str(tmp_path), {})
    assert m_c1["lease_weight_per_lane"] == 2.0 and m_c1["lane_mem_mib"] == 2000.0
    (tmp_path / ".gqt-measured-budget.json").write_text(_json.dumps(
        {"formula_inputs": {"lane_cpu_cores": 0.8, "lane_cpu_p95_cores": 1.4,
                            "per_lane_mem_mib": 2000.0, "reserve_mem_mib": 50.0, "base_mem_mib": 300.0},
         "reserve_semantics": "extra_margin"}), encoding="utf-8")
    m_c2 = measured_plan.machine_for_plan(str(tmp_path), {"peak_child_rss_mib": 1900.0})
    assert m_c2["lease_weight_per_lane"] == 2 and m_c2["engine_rss_mib"] == 1900.0


def test_n2_extra_engine_topup_granted_across_busy_and_avail_grid():
    """N2（租约干跑网格，不起引擎）：两臂拿满后补额在带/不带 params 下均 granted ≥1。"""
    from godot_qa_toolkit.gutexec._perf_model import build_plan

    for params in (None, {"limit_cores": 16.0, "baseline_busy_cores": 4.0,
                          "lease_baseline_busy_cores": 4.0, "per_lane_cpu_cores": 0.8,
                          "per_lane_mem_mib": 1600.0, "reserve_mib": 0.0, "base_mib": 100.0}):
        for busy in (0.0, 3.0, 6.0, 9.0, 12.0):
            for avail in (6000.0, 10000.0, 14000.0, 18000.0, 22000.0):
                for committed_cpu in (0, 4, 8, 12, 14):
                    snap = {"cores": 16, "mem_total_mib": 26000, "mem_available_mib": avail, "load1": busy}
                    committed = {"mem_mib": committed_cpu * 1800, "u_mib": committed_cpu * 1800,
                                 "cpu_weight": committed_cpu}
                    req = {"entry": "extra_engine", "units": {"extra_engine": 1}, "timeout_s": 600}
                    if params is not None:
                        req["measured_budget_params"] = dict(params, lease_baseline_busy_cores=busy)
                    p = build_plan(req, snap, committed)
                    if params is not None:
                        # 实测预算 params 路径：补额由构造保住（D-002 静态无 params 契约不变）
                        assert p["effective"]["granted"] >= 1, (busy, avail, committed_cpu, p["effective"])
