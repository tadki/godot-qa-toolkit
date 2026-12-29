"""B06d-1 §SPEC-035（R-6/G-22）：CSV 收割防洗白接入账本闭环——replace 只认确认
跑完且日志已读的脚本、已报告收割的路径缺失具名报错、零读表腿不中止不替换只披露
（Q2 口径）。全部假 runner 注入，零真机零私引。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.measurement import ledger_gut_leg

from tests.support import ledger_seed as seed

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _csv_row(script_rel: str, table: str, row_key: str) -> dict:
    return {"script": script_rel, "table": table, "line": 2, "row_key": row_key}


class _FactsRunner:
    """按注入的 facts 返回（测写回路径的 CSV 防洗白契约）。"""

    def __init__(self, gut_facts: dict):
        self.gut_facts = gut_facts

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, **kw):
        return dict(self.gut_facts)

    def measure_gut_uninstrumented(self, *a, **kw):
        raise AssertionError("uninstrumented should not run here")

    def measure_gherkin(self, *a, **kw):
        return None


def _seeded_root(tmp_path, csv_rel="data/c1.csv"):
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\nr2,1\n", "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"prod.gd": [2]}),
    ])
    return proj, root


def _base_facts(root, log_path: str) -> dict:
    return {"probe_measured": True,
            "test_to_lines": {"res://tests/unit/test_a.gd::test_a": {"prod.gd": [2]},
                              "res://tests/unit/test_b.gd::test_a": {"prod.gd": [2]}},
            "script_to_lines": {}, "test_to_functions": {}, "script_to_functions": {},
            "verdicts": {"res://tests/unit/test_a.gd::test_a": {"verdict": "green"},
                         "res://tests/unit/test_b.gd::test_a": {"verdict": "green"}},
            "ran_idents": ["res://tests/unit/test_a.gd::test_a",
                           "res://tests/unit/test_b.gd::test_a"],
            "executed_scripts": ["res://tests/unit/test_a.gd",
                                 "res://tests/unit/test_b.gd"],
            "not_run": [], "timed_out": [],
            "leg_evidence": {"bundles": 1, "probes_fired": 4, "vacuous": False},
            "csv_log_paths": [log_path], "csv_completed_scripts": [],
            "csv_missing_paths": [], "durations": {}, "parallelism": 2}


def test_replace_only_confirmed_completed_scripts(tmp_path):
    csv_rel = "data/c1.csv"
    proj, root = _seeded_root(tmp_path)
    lcsv.merge_csv_reads(root, [
        _csv_row("tests/unit/test_a.gd", csv_rel, "old_a"),
        _csv_row("tests/unit/test_b.gd", csv_rel, "old_b")])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")

    log_p = tmp_path / "batch0.jsonl"
    log_p.write_text(json.dumps(_csv_row("tests/unit/test_a.gd", csv_rel, "new_a")) + "\n",
                     encoding="utf-8")
    facts = _base_facts(root, str(log_p))
    # 本轮确认跑完且日志已读的只有 test_a；test_b 虽 executed 但不在 completed（旧边保留）
    facts["csv_completed_scripts"] = ["res://tests/unit/test_a.gd"]
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=_FactsRunner(facts))
    assert out["fresh"] is True
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert bs["tests/unit/test_a.gd"][csv_rel]["row_keys"] == ["new_a"]
    # 未确认脚本旧读表边原样保留（绝不按 executed 全量洗白）
    assert bs["tests/unit/test_b.gd"][csv_rel]["row_keys"] == ["old_b"]


def test_reported_path_missing_before_harvest_named_error(tmp_path):
    proj, root = _seeded_root(tmp_path)
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    facts = _base_facts(root, str(tmp_path / "ghost.jsonl"))
    facts["csv_completed_scripts"] = ["res://tests/unit/test_a.gd"]
    with pytest.raises(MapContractError) as ei:
        lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                           runner=_FactsRunner(facts))
    assert "planned csv log missing" in str(ei.value)
    assert "ghost.jsonl" in str(ei.value)


def test_zero_read_leg_no_abort_no_replace_disclosed(tmp_path):
    """Q2 判别（真实组装路径）：一腿有日志、一腿跑完但没生成日志（零读表）——
    不中止、没日志腿的脚本不在 csv_completed 也不进 replace、缺失路径进 facts 披露。"""
    csv_rel = "data/c1.csv"
    proj, root = _seeded_root(tmp_path)
    lcsv.merge_csv_reads(root, [
        _csv_row("tests/unit/test_a.gd", csv_rel, "old_a"),
        _csv_row("tests/unit/test_b.gd", csv_rel, "old_b")])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")

    legs = []

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        legs.append({"units": [str(u) for u in units],
                     "planned": str((leg_env or {}).get("GQT_CSV_READ_LOG") or "")})
        if any(str(u).endswith("test_a.gd") for u in units):
            # test_a 腿读表 → 记录器建文件写行；test_b 腿零读表 → 记录器不建文件
            p = Path(legs[-1]["planned"])
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(
                _csv_row("tests/unit/test_a.gd", csv_rel, "new_a")) + "\n",
                encoding="utf-8")
        return RunResult(status="passed", rc=0, tail="",
                         stdout="".join(f"{u}\n- test_a\n[Passed]\n" for u in units),
                         tests_ran=len(units), pass_count=len(units), fail_count=0,
                         executed_scripts=[str(u) for u in units],
                         evidence={"executed": [str(u) for u in units],
                                   "pairs": [], "failing": []})

    facts = ledger_gut_leg.run_instrumented(
        root, ["prod.gd"],
        ["res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="u_q2",
        recipe={"recipe_hash": "u_q2_recipe"},
        env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "c.jsonl")},
        shard_width=2, num_batches=2,
        slot_executor=_exec, machine_snapshot=_ROOMY)
    # 真实链路贯通：facts 缺失披露含零读表腿的计划路径，且不中止
    import sys as _sys
    print("LEGS_DEBUG:", legs, file=_sys.stderr)
    import sys as _sys
    assert len(legs) == 2
    assert facts["csv_missing_paths"], "零读表腿计划路径必须进缺失披露"
    assert facts["csv_log_paths"] and all(
        Path(p) != Path(facts["csv_missing_paths"][0]) for p in facts["csv_log_paths"])
    assert facts["csv_completed_scripts"] == ["res://tests/unit/test_a.gd"]
    assert facts["csv_missing_paths"] == [
        next(l["planned"] for l in legs
             if any("test_b.gd" in str(u) for u in l["units"]))]

    # 闭环：零读表腿不中止、test_b 旧边保留（不进 replace）
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=_FactsRunner(facts))
    assert out["fresh"] is True
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert bs["tests/unit/test_a.gd"][csv_rel]["row_keys"] == ["new_a"]
    assert bs["tests/unit/test_b.gd"][csv_rel]["row_keys"] == ["old_b"]


def test_no_csv_collection_keeps_old_edges(tmp_path):
    csv_rel = "data/c1.csv"
    proj, root = _seeded_root(tmp_path)
    lcsv.merge_csv_reads(root, [_csv_row("tests/unit/test_a.gd", csv_rel, "old_a")])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    facts = _base_facts(root, "")
    facts["csv_log_paths"] = []
    facts["csv_completed_scripts"] = []
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             runner=_FactsRunner(facts))
    assert out["fresh"] is True
    bs = lcsv.load_csv_reads(root)["by_script"]
    # 无 CSV 采集时绝不拿空日志覆盖已有读表边（不洗白）
    assert bs.get("tests/unit/test_a.gd", {}).get(csv_rel, {}).get("row_keys") == ["old_a"]
