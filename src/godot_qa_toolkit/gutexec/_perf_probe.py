"""SEE-1796 perf 只读采样（私有模块，测试经 `perf.sample_snapshot` 等
公开名替换）。全部标准库；只读 `/proc` 与 cgroup v2 文件，不写任何路径。

单位口径：
- `/proc/meminfo` 字段单位 kB → MiB 用 `//1024`；
- cgroup v2 `memory.max/high/current` 单位**字节** → MiB 用 `//1048576`
  （复核 H1：此前误按 kB 处理放大 1024 倍）；
- `/proc/<pid>/smaps_rollup` 的 `Pss:` 单位 kB → MiB 用 `//1024`。
"""

from __future__ import annotations

import os
import time

_MEMINFO = "/proc/meminfo"
_LOADAVG = "/proc/loadavg"
_CGROUP = "/proc/self/cgroup"
_CGROUP_ROOT = "/sys/fs/cgroup"

_MIB = 1024 * 1024

_MEMINFO_KEYS = ("MemTotal", "MemAvailable", "MemFree", "Buffers", "Cached")


def read_text(path: str) -> str:
    """读文本；缺失/不可读 = 空串（调用方按缺数据保守处理）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def parse_meminfo_mib(text: str) -> dict:
    """/proc/meminfo → MiB 整数；`MemAvailable` 缺失回退
    `MemFree+Buffers+Cached`（kB 先求和再一次取整，source 如实披露）。"""
    values: dict = {}
    for line in text.splitlines():
        parts = line.split(":", 1)
        if len(parts) != 2:
            continue
        key = parts[0].strip()
        if key not in _MEMINFO_KEYS:
            continue
        fields = parts[1].split()
        if not fields:
            continue
        try:
            values[key] = int(fields[0])
        except ValueError:
            continue
    total = values.get("MemTotal", 0) // 1024
    if "MemAvailable" in values:
        avail = values["MemAvailable"] // 1024
        source = "memavailable"
    else:
        avail = (values.get("MemFree", 0) + values.get("Buffers", 0)
                 + values.get("Cached", 0)) // 1024
        source = "derived_fallback"
    return {"mem_total_mib": total, "mem_available_mib": avail,
            "mem_available_source": source}


def _int_or_none(text) -> "int | None":
    text = (text or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _cgroup_levels(rel_cgroup: str) -> list:
    rel = "/" + (rel_cgroup or "").strip("/")
    levels: list = []
    while True:
        levels.append(rel)
        if rel == "/":
            break
        parent = rel.rsplit("/", 1)[0]
        rel = parent if parent else "/"
    return levels


def _level_cap_values(prefix: str, read) -> "tuple[int | None, int | None]":
    max_v = _int_or_none(read(prefix + "/memory.max"))
    if max_v is not None and max_v <= 0:
        max_v = None
    high_v = _int_or_none(read(prefix + "/memory.high"))
    if high_v is not None and high_v <= 0:
        high_v = None
    return max_v, high_v


def cgroup_chain_memory(rel_cgroup: str, cgroup_root: str = _CGROUP_ROOT,
                        read=read_text) -> dict:
    """沿 cgroup v2 祖先链向上扫 `memory.max`/`memory.high`/`memory.current`。

    - 文件**字节**单位 → MiB = bytes // 1048576（复核 H1）。
    - 值 `max` 或缺失 → 该层无该上限；`current` 读不到 → 该层跳过
      （**不可读绝不当 0**）。
    - `memory.high` 有限值按软顶一并纳入余量取最小。
    - 返回 `cgroup_mem_max_mib`（有限 `memory.max` 最小值）与
      `cgroup_headroom_mib`（全部有限上限余量的最小值）；链上无任何
      有限上限时两者均为 None。嵌套不累加（current 是子树总量）。
    """
    levels = _cgroup_levels(rel_cgroup)
    best_max: "int | None" = None
    best_head: "int | None" = None
    for level in levels:
        prefix = (cgroup_root.rstrip("/") + level) if level != "/" \
            else cgroup_root.rstrip("/")
        max_v, high_v = _level_cap_values(prefix, read)
        if max_v is None and high_v is None:
            continue
        cur_v = _int_or_none(read(prefix + "/memory.current"))
        if cur_v is None:
            continue
        caps_mib = [c // _MIB for c in (max_v, high_v) if c is not None]
        cur_mib = cur_v // _MIB
        level_head = min(max(0, c - cur_mib) for c in caps_mib)
        if max_v is not None:
            max_mib = max_v // _MIB
            best_max = max_mib if best_max is None else min(best_max, max_mib)
        best_head = level_head if best_head is None \
            else min(best_head, level_head)
    return {"cgroup_mem_max_mib": best_max, "cgroup_headroom_mib": best_head}


def cpu_quota_texts(rel_cgroup: str, cgroup_root: str = _CGROUP_ROOT,
                    read=read_text) -> "list[str]":
    """沿祖先链收集各层 `cpu.max` 原文（复核 M6：容器配额不只在根层）。"""
    rel = "/" + (rel_cgroup or "").strip("/")
    levels: list = []
    while True:
        levels.append(rel)
        if rel == "/":
            break
        parent = rel.rsplit("/", 1)[0]
        rel = parent if parent else "/"
    out: list = []
    for level in levels:
        prefix = (cgroup_root.rstrip("/") + level) if level != "/" \
            else cgroup_root.rstrip("/")
        text = read(prefix + "/cpu.max")
        if text and text.strip():
            out.append(text)
    return out


def effective_cores(cpu_count: int, affinity: int,
                    cpu_max_texts) -> int:
    """有效核数 = min(核数, 亲和性, floor(quota/period) 逐层取最小)；
    `max`/缺失不设限；下限 1。`cpu_max_texts` 支持单串或列表（M6）。"""
    cores = cpu_count if cpu_count and cpu_count > 0 else 1
    if affinity and affinity > 0:
        cores = min(cores, affinity)
    texts = cpu_max_texts
    if isinstance(texts, str):
        texts = [texts]
    for text in (texts or []):
        text = (text or "").strip()
        if not text or text.startswith("max"):
            continue
        parts = text.split()
        if len(parts) >= 2:
            try:
                quota = int(parts[0])
                period = int(parts[1])
                if quota > 0 and period > 0:
                    cores = min(cores, quota // period)
            except ValueError:
                continue
    return max(1, cores)


def _loadavg(text: str) -> "tuple[float, float]":
    parts = (text or "").split()
    if len(parts) >= 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass
    return 0.0, 0.0


def _read_rel_cgroup() -> str:
    text = read_text(_CGROUP)
    for line in text.splitlines():
        if line.startswith("0::"):
            return line[3:].strip()
    return ""


def _affinity_count() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return 0


def _proc_pid_states() -> "dict | None":
    pids: dict = {}
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            try:
                with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
                    text = fh.read()
                tail = text[text.rindex(")") + 2:].split()
                pids[pid] = (int(tail[1]), tail[0])
            except (OSError, ValueError, IndexError):
                continue
    except OSError:
        return None
    return pids


def _descendant_pids(root_pids, pids: dict) -> set:
    children: dict = {}
    for pid, (ppid, state) in pids.items():
        children.setdefault(ppid, []).append(pid)
    seen: set = set()
    stack = [p for p in root_pids if p in pids or p > 0]
    wanted = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        info = pids.get(cur)
        if info is not None:
            ppid, state = info
            if state != "Z":
                wanted.add(cur)
            stack.extend(children.get(cur, ()))
    return wanted


def _pss_kb_of_pid(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/smaps_rollup", "r",
                  encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("Pss:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def pss_sum_mib(root_pids) -> int:
    """给定根 PID 集合的全部后代进程 PSS 之和（MiB）。

    - 后代枚举用全量 `/proc/*/stat` 的 ppid 映射（复核 H8：`children`
      文件只列主线程的子进程，会漏其他线程拉起的子进程）；
    - PSS 读 `/proc/<pid>/smaps_rollup` 的 `Pss:`（复核 H8：共享页按
      摊销计，不重复算重）；单 pid 读不到 → 计 0（保守：addback 变小
      → 更谨慎）；Z 态跳过；pid 去重。
    """
    pids = _proc_pid_states()
    if pids is None:
        return 0
    wanted = _descendant_pids(root_pids, pids)
    total_kb = 0
    for pid in sorted(wanted):
        total_kb += _pss_kb_of_pid(pid)
    return total_kb // 1024


def sample_snapshot() -> dict:
    """只读采样一次（调用方 1 秒缓存；本函数无缓存）。"""
    mem = parse_meminfo_mib(read_text(_MEMINFO))
    rel = _read_rel_cgroup()
    cgroup = cgroup_chain_memory(rel)
    load1, load5 = _loadavg(read_text(_LOADAVG))
    cores = effective_cores(os.cpu_count() or 1, _affinity_count(),
                            cpu_quota_texts(rel))
    return {"sampled_at": time.time(),
            "mem_total_mib": mem["mem_total_mib"],
            "mem_available_mib": mem["mem_available_mib"],
            "mem_available_source": mem["mem_available_source"],
            "cgroup_mem_max_mib": cgroup["cgroup_mem_max_mib"],
            "cgroup_headroom_mib": cgroup["cgroup_headroom_mib"],
            "load1": load1, "load5": load5, "cores": cores}
