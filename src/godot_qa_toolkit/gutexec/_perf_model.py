"""SEE-1796 perf 纯函数策略（私有模块，无 IO；测试经 `perf` 公开再导出）。

计价表 = 设计 v1（已批准口径，复核 H3）：
- `mutation_pool`：基础额 1,920 + 5,376/包（权重 2）；
- `serial_mutation`：基础额 1,920 + 2,688 ×1（权重 2，强制 k=1）；
- `engine_shard`（gut run / map-update / measure run / gherkin 会话）：
  基础额 1,920 整批共付一份 + 2,688/片（权重 2）；双臂串行取较大者、
  并行才相加（实施计划 §2.5 / 设计 v1 §8-T25）；
- `extra_engine`：0 基础 + 2,688（权重 1）——第 2 并发引擎补额档；
- `ast_worker`：基础额 512 + 512/worker（权重 1）。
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
    "grow_stable_rounds": 2,
    "grow_step": 1,
    "budget_wait_cap_s": 180,
    "gate_wait_floor_s": 60,
    "gate_wait_scale": 4,
    "extra_engine_wait_s": 15.0,
    "ticket_expiry_grace_s": 5.0,
    "jumpahead_head_age_s": 60.0,
    "jumpahead_max": 2,
    "poll_base_s": 0.2,
    "poll_jitter": 0.2,
    "coordinator_lock_timeout_s": 5.0,
    "oom_score_adj": 500,
    "unknown_lease_mem_mib": 10240,
    "unknown_lease_cpu": 4,
    "priors": {"key_fields": ["component", "binary_kind", "channel",
                              "project_hash", "scale_tier"],
               "max_samples": 8, "min_samples": 4, "decay": 0.9,
               "absolute_max_mib": 16384},
}

PROFILES = {
    "mutation": {"base_mib": 1920,
                 "units": {"pool_worker": {"mib": 5376, "weight": 2,
                                           "engine": 1}}},
    "mutation_serial": {"base_mib": 1920,
                        "units": {"engine": {"mib": 2688, "weight": 2,
                                             "engine": 1}},
                        "force_k1": True},
    "gut_run": {"base_mib": 1920,
                "units": {"shard": {"mib": 2688, "weight": 2, "engine": 1}}},
    "map_update": {"base_mib": 1920,
                   "units": {"gut_shard": {"mib": 2688, "weight": 2,
                                           "engine": 1},
                             "gherkin_shard": {"mib": 2688, "weight": 2,
                                               "engine": 1}}},
    "measure_run": {"base_mib": 1920,
                    "units": {"gut_shard": {"mib": 2688, "weight": 2,
                                            "engine": 1},
                              "gherkin_shard": {"mib": 2688, "weight": 2,
                                                "engine": 1}}},
    "measure_coverage": {"base_mib": 1920,
                         "units": {"shard": {"mib": 2688, "weight": 2,
                                             "engine": 1}}},
    "measure_risk": {"base_mib": 1920,
                     "units": {"shard": {"mib": 2688, "weight": 2,
                                         "engine": 1}}},
    "measure_diagnose": {"base_mib": 1920,
                         "units": {"engine": {"mib": 2688, "weight": 2,
                                              "engine": 1}},
                         "force_k1": True},
    "gherkin_run": {"base_mib": 1920,
                    "units": {"engine": {"mib": 2688, "weight": 2,
                                         "engine": 1}},
                    "force_k1": True},
    "gherkin_mutate": {"base_mib": 1920,
                       "units": {"engine": {"mib": 2688, "weight": 2,
                                            "engine": 1}},
                       "force_k1": True},
    "extra_engine": {"base_mib": 0,
                     "units": {"extra_engine": {"mib": 2688, "weight": 1,
                                                "engine": 1}},
                     "force_k1": True},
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


def external_load_weight(load1: float, granted_cpu: int) -> float:
    """外部负载估计 = max(0.0, load1 − gqt 已授权权重)（浮点不截断，L4）。"""
    est = float(load1) - float(granted_cpu)
    return est if est > 0.0 else 0.0


def unit_fit_count(room_mib: int, base_mib: int, unit_mib: int) -> int:
    """`room` 内减去基础额后能放几个单位包；不足一个整包 = 0。"""
    room = int(room_mib)
    if room < int(base_mib):
        return 0
    if int(unit_mib) <= 0:
        return 0
    return (room - int(base_mib)) // int(unit_mib)


def prior_merge(component_mib: int, samples: list) -> int:
    """实测先验合并（纯函数）：最近 N 样本峰值 × 1.10 上浮；样本数
    < `min_samples` 用静态默认；结果夹在
    `[component_mib, absolute_max_mib]`。"""
    pri = POLICY["priors"]
    clean = [int(s) for s in (samples or [])[-int(pri["max_samples"]):]
             if int(s) > 0]
    if len(clean) < int(pri["min_samples"]):
        return component_mib
    peak = max(clean)
    raised = -(-peak * 110 // 100)  # ceil(1.10×peak)
    return max(component_mib, min(raised, int(pri["absolute_max_mib"])))


def replan_step(now: float, last_replan: float, last_effective: int,
                low_streak: int, room_now: int, requested: int) -> tuple:
    """重看节拍（纯函数，L4：去掉未用参数）。

    - 距上次重看 < `replan_interval_s`：不重算（hold, 原值, streak, False）。
    - 降档：下一个重看点立即生效。
    - 升档：`room_now > last_effective` 需连续 `grow_stable_rounds`
      （默认 2 次，30s 节拍下即 ≥60s 窗口），且每次只加
      `grow_step`（默认 1）路，不超过 `requested`。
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
            value = min(want, last + int(POLICY["grow_step"]))
            return ("up", value, 0, True)
        return ("hold", last, streak, True)
    return ("hold", last, int(low_streak), True)


def _profile_of(entry: str) -> dict:
    return PROFILES[entry]


def _snapshot_envelope(snapshot: dict) -> "tuple[int, int]":
    a_eff = int(snapshot["mem_available_mib"])
    head = snapshot.get("cgroup_headroom_mib")
    if head is not None:
        a_eff = min(a_eff, int(head))
    m_eff = int(snapshot["mem_total_mib"])
    cmax = snapshot.get("cgroup_mem_max_mib")
    if cmax is not None:
        m_eff = min(m_eff, int(cmax))
    return m_eff, a_eff


def _cpu_allowed_weight(snapshot: dict, committed: dict,
                        lane_weight: int) -> int:
    """全机新批准可用 CPU 权重（含保底 1 路该入口的权重，复核 H2）。"""
    cpu_cap_weight = cpu_cap_weight_for(int(snapshot["cores"]))
    ext = external_load_weight(float(snapshot.get("load1", 0.0)),
                               int(committed.get("cpu_weight", 0)))
    return max(int(lane_weight), cpu_cap_weight - int(ext))


def _fit_unit_set(profile: dict, request: dict, room_total_mib: int,
                  cpu_allowed_weight: int, committed: dict,
                  prior_prices: "dict | None" = None) -> "tuple[dict, dict]":
    """按入口单位表逐类拟合：返回 (granted_units, k_mem/k_cpu 明细)。

    基础额整批共付一次；多类单位（双臂）各自拟合后由调用方按
    串行/并行口径汇总。CPU 侧每类权重相加竞争同一份权重预算。"""
    granted: dict = {}
    binds_mem = False
    binds_cpu = False
    weight_used = 0
    for unit_name, want in request["units"].items():
        unit = profile["units"][unit_name]
        price = int(unit["mib"])
        if prior_prices and unit_name in prior_prices:
            price = int(prior_prices[unit_name])
        weight = max(1, int(unit["weight"]))
        want = max(0, int(want))
        if profile.get("force_k1"):
            want = min(want, 1)
        room_after_prev = room_total_mib - (
            sum(profile["units"][n]["mib"] * c for n, c in
                granted.items() if n != unit_name) if False else 0)
        k_mem = unit_fit_count(room_total_mib, profile["base_mib"], price)
        k_mem = min(k_mem, want)
        cpu_room = cpu_allowed_weight - int(committed.get("cpu_weight", 0)) \
            - weight_used
        k_cpu = cpu_room // weight
        if k_cpu < 1 and cpu_room >= weight:
            k_cpu = 1  # 保底 1 路（H2：按「1 个单位」而非权重 1）
        k_cpu = min(k_cpu, want)
        k = min(k_mem, k_cpu)
        granted[unit_name] = max(0, k)
        weight_used += k * weight
        if k < want:
            if k_mem < want and (k_mem <= k_cpu or k_cpu >= want):
                binds_mem = True
            elif k_cpu < want:
                binds_cpu = True
    detail = {"binds_mem": binds_mem, "binds_cpu": binds_cpu,
              "weight_used": weight_used}
    return granted, detail


