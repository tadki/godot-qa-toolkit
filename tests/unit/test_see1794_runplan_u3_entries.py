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


def test_u3_four_entries_call_runplan_execute_run(monkeypatch):
    from types import SimpleNamespace

    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.measurement import baseline, runplan_gut

    seen = []
    ok_out = ("res://tests/unit/test_a.gd\n* test_a\n  [Passed]\n\n"
              "Run Summary\n- test_a\n  [Passed]\nTotals\n\tTests: 1\n")

    def _fake_execute(request, options=None, **kw):
        seen.append((request.kind, list(request.units), options, kw))
        assert not any(str(u).startswith("-g") for u in request.units)
        return runplan.RunObservation(leg_reports=[
            {"stdout": ok_out, "stderr": "", "rc": 0, "status": "passed"}])

    monkeypatch.setattr(runplan, "execute_run", _fake_execute)
    r, _w = runplan_gut.run_gut_via_runplan(
        "/tmp/u3-proj", ["-gdir=res://tests/"], 30,
        lambda *a, **k: (SimpleNamespace(
            stdout=ok_out, stderr="", returncode=0, gqt_status=None), {}))
    assert r.returncode == 0 and ok_out in r.stdout
    pairs, meta = baseline.acquire_lazy_baseline(
        "/tmp/u3-proj", ["-gdir=res://tests/"], 30)
    assert pairs == set() and meta["count"] == 0
    assert len(seen) >= 2 and all(s[0] == runplan.RunKind.GUT_ASSERT
                                  for s in seen)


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


def test_u3_diagnose_never_mutates_real_root(tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import diagnose

    from godot_qa_toolkit.measurement import recipe
    from tests.support import ledger_seed as seed

    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    root = seed.make_project(tmp_path, "proj", features=("demo",))
    (root / "addons/gut").mkdir(parents=True, exist_ok=True)
    (root / "addons/gut/gut_cmdln.gd").write_text("extends SceneTree\n",
                                                  encoding="utf-8")
    ensure_addon_metadata(root)
    (root / "addons/gqt_gherkin/features/demo.feature").write_text(
        "Feature: demo\n  Scenario Outline: s\n"
        "    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n"
        "    Examples:\n      | hp | left |\n      | 7  | 7    |\n",
        encoding="utf-8")
    valid_recipe, err = recipe.build_recipe(str(root))
    assert err is None, err
    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.gutexec import RunResult

    pg = root / "project.godot"
    prod = root / "prod.gd"
    before_pg = hashlib.sha256(pg.read_bytes()).hexdigest()
    before_prod = hashlib.sha256(prod.read_bytes()).hexdigest()
    calls = []
    ok_out = ("res://tests/unit/test_a.gd\n* test_a\n  [Passed]\n\n"
              "Run Summary\nTotals\n\tTests: 1\n\tPassed: 1\n")

    def _fake_execute(request, options=None, **kw):
        calls.append((request.kind, list(request.units), options))
        return runplan.RunObservation(leg_reports=[
            {"stdout": ok_out, "stderr": "", "rc": 0, "status": "passed"}])

    monkeypatch.setattr(runplan, "execute_run", _fake_execute)
    report = diagnose.run_measurement_diagnose(
        root, [], valid_recipe, ["demo"], timeout_s=10)
    assert report["report_version"]
    assert len(report["features"]) == 1
    assert len(calls) >= 2
    assert hashlib.sha256(pg.read_bytes()).hexdigest() == before_pg
    assert hashlib.sha256(prod.read_bytes()).hexdigest() == before_prod


def test_u3_gut_run_multishard_real_concurrency(tmp_path, monkeypatch):
    import threading

    from godot_qa_toolkit import gutrun, runplan
    from godot_qa_toolkit.cli import build_parser
    from godot_qa_toolkit.gutexec import RunResult

    root = tmp_path / "proj"
    (root / "addons/gut").mkdir(parents=True)
    (root / "addons/gut/gut_cmdln.gd").write_text("extends SceneTree\n",
                                                  encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/"], "include_subdirs": true}',
        encoding="utf-8")
    (root / "tests/unit").mkdir(parents=True)
    for name in ("test_a", "test_b"):
        (root / f"tests/unit/{name}.gd").write_text(
            "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
            encoding="utf-8")
    barrier = threading.Barrier(2, timeout=5)
    seen = []
    out = ("res://tests/unit/test_a.gd\n* test_ok\n  [Passed]\n\n"
           "Run Summary\nTotals\n\tTests: 1\n\tPassed: 1\n")

    def _fake_legs(ws, sel, specs, **kw):
        seen.append(tuple(sel.scripts or ()))
        barrier.wait()
        return type("Led", (), {"legs": [RunResult(
            status="passed", rc=0, stdout=out, stderr="", tail="",
            tests_ran=1, pass_count=1, fail_count=0,
            elapsed_s=0.01)]})()

    class _FakeSession:
        boot_s = 0.0

        def close(self):
            return None

    monkeypatch.setattr(gutrun, "run_legs", _fake_legs)
    monkeypatch.setattr(gutrun, "create_slot",
                        lambda *a, **k: (tmp_path / "slot", {}))
    monkeypatch.setattr(gutrun, "open_session",
                        lambda *a, **k: _FakeSession())
    real_exec = runplan.execute_run
    snap = {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}

    def _wrap(request, options=None, **kw):
        kw["machine_snapshot"] = snap
        return real_exec(request, options, **kw)

    monkeypatch.setattr(runplan, "execute_run", _wrap)
    args = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "2",
        "--tests", "res://tests/unit/"])
    rc = gutrun.cmd_gut_run(args)
    assert rc == 0
    assert len(seen) == 2


