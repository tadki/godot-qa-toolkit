"""SEE-1796 §SPEC-017：perf 公开接口与 `gqt-perf-plan/1` schema 契约。

测试只经公开入口 `godot_qa_toolkit.gutexec.perf`（E4a 零新私有键）；
机器读数一律注入快照，不依赖真实机器负载（CI 任意机器一致）。
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import _perf_ledger as ledger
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
        d = tmp_path / "perf-root"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(d))
        plan0 = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                          "requested_jobs": 1, "timeout_s": 600,
                          "snapshot": dict(FIXED_SNAPSHOT)})
        assert plan0["decision"] == "run"
        with perf.hold(plan0):
            before = sorted(p.name for p in d.rglob("*"))
            plan = perf.ask(_plan_request(preview=True))
            after = sorted(p.name for p in d.rglob("*"))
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


class TestExtendAtomicity:
    """高 1（N2）：`extend` 检查与写入必须同段协调锁原子完成——两进程
    可先后通过检查再都写入的超卖向量必须被堵死（线程 + 慢 build_plan_fn
    参数注入构造确定性交错）。"""

    @staticmethod
    def _slow_build(delay: float):
        def build(req, snap, committed):
            time.sleep(delay)
            return perf.build_plan(req, snap, committed)
        return build

    def _hold_one_bundle(self, tmp_path, monkeypatch, snapshot):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        plan = perf.ask({"entry": "mutation",
                         "units": {"pool_worker": 1},
                         "requested_jobs": 1, "timeout_s": 600,
                         "snapshot": dict(snapshot)})
        assert plan["decision"] == "run"
        assert plan["_perf_lease"]["mem_mib"] == 1920 + 5376
        return perf.hold(plan), plan

    def test_two_concurrent_extends_cannot_oversell(self, tmp_path,
                                                    monkeypatch):
        hold_a, plan_a = self._hold_one_bundle(tmp_path, monkeypatch, BIG)
        hold_b, plan_b = self._hold_one_bundle(tmp_path, monkeypatch, BIG)
        lease_a = plan_a["_perf_lease"]["id"]
        lease_b = plan_b["_perf_lease"]["id"]
        req = {"entry": "mutation", "units": {"pool_worker": 2},
               "timeout_s": 600}
        sampler = lambda: dict(BIG)  # noqa: E731
        results = {}

        def worker(lease_id, key):
            results[key] = ledger.extend(
                lease_id, 5376, 2, self._slow_build(0.3), req, sampler)

        with hold_a, hold_b:
            t1 = threading.Thread(target=worker, args=(lease_a, "a"))
            t1.start()
            time.sleep(0.08)  # B 的扫描先于 A/B 任一写入（确定性交错）
            t2 = threading.Thread(target=worker, args=(lease_b, "b"))
            t2.start()
            t1.join(timeout=15)
            t2.join(timeout=15)
            assert not t1.is_alive() and not t2.is_alive()
            granted = sum(1 for v in results.values() if v)
            assert granted == 1, results
            cap = BIG["mem_available_mib"] - perf.reserve_mib_for(26624)
            committed = perf.peek_committed_or_zeros()["mem_mib"]
            assert committed <= cap, \
                f"oversell: committed {committed} > cap {cap}"
            assert committed == (1920 + 5376) + (1920 + 2 * 5376)
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_extend_denied_when_mem_or_cpu_room_insufficient(
            self, tmp_path, monkeypatch):
        hold_a, plan_a = self._hold_one_bundle(tmp_path, monkeypatch, BIG)
        lease_a = plan_a["_perf_lease"]["id"]
        req = {"entry": "mutation", "units": {"pool_worker": 2},
               "timeout_s": 600}
        tight = dict(BIG, mem_available_mib=9000)
        with hold_a:
            assert ledger.extend(lease_a, 5376, 2,
                                 perf.build_plan, req,
                                 lambda: dict(tight)) is False
            loaded = dict(BIG, load1=40.0)
            assert ledger.extend(lease_a, 5376, 2,
                                 perf.build_plan, req,
                                 lambda: dict(loaded)) is False
            # 读数恢复 → 仍可正常扩容
            assert ledger.extend(lease_a, 5376, 2,
                                 perf.build_plan, req,
                                 lambda: dict(BIG)) is True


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
        with perf.hold(plan) as h:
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

    def test_extra_engine_converts_wait_timeout_to_denied(self, tmp_path,
                                                          monkeypatch):
        # D-002：排队超限（LedgerWaitTimeout）→ 具名让路并携带
        # cap_s/source（修复前此路径会 TypeError），绝不裸抛。
        # 说明：进程内核算自洽（拟合与加回同价），额度 busy 场景结构上
        # 不可自然触发，故经 ledger.acquire 注入超时信号。
        _budget_dir(tmp_path, monkeypatch)
        preview_plan = perf.ask(_plan_request(preview=True))
        with perf.hold(preview_plan) as h:
            def fake_acquire(req, sampler, wait_s, now_fn=None,
                             build_plan_fn=None):
                raise ledger.LedgerWaitTimeout(
                    "perf budget wait exceeded (entry=extra_engine)",
                    cap_s=wait_s,
                    source="perf budget wait: machine ledger")

            monkeypatch.setattr(ledger, "acquire", fake_acquire)
            with pytest.raises(perf.EngineSlotDenied) as ei:
                with h.engine("extra"):
                    pass
            assert ei.value.cap_s > 0
            assert "extra" in ei.value.source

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
