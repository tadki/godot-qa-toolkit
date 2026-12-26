"""SEE-1796 §SPEC-017：perf 公开接口与 `gqt-perf-plan/1` schema 契约。

测试只经公开入口 `godot_qa_toolkit.gutexec.perf`（E4a 零新私有键）；
机器读数一律注入快照，不依赖真实机器负载（CI 任意机器一致）。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures.process import ProcessPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import perf

FIXED_SNAPSHOT = {
    "sampled_at": 1764900000.0,
    "mem_total_mib": 16384,
    "mem_available_mib": 16384,
    "mem_available_source": "memavailable",
    "cgroup_mem_max_mib": None,
    "cgroup_headroom_mib": None,
    "load1": 4.0,
    "load5": 3.8,
    "cores": 16,
}


def _plan_request(**over):
    req = {"entry": "mutation", "units": {"pool_worker": 8},
           "requested_jobs": 8, "timeout_s": 600, "preview": True,
           "snapshot": dict(FIXED_SNAPSHOT)}
    req.update(over)
    return req


def _budget_dir(tmp_path, monkeypatch):
    d = tmp_path / "perf-root"
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(d))
    return d


class TestSchemaContract:
    def test_valid_plan_from_preview_passes_validation(self, tmp_path,
                                                        monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request())
        perf.validate_plan(plan)
        assert plan["schema"] == perf.PERF_SCHEMA == "gqt-perf-plan/1"
        assert plan["decision"] == "run"
        assert plan["mode"] == "dynamic"
        # 批准计价表（设计 v1）：mutation base 1,920 + 5,376/包（H3）
        assert plan["run"]["pool"]["max_workers"] == 2
        assert plan["run"]["engine_slots"] == 2
        assert plan["effective"]["now"] == 2
        assert plan["effective"]["granted"] == 2
        assert plan["effective"]["requested"] == 8
        assert plan["effective"]["clamped"] is True
        assert plan["effective"]["reason"] == "memory_budget"
        assert plan["replan"] == {"interval_s": 30, "grow_dwell_s": 60}
        assert plan["quota"]["mem_mib"] == 1920 + 2 * 5376
        assert plan["quota"]["cpu_weight"] == 4
        assert plan["quota"]["reserve_mib"] == 2048
        assert plan["quota"]["cpu_cap_weight"] == 12
        assert plan["telemetry"]["mem_total_mib"] == 16384
        assert plan["telemetry"]["cpu_cap_weight"] == 12

    def test_missing_key_rejected(self):
        plan = {"schema": perf.PERF_SCHEMA, "decision": "run"}
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)

    def test_wrong_type_rejected(self):
        plan = perf.ask(_plan_request())
        bad = json.loads(json.dumps(plan))
        bad["run"]["pool"]["max_workers"] = "2"
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(bad)

    def test_bad_enum_rejected(self):
        plan = perf.ask(_plan_request())
        bad = json.loads(json.dumps(plan))
        bad["decision"] = "maybe"
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(bad)

    def test_run_requires_positive_pool(self):
        plan = perf.ask(_plan_request())
        bad = json.loads(json.dumps(plan))
        bad["run"]["pool"]["max_workers"] = 0
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(bad)

    def test_fail_decision_shape(self):
        plan = perf.ask(_plan_request())
        bad = {"schema": perf.PERF_SCHEMA, "decision": "fail",
               "entry": "mutation", "mode": "dynamic",
               "run": {"pool": {"max_workers": 0, "ceiling": 0},
                       "shards": None, "engine_slots": 0,
                       "process": {"oom_score_adj": 500}},
               "effective": {"now": 0, "granted": 0, "requested": 8,
                             "clamped": True,
                             "reason": "budget_wait_timeout"},
               "limits": {"wait_s": 1, "gate_wait_s": 60,
                          "wait_source": "x"},
               "replan": {"interval_s": 30, "grow_dwell_s": 60},
               "quota": {"mem_mib": 0, "cpu_weight": 0,
                         "reserve_mib": 2354, "cpu_cap_weight": 12},
               "telemetry": {"sampled_at": 1.0, "ttl_s": 1.0,
                             "mem_total_mib": 16384,
                             "mem_available_mib": 100,
                             "reserve_mib": 2354, "load1": 0.0,
                             "load5": 0.0, "cores": 16,
                             "cpu_cap_weight": 12,
                             "cgroup_mem_max_mib": None,
                             "cgroup_headroom_mib": None}}
        perf.validate_plan(bad)
        bad["effective"]["reason"] = "not_a_reason"
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(bad)

    def test_unknown_top_level_key_rejected(self):
        plan = perf.ask(_plan_request())
        bad = json.loads(json.dumps(plan))
        bad["surprise"] = 1
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(bad)


class TestAskEntryValidation:
    def test_unknown_entry_rejected(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        with pytest.raises(perf.PlanRequestError):
            perf.ask({"entry": "nope", "units": {}, "snapshot":
                      dict(FIXED_SNAPSHOT)})

    def test_unknown_unit_rejected(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        with pytest.raises(perf.PlanRequestError):
            perf.ask({"entry": "mutation", "units": {"nope": 1},
                      "snapshot": dict(FIXED_SNAPSHOT)})

    def test_bad_requested_jobs_rejected(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        with pytest.raises(perf.PlanRequestError):
            perf.ask({"entry": "mutation", "units": {"pool_worker": 1},
                      "requested_jobs": 0,
                      "snapshot": dict(FIXED_SNAPSHOT)})


class TestPreviewZeroWrite:
    def test_preview_does_not_create_budget_dir(self, tmp_path, monkeypatch):
        d = _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        assert plan["decision"] == "run"
        assert not d.exists()
        perf.validate_plan(plan)

    def test_preview_does_not_create_coordinator_lock(self, tmp_path,
                                                      monkeypatch):
        # 复核 M7 边角：账本根与 leases/ 已存在但协调锁未建时，预览
        # 仍零创建（不补建 coordinator.lock）
        d = tmp_path / "perf-root"
        (d / "leases").mkdir(parents=True)
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(d))
        plan = perf.ask(_plan_request(preview=True))
        assert plan["decision"] == "run"
        assert not (d / "coordinator.lock").exists()
        perf.validate_plan(plan)

    def test_preview_reads_existing_occupancy_without_creating(
            self, tmp_path, monkeypatch):
        import hashlib
        d = tmp_path / "perf-root"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(d))
        plan0 = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                          "requested_jobs": 1, "timeout_s": 600,
                          "snapshot": dict(FIXED_SNAPSHOT)})
        assert plan0["decision"] == "run"

        def files_with_hash():
            return {str(p.relative_to(d)): hashlib.sha256(
                p.read_bytes()).hexdigest()
                for p in sorted(d.rglob("*")) if p.is_file()}

        with perf.hold(plan0):
            before = files_with_hash()
            plan = perf.ask(_plan_request(preview=True))
            after = files_with_hash()
        assert before == after, "preview must not create/alter files"
        # 持 1 片租约（4608 在账）→ mutation 预览 granted 由 2 收缩到 1
        assert plan["effective"]["granted"] == 1
        perf.validate_plan(plan)

    def test_preview_is_deterministic(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        a = perf.ask(_plan_request())
        b = perf.ask(_plan_request())
        a.pop("_perf_lease", None)
        b.pop("_perf_lease", None)
        assert a == b


class TestHoldAndDispatch:
    def test_hold_dispatch_limited_flight_and_order(self, tmp_path,
                                                    monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        in_flight = {"cur": 0, "max": 0}
        done = []

        def fn(item):
            with in_flight_lock():
                in_flight["cur"] += 1
                in_flight["max"] = max(in_flight["max"], in_flight["cur"])
            done.append(item)
            with in_flight_lock():
                in_flight["cur"] -= 1
            return item * 2

        lock_state = {"lock": None}

        def in_flight_lock():
            import threading
            if lock_state["lock"] is None:
                lock_state["lock"] = threading.Lock()
            return lock_state["lock"]

        class FakePool:
            def __init__(self, max_workers=None):
                self.max_workers = max_workers

            def submit(self, fn, item):
                import concurrent.futures
                f = concurrent.futures.Future()
                f.set_result(fn(item))
                return f

        with perf.hold(plan) as h:
            results = h.dispatch(FakePool(max_workers=2), fn,
                                 list(range(6)))
        assert results == [i * 2 for i in range(6)]
        assert in_flight["max"] <= 2
        assert done == list(range(6))

    def test_dispatch_replan_downgrade_and_upgrade_cadence(self, tmp_path,
                                                           monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        tight = dict(FIXED_SNAPSHOT, mem_available_mib=8192)
        # 非预览（真实租约）——复核 H5：带租约重看不得把自己的租约重复扣
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "wait_cap_s": 10, "snapshot": dict(tight)})
        assert plan["decision"] == "run"
        assert plan["effective"]["granted"] == 1
        assert "_perf_lease" in plan
        clock = {"t": 0.0}
        snaps = [dict(tight)]

        def sampler():
            return dict(snaps[0])

        class FakePool:
            def __init__(self, max_workers=None):
                self.max_workers = max_workers

            def submit(self, fn, item):
                import concurrent.futures
                f = concurrent.futures.Future()
                f.set_result(item)
                return f

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=sampler) as h:
            # ── 复核 H5：读数不变 → 不降档 ──
            clock["t"] = 10.0
            h.dispatch(FakePool(max_workers=8), lambda x: x, [0])
            assert h.current() == 1
            actual = h.disclosure()["actual"]
            assert actual["replans"] == 0
            clock["t"] = 45.0
            snaps[0] = dict(tight)  # 同一份紧快照（读数不变）
            h.dispatch(FakePool(max_workers=8), lambda x: x, [1])
            actual = h.disclosure()["actual"]
            assert actual["replans"] == 1
            assert actual["downgrades"] == 0  # H5：无降档
            assert h.current() == 1  # 仍持 1 路（不被放大也不被降）
            # ── 复核 H9：余量放大 → 连续两次重看后升档 ──
            clock["t"] = 106.0
            snaps[0] = dict(FIXED_SNAPSHOT)  # 余量放大（16GB + 16 核）
            h.dispatch(FakePool(max_workers=8), lambda x: x, [2])
            assert h.current() >= 1  # 第一次高余量：streak=1 → hold
            clock["t"] = 157.0
            h.dispatch(FakePool(max_workers=8), lambda x: x, [3])
            assert h.current() >= 2  # 第二次：升档（账本原子追加承诺）
            actual = h.disclosure()["actual"]
            assert actual["upgrades"] == 1
            assert actual["downgrades"] == 0

    def test_nested_hold_same_thread_no_reapply(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request())
        with perf.hold(plan) as outer:
            with perf.hold(plan) as inner:
                assert outer is inner
                assert inner._depth == 2

    def test_engine_slot_timeout_named(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        plan["limits"]["gate_wait_s"] = 0.05
        with perf.hold(plan) as h:
            with h.engine("cold"):
                with h.engine("resident"):
                    with pytest.raises(perf.BudgetWaitTimeoutError) as ei:
                        with h.engine("cold"):
                            pass
                    assert ei.value.cap_s == 0.05
                    assert "engine" in ei.value.source

    def test_engine_kinds_validated(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        with perf.hold(plan) as h:
            with pytest.raises(perf.PlanRequestError):
                with h.engine("nope"):
                    pass

    def test_hold_fail_plan_raises_named(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        plan["decision"] = "fail"
        plan["effective"]["reason"] = "budget_wait_timeout"
        with pytest.raises(perf.BudgetWaitTimeoutError):
            with perf.hold(plan):
                pass

    def test_disclosure_block_shape(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        with perf.hold(plan) as h:
            block = h.disclosure()
        assert block["schema"] == perf.PERF_SCHEMA
        assert block["plan"]["entry"] == "mutation"
        assert block["actual"]["granted"] == 2
        assert "waited_ms" in block["actual"]
        assert "peak_inflight" in block["actual"]

    def test_fanout_uses_shard_key(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 4},
                         "timeout_s": 600, "preview": True,
                         "snapshot": dict(FIXED_SNAPSHOT)})
        assert plan["run"]["shards"] == {"shard": 4}
        with perf.hold(plan) as h:
            out = h.fanout(lambda x: x + 1, [1, 2, 3], key="shard")
        assert out == [2, 3, 4]


class TestLegacyMode:
    def test_legacy_skips_ledger_and_reports(self, tmp_path, monkeypatch):
        d = _budget_dir(tmp_path, monkeypatch)
        monkeypatch.setenv("GQT_PERF_SCHEDULER", "legacy_cpu_only")
        plan = perf.ask(_plan_request(preview=False))
        assert plan["mode"] == "legacy_cpu_only"
        assert plan["run"]["pool"]["max_workers"] == 8
        assert plan["effective"]["granted"] == 8
        assert not d.exists()
        assert plan["_perf_lease"] is None if "_perf_lease" in plan else True

    def test_legacy_clamps_and_names_jobs_cap(self, tmp_path, monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        monkeypatch.setenv("GQT_PERF_SCHEDULER", "legacy_cpu_only")
        plan = perf.ask(_plan_request(requested_jobs=64))
        assert plan["run"]["pool"]["max_workers"] == 8
        assert plan["effective"]["requested"] == 64
        assert plan["effective"]["reason"] == "jobs_cap"


BIG = {"sampled_at": 1.0, "mem_total_mib": 26624,
       "mem_available_mib": 24000, "cgroup_mem_max_mib": None,
       "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
       "cores": 16}

# 复核 R4 高 2 公开缝 oversell 机型：两租约各 2 片后重看 want=3，
# 同价窗口下只容得下一次 +1 片扩容（第二次 room 7821 < 9984）
TIGHT21 = {"sampled_at": 1.0, "mem_total_mib": 26624,
           "mem_available_mib": 21000, "cgroup_mem_max_mib": None,
           "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
           "cores": 16}


class TestExtendAtomicity:
    """高 1（N2）公开缝版：`extend` 的采样点经 `hold(sampler=)` 注入——
    修前 extend 在协调锁外采样（两方都扫到旧账再都写入），修后采样
    在锁内（临界区串行化，第二方按新账被拒）；同时覆盖
    `dispatch → upgrade_fn → extend → 回写` 整条真实链路。"""

    @staticmethod
    def _slow_sampler(snapshot, delay=0.3):
        def sampler():
            time.sleep(delay)
            return dict(snapshot)
        return sampler

    class _FakePool:
        def submit(self, fn, item):
            import concurrent.futures
            f = concurrent.futures.Future()
            f.set_result(fn(item))
            return f

    def _ask_two_shards(self, monkeypatch, tmp_path, snapshot):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 4, "timeout_s": 600,
                         "snapshot": dict(snapshot)})
        assert plan["decision"] == "run"
        assert plan["effective"]["granted"] == 2
        assert plan["_perf_lease"]["mem_mib"] == 1920 + 2 * 2688
        return plan

    def test_two_concurrent_upgrades_cannot_oversell(self, tmp_path,
                                                     monkeypatch):
        # TIGHT21 机型：两租约各 2 片（7296）后重看 want=3；同价窗口下
        # 第二次扩容 room 7821 < 9984 → 恰只批得下一次（旧代码两方都按
        # 锁外旧账过检 → 27264 > cap 17805 超卖）
        plans = [self._ask_two_shards(monkeypatch, tmp_path, TIGHT21)
                 for _ in range(2)]
        clock = {"t": 0.0}
        slow = self._slow_sampler(TIGHT21)
        holds = [perf.hold(p, clock=lambda: clock["t"], sampler=slow)
                 for p in plans]

        def first_pass(h):
            clock["t"] = 45.0
            h.dispatch(self._FakePool(), lambda x: x, [0])

        for h in holds:
            first_pass(h)  # 串行走完第一轮重看（streak=1，不升级）
        barrier = threading.Barrier(2)
        actuals = {}

        def second_pass(key, h):
            barrier.wait(timeout=10)
            clock["t"] = 106.0
            h.dispatch(self._FakePool(), lambda x: x, [1])
            actuals[key] = h.disclosure()["actual"]

        threads = [threading.Thread(target=second_pass, args=(k, h))
                   for k, h in zip(("a", "b"), holds)]
        with holds[0], holds[1]:
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            assert not any(t.is_alive() for t in threads)
            upgrades = sum(r["upgrades"] for r in actuals.values())
            assert upgrades == 1, actuals
            cap = TIGHT21["mem_available_mib"] - perf.reserve_mib_for(26624)
            committed = perf.peek_committed_or_zeros()["mem_mib"]
            assert committed <= cap, \
                f"oversell: committed {committed} > cap {cap}"
            assert committed == (1920 + 2 * 2688) + (1920 + 3 * 2688)
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_upgrade_denied_keeps_effective_and_ledger(self, tmp_path,
                                                       monkeypatch):
        """公开缝：重看拟合 roomy、扩容检查采样 tight → upgrade_fn 被拒
        → effective 保持、账本不变、`upgrades_denied` 披露为 1。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b2"))
        plan = self._ask_two_shards(monkeypatch, tmp_path, BIG)
        clock = {"t": 0.0}
        calls = {"n": 0}

        def sequenced_sampler():
            calls["n"] += 1
            if calls["n"] <= 2:
                return dict(BIG)  # 两轮重看拟合：余量足够升 1 片
            return dict(BIG, mem_available_mib=9000)  # 扩容检查：紧

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=sequenced_sampler) as h:
            clock["t"] = 45.0
            h.dispatch(self._FakePool(), lambda x: x, [0])
            clock["t"] = 106.0
            h.dispatch(self._FakePool(), lambda x: x, [1])
            assert h.current() == 2
            actual = h.disclosure()["actual"]
            assert actual["upgrades"] == 0
            assert actual.get("upgrades_denied") == 1, actual
            assert actual["downgrades"] == 0
            # 账本未动：拒绝的扩容不得改承诺
            assert perf.peek_committed_or_zeros()["mem_mib"] == \
                1920 + 2 * 2688
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0


