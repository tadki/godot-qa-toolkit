"""§SPEC-061：零读表心跳——确认跑完且日志带心跳的批次清旧边，无心跳保留（≤18 条）。

③④的判别测试走账本闭环真实组装路径，假执行器只模拟进程写了心跳或没写。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.measurement import ledger_gut_leg

from tests.support import ledger_seed as seed

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072,
          "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
          "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0, "cores": 64}
CSV_REL = "data/c1.csv"


def _seeded(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        CSV_REL: "k,v\nold,1\n", "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {CSV_REL.replace(".csv", ".csv"): [2]})])
    lcsv.merge_csv_reads(root, [
        {"script": "tests/unit/test_a.gd", "table": CSV_REL,
         "line": 2, "row_key": "old"}])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n")
    return proj, root


def _run_legs(root, tmp_path, *, write_hb: bool):
    logs = []

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        planned = str((leg_env or {}).get("GQT_CSV_READ_LOG") or "")
        logs.append(planned)
        if write_hb:
            Path(planned).parent.mkdir(parents=True, exist_ok=True)
            Path(planned).write_text(
                json.dumps({"heartbeat": "u_gh", "pid": 42}) + "\n",
                encoding="utf-8")
        return RunResult(status="passed", rc=0, tail="",
                         stdout="".join(f"{u}\n- test_a\n[Passed]\n" for u in units),
                         tests_ran=len(units), pass_count=len(units), fail_count=0,
                         executed_scripts=[str(u) for u in units],
                         evidence={"executed": [str(u) for u in units],
                                   "pairs": [], "failing": []})

    facts = ledger_gut_leg.run_instrumented(
        root, ["prod.gd"], ["res://tests/unit/test_a.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="u_hb",
        recipe={"recipe_hash": "u_hb_recipe"},
        env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "hb.jsonl")},
        shard_width=1, num_batches=1,
        slot_executor=_exec, machine_snapshot=_ROOMY)
    return facts, logs


def test_heartbeat_batch_clears_old_edges(tmp_path):
    """§SPEC-061③：确认跑完且日志带心跳的批次，旧读表边被清。"""
    proj, root = _seeded(tmp_path)
    facts, _ = _run_legs(root, tmp_path, write_hb=True)
    assert facts["csv_log_paths"], "心跳批有日志路径"
    assert facts["csv_completed_scripts"], "心跳批脚本进 completed"
    assert not facts["csv_missing_paths"], "有日志无缺失"
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=type("R", (), {"measure_gut_instrumented": lambda s, *a, **k: facts,
                                                    "measure_gherkin": lambda s, *a, **k: None,
                                                    "measure_gut_uninstrumented": lambda s, *a, **k: None})())
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert not bs.get("tests/unit/test_a.gd", {}).get(CSV_REL, {}).get("row_keys"), (
        "心跳 + 零读表 → 旧读表边被清")


def test_no_heartbeat_batch_keeps_old_edges(tmp_path):
    """§SPEC-061④：没有心跳的批次（无日志文件）旧读表边原样保留。"""
    proj, root = _seeded(tmp_path)
    facts, _ = _run_legs(root, tmp_path, write_hb=False)
    assert facts["csv_missing_paths"], "无日志 → 缺失披露"
    assert not facts["csv_completed_scripts"], "无日志 → 不进 completed"
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=type("R", (), {"measure_gut_instrumented": lambda s, *a, **k: facts,
                                                    "measure_gherkin": lambda s, *a, **k: None,
                                                    "measure_gut_uninstrumented": lambda s, *a, **k: None})())
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert bs["tests/unit/test_a.gd"][CSV_REL]["row_keys"] == ["old"], (
        "无心跳 → 旧读表边原样保留")