def _quota_for(profile: dict, granted: dict, arms_parallel: bool) -> dict:
    """串行臂取较大者、并行臂相加（复核 H3/设计 v1 §8-T25）。"""
    if not granted:
        return {"mem": 0, "cpu": 0, "engines": 0}
    if arms_parallel:
        mem = sum(profile["units"][n]["mib"] * c for n, c in
                  granted.items())
        cpu = sum(profile["units"][n]["weight"] * c for n, c in
                  granted.items())
        engines = sum(profile["units"][n].get("engine", 0) * c for n, c in
                      granted.items())
    else:
        mem = max(profile["units"][n]["mib"] * c for n, c in
                  granted.items())
        cpu = max(profile["units"][n]["weight"] * c for n, c in
                  granted.items())
        engines = max(profile["units"][n].get("engine", 0) * c for n, c in
                      granted.items())
    return {"mem": int(mem), "cpu": int(cpu), "engines": int(engines)}


def build_plan(request: dict, snapshot: dict, committed: dict) -> dict:
    """纯函数：快照 + 账本占用 → `gqt-perf-plan/1` 计划 dict。

    `committed` = `{"mem_mib", "cpu_weight", "u_mib", "scan_complete"}`
    （preview/legacy 传全零视图；`u_mib` 为 PSS 口径，addback 封顶在
    `R_mem`）。两维额度在同一份计算里原子取小；权重 ≥2 的入口在外部
    负载压满时仍保底 1 路（复核 H2）。"""
    entry = request["entry"]
    profile = _profile_of(entry)
    m_eff, a_eff = _snapshot_envelope(snapshot)
    reserve = reserve_mib_for(m_eff)
    r_mem = int(committed.get("mem_mib", 0))
    u_est = min(int(committed.get("u_mib", 0)), r_mem)
    room_total = min(m_eff, a_eff + u_est) - reserve - r_mem
    room_total = max(0, room_total)
    lanes = _cpu_allowed_weight(
        snapshot, committed,
        max(1, int(next(iter(profile["units"].values()))["weight"])))
    prior_prices = request.get("prior_prices") or None
    granted, detail = _fit_unit_set(profile, request, room_total, lanes,
                                    committed, prior_prices)
    arms_parallel = bool(request.get("arms_parallel", False))
    quota = _quota_for(profile, granted, arms_parallel)
    quota["mem"] += profile["base_mib"]
    quota["mem"] = max(quota["mem"], profile["base_mib"])
    granted_total = sum(granted.values())
    requested_total = sum(max(0, int(c)) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = max(requested_total,
                              int(request["requested_jobs"]))
    clamped = granted_total < requested_total
    reason = None
    if clamped:
        if detail["binds_mem"] or not detail["binds_cpu"]:
            reason = "memory_budget"
        else:
            reason = "load_budget"

    pool_k = max(granted_total, 1)
    shards = {name: k for name, k in granted.items()
              if name.endswith("shard")} or None
    engine_slots = quota["engines"]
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
            "pool": {"max_workers": pool_k, "ceiling": pool_k},
            "shards": shards,
            "engine_slots": engine_slots,
            "process": {"oom_score_adj": POLICY["oom_score_adj"]},
        },
        "effective": {
            "now": granted_total,
            "granted": granted_total,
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
                   "grow_dwell_s": int(POLICY["grow_stable_rounds"])
                   * int(POLICY["replan_interval_s"])},
        "quota": {"mem_mib": quota["mem"], "cpu_weight": quota["cpu"],
                  "reserve_mib": reserve, "cpu_cap_weight":
                      cpu_cap_weight_for(int(snapshot["cores"]))},
        "telemetry": {
            "sampled_at": float(snapshot.get("sampled_at", 0.0)),
            "ttl_s": POLICY["sample_ttl_s"],
            "mem_total_mib": m_eff,
            "mem_available_mib": a_eff,
            "reserve_mib": reserve,
            "load1": float(snapshot.get("load1", 0.0)),
            "load5": float(snapshot.get("load5", 0.0)),
            "cores": int(snapshot["cores"]),
            "cpu_cap_weight": cpu_cap_weight_for(int(snapshot["cores"])),
            "cgroup_mem_max_mib": snapshot.get("cgroup_mem_max_mib"),
            "cgroup_headroom_mib": snapshot.get("cgroup_headroom_mib"),
        },
    }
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
    """应急回退：纯 CPU 公式 `max(2, cores//2)`，不参与账本。
    多类分片按请求值原样披露（复核 M1：现状 6+4 不翻倍）。"""
    cores = int(snapshot["cores"])
    ceiling = max(2, cores // 2)
    profile = _profile_of(request["entry"])
    requested_total = sum(max(0, int(c)) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = max(requested_total,
                              int(request["requested_jobs"]))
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
    plan["run"]["pool"]["max_workers"] = ceiling
    plan["run"]["pool"]["ceiling"] = ceiling
    engine_bearing = sum(int(u.get("engine", 0)) for u in
                         profile["units"].values() if u.get("engine"))
    plan["run"]["engine_slots"] = granted if engine_bearing else 0
    shards = {name: int(c) for name, c in request["units"].items()}
    if any(n.endswith("shard") for n in shards):
        plan["run"]["shards"] = shards
    else:
        plan["run"]["shards"] = None
    plan["quota"]["mem_mib"] = 0
    plan["quota"]["cpu_weight"] = granted
    return plan


def replan_room_units(entry: str, unit_name: str, snapshot: dict,
                      committed: dict, own_mem_mib: int = 0,
                      own_cpu_weight: int = 0, requested: int = 0,
                      prior_prices: "dict | None" = None) -> int:
    """重看节拍的额度重算（纯函数）：以「本进程可用总量」为准
    （复核 H5：从全机余量里**加回本进程租约**后再拟合，读数不变时
    已持租约的进程并发不变）。"""
    profile = _profile_of(entry)
    unit = profile["units"][unit_name]
    price = int(unit["mib"])
    if prior_prices and unit_name in prior_prices:
        price = int(prior_prices[unit_name])
    m_eff, a_eff = _snapshot_envelope(snapshot)
    reserve = reserve_mib_for(m_eff)
    r_mem = int(committed.get("mem_mib", 0))
    u_est = min(int(committed.get("u_mib", 0)), r_mem)
    room_self = min(m_eff, a_eff + u_est) - reserve - (r_mem - own_mem_mib)
    k_mem = unit_fit_count(room_self, profile["base_mib"], price)
    cpu_cap_weight = cpu_cap_weight_for(int(snapshot["cores"]))
    ext = external_load_weight(float(snapshot.get("load1", 0.0)),
                               int(committed.get("cpu_weight", 0)))
    lane_weight = max(1, int(unit["weight"]))
    allowed = max(lane_weight, cpu_cap_weight - int(ext))
    cpu_room_self = allowed - (int(committed.get("cpu_weight", 0))
                               - own_cpu_weight)
    k_cpu = max(0, cpu_room_self) // lane_weight
    fit = room_self >= profile["base_mib"] + price
    if k_cpu < 1 and fit:
        k_cpu = 1  # 保底 1 路（H2）
    want = max(1, int(requested)) if requested else 1 << 30
    return max(0, min(k_mem, k_cpu, want))
