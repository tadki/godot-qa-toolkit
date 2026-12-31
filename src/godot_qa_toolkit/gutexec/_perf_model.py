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
import os
import sys


# gqt-perf-plan/1 顶层键与内部键（validate_plan 消费；perf.__all__ 面不变）
PLAN_TOP_KEYS = ("schema", "decision", "entry", "mode", "run", "effective",
                 "limits", "replan", "quota", "telemetry")
INTERNAL_PLAN_KEYS = ("_perf_lease", "_perf_fail_detail", "_perf_request")
PERF_SCHEMA = "gqt-perf-plan/1"
ENGINE_KINDS = ("resident", "cold", "extra", "import")
DECISIONS = ("run", "fail")
MODES = ("dynamic", "legacy_cpu_only")
FAIL_REASONS = ("budget_wait_timeout", "budget_unavailable")
BUDGET_REASONS = ("memory_budget", "load_budget")
EFFECTIVE_REASONS = BUDGET_REASONS + ("jobs_cap",) + FAIL_REASONS

class PerfError(RuntimeError):
    """perf 域错误基类。"""


class PlanSchemaError(PerfError):
    """计划 JSON 不符合 `gqt-perf-plan/1`。"""


class PlanRequestError(PerfError):
    """ask 请求不合法（未知 entry/unit、负数等）。"""


class BudgetWaitTimeoutError(PerfError):
    """预算/引擎额度等待超限（携带 cap_s 与 source）。"""

    def __init__(self, message: str, cap_s: float, source: str) -> None:
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


class BudgetUnavailableError(PerfError):
    """机器账本目录不可用（fail-closed）。"""


class EngineSlotDenied(PerfError):
    """第 2 并发引擎补额短等后让路（D-002：非 fatal，调用方应跳过）。"""

    def __init__(self, message: str, cap_s: float = 0.0,
                 source: str = "") -> None:
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


def _validate_plan_header(plan: dict) -> None:
    if not isinstance(plan, dict):
        raise PlanSchemaError("plan must be a dict")
    for key in PLAN_TOP_KEYS:
        if key not in plan:
            raise PlanSchemaError(f"missing key: {key}")
    for key in plan:
        if key not in PLAN_TOP_KEYS and key not in INTERNAL_PLAN_KEYS:
            raise PlanSchemaError(f"unknown key: {key}")
    if plan["schema"] != PERF_SCHEMA:
        raise PlanSchemaError(f"bad schema: {plan['schema']!r}")
    if plan["decision"] not in DECISIONS:
        raise PlanSchemaError(f"bad decision: {plan['decision']!r}")
    if plan["mode"] not in MODES:
        raise PlanSchemaError(f"bad mode: {plan['mode']!r}")
    entry = plan.get("entry")
    if not isinstance(entry, str) or not entry:
        raise PlanSchemaError("bad entry")


def _validate_plan_run_pool(plan: dict) -> None:
    run = plan["run"]
    if not isinstance(run, dict):
        raise PlanSchemaError("run must be a dict")
    pool = run.get("pool")
    if not isinstance(pool, dict):
        raise PlanSchemaError("run.pool must be a dict")
    for name in ("max_workers", "ceiling"):
        value = pool.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"run.pool.{name} must be int >= 0")
    if plan["decision"] == "run" and pool["max_workers"] < 1:
        raise PlanSchemaError("decision=run requires max_workers >= 1")
    if plan["decision"] == "fail" and pool["max_workers"] != 0:
        raise PlanSchemaError("decision=fail requires max_workers == 0")


def _validate_plan_run_shards(plan: dict) -> None:
    run = plan["run"]
    shards = run.get("shards")
    if shards is not None:
        if not isinstance(shards, dict):
            raise PlanSchemaError("run.shards must be dict or null")
        for key, value in shards.items():
            if not isinstance(key, str) or not isinstance(value, int) \
                    or isinstance(value, bool) or value < 0:
                raise PlanSchemaError("run.shards values must be int >= 0")
    engine_slots = run.get("engine_slots")
    if not isinstance(engine_slots, int) or isinstance(engine_slots, bool) \
            or engine_slots < 0:
        raise PlanSchemaError("run.engine_slots must be int >= 0")
    process = run.get("process")
    if not isinstance(process, dict) or \
            not isinstance(process.get("oom_score_adj"), int):
        raise PlanSchemaError("run.process.oom_score_adj must be int")


