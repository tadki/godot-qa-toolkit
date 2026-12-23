"""SEE-1796 perf 机器级账本（私有模块）。

布局：`/var/tmp/gqt-perf-<uid>/`（env `GQT_PERF_BUDGET_DIR` 覆盖）：
- `coordinator.lock`：短互斥 flock（锁内只做目录扫描/头读写/额度判定，
  不 sleep、不 fsync、不取其它锁；抢锁超时=锁忙退避重试，不报错）；
- `leases/u_<uuid>.lock`：每票/租约一个文件，持有者全程持 flock
  （进程死亡内核放锁 → 零死账）；偏移 0 定长 256B 头（padded JSON），
  读写都在协调锁内（无撕裂）。

安全语义：活租约集合 = flock 探测 `EWOULDBLOCK` 的 `kind="l"` 记录；
空闲即死 → `st_ino` 核对后 unlink；`kind="t"` 票据过期由对端清理
（`deadline+grace` 后即便 flock 仍被持有也清，解 SIGSTOP 队首）；
活租约绝不按时间清。时间口径统一 `CLOCK_MONOTONIC`（跨进程同钟）。
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import stat
import time
import uuid as _uuid

from . import _perf_model as _model

HEADER_SIZE = 256
ENV_BUDGET_DIR = "GQT_PERF_BUDGET_DIR"
_POLL_INTERVAL_S = 0.02
_LOCK_TIMEOUT_S = 5.0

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
    _ensure_root(path)
    return path


def _ensure_root(path: str) -> None:
    try:
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            raise LedgerUnavailableError(
                f"budget root is not a directory: {path}")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise LedgerUnavailableError(
                f"budget root not owned by uid: {path}")
        os.chmod(path, 0o700)
    except FileNotFoundError:
        try:
            os.mkdir(path, mode=0o700)
        except FileExistsError:
            pass
        except OSError as e:
            raise LedgerUnavailableError(
                f"budget root mkdir failed: {path}: {e}") from e
    except OSError as e:
        raise LedgerUnavailableError(
            f"budget root unusable: {path}: {e}") from e
    leases = os.path.join(path, "leases")
    try:
        os.mkdir(leases, mode=0o700)
    except FileExistsError:
        pass
    except OSError as e:
        raise LedgerUnavailableError(
            f"budget leases dir failed: {leases}: {e}") from e


def _flock_nb(fd: int, op: int) -> bool:
    if fcntl is None:
        raise OSError("fcntl unavailable on this platform")
    try:
        fcntl.flock(fd, op)
        return True
    except OSError as e:
        if e.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise


class _Coordinator:
    """`coordinator.lock` 短互斥上下文；抢锁超时=锁忙（退避重试）。"""

    def __init__(self, root: str, timeout_s: float = _LOCK_TIMEOUT_S) -> None:
        self.root = root
        self.timeout_s = timeout_s
        self._fd = None

    def __enter__(self):
        path = os.path.join(self.root, "coordinator.lock")
        self._fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        deadline = time.monotonic() + self.timeout_s
        while True:
            if _flock_nb(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
                return self
            if time.monotonic() >= deadline:
                os.close(self._fd)
                self._fd = None
                raise CoordinatorBusyError("coordinator lock busy")
            time.sleep(_POLL_INTERVAL_S)

    def __exit__(self, exc_type, exc, tb):
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None
        return False


def _boot_id() -> str:
    try:
        with open("/proc/sys/kernel/random/boot_id", "r",
                  encoding="utf-8") as fh:
            return fh.read().strip()[:16]
    except OSError:
        return "boot"


def _proc_starttime(pid: int) -> "int | None":
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
            text = fh.read()
        tail = text[text.rindex(")") + 2:].split()
        return int(tail[19])
    except (OSError, ValueError, IndexError):
        return None


def _write_header(fd: int, header: dict) -> None:
    blob = json.dumps(header, separators=(",", ":")).encode("utf-8")
    if len(blob) > HEADER_SIZE:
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


def _unlink_if_ours(fd: int, path: str) -> None:
    if _stat_matches_fd(fd, path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def _stat_matches_fd(fd: int, path: str) -> bool:
    try:
        st_path = os.stat(path)
        st_fd = os.fstat(fd)
    except OSError:
        return False
    return (st_path.st_dev, st_path.st_ino) == (st_fd.st_dev, st_fd.st_ino)


def _scan_locked(root: str, now_mono: float,
                 grace_s: float) -> "tuple[list, list, bool]":
    """协调锁内扫描：返回 (活租约头列表, 活票头列表, 扫描是否完整)。

    空闲文件 = 死 → inode 核对后 unlink；活票过期 → 对端清理；
    打不开（EMFILE 等）→ 本轮扫描不完整（只放不授）。"""
    leases: list = []
    tickets: list = []
    complete = True
    leases_dir = os.path.join(root, "leases")
    try:
        names = sorted(os.listdir(leases_dir))
    except OSError:
        return leases, tickets, False
    for name in names:
        if not name.endswith(".lock"):
            continue
        path = os.path.join(leases_dir, name)
        try:
            fd = os.open(path, os.O_RDWR)
        except FileNotFoundError:
            continue
        except OSError:
            complete = False
            continue
        try:
            if _flock_nb(fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
                _unlink_if_ours(fd, path)
                os.close(fd)
                continue
            header = _read_header(fd)
            os.close(fd)
        except OSError:
            complete = False
            continue
        if not isinstance(header, dict):
            complete = False
            continue
        kind = header.get("k")
        if kind == "l":
            leases.append(header)
        elif kind == "t":
            deadline = float(header.get("dl", 0))
            if now_mono > deadline + grace_s:
                try:
                    fd2 = os.open(path, os.O_RDWR)
                except OSError:
                    continue
                try:
                    if _flock_nb(fd2, fcntl.LOCK_EX | fcntl.LOCK_NB):
                        _unlink_if_ours(fd2, path)
                    os.close(fd2)
                except OSError:
                    pass
            else:
                tickets.append(header)
    return leases, tickets, complete


def _tree_rss_mib(root_pid: int) -> int:
    """owner 进程树的 RSS MiB 和（`/proc/<pid>/statm`，去重 pid，跳过 Z）；
    读不到 = 0（保守：addback 变小 → 更谨慎）。"""
    import fcntl  # noqa: F401  （保持 fcntl 依赖显式）
    total_pages = 0
    seen = set()
    stack = [root_pid]
    try:
        page = os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        page = 4096
    while stack and len(seen) < 256:
        cur = stack.pop()
        if cur in seen or cur <= 0:
            continue
        seen.add(cur)
        try:
            with open(f"/proc/{cur}/stat", "r", encoding="utf-8") as fh:
                text = fh.read()
            tail = text[text.rindex(")") + 2:].split()
            if tail[0] == "Z":
                continue
            try:
                with open(f"/proc/{cur}/task/{cur}/children", "r",
                          encoding="utf-8") as cf:
                    for tok in cf.read().split():
                        stack.append(int(tok))
            except (OSError, ValueError):
                pass
            with open(f"/proc/{cur}/statm", "r", encoding="utf-8") as mf:
                rss_pages = int(mf.read().split()[1])
            total_pages += rss_pages
        except (OSError, ValueError, IndexError):
            continue
    return total_pages * page // (1024 * 1024)


def _ticket_need_mem(request: dict) -> int:
    """最小授予（base + 1×最大单位包）的 MiB 需求，供公平门判定。"""
    from . import _perf_model as model
    profile = model.PROFILES[request["entry"]]
    unit_max = max(int(u["mib"]) for u in profile["units"].values())
    return int(profile["base_mib"]) + unit_max


def _create_ticket(root: str, boot: str, pid: int, start, now_mono: float,
                   deadline_mono: float,
                   need_mem: int = 0) -> "tuple[str, int]":
    leases_dir = os.path.join(root, "leases")
    uid = _uuid.uuid4().hex
    path = os.path.join(leases_dir, f"u_{uid}.lock")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    try:
        if not _flock_nb(fd, fcntl.LOCK_EX | fcntl.LOCK_NB):
            raise OSError("fresh ticket lock must succeed")
        header = {"k": "t", "seq": int(now_mono * 1000), "pid": pid,
                  "start": start, "boot": boot, "mem": 0, "cpu": 0,
                  "need_mem": int(need_mem),
                  "ts": now_mono, "dl": deadline_mono, "id": uid}
        _write_header(fd, header)
    except OSError:
        os.close(fd)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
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
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


def acquire(request: dict, snapshot: dict, wait_s: float,
            now_fn=time.monotonic, build_plan_fn=None) -> dict:
    """排队获取额度：返回 `{"plan", "lease_id", "mem_mib", "cpu_weight",
    "waited_s"}`；超时抛 `LedgerWaitTimeout`（perf 层转具名）。"""
    root = budget_root()
    deadline = now_fn() + max(1.0, float(wait_s))
    started = now_fn()
    ticket_id = None
    boot = _boot_id()
    pid = os.getpid()
    start = _proc_starttime(pid)
    try:
        while True:
            now = now_fn()
            granted = False
            try:
                with _Coordinator(root):
                    leases, tickets, complete = _scan_locked(
                        root, now_fn(),
                        float(_model.POLICY["ticket_expiry_grace_s"]))
                    if not complete:
                        committed = None
                    else:
                        u_mib = sum(_tree_rss_mib(int(h["pid"]))
                                    for h in leases)
                        committed = {
                            "mem_mib": sum(int(h.get("mem", 0))
                                           for h in leases),
                            "cpu_weight": sum(int(h.get("cpu", 0))
                                              for h in leases),
                            "u_mib": u_mib,
                            "scan_complete": True,
                        }
                        probe_room = build_plan_fn(request, snapshot,
                                                   committed)
                        committed["room_mib"] = max(
                            0, min(int(snapshot["mem_total_mib"]),
                                   int(snapshot["mem_available_mib"])
                                   + u_mib)
                            - int(probe_room["quota"]["reserve_mib"])
                            - committed["mem_mib"])
                    if committed is not None:
                        older_blocking = [
                            t for t in tickets
                            if ticket_id is not None
                            and int(t.get("seq", 0)) < int(
                                _ACTIVE.get(ticket_id, {})
                                .get("header", {}).get("seq", 0))
                            and int(t.get("need_mem", 0)) <= committed.get(
                                "room_mib", 0)]
                        if not older_blocking:
                            plan = build_plan_fn(request, snapshot,
                                                 committed)
                            k = int(plan["effective"]["granted"])
                            if k >= 1:
                                if ticket_id is not None:
                                    _remove_held(ticket_id)
                                    ticket_id = None
                                lease_id = _grant_lease(
                                    root, plan, boot, pid, start, now_fn())
                                return {"plan": plan,
                                        "lease_id": lease_id,
                                        "mem_mib": int(
                                            plan["quota"]["mem_mib"]),
                                        "cpu_weight": int(
                                            plan["quota"]["cpu_weight"]),
                                        "waited_s": now_fn() - started}
                    if ticket_id is None:
                        ticket_id, _fd = _create_ticket(
                            root, boot, pid, start, now, deadline,
                            need_mem=_ticket_need_mem(request))
            except CoordinatorBusyError:
                pass
            if now_fn() >= deadline:
                if ticket_id is not None:
                    _remove_held(ticket_id)
                raise LedgerWaitTimeout(
                    f"perf budget wait exceeded {wait_s}s "
                    f"(entry={request.get('entry')})",
                    cap_s=wait_s,
                    source="perf budget wait: machine ledger")
            time.sleep(_POLL_INTERVAL_S)
    finally:
        if ticket_id is not None:
            _remove_held(ticket_id)


def model_POLICY_grace() -> float:
    from . import _perf_model
    return float(_perf_model.POLICY["ticket_expiry_grace_s"])


def _grant_lease(root: str, plan: dict, boot: str, pid: int, start,
                 now_mono: float) -> str:
    """把本进程已持 fd 的票升级为租约：同 fd 原子改头（协调锁内）；
    无票时新建租约文件。"""
    ticket_id = None
    for uid, info in list(_ACTIVE.items()):
        if info["header"].get("k") == "t":
            ticket_id = uid
            break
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
                  "start": start, "boot": boot, "mem": mem, "cpu": cpu,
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


def scan_committed(root: str) -> dict:
    """只读视图（replan/测试用）。"""
    with _Coordinator(root):
        leases, _tickets, complete = _scan_locked(root, time.monotonic(),
                                                  0.0)
    u_mib = sum(_tree_rss_mib(int(h["pid"])) for h in leases) \
        if complete else 0
    return {"mem_mib": sum(int(h.get("mem", 0)) for h in leases),
            "cpu_weight": sum(int(h.get("cpu", 0)) for h in leases),
            "u_mib": u_mib, "scan_complete": complete}


def get_active(lease_id: str) -> "dict | None":
    return _ACTIVE.get(lease_id)


def worker_init(inherited_fds: list, parent_pid: int,
                oom_score_adj: int) -> None:
    """池 worker initializer：①按 `(st_dev, st_ino)` 白名单关闭继承的
    账本 fd（绝不误关 multiprocessing 管道）；②`PR_SET_PDEATHSIG`；
    ③`getppid` 复查（覆盖 fork 后 prctl 前父已死的窗口）；④写自身
    `oom_score_adj`（失败仅记录）。"""
    import ctypes
    targets = set()
    for fd in inherited_fds:
        try:
            st = os.fstat(fd)
            targets.add((st.st_dev, st.st_ino))
        except OSError:
            continue
    if targets:
        try:
            for name in sorted(os.listdir("/proc/self/fd"),
                               key=lambda s: int(s)):
                try:
                    st = os.stat(f"/proc/self/fd/{name}")
                    if (st.st_dev, st.st_ino) in targets:
                        os.close(int(name))
                except (OSError, ValueError):
                    continue
        except OSError:
            pass
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(1, 9, 0, 0, 0)  # PR_SET_PDEATHSIG = 1; SIGKILL = 9
    except Exception:
        pass
    if os.getppid() != parent_pid:
        os._exit(128)
    if oom_score_adj:
        try:
            with open("/proc/self/oom_score_adj", "w",
                      encoding="utf-8") as fh:
                fh.write(str(int(oom_score_adj)))
        except OSError:
            pass


fcntl = __import__("fcntl")  # 模块级别名：_flock_nb/闭包共用
