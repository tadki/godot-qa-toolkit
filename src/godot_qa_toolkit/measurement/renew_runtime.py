"""D-013 返工第②步：续新运行时原语——进展感知挂死守卫、机器实测快照、原子断点存档。

- ``progress_spawn``：不设墙钟时限的运行时长子进程由**有无进展**判定——
  只要子进程还在输出或 CPU 时间片在增长就继续跑（不误伤长任务）；连续
  ``stall_s`` 秒零输出且零 CPU 进展判挂死，杀进程并抛具名 ``HangStallError``
  （调用链不重试、直接具名退出）。
- ``measure_machine_snapshot``：实测 CPU 核数、1 分钟负载、可用内存
  （``/proc/meminfo`` MemAvailable）与引擎单进程峰值 RSS（``/proc/<pid>/status``
  VmHWM），每项来源随字典返回。
- ``RenewCheckpoint``：续跑断点存档（环境快照与选测指纹一致才沿用已完成
  批次；指纹变了或首轮则丢弃旧进度）。原子写（同目录 tmp + os.replace）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import threading
import time

# D-012（Owner 裁决）预算公式实现单源在 runplan.budget.optimal_renew_plan
# （CPU 25% 余量 / 每路权重 2 / 1 分钟负载；内存 12% 余量 / 1920 MiB 基础额）。


class HangStallError(RuntimeError):
    """挂死具名错误：连续 ``silent_s`` 秒零输出且零 CPU 进展。"""

    def __init__(self, message: str, *, silent_s: float, argv: list):
        super().__init__(message)
        self.silent_s = silent_s
        self.argv = list(argv)


def _cpu_ticks(pid: int):
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    r = raw.rfind(")")
    if r < 0:
        return None
    fields = raw[r + 2:].split()
    try:
        return int(fields[11]) + int(fields[12])
    except (ValueError, IndexError):
        return None


def _drain_pipe(pipe, sink: list, counter: dict, key: str, lock: threading.Lock) -> None:
    try:
        while True:
            chunk = pipe.read(65536)
            if not chunk:
                break
            text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else str(chunk)
            with lock:
                sink.append(text)
                counter[key] = counter.get(key, 0) + len(chunk)
    finally:
        try:
            pipe.close()
        except OSError:
            pass


def progress_spawn(stall_s: float, *, poll_s: float = 0.05):
    """返回兼容 ``subprocess.run`` 调用面（``argv, **kw``）的 spawn 可调用物：
    忽略墙钟 ``timeout`` kwarg，只按 ``stall_s`` 秒零进展判挂死。"""
    stall = max(0.05, float(stall_s))

    def _spawn(argv, **kw):
        p = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, cwd=kw.get("cwd"), env=kw.get("env"))
        out_chunks: list = []
        err_chunks: list = []
        counter: dict = {}
        lock = threading.Lock()
        t_out = threading.Thread(
            target=_drain_pipe, args=(p.stdout, out_chunks, counter, "out", lock))
        t_err = threading.Thread(
            target=_drain_pipe, args=(p.stderr, err_chunks, counter, "err", lock))
        t_out.start()
        t_err.start()
        last_active = time.monotonic()
        last_bytes = 0
        last_ticks = _cpu_ticks(p.pid)
        while p.poll() is None:
            time.sleep(poll_s)
            with lock:
                total_bytes = counter.get("out", 0) + counter.get("err", 0)
            ticks = _cpu_ticks(p.pid)
            advanced = (total_bytes != last_bytes
                        or (ticks is not None and ticks != last_ticks))
            last_bytes = total_bytes
            last_ticks = ticks
            now = time.monotonic()
            if advanced:
                last_active = now
            elif now - last_active > stall:
                try:
                    p.kill()
                except OSError:
                    pass
                p.wait()
                t_out.join(timeout=2)
                t_err.join(timeout=2)
                raise HangStallError(
                    f"hang stall detected: no stdout/stderr output and no CPU "
                    f"progress for {now - last_active:.2f}s (limit {stall:.2f}s); "
                    f"process killed and aborted (named exit)",
                    silent_s=now - last_active, argv=list(argv))
        t_out.join(timeout=5)
        t_err.join(timeout=5)
        return subprocess.CompletedProcess(
            argv, p.returncode,
            "".join(out_chunks), "".join(err_chunks))

    return _spawn


def _vm_hwm_kib(pid: int) -> int:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return 0
    for line in text.splitlines():
        if line.startswith("VmHWM:"):
            try:
                return int(line.split()[1])
            except (ValueError, IndexError):
                return 0
    return 0


def mem_available_mib() -> "tuple[float, str]":
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kib = float(line.split()[1])
                return round(kib / 1024.0, 1), "/proc/meminfo MemAvailable"
    except OSError:
        pass
    return 0.0, "unavailable"


def measure_child_peak_rss_mib(argv: list, *, cwd: str | None = None,
                               env: dict | None = None,
                               timeout_s: float = 60.0) -> dict:
    """起一个真实子进程并轮询 `/proc/<pid>/status` 的 VmHWM 测峰值 RSS。"""
    t0 = time.monotonic()
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         cwd=cwd, env=env)
    peak_kib = 0
    while p.poll() is None:
        if time.monotonic() - t0 > timeout_s:
            p.kill()
            p.wait()
            break
        peak_kib = max(peak_kib, _vm_hwm_kib(p.pid))
        time.sleep(0.02)
    peak_kib = max(peak_kib, _vm_hwm_kib(p.pid))
    p.stdout.close()
    p.stderr.close()
    return {"rss_mib": round(peak_kib / 1024.0, 1),
            "wall_s": round(time.monotonic() - t0, 3),
            "rc": p.returncode}


def measure_machine_snapshot(*, godot_bin: str | None = None,
                             project_root: str | None = None) -> dict:
    """实测机器容量输入：CPU 核数、1 分钟负载、可用内存、引擎单进程峰值 RSS。"""
    cpu_count = int(os.cpu_count() or 1)
    load1 = round(float(os.getloadavg()[0]), 3)
    avail_mib, mem_src = mem_available_mib()
    rss_mib = 0.0
    rss_src = "not_measured"
    rss_wall_s = None
    if godot_bin and project_root and Path(godot_bin).is_file():
        m = measure_child_peak_rss_mib(
            [str(godot_bin), "--headless", "--path", str(project_root), "--quit"],
            cwd=str(project_root), env=dict(os.environ))
        rss_mib = m["rss_mib"]
        rss_wall_s = m["wall_s"]
        rss_src = (f"VmHWM peak of `{Path(godot_bin).name} --headless --quit` "
                   f"child (wall {rss_wall_s}s)")
    return {"cpu_count": cpu_count, "load1": load1,
            "mem_available_mib": avail_mib, "engine_rss_mib": rss_mib,
            "rss_measure_wall_s": rss_wall_s,
            "sources": {
                "cpu_count": "os.cpu_count()",
                "load1": "os.getloadavg()[0] (1min avg)",
                "mem_available_mib": mem_src,
                "engine_rss_mib": rss_src,
            }}


class _NsCheckpointView:
    """命名空间视图：把不同执行器（如 GUT 臂与 feature 臂）的 leg_id 隔离，
    共用底层同一个 JSON 存档文件与锁。"""

    def __init__(self, base: "RenewCheckpoint", prefix: str):
        self._base = base
        self._prefix = str(prefix)

    @property
    def reused(self) -> bool:
        return self._base.reused

    def get_done(self, leg_id: str):
        return self._base.get_done(f"{self._prefix}:{leg_id}")

    def mark_done(self, leg_id: str, entry: dict) -> None:
        self._base.mark_done(f"{self._prefix}:{leg_id}", entry)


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

    def namespaced(self, prefix: str) -> _NsCheckpointView:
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
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass
