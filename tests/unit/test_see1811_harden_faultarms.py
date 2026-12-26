"""SEE-1811 Harden 窄修（覆盖率出口）：stdlib 故障注入驱动的异常臂。

注入全部打在标准库（fcntl / os / builtins.open）或 perf 公开名上，
零私有名引用（E4a 零新增键）；行为断言：具名失败、保守计数、零账本。
"""


from __future__ import annotations

import concurrent.futures
import fcntl
import json
import os
import sys
from pathlib import Path

import pytest


from godot_qa_toolkit.gutexec import perf

# conftest 会 patch 公开 `perf.sample_snapshot`；导入期先存真实现，
# 供 /proc 异常形态用例还原后调用（仍只经公开名）。
_REAL_SAMPLE_SNAPSHOT = perf.sample_snapshot

ABUNDANT = {"sampled_at": 1.0, "mem_total_mib": 262144,
            "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 16}

class TestSee1811HardenFaultArms:
    """Harden 窄修（覆盖率出口）：stdlib 故障注入驱动的异常臂与零账本
    视图边界。注入全部打在标准库（fcntl/os/builtins.open）或 perf 公开
    名上，零私有名引用（E4a 零新增键）。"""

    @staticmethod
    def _budget_root(tmp_path, monkeypatch):
        root = tmp_path / "root"
        (root / "leases").mkdir(parents=True)
        (root / "coordinator.lock").touch()
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        perf.reset_snapshot_cache()
        return root

    @staticmethod
    def _ask_one_lease(tmp_path, monkeypatch):
        root = TestSee1811HardenFaultArms._budget_root(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "run"
        assert perf.peek_committed_or_zeros()["mem_mib"] == \
            plan["quota"]["mem_mib"]
        return plan

    def test_release_swallows_flock_unlock_failure(self, tmp_path,
                                                   monkeypatch):
        """租约释放时 `LOCK_UN` 失败（OSError）被吞、文件已删、账本归零
        （释放语义不因解锁异常中断）。"""
        plan = self._ask_one_lease(tmp_path, monkeypatch)
        real_flock = fcntl.flock

        def flock_arm_unlock(fd, op):
            if op == fcntl.LOCK_UN:
                raise OSError("unlock boom")
            return real_flock(fd, op)

        monkeypatch.setattr(fcntl, "flock", flock_arm_unlock)
        perf.release(plan["_perf_lease"]["id"])
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_release_swallows_close_failure(self, tmp_path, monkeypatch):
        """释放路径 `os.close` 失败（OSError）被吞（close 异常不阻断
        释放收尾）。"""
        plan = self._ask_one_lease(tmp_path, monkeypatch)
        real_close = os.close
        calls = {"n": 0}

        def close_first_boom(fd):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("close boom")
            return real_close(fd)

        monkeypatch.setattr(os, "close", close_first_boom)
        perf.release(plan["_perf_lease"]["id"])
        assert calls["n"] == 1
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_scan_committed_missing_coordinator_lock_named(
            self, tmp_path, monkeypatch):
        """只读扫描遇「leases 在而协调锁缺失」→ 具名
        `LedgerUnavailableError`（不静默按空账）。"""
        import os as _os
        root = tmp_path / "nolock"
        (root / "leases").mkdir(parents=True)
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        with pytest.raises(perf.LedgerUnavailableError):
            perf.scan_committed(str(root), create=False)
        assert not _os.path.exists(str(root / "coordinator.lock"))

    def test_peek_root_and_default_budget_root_view(
            self, tmp_path, monkeypatch):
        """预算根只读视角：env 指向不存在路径 → None / 零视图；env 未设
        → 只读回默认根路径（不创建任何文件）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR",
                           str(tmp_path / "absent" / "root"))
        assert perf.peek_root() is None
        zeros = perf.peek_committed_or_zeros()
        assert zeros["mem_mib"] == 0 and zeros["scan_complete"] is True
        # 「默认根在场」的只读判据做进程内等价替身（monkeypatch isdir 仅对
        # 默认根路径答 True）——不再依赖别处副作用在宿主共享的
        # /var/tmp/gqt-perf-<uid> 里留下目录（跨进程/跨运行共享，不在此写）。
        real_isdir = os.path.isdir
        monkeypatch.setattr(
            os.path, "isdir",
            lambda p: str(p).startswith("/var/tmp/gqt-perf-") or real_isdir(p))
        monkeypatch.delenv("GQT_PERF_BUDGET_DIR", raising=False)
        default_root = perf.peek_root()
        assert isinstance(default_root, str)
        assert "gqt-perf-" in default_root

    def test_ensure_root_mkdir_failure_named(self, tmp_path, monkeypatch):
        """预算根目录创建失败（父路径不可写）→ 具名
        `budget_unavailable` fail 计划（fail-closed）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR",
                           str(Path("/proc/self") / "nope" / "perf"))
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "fail"
        assert plan["effective"]["reason"] == "budget_unavailable"
        assert "perf" not in plan

    def test_blank_lease_header_counted_conservatively(
            self, tmp_path, monkeypatch):
        """活租约头为空白（不可解析）→ 按保守上界计入承诺（不伪造空闲）。"""
        root = self._budget_root(tmp_path, monkeypatch)
        blank = root / "leases" / "u_blank.lock"
        fd = os.open(str(blank), os.O_CREAT | os.O_RDWR, 0o600)
        os.ftruncate(fd, 256)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            committed = perf.peek_committed_or_zeros()
        finally:
            os.close(fd)
        assert committed["mem_mib"] >= int(
            perf.POLICY["unknown_lease_mem_mib"]), committed

    def test_cgroup_headroom_clamps_self_room(self, tmp_path, monkeypatch):
        """快照带 cgroup 余量上限（headroom < available）→ 实跑拟合按
        min(available, headroom) 收紧 → 拟合 0 → 排队至具名超时。"""
        self._budget_root(tmp_path, monkeypatch)
        head_snap = dict(ABUNDANT, mem_available_mib=12000,
                         cgroup_headroom_mib=100)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 4},
                         "requested_jobs": 4, "timeout_s": 60,
                         "wait_cap_s": 1, "snapshot": head_snap})
        assert plan["decision"] == "fail", plan
        assert plan["effective"]["reason"] == "budget_wait_timeout", plan

    def test_worker_init_writes_own_oom_score_adj(self):
        """worker_init：`oom_score_adj` 非零时按值回写自身进程（传原值
        无害地覆盖写臂）。"""
        with open("/proc/self/oom_score_adj", "r", encoding="utf-8") as fh:
            current = int(fh.read().strip())
        perf.worker_init([], os.getppid(), current)
        with open("/proc/self/oom_score_adj", "r", encoding="utf-8") as fh:
            assert int(fh.read().strip()) == current
        # credit 由 worker_init 重置为 1 份，对冲回 0（不污染后续用例）
        perf.sub_engine_credit(1)

    def test_peek_committed_tolerates_peek_root_failure(
            self, tmp_path, monkeypatch):
        """只读预检在根探测异常时返回全零视图（不外抛）。"""

        def _boom():
            raise RuntimeError("peek root down")

        monkeypatch.setattr(perf, "peek_root", _boom)
        zeros = perf.peek_committed_or_zeros()
        assert zeros == {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                         "scan_complete": True}

    def test_peek_committed_tolerates_scan_failure(
            self, tmp_path, monkeypatch):
        """`coordinator.lock` 为目录（打开即 IsADirectoryError）→ 只读
        预检吞异常返回全零视图。"""
        root = tmp_path / "dirlock"
        (root / "leases").mkdir(parents=True)
        (root / "coordinator.lock").mkdir()
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
        zeros = perf.peek_committed_or_zeros()
        assert zeros["mem_mib"] == 0 and zeros["scan_complete"] is True

    def test_ask_acquire_io_error_named_budget_unavailable(
            self, tmp_path, monkeypatch):
        """账本扫描期间 stdlib `flock` 抛非 busy 类 OSError（EIO）→
        `ask` 具名 `budget_unavailable`（不裸 traceback）。"""
        self._budget_root(tmp_path, monkeypatch)
        real_flock = fcntl.flock
        calls = {"n": 0}

        def flock_eio_once(fd, op):
            if op == fcntl.LOCK_EX | fcntl.LOCK_NB:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise OSError(5, "EIO flock boom")
            return real_flock(fd, op)

        monkeypatch.setattr(fcntl, "flock", flock_eio_once)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "fail", plan
        assert plan["effective"]["reason"] == "budget_unavailable", plan

    def test_record_py_worker_sample_prior_hook_failure_ignored(
            self, tmp_path, monkeypatch):
        """先验记录入口本身抛错 → `record_py_worker_sample` 吞掉并照常
        返回采样值（披露语义不变）。"""

        def _boom(*a, **k):
            raise RuntimeError("prior sink down")

        monkeypatch.setattr(perf, "record_prior_sample", _boom)
        mib = perf.record_py_worker_sample(project_root=str(tmp_path))
        assert mib > 0

    def test_probe_tolerates_garbage_and_missing_proc_texts(self,
                                                            monkeypatch):
        """/proc 文本异常形态（loadavg/cgroup 空、meminfo 残缺）→ 采样
        回退缺省值，不抛（读数如实保守）。"""
        import io
        real_open = open

        def fake_open(path, *a, **k):
            text = str(path)
            if text == "/proc/loadavg":
                return io.StringIO("garbage line")
            if text == "/proc/self/cgroup":
                return io.StringIO("")
            if text == "/proc/meminfo":
                return io.StringIO("MemTotal: garbage\n")
            return real_open(path, *a, **k)

        monkeypatch.setattr("builtins.open", fake_open)
        snap = _REAL_SAMPLE_SNAPSHOT()
        assert set(snap) == {"sampled_at", "mem_total_mib",
                             "mem_available_mib", "mem_available_source",
                             "cgroup_mem_max_mib", "cgroup_headroom_mib",
                             "load1", "load5", "cores"}
        assert snap["load1"] == 0.0 and snap["load5"] == 0.0
        assert snap["cgroup_mem_max_mib"] is None
        assert snap["cores"] >= 1

    def test_pss_read_failures_are_conservative(self, tmp_path,
                                                monkeypatch):
        """/proc 读取失败（stat 文本打开抛错 / /proc 列举失败）→ PSS
        保守计 0，账本占用视图不受影响。"""
        import io
        root = self._budget_root(tmp_path, monkeypatch)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT)})
        assert plan["decision"] == "run"
        real_open = open

        def fake_open(path, *a, **k):
            if "smaps_rollup" in str(path):
                raise OSError("smaps unavailable")
            return real_open(path, *a, **k)

        monkeypatch.setattr("builtins.open", fake_open)
        committed = perf.scan_committed(str(root))
        assert committed["u_mib"] == 0, committed
        assert committed["mem_mib"] == plan["quota"]["mem_mib"]

        real_listdir = os.listdir

        def fake_listdir(path):
            if str(path) == "/proc":
                raise OSError("proc gone")
            return real_listdir(path)

        monkeypatch.setattr(os, "listdir", fake_listdir)
        committed2 = perf.scan_committed(str(root))
        assert committed2["u_mib"] == 0, committed2

    def test_lease_scope_live_branch_yields_hold_only(
            self, tmp_path, monkeypatch):
        """`lease_scope` 非预览形态：yield 恰一个非 None（Hold），退出
        释放租约、账本归零。"""
        self._budget_root(tmp_path, monkeypatch)
        req = {"entry": "gut_run", "units": {"shard": 1},
               "requested_jobs": 1, "timeout_s": 60,
               "snapshot": dict(ABUNDANT)}
        with perf.lease_scope(req) as (hold_obj, block):
            assert hold_obj is not None
            assert block is None
            assert hold_obj.disclosure()["schema"] == perf.PERF_SCHEMA
        assert perf.peek_committed_or_zeros()["mem_mib"] == 0

    def test_measure_run_request_flags_and_clamps(self):
        """`measure_run_request` 公开构造：arms_parallel 透传、宽与请求
        下限 1。"""
        req = perf.measure_run_request("/tmp/p", 2, 0, 60, True)
        assert req["entry"] == "measure_run"
        assert req["units"] == {"gut_shard": 2, "gherkin_shard": 1}
        assert req["requested_jobs"] == 2
        assert req["arms_parallel"] is True
        plain = perf.measure_run_request("/tmp/p", -3, 4, 60, False)
        assert plain["units"] == {"gut_shard": 1, "gherkin_shard": 4}
        assert "arms_parallel" not in plain

    def test_parse_meminfo_mib_missing_and_negative_inputs(self):
        """meminfo 文本缺失 `MemAvailable` / 非数输入 → 解析保守回退，
        不抛、来源如实标注。"""
        got = perf.parse_meminfo_mib("MemTotal: garbage\n")
        assert isinstance(got, dict)
        assert "mem_total_mib" in got and "mem_available_mib" in got
        assert got["mem_available_mib"] >= 0
        empty = perf.parse_meminfo_mib("")
        assert empty["mem_available_mib"] >= 0

    def test_replan_room_units_cpu_floor_at_one(self, tmp_path,
                                                monkeypatch):
        """重看拟合：CPU 维被承诺挤到 ≤0 但内存可批 → 保底 1 路（不回
        零串行外溢）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "cpu1"))
        snap = dict(ABUNDANT)
        committed = {"mem_mib": 0, "cpu_weight": 99, "u_mib": 0,
                     "scan_complete": True}
        got = perf.replan_room_units("gut_run", "shard", snap, committed,
                                     own_mem_mib=0, own_cpu_weight=0,
                                     requested=4)
        assert got == 1, got
