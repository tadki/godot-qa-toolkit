"""§SPEC-065：并发预算实测容量公式单出处（CPU 与内存两路容量，纯函数）。

D-012 / §SPEC-065 口径：
- CPU 路数 = floor((极限核数 − 实测当前 CPU 实占核数) ÷ 每路实测 CPU 核数)；
  余量 ≤ 0 判 0 路并具名原因（绝不借固定比例或 max(1,…) 放大）；
- 内存路数 = floor((可用内存 − 实测保留需求 − 基础额) ÷ 每路实测独占内存)；
  可用额 ≤ 0 判 0 路并具名原因；
- 机器容量 = min(CPU 路数, 内存路数)；每个输入值都带出处与回退标记。

仅保留两项写明出处的策略值（见 ADR-0034 与契约文档）：
1. ``CPU_SAMPLE_WINDOW_S = 0.25``（`/proc/stat` 两次采样间隔秒数）：策略值，
   取值依据是 /proc/stat 内核 jiffies 计数在 0.25s 窗口内粒度足够（约 25 tick/核）
   以抑制瞬时抖动，又不至于像 load1 那样滞后一分钟；仅用于无注入实测值时现场采样。
2. ``FALLBACK_PER_LANE_CPU_CORES = 1.0``（无每路 CPU 实测时的回退核数/路）：策略
   回退值，取值依据是以「单核串行基准」为估计起点并显式标 ``estimated`` 披露，
   实测校准文件/参数一旦提供即被实测值替代；不用无出处的固定权重 2。
"""

from __future__ import annotations

import os
import time

