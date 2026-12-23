"""SEE-1796 perf 只读采样（私有模块，测试经 `perf.sample_snapshot` 等
公开名替换）。全部标准库；只读 `/proc` 与 cgroup v2 文件，不写任何路径。
"""

from __future__ import annotations

import os
import time

_MEMINFO = "/proc/meminfo"
_LOADAVG = "/proc/loadavg"
_CGROUP = "/proc/self/cgroup"
_CGROUP_ROOT = "/sys/fs/cgroup"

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
    `MemFree+Buffers+Cached`（source 如实披露）。"""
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


def cgroup_chain_memory(rel_cgroup: str, cgroup_root: str = _CGROUP_ROOT,
                        read=read_text) -> dict:
    """沿 cgroup v2 祖先链向上扫 `memory.max`/`memory.high`/`memory.current`。

    - 文件缺失、值 `max` → 该层无该上限（跳过；**不可读绝不当 0**）。
    - 有限上限层：`min(max(0, cap − current))` 计入 headroom；
      `current` 读不到 → 该层跳过。
    - 返回 `cgroup_mem_max_mib`（有限 `memory.max` 最小值）与
      `cgroup_headroom_mib`（全部有限上限余量的最小值）；链上无任何
      有限上限时两者均为 None。嵌套不累加（current 是子树总量）。
    """
    rel = "/" + (rel_cgroup or "").strip("/")
    levels: list = []
    while True:
        levels.append(rel)
        if rel == "/":
            break
        parent = rel.rsplit("/", 1)[0]
        rel = parent if parent else "/"
    best_max: "int | None" = None
    best_head: "int | None" = None

    def _int_or_none(text):
        text = (text or "").strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None

    for level in levels:
        prefix = (cgroup_root.rstrip("/") + level) if level != "/" \
            else cgroup_root.rstrip("/")
        max_text = read(prefix + "/memory.max")
        if max_text is None or max_text.strip() in ("", "max"):
            max_v = None
        else:
            max_v = _int_or_none(max_text)
            if max_v is None:
                max_v = None
        high_text = read(prefix + "/memory.high")
        if high_text is None or high_text.strip() in ("", "max"):
            high_v = None
        else:
            high_v = _int_or_none(high_text)
        if max_v is None and high_v is None:
            continue
        cur_text = read(prefix + "/memory.current")
        cur_v = _int_or_none(cur_text)
        if cur_v is None:
            continue
        caps_mib = [c // 1024 for c in (max_v, high_v) if c is not None]
        cur_mib = cur_v // 1024
        level_head = min(max(0, c - cur_mib) for c in caps_mib)
        if max_v is not None:
            max_mib = max_v // 1024
            best_max = max_mib if best_max is None else min(best_max, max_mib)
        best_head = level_head if best_head is None \
            else min(best_head, level_head)
    return {"cgroup_mem_max_mib": best_max, "cgroup_headroom_mib": best_head}


def effective_cores(cpu_count: int, affinity: int,
                    cpu_max_text: str) -> int:
    """有效核数 = min(核数, 亲和性, floor(quota/period))；`max`/缺失不设限；
    下限 1。"""
    cores = cpu_count if cpu_count and cpu_count > 0 else 1
    if affinity and affinity > 0:
        cores = min(cores, affinity)
    text = (cpu_max_text or "").strip()
    if text and not text.startswith("max"):
        parts = text.split()
        if len(parts) >= 2:
            try:
                quota = int(parts[0])
                period = int(parts[1])
                if quota > 0 and period > 0:
                    cores = min(cores, quota // period)
            except ValueError:
                pass
    return max(1, cores)


def _loadavg(text: str) -> "tuple[float, float]":
    parts = (text or "").split()
    if len(parts) >= 2:
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            pass
    return 0.0, 0.0


def sample_snapshot() -> dict:
    """只读采样一次（调用方 1 秒缓存；本函数无缓存）。"""
    mem = parse_meminfo_mib(read_text(_MEMINFO))
    cgroup = cgroup_chain_memory(_read_rel_cgroup())
    load1, load5 = _loadavg(read_text(_LOADAVG))
    cores = effective_cores(os.cpu_count() or 1, _affinity_count(),
                            read_text(_CGROUP_ROOT + "/cpu.max"))
    return {"sampled_at": time.time(),
            "mem_total_mib": mem["mem_total_mib"],
            "mem_available_mib": mem["mem_available_mib"],
            "mem_available_source": mem["mem_available_source"],
            "cgroup_mem_max_mib": cgroup["cgroup_mem_max_mib"],
            "cgroup_headroom_mib": cgroup["cgroup_headroom_mib"],
            "load1": load1, "load5": load5, "cores": cores}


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
