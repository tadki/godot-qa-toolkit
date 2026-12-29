"""B06d-1 §SPEC-032：账本闭环 GUT 腿薄适配 runplan——一进程一批、res:// 全路径键、
durations 回填、未确认跑成 fail-closed 拦截、outcome 6 键与 refresh_ledger 签名不变。

全部依赖注入（假 `slot_executor`、假 `read_probe_facts`、假 runner），零真机零私引。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.measurement import increment_runner, ledger_gut_leg

from tests.support import ledger_seed as seed

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _patch_mod(monkeypatch, mod, mapping):
    for sym, fn in mapping.items():
        monkeypatch.setattr(mod, sym, fn)


def _fake_read_factory(state):
    def _fake_read(root, run_uuid, templates, xdg_homes, *, arm="gut_full"):
        state["read_calls"] += 1
        t2l = {}
        for sc in state["executed"]:
            t2l[f"{sc}::test_a"] = {"prod.gd": [2]}
        return {"test_to_lines": t2l, "script_to_lines": {},
                "test_to_functions": {}, "script_to_functions": {},
                "leg_evidence": {"bundles": 1, "probes_fired": 6, "vacuous": False}}
    return _fake_read


def _batch(stdout: str, executed: list, pairs=None, status="passed", rc=0) -> RunResult:
    return RunResult(status=status, rc=rc, tail="", stdout=stdout,
                     tests_ran=len(executed), pass_count=len(executed) - len(pairs or ()),
                     fail_count=len(pairs or ()), executed_scripts=list(executed),
                     failing_pairs=[tuple(p) for p in (pairs or ())],
                     evidence={"executed": list(executed),
                               "pairs": [list(p) for p in (pairs or ())],
                               "failing": sorted({n for _s, n in (pairs or ())})})


def test_same_basename_scripts_keep_distinct_full_path_identities(monkeypatch, tmp_path):
    """R-1/G-26 判别：不同目录同名脚本不互相覆盖（res:// 全路径键）。"""
    state = {"read_calls": 0,
             "executed": ["res://tests/unit/test_x.gd", "res://tests/sub/test_x.gd"]}
    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda root, *a, **k: {
            "prod.gd": {"abs": str(Path(root) / "prod.gd"), "src": "", "template": "t"}},
        "read_probe_facts": _fake_read_factory(state)})

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"] = state.get("legs", []) + [list(units)]
        out = "".join(f"{u}\n* test_a\n[Failed]\n" for u in units)
        return _batch(out, list(units),
                      pairs=[(u, "test_a") for u in units], status="failed", rc=1)

    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"],
        ["res://tests/unit/test_x.gd", "res://tests/sub/test_x.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="u_key",
        env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "c.jsonl")},
        shard_width=1, slot_executor=_exec, machine_snapshot=_ROOMY)
    # 两个同名 basename 身份各自独立在 t2l/verdicts，绝不互相覆盖
    assert "res://tests/unit/test_x.gd::test_a" in out["test_to_lines"]
    assert "res://tests/sub/test_x.gd::test_a" in out["test_to_lines"]
    assert len(out["verdicts"]) == 2
    assert all(v["verdict"] == "red" for v in out["verdicts"].values())
    assert len(out["ran_idents"]) == 2 and len(out["executed_scripts"]) == 2


def test_one_process_per_batch_and_durations_backfilled(monkeypatch, tmp_path):
    state = {"read_calls": 0, "legs": [], "executed": []}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"].append(list(units))
        state["executed"] = sorted(set(state["executed"]) | {str(u) for u in units})
        out = "".join(f"{u}\n- test_a\n[Passed]\n" for u in units)
        return _batch(out, list(units))

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda root, *a, **k: {
            "prod.gd": {"abs": str(Path(root) / "prod.gd"), "src": "", "template": "t"}},
        "read_probe_facts": _fake_read_factory(state)})
    # durations 单源快照：read_probe_facts 内部 persist 后的 runs[uuid] 条目
    snap_dir = tmp_path / ".qa-cache"
    snap_dir.mkdir(parents=True)
    (snap_dir / "attr-durations-latest.json").write_text(json.dumps(
        {"runs": {"u_dur": {"durations": {"res://tests/unit/test_a.gd::test_a": 0.5}}}}),
        encoding="utf-8")

    units = [f"res://tests/unit/test_{i:02d}.gd" for i in range(9)]
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"], units, 60, gut_dirs=["res://tests/"],
        run_uuid="u_dur", env_extra={"GQT_CSV_READ_LOG": str(tmp_path / "c.jsonl")},
        shard_width=4, slot_executor=_exec, machine_snapshot=_ROOMY)
    # 一进程一批：进程数（腿数）== min(并发宽, 脚本数) == 4，均衡不相交
    assert len(state["legs"]) == 4
    assert sorted(u for leg in state["legs"] for u in leg) == sorted(units)
    assert state["read_calls"] == 1, "R-5：一波恰一次探针读回"
    # G-23 修复判别：durations 随 facts 返回（写回侧已有消费）
    assert out["durations"] == {"res://tests/unit/test_a.gd::test_a": 0.5}


def test_launch_failure_counts_all_scripts_into_not_run(monkeypatch, tmp_path):
    """Q7：启动失败（launch_error）整腿计入 not_run（四类口径之一）。"""
    state = {"read_calls": 0, "legs": [], "executed": []}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"].append(list(units))
        return _batch("",
                      [], status="launch_error", rc=1)

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda root, *a, **k: {
            "prod.gd": {"abs": str(Path(root) / "prod.gd"), "src": "", "template": "t"}},
        "read_probe_facts": _fake_read_factory(state)})
    units = ("res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd")
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"], units, 60, gut_dirs=["res://tests/"],
        run_uuid="u_launch", shard_width=1, slot_executor=_exec,
        machine_snapshot=_ROOMY)
    shapes = {e["script"]: e["shape"] for e in out["not_run"]}
    assert shapes.get("res://tests/unit/test_a.gd") == "launch_error", out["not_run"]
    assert shapes.get("res://tests/unit/test_b.gd") == "launch_error", out["not_run"]
    assert out["executed_scripts"] == []