UPGRADE_S = {"sampled_at": 1.0, "mem_total_mib": 65536,
             "mem_available_mib": 42100, "cgroup_mem_max_mib": None,
             "cgroup_headroom_mib": None, "load1": 2.0, "load5": 2.0,
             "cores": 16}


class TestUpgradeKeeps:
    """高 1（N2 后半）：升档成功后自身承诺记录必须同源回写——读数不变
    时不被自己的旧记录降回；租约头与在飞一致。"""

    def test_upgrade_persists_when_readings_unchanged(self, tmp_path,
                                                      monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "mutation",
                         "units": {"pool_worker": 6},
                         "requested_jobs": 6, "timeout_s": 600,
                         "snapshot": dict(UPGRADE_S)})
        assert plan["decision"] == "run"
        assert plan["effective"]["granted"] == 5
        assert plan["_perf_lease"]["mem_mib"] == 1920 + 5 * 5376
        clock = {"t": 0.0}
        snaps = [dict(UPGRADE_S)]

        def sampler():
            return dict(snaps[0])

        class FakePool:
            def submit(self, fn, item):
                import concurrent.futures
                f = concurrent.futures.Future()
                f.set_result(fn(item))
                return f

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=sampler) as h:
            clock["t"] = 45.0
            h.dispatch(FakePool(), lambda x: x, [0])
            snaps[0] = dict(UPGRADE_S, load1=0.0, load5=0.0)
            clock["t"] = 106.0
            h.dispatch(FakePool(), lambda x: x, [1])
            clock["t"] = 167.0
            h.dispatch(FakePool(), lambda x: x, [2])
            assert h.current() == 6
            full = 1920 + 6 * 5376
            # 租约头已升到 6 包，且自身承诺记录同源回写
            assert perf.peek_committed_or_zeros()["mem_mib"] == full
            assert plan["_perf_lease"]["mem_mib"] == full
            # 复核 N2 后半：读数不变 → 不降回（旧记录不得把自己压回去）
            clock["t"] = 228.0
            h.dispatch(FakePool(), lambda x: x, [3])
            assert h.current() == 6, \
                "upgraded effective must not drop with unchanged readings"
            actual = h.disclosure()["actual"]
            assert actual["downgrades"] == 0


