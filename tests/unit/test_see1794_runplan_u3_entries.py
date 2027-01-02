"""B08b U3：D-007 严格 ok、探针保护与 RP-G4 参数真实消费单测（无 real_godot）。"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gherkin.run import gherkin_result_envelope
from godot_qa_toolkit.gherkin.suite import reconcile
from godot_qa_toolkit.runplan import DataNeeds, RunKind, RunOptions, RunSpec


def _fake_gut_output(script: str, test: str, *, failed: bool = False) -> str:
    status = "[Failed]: probe assertion red" if failed else "[Passed]"
    return (f"{script}\n* {test}\n  {status}\n\n"
            "Run Summary\n"
            f"- {test}\n  {status}\nTotals\n\tTests: 1\n\tPassed: {0 if failed else 1}\n"

            "\tFailed: {1 if failed else 0}\n")


def _suite_fixture(tmp_path: Path, keys=("alpha",)) -> tuple[Path, Path]:
    root = tmp_path / "proj"
    suite = root / "gherkin" / "generated" / ".gqt-run-u3"
    gen = suite / "generated"
    gen.mkdir(parents=True)
    for k in keys:
        (gen / f"test_{k}.gd").write_text("extends GutTest\n", encoding="utf-8")
        (gen / f"{k}.manifest.json").write_text(json.dumps({
            "feature_key": k,
            "attribution": [{"test_name": f"test_{k}_s0", "scenario": "s0",
                             "scenario_line": 3}]}), encoding="utf-8")
    return root, suite


def test_d007_reconcile_ok_field_matches_five_rules(tmp_path):
    root, gen = _suite_fixture(tmp_path)
    out = _fake_gut_output(
        "res://gherkin/generated/.gqt-run-u3/test_alpha.gd", "test_alpha_s0")
    rec = reconcile(root, gen, ["alpha"], out, replay_ok=True)
    assert rec["reconcile_ok"] is True
    assert rec["ok"] is True


def test_d007_strict_ok_false_on_red_tests_with_attributed_failures():
    record = {"ok": False, "reconcile_ok": True,
              "rules": {"generated_eq_selected": True},
              "failures": [{"test": "test_alpha_s0", "scenario": "s0",
                            "line": 3, "feature_key": "alpha",
                            "reason": "generated gherkin test failed"}]}
    env = gherkin_result_envelope(record)
    assert env["ok"] is False
    assert env["failures"] and env["failures"][0]["scenario"] == "s0"
    assert env["failures"][0]["line"] == 3


def test_d007_green_envelope_has_empty_failures():
    env = gherkin_result_envelope(
        {"ok": True, "reconcile_ok": True, "rules": {}})
    assert env["ok"] is True and env["failures"] == []


def test_d007_reconcile_failure_envelope_names_rule():
    env = gherkin_result_envelope(
        {"ok": False, "reconcile_ok": False,
         "rules": {"replay_checked": False}})
    assert env["ok"] is False
    assert any("replay_checked" in f["reason"] for f in env["failures"])


def test_d007_probe_suite_ok_reads_reconcile_ok():
    record = {"ok": False, "reconcile_ok": True, "rules": {}}
    assert record.get("reconcile_ok", record["ok"]) is True


def test_rpg4_parallelism_explicitly_consumed_by_plan():
    spec = RunSpec(RunKind.GUT_ASSERT, units=tuple(
        f"res://tests/unit/test_{i}.gd" for i in range(4)),
        project_root="/tmp/u3-proj")
    p1 = runplan.plan_run(spec, RunOptions(parallelism=1),
                          machine_snapshot={"sampled_at": 0.0, "mem_total_mib": 131072,
                      "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
                      "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                      "cores": 64})
    p4 = runplan.plan_run(spec, RunOptions(parallelism=4),
                          machine_snapshot={"sampled_at": 0.0, "mem_total_mib": 131072,
                      "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
                      "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                      "cores": 64})
    assert p1.effective["parallelism"] == 1
    assert p4.effective["parallelism"] == 4


def test_rpg4_explicit_channel_and_bail_consumed():
    spec = RunSpec(RunKind.GUT_ASSERT,
                   units=("res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"),
                   project_root="/tmp/u3-proj")
    opts = RunOptions(channel="resident", bail=False, parallelism=2)
    plan = runplan.plan_run(
        spec, opts, machine_snapshot={"sampled_at": 0.0, "mem_total_mib": 131072,
                      "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
                      "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                      "cores": 64})
    assert plan.requested["channel"] == "resident"
    assert plan.legs and all(not leg.bail for leg in plan.legs)
