"""SEE-1796 perf 机器级账本（私有模块）。

布局：`/var/tmp/gqt-perf-<uid>/`（env `GQT_PERF_BUDGET_DIR` 覆盖）：
- `coordinator.lock`：短互斥 flock（锁内只做目录扫描/头读写/票据管理；
  PSS 读取在锁外；抢锁超时=锁忙退避重试，不报错）；
- `leases/u_<uuid>.lock`：每票/租约一个文件，持有者全程持 flock
  （进程死亡内核放锁 → 零死账）；偏移 0 定长 256B 头（padded JSON），
  读写都在协调锁内（无撕裂）。

安全语义（复核 H7 落地）：
- 活租约集合 = flock 探测 `EWOULDBLOCK` 的 `kind="l"` 记录；
- 空闲即死 → `st_ino` 核对后 unlink；
- `kind="t"` 票据过期（`now > deadline + grace`）由对端清理，
  **即便 flock 仍被持有也摘**（解 SIGSTOP 队首，L2 口径）；
- 协议外损坏/无法解析的**活**记录 → 保守按 `unknown_lease_*` 计入
  承诺（不伪造空闲、不伪造巨额）；
- 排队轮询：锁外 `200ms±20%` 抖动；**先查 deadline 再尝试批准，
  且批准临界区内再复查一次**（复核 N5：过期限者摘票退出，绝不成交）；
  先来先服务：seq 队首优先，仅队首买不起最小包且队首等待未满老化窗
  （60s）时允许有界小单旁路；
- 扩容（`extend`）：检查与写入在**同一段协调锁临界区**内原子完成
  （复核 N2），PSS 读取走秒级缓存避免持锁慢扫 `/proc`。
"""

from __future__ import annotations

import errno
import fcntl
import json
import math
import os
import random
import stat
import threading
import time
import uuid as _uuid

from . import _perf_model as _model
from . import _perf_probe as _probe

HEADER_SIZE = 256
ENV_BUDGET_DIR = "GQT_PERF_BUDGET_DIR"

# 本进程持有的票/租约（id → {fd, path, header}）。
_ACTIVE: dict = {}


class LedgerUnavailableError(Exception):
    """账本目录不可用（fail-closed）。"""


class CoordinatorBusyError(Exception):
    """协调锁持续被占（退避重试用，不直接对外）。"""


class LedgerWaitTimeout(Exception):
    """排队等待超限（perf 层转 `BudgetWaitTimeoutError`）。"""

    def __init__(self, message: str, cap_s: float, source: str) -> None:
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


def budget_root() -> str:
    root = os.environ.get(ENV_BUDGET_DIR, "").strip()
    if root:
        path = root
    else:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        path = f"/var/tmp/gqt-perf-{uid}"
    _ensure_root(path, allow_create=True)
    return path


def peek_root() -> "str | None":
    """只读视角：目录已存在则返回路径，不存在返回 None（不建任何文件，
    复核 M7）。"""
    root = os.environ.get(ENV_BUDGET_DIR, "").strip()
    if root:
        path = root
    else:
        uid = os.getuid() if hasattr(os, "getuid") else 0
        path = f"/var/tmp/gqt-perf-{uid}"
    if os.path.isdir(path):
        return path
    return None


def _ensure_root(path: str, allow_create: bool) -> None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if not allow_create:
            raise LedgerUnavailableError(
                f"budget root does not exist: {path}")
        try:
            os.mkdir(path, mode=0o700)
        except FileExistsError:
            pass
        except OSError as e:
            raise LedgerUnavailableError(
                f"budget root mkdir failed: {path}: {e}") from e
        st = os.lstat(path)
    except OSError as e:
        raise LedgerUnavailableError(
            f"budget root unusable: {path}: {e}") from e
    if not stat.S_ISDIR(st.st_mode):
        raise LedgerUnavailableError(
            f"budget root is not a directory: {path}")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        # 复核 L6：他人预占的同名目录 → fail-closed，不静默失去保护
        raise LedgerUnavailableError(
            f"budget root not owned by uid: {path}")
    try:
        os.chmod(path, 0o700)
    except OSError as e:
        raise LedgerUnavailableError(
            f"budget root chmod failed: {path}: {e}") from e
    leases = os.path.join(path, "leases")
    try:
        os.mkdir(leases, mode=0o700)
    except FileExistsError:
        pass
    except OSError as e:
        raise LedgerUnavailableError(
            f"budget leases dir failed: {leases}: {e}") from e


