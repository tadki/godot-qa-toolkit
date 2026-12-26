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