class TestExtraEngineGate:
    """中 2：`extra`/`import` 补额路径——账本不可用时具名让路
    （`EngineSlotDenied`，`PerfError` 子类），不裸抛。"""

    def test_extra_engine_acquires_and_releases(self, tmp_path,
                                                monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        snap = dict(FIXED_SNAPSHOT, load1=0.0)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 600,
                         "snapshot": snap})
        assert plan["decision"] == "run"
        base_mem = plan["quota"]["mem_mib"]
        # extra 补额的 grant 判定同样吃 hold 的采样口——注入固定快照，
        # 不依赖测试机的真实负载（否则本用例在高载机器上偶发排队超时）
        with perf.hold(plan, sampler=lambda: dict(snap)) as h:
            with h.engine("extra"):
                extra = 0 + 2688
                assert perf.peek_committed_or_zeros()["mem_mib"] == \
                    base_mem + extra
            assert perf.peek_committed_or_zeros()["mem_mib"] == base_mem

    def test_extra_engine_denied_named_when_ledger_unavailable(
            self, tmp_path, monkeypatch):
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir")
        preview_plan = perf.ask(_plan_request(preview=True))
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR",
                           str(blocker / "perf"))
        with perf.hold(preview_plan) as h:
            with pytest.raises(perf.EngineSlotDenied) as ei:
                with h.engine("extra"):
                    pass
            assert isinstance(ei.value, perf.PerfError)

    def test_import_kind_uses_session_slots_first(self, tmp_path,
                                                  monkeypatch):
        _budget_dir(tmp_path, monkeypatch)
        plan = perf.ask(_plan_request(preview=True))
        assert plan["run"]["engine_slots"] >= 1
        with perf.hold(plan) as h:
            with h.engine("import"):
                # 会话槽复用：不产生任何补额租约
                assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_import_kind_falls_back_to_extra_and_denies(self, tmp_path,
                                                        monkeypatch):
        blocker = tmp_path / "blocker2"
        blocker.write_text("not a dir")
        preview_plan = perf.ask(_plan_request(preview=True))
        preview_plan["run"]["engine_slots"] = 0
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        with perf.hold(preview_plan) as h:
            with pytest.raises(perf.EngineSlotDenied):
                with h.engine("import"):
                    pass


class TestOomScoreAdjPolicy:
    """SEE-1811 CR1 MEDIUM-4（D-008 A / 计划 §3.6）：worker
    `oom_score_adj` 走计划字段并被 `budgeted_pool_factory` 消费；
    `GQT_PERF_OOM_SCORE_ADJ` 旋钮——未设默认 500、0=关闭不写、合法整数
    按值、非法值 stderr 告警回 500；`legacy_cpu_only` 回退缺省不改写。"""

    class _SpyPool(ProcessPoolExecutor):
        """真池子类（走 real-pool 注入路径）但不真 spawn：捕获 kwargs。"""
        captured: dict = {}

        def __init__(self, max_workers=None, initializer=None,
                     initargs=None):
            type(self).captured = {"max_workers": max_workers,
                                   "initializer": initializer,
                                   "initargs": initargs}

    def _plan_process_oom(self, monkeypatch, env=None, scheduler=None):
        if env is not None:
            monkeypatch.setenv("GQT_PERF_OOM_SCORE_ADJ", env)
        else:
            monkeypatch.delenv("GQT_PERF_OOM_SCORE_ADJ", raising=False)
        if scheduler is not None:
            monkeypatch.setenv("GQT_PERF_SCHEDULER", scheduler)
        else:
            monkeypatch.delenv("GQT_PERF_SCHEDULER", raising=False)
        plan = perf.ask(_plan_request(preview=True))
        return ((plan.get("run") or {}).get("process") or {}).get(
            "oom_score_adj")

    def test_default_500(self, monkeypatch):
        assert self._plan_process_oom(monkeypatch) == 500

    def test_env_zero_disables(self, monkeypatch):
        assert self._plan_process_oom(monkeypatch, env="0") == 0

    def test_env_value_and_invalid_falls_back(self, monkeypatch, capsys):
        assert self._plan_process_oom(monkeypatch, env="750") == 750
        err = capsys.readouterr().err
        assert self._plan_process_oom(monkeypatch, env="abc") == 500
        assert "GQT_PERF_OOM_SCORE_ADJ" in capsys.readouterr().err, err

    def test_legacy_mode_default_off_env_sets_value(self, monkeypatch):
        assert self._plan_process_oom(monkeypatch,
                                      scheduler="legacy_cpu_only") == 0
        assert self._plan_process_oom(
            monkeypatch, env="7", scheduler="legacy_cpu_only") == 7

    def test_hold_pool_consumes_plan_oom(self, monkeypatch):
        monkeypatch.setenv("GQT_PERF_OOM_SCORE_ADJ", "0")
        plan = perf.ask(_plan_request(preview=True))
        assert plan["run"]["process"]["oom_score_adj"] == 0
        with perf.hold(plan) as h:
            h.pool(self._SpyPool, max_workers=2)
        cap = self._SpyPool.captured
        assert cap["initargs"][2] == 0, cap
        assert callable(cap["initializer"]), cap
        monkeypatch.setenv("GQT_PERF_OOM_SCORE_ADJ", "500")
        plan2 = perf.ask(_plan_request(preview=True))
        with perf.hold(plan2) as h:
            h.pool(self._SpyPool, max_workers=2)
        assert self._SpyPool.captured["initargs"][2] == 500


