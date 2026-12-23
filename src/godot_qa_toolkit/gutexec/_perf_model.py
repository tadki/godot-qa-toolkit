"""SEE-1796 perf 纯函数策略（私有模块，无 IO；测试经 `perf` 公开再导出）。

计价表 = 设计 v1 §4.2（已批准口径，复核 H3/N1）：
- mutation：基础额 1,920 + 5,376/包（权重 2，引擎 1/包）；
- serial_mutation：基础额 1,920 + 2,688 ×1（权重 2，引擎 1，强制 k=1）；
- engine_shard（gut run / map-update / measure run / gherkin 会话）：
  基础额 1,920 整批共付一份 + 2,688/片（权重 2，引擎 1/片）；
  双臂串行取较大者、并行才相加且总和不得超余量（设计 v1 §8-T25；
  并行拟合给不满每臂 ≥1 片而串行能时，自动退为双臂串行重算——
  实施计划 §2.5）；
- extra_engine：0 基础 + 2,688（权重 1，引擎 1）——第 2 并发引擎补额档；
- ast_worker：基础额 512 + 512/worker（权重 1，无引擎）。
"""

from __future__ import annotations

import math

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
               "max_samples": 8, "min_samples": 4,
               "raise_num": 108, "raise_den": 100,
               "component_hard_cap_mib": {"py_worker": 6144,
                                          "engine": 4096},
               "bundle_hard_cap_mib": 10240,
               "unit_hard_cap_mib": {"pool_worker": 10240},
               "expiry_s": 14 * 86400,
               "round_up_mib": 128},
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


