"""SEE-1802 Code 2B 判据（§SPEC-009/011/020 2B 部分）。

全部经公开入口触发（`cmd_gut_run` / `map_contract.refresh` /
`cmd_measure_map_update` / `cmd_gherkin` / `cli.main` / `run_gherkin_probe`
/ `perf.hold`），只 patch 公开名（`perf.ask` / `perf.sample_snapshot` /
`perf.record_prior_sample` / `perf.POLICY` / `map_contract.status` /
`gutrun.run_legs` / `gutrun.create_slot` / `gutrun.open_session` /
`gherkin.run.run_suite` / `gherkin.suite.compile_keys_auto_suite`）——
零新增私有 seam 引用（守 E4a 基线）。

RED 基点：`76d7787c`（2B 产品接入落地前）；GREEN：2B 交付头。
"""


from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest




from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.attrmap import map_contract
from godot_qa_toolkit.gutexec import perf

SNAP_TIGHT = {"sampled_at": 1.0, "mem_total_mib": 2048,
              "mem_available_mib": 256, "mem_available_source": "memavailable",
              "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
              "load1": 0.0, "load5": 0.0, "cores": 2}
# 双臂各 ≥1 包、无排队的夹紧快照（room ≥ base+1 包、CPU 权重 ≥ 1 包）。
SNAP_CLAMP = {"sampled_at": 1.0, "mem_total_mib": 16384,
              "mem_available_mib": 8000, "mem_available_source": "memavailable",
              "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
              "load1": 0.0, "load5": 0.0, "cores": 4}


def _stub_map_doc(monkeypatch, gut_project):
    """公开缝：默认路径放一张可装载的图文件 + load_map 返回过三断言的
    最小 doc（MapView 构造期只查 test_verdicts 在场/无 dropped/无 invalid）。"""
    map_file = gut_project / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text("{}")
    from godot_qa_toolkit.attrmap import map_source
    doc = {"test_verdicts": {}, "arms": {}}
    monkeypatch.setattr(map_source, "load_map", lambda path: dict(doc))
    return map_file


@pytest.fixture()
def gut_project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    tdir = proj / "tests" / "unit"
    tdir.mkdir(parents=True)
    for name in ("test_a.gd", "test_b.gd", "test_c.gd"):
        (tdir / name).write_text("extends SceneTree\n")
    return proj


def _stub_leg(status="passed"):
    return types.SimpleNamespace(
        status=status, tests_ran=2, pass_count=2, fail_count=0,
        elapsed_s=0.1, executed_scripts=[], evidence={}, failing_pairs=[],
        stdout="", stderr="")


def _stub_shard_runners(monkeypatch):
    """公开缝：gutrun 的腿执行面替身（零真实引擎）。"""
    import godot_qa_toolkit.gutrun as gutrun
    monkeypatch.setattr(gutrun, "run_legs",
                        lambda *a, **k: types.SimpleNamespace(
                            legs=[_stub_leg()]))

    class _Session:
        def close(self):
            pass

    monkeypatch.setattr(gutrun, "create_slot",
                        lambda root, kind: (str(Path(root) / ".slot"), {}))
    monkeypatch.setattr(gutrun, "open_session",
                        lambda ws, leg_timeout_s=60, env_extra=None:
                        _Session())


def _run_gut_run(monkeypatch, proj, jobs):
    import godot_qa_toolkit.gutrun as gutrun
    _stub_shard_runners(monkeypatch)
    # §SPEC-023 R2：直调处理器路径显式开命令作用域（公开缝，等价命令开始）
    perf.open_command_scope()
    try:
        args = types.SimpleNamespace(project_root=str(proj), tests=None,
                                     jobs=jobs, timeout=60)
        rc = gutrun.cmd_gut_run(args)
    finally:
        perf.close_command_scope()
    return rc


