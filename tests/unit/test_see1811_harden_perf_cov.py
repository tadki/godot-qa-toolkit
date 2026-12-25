"""SEE-1811 Harden 覆盖率补充 + §SPEC-015 关键位点判别用例（只用公开名）。

覆盖 `gutexec/_perf_model.py`（校验失败分支）、`_perf_probe.py`（真实进程内
采样）、`_perf_ledger.py`（过期票清理/损坏头保守计数/worker_init 进程内）、
`perf.py`（公开辅助与租约/披露边界）。全部走 `perf` 公开面，不引私有名。
"""

from __future__ import annotations

import concurrent.futures
import copy
import fcntl
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import perf

# conftest 会把公开 `perf.sample_snapshot` patch 成充足快照；模块导入期
# 先存真实现引用，供「真实进程内采样」用例还原后调用（仍只经公开名）。
_REAL_SAMPLE_SNAPSHOT = perf.sample_snapshot

ABUNDANT = {"sampled_at": 1.0, "mem_total_mib": 262144,
            "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 16}
TIGHT = {"sampled_at": 1.0, "mem_total_mib": 19611,
         "mem_available_mib": 9000, "cgroup_mem_max_mib": None,
         "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
         "cores": 16}


def _preview_plan(entry="gut_run", units=None, req=None, snap=None):
    return perf.ask({"entry": entry,
                     "units": dict(units or {"shard": 2}),
                     "requested_jobs": req if req is not None else 2,
                     "timeout_s": 60, "preview": True,
                     "snapshot": dict(snap or ABUNDANT)})


class TestValidatePlanBranches:
    """`validate_plan` 的契约拒绝分支（缺键/错型/非法枚举/关系约束）。"""

    @staticmethod
    def _valid():
        return _preview_plan()

    @pytest.mark.parametrize("mutate", [
        lambda p: "not-a-dict",
        lambda p: p.pop("schema") or p,
        lambda p: p.update({"unknown": 1}) or p,
        lambda p: p.update({"schema": "gqt-perf-plan/9"}) or p,
        lambda p: p.update({"decision": "maybe"}) or p,
        lambda p: p.update({"mode": "fast"}) or p,
        lambda p: p.update({"entry": ""}) or p,
        lambda p: p.update({"run": None}) or p,
        lambda p: p["run"].update({"pool": "x"}) or p,
        lambda p: p["run"]["pool"].update({"max_workers": "2"}) or p,
        lambda p: p["run"]["pool"].update({"max_workers": True}) or p,
        lambda p: p["run"]["pool"].update({"ceiling": -1}) or p,
        lambda p: p["run"]["pool"].update({"max_workers": 0}) or p,
        lambda p: p["run"].update({"shards": []}) or p,
        lambda p: p["run"].update({"shards": {"shard": "2"}}) or p,
        lambda p: p["run"].update({"shards": {"shard": -1}}) or p,
        lambda p: p["run"].update({"engine_slots": -1}) or p,
        lambda p: p["run"].update({"engine_slots": True}) or p,
        lambda p: p["run"].pop("process") or p,
        lambda p: p["run"]["process"].update({"oom_score_adj": "5"}) or p,
        lambda p: p.update({"effective": []}) or p,
        lambda p: p["effective"].update({"now": -1}) or p,
        lambda p: p["effective"].update({"granted": "1"}) or p,
        lambda p: p["effective"].update({"requested": False}) or p,
        lambda p: p["effective"].update({"clamped": "no"}) or p,
        lambda p: p["effective"].update({"reason": "weird"}) or p,
        lambda p: p.update({"limits": None}) or p,
        lambda p: p["limits"].update({"wait_s": -1}) or p,
        lambda p: p["limits"].update({"wait_source": 3}) or p,
        lambda p: p["replan"].update({"interval_s": "30"}) or p,
        lambda p: p["replan"].update({"grow_dwell_s": 1.5}) or p,
        lambda p: p.update({"quota": []}) or p,
        lambda p: p["quota"].update({"mem_mib": -1}) or p,
        lambda p: p["quota"].update({"cpu_weight": "2"}) or p,
        lambda p: p["quota"].update({"reserve_mib": True}) or p,
        lambda p: p["quota"].update({"cpu_cap_weight": -2}) or p,
        lambda p: p.update({"telemetry": []}) or p,
        lambda p: p["telemetry"].update({"sampled_at": "1"}) or p,
        lambda p: p["telemetry"].update({"ttl_s": True}) or p,
        lambda p: p["telemetry"].update({"load1": "0"}) or p,
        lambda p: p["telemetry"].update({"mem_total_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"mem_available_mib": True}) or p,
        lambda p: p["telemetry"].update({"reserve_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"cores": "16"}) or p,
        lambda p: p["telemetry"].update({"cpu_cap_weight": True}) or p,
        lambda p: p["telemetry"].update({"cgroup_mem_max_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"cgroup_headroom_mib": "1"}) or p,
    ])
    def test_bad_plan_rejected(self, mutate):
        plan = mutate(self._valid())
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)

    def test_fail_decision_shape_rules(self):
        plan = _preview_plan()
        plan["decision"] = "fail"
        plan["run"]["pool"]["max_workers"] = 1
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)
        # fail 必须带具名原因
        plan["run"]["pool"].update({"max_workers": 0, "ceiling": 0})
        plan["effective"]["reason"] = "jobs_cap"
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)
        plan["effective"]["reason"] = "budget_wait_timeout"
        perf.validate_plan(plan)


class TestRequestValidationBranches:
    """`ask` 的请求校验（PlanRequestError）。"""

    @pytest.mark.parametrize("request_obj", [
        "not-a-dict",
        {"entry": "nope", "units": {"shard": 1}},
        {"entry": "gut_run", "units": []},
        {"entry": "gut_run", "units": {"nope": 1}},
        {"entry": "gut_run", "units": {"shard": True}},
        {"entry": "gut_run", "units": {"shard": -1}},
        {"entry": "gut_run", "units": {"shard": 0}},
        {"entry": "gut_run", "units": {"shard": 1}, "requested_jobs": 0},
        {"entry": "gut_run", "units": {"shard": 1}, "requested_jobs": True},
        {"entry": "gut_run", "units": {"shard": 1}, "timeout_s": 0},
        {"entry": "gut_run", "units": {"shard": 1}, "timeout_s": True},
    ])
    def test_bad_request_rejected(self, request_obj):
        with pytest.raises(perf.PlanRequestError):
            perf.ask(request_obj)


class TestPublicHelperEdges:
    def test_refine_reason_paths(self):
        assert perf.refine_reason("serial_fallback", ABUNDANT, "mutation",
                                  None) == "serial_fallback"
        # env 最紧 → 保持 jobs_cap
        assert perf.refine_reason("jobs_cap", ABUNDANT, "mutation",
                                  2) == "jobs_cap"
        # CPU 维紧 → load_budget
        assert perf.refine_reason("jobs_cap", ABUNDANT, "mutation",
                                  None) == "load_budget"
        # 内存维紧 → memory_budget
        assert perf.refine_reason("jobs_cap", TIGHT, "mutation",
                                  None) == "memory_budget"

    def test_arithmetic_helpers(self):
        assert perf.reserve_mib_for(1000) == 2048
        assert perf.reserve_mib_for(262144) == 31458
        assert perf.cpu_cap_weight_for(1) == 1
        assert perf.cpu_cap_weight_for(16) == 12
        assert perf.external_load_weight(2.0, 3.0) == 0.0
        assert perf.external_load_weight(5.5, 2.0) == 3.5
        assert perf.unit_fit_count(1000, 1920, 5376) == 0
        assert perf.unit_fit_count(5000, 1920, 0) == 0
        assert perf.unit_fit_count(8000, 1920, 2688) == 2

    def test_plan_job_width_edges(self):
        assert perf.plan_job_width(1, 6) == 1
        assert perf.plan_job_width(1, 0) == 1
        assert perf.plan_job_width(0, 6) == 1
        assert perf.plan_job_width(-3, 6) == 1
        assert perf.plan_job_width(None, 0) == 1
        assert perf.plan_job_width(None, 5) == 5
        assert perf.plan_job_width(9, 5) == 5
        assert perf.plan_job_width(3, 5) == 3

    def test_slot_and_gate_decisions(self):
        assert perf.slot_capacity_decision("", 16) == 8
        assert perf.slot_capacity_decision("abc", 16) == 8
        assert perf.slot_capacity_decision("-1", 16) == 8
        assert perf.slot_capacity_decision("3", 16) == 3
        assert perf.gate_wait_decision(30, "")[0] == 120
        assert perf.gate_wait_decision(30, "abc")[0] == 120
        wait, source = perf.gate_wait_decision(30, "15")
        assert wait == 15 and "15" in source

    def test_cgroup_memory_nonpositive_caps_go_none(self):
        data = {
            "/memory.max": "0",
            "/memory.high": "-5",
            "/memory.current": "1024",
        }
        got = perf.cgroup_chain_memory(
            "/child", "/cgroup", read=lambda path: data.get(
                path.replace("/cgroup", ""), ""))
        assert got == {"cgroup_mem_max_mib": None,
                       "cgroup_headroom_mib": None}

    def test_cgroup_memory_missing_current_skips_level(self):
        data = {"/parent/memory.max": str(4 * 1024 * 1024 * 1024),
                "/parent/memory.current": str(1 * 1024 * 1024 * 1024)}
        got = perf.cgroup_chain_memory(
            "/parent/child", "/cgroup",
            read=lambda path: data.get(path.replace("/cgroup", ""), ""))
        assert got["cgroup_mem_max_mib"] == 4096
        assert got["cgroup_headroom_mib"] == 3072

    def test_effective_cores_variants(self):
        eff = perf.effective_cores
        assert eff(8, 4, []) == 4
        assert eff(8, 0, ["200000 100000"]) == 2
        assert eff(8, 8, ["max 100000"]) == 8
        assert eff(8, 8, ["bad text", "0 0"]) == 8
        assert eff(0, 0, []) == 1

    def test_sample_snapshot_real_in_process(self):
        snap = _REAL_SAMPLE_SNAPSHOT()
        assert isinstance(snap["sampled_at"], float)
        assert isinstance(snap["mem_total_mib"], int)
        assert snap["mem_total_mib"] > 0
        assert snap["mem_available_mib"] >= 0
        assert isinstance(snap["cores"], int) and snap["cores"] >= 1
        assert isinstance(snap["load1"], float)
        assert "cgroup_mem_max_mib" in snap
        assert "cgroup_headroom_mib" in snap
        # 二次调用无状态副作用、结果形状一致
        snap2 = _REAL_SAMPLE_SNAPSHOT()
        assert set(snap2) == set(snap)

    def test_sample_snapshot_affinity_read_failure_tolerated(
            self, monkeypatch):
        """亲和性读取失败（OSError）→ 记 0，不缺省放大核数（有效核数
        仍由 cpu_count/quota 决定）。"""
        import os as _os

        def _boom(pid):
            raise OSError("affinity unavailable")

        monkeypatch.setattr(_os, "sched_getaffinity", _boom)
        snap = _REAL_SAMPLE_SNAPSHOT()
        assert isinstance(snap["cores"], int) and snap["cores"] >= 1

    def test_disclosure_block_fail_and_run_plans(self):
        req = {"entry": "gut_run", "units": {"shard": 1},
               "requested_jobs": 1, "timeout_s": 60}
        fail_plan = perf.build_plan(request=req, snapshot=ABUNDANT,
                                    committed={"mem_mib": 0, "cpu_weight": 0,
                                               "u_mib": 0,
                                               "scan_complete": True})
        fail_plan["decision"] = "fail"
        block = perf.disclosure_block(fail_plan)
        assert block["actual"]["granted"] == block["plan"]["effective"][
            "granted"]
        assert block["actual"]["peak_inflight"] == 0
        run_plan = _preview_plan()
        block2 = perf.disclosure_block(run_plan)
        assert block2["schema"] == perf.PERF_SCHEMA
        assert block2["plan"]["entry"] == "gut_run"

    def test_lease_scope_preview_zero_ledger(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        req = {"entry": "gut_run", "units": {"shard": 1},
               "requested_jobs": 1, "timeout_s": 60}
        with perf.lease_scope(req, preview=True) as (h, block):
            assert h is None
            assert block["schema"] == perf.PERF_SCHEMA
        assert not (tmp_path / "b").exists()

    def test_fanout_and_plain_thread_pool(self):
        plan = _preview_plan()
        with perf.hold(plan) as h:
            with pytest.raises(perf.PlanRequestError):
                h.fanout(lambda x: x, [1], "missing")
        with perf.plain_thread_pool(1) as pool:
            assert pool.submit(lambda: 7).result() == 7

    def test_preview_dispatch_without_lease(self):
        plan = _preview_plan()

        class _Pool:
            def submit(self, fn, item):
                fut = concurrent.futures.Future()
                fut.set_result(fn(item))
                return fut

        with perf.hold(plan) as h:
            out = h.dispatch(_Pool(), lambda x: x * 2, [1, 2, 3])
        assert out == [2, 4, 6]

    def test_hwm_and_sample_records(self, tmp_path):
        pid = os.getpid()
        assert perf.read_engine_vmhwm_mib(pid) > 0
        assert perf.read_engine_vmhwm_mib(99999999) is None
        mib = perf.record_py_worker_sample(project_root=str(tmp_path))
        assert mib > 0
        assert perf.record_py_worker_sample(dry_run=True) > 0
        perf.record_engine_sample(pid, project_root=str(tmp_path))
        plan = _preview_plan()
        with perf.hold(plan):
            perf.record_engine_sample(pid, project_root=str(tmp_path))
        # 无活动计划路径同样不抛
        perf.record_engine_sample(99999999, project_root=str(tmp_path))

    def test_cleanup_worker_session_state(self):
        perf.cleanup_worker_session_state()
        assert perf.entry_plan() is None
        assert perf.thread_window_plan() is None

    def test_worker_init_in_process(self):
        """worker_init 进程内跑通（关继承账本身份无命中不误关 fd；清会话
        状态；credit 由 Hold 退出对称对冲回 0）。"""
        plan = _preview_plan()
        h = perf.hold(plan)
        h.__enter__()
        perf.set_entry_plan(plan, h)
        assert perf.thread_window_plan() is not None
        perf.worker_init([(1, 999999999)], os.getppid(), 0)
        try:
            assert perf.top_plan() is None
            assert perf.thread_window_plan() is None
            assert perf.entry_plan() is None
        finally:
            h.__exit__(None, None, None)

    def test_worker_init_rejects_malformed_identities(self):
        """继承账本身份白名单里的非二元组 / 不可 int 项被跳过，不误关
        fd、不抛错（stdin/stdout/stderr fd 恒跳过）。"""
        perf.worker_init(
            ["junk", ("x",), (1, "y"), (999, 888)], os.getppid(), 0)
        try:
            assert os.path.exists("/proc/self/fd/0")
            assert os.path.exists("/proc/self/fd/1")
        finally:
            perf.sub_engine_credit(1)

    def test_record_py_worker_sample_prior_failure_ignored(
            self, tmp_path, monkeypatch):
        """先验桶写失败（预算根不可用）不得打断主任务（吞错有界：只忽略
        先验记录，采样值照常返回）。"""
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        mib = perf.record_py_worker_sample(project_root=str(tmp_path))
        assert mib > 0

    def test_preview_zero_room_yields_named_fail_plan(self):
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 2, "timeout_s": 60,
                         "preview": True,
                         "snapshot": dict(ABUNDANT, mem_available_mib=100)})
        assert plan["decision"] == "fail", plan
        assert plan["effective"]["reason"] == "memory_budget", plan
        assert plan["run"]["pool"]["max_workers"] == 0


class TestLedgerEdgeCases:
    def _root(self, tmp_path, monkeypatch):
        root = tmp_path / "root"
        (root / "leases").mkdir(parents=True)
        (root / "coordinator.lock").touch()
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        perf.reset_snapshot_cache()
        return root

    @staticmethod
    def _write_header(path: Path, header: dict) -> int:
        blob = json.dumps(header).encode("utf-8")
        if len(blob) < 256:
            blob += b" " * (256 - len(blob))
        path.write_bytes(blob)
        return os.open(str(path), os.O_RDWR)

    def test_expired_ticket_reaped_by_real_ask(self, tmp_path, monkeypatch):
        root = self._root(tmp_path, monkeypatch)
        ticket = root / "leases" / "u_expired.lock"
        fd = self._write_header(ticket, {
            "k": "t", "seq": 2, "pid": os.getpid(), "mem": 0, "cpu": 0,
            "need_mem": 4608, "ts": 1.0, "dl": 0.0, "id": "expired"})
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                             "requested_jobs": 1, "timeout_s": 60,
                             "snapshot": dict(ABUNDANT)})
            with perf.hold(plan):
                pass
            assert plan["decision"] == "run"
        finally:
            os.close(fd)
        assert not ticket.exists(), "过期票（flock 仍被持有）必须由实跑扫描摘除"

    def test_unknown_header_lease_counted_conservatively(
            self, tmp_path, monkeypatch):
        root = self._root(tmp_path, monkeypatch)
        junk = root / "leases" / "u_junk.lock"
        junk.write_bytes(b"{not-json" + b" " * 200)
        fd = os.open(str(junk), os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            committed = perf.peek_committed_or_zeros()
        finally:
            os.close(fd)
        assert committed["mem_mib"] >= int(
            perf.POLICY["unknown_lease_mem_mib"]), committed
        assert committed["cpu_weight"] >= int(
            perf.POLICY["unknown_lease_cpu"]), committed

    def test_budget_root_blocked_is_unavailable(self, tmp_path, monkeypatch):
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "fail"
        assert plan["effective"]["reason"] == "budget_unavailable"

    def test_resolve_entry_plan_reask_when_registered_stale(
            self, tmp_path, monkeypatch):
        self._root(tmp_path, monkeypatch)
        req = {"entry": "gut_run", "units": {"shard": 1},
               "requested_jobs": 1, "timeout_s": 60,
               "snapshot": dict(ABUNDANT)}
        # 1) 登记无租约的预览计划 → 不得复用，重新 ask
        preview = perf.ask(dict(req, preview=True))
        perf.set_entry_plan(preview)
        try:
            plan = perf.resolve_entry_plan("gut_run", req)
            assert plan is not preview
            assert plan["decision"] == "run"
            with perf.hold(plan):
                pass
        finally:
            perf.release_entry_plan()
        # 2) 登记的真租约已释放 → get_active 为 None → 重新 ask
        old = perf.ask(req)
        with perf.hold(old):
            pass  # 已释放租约
        perf.set_entry_plan(old)
        try:
            plan2 = perf.resolve_entry_plan("gut_run", req)
            assert plan2 is not old
            with perf.hold(plan2):
                pass
        finally:
            perf.release_entry_plan()
        # 3) 登记且外层 Hold 活跃 → 直接复用同一计划
        live = perf.ask(req)
        h = perf.hold(live)
        h.__enter__()
        perf.set_entry_plan(live, h)
        try:
            assert perf.resolve_entry_plan("gut_run", req) is live
        finally:
            h.__exit__(None, None, None)
            perf.release_entry_plan()

    def test_unreadable_and_unknown_kind_lease_scanned_conservatively(
            self, tmp_path, monkeypatch):
        """不可打开的活租约按保守上界计入（不伪造空闲）；协议外 kind 的
        活记录不计入也不删除。"""
        import os as _os

        root = self._root(tmp_path, monkeypatch)
        unreadable = root / "leases" / "u_noperm.lock"
        fd_a = self._write_header(unreadable, {
            "k": "l", "seq": 1, "pid": _os.getpid(), "mem": 1024,
            "cpu": 1, "ts": 1.0, "dl": 0, "id": "noperm"})
        fcntl.flock(fd_a, fcntl.LOCK_EX | fcntl.LOCK_NB)
        weird = root / "leases" / "u_weird.lock"
        fd_b = self._write_header(weird, {
            "k": "weird", "seq": 2, "pid": _os.getpid(), "mem": 99999,
            "cpu": 9, "ts": 1.0, "dl": 0, "id": "weird"})
        fcntl.flock(fd_b, fcntl.LOCK_EX | fcntl.LOCK_NB)
        unreadable.chmod(0o000)
        try:
            committed = perf.peek_committed_or_zeros()
        finally:
            unreadable.chmod(0o600)
            _os.close(fd_a)
            _os.close(fd_b)
        assert committed["mem_mib"] >= int(
            perf.POLICY["unknown_lease_mem_mib"]), committed
        assert weird.exists(), "协议外 kind 的活记录不得删除"

    def test_release_unknown_id_is_noop(self, tmp_path, monkeypatch):
        self._root(tmp_path, monkeypatch)
        perf.release("no-such-lease")
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        with perf.hold(plan):
            pass
        perf.release("no-such-lease")

    def test_dispatch_sampler_failure_keeps_effective(self, tmp_path,
                                                      monkeypatch):
        """重看采样失败不打断在跑任务（复核 M9：room 回退现值）。"""
        self._root(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 4, "timeout_s": 600,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "run"
        clock = {"t": 0.0}

        def _boom():
            raise RuntimeError("sampler down")

        class _Pool:
            def submit(self, fn, item):
                fut = concurrent.futures.Future()
                fut.set_result(fn(item))
                return fut

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=_boom) as h:
            clock["t"] = 45.0
            out = h.dispatch(_Pool(), lambda x: x, [0, 1])
            assert out == [0, 1]
            assert h.current() == plan["effective"]["granted"]
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_hold_pool_real_pool_with_unreadable_budget_root(
            self, tmp_path, monkeypatch):
        """预算根 leases 目录不可读 → 身份快照空集（不炸池工厂）。"""
        root = self._root(tmp_path, monkeypatch)
        captured = {}

        class _SyntheticRealPool(concurrent.futures.ProcessPoolExecutor):
            def __init__(self, max_workers=None, initializer=None,
                         initargs=()):
                captured.update({"max_workers": max_workers,
                                 "initargs": initargs})

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        leases = root / "leases"
        leases.chmod(0o000)
        try:
            plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                             "requested_jobs": 1, "timeout_s": 60,
                             "preview": True,
                             "snapshot": dict(ABUNDANT)})
            with perf.hold(plan) as h:
                h.pool(_SyntheticRealPool)
        finally:
            leases.chmod(0o700)
        assert captured["max_workers"] == 1
        assert captured["initargs"][0] == [], captured["initargs"]

    def test_dispatch_preview_replan_uses_zero_ledger_view(
            self, tmp_path, monkeypatch):
        """无租约 Hold（预览/回退）的重看：账本扫描走零视图、升档不经
        extend（upgrade_fn 直通）、账本零写入。"""
        self._root(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 4, "timeout_s": 600,
                         "preview": True, "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "run"
        assert "_perf_lease" not in plan, "预览计划不应携带租约"
        clock = {"t": 0.0}

        class _Pool:
            def submit(self, fn, item):
                fut = concurrent.futures.Future()
                fut.set_result(fn(item))
                return fut

        with perf.hold(plan, clock=lambda: clock["t"],
                       sampler=lambda: dict(ABUNDANT)) as h:
            clock["t"] = 45.0
            h.dispatch(_Pool(), lambda x: x, [0])
            clock["t"] = 106.0
            h.dispatch(_Pool(), lambda x: x, [1])
            assert h.current() >= 3, h.current()
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0, (
            "无租约 Hold 的重看/升档不得写账本")

    def test_coordinator_lock_busy_raises_named(self, tmp_path,
                                                monkeypatch):
        """协调锁被占持续超时 → `CoordinatorBusyError` 具名上抛（不静默
        假扫描）。"""
        import fcntl as _fcntl
        import os as _os
        import threading as _threading

        root = self._root(tmp_path, monkeypatch)
        lock_path = root / "coordinator.lock"
        holder = _os.open(str(lock_path), _os.O_RDWR)
        _fcntl.flock(holder, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
        try:
            # 协调锁默认忙等 5s 后具名上抛（默认值在签名处早绑定，
            # 不随 POLICY 运行时改写变化）
            with pytest.raises(perf.CoordinatorBusyError):
                perf.scan_committed(str(root))
        finally:
            _fcntl.flock(holder, _fcntl.LOCK_UN)
            _os.close(holder)

    def test_hold_fail_plan_raises_named(self):
        req = {"entry": "gut_run", "units": {"shard": 1},
               "requested_jobs": 1, "timeout_s": 60}
        base = perf.build_plan(request=req, snapshot=ABUNDANT,
                               committed={"mem_mib": 0, "cpu_weight": 0,
                                          "u_mib": 0,
                                          "scan_complete": True})
        timeout_plan = copy.deepcopy(base)
        timeout_plan.update({"decision": "fail"})
        timeout_plan["effective"].update({"reason": "budget_wait_timeout",
                                          "granted": 0, "now": 0})
        timeout_plan["run"]["pool"].update({"max_workers": 0, "ceiling": 0})
        with pytest.raises(perf.BudgetWaitTimeoutError):
            perf.hold(timeout_plan)
        unavail = copy.deepcopy(timeout_plan)
        unavail["effective"]["reason"] = "budget_unavailable"
        with pytest.raises(perf.BudgetUnavailableError):
            perf.hold(unavail)