def reserve_mib_for(mem_total_mib):
    num = POLICY["reserve_pct_num"] * max(1, int(mem_total_mib))
    pct = -(-num // POLICY["reserve_pct_den"])
    return max(POLICY["reserve_floor_mib"], pct)


def cpu_cap_weight_for(cores):
    num = (POLICY["cpu_headroom_den"] - POLICY["cpu_headroom_num"]) \
        * max(1, int(cores))
    return max(POLICY["cpu_min_weight"], num // POLICY["cpu_headroom_den"])


def external_load_weight(load1, granted_cpu):
    est = float(load1) - float(granted_cpu)
    return est if est > 0.0 else 0.0


def unit_fit_count(room_mib, base_mib, unit_mib):
    room = int(room_mib)
    if room < int(base_mib):
        return 0
    if int(unit_mib) <= 0:
        return 0
    return (room - int(base_mib)) // int(unit_mib)


def prior_merge(component_mib, samples, hard_cap_mib=None):
    """实测先验合并（设计 v1 §4.5 / 复核 R4/R5 中 1）：ceil(1.08 × 最近
    8 样本最大值)，封顶按分量硬顶——默认 py+eng 合计 10240（变异包
    口径）；引擎档等调用方按单位显式传 `hard_cap_mib`（如 4096）；
    封顶后再向上取整到 128MiB 倍数（设计 §4.5 对齐步）。只升不降：
    下限为静态价。较旧口径（1.10 / 16384）收紧——单次尖峰封顶后仍可
    批 1 包，防 14 天锁死。"""
    pri = POLICY["priors"]
    clean = [int(s) for s in (samples or [])[-int(pri["max_samples"]):]
             if int(s) > 0]
    if len(clean) < int(pri["min_samples"]):
        return component_mib
    peak = max(clean)
    cap = int(hard_cap_mib) if hard_cap_mib is not None \
        else int(pri["bundle_hard_cap_mib"])
    raised = -(-int(pri["raise_num"]) * peak // int(pri["raise_den"]))
    capped = min(cap, raised)
    align = int(pri.get("round_up_mib", 128))
    if align > 1 and capped > 0:
        capped = -(-capped // align) * align
    return max(int(component_mib), capped)


def replan_step(now, last_replan, last_effective, low_streak, room_now,
                requested):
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


def _profile_of(entry):
    return PROFILES[entry]


def _snapshot_envelope(snapshot):
    a_eff = int(snapshot["mem_available_mib"])
    head = snapshot.get("cgroup_headroom_mib")
    if head is not None:
        a_eff = min(a_eff, int(head))
    m_eff = int(snapshot["mem_total_mib"])
    cmax = snapshot.get("cgroup_mem_max_mib")
    if cmax is not None:
        m_eff = min(m_eff, int(cmax))
    return m_eff, a_eff


def _cpu_allowed_weight(snapshot, committed, lane_weight):
    cpu_cap_weight = cpu_cap_weight_for(int(snapshot["cores"]))
    ext = external_load_weight(float(snapshot.get("load1", 0.0)),
                               int(committed.get("cpu_weight", 0)))
    # 外部负载估计取上取整：折减不得因浮点截断而放得更宽（低 2）
    return max(int(lane_weight), cpu_cap_weight - math.ceil(ext))


def _fit_unit_set(profile, request, room_total_mib, cpu_allowed_weight,
                  committed, arms_parallel=False, prior_prices=None):
    """按入口单位表拟合（复核 N1：串行臂取 max、并行臂顺序扣减后
    相加且总和不得超 room_total_mib）。"""
    granted = {}
    binds_mem = False
    binds_cpu = False
    remaining_mem = room_total_mib
    remaining_cpu = cpu_allowed_weight - int(committed.get("cpu_weight", 0))
    base = profile["base_mib"]
    first = True

    def _price(name):
        unit = profile["units"][name]
        if prior_prices and name in prior_prices:
            return int(prior_prices[name])
        return int(unit["mib"])

    for unit_name, want in request["units"].items():
        unit = profile["units"][unit_name]
        price = _price(unit_name)
        weight = max(1, int(unit["weight"]))
        want = max(0, int(want))
        if profile.get("force_k1"):
            want = min(want, 1)
        if first:
            fit_room = remaining_mem
            fit_cpu = remaining_cpu
            first = False
        elif arms_parallel:
            # 复核 R4 高 2：并行臂各臂扣减与承诺计价（_quota_for）同价
            prev_mem = sum(_price(n) * c for n, c in granted.items())
            prev_wt = sum(profile["units"][n]["weight"] * c
                          for n, c in granted.items())
            fit_room = remaining_mem - prev_mem
            fit_cpu = remaining_cpu - prev_wt
        else:
            fit_room = remaining_mem
            fit_cpu = remaining_cpu
        k_mem = unit_fit_count(fit_room, base, price)
        k_mem = min(k_mem, want)
        k_cpu = fit_cpu // weight
        k_cpu = min(k_cpu, want)
        k = min(k_mem, k_cpu)
        granted[unit_name] = max(0, k)
        if k < want:
            if k_mem <= k_cpu:
                binds_mem = True
            elif k_cpu < k_mem:
                binds_cpu = True
    return granted, {"binds_mem": binds_mem, "binds_cpu": binds_cpu}


def _quota_for(profile, granted, arms_parallel, prior_prices=None):
    """承诺计价与拟合同源：单位价优先取 `prior_prices`（高 2），避免
    「拟合按抬价、承诺按原价」的账实不一致。"""
    if not granted:
        return {"mem": 0, "cpu": 0, "engines": 0}

    def price_of(name):
        unit = profile["units"][name]
        if prior_prices and name in prior_prices:
            return int(prior_prices[name])
        return int(unit["mib"])

    items = [(n, profile["units"][n], c) for n, c in granted.items()]
    if arms_parallel:
        mem = sum(price_of(n) * c for n, _u, c in items)
        cpu = sum(u["weight"] * c for _, u, c in items)
        eng = sum(u.get("engine", 0) * c for _, u, c in items)
    else:
        mem = max(price_of(n) * c for n, _u, c in items)
        cpu = max(u["weight"] * c for _, u, c in items)
        eng = max(u.get("engine", 0) * c for _, u, c in items)
    return {"mem": int(mem), "cpu": int(cpu), "engines": int(eng)}


def build_plan(request, snapshot, committed):
    entry = request["entry"]
    profile = _profile_of(entry)
    m_eff, a_eff = _snapshot_envelope(snapshot)
    reserve = reserve_mib_for(m_eff)
    r_mem = int(committed.get("mem_mib", 0))
    u_est = min(int(committed.get("u_mib", 0)), r_mem)
    room_total = max(0, min(m_eff, a_eff + u_est) - reserve - r_mem)
    lanes = _cpu_allowed_weight(
        snapshot, committed,
        max(1, int(next(iter(profile["units"].values()))["weight"])))
    prior_prices = request.get("prior_prices") or None
    arms_parallel = bool(request.get("arms_parallel", False))
    granted, detail = _fit_unit_set(profile, request, room_total, lanes,
                                    committed, arms_parallel, prior_prices)
    if arms_parallel:
        # 实施计划 §2.5：--arms-parallel 拟合给不满每个请求臂 ≥1 片、
        # 而串行能给到时，自动退为双臂串行重算（quota 同步按串行口径
        # 取 max，不再叠加计费）
        starved = [n for n, want in request["units"].items()
                   if int(want) > 0 and int(granted.get(n, 0)) == 0]
        if starved:
            serial_granted, serial_detail = _fit_unit_set(
                profile, request, room_total, lanes, committed, False,
                prior_prices)
            if all(int(serial_granted.get(n, 0)) >= 1 for n in starved):
                granted, detail = serial_granted, serial_detail
                arms_parallel = False
    quota = _quota_for(profile, granted, arms_parallel, prior_prices)
    quota["mem"] = max(quota["mem"] + profile["base_mib"],
                       profile["base_mib"])
    granted_total = sum(granted.values())
    requested_total = sum(max(0, int(c)) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = max(requested_total, int(request["requested_jobs"]))
    clamped = granted_total < requested_total
    reason = None
    if clamped:
        if detail["binds_mem"] or not detail["binds_cpu"]:
            reason = "memory_budget"
        else:
            reason = "load_budget"
    pool_capacity = max(1, requested_total)
    engine_slots = quota["engines"]
    timeout_s = int(request.get("timeout_s", 600))
    gate_wait_s = max(POLICY["gate_wait_floor_s"],
                      POLICY["gate_wait_scale"] * timeout_s)
    wait_cap = int(request.get("wait_cap_s", 0)) or POLICY["budget_wait_cap_s"]
    wait_s = min(gate_wait_s, wait_cap)
    plan = {
        "schema": "gqt-perf-plan/1", "decision": "run", "entry": entry,
        "mode": request.get("_mode", "dynamic"),
        "run": {"pool": {"max_workers": granted_total, "ceiling": pool_capacity},
                "shards": {n: k for n, k in granted.items()
                           if n.endswith("shard")} or None,
                "engine_slots": engine_slots,
                "process": {"oom_score_adj": POLICY["oom_score_adj"]}},
        "effective": {"now": granted_total, "granted": granted_total,
                      "requested": requested_total, "clamped": clamped,
                      "reason": reason},
        "limits": {"wait_s": wait_s, "gate_wait_s": gate_wait_s,
                   "wait_source": f"derived budget wait: "
                                  f"min(resolve_gate_wait_s, {wait_s})"},
        "replan": {"interval_s": int(POLICY["replan_interval_s"]),
                   "grow_dwell_s": int(POLICY["grow_stable_rounds"])
                                   * int(POLICY["replan_interval_s"])},
        "quota": {"mem_mib": quota["mem"], "cpu_weight": quota["cpu"],
                  "reserve_mib": reserve,
                  "cpu_cap_weight": cpu_cap_weight_for(int(snapshot["cores"]))},
        "telemetry": {
            "sampled_at": float(snapshot.get("sampled_at", 0.0)),
            "ttl_s": POLICY["sample_ttl_s"],
            "mem_total_mib": m_eff, "mem_available_mib": a_eff,
            "reserve_mib": reserve,
            "load1": float(snapshot.get("load1", 0.0)),
            "load5": float(snapshot.get("load5", 0.0)),
            "cores": int(snapshot["cores"]),
            "cpu_cap_weight": cpu_cap_weight_for(int(snapshot["cores"])),
            "cgroup_mem_max_mib": snapshot.get("cgroup_mem_max_mib"),
            "cgroup_headroom_mib": snapshot.get("cgroup_headroom_mib")},
    }
    return plan


def build_fail_plan(request, snapshot, reason):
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


def build_legacy_plan(request, snapshot):
    cores = int(snapshot["cores"])
    ceiling = max(2, cores // 2)
    profile = _profile_of(request["entry"])
    requested_total = sum(max(0, int(c)) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = max(requested_total, int(request["requested_jobs"]))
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
    shards = {name: min(int(c), ceiling) for name, c in
              request["units"].items()}
    plan["run"]["shards"] = shards if any(
        n.endswith("shard") for n in shards) else None
    plan["quota"]["mem_mib"] = 0
    plan["quota"]["cpu_weight"] = granted
    return plan


def replan_room_units(entry, unit_name, snapshot, committed,
                      own_mem_mib=0, own_cpu_weight=0, requested=0,
                      prior_prices=None):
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
    allowed = max(lane_weight, cpu_cap_weight - math.ceil(ext))
    cpu_room_self = allowed - (int(committed.get("cpu_weight", 0))
                               - own_cpu_weight)
    k_cpu = max(0, cpu_room_self) // lane_weight
    fit = room_self >= profile["base_mib"] + price
    if k_cpu < 1 and fit:
        k_cpu = 1
    want = max(1, int(requested)) if requested else 1 << 30
    return max(0, min(k_mem, k_cpu, want))


def mutation_cap_fits(snapshot, entry="mutation"):
    """(mem_fit, cpu_fit)：指定入口单位档的二维可批包数（纯快照、零账本
    preview 口径；cpu_fit 含 §SPEC-018 25% CPU 余量与外部负载折减，
    保底 1 路）。mutation 封顶单源（§SPEC-008）经 perf 公开再导出消费。"""
    profile = _profile_of(entry)
    unit = next(iter(profile["units"].values()))
    m_eff, a_eff = _snapshot_envelope(snapshot)
    reserve = reserve_mib_for(m_eff)
    room = max(0, min(m_eff, a_eff) - reserve)
    mem_fit = unit_fit_count(room, profile["base_mib"], int(unit["mib"]))
    weight = max(1, int(unit["weight"]))
    lanes = _cpu_allowed_weight(snapshot, {"cpu_weight": 0}, weight)
    cpu_fit = max(1, lanes // weight)
    return mem_fit, cpu_fit


def plan_job_width(jobs, dynamic_cap, env_cap=None):
    """统一生效目标宽度（§SPEC-008 单源，设计 v1 §5.1 plan_width）：
    `--jobs 1` 恒 1；`j<=0`（非 CLI 直调）→ 1（内部下限统一为 1）；
    D=0 → 1（实跑排队拿 ≥1 额度）；默认/显式均不超 min(D, env_cap)。"""
    d = max(0, int(dynamic_cap))
    if jobs == 1:
        return 1
    if jobs is not None and int(jobs) <= 0:
        return 1
    if d == 0:
        return 1
    base = d if env_cap is None else min(d, max(1, int(env_cap)))
    if jobs is None:
        return max(1, base)
    return max(1, min(int(jobs), base))
