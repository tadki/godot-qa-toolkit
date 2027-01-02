"""B08b U3：D-007 严格 ok、探针保护与 RP-G4 参数真实消费单测（无 real_godot）。"""

from __future__ import annotations

import hashlib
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
    gut = root / "addons" / "gut"
    gut.mkdir(parents=True)
    (gut / "gut_cmdln.gd").write_text("extends SceneTree\n", encoding="utf-8")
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


def test_d007_strict_ok_false_on_red_tests_with_attributed_failures(
        tmp_path, monkeypatch):
    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.gherkin import suite as suite_mod

    root, sd = _suite_fixture(tmp_path)
    monkeypatch.setattr(suite_mod, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(suite_mod, "run_validator_preflight",
                        lambda *a, **k: None)
    seen = []

    def _fake_execute(request, options=None, **kw):
        seen.append((request.kind, options))
        out = _fake_gut_output(
            "res://gherkin/generated/.gqt-run-u3/generated/test_alpha.gd",
            "test_alpha_s0", failed=True)
        return runplan.RunObservation(leg_reports=[
            {"stdout": out, "stderr": "", "rc": 1, "status": "failed"}])

    monkeypatch.setattr(runplan, "execute_run", _fake_execute)
    record = suite_mod.run_suite_dir(root, sd)
    assert seen and seen[0][0] == runplan.RunKind.GHERKIN_ASSERT
    assert record["reconcile_ok"] is True
    assert record["tests_green"] is False
    assert record["ok"] is False
    assert record["cleanup"] == "kept-on-failure"
    env = gherkin_result_envelope(record)
    assert env["ok"] is False
    assert env["failures"] and env["failures"][0]["scenario"] == "s0"
    assert env["failures"][0]["line"] == 3
    assert env["failures"][0]["feature_key"] == "alpha"
    # rc=1 但无失败对 → 无证据失败反证
    monkeypatch.setattr(runplan, "execute_run",
                        lambda *a, **k: runplan.RunObservation(leg_reports=[
                            {"stdout": "Run Summary\n", "stderr": "",
                             "rc": 1, "status": "failed"}]))
    no_pair = suite_mod.run_suite_dir(root, sd)
    assert no_pair["tests_green"] is False and no_pair["ok"] is False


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


def test_d007_probe_suite_ok_reads_reconcile_ok(monkeypatch):
    from godot_qa_toolkit.gherkin import suite as suite_mod
    from tests.support import ledger_seed as seed

    seed.install_no_map_perf_wrap(monkeypatch)
    seen = []

    def _fake_suite_dir(*a, **k):
        seen.append(len(seen))
        return {"ok": False,
                "reconcile_ok": len(seen) == 1,
                "rules": {"replay_checked": len(seen) == 1}}

    monkeypatch.setattr(suite_mod, "compile_keys_auto_suite",
                        lambda *a, **k: {"suite_dir": "/tmp/u3-probe-suite"})
    monkeypatch.setattr(suite_mod, "run_suite_dir", _fake_suite_dir)
    out1 = suite_mod.run_gherkin_probe("/tmp/u3-probe", ["alpha"])
    assert out1["suite_ok"] is True
    out2 = suite_mod.run_gherkin_probe("/tmp/u3-probe", ["alpha"])
    assert out2["suite_ok"] is False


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


def test_u3_four_entries_call_runplan_execute_run():
    import ast
    import inspect

    from godot_qa_toolkit import gutrun
    from godot_qa_toolkit.gherkin import suite as g_suite
    from godot_qa_toolkit.measurement import (
        arms_exec, baseline, diagnose, runplan_gut)

    for mod in (gutrun, g_suite, runplan_gut):
        tree = ast.parse(inspect.getsource(mod))
        calls = [ast.unparse(n.func) for n in ast.walk(tree)
                 if isinstance(n, ast.Call)]
        assert "runplan.execute_run" in calls, mod.__name__
    for mod in (arms_exec, baseline, diagnose):
        assert "run_gut_via_runplan" in inspect.getsource(mod), mod.__name__


def test_u3_runplan_adapter_seam_executes_injected_runner():
    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.measurement import runplan_gut

    seen = []

    def _fake_runner(project_root, args, timeout_s, **kw):
        seen.append((project_root, list(args), timeout_s, kw))
        return (type("Completed", (), {
            "stdout": "Run Summary\n", "stderr": "", "returncode": 0})(), {})

    r, w = runplan_gut.run_gut_via_runplan(
        "/tmp/u3-proj", ["-gdir=res://tests/"], 30, _fake_runner)
    assert seen and seen[0][2] == 30
    assert r.returncode == 0 and isinstance(w, dict)


def test_u3_diagnose_never_mutates_real_root(tmp_path):
    from godot_qa_toolkit.measurement import diagnose

    from godot_qa_toolkit.measurement import recipe
    from tests.support import ledger_seed as seed

    root = seed.make_project(tmp_path, "proj", features=("demo",))
    (root / "addons/gqt_gherkin/harness.gd").write_text(
        "extends RefCounted\n", encoding="utf-8")
    (root / "addons/gqt_gherkin/schema.json").write_text(
        '{"schema_version": 1}\n', encoding="utf-8")
    (root / "addons/gqt_gherkin/validator.gd").write_text(
        "extends SceneTree\n", encoding="utf-8")
    valid_recipe, err = recipe.build_recipe(str(root))
    assert err is None, err
    pg = root / "project.godot"
    before = hashlib.sha256(pg.read_bytes()).hexdigest()
    report = diagnose.run_measurement_diagnose(
        root, [], valid_recipe, [], timeout_s=10)
    assert report["report_version"]
    assert hashlib.sha256(pg.read_bytes()).hexdigest() == before
