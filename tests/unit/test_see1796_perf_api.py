"""SEE-1796 §SPEC-017：perf 公开接口与 `gqt-perf-plan/1` schema 契约。

测试只经公开入口 `godot_qa_toolkit.gutexec.perf`（E4a 零新私有键）；
机器读数一律注入快照，不依赖真实机器负载（CI 任意机器一致）。
"""

from __future__ import annotations

import json
import sys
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
                with h.engine("extra"):
                    with pytest.raises(perf.BudgetWaitTimeoutError) as ei:
                        with h.engine("resident"):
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