def _flock_nb(fd: int, op: int) -> bool:
    try:
        fcntl.flock(fd, op)
        return True
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise


class _Coordinator:
    """`coordinator.lock` 短互斥上下文；抢锁超时=锁忙（退避重试）。"""

    def __init__(self, root: str, timeout_s: float =
                 _model.POLICY["coordinator_lock_timeout_s"],
                 create: bool = True) -> None:
        self.root = root
        self.timeout_s = timeout_s
        self.create = create
        self._fd = None

    def __enter__(self):
        path = os.path.join(self.root, "coordinator.lock")
        flags = os.O_CREAT | os.O_RDWR if self.create else os.O_RDWR
        try:
            self._fd = os.open(path, flags, 0o600)
        except FileNotFoundError as e:
            raise LedgerUnavailableError(
                f"coordinator lock missing (read-only peek): {path}") from e
        deadline = time.monotonic() + self.timeout_s
        while True:
            if _flock_nb(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
                return self
            if time.monotonic() >= deadline:
                os.close(self._fd)
                self._fd = None
                raise CoordinatorBusyError("coordinator lock busy")
            time.sleep(_model.POLICY["poll_base_s"] / 10)

    def __exit__(self, exc_type, exc, tb):
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None
        return False


def _write_header(fd: int, header: dict) -> None:
    blob = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if len(blob) > 256:
        raise ValueError("perf lease header too large")
    os.pwrite(fd, blob + b" " * (HEADER_SIZE - len(blob)), 0)


def _read_header(fd: int) -> "dict | None":
    raw = os.pread(fd, HEADER_SIZE, 0)
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _stat_matches_fd(fd: int, path: str) -> bool:
    try:
        st_path = os.stat(path)
        st_fd = os.fstat(fd)
    except OSError:
        return False
    return (st_path.st_dev, st_path.st_ino) == (st_fd.st_dev, st_fd.st_ino)


def _unlink_if_ours(fd: int, path: str) -> None:
    try:
        st_path = os.stat(path)
        st_fd = os.fstat(fd)
    except OSError:
        return
    if (st_path.st_dev, st_path.st_ino) == (st_fd.st_dev, st_fd.st_ino):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def _scan_locked(root: str, now_mono: float, grace_s: float,
                 mutate: bool = True) -> "tuple[list, list]":
    """协调锁内扫描。返回 (活租约头列表, 活票头列表)。

    - 空闲文件 = 死 → inode 核对后 unlink；
    - `kind="t"` 且 `now > dl + grace` → 对端清理（**即使 flock 仍被
      持有也摘**，L2/SIGSTOP 口径）；
    - 活记录头不可解析（协议外损坏/篡改）→ 按保守上界
      `unknown_lease_mem_mib/cpu` 计入承诺（不伪造空闲、不巨额自锁）；
    - `mutate=False`（预览/只读视角，复核 R4 中 2）：不做任何对端
      清理——死租约与过期票跳过（不计数、不删除），清理留给实跑路径。
    """
    leases: list = []
    tickets: list = []
    leases_dir = os.path.join(root, "leases")
    try:
        names = sorted(os.listdir(leases_dir))
    except OSError:
        return leases, tickets
    for name in names:
        if not name.endswith(".lock"):
            continue
        path = os.path.join(leases_dir, name)
        try:
            fd = os.open(path, os.O_RDWR)
        except FileNotFoundError:
            continue
        except OSError:
            leases.append({"k": "l", "pid": 0, "mem":
                           _model.POLICY["unknown_lease_mem_mib"],
                           "cpu": _model.POLICY["unknown_lease_cpu"],
                           "ts": now_mono, "seq": 0, "id": name})
            continue
        held = not _flock_nb(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        header = _read_header(fd)
        if not held:
            # 空闲 = 死
            if mutate:
                _unlink_if_ours(fd, path)
            os.close(fd)
            continue
        if not isinstance(header, dict):
            leases.append({"k": "l", "pid": 0,
                           "mem": _model.POLICY["unknown_lease_mem_mib"],
                           "cpu": _model.POLICY["unknown_lease_cpu"],
                           "ts": now_mono, "seq": 0, "id": name})
            os.close(fd)
            continue
        kind = header.get("k")
        if kind == "l":
            leases.append(header)
            os.close(fd)
        elif kind == "t":
            deadline = float(header.get("dl", 0))
            if now_mono > deadline + grace_s:
                if mutate:
                    _unlink_if_ours(fd, path)
                os.close(fd)
            else:
                tickets.append(header)
                os.close(fd)
        else:
            os.close(fd)
    return leases, tickets


def _committed_from(leases: list) -> dict:
    return {"mem_mib": sum(int(h.get("mem", 0)) for h in leases),
            "cpu_weight": sum(int(h.get("cpu", 0)) for h in leases),
            "u_mib": 0, "scan_complete": True}


def scan_committed(root: str, create: bool = True,
                   mutate: bool = True) -> dict:
    """账本占用视图（replan/测试用）：PSS 用探针公开实现（复核 H8/M8）；
    `mutate=False` 为纯只读扫描（复核 R4 中 2：预览路径不做对端清理）。"""
    now_mono = time.monotonic()
    with _Coordinator(root, create=create):
        leases, _tickets = _scan_locked(
            root, now_mono, _model.POLICY["ticket_expiry_grace_s"],
            mutate=mutate)
    pids = [int(h.get("pid", 0)) for h in leases
            if int(h.get("pid", 0)) > 0]
    u_mib = _probe.pss_sum_mib(pids) if pids else 0
    out = _committed_from(leases)
    out["u_mib"] = min(u_mib, out["mem_mib"]) if out["mem_mib"] else 0
    out["leases"] = leases
    return out


def peek_committed(root: str) -> dict:
    """只读预检（复核 M7/R4 中 2）：目录或协调锁不存在 → 全零视图；
    **不创建也不删除任何文件**（含 `coordinator.lock`，死租约/过期票
    留给实跑路径清理）。"""
    zeros = {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
             "scan_complete": True}
    if not os.path.isdir(os.path.join(root, "leases")):
        return dict(zeros)
    if not os.path.exists(os.path.join(root, "coordinator.lock")):
        return dict(zeros)
    return scan_committed(root, create=False, mutate=False)


def _poll_sleep() -> None:
    """锁外 200ms±20% 抖动轮询（设计 v1 / 复核 H7）。"""
    base = float(_model.POLICY["poll_base_s"])
    jitter = float(_model.POLICY["poll_jitter"])
    time.sleep(base * (1.0 + random.uniform(-jitter, jitter)))


def acquire(request: dict, snapshot_sampler=None, wait_s: float = 180.0,
            now_fn=time.monotonic, build_plan_fn=None) -> dict:
    """排队获取额度：返回 `{"plan", "lease_id", "mem_mib", "cpu_weight",
    "waited_s"}`；超时抛 `LedgerWaitTimeout`。

    - **先查 deadline 再尝试批准**（复核 H7：过期限者摘票退出）；
    - 先来先服务：seq 队首优先；队首买不起最小包且队首等待未满
      老化窗（60s）时，允许有界小单旁路；
    - 机器读数每轮经 `snapshot_sampler()` 刷新（复核 H6）；
    - U（PSS）在锁外计算，锁内只扫目录与读写头（复核 H7/M8）。"""
    from ._perf_probe import pss_sum_mib

    root = budget_root()
    if snapshot_sampler is None:
        snapshot_sampler = _probe.sample_snapshot
    deadline = now_fn() + max(1.0, float(wait_s))
    started = now_fn()
    ticket_id = None
    pid = os.getpid()
    need_mem = _ticket_need_mem(request)
    try:
        while True:
            now = now_fn()
            # ① deadline 优先于批准（复核 H7）
            if now >= deadline:
                if ticket_id is not None:
                    _remove_held(ticket_id)
                raise LedgerWaitTimeout(
                    f"perf budget wait exceeded {wait_s}s "
                    f"(entry={request.get('entry')})",
                    cap_s=wait_s,
                    source="perf budget wait: machine ledger")
            granted_result = None
            try:
                with _Coordinator(root):
                    leases, tickets = _scan_locked(
                        root, now_fn(),
                        _model.POLICY["ticket_expiry_grace_s"])
                    committed = _committed_from(leases)
                    lease_pids = [int(h.get("pid", 0)) for h in leases
                                  if int(h.get("pid", 0)) > 0]
                    committed["now_mono"] = now_fn()
                    committed["leases"] = leases
                # ② PSS 在锁外读取（复核 H7）
                u_mib = pss_sum_mib(lease_pids) if lease_pids else 0
                committed["u_mib"] = min(u_mib, committed["mem_mib"]) \
                    if committed["mem_mib"] else 0
                # ③ 票据管理：挂票纳入协调锁临界区（os.open→flock 微窗
                # 内对端 mutating 扫描会把无锁新文件判「空闲」误删，实测
                # 可破坏首入队先服务）
                if ticket_id is None:
                    with _Coordinator(root):
                        ticket_id, _fd = _create_ticket(
                            root, pid, now_fn(), deadline, need_mem=need_mem)
                with _Coordinator(root):
                    leases, tickets = _scan_locked(
                        root, now_fn(),
                        _model.POLICY["ticket_expiry_grace_s"])
                    committed = _committed_from(leases)
                    committed["u_mib"] = min(u_mib,
                                             committed["mem_mib"]) \
                        if committed["mem_mib"] else 0
                    committed["now_mono"] = now_fn()
                    committed["leases"] = leases
                    plan = build_plan_fn(request, snapshot_sampler(),
                                         committed)
                    committed["room_mib"] = _self_room_mib(
                        request, snapshot_sampler, committed,
                        build_plan_fn, plan)
                    k = int(plan["effective"]["granted"])
                    if k >= 1 and _fair_to_grant(
                            tickets, ticket_id, committed, now,
                            _ticket_need_mem(request)):
                        # ④ 批准临界区内复查期限（复核 N5：票可能停在
                        # 查完期限之后被对端清理，绝不越过期限成交）
                        if now_fn() >= deadline:
                            raise LedgerWaitTimeout(
                                f"perf budget wait exceeded {wait_s}s "
                                f"(entry={request.get('entry')})",
                                cap_s=wait_s,
                                source="perf budget wait: machine "
                                       "ledger")
                        my_ticket = ticket_id
                        if my_ticket is not None:
                            _remove_held(my_ticket)
                            ticket_id = None
                        lease_id = _grant_lease(root, plan, pid,
                                                now_fn(),
                                                ticket_id=my_ticket)
                        granted_result = {"plan": plan,
                                          "lease_id": lease_id,
                                          "mem_mib": int(
                                              plan["quota"]["mem_mib"]),
                                          "cpu_weight": int(
                                              plan["quota"]["cpu_weight"]),
                                          "waited_s": now_fn() - started}
            except CoordinatorBusyError:
                pass
            if granted_result is not None:
                return granted_result
            _poll_sleep()
    finally:
        if ticket_id is not None:
            _remove_held(ticket_id)



def _self_room_mib(request: dict, snapshot_sampler, committed: dict,
                   build_plan_fn, plan: dict) -> int:
    """本进程可用总量（MiB）：以快照+账本占用为准，加回自己租约。"""
    snap = snapshot_sampler()
    m_eff = min(int(snap["mem_total_mib"]),
                int(snap.get("cgroup_mem_max_mib") or
                    snap["mem_total_mib"]))
    a_eff = int(snap["mem_available_mib"])
    head = snap.get("cgroup_headroom_mib")
    if head is not None:
        a_eff = min(a_eff, int(head))
    reserve = int(plan["quota"]["reserve_mib"])
    own = int((plan.get("_perf_lease") or {}).get("mem_mib", 0)) \
        if plan.get("_perf_lease") else int(plan["quota"]["mem_mib"])
    r_mem = int(committed.get("mem_mib", 0))
    u = min(int(committed.get("u_mib", 0)), r_mem)
    return max(0, min(m_eff, a_eff + u) - reserve - (r_mem - own))


def _fair_to_grant(tickets, my_ticket_id, committed, now, my_need_mem):
    """先来先服务 + 有界小单旁路（复核 N5/H7，设计 v1 口径）。

    - 我是队首 → 直接批；
    - 有更老活票：默认严格队首优先。仅当队首**当前买不起其最小包**
      且我自身是小单（`need_mem <= room // 4`，设计 v1 `min_cost_mib
      <= C_un // 4`）且队首等待未满老化窗（60s）时，允许**最多
      `jumpahead_max`（=2）张**更晚的票越过队首成交。
    """
    if not tickets:
        return True
    if my_ticket_id is None:
        return True
    mine = _ACTIVE.get(my_ticket_id)
    if mine is None:
        return False
    my_seq = int(mine["header"].get("seq", 0))
    older = sorted((t for t in tickets
                    if int(t.get("seq", 0)) < my_seq),
                   key=lambda t: int(t.get("seq", 0)))
    if not older:
        return True
    head = older[0]
    room = _committed_room(committed)
    head_need = int(head.get("need_mem", 0))
    if head_need <= room:
        return False  # 队首买得起 → 严格队首优先
    # 复核 N5：小单条件 — need_mem <= room // 4
    if my_need_mem > room // 4:
        return False  # 非小单，不得旁路
    head_age = now - float(head.get("ts", 0.0))
    if head_age >= float(_model.POLICY["jumpahead_head_age_s"]):
        return False  # 队首老化窗已过 → 冻结旁路
    newer_granted = sum(1 for h in committed.get("leases", [])
                        if float(h.get("ts", 0.0)) >
                        float(head.get("ts", 0.0)))
    return newer_granted < int(_model.POLICY["jumpahead_max"])

def _committed_room(committed: dict) -> int:
    return int(committed.get("room_mib", 0))


def _ticket_need_mem(request: dict) -> int:
    """最小授予（base + 1×最大单位包）的 MiB 需求，供公平门判定。"""
    profile = _model.PROFILES[request["entry"]]
    unit_max = max(int(u["mib"]) for u in profile["units"].values())
    return int(profile["base_mib"]) + unit_max


def _create_ticket(root: str, pid: int, now_mono: float,
                   deadline_mono: float, need_mem: int = 0) -> "tuple[str, int]":
    leases_dir = os.path.join(root, "leases")
    uid = _uuid.uuid4().hex
    path = os.path.join(leases_dir, f"u_{uid}.lock")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    if not _flock_nb(fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
        os.close(fd)
        raise OSError("fresh ticket lock must succeed")
    header = {"k": "t", "seq": int(now_mono * 1000), "pid": pid,
              "mem": 0, "cpu": 0, "need_mem": int(need_mem),
              "ts": now_mono, "dl": deadline_mono, "id": uid}
    _write_header(fd, header)
    _ACTIVE[uid] = {"fd": fd, "path": path, "header": header}
    return uid, fd


def _remove_held(held_id: str) -> None:
    info = _ACTIVE.pop(held_id, None)
    if info is None:
        return
    fd, path = info["fd"], info["path"]
    try:
        _unlink_if_ours(fd, path)
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def _grant_lease(root: str, plan: dict, pid: int, now_mono: float,
                 ticket_id: "str | None" = None) -> str:
    """把**本次 acquire 自己的票**（`ticket_id`）升级为租约：同 fd
    原子改头（协调锁内）；自己的票已被移除则新建租约文件（低 4 口径：
    不再回退去取 `_ACTIVE` 里第一张票）。"""
    if ticket_id is not None:
        info = _ACTIVE.get(ticket_id)
        if info is None or info["header"].get("k") != "t":
            ticket_id = None  # 自己的票已被移除 → 走新建路径
    mem = int(plan["quota"]["mem_mib"])
    cpu = int(plan["quota"]["cpu_weight"])
    if ticket_id is None:
        uid = _uuid.uuid4().hex
        path = os.path.join(root, "leases", f"u_{uid}.lock")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        if not _flock_nb(fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
            os.close(fd)
            raise OSError("fresh lease lock must succeed")
        header = {"k": "l", "seq": int(now_mono * 1000), "pid": pid,
              "mem": mem, "cpu": cpu,
              "ts": now_mono, "dl": 0, "id": uid}
        _write_header(fd, header)
        _ACTIVE[uid] = {"fd": fd, "path": path, "header": header}
        return uid
    info = _ACTIVE.pop(ticket_id)
    header = dict(info["header"])
    header.update({"k": "l", "mem": mem, "cpu": cpu})
    _write_header(info["fd"], header)
    _ACTIVE[ticket_id] = {"fd": info["fd"], "path": info["path"],
                          "header": header}
    return ticket_id


_PSS_CACHE: dict = {"mono": 0.0, "pids": frozenset(), "mib": 0}


def _pss_cached(pids: list) -> int:
    """PSS 秒级缓存读取（复核 N2：扩容临界区锁内取数走缓存，
    避免持锁慢扫 `/proc`；TTL 与采样缓存一致）。"""
    key = frozenset(pids)
    now = time.monotonic()
    if _PSS_CACHE["pids"] == key \
            and now - _PSS_CACHE["mono"] < _model.POLICY["sample_ttl_s"]:
        return int(_PSS_CACHE["mib"])
    val = _probe.pss_sum_mib(sorted(key)) if key else 0
    _PSS_CACHE["mono"] = now
    _PSS_CACHE["pids"] = key
    _PSS_CACHE["mib"] = int(val)
    return int(val)


def extend(lease_id, add_mem, add_cpu,
           build_plan_fn, request, snapshot_sampler):
    """扩容：扫描、余量检查与头写入在**同一段协调锁临界区**内原子
    完成（复核 N2）；批不到返回 False，两进程同时扩不超卖；
    升档被接受即租约头同步生效。"""
    info = _ACTIVE.get(lease_id)
    if info is None:
        return False
    root = budget_root()
    try:
        # PSS 预热在取协调锁之前（复核 R4 低 2：首次扩容不在锁内做
        # 完整 /proc 扫描；取锁后同 pid 集合命中秒级缓存）
        try:
            warm = scan_committed(root, create=False, mutate=False)
            _pss_cached([int(h.get("pid", 0)) for h in
                         warm.get("leases", [])
                         if int(h.get("pid", 0)) > 0])
        except (LedgerUnavailableError, CoordinatorBusyError):
            pass
        with _Coordinator(root):
            leases, _t = _scan_locked(
                root, time.monotonic(),
                _model.POLICY["ticket_expiry_grace_s"])
            committed = _committed_from(leases)
            pids = [int(h.get("pid", 0)) for h in leases
                    if int(h.get("pid", 0)) > 0]
            u_mib = _pss_cached(pids)
            committed["u_mib"] = min(u_mib, committed["mem_mib"]) \
                if committed["mem_mib"] else 0
            snap = snapshot_sampler()
            probe = build_plan_fn(request, snap, committed)
            reserve = int(probe["quota"]["reserve_mib"])
            m_eff = int(probe["telemetry"]["mem_total_mib"])
            a_eff = int(probe["telemetry"]["mem_available_mib"])
            own_mem = int(info["header"].get("mem", 0))
            own_cpu = int(info["header"].get("cpu", 0))
            room_self = min(m_eff, a_eff + committed["u_mib"]) \
                - reserve - (committed["mem_mib"] - own_mem)
            new_mem = own_mem + int(add_mem)
            cpu_cap = int(probe["quota"]["cpu_cap_weight"])
            ext = max(0.0, float(probe["telemetry"]["load1"])
                      - committed["cpu_weight"])
            allowed = max(1, cpu_cap - math.ceil(ext))
            new_cpu = own_cpu + int(add_cpu)
            cpu_ok = allowed - (committed["cpu_weight"] - own_cpu) \
                >= new_cpu
            if room_self < new_mem or not cpu_ok:
                return False
            # 同段锁内复核 inode 后原子改头（检查+写入无间隙）
            if not _stat_matches_fd(info["fd"], info["path"]):
                return False
            header = dict(info["header"])
            header["mem"] = new_mem
            header["cpu"] = new_cpu
            _write_header(info["fd"], header)
            info["header"] = header
        return True
    except (LedgerUnavailableError, CoordinatorBusyError):
        return False
    except OSError as e:
        raise LedgerUnavailableError(f"ledger I/O error: {e}") from e


def release(lease_id: str) -> None:
    """释放本进程租约：unlink（inode 核对）→ `LOCK_UN` → close。"""
    info = _ACTIVE.pop(lease_id, None)
    if info is None:
        return
    fd, path = info["fd"], info["path"]
    try:
        _unlink_if_ours(fd, path)
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def get_active(lease_id: str) -> "dict | None":
    return _ACTIVE.get(lease_id)


# SEE-1802 2B 返修（设计 §87/§777）：进程本地引擎 credit——外层租约窗口
# 充值/扣回，组合引擎门消费/归还；worker_init 重置 1 份。钩子供 perf
# 注册 fork 会话状态清理（PLAN_STACK/_ENTRY_PLAN/_HOLDS）。
_LOCAL_ENGINE_CREDIT: dict = {"n": 0}
_CREDIT_LOCK = threading.Lock()
_WORKER_CLEANUP_HOOKS: list = []


def add_engine_credit(n: int) -> None:
    with _CREDIT_LOCK:
        _LOCAL_ENGINE_CREDIT["n"] += max(0, int(n))


def sub_engine_credit(n: int) -> None:
    with _CREDIT_LOCK:
        _LOCAL_ENGINE_CREDIT["n"] = max(0, _LOCAL_ENGINE_CREDIT["n"] - max(0, int(n)))


def take_engine_credit() -> bool:
    with _CREDIT_LOCK:
        if _LOCAL_ENGINE_CREDIT["n"] > 0:
            _LOCAL_ENGINE_CREDIT["n"] -= 1
            return True
        return False


def give_engine_credit() -> None:
    with _CREDIT_LOCK:
        _LOCAL_ENGINE_CREDIT["n"] += 1


def worker_engine_credit() -> None:
    with _CREDIT_LOCK:
        _LOCAL_ENGINE_CREDIT["n"] = 1


def register_worker_cleanup(fn) -> None:
    _WORKER_CLEANUP_HOOKS.append(fn)


def worker_init(inherited_identities: list, parent_pid: int,
                oom_score_adj: int) -> None:
    """池 worker initializer：①按父进程 `os.stat` 预先得出的
    `(st_dev, st_ino)` 账本身份白名单（普通元组列表，fork/spawn/
    forkserver 三态均可 pickle）关闭本 worker 继承的账本 fd——fstat
    身份命中才关，绝不误关 multiprocessing 管道等非账本 fd，也不依赖
    fd 编号在 fork 后仍指向账本文件（复核 R4/R5 高 1）；关完即清空
    本 worker 的 `_ACTIVE` 登记（worker 从不合法持有父进程的票/租约，
    防 worker 侧误用已关闭的 fd 编号）；②`PR_SET_PDEATHSIG`；③父进程
    死亡复查（复核 M5：fork/spawn 下与传入出生父 pid 比，forkserver
    下 `getppid` 指向 forkserver，改用
    `multiprocessing.parent_process().is_alive()`）；④写自身
    `oom_score_adj`（失败仅记录）。"""
    targets = set()
    for item in inherited_identities or []:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            try:
                targets.add((int(item[0]), int(item[1])))
            except (TypeError, ValueError):
                continue
    if targets:
        try:
            for name in sorted(os.listdir("/proc/self/fd"),
                               key=lambda s: int(s)):
                try:
                    n = int(name)
                except ValueError:
                    continue
                if n in (0, 1, 2):
                    continue
                try:
                    st = os.stat(f"/proc/self/fd/{name}")
                    if (st.st_dev, st.st_ino) in targets:
                        os.close(n)
                except OSError:
                    continue
        except OSError:
            pass
    _ACTIVE.clear()
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(1, 9, 0, 0, 0)  # PR_SET_PDEATHSIG = 1; SIGKILL = 9
    except Exception:
        pass
    method = None
    parent_obj = None
    try:
        import multiprocessing
        method = getattr(multiprocessing.current_process(),
                         "_start_method", None)
        parent_obj = multiprocessing.parent_process()
    except Exception:
        pass
    gone = False
    if method in ("fork", "spawn") and parent_pid is not None \
            and int(parent_pid) > 0:
        # fork/spawn 腿：worker 父进程即池创建者，出生父 pid 变化 =
        # 创建者已死（覆盖 fork 后、prctl 前的死亡窗口）
        gone = os.getppid() != int(parent_pid)
    elif parent_obj is not None:
        # forkserver 腿：父进程对象消亡（sentinel 半关）= 创建链已断
        try:
            gone = not parent_obj.is_alive()
        except Exception:
            gone = False
    if gone:
        os._exit(128)
    if oom_score_adj:
        try:
            with open("/proc/self/oom_score_adj", "w",
                      encoding="utf-8") as fh:
                fh.write(str(int(oom_score_adj)))
        except OSError:
            pass
    # SEE-1802 2B 返修（高 3）：worker 不继承父会话状态——credit 重置
    # 1 份；perf 清理钩子清空 fork 继承的 PLAN_STACK/_ENTRY_PLAN/_HOLDS。
    worker_engine_credit()
    for _hook in list(_WORKER_CLEANUP_HOOKS):
        try:
            _hook()
        except Exception:
            pass