def _validate_plan_effective(plan: dict) -> None:
    eff = plan["effective"]
    if not isinstance(eff, dict):
        raise PlanSchemaError("effective must be a dict")
    for key in ("now", "granted", "requested"):
        value = eff.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"effective.{key} must be int >= 0")
    if not isinstance(eff.get("clamped"), bool):
        raise PlanSchemaError("effective.clamped must be bool")
    reason = eff.get("reason")
    if reason is not None and reason not in EFFECTIVE_REASONS:
        raise PlanSchemaError(f"bad effective.reason: {reason!r}")
    if plan["decision"] == "fail" and (
            reason not in FAIL_REASONS and reason not in BUDGET_REASONS):
        raise PlanSchemaError(
            f"fail decision requires a named reason, got {reason!r}")


def _validate_plan_limits(plan: dict) -> None:
    limits = plan["limits"]
    if not isinstance(limits, dict):
        raise PlanSchemaError("limits must be a dict")
    for key in ("wait_s", "gate_wait_s"):
        value = limits.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) \
                or value < 0:
            raise PlanSchemaError(f"limits.{key} must be number >= 0")
    if not isinstance(limits.get("wait_source"), str):
        raise PlanSchemaError("limits.wait_source must be str")
    replan = plan["replan"]
    if not isinstance(replan, dict) or \
            not isinstance(replan.get("interval_s"), int) or \
            not isinstance(replan.get("grow_dwell_s"), int):
        raise PlanSchemaError("replan must have int interval_s/grow_dwell_s")


def _validate_plan_quota(plan: dict) -> None:
    quota = plan["quota"]
    if not isinstance(quota, dict):
        raise PlanSchemaError("quota must be a dict")
    for key in ("mem_mib", "cpu_weight", "reserve_mib", "cpu_cap_weight"):
        value = quota.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise PlanSchemaError(f"quota.{key} must be int >= 0")


def _validate_plan_telemetry(plan: dict) -> None:
    telemetry = plan["telemetry"]
    if not isinstance(telemetry, dict):
        raise PlanSchemaError("telemetry must be a dict")
    for key in ("sampled_at", "ttl_s", "load1", "load5"):
        value = telemetry.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise PlanSchemaError(f"telemetry.{key} must be number")
    for key in ("mem_total_mib", "mem_available_mib", "reserve_mib",
                "cores", "cpu_cap_weight"):
        value = telemetry.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise PlanSchemaError(f"telemetry.{key} must be int")
    for key in ("cgroup_mem_max_mib", "cgroup_headroom_mib"):
        value = telemetry.get(key)
        if value is not None and not isinstance(value, int):
            raise PlanSchemaError(f"telemetry.{key} must be int or null")


def validate_plan(plan: dict) -> None:
    """校验 `gqt-perf-plan/1`；失败抛 `PlanSchemaError`。"""
    _validate_plan_header(plan)
    _validate_plan_run_pool(plan)
    _validate_plan_run_shards(plan)
    _validate_plan_effective(plan)
    _validate_plan_limits(plan)
    _validate_plan_quota(plan)
    _validate_plan_telemetry(plan)


def _validate_request_units(request: dict, entry: str, profile: dict) -> None:
    units = request.get("units")
    if not isinstance(units, dict):
        raise PlanRequestError("units must be a dict")
    total = 0
    for name, count in units.items():
        if name not in profile["units"]:
            raise PlanRequestError(f"unknown unit for {entry}: {name!r}")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise PlanRequestError(f"unit count must be int >= 0: {name}")
        total += count
    if total == 0:
        raise PlanRequestError("units must request at least 1 unit")


def validate_request(request: dict) -> dict:
    if not isinstance(request, dict):
        raise PlanRequestError("request must be a dict")
    entry = request.get("entry")
    if entry not in PROFILES:
        raise PlanRequestError(f"unknown entry: {entry!r}")
    profile = PROFILES[entry]
    _validate_request_units(request, entry, profile)
    requested_jobs = request.get("requested_jobs")
    if requested_jobs is not None and (
            not isinstance(requested_jobs, int)
            or isinstance(requested_jobs, bool) or requested_jobs < 1):
        raise PlanRequestError("requested_jobs must be int >= 1 or None")
    timeout_s = request.get("timeout_s", 600)
    if not isinstance(timeout_s, int) or isinstance(timeout_s, bool) \
            or timeout_s < 1:
        raise PlanRequestError("timeout_s must be int >= 1")
    return request