def test_u3_arms_parallel_restores_overlap(tmp_path, monkeypatch):
    import threading

    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.gutexec import RunResult
    from godot_qa_toolkit.measurement import arms

    lock = threading.Lock()
    active = {"n": 0, "max": 0}
    snap = {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}

    def _fake_arm(*a, **kw):
        with lock:
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
        import time
        time.sleep(0.05)
        with lock:
            active["n"] -= 1
        return {"name": a[0] if a else "gherkin"}

    monkeypatch.setattr(arms, "run_arm", _fake_arm)
    monkeypatch.setattr(arms, "run_gherkin_flow", _fake_arm)
    real_exec = runplan.execute_run

    def _wrap(request, options=None, **kw):
        kw["machine_snapshot"] = snap
        return real_exec(request, options, **kw)

    monkeypatch.setattr(runplan, "execute_run", _wrap)
    a_on, b_on = arms.execute_arms(
        root=tmp_path, recipe={}, arms_parallel=True,
        gherkin_keys=None, gherkin_shards=1, gherkin_adaptive=False,
        arm_kwargs={})
    assert a_on and b_on and active["max"] == 2
    active["max"] = 0
    a_off, b_off = arms.execute_arms(
        root=tmp_path, recipe={}, arms_parallel=False,
        gherkin_keys=None, gherkin_shards=1, gherkin_adaptive=False,
        arm_kwargs={})
    assert a_off and b_off and active["max"] == 1


def test_u3_outer_hold_survives_all_shards(tmp_path, monkeypatch):
    from godot_qa_toolkit import gutrun, runplan
    from godot_qa_toolkit.cli import build_parser
    from godot_qa_toolkit.gutexec import RunResult, perf

    root = tmp_path / "proj"
    (root / "addons/gut").mkdir(parents=True)
    (root / "addons/gut/gut_cmdln.gd").write_text("extends SceneTree\n",
                                                  encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/"], "include_subdirs": true}',
        encoding="utf-8")
    (root / "tests/unit").mkdir(parents=True)
    for name in ("test_a", "test_b"):
        (root / f"tests/unit/{name}.gd").write_text(
            "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
            encoding="utf-8")
    events = []
    out = ("res://tests/unit/test_a.gd\n* test_ok\n  [Passed]\n\n"
           "Run Summary\nTotals\n\tTests: 1\n\tPassed: 1\n")

    def _fake_legs(ws, sel, specs, **kw):
        events.append("shard")
        return type("Led", (), {"legs": [RunResult(
            status="passed", rc=0, stdout=out, stderr="", tail="",
            tests_ran=1, pass_count=1, fail_count=0,
            elapsed_s=0.01)]})()

    class _FakeSession:
        boot_s = 0.0

        def close(self):
            return None

    monkeypatch.setattr(gutrun, "run_legs", _fake_legs)
    monkeypatch.setattr(gutrun, "create_slot",
                        lambda *a, **k: (tmp_path / "slot", {}))
    monkeypatch.setattr(gutrun, "open_session",
                        lambda *a, **k: _FakeSession())
    real_exec = runplan.execute_run
    snap = {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}

    def _wrap(request, options=None, **kw):
        kw["machine_snapshot"] = snap
        return real_exec(request, options, **kw)

    real_hold = perf.hold
    depth = {"n": 0}

    class _TrackingHold:
        def __init__(self, plan):
            self.plan = plan
            self.inner = None

        def __enter__(self):
            if depth["n"] == 0:
                events.append("outer_enter")
            depth["n"] += 1
            self.inner = real_hold(self.plan)
            return self.inner.__enter__()

        def __exit__(self, *exc):
            depth["n"] -= 1
            if depth["n"] == 0:
                events.append("outer_exit")
            return self.inner.__exit__(*exc)

    monkeypatch.setattr(perf, "hold", lambda plan: _TrackingHold(plan))
    monkeypatch.setattr(runplan, "execute_run", _wrap)
    args = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "2",
        "--tests", "res://tests/unit/"])
    rc = gutrun.cmd_gut_run(args)
    assert rc == 0
    assert events.count("shard") == 2
    assert events.index("outer_enter") < events.index("shard")
    last_shard = len(events) - 1 - events[::-1].index("shard")
    assert events.index("outer_exit") > last_shard


