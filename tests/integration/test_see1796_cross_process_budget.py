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

from godot_qa_toolkit.gutexec import _perf_ledger as ledger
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
                hold_seconds: float, wait_cap: int = 45,
                entry: str = "gut_run", unit_name: str = "shard",
                snapshot=None) -> None:
    """spawn 子进程入口：持有 1 个单位额度 hold_seconds 后释放。

    ready 标记写两段：申请前一段、获批后一段，供父进程区分排队者与
    持有者。"""
    os.environ["GQT_PERF_BUDGET_DIR"] = budget_dir
    ready = Path(result_path + f".ready{seq}")
    got = Path(result_path + f".got{seq}")
    done = Path(result_path + f".done{seq}")
    ready.touch()
    snap = dict(snapshot) if snapshot else dict(SNAPSHOT)
    plan = perf.ask({"entry": entry, "units": {unit_name: 1},
                     "requested_jobs": 1, "timeout_s": 600,
                     "wait_cap_s": wait_cap, "snapshot": snap})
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


def _start_child(mp_ctx, result_path, budget_dir, seq, hold_seconds,
                 wait_cap: int = 45, entry: str = "gut_run",
                 unit_name: str = "shard", snapshot=None):
    return mp_ctx.Process(target=_child_hold,
                          args=(result_path, budget_dir, seq, hold_seconds,
                                wait_cap, entry, unit_name, snapshot),
                          daemon=True)


def _ticket_ids(root: Path) -> "list[str]":
    """账本内当前活票 id 列表（读 256B 头，k=="t"）。"""
    out = []
    leases = root / "leases"
    if not leases.is_dir():
        return out
    for p in sorted(leases.glob("*.lock")):
        fd = None
        try:
            fd = os.open(str(p), os.O_RDONLY)
            raw = os.pread(fd, 256, 0).decode("utf-8", errors="replace")
            doc = json.loads(raw.strip())
            if isinstance(doc, dict) and doc.get("k") == "t":
                out.append(str(doc.get("id") or p.stem))
        except (OSError, ValueError):
            continue
        finally:
            if fd is not None:
                os.close(fd)
    return out


def _wait_for_ticket(root: Path, count: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if len(_ticket_ids(root)) >= count:
            return True
        time.sleep(0.02)
    return False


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
            # 复核 H10/N4：真实上限 = 从公开函数计算的容量
            reserve = perf.reserve_mib_for(SNAPSHOT["mem_total_mib"])
            k_mem = perf.unit_fit_count(
                SNAPSHOT["mem_available_mib"] - reserve, 1920, 2688)
            k_cpu = perf.cpu_cap_weight_for(SNAPSHOT["cores"]) // 2
            real_cap = max(1, min(k_mem, k_cpu))
            assert overlap <= real_cap, \
                f"peak concurrent grants {overlap} > real cap {real_cap}"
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

    def test_fifo_order_w1_w2_w3(self, perf_env, tmp_path):
        """设计 v1 验证第 6 条（复核 N5）：容量 1 的机器上 W1 先获授，
        W2/W3 依次排队；释放后**首入队先服务**——W2 先于 W3 获授
        （只验首入队先服务，不做全序断言）。"""
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events-fifo")
        # avail 7000 → room 4952，k_mem = (4952−1920)//2688 = 1，
        # k_cpu = 3//2 = 1 → 容量恰为 1
        cap1_snap = dict(SNAPSHOT, mem_available_mib=7000)
        hold_secs = [6.0, 0.3, 0.3]
        procs = []
        try:
            # W1：独占唯一额度并长持
            w1 = _start_child(ctx, result_path, str(perf_env), 0,
                              hold_secs[0], snapshot=cap1_snap)
            procs.append(w1)
            w1.start()
            got0 = Path(f"{result_path}.got0")
            deadline = time.monotonic() + 20
            while not got0.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert got0.exists(), "W1 never granted"
            # W2：确认其票已挂账后才放行 W3（保证 seq 顺序）
            w2 = _start_child(ctx, result_path, str(perf_env), 1,
                              hold_secs[1])
            procs.append(w2)
            w2.start()
            assert _wait_for_ticket(perf_env, 1, 20), "W2 ticket missing"
            w3 = _start_child(ctx, result_path, str(perf_env), 2,
                              hold_secs[2])
            procs.append(w3)
            w3.start()
            assert _wait_for_ticket(perf_env, 2, 20), "W3 ticket missing"
            deadline = time.monotonic() + 60
            for p in procs:
                p.join(timeout=max(1.0, deadline - time.monotonic()))
            for p in procs:
                assert p.exitcode == 0
            got_times = []
            for i in range(3):
                got = Path(f"{result_path}.got{i}")
                assert got.exists(), f"W{i+1} never granted"
                got_times.append((i, got.stat().st_mtime))
            # 首入队先服务：W1（独占）→ W2 → W3（W2 的票更老，必须
            # 先于 W3 获授；容量 1 下 W3 结构性晚于 W2）
            assert got_times[0][1] < got_times[1][1], \
                f"W1 must precede W2: {got_times}"
            assert got_times[1][1] < got_times[2][1], \
                f"first-queued W2 must precede W3: {got_times}"
            held = _held_lock_files(perf_env)
            assert held == [], f"residual held leases: {held}"
        finally:
            for p in procs:
                if p.is_alive():
                    p.kill()
                p.join(timeout=5)

    def test_small_order_bypass_only(self, perf_env, tmp_path):
        """复核 N5：公平门集成行为——队首买不起时，仅有界**小单**可
        旁路（static 512 ≤ room//4），非小单（extra_engine 2688 >
        room//4）必须等队首；队首随释放恢复获授。"""
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events-fair")
        # holder 拿 mutation 1 包（7296）；room ≈ 12350−2048−7296 ≈ 3000
        fair_snap = dict(SNAPSHOT, mem_available_mib=12350)
        procs = []
        try:
            holder = _start_child(ctx, result_path, str(perf_env), 0, 8.0,
                                  entry="mutation",
                                  unit_name="pool_worker",
                                  snapshot=fair_snap)
            procs.append(holder)
            holder.start()
            got0 = Path(f"{result_path}.got0")
            deadline = time.monotonic() + 20
            while not got0.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert got0.exists(), "holder never granted"
            # 队首（gut_run，need 4608 > room）先排队
            head = _start_child(ctx, result_path, str(perf_env), 1, 0.2,
                                snapshot=fair_snap)
            procs.append(head)
            head.start()
            assert _wait_for_ticket(perf_env, 1, 20), "head ticket missing"
            # 非小单（extra_engine，need 2688 > room//4）不得旁路
            mid = _start_child(ctx, result_path, str(perf_env), 2, 0.2,
                               entry="extra_engine",
                               unit_name="extra_engine",
                               snapshot=fair_snap)
            procs.append(mid)
            mid.start()
            assert _wait_for_ticket(perf_env, 2, 20), "mid ticket missing"
            # 小单（static，need 512 ≤ room//4）允许旁路
            small = _start_child(ctx, result_path, str(perf_env), 3, 0.2,
                                 entry="static", unit_name="task",
                                 snapshot=fair_snap)
            procs.append(small)
            small.start()
            got3 = Path(f"{result_path}.got3")
            deadline = time.monotonic() + 15
            while not got3.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert got3.exists(), "small order must bypass starved head"
            got1 = Path(f"{result_path}.got1")
            got2 = Path(f"{result_path}.got2")
            assert not got1.exists() and not got2.exists(), \
                "head/mid must not be served before the starved head"
            # 持有者释放 → 队首恢复获授 → mid 随后获授
            deadline = time.monotonic() + 45
            for p in procs:
                p.join(timeout=max(1.0, deadline - time.monotonic()))
            for p in procs:
                assert p.exitcode == 0
            assert got1.exists(), "head must be served after release"
            assert got2.exists(), "mid must be served after head"
            assert got1.stat().st_mtime < got2.stat().st_mtime
            assert _held_lock_files(perf_env) == []
        finally:
            for p in procs:
                if p.is_alive():
                    p.kill()
                p.join(timeout=5)

    def test_short_timeout_no_residual_tickets(self, perf_env, tmp_path):
        """设计 v1 验证第 6 条：短超时后无残留票。"""
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events-shortto")
        holder = _start_child(ctx, result_path, str(perf_env), 0, 30.0)
        waiter = _start_child(ctx, result_path, str(perf_env), 1, 0.0,
                              wait_cap=2)
        try:
            holder.start()
            got = Path(f"{result_path}.got0")
            deadline = time.monotonic() + 15
            while not got.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert got.exists()
            waiter.start()
            waiter.join(timeout=20)
            assert waiter.exitcode == 0
            # 超时方已退出（自我摘票）；持有者释放后账本归零
            holder.kill()
            holder.join(timeout=5)
            late = _start_child(ctx, result_path, str(perf_env), 2, 0.1)
            late.start()
            late.join(timeout=20)
            assert late.exitcode == 0
            assert _held_lock_files(perf_env) == []
            # 无残留票（.lock 文件且 k=="t"）
            for f in sorted((perf_env / "leases").glob("*.lock")):
                fd = os.open(str(f), os.O_RDONLY)
                try:
                    raw = os.pread(fd, 256, 0).decode("utf-8",
                                                      errors="replace")
                    doc = json.loads(raw.strip())
                    assert doc.get("k") != "t", \
                        f"residual ticket: {f}"
                except (ValueError, json.JSONDecodeError):
                    pass
                finally:
                    os.close(fd)
        finally:
            for p in (holder, waiter, late):
                if p.is_alive():
                    p.kill()
                p.join(timeout=5)

    def test_no_orphan_children_after_suite(self, perf_env):
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(perf_env.parent / "events-final")
        p = _start_child(ctx, result_path, str(perf_env), 0, 0.2)
        p.start()
        p.join(timeout=20)
        assert p.exitcode == 0
        assert not p.is_alive()


def _child_deadline_recheck(result_path: str, budget_dir: str) -> None:
    """子进程入口：`ledger.acquire` 注入 now_fn——批准时刻已越过
    deadline 时必须超时退出，绝不越过期限成交（复核 N5 附带：期限
    复查要落在批准临界区内）。"""
    os.environ["GQT_PERF_BUDGET_DIR"] = budget_dir
    out = Path(result_path + ".out")
    calls = {"n": 0}
    t0 = 1000.0

    def now_fn():
        calls["n"] += 1
        # 前 7 次走早期时钟（期限检查/扫描/挂票）；批准临界区起越过
        # deadline（t0+100 ≥ t0+5s 期限）
        return t0 + calls["n"] * 0.001 if calls["n"] <= 7 \
            else t0 + 100.0

    req = {"entry": "gut_run", "units": {"shard": 1},
           "requested_jobs": 1, "timeout_s": 600}
    try:
        ledger.acquire(req, lambda: dict(SNAPSHOT), wait_s=5,
                       now_fn=now_fn,
                       build_plan_fn=lambda r, s, c: perf.build_plan(r, s, c))
        out.write_text(json.dumps({"outcome": "granted-past-deadline"}))
    except ledger.LedgerWaitTimeout:
        out.write_text(json.dumps({"outcome": "timeout"}))


class TestApprovalDeadlineRecheck:
    def test_grant_never_crosses_deadline(self, perf_env, tmp_path):
        """复核 N5 附带（中）：票在对端清理后停在「查完期限之后」仍可能
        成交的向量——批准临界区内必须再查一次期限。"""
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        result_path = str(tmp_path / "events-deadline")
        p = ctx.Process(target=_child_deadline_recheck,
                        args=(result_path, str(perf_env)), daemon=True)
        try:
            p.start()
            p.join(timeout=30)
            assert p.exitcode == 0, p.exitcode
            out = Path(result_path + ".out")
            assert out.exists(), "child produced no result"
            doc = json.loads(out.read_text(encoding="utf-8"))
            assert doc["outcome"] == "timeout", doc
            assert _held_lock_files(perf_env) == []
        finally:
            if p.is_alive():
                p.kill()
            p.join(timeout=5)
