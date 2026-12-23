"""SEE-1796 perf 纯函数策略（私有模块，无 IO；测试经 `perf` 公开再导出）。

所有可调参数集中在 `POLICY`；`PROFILES` 定价表给出每个入口的基础额与
单位包价（MiB 与 CPU 权重）。
"""

from __future__ import annotations

POLICY = {
    "reserve_floor_mib": 2048,
    "reserve_pct_num": 12,
    "reserve_pct_den": 100,
    "cpu_headroom_num": 25,
    "cpu_headroom_den": 100,
    "cpu_min_weight": 1,
    "sample_ttl_s": 1.0,
    "replan_interval_s": 30.0,
    "grow_dwell_s": 60.0,
    "grow_stable_rounds": 2,
    "budget_wait_cap_s": 180,
    "gate_wait_floor_s": 60,
    "gate_wait_scale": 4,
    "ticket_expiry_grace_s": 5.0,
    "jumpahead_max": 2,
    "jumpahead_head_age_s": 90.0,
    "poll_interval_s": 0.02,
    "coordinator_lock_timeout_s": 5.0,
    "oom_score_adj": 500,
    "priors": {
        "key_fields": ["component", "binary_kind", "channel",
                       "project_hash", "scale_tier"],
        "max_samples": 8,
        "min_samples": 4,
        "decay": 0.9,
        "absolute_max_mib": 16384,
    },
}

PROFILES = {
    "mutation": {"base_mib": 1843,
                 "units": {"pool_worker": {"mib": 5376, "weight": 2,
                                           "engine": 1}}},
    "gut_run": {"base_mib": 0,
                "units": {"shard": {"mib": 3200, "weight": 2, "engine": 1}}},
    "map_update": {"base_mib": 0,
                   "units": {"gut_shard": {"mib": 3200, "weight": 2,
                                           "engine": 1},
                             "gherkin_shard": {"mib": 3200, "weight": 2,
                                               "engine": 1}}},
    "measure_run": {"base_mib": 0,
                    "units": {"gut_shard": {"mib": 3200, "weight": 2,
                                            "engine": 1},
                              "gherkin_shard": {"mib": 3200, "weight": 2,
                                                "engine": 1}}},
    "measure_coverage": {"base_mib": 0,
                         "units": {"shard": {"mib": 3200, "weight": 2,
                                             "engine": 1}}},
    "measure_risk": {"base_mib": 0,
                     "units": {"shard": {"mib": 3200, "weight": 2,
                                         "engine": 1}}},
    "measure_diagnose": {"base_mib": 0,
                         "units": {"engine": {"mib": 3200, "weight": 2,
                                              "engine": 1}}},
    "gherkin_run": {"base_mib": 0,
                    "units": {"engine": {"mib": 3200, "weight": 2,
                                         "engine": 1}}},
    "gherkin_mutate": {"base_mib": 0,
                       "units": {"engine": {"mib": 3200, "weight": 2,
                                            "engine": 1}}},
    "parity": {"base_mib": 512,
               "units": {"ast_worker": {"mib": 512, "weight": 1,
                                        "engine": 0}}},
    "static": {"base_mib": 256,
               "units": {"task": {"mib": 256, "weight": 1, "engine": 0}}},
}