def refine_limit_reason(reason, mem_fit, cpu_fit, env_cap):
    """限制原因码判定（设计 v1 §5.3，业务无关）：串行/单元原因优先不动；
    `jobs_cap`（基准钳制）按 env/mem/cpu 三者最紧细化——env 最紧（含
    平局）保持 `jobs_cap`，CPU 维紧 → `load_budget`，内存维紧 →
    `memory_budget`。"""
    prior = ("serial_fallback", "cost_prior", "caliper_serial",
             "selection_groups", "mutation_sites")
    if reason in prior or reason != "jobs_cap":
        return reason
    if env_cap is not None and env_cap <= min(mem_fit, cpu_fit):
        return "jobs_cap"
    if cpu_fit < mem_fit:
        return "load_budget"
    return "memory_budget"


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
    # B06c U1 合法 Gherkin 多片分片画像：按 gherkin_shard 单元计价，不继承
    # gherkin_run 的 force_k1 单引擎限制；既有 PROFILES 键逐字不动。
    "gherkin_shards": {"base_mib": 1920,
                       "units": {"gherkin_shard": {"mib": 2688, "weight": 2,
                                                  "engine": 1}}},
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


def oom_score_adj_for(scheduler_mode: str = "dynamic") -> int:
    """worker `oom_score_adj` 策略解析（SEE-1811 CR1 MEDIUM-4，D-008 A /
    计划 §3.6）：env `GQT_PERF_OOM_SCORE_ADJ` 显式设置按值（0=关闭不写、
    非法值 stderr 告警回默认 500）；未设时动态模式默认 +500、
    `legacy_cpu_only` 回退缺省不改写（回退承诺不参与新机制）。"""
    default = int(POLICY["oom_score_adj"])
    raw = os.environ.get("GQT_PERF_OOM_SCORE_ADJ", "").strip()
    if raw == "":
        return 0 if scheduler_mode == "legacy_cpu_only" else default
    try:
        return int(raw)
    except ValueError:
        print(f"perf: invalid GQT_PERF_OOM_SCORE_ADJ={raw!r} — falling "
              f"back to {default}", file=sys.stderr)
        return default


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


def _plan_grant(profile, request, room_total, lanes, committed,
                arms_parallel, prior_prices):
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
    return granted, detail, arms_parallel


def _requested_total(request) -> int:
    requested_total = sum(max(0, int(c)) for c in request["units"].values())
    if request.get("requested_jobs") is not None:
        requested_total = max(requested_total, int(request["requested_jobs"]))
    return requested_total


def _plan_clamped_reason(detail, granted_total, requested_total, profile,
                         room_total, lanes):
    clamped = granted_total < requested_total
    reason = None
    if clamped:
        if detail["binds_mem"] or not detail["binds_cpu"]:
            reason = "memory_budget"
        else:
            reason = "load_budget"
        if not detail["binds_mem"] and not detail["binds_cpu"]:
            # SEE-1811 CR1 MEDIUM-2：units 恰给满（k==want）而显式
            # requested_jobs 超出——binds 皆 False，不得兜底误标内存维；
            # 按二维拟合现值定维（refine_limit_reason 单源）。
            first_unit = next(iter(profile["units"].values()))
            mem_packs = unit_fit_count(room_total, profile["base_mib"],
                                       int(first_unit["mib"]))
            cpu_packs = lanes // max(1, int(first_unit["weight"]))
            reason = refine_limit_reason("jobs_cap", mem_packs, cpu_packs,
                                         None)
    return clamped, reason