CPU_SAMPLE_WINDOW_S = 0.25
FALLBACK_PER_LANE_CPU_CORES = 1.0
STATIC_PRIOR_LANE_MEM_MIB = 2688.0


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def cpu_capacity_lanes(*, limit_cores: float, current_cpu_cores: float,
                       per_lane_cpu_cores: float, sources: dict | None = None) -> dict:
    """CPU 路数纯公式：floor((limit − current) ÷ per_lane)（余量 ≤0 → 0 路）。"""
    limit = float(limit_cores)
    cur = float(current_cpu_cores)
    per = float(per_lane_cpu_cores)
    headroom = limit - cur
    zero_reason = ""
    if per <= 0:
        lanes = 0
        zero_reason = f"per_lane_cpu_cores ({per}) not positive — cannot compute lanes"
    elif headroom <= 0:
        lanes = 0
        zero_reason = f"CPU headroom (limit {limit} - current {cur} = {headroom:.4f}) <= 0 cores"
    else:
        lanes = int(headroom // per)
    src = {"limit_cores": "caller supplied", "current_cpu_cores": "caller supplied",
           "per_lane_cpu_cores": "caller supplied"}
    src.update(_d(sources))
    return {"lanes": lanes, "limit_cores": limit, "current_cpu_cores": cur,
            "headroom_cores": round(headroom, 4), "per_lane_cpu_cores": per,
            "zero_reason": zero_reason, "sources": src}


def mem_capacity_lanes(*, avail_mib: float, reserve_mib: float, base_mib: float,
                       per_lane_mem_mib: float, sources: dict | None = None) -> dict:
    """内存路数纯公式：floor((avail − reserve − base) ÷ per_lane)（room ≤0 → 0 路）。"""
    avail = float(avail_mib)
    res = float(reserve_mib)
    base = float(base_mib)
    per = float(per_lane_mem_mib)
    room = avail - res - base
    zero_reason = ""
    if per <= 0:
        lanes = 0
        zero_reason = f"per_lane_mem_mib ({per}) not positive — cannot compute lanes"
    elif room <= 0:
        lanes = 0
        zero_reason = (f"memory room (avail {avail} - reserve {res} - base {base} = "
                       f"{room:.2f} MiB) <= 0 MiB")
    else:
        lanes = int(room // per)
    src = {"avail_mib": "caller supplied", "reserve_mib": "caller supplied",
           "base_mib": "caller supplied", "per_lane_mem_mib": "caller supplied"}
    src.update(_d(sources))
    return {"lanes": lanes, "avail_mib": avail, "reserve_mib": res,
            "base_mib": base, "per_lane_mem_mib": per,
            "room_mib": round(room, 4), "zero_reason": zero_reason, "sources": src}


def machine_capacity(*, cpu_input: dict, mem_input: dict) -> dict:
    """两路数取小为机器容量（min，不放大）；任一为 0 则容量为 0 并给具名原因。"""
    c = cpu_capacity_lanes(
        limit_cores=cpu_input.get("limit_cores", 1),
        current_cpu_cores=cpu_input.get("current_cpu_cores", 0),
        per_lane_cpu_cores=cpu_input.get("per_lane_cpu_cores", 1),
        sources=cpu_input.get("sources"))
    m = mem_capacity_lanes(
        avail_mib=mem_input.get("avail_mib", 0),
        reserve_mib=mem_input.get("reserve_mib", 0),
        base_mib=mem_input.get("base_mib", 0),
        per_lane_mem_mib=mem_input.get("per_lane_mem_mib", 1),
        sources=mem_input.get("sources"))
    cap = min(c["lanes"], m["lanes"])
    zero_reason = c["zero_reason"] if cap == 0 and c["zero_reason"] else (
        m["zero_reason"] if cap == 0 else "")
    if cap == 0 and not zero_reason:
        zero_reason = "min(cpu_lanes, mem_lanes) evaluated to zero lanes"
    return {"cpu_lanes": c["lanes"], "mem_lanes": m["lanes"],
            "capacity_slots": cap, "zero_reason": zero_reason,
            "cpu": c, "mem": m}


def _read_proc_stat_total_busy() -> tuple[int, int]:
    with open("/proc/stat", "r", encoding="utf-8") as fh:
        parts = fh.readline().split()[1:]
    vals = [int(x) for x in parts]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals), sum(vals) - idle


def limit_cores_from_machine(machine: dict) -> tuple[float, str]:
    """极限核数：显式 limit_cores > 配额约束有效核 > cores > cpu_count。"""
    for key, label in (("limit_cores", "explicit limit_cores"),
                       ("cpu_effective_cores", "effective cores (cgroup CPU quota/affinity)"),
                       ("cores", "snapshot cores (cgroup CPU quota/affinity)"),
                       ("cpu_count", "cpu_count (host logical cores)")):
        v = machine.get(key)
        if v is not None and float(v) > 0:
            return float(v), label
    return 1.0, "fallback 1.0 core (machine snapshot missing cores)"


BUSY_SAMPLE_WINDOWS = 3  # 策略值：基线 busy 多窗口数 3（ADR-0034 §4：取多窗最小值滤自身余波尖峰）


def measure_cpu_busy_cores(sample_window_s: float = CPU_SAMPLE_WINDOW_S,
                           limit_cores: float | None = None,
                           windows: int = BUSY_SAMPLE_WINDOWS) -> tuple[float, str]:
    """实测全机所有进程 CPU 实占核数（`/proc/stat` 差分，非 load1）。

    实占核数 = (busy jiffies 差分 ÷ 总 jiffies 差分) × 极限核数。取
    ``windows`` 个连续窗口的**最小值**——基线口径是「持续外部占用」的下界，
    最小值滤掉本编排器上一轮刚退场的高频余波尖峰（否则紧跟前一轮的下一轮
    基线虚高、租约预算收缩、extra_engine 短等饿死，B06e-1 实测复现）。
    """
    lim = float(limit_cores) if limit_cores and float(limit_cores) > 0 else float(
        max(1, os.cpu_count() or 1))
    fracs: list[float] = []
    total0, busy0 = _read_proc_stat_total_busy()
    for _ in range(max(1, int(windows))):
        time.sleep(max(0.01, float(sample_window_s)))
        total1, busy1 = _read_proc_stat_total_busy()
        dt = max(1, total1 - total0)
        fracs.append(max(0.0, min(1.0, (busy1 - busy0) / dt)))
        total0, busy0 = total1, busy1
    frac = min(fracs)
    return (round(frac * lim, 4),
            f"measured /proc/stat cpu jiffies delta, min over {windows}x{sample_window_s}s windows (all processes)")


def _resolve_cpu_busy(m: dict, ms: dict, sample_cpu: bool, limit_c: float,
                      est: list[str]) -> tuple[float, str]:
    if m.get("cpu_busy_cores") is not None:
        return float(m["cpu_busy_cores"]), (ms.get("cpu_busy_cores") or "machine.cpu_busy_cores (measured CPU busy cores)")
    if m.get("current_cpu_cores") is not None:
        return float(m["current_cpu_cores"]), (ms.get("current_cpu_cores") or "machine.current_cpu_cores (explicit/measured)")
    if sample_cpu:
        return measure_cpu_busy_cores(limit_cores=limit_c)
    est.append("current_cpu_cores")
    return 0.0, "estimated fallback 0 busy cores (no cpu_busy_cores and sample_cpu=False)"


def _resolve_lane_mem(m: dict, ms: dict, est: list[str]) -> tuple[float, str]:
    if m.get("lane_mem_mib") is not None:
        return float(m["lane_mem_mib"]), (ms.get("lane_mem_mib") or "machine.lane_mem_mib (measured exclusive memory)")
    rss = float(m.get("engine_rss_mib") or 0.0)
    rss_src_lbl = str(_d(m.get("sources")).get("engine_rss_mib") or "")
    if rss > 0 and "prior-run" in rss_src_lbl:
        return rss, f"measured prior-run child peak RSS {rss} MiB (engine_rss_mib)"
    est.append("lane_mem_mib")
    return STATIC_PRIOR_LANE_MEM_MIB, (
        f"estimated fallback per-lane memory = static prior engine_shard price "
        f"{STATIC_PRIOR_LANE_MEM_MIB} MiB (no measured lane USS or prior peak yet; avoids bare-boot "
        f"RSS under-estimate {rss} MiB)")


def _resolve_extra_margin(m: dict, ms: dict, est: list[str]) -> tuple[float, str]:
    if m.get("reserve_mem_mib") is not None:
        return float(m["reserve_mem_mib"]), (ms.get("reserve_mem_mib") or "machine.reserve_mem_mib (explicit extra safety margin)")
    # §SPEC-065②（Owner D-012/Leader T1）：内核可用内存已净扣其它进程占用，
    # 保留只能是可用内存内额外安全余量，不能再扣 mem_total−avail。
    est.append("reserve_mem_mib")
    return 0.0, ("estimated fallback extra reserve 0 MiB (kernel available memory already nets out "
                 "other-process usage; no extra safety margin given; avoids double counting)")


def resolve_machine_inputs(machine: dict, *, sample_cpu: bool = False) -> dict:
    """把 `machine` 字典解析为 §SPEC-065 公式输入并逐项标注来源/估计回退。"""
    m = _d(machine)
    ms = _d(m.get("measured_sources"))
    limit_c, limit_src = limit_cores_from_machine(m)
    est_fields: list[str] = []
    cur_c, cur_src = _resolve_cpu_busy(m, ms, sample_cpu, limit_c, est_fields)
    if m.get("lane_cpu_cores") is not None:
        per_c, per_c_src = float(m["lane_cpu_cores"]), (ms.get("lane_cpu_cores") or "machine.lane_cpu_cores (measured)")
    else:
        per_c, per_c_src = FALLBACK_PER_LANE_CPU_CORES, (
            f"estimated fallback {FALLBACK_PER_LANE_CPU_CORES} core/lane (single-core baseline; no measured lane_cpu_cores)")
        est_fields.append("lane_cpu_cores")
    avail_raw = float(m.get("mem_available_mib") or 0.0)
    headroom = m.get("cgroup_headroom_mib")
    avail_mib = min(avail_raw, float(headroom)) if headroom is not None else avail_raw
    avail_src = ms.get("mem_available_mib") or "machine.mem_available_mib (kernel available memory, capped by cgroup headroom if set)"
    res_mib, res_src = _resolve_extra_margin(m, ms, est_fields)
    if m.get("base_mem_mib") is not None:
        base_mib, base_src = float(m["base_mem_mib"]), (ms.get("base_mem_mib") or "machine.base_mem_mib (measured orchestrator memory)")
    else:
        base_mib, base_src = 0.0, ("estimated fallback base 0 MiB (orchestrator base not separately measured; "
                                   "avoids unprovenanced 1920 MiB constant)")
        est_fields.append("base_mem_mib")
    per_m, per_m_src = _resolve_lane_mem(m, ms, est_fields)
    cpu_in = {"limit_cores": limit_c, "current_cpu_cores": cur_c, "per_lane_cpu_cores": per_c,
              "sources": {"limit_cores": limit_src, "current_cpu_cores": cur_src,
                          "per_lane_cpu_cores": per_c_src}}
    mem_in = {"avail_mib": avail_mib, "reserve_mib": res_mib, "base_mib": base_mib,
              "per_lane_mem_mib": per_m,
              "sources": {"avail_mib": avail_src, "reserve_mib": res_src,
                          "base_mib": base_src, "per_lane_mem_mib": per_m_src}}
    return {"cpu": cpu_in, "mem": mem_in, "estimated_fields": sorted(set(est_fields))}