def reserve_mib_for(mem_total_mib: int) -> int:
    """`max(2048, ceil(12%×M_cap))`。"""
    num = POLICY["reserve_pct_num"] * max(1, int(mem_total_mib))
    pct = -(-num // POLICY["reserve_pct_den"])
    return max(POLICY["reserve_floor_mib"], pct)


def cpu_cap_weight_for(cores: int) -> int:
    """`floor((1−headroom)×cores)`，下限 1。"""
    num = (POLICY["cpu_headroom_den"] - POLICY["cpu_headroom_num"]) \
        * max(1, int(cores))
    return max(POLICY["cpu_min_weight"], num // POLICY["cpu_headroom_den"])


def external_load_weight(load1: float, granted_cpu: int) -> int:
    """外部负载估计 = max(0, load1 − gqt 已授权权重)。"""
    est = int(load1) - int(granted_cpu)
    return est if est > 0 else 0


def unit_fit_count(room_mib: int, base_mib: int, unit_mib: int) -> int:
    """`room` 内减去基础额后能放几个单位包；不足一个整包 = 0。"""
    room = int(room_mib)
    if room < int(base_mib):
        return 0
    if int(unit_mib) <= 0:
        return 0
    return (room - int(base_mib)) // int(unit_mib)


def replan_step(now: float, last_replan: float, last_effective: int,
                low_streak: int, snapshot: dict, room_now: int,
                requested: int) -> tuple:
    """重看节拍（纯函数）。

    - 距上次重看 < `replan_interval_s`：不重算（hold, 原值, streak, False）。
    - 降档：下一个重看点立即生效（`room_now < last_effective`）。
    - 升档：`room_now > last_effective` 需连续 `grow_stable_rounds`
      （默认 2 次，≥ `grow_dwell_s`）且不超过 `requested`。
    返回 `(action, effective, low_streak, replanned)`，
    `action ∈ {hold, down, up}`。
    """
    interval = POLICY["replan_interval_s"]
    if now - last_replan < interval:
        return ("hold", int(last_effective), int(low_streak), False)
    room = max(0, int(room_now))
    last = max(0, int(last_effective))
    want = min(room, max(0, int(requested)))
    if want < last:
        return ("down", want, 0, True)
    if want > last:
        streak = int(low_streak) + 1
        if streak >= POLICY["grow_stable_rounds"]:
            return ("up", want, 0, True)
        return ("hold", last, streak, True)

    return ("hold", last, int(low_streak), True)


def _profile_of(entry: str) -> dict:
    return PROFILES[entry]


def _fit_units(profile: dict, unit_name: str, room_total_mib: int,
               base_mib: int) -> int:
    unit = profile["units"][unit_name]
    return unit_fit_count(room_total_mib, base_mib, unit["mib"])


def build_plan(request: dict, snapshot: dict, committed: dict) -> dict:
    """纯函数：快照 + 账本占用 → `gqt-perf-plan/1` 计划 dict。

    `committed` = `{"mem_mib", "cpu_weight", "u_mib", "scan_complete"}`
    （preview/legacy 传全零视图）。两维额度在同一份计算里原子取小。
    """
    entry = request["entry"]
    profile = _profile_of(entry)
    base_mib = profile["base_mib"]
    mem_total = int(snapshot["mem_total_mib"])
    a_eff = int(snapshot["mem_available_mib"])
    cgroup_head = snapshot.get("cgroup_headroom_mib")
    if cgroup_head is not None:
        a_eff = min(a_eff, int(cgroup_head))
    m_eff = mem_total
    cgroup_max = snapshot.get("cgroup_mem_max_mib")
    if cgroup_max is not None:
        m_eff = min(m_eff, int(cgroup_max))
    reserve = reserve_mib_for(m_eff)
    cores = int(snapshot["cores"])
    cpu_cap_weight = cpu_cap_weight_for(cores)
    granted_cpu = int(committed.get("cpu_weight", 0))
    ext = external_load_weight(float(snapshot.get("load1", 0.0)),
                               granted_cpu)
    cpu_room_weight = max(POLICY["cpu_min_weight"],
                          cpu_cap_weight - ext) - granted_cpu

    u_est = min(int(committed.get("u_mib", 0)),
                int(committed.get("mem_mib", 0)))
    room_dynamic = a_eff + u_est - reserve - int(committed.get("mem_mib", 0))
    room_static = m_eff - reserve - int(committed.get("mem_mib", 0))
    room_total = min(room_dynamic, room_static)

    granted_units: dict = {}
    k_mem_min = None
    k_cpu_min = None
    total_mib = base_mib
    total_weight = 0
    engine_slots = 0
    requested_total = 0
    for unit_name, count in request["units"].items():
        unit = profile["units"][unit_name]
        want = max(0, int(count))
        requested_total += want
        k_mem = _fit_units(profile, unit_name, room_total - (
            total_mib - base_mib), base_mib)
        k_mem = min(k_mem, want)
        k_cpu = max(0, cpu_room_weight - total_weight) // max(1,
                                                              unit["weight"])
        k_cpu = min(k_cpu, want)
        k = min(k_mem, k_cpu)
        granted_units[unit_name] = k
        total_mib += k * unit["mib"]
        total_weight += k * unit["weight"]
        engine_slots += k * int(unit.get("engine", 0))
        if k_mem < want and (k_mem_min is None or k_mem < k_mem_min):
            k_mem_min = k_mem
        if k_cpu < want and (k_cpu_min is None or k_cpu < k_cpu_min):
            k_cpu_min = k_cpu

    granted = sum(granted_units.values())
    clamped = granted < requested_total
    reason = None
    if clamped:
        if k_mem_min is not None and (
                k_cpu_min is None or k_mem_min <= k_cpu_min):
            reason = "memory_budget"
        else:
            reason = "load_budget"

    pool_k = granted if granted > 0 else 0
    shards = None
    shard_units = [name for name in granted_units
                   if name.endswith("shard")]
    if shard_units:
        shards = {name: granted_units[name] for name in granted_units
                  if name.endswith("shard")}
    timeout_s = int(request.get("timeout_s", 600))
    gate_wait_s = max(POLICY["gate_wait_floor_s"],
                      POLICY["gate_wait_scale"] * timeout_s)
    wait_cap = int(request.get("wait_cap_s", 0)) or \
        POLICY["budget_wait_cap_s"]
    wait_s = min(gate_wait_s, wait_cap)

    plan = {
        "schema": "gqt-perf-plan/1",
        "decision": "run",
        "entry": entry,
        "mode": request.get("_mode", "dynamic"),
        "run": {
            "pool": {"max_workers": max(1, pool_k) if pool_k else 0,
                     "ceiling": max(1, pool_k) if pool_k else 0},
            "shards": shards,
            "engine_slots": engine_slots,
            "process": {"oom_score_adj": POLICY["oom_score_adj"]},
        },
        "effective": {
            "now": granted,
            "granted": granted,
            "requested": requested_total,
            "clamped": clamped,
            "reason": reason,
        },
        "limits": {
            "wait_s": wait_s,
            "gate_wait_s": gate_wait_s,
            "wait_source": (
                f"derived budget wait: min(resolve_gate_wait_s, {wait_s})"),
        },
        "replan": {"interval_s": int(POLICY["replan_interval_s"]),
                   "grow_dwell_s": int(POLICY["grow_dwell_s"])},
        "quota": {"mem_mib": total_mib, "cpu_weight": total_weight,
                  "reserve_mib": reserve,
                  "cpu_cap_weight": cpu_cap_weight},
        "telemetry": {
            "sampled_at": float(snapshot.get("sampled_at", 0.0)),
            "ttl_s": POLICY["sample_ttl_s"],
            "mem_total_mib": mem_total,
            "mem_available_mib": int(snapshot["mem_available_mib"]),
            "reserve_mib": reserve,
            "load1": float(snapshot.get("load1", 0.0)),
            "load5": float(snapshot.get("load5", 0.0)),
            "cores": cores,
            "cpu_cap_weight": cpu_cap_weight,
            "cgroup_mem_max_mib": snapshot.get("cgroup_mem_max_mib"),
            "cgroup_headroom_mib": snapshot.get("cgroup_headroom_mib"),
        },
    }
    if granted == 0 and requested_total > 0:
        plan["run"]["pool"]["max_workers"] = 0
        plan["run"]["pool"]["ceiling"] = 0
    return plan


def build_fail_plan(request: dict, snapshot: dict, reason: str) -> dict:
    """门口裁决 fail：零额度计划（schema 对 fail 形态放行 0 上限）。"""
    plan = build_plan(request, snapshot,
                      {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                       "scan_complete": True})
    plan["decision"] = "fail"
    plan["effective"]["now"] = 0
    plan["effective"]["granted"] = 0
    plan["effective"]["clamped"] = True
    plan["effective"]["reason"] = reason
    plan["run"]["pool"]["max_workers"] = 0
    plan["run"]["pool"]["ceiling"] = 0
    plan["run"]["shards"] = None
    plan["run"]["engine_slots"] = 0
    plan["quota"]["mem_mib"] = 0
    plan["quota"]["cpu_weight"] = 0
    return plan


def build_legacy_plan(request: dict, snapshot: dict) -> dict:
    """应急回退：纯 CPU 公式 `max(2, cores//2)`，不参与账本。"""
    cores = int(snapshot["cores"])
    ceiling = max(2, cores // 2)
    profile = _profile_of(request["entry"])
    requested_total = sum(int(c) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = int(request["requested_jobs"])
    granted = max(1, min(requested_total, ceiling))
    clamped = granted < requested_total
    plan = build_plan(request, snapshot,
                      {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                       "scan_complete": True})
    plan["mode"] = "legacy_cpu_only"
    plan["effective"]["now"] = granted
    plan["effective"]["granted"] = granted
    plan["effective"]["requested"] = requested_total
    plan["effective"]["clamped"] = clamped
    plan["effective"]["reason"] = "jobs_cap" if clamped else None
    pool_k = granted
    plan["run"]["pool"]["max_workers"] = pool_k
    plan["run"]["pool"]["ceiling"] = pool_k
    engine_bearing = sum(int(u.get("engine", 0)) for u in
                         profile["units"].values() if u.get("engine"))
    plan["run"]["engine_slots"] = granted if engine_bearing else 0
    if "shard" in request["units"] or any(
            n.endswith("shard") for n in request["units"]):
        plan["run"]["shards"] = {name: granted for name in
                                 request["units"]}
    plan["quota"]["mem_mib"] = 0
    plan["quota"]["cpu_weight"] = granted
    return plan


def prior_merge(component_mib: int, samples: list) -> int:
    """实测先验合并（纯函数）：最近 N 样本峰值 × 1.10 上浮，衰减下限
    `max(static, decay×p_old)` 由调用方维护；结果夹在
    `[component_mib, absolute_max_mib]`。"""
    pri = POLICY["priors"]
    clean = [int(s) for s in (samples or [])[-int(pri["max_samples"]):]
             if int(s) > 0]
    if len(clean) < int(pri["min_samples"]):
        return component_mib
    peak = max(clean)
    raised = -(-peak * 110 // 100)  # ceil(1.10×peak)
    out = max(component_mib, min(raised, int(pri["absolute_max_mib"])))
    return out


def replan_room_units(entry: str, unit_name: str, snapshot: dict,
                      committed: dict) -> int:
    """重看节拍的额度重算（纯函数）：与 build_plan 同一套两维公式，
    返回该单位类型当前允许的单位数（含 base 占位）。"""
    profile = _profile_of(entry)
    unit = profile["units"][unit_name]
    base_mib = profile["base_mib"]
    a_eff = int(snapshot["mem_available_mib"])
    head = snapshot.get("cgroup_headroom_mib")
    if head is not None:
        a_eff = min(a_eff, int(head))
    m_eff = int(snapshot["mem_total_mib"])
    cmax = snapshot.get("cgroup_mem_max_mib")
    if cmax is not None:
        m_eff = min(m_eff, int(cmax))
    reserve = reserve_mib_for(m_eff)
    u_est = min(int(committed.get("u_mib", 0)),
                int(committed.get("mem_mib", 0)))
    r_mem = int(committed.get("mem_mib", 0))
    room = min(m_eff - reserve - r_mem,
               a_eff + u_est - reserve - r_mem)
    k_mem = unit_fit_count(room, base_mib, unit["mib"])
    cpu_cap_weight = cpu_cap_weight_for(int(snapshot["cores"]))
    ext = external_load_weight(float(snapshot.get("load1", 0.0)),
                               int(committed.get("cpu_weight", 0)))
    cpu_room = max(POLICY["cpu_min_weight"],
                   cpu_cap_weight - ext) - int(committed.get("cpu_weight", 0))
    k_cpu = max(0, cpu_room) // max(1, unit["weight"])
    return max(0, min(k_mem, k_cpu))