def _u3_two_script_proj(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons/gut").mkdir(parents=True)
    (root / "addons/gut/gut_cmdln.gd").write_text("extends SceneTree\n",
                                                  encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/"], "include_subdirs": true}',
        encoding="utf-8")
    (root / "tests/unit").mkdir(parents=True)
    for name in ("test_a", "test_b"):
        (root / f"tests/unit/{name}.gd").write_text(
            "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
            encoding="utf-8")
    return root


def _u3_snap() -> dict:
    return {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}


def _u3_json_envelope(out: str) -> dict:
    idx = out.find("{")
    assert idx >= 0, f"no JSON object in stdout: {out!r}"
    obj, _end = json.JSONDecoder().raw_decode(out[idx:])
    assert isinstance(obj, dict) and "summary" in obj, obj
    return obj


def test_u3_gut_run_multiscript_timeout_no_retry(tmp_path, monkeypatch, capsys):
    from godot_qa_toolkit import gutrun, runplan
    from godot_qa_toolkit.cli import build_parser
    from godot_qa_toolkit.gutexec import RunResult

    root = _u3_two_script_proj(tmp_path)
    calls = []

    def fake_legs(*a, **kw):
        calls.append(1)
        return type("Led", (), {"legs": [RunResult(
            status="timeout", rc=None, tail="", transport="cold",
            source="text", stdout="", stderr="", tests_ran=None,
            pass_count=None, fail_count=0, elapsed_s=0.01)]})()

    monkeypatch.setattr(gutrun, "run_legs", fake_legs)
    real_exec = runplan.execute_run

    def wrap_exec(request, options=None, **kw):
        kw["machine_snapshot"] = _u3_snap()
        return real_exec(request, options, **kw)

    monkeypatch.setattr(runplan, "execute_run", wrap_exec)
    args = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "1",
        "--tests", "res://tests/unit/"])
    rc = gutrun.cmd_gut_run(args)
    captured = capsys.readouterr()
    env = _u3_json_envelope(captured.out)
    assert rc == 1
    assert "Traceback" not in captured.out and "Traceback" not in captured.err
    assert len(calls) == 1
    assert env["ok"] is False
    assert len(env["summary"]["shards"]) == 1
    shard = env["summary"]["shards"][0]
    assert len(shard["scripts"]) == 2
    assert shard["status"] == "timeout" and shard["reason"] == "timeout"
    assert any(f.get("reason") == "timeout" for f in env["failures"])


def test_u3_gut_run_gate_wait_timeout_no_retry(tmp_path, monkeypatch, capsys):
    from godot_qa_toolkit import gutrun, runplan
    from godot_qa_toolkit.cli import build_parser
    from godot_qa_toolkit.gutexec import RunResult

    root = _u3_two_script_proj(tmp_path)
    calls = []

    def fake_legs(*a, **kw):
        calls.append(1)
        return type("Led", (), {"legs": [RunResult(
            status="gate_wait_timeout", rc=None, tail="", transport="cold",
            source="text", stdout="", stderr="gate wait exceeded",
            tests_ran=None, pass_count=None, fail_count=0, elapsed_s=0.01,
            evidence={"gate_wait_timeout_s": 30,
                      "gate_wait_source": "test"})]})()

    monkeypatch.setattr(gutrun, "run_legs", fake_legs)
    real_exec = runplan.execute_run

    def wrap_exec(request, options=None, **kw):
        kw["machine_snapshot"] = _u3_snap()
        return real_exec(request, options, **kw)

    monkeypatch.setattr(runplan, "execute_run", wrap_exec)
    args = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "1",
        "--tests", "res://tests/unit/"])
    rc = gutrun.cmd_gut_run(args)
    captured = capsys.readouterr()
    env = _u3_json_envelope(captured.out)
    assert rc == 1
    assert "Traceback" not in captured.out and "Traceback" not in captured.err
    assert len(calls) == 1
    assert env["ok"] is False
    assert len(env["summary"]["shards"]) == 1
    shard = env["summary"]["shards"][0]
    assert shard["status"] == "gate_wait_timeout"
    assert shard["reason"] == "gate_wait_timeout"
    assert any(f.get("reason") == "gate_wait_timeout" for f in env["failures"])