class TestGutRunPerfEntry:
    """① gut run：--jobs 受动态上限封顶并披露、--jobs 1 恒 1、
    summary.perf 落点、plan.jobs_requested 原始保留。"""

    def test_explicit_jobs_clamped_and_disclosed(self, monkeypatch, capsys,
                                                 gut_project):
        rc = _run_gut_run(monkeypatch, gut_project, 999)
        out = json.loads(capsys.readouterr().out)
        assert rc == 0
        summary = out["summary"]
        assert "perf" in summary, summary.keys()
        eff = summary["perf"]["plan"]["effective"]
        assert eff["requested"] == 999
        assert eff["granted"] < 999 and eff["clamped"] is True
        assert eff["granted"] >= 1
        assert summary["plan"]["jobs_requested"] == 999
        # 片数 = min(计划宽, 脚本数)（3 个脚本夹在片数上）
        assert summary["concurrency"]["shard_count"] == min(eff["granted"], 3)
        assert summary["perf"]["actual"]["granted"] == eff["granted"]

    def test_jobs_one_stays_one(self, monkeypatch, capsys, gut_project):
        rc = _run_gut_run(monkeypatch, gut_project, 1)
        out = json.loads(capsys.readouterr().out)
        assert rc == 0
        summary = out["summary"]
        assert summary["concurrency"]["shard_count"] == 1
        assert len(summary["plan"]["shards"]) == 1
        assert summary["perf"]["plan"]["effective"]["granted"] == 1

    def test_budget_refused_named_envelope(self, monkeypatch, capsys,
                                           gut_project):
        import godot_qa_toolkit.gutrun as gutrun
        _stub_shard_runners(monkeypatch)

        def _boom(request):
            raise perf.BudgetWaitTimeoutError(
                "queue full", cap_s=1.0, source="test")

        monkeypatch.setattr(perf, "ask", _boom)
        args = types.SimpleNamespace(project_root=str(gut_project),
                                     tests=None, jobs=2, timeout=60)
        rc = gutrun.cmd_gut_run(args)
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["ok"] is False
        assert out["failures"][0]["reason"] == "budget_wait_timeout"


class TestMapUpdatePerfEntry:
    """②④ map-update：env 大值不绕过（生效宽被钳、来源串不变）、
    already_fresh 零额度、预算具名信封（旧图字节不变）。"""

    def test_env_width_clamped_source_unchanged(self, monkeypatch, capsys,
                                                gut_project, tmp_path):
        _stub_map_doc(monkeypatch, gut_project)
        monkeypatch.setenv("GQT_MAP_SHARD_WIDTH", "999")
        monkeypatch.setenv("GQT_MAP_GHERKIN_SHARDS", "999")
        snap = dict(SNAP_CLAMP)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        from godot_qa_toolkit.attrmap import ledger_entry as le
        st_calls = {"n": 0}

        def _fs(root, *a, **k):
            st_calls["n"] += 1
            fresh = st_calls["n"] > 2
            return {"present": True, "fresh": fresh, "factors": []}

        def _rl(root, files=None, timeout_s=None, renew_budget_s=None, **kw):
            sw_eff = kw.get("shard_width")
            gs_eff = kw.get("gherkin_shards")
            src_sw = map_contract.resolve_map_shard_width(None)[1]
            src_gs = map_contract.resolve_map_gherkin_shards(None)[1]
            return {"fresh": True, "already_fresh": False,
                    "parallelism": {"shard_width": sw_eff, "shard_width_source": src_sw,
                                    "gherkin_shards": gs_eff, "gherkin_shards_source": src_gs}}

        monkeypatch.setattr(le, "freshness_state", _fs)
        monkeypatch.setattr(le, "refresh_ledger", _rl)
        outcome = map_contract.refresh(str(gut_project), [],
                                       timeout_s=60)
        parallelism = outcome["parallelism"]
        resolved_src = map_contract.resolve_map_shard_width(None)[1]
        assert parallelism["shard_width_source"] == resolved_src
        assert parallelism["shard_width"] == 1
        assert parallelism["gherkin_shards"] == 1
        assert outcome["perf"]["plan"]["effective"]["clamped"] is True

    def test_already_fresh_never_asks_perf(self, monkeypatch, gut_project):
        _stub_map_doc(monkeypatch, gut_project)
        from godot_qa_toolkit.attrmap import ledger_entry as le
        monkeypatch.setattr(le, "freshness_state",
                            lambda root, *a, **k: {"present": True, "fresh": True, "factors": []})
        calls = []

        def _spy(request):
            calls.append(request)
            return perf.ask(request)

        monkeypatch.setattr(perf, "ask", _spy)
        outcome = map_contract.refresh(str(gut_project), [], timeout_s=60)
        assert outcome["already_fresh"] is True
        assert calls == []

    def test_budget_refused_named_envelope_bytes_unchanged(self, monkeypatch,
                                                           capsys,
                                                           gut_project):
        from godot_qa_toolkit.cli_measure_map import cmd_measure_map_update
        map_file = gut_project / ".qa-cache" / "attribution-map.json"
        map_file.parent.mkdir(parents=True, exist_ok=True)
        map_file.write_text('{"kept": true}')

        def _boom(request):
            raise perf.BudgetUnavailableError("no ledger")

        monkeypatch.setattr(perf, "ask", _boom)
        args = types.SimpleNamespace(
            project_root=str(gut_project), timeout=60, renew_budget=None,
            shard_width=None, gherkin_shards=None)
        rc = cmd_measure_map_update(args)
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["ok"] is False
        assert out["failures"][0]["reason"] == "budget_unavailable"
        assert map_file.read_text() == '{"kept": true}'


