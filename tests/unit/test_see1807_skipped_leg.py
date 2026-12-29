"""SEE-1807 B06d-1：非插桩腿 GUT 脚本级显式跳过与零执行证据区分单测（秒级、零引擎）。

真机根因（B06b）：KOL visual 脚本 headless 下被 GUT 显式跳过（``[Script skipped]``、
``rc=0``），逐脚本 fail-close 误判 ``not_run`` 中止闭环。批化改钉（B06d-1 Q1 语义）：
批次 RunResult 经 ``cold_batch_runner`` 注入缝驱动 runplan 冷通道，跳过豁免按脚本
自己的段落判定、不因同批其他脚本失败连坐——腿**正常收尾**（终态 status 且输出到达
Run Summary）时段内显式跳过标记 → 头记录照常刷新、不进 ``not_run``；零测试内容无
标记、腿超时、拉起失败、输出未收尾（截断）时仍必须 fail-loud。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.measurement import ledger_gut_leg

from tests.support import ledger_seed as seed

_VISUAL_OUT = (
    "Godot Engine v4.6.2\n\n---  GUT  ---\n"
    "res://tests/unit/test_visual.gd\n"
    "    - [Script skipped]:  Skipped: visual test requires display server\n"
    "[ERROR]:  Nothing was run.\n"
    "Run Summary (v4.6.2): \n\nTotals\n\n"
    "[INFO]:  Exiting with code 0\n"
)

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _batch_result(status: str, rc, stdout: str, executed: list,
                  *, csv_path: str | None = None) -> RunResult:
    if csv_path:
        p = Path(csv_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"identity": "x", "script": "s"}\n', encoding="utf-8")
    return RunResult(status=status, rc=rc, tail="", stdout=stdout,
                     tests_ran=None if status not in ("passed", "failed") else 1,
                     pass_count=None if status not in ("passed", "failed") else 1,
                     fail_count=0, executed_scripts=list(executed),
                     evidence={"executed": list(executed), "pairs": [], "failing": []})


def _uninst(units, runner, *, root="/nonexistent-proj", csv_log_path=None, mark=True):
    return ledger_gut_leg.run_uninstrumented(
        root, units, 60, csv_log_path=csv_log_path,
        gut_dirs=["res://tests/"], mark_current_test=mark,
        cold_batch_runner=runner, machine_snapshot=_ROOMY)


def test_explicit_script_skip_rc0_not_not_run_and_csv_bound(tmp_path):
    seen_reqs = []

    def _runner(req, scripts, pre_run_hook_res=None):
        seen_reqs.append(req)
        return _batch_result("passed", 0, _VISUAL_OUT,
                             list(req.script_batch or scripts),
                             csv_path=(req.env_extra or {}).get("GQT_CSV_READ_LOG", ""))
    out = _uninst(["res://tests/unit/test_visual.gd"], _runner,
                  root=str(tmp_path),
                  csv_log_path=str(tmp_path / "base.csv"), mark=True)
    assert out["not_run"] == [], out["not_run"]
    assert "res://tests/unit/test_visual.gd" in out["executed_scripts"]
    # P9：test_mark 钩子腿显式 mark_current_test=True；CSV 路径由执行计划按腿绑定
    assert seen_reqs[0].mark_current_test is True
    bound = (seen_reqs[0].env_extra or {}).get("GQT_CSV_READ_LOG", "")
    assert bound and bound != str(tmp_path / "base.csv"), bound
    assert out["csv_log_paths"] == [bound]


def test_skipped_marker_with_red_sibling_not_scapegoated(tmp_path):
    """Q1 判别：同批一红一跳过——跳过脚本按自己段落豁免（不连坐），红脚本照常判红。"""
    out_lines = (
        "res://tests/unit/test_red.gd\n* test_bad\n[Failed]\n"
        "res://tests/unit/test_visual.gd\n"
        "    - [Script skipped]:  Skipped: visual\n"
        "Run Summary (v4.6.2): \nTotals\n"
    )

    def _runner(req, scripts, pre_run_hook_res=None):
        res = _batch_result("failed", 1, out_lines,
                            list(req.script_batch or scripts))
        res.failing_pairs = [("res://tests/unit/test_red.gd", "test_bad")]
        return res
    out = _uninst(["res://tests/unit/test_red.gd", "res://tests/unit/test_visual.gd"],
                  _runner)
    nr = {x.get("script") for x in out["not_run"]}
    assert nr == set(), f"跳过脚本不得连坐进 not_run: {out['not_run']}"
    assert {"res://tests/unit/test_red.gd", "res://tests/unit/test_visual.gd"} <= set(out["executed_scripts"])
    assert out["verdicts"]["res://tests/unit/test_red.gd::test_bad"]["verdict"] == "red"


def test_markers_not_honored_when_leg_not_finished():
    """Q1/C4 判别：超时腿里已确认前缀的跳过脚本仍进 not_run（零执行证据）；
    输出未收尾（passed 无 Run Summary）的标记也不豁免。"""
    timeout_out = (
        "res://tests/unit/test_visual.gd\n"
        "    - [Script skipped]:  Skipped: visual\n"
        "res://tests/unit/test_slow.gd\n* test_bad\n[Failed]\n"
    )

    def _timeout_runner(req, scripts, pre_run_hook_res=None):
        return _batch_result("timeout", None, timeout_out,
                             list(req.script_batch or scripts))
    out_to = _uninst(["res://tests/unit/test_visual.gd",
                      "res://tests/unit/test_slow.gd"], _timeout_runner)
    shapes = {x["script"]: x["shape"] for x in out_to["not_run"]}
    # 已确认前缀的跳过脚本：标记因腿未收尾不豁免 → 零执行证据（判别点）
    assert shapes.get("res://tests/unit/test_visual.gd") == "zero_execution_evidence", \
        out_to["not_run"]
    assert shapes.get("res://tests/unit/test_slow.gd") == "timeout", out_to["not_run"]

    def _truncated_runner(req, scripts, pre_run_hook_res=None):
        # 输出没正常收尾（无 Run Summary）——状态 passed 也不豁免
        return _batch_result("passed", 0, marker_only_out(),
                             list(req.script_batch or scripts))
    out_tr = _uninst(["res://tests/unit/test_visual.gd"], _truncated_runner)
    assert {x["script"] for x in out_tr["not_run"]} == {"res://tests/unit/test_visual.gd"}, \
        out_tr["not_run"]


def marker_only_out():
    return ("res://tests/unit/test_visual.gd\n"
            "    - [Script skipped]:  Skipped: visual\n")


def test_zero_content_unmarked_still_fail_loud():
    unmarked = ("Godot Engine\nres://tests/unit/test_empty.gd\n"
                "[ERROR]:  Nothing was run.\nRun Summary\nTotals\n")

    def _runner(req, scripts, pre_run_hook_res=None):
        return _batch_result("passed", 0, unmarked,
                             list(req.script_batch or scripts))
    out = _uninst(["res://tests/unit/test_empty.gd"], _runner)
    nr = {x.get("script"): x.get("shape") for x in out["not_run"]}
    assert nr.get("res://tests/unit/test_empty.gd") == "zero_execution_evidence", out["not_run"]
    assert "res://tests/unit/test_empty.gd" not in out["executed_scripts"]


def test_timeout_confirms_only_completed_prefix():
    def _runner(req, scripts, pre_run_hook_res=None):
        units = [str(u) for u in (req.script_batch or scripts)]
        # a、b 已完整跑完（c 的头出现即确认 b），c 正在跑时腿超时——
        # runplan 只确认「下一个头出现之前」的脚本（保守确认前缀）。
        stdout = "".join(f"{u}\n* test_ok\n[Passed]\n" for u in units)
        return _batch_result("timeout", None, stdout, units)
    out = _uninst(["res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd",
                   "res://tests/unit/test_c.gd"], _runner)
    assert out["timed_out"] == ["res://tests/unit/test_c.gd"], out
    assert "res://tests/unit/test_c.gd" not in out["executed_scripts"]
    assert {"res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"} <= set(out["executed_scripts"])


def test_mixed_normal_and_skipped_scripts_share_executed_scripts():
    out_lines = ("res://tests/unit/test_visual.gd\n"
                 "    - [Script skipped]:  Skipped: visual\n"
                 "res://tests/unit/test_real.gd\n* test_a\n[Passed]\n"
                 "Run Summary\nTotals\n")

    def _runner(req, scripts, pre_run_hook_res=None):
        return _batch_result("passed", 0, out_lines,
                             list(req.script_batch or scripts))
    out = _uninst(["res://tests/unit/test_visual.gd", "res://tests/unit/test_real.gd"],
                  _runner)
    assert out["not_run"] == []
    assert set(out["executed_scripts"]) == {"res://tests/unit/test_visual.gd",
                                            "res://tests/unit/test_real.gd"}
    assert out["verdicts"]["res://tests/unit/test_real.gd::test_a"]["verdict"] == "green"


def test_skipped_script_head_record_refreshes_fresh_after_csv_change(monkeypatch, tmp_path):
    seed.install_fake_env(monkeypatch)
    csv_rel = "data/sk.csv"
    script_res = "res://tests/unit/test_visual.gd"
    script_rel = "tests/unit/test_visual.gd"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\nr1,1\n", "prod.gd": seed.node_src(),
        script_rel: seed.gut_src(["test_a"])})
    root = str(proj)
    old_rec = ls.make_record(root, lane="script", arm="gut_full", identity=script_res,
                             script=script_res, lines={}, csv_read_rels=[csv_rel])
    seed.seed_ledger(proj, [old_rec])
    lcsv.merge_csv_reads(root, [{"script": script_rel, "table": csv_rel, "line": 2, "row_key": "r1"}])
    (proj / csv_rel).write_text("k,v\nr1,99\n", encoding="utf-8")

    def _runner(req, scripts, pre_run_hook_res=None):
        return _batch_result("passed", 0, _VISUAL_OUT,
                             list(req.script_batch or scripts))
    facts = ledger_gut_leg.run_uninstrumented(
        root, [script_res], 60, gut_dirs=["res://tests/"], mark_current_test=True,
        cold_batch_runner=_runner, machine_snapshot=_ROOMY)
    assert facts["not_run"] == []

    lwb.ingest_probe_facts(root, {"gut": facts, "gherkin": None},
                           instrumented_rels=[], csv_replace_scripts=[script_rel])
    cr = lcsv.load_csv_reads(root)
    # 本轮未记录任何读表行 → 该重跑脚本的旧 CSV 读表项已清除，新记录 input_files 不含旧 CSV sha 失配
    assert script_rel not in (cr.get("by_script") or {})
    new_recs = ls.current_records(root)
    assert len(new_recs) == 1
    assert new_recs[0]["lane"] == "script"
    assert new_recs[0]["input_files"].get(csv_rel) != old_rec["input_files"].get(csv_rel) or csv_rel not in new_recs[0]["input_files"]