def test_u3_arms_parallel_width_not_clamped_by_gut_shard():
    from godot_qa_toolkit.gutexec import RunResult
    from godot_qa_toolkit.measurement.runplan_arms import (
        arms_parallel_run_options)

    class ProbeAdapter:
        def prepare_wave(self, request, plan):
            return {}

        def run_leg(self, request, leg, wave, timeout_s):
            return RunResult(status="passed", rc=0, tail="")

        def collect_wave(self, request, wave, results):
            return {}

    opts = arms_parallel_run_options()
    window_plan = {
        "decision": "run",
        "run": {"engine_slots": 2,
                "shards": {"gut_shard": 1, "gherkin_shard": 1},
                "arms_parallel": True},
        "effective": {"now": 2, "granted": 2},
        "telemetry": {"mem_total_mib": 8192, "mem_available_mib": 6000,
                      "cores": 4},
    }
    spec = RunSpec(RunKind.GUT_ASSERT, units=("gut_full_arm", "gherkin_arm"),
                   data_needs=DataNeeds(probe_mode="flags"),
                   project_root="/tmp/u3-proj")
    plan = runplan.plan_run(
        spec, opts, machine_snapshot=_u3_snap(), perf_plan=window_plan,
        adapters=runplan.RunAdapters(probe_sink=ProbeAdapter()), env={})
    assert plan.effective["parallelism"] == 2


def test_u3_arm_fanout_width_and_budget_not_clamped():
    from godot_qa_toolkit.measurement.runplan_arms import (
        arm_fanout_run_options)

    eff_width, n_units, timeout_s, reps = 3, 9, 180, 3
    opts = arm_fanout_run_options(eff_width, n_units, timeout_s, reps)
    window_plan = {
        "decision": "run",
        "run": {"engine_slots": 4,
                "shards": {"gut_shard": 1, "gherkin_shard": 3},
                "arms_parallel": True},
        "effective": {"now": 4, "granted": 4},
        "telemetry": {"mem_total_mib": 8192, "mem_available_mib": 6000,
                      "cores": 4},
    }
    spec = RunSpec(RunKind.GUT_ASSERT,
                   units=tuple(f"arm_shard_{i}" for i in range(n_units)),
                   data_needs=DataNeeds(probe_mode="none"),
                   project_root="/tmp/u3-proj")
    plan = runplan.plan_run(spec, opts, timeout_s=timeout_s,
                            machine_snapshot=_u3_snap(),
                            perf_plan=window_plan, env={})
    assert plan.effective["parallelism"] == eff_width
    waves = -(-n_units // eff_width)
    assert plan.effective["renew_budget_s"] >= waves * reps * timeout_s


def test_u3_run_gut_via_runplan_single_call_named_status(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from godot_qa_toolkit.measurement import runplan_gut

    real_exec = runplan.execute_run
    seen_units = []

    def wrap_exec(request, options=None, **kw):
        seen_units.append(list(request.units))
        kw["machine_snapshot"] = _u3_snap()
        return real_exec(request, options, **kw)

    monkeypatch.setattr(runplan, "execute_run", wrap_exec)
    for st in ("gate_wait_timeout", "engine_slot_denied"):
        calls = []

        def fake_runner(project_root, args, timeout_s, **kw):
            calls.append(timeout_s)
            return (SimpleNamespace(stdout="", stderr=st, returncode=1,
                                    gqt_status=st), {})

        completed, _w = runplan_gut.run_gut_via_runplan(
            str(tmp_path), ["-gdir=res://tests/"], 30, fake_runner,
            gut_dirs=("res://tests/",))
        assert len(calls) == 1
        assert calls[0] == 30
        assert completed.returncode == 1
        assert completed.gqt_status == st
    assert seen_units and all(
        len(u) == 1 and not u[0].startswith("-g") for u in seen_units)