class TestHardenLedgerAndClampSites:
    """§SPEC-015 位点判别补充（Harden）：过期票回收、扩容 CPU 维拒绝、
    force_k1 单份授予。"""

    class _FakePool:
        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result(fn(item))
            return f

    def test_expired_ticket_reaped_by_real_ask(self, tmp_path, monkeypatch):
        """`_scan_locked` 过期票对端清理（flock 仍被持有也摘）：实跑 ask
        扫描后过期票文件消失（预览只读不摘见跨进程判据）。"""
        import fcntl
        import os

        root = tmp_path / "root"
        (root / "leases").mkdir(parents=True)
        (root / "coordinator.lock").touch()
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        ticket = root / "leases" / "u_expired.lock"
        header = {"k": "t", "seq": 2, "pid": os.getpid(), "mem": 0,
                  "cpu": 0, "need_mem": 4608, "ts": 1.0, "dl": 0.0,
                  "id": "expired"}
        blob = json.dumps(header).encode("utf-8")
        ticket.write_bytes(blob + b" " * (256 - len(blob)))
        fd = os.open(str(ticket), os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                             "requested_jobs": 1, "timeout_s": 60,
                             "snapshot": dict(BIG)})
            with perf.hold(plan):
                pass
            assert plan["decision"] == "run"
        finally:
            os.close(fd)
        assert not ticket.exists(), "过期票必须被实跑扫描摘除"

    def test_upgrade_denied_by_cpu_dimension(self, tmp_path, monkeypatch):
        """扩容 CPU 维拒绝：内存有余、CPU 维 `allowed` 不足时不得升档
        （`cpu_ok` 必须参与拒绝；仅查 room_self 会静默超卖 CPU）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "bcpu"))
        tight_mem = {"sampled_at": 1.0, "mem_total_mib": 26624,
                     "mem_available_mib": 11000, "load1": 0.0,
                     "load5": 0.0, "cores": 16}
        roomy = {"sampled_at": 1.0, "mem_total_mib": 26624,
                 "mem_available_mib": 24000, "load1": 0.0,
                 "load5": 0.0, "cores": 16}
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 4},
                         "requested_jobs": 4, "timeout_s": 600,
                         "snapshot": dict(tight_mem)})
        assert plan["decision"] == "run"
        assert plan["effective"]["granted"] == 2, plan["effective"]
        clock = {"t": 0.0}
        calls = {"n": 0}

        def sequenced_sampler():
            calls["n"] += 1
            if calls["n"] <= 2:
                return dict(roomy)  # 重看拟合：内存/CPU 都够升 1 片
            # 扩容检查：load1=12 → 外部负载折减后 CPU 维只剩 4 权重 < 4+2
            return dict(roomy, load1=12.0)

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=sequenced_sampler) as h:
            clock["t"] = 45.0
            h.dispatch(self._FakePool(), lambda x: x, [0])
            clock["t"] = 106.0
            h.dispatch(self._FakePool(), lambda x: x, [1])
            assert h.current() == 2, "CPU 维不足时不得升档"
            actual = h.disclosure()["actual"]
            assert actual["upgrades"] == 0, actual
            assert actual.get("upgrades_denied") == 1, actual
            assert perf.peek_committed_or_zeros()["mem_mib"] == \
                1920 + 2 * 2688
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_force_k1_profiles_grant_single_unit(self):
        """force_k1 档（mutation_serial / gherkin_run / measure_diagnose）
        请求多单位时只授予 1 份（串行档语义）。"""
        for entry, unit in (("mutation_serial", "engine"),
                            ("gherkin_run", "engine"),
                            ("measure_diagnose", "engine")):
            plan = perf.ask({"entry": entry, "units": {unit: 5},
                             "requested_jobs": 5, "timeout_s": 60,
                             "preview": True,
                             "snapshot": dict(FIXED_SNAPSHOT)})
            assert plan["decision"] == "run", (entry, plan)
            assert plan["effective"]["granted"] == 1, (entry, plan)
            assert plan["run"]["engine_slots"] == 1, (entry, plan)

    def test_extend_lease_identity_mismatch_denies_upgrade(
            self, tmp_path, monkeypatch):
        """租约头身份失配（磁盘文件被换名重建）→ extend 拒绝升档、不抛
        （inode 核对护住「改头写到别人文件」向量）。"""
        root = tmp_path / "bext"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 4, "timeout_s": 600,
                         "snapshot": dict(BIG)})
        assert plan["decision"] == "run"
        lease_file = next(iter((root / "leases").glob("u_*.lock")))
        blob = lease_file.read_bytes()
        lease_file.unlink()
        lease_file.write_bytes(blob)
        clock = {"t": 0.0}

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=lambda: dict(BIG)) as h:
            clock["t"] = 45.0
            h.dispatch(self._FakePool(), lambda x: x, [0])
            clock["t"] = 106.0
            h.dispatch(self._FakePool(), lambda x: x, [1])
            assert h.current() == 2, "租约身份失配时不得升档"
            assert h.disclosure()["actual"].get("upgrades_denied") == 1
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0