def test_uninstrumented_batches_not_serial_per_script(monkeypatch, tmp_path):
    """Q7：非插桩腿不再逐脚本串行——多脚本批数少于脚本数、并集等于全部。"""
    calls = {"n": 0, "units": []}

    def _batch_runner(req, scripts, pre_run_hook_res=None):
        calls["n"] += 1
        got = [str(u) for u in (req.script_batch or scripts)]
        calls["units"].extend(got)
        return RunResult(status="passed", rc=0, tail="",
                         stdout="".join(f"{u}\n- test_a\n[Passed]\n" for u in got),
                         tests_ran=len(got), pass_count=len(got), fail_count=0,
                         executed_scripts=got,
                         evidence={"executed": got, "pairs": [], "failing": []})

    units = [f"res://tests/unit/test_b{i:02d}.gd" for i in range(8)]
    out = ledger_gut_leg.run_uninstrumented(
        "/nonexistent-proj", units, 60, gut_dirs=["res://tests/"],
        mark_current_test=True, shard_width=2, cold_batch_runner=_batch_runner,
        machine_snapshot=_ROOMY)
    assert 1 <= calls["n"] < len(units), f"批数必须少于脚本数: {calls['n']}"
    assert sorted(calls["units"]) == sorted(units)
    assert out["not_run"] == [] and set(out["executed_scripts"]) == set(units)


def test_unconfirmed_scripts_all_in_not_run_shapes(monkeypatch, tmp_path):
    state = {"read_calls": 0, "legs": [], "executed": ["res://tests/unit/test_a.gd"]}

    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        state["legs"].append(list(units))
        names = [str(u) for u in units]
        # a 补跑成功、b 挂起：整腿超时（含 a/b 头），重跑 [b] 单元仍超时
        if len(names) == 1 and names[0].endswith("test_a.gd"):
            return _batch("res://tests/unit/test_a.gd\n- test_a\n[Passed]\n",
                          ["res://tests/unit/test_a.gd"])
        return _batch("".join(f"{u}\n- test_a\n[Passed]\n" for u in names),
                      names, status="timeout", rc=None)

    _patch_mod(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda root, *a, **k: {
            "prod.gd": {"abs": str(Path(root) / "prod.gd"), "src": "", "template": "t"}},
        "read_probe_facts": _fake_read_factory(state)})
    out = ledger_gut_leg.run_instrumented(
        str(tmp_path), ["prod.gd"],
        ["res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"], 60,
        gut_dirs=["res://tests/"], run_uuid="u_nr", shard_width=1,
        slot_executor=_exec, machine_snapshot=_ROOMY)
    shapes = {e["script"]: e["shape"] for e in out["not_run"]}
    assert shapes.get("res://tests/unit/test_b.gd") in ("timeout", "repair_attempt_cap",
                                                        "renew_budget_exhausted"), out["not_run"]
    assert out["timed_out"] == ["res://tests/unit/test_b.gd"]
    assert "res://tests/unit/test_b.gd" not in out["executed_scripts"]


def test_cycle_fail_closed_on_not_run_and_outcome_six_keys(tmp_path):
    """未确认跑成被闭环具名拦截；refresh_cycle outcome 顶层 6 键不变。"""
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "res://tests/unit/test_a.gd::test_a", "res://tests/unit/test_a.gd",
        {"prod.gd": [2]})])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")

    class _FailRunner:
        def measure_gut_instrumented(self, *a, **kw):
            return {"probe_measured": True, "test_to_lines": {}, "script_to_lines": {},
                    "test_to_functions": {}, "script_to_functions": {}, "verdicts": {},
                    "ran_idents": [], "executed_scripts": [],
                    "not_run": ["res://tests/unit/test_a.gd"], "timed_out": []}

        def measure_gut_uninstrumented(self, *a, **kw):
            raise AssertionError("uninstrumented should not run here")

        def measure_gherkin(self, *a, **kw):
            return None

    with pytest.raises(MapContractError) as ei:
        lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60, runner=_FailRunner())
    assert "gut_instrumented" in str(ei.value)

    class _OkRunner(_FailRunner):
        def measure_gut_instrumented(self, project_root, instrument_rels,
                                     script_names, timeout_s, **kw):
            t2l = {f"{s}::test_a": {"prod.gd": [2]} for s in script_names}
            return {"probe_measured": True, "test_to_lines": t2l, "script_to_lines": {},
                    "test_to_functions": {}, "script_to_functions": {},
                    "verdicts": {i: {"verdict": "green"} for i in t2l},
                    "ran_idents": sorted(t2l),
                    "executed_scripts": sorted({i.partition("::")[0] for i in t2l}),
                    "not_run": [], "timed_out": [],
                    "leg_evidence": {"bundles": 1, "probes_fired": 3, "vacuous": False}}

    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60, runner=_OkRunner())
    assert set(out.keys()) == {"fresh", "already_fresh", "parallelism", "executor",
                               "selected_scripts", "instrumented_files"}
    assert out["fresh"] is True and "view" not in out
    # refresh_ledger 公开签名保持（新参数仅关键字可选，位置形态不变）
    import inspect
    from godot_qa_toolkit.attrmap import ledger_entry as le

    sig = inspect.signature(le.refresh_ledger)
    assert list(sig.parameters)[:2] == ["project_root", "files"]
