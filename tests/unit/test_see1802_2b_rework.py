"""SEE-1802 2B 返修判据（Leader 首核高 1–5 / 中 1–3）。

全部经公开入口触发、只 patch 公开名——零新增私有 seam 引用（E4a）。
RED 基点：`62fd1dfc`；GREEN：本轮返修交付头。
"""

from __future__ import annotations

import json
import os
import sys
import types
from pathlib import Path

import pytest

sys_path = str(Path(__file__).parent.parent.parent / "src")
if sys_path not in sys.path:
    sys.path.insert(0, sys_path)

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.attrmap import map_contract
from godot_qa_toolkit.gutexec import perf

SNAP_TIGHT = {"sampled_at": 1.0, "mem_total_mib": 16384,
              "mem_available_mib": 800, "mem_available_source": "memavailable",
              "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
              "load1": 0.0, "load5": 0.0, "cores": 2}


def _leases_count():
    try:
        return len(os.listdir(os.path.join(perf.budget_root(), "leases")))
    except OSError:
        return 0


def _gut_project(tmp_path, with_gut=True):
    proj = tmp_path / "proj"
    if with_gut:
        (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    return proj


def _stub_gut_shards(monkeypatch):
    import godot_qa_toolkit.gutrun as gutrun
    leg = types.SimpleNamespace(status="passed", tests_ran=1, pass_count=1,
                                fail_count=0, elapsed_s=0.1,
                                executed_scripts=[], evidence={},
                                failing_pairs=[], stdout="", stderr="")
    monkeypatch.setattr(gutrun, "run_legs",
                        lambda *a, **k: types.SimpleNamespace(legs=[leg]))

    class _Session:
        def close(self):
            pass

    monkeypatch.setattr(gutrun, "create_slot",
                        lambda root, kind: (str(Path(root) / ".slot"), {}))
    monkeypatch.setattr(gutrun, "open_session",
                        lambda ws, leg_timeout_s=60, env_extra=None:
                        _Session())


class TestHigh1EntryLeaseLeak:
    """高 1：CLI 入口门预检早退不得泄漏已 acquire 的租约（finally 兜底
    释放），后续命令立即可批。"""

    def test_preflight_exit_releases_lease(self, monkeypatch, capsys,
                                           tmp_path):
        proj = _gut_project(tmp_path, with_gut=False)  # 缺 GUT → 早退
        rc = cli_mod.main(["gut", "run", "--project-root", str(proj),
                           "--timeout", "60"])
        out = json.loads(capsys.readouterr().out)
        assert rc == 1 and out["failures"][0]["reason"] == "gut_missing"
        assert _leases_count() == 0, "入口租约在预检早退后泄漏"

    def test_next_command_not_starved(self, monkeypatch, capsys, tmp_path):
        proj = _gut_project(tmp_path, with_gut=False)
        cli_mod.main(["gut", "run", "--project-root", str(proj),
                      "--timeout", "60"])
        capsys.readouterr()
        proj2 = _gut_project(tmp_path / "b", with_gut=True)
        _stub_gut_shards(monkeypatch)
        rc = cli_mod.main(["gut", "run", "--project-root", str(proj2),
                           "--timeout", "60"])
        out = json.loads(capsys.readouterr().out)
        reason = (out.get("failures") or [{}])[0].get("reason")
        assert reason != "budget_wait_timeout", \
            "泄漏租约导致后续命令自我饿死（排队超时）"
        assert rc in (0, 1)


class TestHigh2EngineCreditExtra:
    """高 2：引擎门 credit 耗尽走 extra 补额短等让路（EngineSlotDenied），
    绝不裸抛 BudgetWaitTimeoutError；无外层租约的引擎腿也受预算约束
    （独立短租约兜底，不直通）。"""

    def _run_plan(self, monkeypatch, engine_slots):
        snap = {"sampled_at": 1.0, "mem_total_mib": 262144,
                "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        plan = perf.ask({"entry": "measure_run",
                         "units": {"gut_shard": 2, "gherkin_shard": 2},
                         "requested_jobs": 2, "timeout_s": 60,
                         "project_root": "/p"})
        plan["run"]["engine_slots"] = engine_slots
        plan["limits"]["gate_wait_s"] = 0.2
        return plan

    def test_credit_exhausted_denies_softly(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        plan = self._run_plan(monkeypatch, engine_slots=0)
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)

        class _StubGate:
            def __init__(self, root, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        gate_cls = perf.engine_gate("cold", _StubGate)
        with pytest.raises(EngineSlotDenied):
            with perf.hold(plan):
                with gate_cls("/p", wait_timeout_s=0.2):
                    pass

    def test_no_outer_window_still_budgeted(self, monkeypatch, tmp_path):
        class _StubGate:
            def __init__(self, root, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        gate_cls = perf.engine_gate("cold", _StubGate)
        before = _leases_count()
        with gate_cls("/p"):
            assert _leases_count() >= before + 1, \
                "无外层租约的引擎腿不受预算约束（直通）"
        assert _leases_count() == before


def _worker_probe(_item=None):
    """fork worker 内执行（模块级可 pickle）：探测会话栈与本地 credit。"""
    from godot_qa_toolkit.gutexec import perf as _p
    top = _p.top_plan()
    acquire = getattr(_p, "session_resident_slot_acquire", None)
    credit = "unknown"
    if acquire is not None:
        handle = acquire()
        if isinstance(handle, dict) and handle.get("local"):
            credit = "local"
        elif isinstance(handle, dict):
            credit = "extra"
        else:
            credit = "slot"
        _p.session_resident_slot_release(handle)
    return {"entry": (top or {}).get("entry"), "credit": credit}


def _worker_window_credit_probe(plan):
    """fork worker 内执行（模块级可 pickle）：worker_init 基础份额 1 经
    零借出窗口进出后，借出必须仍走本地信用（下限注入会吞掉份额）。"""
    from godot_qa_toolkit.gutexec import perf as _p
    _p.reset_snapshot_cache()
    with _p.hold(plan):
        pass
    try:
        handle = _p.session_resident_slot_acquire()
    except Exception as exc:  # 具名拒配（EngineSlotDenied）即份额丢失信号
        return {"phase": "acquire", "exc": type(exc).__name__,
                "detail": str(exc)[:120]}
    credit = ("local" if isinstance(handle, dict) and handle.get("local")
              else "extra")
    _p.session_resident_slot_release(handle)
    return {"phase": "ok", "credit": credit}


class TestHigh3WorkerStateClean:
    """高 3：fork worker 不继承父会话状态——top_plan 为 None、本地
    credit 重置为 1 份。"""

    def test_fork_worker_clean_state(self, monkeypatch, tmp_path):
        from concurrent.futures import ProcessPoolExecutor
        snap = {"sampled_at": 1.0, "mem_total_mib": 262144,
                "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        plan = perf.ask({"entry": "mutation",
                         "units": {"pool_worker": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "project_root": "/p"})
        with perf.hold(plan) as h:
            pool = h.pool(ProcessPoolExecutor)
            try:
                seen = pool.submit(_worker_probe).result(timeout=120)
            finally:
                pool.shutdown(wait=True)
        assert seen["entry"] is None, \
            f"fork worker 继承父会话栈: {seen}"
        assert seen["credit"] == "local", \
            f"worker 本地 credit 未重置为 1 份: {seen}"


class TestHighAExtraPath:
    """高 A：无外层窗口补额恰 1 份短租约、统一 EngineSlotDenied 软让路
    （真实 cold.run_once 链路，V5 镜像）；冷腿内租约不双扣。"""

    def test_no_window_cold_single_lease_soft_denial(self, monkeypatch,
                                                     tmp_path):
        from godot_qa_toolkit.gutexec import cold as cold_mod
        from godot_qa_toolkit.gutexec.types import RunRequest, Selection
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        (tmp_path / "addons" / "gut").mkdir(parents=True)
        (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        extra_asks: list = []
        real_ask = perf.ask

        def _spy_ask(request):
            if (request.get("entry") == "extra_engine"
                    and not request.get("preview")):
                extra_asks.append(1)
            return real_ask(request)

        monkeypatch.setattr(perf, "ask", _spy_ask)
        req = RunRequest(project_root=str(tmp_path), timeout_s=30,
                         selection=Selection(tests_glob=None),
                         script="res://probe.gd", gate_root=str(tmp_path),
                         label="canary")
        result = cold_mod.run_once(req)
        assert result.status == "engine_slot_denied", \
            f"冷腿未走软让路: status={result.status} tail={result.tail[-160:]}"
        assert extra_asks == [1], \
            f"补额路径 acquire 次数应为恰 1 次: {len(extra_asks)}"
        assert _leases_count() == 0

    def test_extra_denial_wait_bounded(self, monkeypatch, tmp_path):
        """无外层窗口补额拒绝的等待上界 ≤ extra 短等口径（不改全局 cap）。"""
        import time as _time
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        bound = float(perf.POLICY["extra_engine_wait_s"])
        t0 = _time.monotonic()
        with pytest.raises(EngineSlotDenied):
            perf.session_resident_slot_acquire(str(tmp_path))
        elapsed = _time.monotonic() - t0
        assert elapsed <= bound + 5.0, \
            f"补额拒绝等待 {elapsed:.1f}s 超出短等上界 {bound}s"


class TestHighCCreditConservation:
    """高 C：credit 严格守恒——借出未还遇窗口撤回计负对冲，归还后净
    归零；无窗口冷腿不得白嫖残留 credit。"""

    def test_borrow_close_return_nets_zero(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        snap8 = {"sampled_at": 1.0, "mem_total_mib": 262144,
                 "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                 "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                 "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap8))
        perf.reset_snapshot_cache()
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 2, "timeout_s": 30,
                         "project_root": str(tmp_path)})
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        handles = []
        with perf.hold(plan) as h:
            for _ in range(2):
                handles.append(perf.resident_slot_acquire())
            # 2 份借出未还时窗口撤回（with 退出）→ 内部计数 -2
        for handle in handles:
            perf.resident_slot_release(handle)  # 归还 2 → 净 0
        # 净 0（无残留免费 credit）→ 无窗口冷腿不得白嫖本地 credit：
        # 紧快照下必须走补额软让路（基点截断残留 2 → 本地免费通过）

        class _StubGate:
            def __init__(self, root, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        gate_cls = perf.engine_gate("cold", _StubGate)
        with pytest.raises(EngineSlotDenied):
            with gate_cls(str(tmp_path)):
                pass

    def _ask_plan(self, monkeypatch, request, engine_slots=None):
        """ample 快照下取计划租约，随后切紧快照 + 短等 POLICY（文件既有约定）。"""
        snap8 = {"sampled_at": 1.0, "mem_total_mib": 262144,
                 "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                 "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                 "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap8))
        perf.reset_snapshot_cache()
        plan = perf.ask(dict(request, project_root="/p"))
        if engine_slots is not None:
            plan["run"]["engine_slots"] = engine_slots
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        return plan

    def test_worker_base_share_survives_zero_borrow_window(
            self, monkeypatch, tmp_path):
        """目标② K1a：worker_init 基础份额 1 在窗口零借出进出后仍为 1
        （下限注入 max(pool, S) 会在退出扣回时把它吞成 0）。"""
        from concurrent.futures import ProcessPoolExecutor
        plan = self._ask_plan(
            monkeypatch,
            {"entry": "gut_run", "units": {"shard": 2},
             "requested_jobs": 2, "timeout_s": 30},
            engine_slots=2)
        with perf.hold(plan) as h:
            pool = h.pool(ProcessPoolExecutor)
            try:
                seen = pool.submit(_worker_window_credit_probe,
                                   plan).result(timeout=120)
            finally:
                pool.shutdown(wait=True)
        assert seen == {"phase": "ok", "credit": "local"}, \
            f"worker 基础份额被窗口吞掉（借出未走本地信用）: {seen}"

    def test_nested_inner_window_leaves_outer_credit_intact(
            self, monkeypatch, tmp_path):
        """目标③ K1b：外层借出未还时内层不同计划小窗口零借出进出，
        外层剩余可用本地 credit 不变（下限注入会让内层退出白扣 1 份）。"""
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        plan_outer = self._ask_plan(
            monkeypatch,
            {"entry": "gut_run", "units": {"shard": 2},
             "requested_jobs": 2, "timeout_s": 30},
            engine_slots=2)
        plan_inner = self._ask_plan(
            monkeypatch,
            {"entry": "gherkin_run", "units": {"engine": 1},
             "requested_jobs": 1, "timeout_s": 30},
            engine_slots=1)
        handles = []
        try:
            with perf.hold(plan_outer):
                first = perf.resident_slot_acquire()
                assert first.get("local") is True, \
                    f"外层借出前提不成立: {first}"
                handles.append(first)
                with perf.hold(plan_inner):
                    pass
                try:
                    second = perf.resident_slot_acquire()
                except EngineSlotDenied:
                    pytest.fail(
                        "内层小窗口吞掉外层可用本地 credit（K1b）")
                handles.append(second)
                assert second.get("local") is True, \
                    f"外层剩余借出走了补额而非本地 credit: {second}"
        finally:
            for handle in reversed(handles):
                perf.resident_slot_release(handle)

    def test_new_window_credits_only_beyond_outstanding_borrow(
            self, monkeypatch, tmp_path):
        """目标① K1c：窗外借出未还（净 -1 负债）时新窗口本地免费
        credit 只多出 max(0, S−未还)=1 份，不得洗白负债（下限注入
        max(-1, S) 会直接抬成满额 2 份）。"""
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        plan_a = self._ask_plan(
            monkeypatch,
            {"entry": "gut_run", "units": {"shard": 2},
             "requested_jobs": 2, "timeout_s": 30},
            engine_slots=2)
        plan_b = self._ask_plan(
            monkeypatch,
            {"entry": "gut_run", "units": {"shard": 2},
             "requested_jobs": 2, "timeout_s": 30},
            engine_slots=2)
        handles = []
        free_local = 0
        try:
            with perf.hold(plan_a):
                first = perf.resident_slot_acquire()
                assert first.get("local") is True, \
                    f"窗外借出前提不成立: {first}"
                handles.append(first)
            with perf.hold(plan_b):
                for _ in range(2):
                    try:
                        handle = perf.resident_slot_acquire()
                    except EngineSlotDenied:
                        break
                    handles.append(handle)
                    if not handle.get("local"):
                        break
                    free_local += 1
        finally:
            for handle in reversed(handles):
                perf.resident_slot_release(handle)
        assert free_local == 1, \
            (f"新窗口本地免费 credit 应恰为 max(0, 2-1)=1 份，"
             f"实测 {free_local} 份（未还负债被新窗口洗白）")


class TestHigh4SessionCredit:
    """高 4（返修 R3）：常驻额度走统一 credit 池——直接驱动产品
    `WorkerSession` 真实入口：会话借出后同池冷腿走补额/让路；
    `_stop_engine` 归还后冷腿恢复本地通过。"""

    def test_resident_session_holds_credit_until_stop(self, monkeypatch,
                                                      tmp_path):
        from godot_qa_toolkit.gutexec.perf import EngineSlotDenied
        from godot_qa_toolkit.gutexec.resident import WorkerSession, \
            WorkerLegResult
        snap8 = {"sampled_at": 1.0, "mem_total_mib": 262144,
                 "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                 "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                 "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap8))
        perf.reset_snapshot_cache()
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 30,
                         "project_root": str(tmp_path)})
        tight = dict(SNAP_TIGHT)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.05)

        session = WorkerSession(slot_root=str(tmp_path / "slot"),
                                project_root=str(tmp_path / "proj"),
                                kind="linux")

        def _fake_leg(*a, **k):
            return WorkerLegResult(leg=(a[0] if a else 0))

        monkeypatch.setattr(session, "_run_leg_gated", _fake_leg)

        class _StubGate:
            entered = False

            def __init__(self, root, **kw):
                pass

            def __enter__(self):
                self.entered = True
                return self

            def __exit__(self, *exc):
                return False

        # 首腿：外层窗口注入份额，会话借出唯一本地 credit（统一池）
        with perf.hold(plan) as h:
            res = session.run_leg(0, "res://t.gd", "sha", [], None)
            assert not res.fatal, getattr(res, "fatal_reason", None)
            # 同池已耗尽：冷腿只能走补额 → 紧快照下软让路
            gate_cls = perf.engine_gate("cold", _StubGate)
            with pytest.raises(EngineSlotDenied):
                with gate_cls(str(tmp_path)):
                    pass
            # _stop_engine 归还：同池份额恢复 → 冷腿本地通过
            session._stop_engine()
            with gate_cls(str(tmp_path)) as g:
                assert g.entered is True


class TestHigh5PriorRoundtrip:
    """高 5（读侧闭环核查）：先验桶写 ≥4 样本 → 同条件 ask 读到抬价。"""

    def test_prior_bucket_roundtrip(self, tmp_path, monkeypatch):
        root = str(tmp_path / "proj")
        for _ in range(4):
            perf.record_prior_sample("pool_worker", 6000,
                                     binary_kind="unknown",
                                     channel="unknown", project_root=root)
        snap = {"sampled_at": 1.0, "mem_total_mib": 262144,
                "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                "cores": 8}
        plan = perf.ask({"entry": "mutation",
                         "units": {"pool_worker": 4},
                         "requested_jobs": 4, "timeout_s": 60,
                         "project_root": root, "snapshot": dict(snap)})
        prices = (plan.get("_perf_request") or {}).get("prior_prices") or {}
        assert prices.get("pool_worker", 0) > 5376, \
            f"先验桶写读闭环失败: {prices}"


class TestMed1GherkinEnvelope:
    """中 1：gherkin run --key 成功路径 perf 落 summary.perf（信封顶层
    无多余 perf 键）。"""

    def test_run_key_perf_in_summary(self, monkeypatch, capsys, tmp_path):
        import godot_qa_toolkit.cli_gherkin as cli_gherkin
        import godot_qa_toolkit.gherkin.run as ghrun
        from godot_qa_toolkit.gutexec import perf

        def _fake_run_suite(*a, **k):
            # §SPEC-023 新驱动：核心入口经 perf 登记单点投影（原驱动为
            # 处理器 _gherkin_perf_block 手工拼 summary——已下沉删除）。
            perf.note_command_perf_block(
                {"schema": "gqt-perf-plan/1", "plan": {}, "actual": {}})
            return {"tool": "gherkin", "ok": True,
                    "summary": {"cases": 1}, "failures": []}

        monkeypatch.setattr(ghrun, "run_suite", _fake_run_suite)
        args = types.SimpleNamespace(
            gherkin_command="run", key="k", directory=None,
            project_root=str(tmp_path), timeout=60, worker=None,
            suite_dir=None, gherkin_probe_keys=None)
        rc = cli_gherkin.cmd_gherkin(args)
        out = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert "perf" in out["summary"], "summary.perf 缺失"
        assert "perf" not in out, "信封顶层出现未批准 perf 键"


class TestMed2BudgetEnvelope:
    """中 2：直调命令处理器预算失败具名信封（exit 1、短码）。"""

    def test_measure_run_budget_envelope(self, monkeypatch, capsys, tmp_path):
        import godot_qa_toolkit.cli_measure_run as cmr
        from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError
        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "a.gd").write_text("func f():\n\tpass\n")
        recipe = proj / "recipe.json"
        recipe.write_text("{}")

        def _ok_recipe(r):
            return True, None

        import godot_qa_toolkit.measurement.recipe as recipe_mod
        monkeypatch.setattr(recipe_mod, "verify_recipe", _ok_recipe)

        def _boom(*a, **k):
            raise BudgetUnavailableError("no ledger")

        import godot_qa_toolkit.measurement.orchestrator as orch
        monkeypatch.setattr(orch, "run_measurement", _boom)
        args = types.SimpleNamespace(
            project_root=str(proj), roots=[str(proj)], out=str(tmp_path / "r.json"),
            recipe=str(recipe), timeout=60, arms_parallel=False,
            shard_width=None, gherkin_shards=None, gherkin_probe_keys=None,
            stability_baseline=None, shard_log_dir=None,
            gherkin_repeats=3, gherkin_adaptive=False,
            evidence_dir=None, baseline_failures=None,
            intolerant_tests=None, test_attribution=False,
            attribution_out=None, attribution_causal=False)
        try:
            rc = cmr.cmd_measure_run(args)
        except BudgetUnavailableError as e:
            pytest.fail(f"预算异常裸抛未具名化: {e}")
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["failures"][0]["reason"] == "budget_unavailable"

    def test_measure_diagnose_budget_envelope(self, monkeypatch, capsys,
                                              tmp_path):
        import godot_qa_toolkit.cli_measure_run as cmr
        from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError
        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "a.gd").write_text("func f():\n\tpass\n")
        recipe = proj / "recipe.json"
        recipe.write_text("{}")

        def _ok_recipe(r):
            return True, None

        import godot_qa_toolkit.measurement.recipe as recipe_mod
        monkeypatch.setattr(recipe_mod, "verify_recipe", _ok_recipe)

        def _boom(*a, **k):
            raise BudgetUnavailableError("no ledger")

        import godot_qa_toolkit.measurement.diagnose as diag
        monkeypatch.setattr(diag, "run_measurement_diagnose", _boom)
        args = types.SimpleNamespace(
            project_root=str(proj), roots=[str(proj)], out=str(tmp_path / "d.json"),
            recipe=str(recipe), timeout=60, features="k")
        try:
            rc = cmr.cmd_measure_diagnose(args)
        except BudgetUnavailableError as e:
            pytest.fail(f"预算异常裸抛未具名化: {e}")
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["failures"][0]["reason"] == "budget_unavailable"


class TestMed3NestedNoDoubleCharge:
    """中 3：外层租约窗口内的地图续新可重入（不新增账本租约）。"""

    def test_refresh_inside_window_no_new_lease(self, monkeypatch, tmp_path):
        proj = tmp_path / "proj"
        (proj / ".qa-cache").mkdir(parents=True)
        (proj / ".qa-cache" / "attribution-map.json").write_text("{}")
        from godot_qa_toolkit.attrmap import map_source
        doc = {"test_verdicts": {}, "arms": {}}
        monkeypatch.setattr(map_source, "load_map", lambda p: dict(doc))
        states = iter([{"fresh": False}, {"fresh": True}])
        monkeypatch.setattr(map_contract, "status",
                            lambda root, files: next(states))
        snap = {"sampled_at": 1.0, "mem_total_mib": 262144,
                "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        plan = perf.ask({"entry": "measure_run",
                         "units": {"gut_shard": 2, "gherkin_shard": 2},
                         "requested_jobs": 2, "timeout_s": 60,
                         "project_root": str(proj)})
        before = _leases_count()
        with perf.hold(plan):
            outcome = map_contract.refresh(str(proj), [], timeout_s=60)
            after = _leases_count()
        assert outcome.get("fresh") is True
        assert after == before, \
            f"外层窗口内地图续新新增租约（重复扣账）: {before} → {after}"


# 恰容外层一笔快照：room = 6656 − 2048 = 4608 → mutation_serial 恰 1 份；
# 此后任何其它入口的最小包（≥1920）都买不起。
_SNAP_ONE_LEASE = {"sampled_at": 1.0, "mem_total_mib": 16384, "mem_available_mib": 6656,
                   "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                   "load1": 0.0, "load5": 0.0, "cores": 16}


class TestNestedWindowReuse:
    """SEE-1803 QA 退回缺陷 1：同线程嵌套 gated 入口复用外层窗口计划
    （不二次 ask、不新租约、不自饿排队）；外层退出归零；不跨线程串窗。"""

    def test_nested_entry_gate_reuses_thread_window(self, monkeypatch,
                                                    tmp_path):
        """外层 hold 窗口内调 `perf.measure_entry_gate`：零新增 ask、零
        新增租约、复用外层计划对象；退出后窗口归零、租约回基线。"""
        snap = {"sampled_at": 1.0, "mem_total_mib": 262144,
                "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                "cores": 8}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        baseline0 = _leases_count()
        plan_a = perf.ask({"entry": "map_update",
                           "units": {"gut_shard": 2, "gherkin_shard": 2},
                           "requested_jobs": 2, "timeout_s": 30,
                           "project_root": "/p"})
        asks = {"n": 0}
        real_ask = perf.ask

        def spy_ask(request, **kw):
            asks["n"] += int(not (request or {}).get("preview"))
            return real_ask(request, **kw)

        monkeypatch.setattr(perf, "ask", spy_ask)
        before = _leases_count()
        with perf.hold(plan_a):
            outer_asks = asks["n"]
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            plan_inner = perf.measure_entry_gate("/p", kwargs)
            delta = asks["n"] - outer_asks
            leases_inside = _leases_count()
            window_inside = perf.thread_window_plan()
        assert delta == 0, \
            f"窗口内嵌套 gated 入口二次 ask（新增 {delta} 次，应 0）"
        assert leases_inside == before, \
            f"窗口内新增租约：{leases_inside}（应保持 {before}）"
        assert plan_inner is plan_a, "内层未复用外层窗口计划"
        assert window_inside is plan_a
        assert perf.thread_window_plan() is None
        assert _leases_count() == baseline0

    def test_nested_entry_no_self_starve_under_full_budget(self,
                                                           monkeypatch,
                                                           tmp_path):
        """紧快照恰容外层一笔：嵌套入口复用窗口计划 → 不排队不超时
        （基点自 ask 排队超时 → RED）。"""
        snap = dict(_SNAP_ONE_LEASE)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        plan_a = perf.ask({"entry": "mutation_serial",
                           "units": {"engine": 1},
                           "requested_jobs": 1, "timeout_s": 30,
                           "project_root": "/p"})
        assert plan_a["decision"] == "run", plan_a.get("effective")
        err = None
        import time as _time
        t0 = _time.monotonic()
        elapsed = 0.0
        with perf.hold(plan_a):
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            try:
                plan_inner = perf.measure_entry_gate("/p", kwargs)
                with perf.hold(plan_inner):
                    pass
            except BaseException as e:  # noqa: BLE001 — 观测自饿信号
                err = e
            elapsed = _time.monotonic() - t0
        assert err is None, \
            f"窗口内嵌套入口自饿排队: {type(err).__name__}: {err}"
        assert elapsed <= 3.0, f"嵌套获取耗时 {elapsed:.1f}s 超过 3s"


class TestMutationBudgetEnvelope:
    """SEE-1803 QA 退回缺陷 2：mutation 自动建图准备段的预算失败走具
    名短码出口（exit 1、单 JSON、无 traceback），不包装/不裸逸。"""

    def test_mutation_mapping_budget_named_envelope(self, monkeypatch,
                                                    tmp_path, capsys):
        proj = _gut_project(tmp_path)
        gd = tmp_path / "calc.gd"
        gd.write_text("func add(a, b):\n\treturn a + b\n")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        # 准备段续新入口（公开缝）注入预算超时——同 TestMed2 形态：被测
        # 对象是 CLI 的具名转换出口。
        import godot_qa_toolkit.attrmap.map_disclosure as map_disclosure
        from godot_qa_toolkit.gutexec.perf import BudgetWaitTimeoutError

        def _budget_boom(*a, **k):
            raise BudgetWaitTimeoutError(
                "perf budget wait exceeded 180s (entry=map_update)",
                cap_s=180.0, source="perf budget wait: machine ledger")

        monkeypatch.setattr(map_disclosure, "warm_map_if_enabled",
                            _budget_boom)
        snap = dict(_SNAP_ONE_LEASE)
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(snap))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        err = None
        rc = None
        try:
            rc = cli_mod.main(["mutation", str(gd),
                               "--project-root", str(proj),
                               "--auto-prepare", "--jobs", "1"])
        except BaseException as e:  # noqa: BLE001 — 观测逸出信号
            err = e
        out = capsys.readouterr()
        assert err is None, \
            f"预算异常逸出 CLI（裸 {type(err).__name__}）: {err}"
        assert rc == 1, f"rc={rc}"
        doc = json.loads(out.out)
        assert doc["ok"] is False
        assert doc["failures"][0]["reason"] == "budget_wait_timeout", doc

    def test_mutation_budget_unavailable_subprocess_contract(self,
                                                             tmp_path):
        """子进程契约钉（负对照：基点即过——Unavailable 由入口门兜底；
        防 CLI 链回归）。隔离预算根指向普通文件下子路径 → rc=1、stdout
        单 JSON、reason=budget_unavailable、stderr 无 Traceback。"""
        import subprocess
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir")
        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        gd = tmp_path / "calc.gd"
        gd.write_text("func add(a, b):\n\treturn a + b\n")
        env = dict(os.environ)
        env["GQT_PERF_BUDGET_DIR"] = str(blocker / "perf")
        env["GQT_AUTO_IMPORT"] = "0"
        env["PYTHONPATH"] = str(Path(__file__).parent.parent.parent / "src")
        p = subprocess.run(
            [sys.executable, "-m", "godot_qa_toolkit.cli", "mutation",
             str(gd), "--project-root", str(proj),
             "--auto-prepare", "--jobs", "1"],
            env=env, capture_output=True, text=True, timeout=120)
        assert p.returncode == 1
        doc = json.loads(p.stdout)
        assert doc["failures"][0]["reason"] == "budget_unavailable"
        assert "Traceback" not in p.stderr
