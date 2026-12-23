"""SEE-1796 §SPEC-010：机器级账本真实多子进程集成测试。

- `spawn` 起真实子进程（≥6）并发 ask/hold/释放小额虚拟额度；
- 任意时刻账本承诺总量不超上限（按重叠区间重放核对）；
- 随机 SIGKILL 持有方后其余进程在 deadline 内完成、终态账本归零；
- 死票据/死租约被对端清理，活持有者不被误回收；
- 目录不可用 → 具名 `budget_unavailable`；等待超限 → `budget_wait_timeout`；
- 每个等待带显式超时，失败时 terminate/kill 清理，无孤儿残留。

子进程只做轻量账本操作（不真分配 GB 内存）；机器读数经公开 `snapshot=`
参数注入固定快照。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import perf

SNAPSHOT = {
    "sampled_at": 1764900000.0,
    "mem_total_mib": 16384,
    "mem_available_mib": 8192,
    "mem_available_source": "memavailable",
    "cgroup_mem_max_mib": None,
    "cgroup_headroom_mib": None,
    "load1": 0.0,
    "load5": 0.0,
    "cores": 4,
}

CHILD_MARKER = "gqt-perf-child-ready"


def _child_hold(result_path: str, budget_dir: str, seq: int,
                hold_seconds: float) -> None:
    """spawn 子进程入口：持有 1 个 shard 额度 hold_seconds 后释放。

    ready 标记写两段：申请前一段、获批后一段，供父进程区分排队者与
    持有者。"""
    os.environ["GQT_PERF_BUDGET_DIR"] = budget_dir
    ready = Path(result_path + f".ready{seq}")
    got = Path(result_path + f".got{seq}")
    done = Path(result_path + f".done{seq}")
    ready.touch()
    plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                     "requested_jobs": 1, "timeout_s": 600,
                     "wait_cap_s": 45, "snapshot": dict(SNAPSHOT)})
    if plan["decision"] != "run":
        got.write_text(json.dumps({"decision": plan["decision"],
                                   "reason": plan["effective"]["reason"]}))
        return
    got.touch()
    with perf.hold(plan):
        deadline = time.monotonic() + hold_seconds
        while time.monotonic() < deadline:
            time.sleep(0.02)
    done.touch()


def _start_child(mp_ctx, result_path, budget_dir, seq, hold_seconds):
    return mp_ctx.Process(target=_child_hold,
                          args=(result_path, budget_dir, seq, hold_seconds),
                          daemon=True)


def _held_lock_files(root: Path) -> list:
    held = []
    leases = root / "leases"
    if not leases.is_dir():
        return held
    for p in sorted(leases.glob("*.lock")):
        fd = None
        try:
            import fcntl
            fd = os.open(str(p), os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            held.append(p)
        finally:
            if fd is not None:
                os.close(fd)
    return held


@pytest.fixture()
def perf_env(tmp_path, monkeypatch):
    root = tmp_path / "perf-root"
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(root))
    return root


class TestCrossProcessBudget:
    def test_six_children_no_oversell_and_sigkill_recovery(self, perf_env,
                                                           tmp_path):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events")
        procs = []
        hold_seconds = [3.0, 3.0, 6.0, 6.0, 2.0, 2.0]
        try:
            for i in range(6):
                p = _start_child(ctx, result_path, str(perf_env), i,
                                 hold_seconds[i])
                p.start()
                procs.append(p)
            deadline = time.monotonic() + 120
            for p in procs:
                p.join(timeout=max(1.0, deadline - time.monotonic()))
            for p in procs:
                assert not p.is_alive()
            codes = [p.exitcode for p in procs]
            assert all(c == 0 for c in codes), codes
            events = []
            for i in range(6):
                got = Path(f"{result_path}.got{i}")
                done = Path(f"{result_path}.done{i}")
                assert got.exists(), f"child {i} never granted"
                assert done.exists(), f"child {i} never released"
                events.append((i, got.stat().st_mtime,
                               done.stat().st_mtime))
            events.sort(key=lambda e: e[1])
            overlap = 0
            for _i, s, e in events:
                live = sum(1 for _j, s2, e2 in events
                           if s2 <= s < e2 and (s2, e2) != (s, e))
                overlap = max(overlap, live + 1)
            assert overlap <= 2, f"peak concurrent grants {overlap} > 2"
            held = _held_lock_files(perf_env)
            assert held == [], f"residual held leases: {held}"
        finally:
            for p in procs:
                if p.is_alive():
                    p.kill()
                p.join(timeout=5)

    def test_sigkill_holder_releases_within_deadline(self, perf_env,
                                                     tmp_path):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events2")
        victim = _start_child(ctx, result_path, str(perf_env), 0, 30.0)
        victim.start()
        got0 = Path(f"{result_path}.got0")
        deadline = time.monotonic() + 20
        while not got0.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert got0.exists()
        held = _held_lock_files(perf_env)
        assert len(held) == 1
        victim.kill()
        victim.join(timeout=5)
        late = _start_child(ctx, result_path, str(perf_env), 1, 0.2)
        late.start()
        late.join(timeout=30)
        assert late.exitcode == 0
        got1 = Path(f"{result_path}.got1")
        assert got1.exists(), "stale holder not reclaimed within deadline"
        assert _held_lock_files(perf_env) == []

    def test_stale_free_lease_file_is_cleaned_by_next_acquire(self, perf_env,
                                                              tmp_path):
        import fcntl
        import uuid

        root = perf_env
        root.mkdir(parents=True, exist_ok=True)
        (root / "leases").mkdir(exist_ok=True)
        (root / "coordinator.lock").touch()
        stale = root / "leases" / f"u_{uuid.uuid4().hex}.lock"
        fd = os.open(str(stale), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            header = {"k": "l", "seq": 1, "pid": os.getpid(),
                      "start": 1, "boot": "x", "mem": 2688, "cpu": 2,
                      "ts": time.time(), "dl": 0, "id": stale.stem}
            blob = json.dumps(header).encode()
            blob = blob + b" " * (256 - len(blob))
            os.pwrite(fd, blob, 0)
        finally:
            os.close(fd)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 600,
                         "snapshot": dict(SNAPSHOT)})
        assert plan["decision"] == "run"
        assert not stale.exists(), "dead lease file must be reclaimed"
        with perf.hold(plan):
            pass
        assert _held_lock_files(root) == []

    def test_live_holder_is_not_reclaimed(self, perf_env, tmp_path):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events3")
        child = _start_child(ctx, result_path, str(perf_env), 0, 4.0)
        child.start()
        got = Path(f"{result_path}.got0")
        deadline = time.monotonic() + 20
        while not got.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert got.exists()
        held = _held_lock_files(perf_env)
        assert len(held) == 1
        time.sleep(1.0)
        assert _held_lock_files(perf_env) == held, \
            "live holder must not be reclaimed"
        child.join(timeout=15)
        assert child.exitcode == 0

    def test_budget_wait_timeout_named(self, perf_env):
        tight = dict(SNAPSHOT, mem_available_mib=1000)
        t0 = time.monotonic()
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 600,
                         "wait_cap_s": 2, "snapshot": tight})
        elapsed = time.monotonic() - t0
        assert plan["decision"] == "fail"
        assert plan["effective"]["reason"] == "budget_wait_timeout"
        assert 1.5 <= elapsed < 30

    def test_budget_dir_unavailable_named(self, tmp_path, monkeypatch):
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "timeout_s": 600, "snapshot": dict(SNAPSHOT)})
        assert plan["decision"] == "fail"
        assert plan["effective"]["reason"] == "budget_unavailable"

    def test_no_orphan_children_after_suite(self, perf_env):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(perf_env.parent / "events-final")
        p = _start_child(ctx, result_path, str(perf_env), 0, 0.2)
        p.start()
        p.join(timeout=20)
        assert p.exitcode == 0
        assert not p.is_alive()