class TestGherkinBudgetEnvelope:
    """③ gherkin run：预算具名信封（exit 1、单 JSON、reason 短码）与
    CLI 统一入口门的同型出口。"""

    def _gherkin_args(self, gut_project):
        return types.SimpleNamespace(
            gherkin_command="run", key="k", directory=None,
            project_root=str(gut_project), timeout=60, worker=None,
            suite_dir=None, gherkin_probe_keys=None)

    def test_budget_refused_named_envelope(self, monkeypatch, capsys,
                                           gut_project):
        import godot_qa_toolkit.cli_gherkin as cli_gherkin
        import godot_qa_toolkit.gherkin.run as ghrun

        # §SPEC-023 新驱动：租约下沉核心入口后，预算失败由核心入口上抛
        # BudgetWaitTimeoutError（原驱动为处理器内 perf.ask 打桩），CLI
        # 出口翻译到具名信封的路径不变。
        def _boom_run_suite(*a, **k):
            raise perf.BudgetWaitTimeoutError(
                "queue full", cap_s=1.0, source="test")

        monkeypatch.setattr(ghrun, "run_suite", _boom_run_suite)
        rc = cli_gherkin.cmd_gherkin(self._gherkin_args(gut_project))
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["failures"][0]["reason"] == "budget_wait_timeout"

    def test_cli_entry_gate_named_envelope(self, monkeypatch, capsys,
                                           gut_project):
        import godot_qa_toolkit.gherkin.run as ghrun
        monkeypatch.setattr(ghrun, "run_suite",
                            lambda *a, **k: {"tool": "gherkin", "ok": True,
                                             "summary": {}, "failures": []})

        def _boom(request):
            raise perf.BudgetUnavailableError("no ledger")

        monkeypatch.setattr(perf, "ask", _boom)
        rc = cli_mod.main(["gherkin", "run", "--key", "k",
                           "--project-root", str(gut_project),
                           "--timeout", "60"])
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["ok"] is False
        assert out["failures"][0]["reason"] == "budget_unavailable"


class TestOptionalEngineSkip:
    """④ G4 漏斗消费：第 2 并发引擎 extra 补额被拒 → gherkin 成本探针
    跳过并具名披露（skipped_reason），不影响测试判定语义。"""

    def test_probe_skipped_when_extra_denied(self, monkeypatch,
                                             gut_project):
        import godot_qa_toolkit.gherkin.suite as suite
        from godot_qa_toolkit.gherkin.suite import SuiteError
        monkeypatch.setattr(suite, "compile_keys_auto_suite",
                            lambda *a, **k: (_ for _ in ()).throw(
                                SuiteError("stub-compile-fail")))
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)
        plan = {"schema": perf.PERF_SCHEMA, "decision": "run",
                "entry": "measure_run", "mode": "dynamic",
                "run": {"pool": {"max_workers": 1, "ceiling": 1},
                        "shards": None, "arms_parallel": False,
                        "engine_slots": 0,
                        "process": {"oom_score_adj": 500}},
                "effective": {"now": 1, "granted": 1, "requested": 1,
                              "clamped": False, "reason": None},
                "limits": {"wait_s": 1, "gate_wait_s": 1, "wait_source": "t"},
                "replan": {"interval_s": 30, "grow_dwell_s": 60},
                "quota": {"mem_mib": 1, "cpu_weight": 1, "reserve_mib": 1,  # pin: implementation-behavior: 额外配额被拒跳过探针场景配额全设最小值 1
                          "cpu_cap_weight": 1},
                "telemetry": {"sampled_at": 1.0, "ttl_s": 1.0,
                              "mem_total_mib": 2048,
                              "mem_available_mib": 256,
                              "reserve_mib": 1, "load1": 0.0, "load5": 0.0,
                              "cores": 2, "cpu_cap_weight": 1,
                              "cgroup_mem_max_mib": None,
                              "cgroup_headroom_mib": None}}
        perf.validate_plan(plan)
        with perf.hold(plan):
            probe = suite.run_gherkin_probe(str(gut_project), ["k"],
                                            timeout_s=30)
        assert probe.get("skipped_reason") == "extra_engine_denied", probe
        assert probe["suite_ok"] is False
