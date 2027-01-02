"""D-013 返工第②步：续新运行时原语——进展感知挂死守卫、机器实测快照、原子断点存档。

- ``progress_spawn``：不设墙钟时限的运行时长子进程由**有无进展**判定——
  子进程在输出或 CPU 时间片上有进展就继续跑（不误伤长任务）；连续
  ``stall_s`` 秒零输出且零 CPU 进展判挂死，杀进程并抛具名 ``HangStallError``
  （调用链不重试、直接具名退出）。进程创建经 ``gutexec.engine`` 单点拉起
  原语（S8：src/ 内引擎拉起只在 gutexec/engine.py；本模块零 subprocess 调用）。
- ``measure_machine_snapshot``：机器负载/内存探针单源复用 ``gutexec.perf``
  的 ``sample_snapshot``（P1：探针实现只在 perf 探针文件）；引擎子进程峰值
  RSS 经 ``os.wait4`` 的 per-child ``ru_maxrss``（零 /proc 字符串）。
- ``RenewCheckpoint``：续跑断点存档（环境快照与选测指纹一致才沿用已完成
  批次；指纹变了或首轮则丢弃旧进度）。原子写（同目录 tmp + os.replace）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from types import SimpleNamespace


class HangStallError(RuntimeError):
    """挂死具名错误：连续 ``silent_s`` 秒零输出且零 CPU 进展。"""

    def __init__(self, message: str, *, silent_s: float, argv: list):
        super().__init__(message)
        self.silent_s = silent_s
        self.argv = list(argv)


def _cpu_ticks(pid: int):
    from godot_qa_toolkit.gutexec import _perf_probe as pp

    try:
        text = pp.read_text(f"/proc/{pid}/stat")
    except OSError:
        return None
    r = text.rfind(")")
    if r < 0:
        return None
    fields = text[r + 2:].split()
    try:
        return int(fields[11]) + int(fields[12])
    except (ValueError, IndexError):
        return None


def _drain_fd(fd: int, sink: list, counter: dict, key: str, lock: threading.Lock) -> None:
    """原始 fd 读取（os.read 有数据立即返回，不做 TextIOWrapper 满块阻塞）。"""
    try:
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            with lock:
                sink.append(chunk.decode("utf-8", errors="replace"))
                counter[key] = counter.get(key, 0) + len(chunk)
    except OSError:
        pass


def progress_spawn(stall_s: float, *, poll_s: float = 0.05):
    """返回兼容 ``subprocess.run`` 调用面（``argv, **kw``）的 spawn 可调用物：
    忽略墙钟 ``timeout`` kwarg，只按 ``stall_s`` 秒零进展判挂死。进程创建走
    ``gutexec.engine.spawn_worker_engine`` 单点原语（独立进程组 + PDEATHSIG，
    父进程被杀时引擎子进程自动随亡）。"""
    from godot_qa_toolkit.gutexec import engine

    stall = max(0.05, float(stall_s))

    def _spawn(argv, **kw):
        proc = engine.spawn_worker_engine(list(argv), cwd=kw.get("cwd"),
                                          env=kw.get("env"))
        try:
            proc.stdin.close()
        except OSError:
            pass
        out_chunks: list = []
        err_chunks: list = []
        counter: dict = {}
        lock = threading.Lock()
        t_out = threading.Thread(
            target=_drain_fd, args=(proc.stdout.fileno(), out_chunks, counter, "out", lock))
        t_err = threading.Thread(
            target=_drain_fd, args=(proc.stderr.fileno(), err_chunks, counter, "err", lock))
        t_out.start()
        t_err.start()
        last_active = time.monotonic()
        last_bytes = 0
        last_ticks = _cpu_ticks(proc.pid)
        try:
            while proc.poll() is None:
                time.sleep(poll_s)
                with lock:
                    total_bytes = counter.get("out", 0) + counter.get("err", 0)
                ticks = _cpu_ticks(proc.pid)
                advanced = (total_bytes != last_bytes
                            or (ticks is not None and ticks != last_ticks))
                last_bytes = total_bytes
                last_ticks = ticks
                now = time.monotonic()
                if advanced:
                    last_active = now
                elif now - last_active > stall:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    proc.wait()
                    t_out.join(timeout=2)
                    t_err.join(timeout=2)
                    raise HangStallError(
                        f"hang stall detected: no stdout/stderr output and no CPU "
                        f"progress for {now - last_active:.2f}s (limit {stall:.2f}s); "
                        f"process killed and aborted (named exit)",
                        silent_s=now - last_active, argv=list(argv))
        finally:
            t_out.join(timeout=5)
            t_err.join(timeout=5)
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass
        return SimpleNamespace(returncode=proc.returncode,
                               stdout="".join(out_chunks),
                               stderr="".join(err_chunks))

    return _spawn


_ISOLATED_ENV_KEYS = ("HOME", "XDG_DATA_HOME", "TMPDIR",
                      "XDG_CONFIG_HOME", "XDG_CACHE_HOME")


def isolated_probe_env() -> tuple[dict, str]:
    """给内存探针子进程造一次性隔离环境（不继承真实 HOME/XDG/TMPDIR）。

    复用与 GUT 批进程同源的键集合（另含 CONFIG/CACHE/RUNTIME 一并隔离）；
    返回 ``(env, cleanup_root)``，用毕必须调 ``remove_isolated_probe_env``。
    """
    # 隔离键名与 ledger_gut_leg.batch_env 同源一致；不 import 对方以免 Bazel deps 成环
    root = tempfile.mkdtemp(prefix="gqt-probe-iso-")
    dirs = {name: os.path.join(root, sub)
            for name, sub in (("home", "home"), ("xdg_data", "xdg_data"),
                              ("tmp", "tmp"), ("cfg", "xdg_config"),
                              ("cache", "xdg_cache"), ("run", "xdg_runtime"))}
    for p in dirs.values():
        os.makedirs(p, mode=0o700, exist_ok=True)
    env = {"XDG_DATA_HOME": dirs["xdg_data"], "HOME": dirs["home"],
           "TMPDIR": dirs["tmp"], "XDG_CONFIG_HOME": dirs["cfg"],
           "XDG_CACHE_HOME": dirs["cache"], "XDG_RUNTIME_DIR": dirs["run"]}
    full = dict(os.environ)
    full.update(env)
    return full, root


def remove_isolated_probe_env(cleanup_root: str) -> None:
    if cleanup_root and Path(cleanup_root).is_dir():
        shutil.rmtree(cleanup_root)


def _probe_env_with_isolation(env: dict | None) -> tuple[dict, str]:
    iso, cleanup_root = isolated_probe_env()
    merged = dict(env) if env is not None else dict(os.environ)
    for k in _ISOLATED_ENV_KEYS + ("XDG_RUNTIME_DIR",):
        merged.pop(k, None)
    merged.update(iso)
    return merged, cleanup_root


def measure_child_peak_rss_mib(argv: list, *, cwd: str | None = None,
                               env: dict | None = None,
                               timeout_s: float = 60.0) -> dict:
    """起一个真实子进程并用 ``os.wait4`` 的 per-child ``ru_maxrss`` 测峰值 RSS。
    子进程一律使用隔离一次性 HOME/XDG_DATA_HOME/TMPDIR（§SPEC-048），用完清理。"""
    proc_env, cleanup_root = _probe_env_with_isolation(env)
    try:
        return _measure_child_rss_in_env(argv, cwd, proc_env, timeout_s)
    finally:
        remove_isolated_probe_env(cleanup_root)


def _measure_child_rss_in_env(argv: list, cwd: str | None,
                              proc_env: dict, timeout_s: float) -> dict:
    devnull = os.open(os.devnull, os.O_RDWR)
    target_argv = list(argv)
    fa = [(os.POSIX_SPAWN_DUP2, devnull, fd) for fd in (0, 1, 2)]
    try:
        # Python 标准库 posix_spawn 无 chdir file action（Linux glibc 不支持），
        # 需要 cwd 时经 sh -c 切目录后 exec 目标命令
        if cwd is not None:
            target_argv = ["/bin/sh", "-c", 'cd "$1" && shift && exec "$@"',
                           "sh", str(cwd)] + target_argv
        pid = os.posix_spawn(
            target_argv[0], target_argv, proc_env, file_actions=fa)
    finally:
        os.close(devnull)
    t0 = time.monotonic()
    status = None
    peak_kib = 0
    while status is None:
        wpid, st, ru = os.wait4(pid, os.WNOHANG)
        if wpid == pid:
            status = st
            peak_kib = ru.ru_maxrss if ru else 0
            break
        if time.monotonic() - t0 > timeout_s:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        time.sleep(0.02)
    rc = os.waitstatus_to_exitcode(status) if status is not None else -1
    return {"rss_mib": round(peak_kib / 1024.0, 1),
            "wall_s": round(time.monotonic() - t0, 3),
            "rc": rc}


def measure_machine_snapshot(*, godot_bin: str | None = None,
                             project_root: str | None = None) -> dict:
    """实测机器容量输入：CPU 核数、1 分钟负载、可用内存、引擎子进程峰值 RSS。
    负载/内存/核数复用 ``gutexec.perf.sample_snapshot`` 单源（P1 探针单源）。"""
    from godot_qa_toolkit.gutexec import perf as gperf

    snap = gperf.sample_snapshot()
    rss_mib = 0.0
    rss_src = "not_measured"
    rss_wall_s = None
    if godot_bin and project_root and Path(godot_bin).is_file():
        m = measure_child_peak_rss_mib(
            [str(godot_bin), "--headless", "--path", str(project_root), "--quit"],
            cwd=str(project_root))
        rss_mib = m["rss_mib"]
        rss_wall_s = m["wall_s"]
        rss_src = (f"per-child ru_maxrss of `{Path(godot_bin).name} --headless --quit` "
                   f"child (wall {rss_wall_s}s)")
    return {"cpu_count": int(os.cpu_count() or snap.get("cores") or 1),
            "cpu_effective_cores": int(snap.get("cores") or 1),
            "load1": round(float(snap.get("load1") or 0.0), 3),
            "mem_available_mib": round(float(snap.get("mem_available_mib") or 0.0), 1),
            "mem_total_mib": round(float(snap.get("mem_total_mib") or 0.0), 1),
            "engine_rss_mib": rss_mib,
            "rss_measure_wall_s": rss_wall_s,
            "sources": {
                "cpu_count": "os.cpu_count() host logical CPUs (matches system-wide load1 basis)",
                "cpu_effective_cores": "perf.sample_snapshot cores (affinity/quota effective)",
                "load1": "perf.sample_snapshot load1 (1min avg)",
                "mem_available_mib": "perf.sample_snapshot mem_available_mib",
                "engine_rss_mib": rss_src,
            }}


class RenewCheckpoint:
    """续跑断点：指纹（环境快照摘要 + 选测集 + 执行计划参数）一致才沿用已完成
    腿记录；指纹变化或不存在则丢弃旧进度并另起存档。

    `get_done` **只读本次启动前已存在的进度快照**（`prior_done`），绝不把本
    次运行过程中刚写入的批次当作可跳过的旧进度。
    """

    def __init__(self, path, *, fingerprint: str, run_uuid: str,
                 enabled: bool = True):
        self.path = Path(path)
        self.fingerprint = str(fingerprint)
        self.run_uuid = str(run_uuid)
        self.enabled = bool(enabled)
        self.reused = False
        self.done: dict = {}
        self.prior_done: dict = {}
        self._lock = threading.RLock()
        self._load()
        self.prior_done = dict(self.done)

    def namespaced(self, prefix: str) -> "_NsCheckpointView":
        return _NsCheckpointView(self, prefix)

    def _load(self) -> None:
        if not self.enabled:
            return
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if isinstance(doc, dict) and doc.get("fingerprint") == self.fingerprint:
            self.reused = True
            self.done = dict(doc.get("done") or {})
            self.run_uuid = str(doc.get("run_uuid") or self.run_uuid)
        else:
            self.done = {}
        self._flush()

    def _flush(self) -> None:
        if not self.enabled:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(
            f".{self.path.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
        tmp.write_text(json.dumps({
            "schema": "gqt-ledger-renew-checkpoint/1",
            "fingerprint": self.fingerprint,
            "run_uuid": self.run_uuid,
            "done": self.done,
        }, ensure_ascii=False, default=str), encoding="utf-8")
        os.replace(tmp, self.path)

    def get_done(self, leg_id: str):
        with self._lock:
            return self.prior_done.get(str(leg_id))

    def mark_done(self, leg_id: str, entry: dict) -> None:
        with self._lock:
            self.done[str(leg_id)] = dict(entry)
            self._flush()

    def clear(self) -> None:
        """提交完成后清持久断点文件；保留 `prior_done`/`reused` 供随后的
        outcome `executor.resume` 汇报（闭环先 clear 后组装 outcome）。"""
        with self._lock:
            self.done = {}
            if self.path.exists():
                self.path.unlink()


class _NsCheckpointView:
    """命名空间视图：把不同执行器（如 GUT 臂与 feature 臂）的 leg_id 隔离，
    共用底层同一个 JSON 存档文件与锁。"""

    def __init__(self, base: RenewCheckpoint, prefix: str):
        self._base = base
        self._prefix = str(prefix)

    @property
    def reused(self) -> bool:
        return self._base.reused

    def get_done(self, leg_id: str):
        return self._base.get_done(f"{self._prefix}:{leg_id}")

    def mark_done(self, leg_id: str, entry: dict) -> None:
        self._base.mark_done(f"{self._prefix}:{leg_id}", entry)
