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


class TestPublicHelperEdges:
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