def build_plan(request, snapshot, committed):
    from . import measured_budget as mbud

    params = mbud._coerce(request.get("measured_budget_params"))
    entry = request["entry"]
    profile = _profile_of(entry)
    prior_prices = request.get("prior_prices") or None
    profile, prior_prices = mbud.apply_profile_overrides(profile, prior_prices, params)
    m_eff, a_eff = _snapshot_envelope(snapshot)
    reserve = (int(round(float(params.reserve_mib)))
               if params is not None and params.reserve_mib is not None
               else reserve_mib_for(m_eff))
    r_mem = int(committed.get("mem_mib", 0))
    u_est = min(int(committed.get("u_mib", 0)), r_mem)
    room_total = max(0, min(m_eff, a_eff + u_est) - reserve - r_mem)
    if entry == "extra_engine":
        # §SPEC-065/D-002（ADR-0034，N2 构造性保证）：补额内存已计入宿主每路预算，
        # 所有补额路径（带/不带 params）都不被预算池内存二次挤占；CPU 预算在业务
        # 预算之外另加补额预留权重（业务租约总承诺不超过业务预算 → 剩余恒够补额）。
        room_total = max(room_total, 1 << 30)
    static_w = max(1, int(next(iter(profile["units"].values()))["weight"]))
    lanes = (mbud.cpu_total_weight_budget(params, committed) if params is not None
             else _cpu_allowed_weight(snapshot, committed, static_w))
    if entry == "extra_engine":
        # 补额专用预算上限 = max(业务预算基线, 当前已承诺权重) + 补额预留权重：
        # 剩余可用权重恒 ≥ extra_reserve_w ≥ 补额单份权重（force_k1 恰 1 份），构造性
        # 保证任何路径/轮次下补额可授予；仅多放 1 个短租约引擎，秒级释放。
        r_cpu_committed = int(committed.get("cpu_weight", 0))
        w_extra = max(1, int(math.ceil(float(params.per_lane_cpu_cores)))) if (
            params is not None and params.per_lane_cpu_cores) else static_w
        extra_reserve_w = max(2, 2 * w_extra)
        lanes = max(int(lanes), r_cpu_committed) + extra_reserve_w
    arms_parallel = bool(request.get("arms_parallel", False))
    granted, detail, arms_parallel = _plan_grant(
        profile, request, room_total, lanes, committed,
        arms_parallel, prior_prices)
    quota = _quota_for(profile, granted, arms_parallel, prior_prices)
    quota["mem"] = max(quota["mem"] + profile["base_mib"],
                       profile["base_mib"])
    granted_total = sum(granted.values())
    requested_total = _requested_total(request)
    clamped, reason = _plan_clamped_reason(
        detail, granted_total, requested_total, profile, room_total, lanes)
    # 高 1 返修：池容量按目标宽度（拟合 units 之和，已按预算封顶），
    # 不被原始 requested_jobs 撑大；原始请求只进 effective.requested 披露。
    pool_capacity = max(1, granted_total)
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
                "arms_parallel": bool(arms_parallel),
                "engine_slots": engine_slots,
                "process": {"oom_score_adj": oom_score_adj_for(
                    str(request.get("_mode") or "dynamic"))}},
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
    plan["run"]["arms_parallel"] = False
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


def entry_cap_fits(snapshot, entry):
    """(mem_fit, cpu_fit)：入口首单位档的二维可批包数（纯快照、零账本
    preview 口径；cpu_fit 含 §SPEC-018 25% CPU 余量与外部负载折减，
    保底 1 路）。§SPEC-008 动态封顶单源经 perf 公开再导出消费。"""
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


def plan_job_width(jobs, base_cap):
    """统一生效目标宽度（§SPEC-008 单源，设计 v1 §5.1 plan_width）：
    `base_cap = min(D, env_cap)` 由调用方合成（jobs_cap 口径）；
    `--jobs 1` 恒 1；`j<=0`（非 CLI 直调）→ 1（内部下限统一为 1）；
    base 0 → 1（实跑排队拿 ≥1 额度）；默认/显式均不超 base_cap。"""
    d = max(0, int(base_cap))
    if jobs == 1:
        return 1
    if jobs is not None and int(jobs) <= 0:
        return 1
    if d == 0:
        return 1
    if jobs is None:
        return d
    return max(1, min(int(jobs), d))


def slot_capacity_decision(raw_env: str = "",
                           cores: "int | None" = None) -> int:
    """引擎槽容量/默认宽度决策（§4.6 迁移：原 engine.slot_capacity 公式
    单源迁入，SEE-1803 第 3 轮）：显式 env 值优先（非法/非正回缺省），
    缺省 max(2, cores//2)。engine.slot_capacity 薄委托与
    gutrun._default_jobs 的同源落点。"""
    default = max(2, (int(cores) if cores else 2) // 2)
    raw = str(raw_env or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default


def gate_wait_decision(timeout_s: int, raw_env: str = "") -> "tuple[int, str]":
    """等槽等待上限决策（§4.6 迁移：原 engine.resolve_gate_wait_s 单源
    迁入）：显式 env 值优先（非法忽略），否则 max(60, 4×timeout_s)。"""
    raw = str(raw_env or "").strip()
    if raw:
        try:
            return max(1, int(raw)), \
                f"explicit env GQT_GATE_WAIT_TIMEOUT_S={raw}"
        except ValueError:
            pass
    floor_s = int(POLICY["gate_wait_floor_s"])
    scale = int(POLICY["gate_wait_scale"])
    return max(floor_s, scale * int(timeout_s)), \
        f"derived: max({floor_s}, {scale}×timeout_s={int(timeout_s)})"
