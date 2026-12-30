"""B06c §SPEC-027：runplan 无参自动 vs RunOptions 显式覆盖、优先级链、预算封顶与执行调度。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.runplan import (
    DataNeeds, ExecutionPlan, RunAdapters, RunKind, RunObservation, RunOptions,
    RunPlanError, RunSpec, auto_num_batches, plan_run,
)

_SCRIPTS = tuple(f"res://tests/unit/test_mod_{i:02d}.gd" for i in range(12))
_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}
_TIGHT_MEM = {"sampled_at": 0.0, "mem_total_mib": 8192, "mem_available_mib": 6200,
              "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
              "load1": 0.0, "load5": 0.0, "cores": 32}


class _Clock:
    def __init__(self, t=0.0):
        self.t = float(t)

    def __call__(self):
        return self.t


def _gut_spec(n=12, csv=False):
    return RunSpec(kind=RunKind.GUT_ASSERT, units=_SCRIPTS[:n], project_root="/nonexistent-proj",
                   data_needs=DataNeeds(need_csv_reads=csv))


def _fake_res(status="passed", scripts=(), pass_n=2, fail_n=0, rc=0, stdout="", fail_scripts=None):
    is_to = status == "timeout"
    targets = list(fail_scripts) if fail_scripts is not None else (list(scripts)[:1] if fail_n else [])
    pairs = [(s, "test_bad") for s in targets]
    n_fail = len(pairs) if fail_scripts is not None else fail_n
    body = stdout or "".join(f"{s}\n* test_ok\n[Passed]\n" for s in (scripts or ()))
    return RunResult(status=status, rc=(None if is_to else rc), tail="", stdout=body,
                     tests_ran=(None if is_to else pass_n + fail_n),
                     pass_count=(None if is_to else pass_n),
                     fail_count=(None if is_to else fail_n),
                     failing_pairs=pairs, executed_scripts=([] if is_to else list(scripts)))


def test_auto_vs_explicit_basic_and_pure_no_side_effects():
    spec = _gut_spec(10)
    orig_units = spec.units
    auto_plan = plan_run(spec, machine_snapshot=_ROOMY)
    assert isinstance(auto_plan, ExecutionPlan)
    assert auto_plan.effective["channel"] == "cold"
    assert auto_plan.effective["bail"] is False
    assert len(auto_plan.legs) == auto_plan.effective["num_batches"]
    assert sum(len(lg.units) for lg in auto_plan.legs) == 10
    assert spec.units == orig_units
    explicit = plan_run(spec, RunOptions(channel="cold", parallelism=2, num_batches=4),
                        machine_snapshot=_ROOMY)
    assert explicit.effective["parallelism"] == 2
    assert explicit.effective["num_batches"] == 4
    assert [len(lg.units) for lg in explicit.legs] == [3, 3, 2, 2]
    assert json.dumps(explicit.as_dict())


def test_priority_chain_hard_over_explicit_over_env_over_default_and_perf_cap():
    spec = _gut_spec(12)
    p1 = plan_run(spec, RunOptions(parallelism=8), machine_snapshot=_ROOMY,
                  env={"GQT_MUTATION_JOBS_CAP": "3"})
    assert p1.effective["parallelism"] == 3 and p1.budget["jobs_limit_reason"] == "jobs_cap"
    assert any(r.get("code") == "env_cap_clamped" for r in p1.reasons)
    p2 = plan_run(spec, RunOptions(parallelism=2), env={"GQT_MUTATION_JOBS_CAP": "16"},
                  machine_snapshot=_ROOMY)
    assert p2.effective["parallelism"] == 2
    p3 = plan_run(spec, env={"GQT_MAP_SHARD_WIDTH": "5"}, machine_snapshot=_ROOMY)
    assert p3.effective["num_batches"] == 5
    assert any(r.get("code") == "env_shard_width_default" for r in p3.reasons)
    p4 = plan_run(spec, RunOptions(num_batches=2), env={"GQT_MAP_SHARD_WIDTH": "5"},
                  machine_snapshot=_ROOMY)
    assert p4.effective["num_batches"] == 2
    tight = plan_run(spec, RunOptions(parallelism=20), machine_snapshot=_TIGHT_MEM)
    cap = tight.budget["perf_cap"]
    assert tight.effective["parallelism"] == cap < 20
    clamp_reasons = [r for r in tight.reasons if r.get("code") == "budget_clamped"]
    assert clamp_reasons and clamp_reasons[0]["jobs_limit_reason"] in ("memory_budget", "load_budget")


def test_parallelism_1_always_serial_and_batch_size_explicit_combinations():
    spec = _gut_spec(12)
    for opts in (RunOptions(parallelism=1),
                 RunOptions(parallelism=1, num_batches=3),
                 RunOptions(parallelism=1, batch_size=4),
                 RunOptions(parallelism=1, isolation="per_unit_user")):
        p = plan_run(spec, opts, machine_snapshot=_ROOMY, env={"GQT_MUTATION_JOBS_CAP": "9"})
        assert p.effective["parallelism"] == 1
        if opts.num_batches == 3:
            assert p.effective["num_batches"] == 3
        elif opts.batch_size == 4:
            assert p.effective["num_batches"] == 3 and p.effective["batch_size"] == 4
        elif opts.isolation == "per_unit_user":
            assert p.effective["num_batches"] == 12 and p.effective["batch_size"] == 1
        else:
            assert p.effective["num_batches"] == 1 and p.effective["batch_size"] == 12
    pb = plan_run(spec, RunOptions(batch_size=5), machine_snapshot=_ROOMY)
    assert pb.effective["num_batches"] == 3 and pb.effective["parallelism"] == 3


def test_auto_small_batch_coalesce_and_large_batch_oracle_mapping():
    assert auto_num_batches(3, 8) == 1 and auto_num_batches(4, 8) == 1
    assert auto_num_batches(12, 3) == 3 and auto_num_batches(12, 20) == 12
    small = plan_run(_gut_spec(3), machine_snapshot=_ROOMY)
    assert small.effective["num_batches"] == 1 and small.effective["batch_size"] == 3
    cap_snapshot = {"sampled_at": 0.0, "mem_total_mib": 20000, "mem_available_mib": 17500,
                    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": 6}
    p_cap = plan_run(_gut_spec(12), machine_snapshot=cap_snapshot)
    cap = p_cap.budget["perf_cap"]
    assert p_cap.effective["num_batches"] == min(12, cap)
    assert p_cap.effective["parallelism"] == min(12, cap)
    assert p_cap.effective["batch_size"] == (12 + min(12, cap) - 1) // min(12, cap)


def test_hooks_bail_reps_per_unit_and_option_value_errors():
    p_none = plan_run(_gut_spec(4, csv=False), machine_snapshot=_ROOMY)
    p_tm = plan_run(_gut_spec(4, csv=True), machine_snapshot=_ROOMY)
    assert p_none.effective["hooks"] == "none" and p_none.effective["hooks_per_leg_max"] == 1
    assert p_tm.effective["hooks"] == "test_mark"
    assert all(lg.bail is False for lg in p_tm.legs)
    assert all(lg.env_spec["GQT_CSV_READ_LOG"].startswith("planned://") for lg in p_tm.legs)
    p_iso = plan_run(_gut_spec(5), RunOptions(isolation="per_unit_user", batch_size=5),
                     machine_snapshot=_ROOMY)
    assert p_iso.effective["channel"] == "cold" and p_iso.effective["num_batches"] == 5
    for bad in (RunOptions(parallelism=0), RunOptions(num_batches=0),
                RunOptions(num_batches=2, batch_size=3), RunOptions(channel="teleport"),
                RunOptions(timeout_factor=0), RunOptions(isolation="weird"),
                RunOptions(timeout_factor="x"), RunOptions(timeout_factor=True),
                RunOptions(isolation="hardlink_cow"), RunOptions(isolation="slot_env")):
        with pytest.raises(RunPlanError):
            plan_run(_gut_spec(4), bad, machine_snapshot=_ROOMY)


def test_renew_budget_clamps_each_leg_and_exhaustion_blocks_new_leg():
    spec = _gut_spec(6)
    p = plan_run(spec, RunOptions(num_batches=3, renew_budget_s=25), timeout_s=120,
                 machine_snapshot=_ROOMY)
    assert p.effective["renew_budget_s"] == 25 and p.effective["timeout_s"] == 25
    assert all(lg.timeout_s == 25 for lg in p.legs)
    assert p.budget["renew_budget_source"] == "explicit"

    clk = _Clock(1000.0)
    seen_timeouts = []

    def _runner(req, scripts, pre_run_hook_res=None):
        seen_timeouts.append(req.timeout_s)
        clk.t += 30.0  # 每腿推进 30s：第 1 腿余 50、第 2 腿余 20、第 3 腿余 -10
        return _fake_res("passed", scripts, pass_n=len(scripts))

    with pytest.raises(RunPlanError) as ei:
        runplan.execute_run(spec, RunOptions(num_batches=4, parallelism=1, renew_budget_s=50),
                            timeout_s=120, project_root="/nonexistent-proj",
                            adapters=RunAdapters(cold_batch_runner=_runner, clock=clk),
                            machine_snapshot=_ROOMY)
    assert ei.value.reason_code == "renew_budget_exhausted"
    assert seen_timeouts == [50, 20]


def test_execute_run_cold_parallel_cap_and_serial_reference_match():
    spec = _gut_spec(9)
    lock = threading.Lock()
    inflight = {"now": 0, "peak": 0, "calls": 0}  # pin: implementation-behavior: inflight 并发上限计数器初值当前峰值调用全为 0

    def _runner(req, scripts, pre_run_hook_res=None):
        with lock:
            inflight["now"] += 1
            inflight["peak"] = max(inflight["peak"], inflight["now"])
            inflight["calls"] += 1
        time.sleep(0.03)
        with lock:
            inflight["now"] -= 1
        red = [s for s in scripts if s.endswith("_03.gd")]
        return _fake_res("failed" if red else "passed", scripts, pass_n=len(scripts) - len(red),
                         fail_n=len(red), fail_scripts=red)

    snap_cap2 = {"sampled_at": 0.0, "mem_total_mib": 16384, "mem_available_mib": 13000,
                 "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                 "load1": 0.0, "load5": 0.0, "cores": 4}
    opts = RunOptions(parallelism=6, num_batches=3)
    p = plan_run(spec, opts, machine_snapshot=snap_cap2)
    obs = runplan.execute_run(spec, opts, machine_snapshot=snap_cap2,
                              adapters=RunAdapters(cold_batch_runner=_runner),
                              project_root="/nonexistent-proj")
    assert isinstance(obs, RunObservation)
    assert obs.execution_state == "completed"
    assert obs.plan_echo == p.effective and obs.plan_echo["parallelism"] <= 3
    assert inflight["calls"] == 3 and inflight["peak"] <= obs.plan_echo["parallelism"]
    assert set(obs.executed_scripts) == set(_SCRIPTS[:9])
    assert len(obs.failed_pairs) == 1 and obs.failed_pairs[0][0].endswith("_03.gd")

    serial_obs = runplan.execute_run(spec, RunOptions(parallelism=1), machine_snapshot=_ROOMY,
                                     adapters=RunAdapters(cold_batch_runner=_runner),
                                     project_root="/nonexistent-proj")
    assert serial_obs.failed_pairs == obs.failed_pairs
    assert serial_obs.verdict_summary["pass_count"] == obs.verdict_summary["pass_count"]
    assert set(serial_obs.executed_scripts) == set(obs.executed_scripts)


def test_execute_run_timeout_repair_rerun_only_unconfirmed_and_not_run_recorded():
    spec = _gut_spec(4)
    units = list(spec.units)
    calls = []

    def _runner(req, scripts, pre_run_hook_res=None):
        batch = list(scripts)
        calls.append(tuple(batch))
        if units[1] in batch:
            idx = batch.index(units[1])
            partial = "".join(f"{s}\n* test_one\n[Passed]\n" for s in batch[:idx + 1])
            return _fake_res("timeout", [], stdout=partial)
        return _fake_res("passed", batch, pass_n=len(batch))

    obs = runplan.execute_run(spec, None, machine_snapshot=_ROOMY,
                              adapters=RunAdapters(cold_batch_runner=_runner),
                              project_root="/nonexistent-proj")
    assert calls[0] == tuple(units)
    assert all(units[0] not in c for c in calls[1:]), "已确认完成的兄弟脚本不重复跑"
    assert [n["unit"] for n in obs.not_run] == [units[1]] and obs.not_run[0]["reason"] == "timeout"
    assert set(obs.executed_scripts) == {units[0], units[2], units[3]}
    assert obs.execution_state == "timeout"
    assert all(tm["batch_size"] >= 1 and "elapsed_s" in tm and "channel" in tm for tm in obs.timing_meta)


def test_execute_run_resident_explicit_disables_bail_via_session_factory():
    spec = _gut_spec(5)
    leg_kwargs_seen = []
    sessions_run = []

    class _FakeSession:
        def __init__(self, **kw):
            leg_kwargs_seen.append(kw)
            self.workspace = SimpleNamespace(project_root=kw["project_root"])
        def run(self, request):
            sessions_run.append(request)
            return _fake_res("failed", list(request.selection.scripts), pass_n=len(request.selection.scripts) - 1,
                             fail_n=1, rc=1, fail_scripts=[_SCRIPTS[1]])
        def close(self):
            pass

    obs = runplan.execute_run(
        spec, RunOptions(channel="resident", parallelism=1), machine_snapshot=_ROOMY,
        adapters=RunAdapters(session_factory=lambda **kw: _FakeSession(**kw)),
        project_root="/nonexistent-proj")
    assert obs.execution_state == "completed"
    assert leg_kwargs_seen and all(lk.get("allow_bail") is False for lk in leg_kwargs_seen)
    assert all(r.project_root == "/nonexistent-proj" for r in sessions_run)
    assert len(obs.executed_scripts) == 5 and obs.failed_pairs == [(_SCRIPTS[1], "test_bad")]


def test_domain_adapter_wave_prepare_once_collect_once_and_csv_guard():
    from godot_qa_toolkit.runplan.observe import select_csv_completed

    prep = {"calls": 0}
    coll = {"calls": 0, "sizes": []}

    class _FakeGherkinAdapter:
        def prepare_wave(self, request, plan):
            prep["calls"] += 1
            return {"preflight_ran": 1}
        def run_leg(self, request, leg, wave, timeout_s):
            coll["sizes"].append(len(leg.units))
            return _fake_res("passed", [f"res://suite/test_{leg.units[0]}.gd"], pass_n=len(leg.units))
        def collect_wave(self, request, wave, results):
            coll["calls"] += 1
            return {"domain_evidence": {"validator_processes": wave["preflight_ran"]},
                    "probe_facts": {"t2l": {}, "durations": {"1": 3}},
                    "probe_state": "ok"}

    ad = RunAdapters(gherkin_suite=_FakeGherkinAdapter())
    gh_spec = RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("f1", "f2", "f3", "f4", "f5", "f6"),
                      project_root="/nonexistent-proj")
    p = plan_run(gh_spec, RunOptions(gherkin_num_batches=3), machine_snapshot=_ROOMY, adapters=ad)
    assert p.budget["entry"] == "gherkin_shards" and p.effective["num_batches"] == 3
    obs = runplan.execute_run(gh_spec, RunOptions(gherkin_num_batches=3), machine_snapshot=_ROOMY,
                              adapters=ad, project_root="/nonexistent-proj")
    assert prep["calls"] == 1 and coll["calls"] == 1
    assert sum(coll["sizes"]) == 6 and len(coll["sizes"]) == 3
    assert obs.domain_evidence["validator_processes"] == 1
    assert obs.probe_facts["durations"] == {"1": 3}

    assert select_csv_completed(["a.gd", "b.gd"], ["a.gd"], True, True) == ["a.gd"]
    assert select_csv_completed(["a.gd"], ["a.gd"], False, True) == []
    assert select_csv_completed(["a.gd"], ["a.gd"], True, False) == []


def test_n1_harvest_lifecycle_missing_disclosure_and_leg_reports(tmp_path):
    """N1+N4：收割目录返回后真实存在、缺失日志显式披露且不进 completed、
    按腿路径映射可对上、``cleanup_harvest_dir`` 清理后消失；leg_reports 含完整 stdout。"""
    units = ("res://tests/unit/test_n1_a.gd", "res://tests/unit/test_n1_b.gd")
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root="/nonexistent-proj",
                   data_needs=DataNeeds(need_csv_reads=True))

    def _runner(req, scripts, pre_run_hook_res=None):
        log_path = (req.env_extra or {}).get("GQT_CSV_READ_LOG", "")
        # 只有第一腿写日志（模拟日志未生成的腿）；真实钩子先写心跳行——
        # §SPEC-061/R8：无心跳行的日志不算收割成功。
        if "n1_a" in ",".join(scripts):
            Path(log_path).write_text(
                '{"identity": "x", "script": "s"}\n'
                '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
        return _fake_res("passed", scripts, pass_n=len(scripts))

    ad = RunAdapters(cold_batch_runner=_runner)
    opts = RunOptions(parallelism=1, num_batches=2)
    obs = runplan.execute_run(
        spec, opts, project_root=str(tmp_path), machine_snapshot=_ROOMY, adapters=ad,
        env={"GQT_MUTATION_JOBS_CAP": "9"})
    harvest = Path(obs.harvest_dir)
    assert harvest.is_dir() and obs.harvest_dir.startswith(str(tmp_path))
    assert len(obs.csv_log_paths) == 1, f"缺失日志不得进 csv_log_paths: {obs.csv_log_paths}"
    assert obs.csv_log_paths[0].endswith("leg-0000.csv_reads.jsonl") and Path(obs.csv_log_paths[0]).is_file()
    missing = obs.domain_evidence["csv_missing_paths"]
    assert len(missing) == 1 and missing[0].endswith("leg-0001.csv_reads.jsonl")
    paths_by_leg = obs.domain_evidence["csv_paths_by_leg"]
    assert set(paths_by_leg) == {"leg-0000", "leg-0001"} and paths_by_leg["leg-0001"] == ""
    assert obs.csv_completed_scripts == ["res://tests/unit/test_n1_a.gd"]
    assert obs.leg_reports and len(obs.leg_reports) == 2
    rep0 = obs.leg_reports[0]
    assert rep0["leg_id"] == "leg-0000" and rep0["channel"] == "cold" and not rep0["partial"]
    assert rep0["stdout"] != "" and rep0["status"] == "passed" and rep0["units"] == ["res://tests/unit/test_n1_a.gd"]
    assert runplan.cleanup_harvest_dir and not runplan.cleanup_harvest_dir is None
    runplan.cleanup_harvest_dir(obs.harvest_dir)
    assert not harvest.exists(), "cleanup_harvest_dir 之后收割目录必须消失"

    # R6.3：csv_harvest_dir 覆盖路径带运行唯一子目录防并发碰撞
    override_dir = tmp_path / "custom_harvest"
    spec_ov = RunSpec(kind=RunKind.GUT_ASSERT, units=_SCRIPTS[:1], project_root=str(tmp_path),
                      data_needs=DataNeeds(need_csv_reads=True),
                      context={"csv_harvest_dir": str(override_dir)})
    obs_ov = runplan.execute_run(spec_ov, None, project_root=str(tmp_path), machine_snapshot=_ROOMY,
                                 adapters=RunAdapters(cold_batch_runner=_runner))
    assert obs_ov.harvest_dir.startswith(str(override_dir))
    assert len(Path(obs_ov.harvest_dir).parts) > len(override_dir.parts), "覆盖路径下应有运行唯一子目录"
    runplan.cleanup_harvest_dir(obs_ov.harvest_dir)

    # R6.2：坏 JSON 行按腿处理，不中止整波
    def _runner_bad_json(req, scripts, pre_run_hook_res=None):
        log_path = (req.env_extra or {}).get("GQT_CSV_READ_LOG", "")
        Path(log_path).write_text('{"good": 1}\n{broken}\n', encoding="utf-8")
        return _fake_res("passed", scripts, pass_n=len(scripts))

    obs_bad = runplan.execute_run(
        spec, RunOptions(parallelism=1), project_root=str(tmp_path), machine_snapshot=_ROOMY,
        adapters=RunAdapters(cold_batch_runner=_runner_bad_json))
    assert not obs_bad.csv_completed_scripts, "坏 JSON 行该腿不计入 completed"
    assert obs_bad.domain_evidence.get("csv_corrupt_paths"), "坏 JSON 行路径必须披露"


def test_n2_isolation_contract_fresh_passthrough_and_unsupported(tmp_path):
    """N2：fresh 真实透传（引擎一次性隔离 + 不覆盖 HOME）、未实现形态具名拒绝、I-16 优先。"""
    spec = _gut_spec(2)
    seen_isolation = []
    seen_env_keys = []

    def _runner(req, scripts, pre_run_hook_res=None):
        seen_isolation.append(req.isolation)
        seen_env_keys.append(set(req.env_extra or {}))
        return _fake_res("passed", scripts, pass_n=len(scripts))

    obs = runplan.execute_run(spec, RunOptions(channel="cold", parallelism=1, isolation="fresh"),
                              project_root="/nonexistent-proj", machine_snapshot=_ROOMY,
                              adapters=RunAdapters(cold_batch_runner=_runner))
    assert seen_isolation == ["fresh"], "effective.isolation=fresh 必须真实透传引擎"
    assert "HOME" not in seen_env_keys[0], "fresh 腿不得用 leg_env 覆盖引擎一次性 HOME/XDG"
    assert obs.plan_echo["isolation"] == "fresh"

    for iso in ("hardlink_cow", "slot_env"):
        with pytest.raises(RunPlanError) as ei:
            plan_run(_gut_spec(2), RunOptions(isolation=iso), machine_snapshot=_ROOMY)
        assert ei.value.reason_code == "unsupported_isolation", iso
    with pytest.raises(RunPlanError) as ei16:
        plan_run(RunSpec(kind=RunKind.GUT_ASSERT, units=_SCRIPTS[:2], mutates_workspace_inplace=True),
                 RunOptions(isolation="hardlink_cow"), machine_snapshot=_ROOMY)
    assert ei16.value.reason_code == "I-16", "I-16 写场景必须优先于 unsupported_isolation"


def test_n2_resident_session_reuse_csv_reroute_and_reps_passthrough(tmp_path):
    """N2：常驻会话组内跨腿复用（factory 恰 1 次）、CSV 需求自动改道冷通道披露、
    适配器腿按 ``leg.reps`` 透传。"""
    calls = {"factory": 0}
    sessions = []

    def _factory(**kw):
        calls["factory"] += 1
        sess = SimpleNamespace(dead=False, leg_timeout_s=kw["leg_timeout_s"],
                               workspace=SimpleNamespace(project_root=kw["project_root"]))
        sess.run = lambda req: _fake_res("passed", list(req.selection.scripts), pass_n=len(req.selection.scripts))
        sessions.append(sess)
        return sess

    spec = _gut_spec(3)
    obs = runplan.execute_run(
        spec, RunOptions(channel="resident", num_batches=3, parallelism=1),
        project_root="/nonexistent-proj", machine_snapshot=_ROOMY,
        adapters=RunAdapters(session_factory=_factory))
    assert calls["factory"] == 1, f"会话组内必须复用会话，实际开 {calls['factory']} 次"
    assert obs.execution_state == "completed" and set(obs.executed_scripts) == set(_SCRIPTS[:3])

    p_csv = plan_run(_gut_spec(2, csv=True), RunOptions(channel="resident"), machine_snapshot=_ROOMY)
    assert p_csv.effective["channel"] == "cold"
    assert any(r.get("code") == "resident_csv_env_fixed" for r in p_csv.reasons)

    reps_seen = []
    gh_spec = RunSpec(kind=RunKind.GHERKIN_PROBE, units=("f1",), data_needs=DataNeeds(probe_mode="attr"))

    def _run_leg_rec(request, leg, wave, timeout_s):
        reps_seen.append(leg.reps)
        return _fake_res("passed", [f"res://suite/{u}.gd" for u in leg.units],
                         pass_n=len(leg.units))

    ad = RunAdapters(gherkin_suite=SimpleNamespace(run_leg=_run_leg_rec))
    p_r = plan_run(gh_spec, RunOptions(reps=3), machine_snapshot=_ROOMY, adapters=ad)
    assert p_r.legs[0].reps == 3
    runplan.execute_run(gh_spec, RunOptions(reps=3), project_root="/nonexistent-proj",
                        machine_snapshot=_ROOMY, adapters=ad)
    assert reps_seen == [3], "适配器腿必须收到 leg.reps 透传"


def test_n5_repair_completed_state_and_partial_leg_reports():
    """N5：首轮超时 → 补跑全过 ⇒ execution_state=completed、not_run=[]；
    历史超时尝试保留在 leg_reports 的 partial 行。"""
    units = ["res://tests/unit/test_n5_a.gd", "res://tests/unit/test_n5_b.gd"]
    spec = _gut_spec(2)
    spec.units = tuple(units)
    calls = []

    def _runner(req, scripts, pre_run_hook_res=None):
        calls.append(tuple(scripts))
        if len(calls) == 1:
            return _fake_res("timeout", [], stdout=f"{units[0]}\n")
        return _fake_res("passed", scripts, pass_n=len(scripts))

    obs = runplan.execute_run(spec, None, machine_snapshot=_ROOMY,
                              adapters=RunAdapters(cold_batch_runner=_runner),
                              project_root="/nonexistent-proj")
    assert obs.not_run == [] and obs.execution_state == "completed"
    assert set(obs.executed_scripts) == set(units)
    partials = [r for r in obs.leg_reports if r["partial"]]
    assert partials and all(r["status"] == "timeout" for r in partials)
    fulls = [r for r in obs.leg_reports if not r["partial"]]
    assert fulls and all(r["status"] == "passed" for r in fulls)
    # M2 判别：行序=尝试时间序（整腿超时 A → 两半批 H1/H2 交错），每行 units 必须等于
    # 该次尝试实际提交的单元——旧对齐（results[i]↔attempt_units[i]）三行全错，此处逐行钉死。
    assert [(r["partial"], r["units"]) for r in obs.leg_reports] == [
        (True, list(units)),
        (False, [units[0]]),
        (False, [units[1]]),
    ], f"leg_reports 尝试单元与实际提交错位: {[(r['partial'], r['units']) for r in obs.leg_reports]}"


def test_r1_session_reuse_no_attr_r2_extras_leg_records_and_meta():
    """R1：不暴露 ``leg_timeout_s`` 的假会话仍复用（factory 恰 1 次）；重开计数在观测可见。
    R2：适配器 dict extras 合进领域证据、leg_records 在 collect_wave 可见、meta 补齐。"""
    from types import SimpleNamespace as SN
    factory_calls = {"n": 0}
    collected_wave = {}

    class _BareSession:
        """R1 判别关键：不暴露 ``leg_timeout_s`` 属性。"""
        def __init__(self, root):
            self.workspace = SN(project_root=root)
            self.dead = False
        def run(self, request):
            return _fake_res("passed", list(request.selection.scripts), pass_n=len(request.selection.scripts))
        def close(self):
            self.dead = True

    def _factory(**kw):
        factory_calls["n"] += 1
        return _BareSession(kw["project_root"])

    class _RecordingAdapter:
        def prepare_wave(self, request, plan):
            return {}
        def run_leg(self, request, leg, wave, timeout_s):
            return {"status": "passed", "rc": 0, "tail": "",
                    "executed_scripts": list(leg.units), "tests_ran": 2,
                    "verdicts": {"k1::test_a": "passed"},
                    "durations": {"d1": 5},
                    "custom_evidence": {"extra_key": True}}
        def collect_wave(self, request, wave, results):
            collected_wave.update({k: v for k, v in wave.items() if k == "leg_records"})
            collected_wave["collect_results"] = list(results)
            return {"verdicts": {"k1::test_a": "wave_override"},
                    "domain_evidence": {"from_collect": True}}

    meta_calls = []
    gh_spec = RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1", "k2"), project_root="/nonexistent-proj")
    gh_opts = RunOptions(channel="cold", parallelism=1, num_batches=2)
    ad = RunAdapters(gherkin_suite=_RecordingAdapter(),
                     on_unit_complete=lambda u, m: meta_calls.append(m))
    obs = runplan.execute_run(gh_spec, gh_opts, project_root="/nonexistent-proj",
                              machine_snapshot=_ROOMY, adapters=ad)

    # R2.2：collect_wave 时 wave["leg_records"] 可见且含 leg_id 与 results
    assert "leg_records" in collected_wave
    lr = collected_wave["leg_records"]
    assert len(lr) == 2 and all("leg" in r and "results" in r for r in lr)

    # R2.1：适配器 dict 额外键（verdicts/durations/custom_evidence）合进领域证据不丢失；
    #       波级 collect_wave 覆盖腿级同名键（verdicts 被覆盖为 wave_override）
    assert obs.domain_evidence.get("custom_evidence") == {"extra_key": True}
    assert obs.domain_evidence.get("from_collect") is True
    assert obs.domain_evidence.get("adapter_leg_extras")
    assert obs.verdicts.get("k1::test_a", {}).get("verdict") == "wave_override"

    # R2.3：on_unit_complete meta 含 batch_size 与 bail
    assert meta_calls and all("batch_size" in m and "bail" in m for m in meta_calls)
    assert all(m["batch_size"] == 1 for m in meta_calls)

    # R1：不暴露 leg_timeout_s 的假会话仍复用（factory 恰 1 次）
    r_spec = _gut_spec(3)
    r_obs = runplan.execute_run(
        r_spec, RunOptions(channel="resident", num_batches=3, parallelism=1),
        project_root="/nonexistent-proj", machine_snapshot=_ROOMY,
        adapters=RunAdapters(session_factory=_factory))
    assert factory_calls["n"] == 1, f"R1：会话组内必须复用（不开新会话），实际开 {factory_calls['n']} 次"
    assert r_obs.resident_session_reopens == 0
    assert r_obs.execution_state == "completed" and set(r_obs.executed_scripts) == set(_SCRIPTS[:3])

    # R1 判别分支：第一腿会话 run 后真死亡 → 第二腿必须重开恰 1 次并补齐执行
    #（旧断言 factory>=1 / reopens>=0 恒真，无判别力——现在钉死精确值）。
    factory_calls["n"] = 0

    class _DyingSession(_BareSession):
        def run(self, request):
            self.dead = True  # run 一次即死亡，逼出下一腿的死亡重开分支
            return super().run(request)

    def _dying_factory(**kw):
        factory_calls["n"] += 1
        return _DyingSession(kw["project_root"])

    r_obs2 = runplan.execute_run(
        r_spec, RunOptions(channel="resident", num_batches=2, parallelism=1),
        project_root="/nonexistent-proj", machine_snapshot=_ROOMY,
        adapters=RunAdapters(session_factory=_dying_factory))
    assert factory_calls["n"] == 2, f"第一腿死亡后必须重开恰 1 次，实际开 {factory_calls['n']} 次"
    assert r_obs2.resident_session_reopens == 1
    assert r_obs2.execution_state == "completed"
    assert set(r_obs2.executed_scripts) == set(_SCRIPTS[:3])

    # R1 第三分支（公开入口）：腿级超时变化 → 重开。预算(25s)小于腿超时且注入时钟逐次
    # 推进，第二腿剩余预算变小 → 腿级超时（腿超时与剩余预算取小）变小 → 必须重开恰 1 次，
    # 且两次开户收到的腿级超时不同。
    factory_calls["n"] = 0
    opened_timeouts = []
    tick = {"t": 0.0}

    def _timing_factory(**kw):
        factory_calls["n"] += 1
        opened_timeouts.append(int(kw["leg_timeout_s"]))
        sess = SN(dead=False, workspace=SN(project_root=kw["project_root"]))
        sess.run = lambda req: _fake_res("passed", list(req.selection.scripts), pass_n=1)
        sess.close = lambda: None
        return sess

    def _advancing_clock():
        tick["t"] += 1.0
        return tick["t"]

    t_obs = runplan.execute_run(
        r_spec, RunOptions(channel="resident", num_batches=2, parallelism=1, renew_budget_s=25),
        project_root="/nonexistent-proj", machine_snapshot=_ROOMY,
        adapters=RunAdapters(session_factory=_timing_factory, clock=_advancing_clock))
    assert factory_calls["n"] == 2, f"腿级超时变化必须重开恰 1 次，实际开 {factory_calls['n']} 次"
    assert t_obs.resident_session_reopens == 1
    assert len(opened_timeouts) == 2 and opened_timeouts[0] != opened_timeouts[1], \
        f"两次开户的腿级超时必须不同，实测 {opened_timeouts}"
    assert t_obs.execution_state == "completed" and set(t_obs.executed_scripts) == set(_SCRIPTS[:3])


def test_policy_branch_options_reps_timeout_factor_perf_plan_and_hints():
    from godot_qa_toolkit.gutexec import perf

    gh_probe_spec = RunSpec(kind=RunKind.GHERKIN_PROBE, units=("f1", "f2"),
                            data_needs=DataNeeds(probe_mode="attr"))
    ad = RunAdapters(probe_sink=object(), gherkin_suite=object(), mutation_protocol=object())
    assert plan_run(gh_probe_spec, RunOptions(reps=3, adaptive_reps=True), machine_snapshot=_ROOMY, adapters=ad).effective["reps"] == 3
    assert plan_run(gh_probe_spec, RunOptions(adaptive_reps=True), machine_snapshot=_ROOMY, adapters=ad).effective["reps"] == 1
    p_reps_gut = plan_run(_gut_spec(4), RunOptions(reps=4, adaptive_reps=True), machine_snapshot=_ROOMY)
    assert p_reps_gut.effective["reps"] == 1 and any(r["code"] == "reps_fixed_1" for r in p_reps_gut.reasons)

    m_spec = RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",), context={"baseline_elapsed_s": 500})
    p_m = plan_run(m_spec, RunOptions(timeout_factor=2.5), machine_snapshot=_ROOMY, adapters=ad)
    assert p_m.legs[0].timeout_s == 1251
    p_m0 = plan_run(RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",)), RunOptions(timeout_factor=2.5, bail=False),
                    machine_snapshot=_ROOMY, adapters=ad)
    assert p_m0.legs[0].timeout_s == 600 and p_m0.effective["bail"] is False

    pure_plan = perf.build_plan({"entry": "gut_run", "units": {"shard": 2}, "requested_jobs": 2, "timeout_s": 60},
                                _ROOMY, {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0})  # pin: implementation-behavior: 分支选项性能计划入参资源配额字典三项均为 0
    pure_plan["effective"]["reason"] = "jobs_cap"
    p_ip = plan_run(_gut_spec(6), RunOptions(parallelism=4), perf_plan=pure_plan, machine_snapshot=_TIGHT_MEM)
    assert p_ip.budget["source"] == "injected_plan"
    with pytest.raises(RunPlanError) as e1:
        plan_run(_gut_spec(4), RunOptions(perf_entry="no_such_entry"), machine_snapshot=_ROOMY)
    assert e1.value.reason_code == "invalid_perf_entry"
    with pytest.raises(RunPlanError) as e2:
        plan_run(_gut_spec(4), None, timeout_s=0, machine_snapshot=_ROOMY)
    assert e2.value.reason_code == "invalid_option"

    pf_p = plan_run(RunSpec(kind=RunKind.ENGINE_PREFLIGHT, units=()), None, machine_snapshot=_ROOMY,
                    adapters=RunAdapters(preflight=object()))
    assert pf_p.legs[0].units == ["preflight"]
    p_dup = plan_run(RunSpec(kind=RunKind.GUT_ASSERT, units=(_SCRIPTS[0], _SCRIPTS[0], _SCRIPTS[1])),
                     RunOptions(timeout_s=33), machine_snapshot=_ROOMY)
    assert any(r["code"] == "dedup_units" for r in p_dup.reasons) and p_dup.effective["timeout_s"] == 33
    for o in (RunOptions(num_batches=3), RunOptions(batch_size=4), RunOptions(gherkin_num_batches=2)):
        sp = gh_probe_spec if o.gherkin_num_batches else _gut_spec(8)
        plan_run(sp, o, machine_snapshot=_ROOMY, adapters=ad)


def test_execute_run_budget_modes_and_missing_wave_hooks_di(tmp_path):
    from contextlib import nullcontext
    from godot_qa_toolkit.gutexec import perf

    spec = _gut_spec(6)
    seen = []

    def _fake_cold(req, scripts, pre_run_hook_res=None):
        seen.append(req.timeout_s)
        return _fake_res("passed", scripts, pass_n=len(scripts))

    # 1) perf_plan_provider + 自定义 hold_factory 返回 None -> disclosure_for 回退分支
    pure = perf.build_plan({"entry": "gut_run", "units": {"shard": 2}, "requested_jobs": 2, "timeout_s": 60},
                           _ROOMY, {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0})  # pin: implementation-behavior: 预算模式分支资源配额字典数值均显式置为 0
    ad_prov = RunAdapters(cold_batch_runner=_fake_cold,
                          perf_plan_provider=lambda entry, r, snap: pure,
                          hold_factory=lambda p: nullcontext(None))
    o1 = runplan.execute_run(spec, RunOptions(parallelism=2), adapters=ad_prov, project_root=str(tmp_path))
    assert o1.perf["plan"]["entry"] == "gut_run" and len(seen) == o1.plan_echo["num_batches"]

    # 2) 直接注入 perf_plan + 自定义 hold_factory（记录进入退出）
    calls = []

    def _hf(plan):
        class _Ctx:
            def __enter__(self): calls.append(("enter", plan["entry"])); return None
            def __exit__(self, *a): calls.append(("exit", plan["entry"]))
        return _Ctx()

    o2 = runplan.execute_run(spec, RunOptions(parallelism=1), perf_plan=pure,
                             adapters=RunAdapters(cold_batch_runner=_fake_cold, hold_factory=_hf),
                             project_root=str(tmp_path))
    assert calls == [("enter", "gut_run"), ("exit", "gut_run")] and o2.execution_state == "completed"

    # 3) 无注入 snapshot/perf_plan -> 走真实 perf.lease_scope 官方单源（不拉引擎，假 runner）
    o3 = runplan.execute_run(spec, RunOptions(parallelism=1), adapters=RunAdapters(cold_batch_runner=_fake_cold),
                             project_root=str(tmp_path))
    assert o3.perf["plan"]["entry"] == "gut_run" and o3.plan_echo["parallelism"] == 1

    # 4) 领域 adapter 只实现 run_leg（无 prepare_wave / collect_wave）+ 合并顶层 durations
    class _OnlyRun:
        def run_leg(self, request, leg, wave, timeout_s):
            return _fake_res("passed", [f"res://suite/{u}.gd" for u in leg.units], pass_n=len(leg.units))

    gh = RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1", "k2"), project_root=str(tmp_path))
    o4 = runplan.execute_run(gh, None, machine_snapshot=_ROOMY, adapters=RunAdapters(gherkin_suite=_OnlyRun()),
                             project_root=str(tmp_path))
    assert o4.execution_state in ("completed", "partial")

    class _WithDurations(_OnlyRun):
        def collect_wave(self, request, wave, results):
            return {"probe_facts": {"t2l": {"a": [1]}}, "durations": {"9": 12}}

    ghp = RunSpec(kind=RunKind.GHERKIN_PROBE, units=("k1",), project_root=str(tmp_path))
    # N3：GHERKIN_PROBE 只要求 gherkin_suite（缺 probe_sink 不拦截、也从不调用它）。
    o5 = runplan.execute_run(ghp, None, machine_snapshot=_ROOMY,
                             adapters=RunAdapters(gherkin_suite=_WithDurations()),
                             project_root=str(tmp_path))
    assert o5.probe_facts["durations"] == {"9": 12}
    p_n3 = plan_run(ghp, None, machine_snapshot=_ROOMY, adapters=RunAdapters(gherkin_suite=object()))
    assert p_n3.budget.get("entry") in ("gherkin_shards", "gherkin_run")
    with pytest.raises(RunPlanError) as e_missing:
        runplan.execute_run(RunSpec(kind=RunKind.GUT_ASSERT, units=_SCRIPTS[:2], project_root=""), project_root="", machine_snapshot=_ROOMY,
                            adapters=RunAdapters(cold_batch_runner=_fake_cold), env={"GQT_MUTATION_JOBS_CAP": "1"})
    assert e_missing.value.reason_code == "missing_project_root"


def test_executor_public_helpers_and_repair_edge_branches(tmp_path):
    from godot_qa_toolkit.runplan.executor import (
        coerce_result, harvest_csv_log, leg_confirmed_units, run_with_repair,
    )

    r0 = _fake_res("passed", ["res://a.gd"])
    assert coerce_result(r0) is r0
    r1 = coerce_result({"status": "failed", "rc": 1})
    assert r1.status == "failed" and r1.tail == ""
    with pytest.raises(RunPlanError) as eb:
        coerce_result(123)
    assert eb.value.reason_code == "adapter_bad_result"

    assert harvest_csv_log(str(tmp_path / "x.jsonl"), False) == ([], [], True, [])
    assert harvest_csv_log(str(tmp_path / "missing.jsonl"), True)[1] == []
    good = tmp_path / "good.jsonl"
    good.write_text('{"identity": "a::t", "script": "res://a.gd"}\n'
                    '{"heartbeat": "u", "pid": 1}\n\n', encoding="utf-8")
    paths, rows, ok, corrupt = harvest_csv_log(str(good), True)
    assert ok and paths == [str(good)] and rows[0]["script"] == "res://a.gd" and corrupt == []
    # R8/§SPEC-061：文件在但零心跳行（空文件/无心跳证据）→ ok=False
    nohb = tmp_path / "no_hb.jsonl"
    nohb.write_text('{"identity": "a::t", "script": "res://a.gd"}\n', encoding="utf-8")
    assert not harvest_csv_log(str(nohb), True)[2], "无心跳行不算收割成功"
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert not harvest_csv_log(str(empty), True)[2], "空文件零心跳行 → ok=False"
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"broken":\n', encoding="utf-8")
    b_paths, b_rows, b_ok, b_corrupt = harvest_csv_log(str(bad), True)
    assert not b_ok and b_corrupt, "R6.2：坏 JSON 行按腿 ok=False + corrupt 路径披露"

    # 软拒绝第一次排队超时后重试成功
    n = {"i": 0}

    def _soft_then_ok(units, t_eff):
        n["i"] += 1
        if n["i"] == 1:
            return _fake_res("gate_wait_timeout", [])
        return _fake_res("passed", units, pass_n=len(units))

    rr = run_with_repair(["res://a.gd"], 30, _soft_then_ok, time.monotonic() + 100, time.monotonic)
    assert len(rr["results"]) == 1 and rr["not_run"] == [] and n["i"] == 2

    # 持续 engine_slot_denied -> soft_left 耗尽后如实记 not_run
    def _always_denied(units, t_eff):
        return _fake_res("engine_slot_denied", [])

    rr2 = run_with_repair(["a"], 30, _always_denied, time.monotonic() + 100, time.monotonic)
    assert rr2["not_run"][0]["reason"] == "engine_slot_denied"

    # 入口预算已耗尽 -> 不启动 runner
    rr3 = run_with_repair(["a"], 30, _always_denied, 10.0, lambda: 50.0)
    assert rr3["not_run"][0]["reason"] == "renew_budget_exhausted"

    # 回调只按完成单元触发一次且非插桩脚本面过滤已确认执行
    evs = []
    rr4 = run_with_repair(
        ["res://a.gd", "res://b.gd"], 30,
        lambda u, t: _fake_res("passed", u, pass_n=len(u)), time.monotonic() + 100, time.monotonic,
        on_unit_complete=lambda u, m: evs.append((u, m["channel"])))
    assert sorted(x[0] for x in evs) == ["res://a.gd", "res://b.gd"]

    assert leg_confirmed_units(["m1", "m2"], {"results": [_fake_res("passed", [])], "not_run": [{"unit": "m2"}]}, False) == ["m1"]
    sc_rep = {"results": [_fake_res("passed", ["s1"])], "not_run": [{"unit": "s4"}], "confirmed_partial": ["s3", "s2"]}
    assert leg_confirmed_units(["s1", "s2", "s3", "s4"], sc_rep, True) == ["s1", "s2", "s3"]

    r_le1 = RunResult(status="launch_error", rc=1, tail="", executed_scripts=["a"], evidence={"scripts_dropped": ["b"]})
    rr5 = run_with_repair(["a", "b"], 30, lambda u, t: r_le1, time.monotonic() + 100, time.monotonic)
    assert rr5["not_run"] == []
    r_le2 = RunResult(status="launch_error", rc=1, tail="", executed_scripts=[], evidence={})
    rr6 = run_with_repair(["a", "b"], 30, lambda u, t: r_le2, time.monotonic() + 100, time.monotonic)
    assert sorted(n["unit"] for n in rr6["not_run"]) == ["a", "b"]
