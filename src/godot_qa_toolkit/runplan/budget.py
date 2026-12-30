"""runplan 预算换算与池扇出：唯一对接 gutexec.perf 的位置（ADR-0030）。

- 纯决策 ``plan_run`` 使用纯 ``perf.build_plan``（注入 ``machine_snapshot`` 时）或
  调用方注入的 ``perf_plan``（零账本、零租约、零采样 I/O）；
- 真跑 ``execute_run`` 在缺省路径经 ``perf.lease_scope``（内部 ``hold(resolve_entry_plan(...))``）
  持有真实预算租约，并把同一份计划交给 ``plan_run`` 算 ``P_eff``，保证「报的就是跑的」；
- 并发扇出只经 ``perf.thread_fanout``（P2 池构造单源），池宽严格取 ``plan.effective['parallelism']``。
"""

from __future__ import annotations

from contextlib import contextmanager

from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.runplan.model import RunKind, RunPlanError

_ZERO_COMMITTED = {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0}
_DEFAULT_SNAPSHOT = {
    "sampled_at": 0.0, "mem_total_mib": 32768, "mem_available_mib": 24576,
    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
    "load1": 0.0, "load5": 0.0, "cores": 16,
}
_GHERKIN_SHARD_KINDS = frozenset({
    RunKind.GHERKIN_ASSERT, RunKind.GHERKIN_PROBE, RunKind.GHERKIN_DIAG_TIMING,
})
_DEFAULT_PROFILES = {
    RunKind.GHERKIN_IR_MUTATION: ("gherkin_mutate", "engine"),
    RunKind.CODE_MUTATION: ("mutation", "pool_worker"),
}


def profile_and_unit(kind, options) -> tuple[str, str]:
    """按任务类型选 perf 入口画像与计价单位（显式 ``perf_entry`` 优先）。"""
    if options.perf_entry:
        return _explicit_profile(options.perf_entry)
    if kind in _GHERKIN_SHARD_KINDS:
        return "gherkin_shards", "gherkin_shard"
    if kind in _DEFAULT_PROFILES:
        return _DEFAULT_PROFILES[kind]
    return "gut_run", "shard"


def _explicit_profile(entry_name: str) -> tuple[str, str]:
    prof = perf.PROFILES.get(entry_name)
    if prof is None:
        raise RunPlanError("invalid_perf_entry", f"unknown perf profile {entry_name!r}")
    return entry_name, next(iter(prof["units"]))


def memory_bucket_label(channel: str, batch_size: int) -> str:
    if channel == "resident":
        return "resident"
    return "cold-batch-small" if batch_size <= 4 else "cold-batch-large"


def make_perf_request(entry: str, unit: str, count: int, timeout_s: int,
                      project_root: str, channel: str, batch_size: int,
                      arms_parallel: bool = False) -> dict:
    n = max(1, int(count))
    req = {
        "entry": entry, "units": {unit: n}, "requested_jobs": n,
        "timeout_s": max(1, int(timeout_s)), "project_root": project_root,
        "channel": memory_bucket_label(channel, batch_size),
    }
    if arms_parallel:
        req["arms_parallel"] = True
    return req


def _limit_reason_for(snapshot: dict, entry: str, fallback: str) -> str:
    known = ("memory_budget", "load_budget")
    if fallback in known:
        return fallback
    _mf, cpu_fit = _safe_fits(snapshot, entry)
    return "load_budget" if cpu_fit < _mf else "memory_budget"


def _safe_fits(snapshot: dict, entry: str):
    try:
        return perf.entry_cap_fits(snapshot, entry)
    except (KeyError, TypeError):
        return (1, 1)


def _static_from_plan(perf_plan: dict, unit: str, entry: str) -> tuple[int, str, dict]:
    cap = perf.clamp_shards(perf_plan, unit, 1 << 20, entry=entry)
    reason_raw = str((perf_plan.get("effective") or {}).get("reason") or "jobs_cap")
    return max(1, int(cap)), reason_raw, perf_plan


def _static_from_model(req: dict, unit: str, entry: str, snapshot: dict) -> tuple[int, str, dict]:
    model_plan = perf.build_plan(req, snapshot, dict(_ZERO_COMMITTED))
    shards = (model_plan.get("run") or {}).get("shards") or {}
    cap = int(shards.get(unit) or max(1, int(model_plan["effective"]["granted"])))
    cap = perf.clamp_shards(model_plan, unit, max(1, cap), entry=entry)
    reason_raw = str((model_plan.get("effective") or {}).get("reason") or "jobs_cap")
    return max(1, int(cap)), reason_raw, model_plan


def static_budget(entry: str, unit: str, req: dict,
                  perf_plan: dict | None = None,
                  machine_snapshot: dict | None = None) -> tuple[int, str, dict, dict]:
    """纯静态预算解析：返回 ``(perf_cap, jobs_limit_reason, budget_summary, model_plan)``。

    ``perf_cap`` 经 ``perf.clamp_shards`` 计算，兼容入口画像缺键的外层窗口计划
    （不会回退成未钳原始请求宽）。
    """
    snapshot = machine_snapshot if machine_snapshot is not None else _DEFAULT_SNAPSHOT
    src = "default_model"
    if perf_plan is not None:
        cap, reason_raw, model_plan = _static_from_plan(perf_plan, unit, entry)
        src = "injected_plan"
    else:
        cap, reason_raw, model_plan = _static_from_model(req, unit, entry, snapshot)
        if machine_snapshot is not None:
            src = "snapshot_model"
    reason = _limit_reason_for(snapshot, entry, reason_raw)
    summary = {"entry": entry, "unit": unit, "perf_cap": max(1, int(cap)),
               "jobs_limit_reason": reason, "source": src}
    return max(1, int(cap)), reason, summary, model_plan


@contextmanager
def _hold_plan_scope(plan_dict: dict, hold_factory):
    with hold_factory(plan_dict) as h:
        yield plan_dict, h


@contextmanager
def _snapshot_plan_scope(perf_req: dict, snapshot: dict, hold_factory):
    pure = perf.build_plan(perf_req, snapshot, dict(_ZERO_COMMITTED))
    with hold_factory(pure) as h:
        yield pure, h


@contextmanager
def _provider_plan_scope(perf_req: dict, adapters, hold_factory):
    pp = adapters.perf_plan_provider(perf_req["entry"], perf_req, None)
    with hold_factory(pp) as h:
        yield pp, h


def _pick_hold_factory(adapters):
    if adapters is not None and adapters.hold_factory is not None:
        return adapters.hold_factory
    return perf.hold


def _provider_fn(adapters):
    if adapters is None:
        return None
    return adapters.perf_plan_provider


@contextmanager
def budget_session(entry: str, perf_req: dict, adapters, machine_snapshot=None,
                   perf_plan=None):
    """真跑预算持有上下文：yield ``(budget_plan_for_policy, hold_or_none)``。

    缺省真跑委托 ``perf.lease_scope``（官方 ``resolve_entry_plan`` + ``hold`` 单源）。
    """
    hf = _pick_hold_factory(adapters)
    prov = _provider_fn(adapters)
    if perf_plan is not None:
        scope = _hold_plan_scope(perf_plan, hf)
    elif machine_snapshot is not None:
        scope = _snapshot_plan_scope(perf_req, machine_snapshot, hf)
    elif prov is not None:
        scope = _provider_plan_scope(perf_req, adapters, hf)
    else:
        scope = _lease_scope(perf_req)
    with scope as item:
        yield item


@contextmanager
def _lease_scope(perf_req: dict):
    with perf.lease_scope(perf_req, preview=False) as (h, _):
        yield h.disclosure()["plan"], h


def disclosure_for(h, fallback_plan: dict) -> dict:
    if h is not None and hasattr(h, "disclosure"):
        return h.disclosure()
    return {"plan": fallback_plan, "actual": {}}


def fanout(legs: list, width: int, worker):
    """在飞并发严格等于 ``width``（= ``plan.effective['parallelism']``），顺序与输入一致。"""
    return perf.thread_fanout(worker, list(legs), max(1, int(width)))


__all__ = [
    "budget_session", "disclosure_for", "fanout", "make_perf_request",
    "memory_bucket_label", "profile_and_unit", "static_budget",
]


# D-012（Owner 2026-12-29 裁决）预算常量的出处：CPU 留 25% 余量、每路引擎权重 2、
# 取 1 分钟平均负载；内存保留 12%、基础额 1920 MiB、静态单价。容量上限由实测机器
# 容量（cpu_count、load1、MemAvailable、引擎实测峰值 RSS）代入算出，不写死并发数。
_CPU_RESERVE_RATIO = 0.25
_CPU_WEIGHT_PER_ENGINE = 2.0
_MEM_RESERVE_RATIO = 0.12
_MEM_BASE_RESERVE_MIB = 1920.0


def _best_batches(n: int, width: int, unit_costs: dict | None, label: str) -> tuple:
    """按实测并发宽与单位成本定批数：并发执行下最小墙钟波数 = ceil(n/w)，
    批数 = min(n, w)（满占全部实测槽位、启动次数最少），每批 ceil(n/批数)。
    单位成本（实测或既有轮实测）随来源一并披露用于核对单位批时长。"""
    if n <= 0:
        return 0, 0, "empty work"
    b = min(n, max(1, width))
    extra = ""
    if unit_costs and unit_costs.get(f"{label}_unit_s") is not None:
        extra = (f"; measured {label}_unit_s={unit_costs[f'{label}_unit_s']}"
                 + (f" startup_s={unit_costs.get(f'{label}_startup_s')}"
                    if unit_costs.get(f"{label}_startup_s") is not None else ""))
    return b, -(-n // b), f"min waves over measured width w={width} -> batches={b}, batch_size=ceil({n}/{b}){-(-n // b)}" + extra


def _num(v, default=0.0) -> float:
    return float(default if v is None else v)


def _capacity_slots(machine: dict) -> tuple:
    cpu_count = max(1, int(_num(machine.get("cpu_count"), 1)))
    load1 = _num(machine.get("load1"), 0.0)
    cpu_slots = max(1, int((cpu_count * (1 - _CPU_RESERVE_RATIO) - load1)
                           / _CPU_WEIGHT_PER_ENGINE))
    rss = _num(machine.get("engine_rss_mib"), 0.0)
    avail = _num(machine.get("mem_available_mib"), 0.0)
    has_mem = rss > 0 and avail > 0
    mem_slots = (max(1, int((avail * (1 - _MEM_RESERVE_RATIO)
                             - _MEM_BASE_RESERVE_MIB) / rss)) if has_mem else cpu_slots)
    cap_note = ("min(cpu_slots, mem_slots)" if has_mem
                else "cpu_slots (engine RSS/mem not measured)")
    src_cpu = f"int((cpu_count={cpu_count}*(1-0.25)-load1={load1})/2) = {cpu_slots} (D-012 formula)"
    src_mem = (f"int((avail={avail}*(1-0.12)-1920)/rss={rss}) = {mem_slots}"
               if has_mem else cap_note)
    return cpu_slots, mem_slots, src_cpu, src_mem, cap_note


def _split_arm_slots(capacity: int, n_gut: int, n_gh: int, unit_costs) -> tuple:
    if n_gut <= 0 and n_gh <= 0:
        return 0, 0, "no work"
    if n_gut <= 0:
        return 0, min(n_gh, capacity), "gherkin-only work, full capacity"
    if n_gh <= 0:
        return min(n_gut, capacity), 0, "GUT-only work, full capacity"
    uc = unit_costs or {}
    u_g, u_h = _num(uc.get("gut_unit_s"), 1.0), _num(uc.get("gh_unit_s"), 1.0)
    # 防串行请求保底：每个有活臂各保底 min(n_arm, 2) 个请求并行位（不因瞬时负载
    # 把某臂压成单分片/串行）；跨进程同时拉起总数由机器预算租约（budget_session
    # perf lease 实批）与全局引擎闸封顶。
    g_floor, h_floor = min(n_gut, 2), min(n_gh, 2)
    rem = max(0, capacity - g_floor - h_floor)
    denom = max(1e-9, n_gut * u_g + n_gh * u_h)
    extra_g = int(round(rem * (n_gut * u_g) / denom))
    gut_slots = max(g_floor, min(n_gut, g_floor + extra_g))
    gh_slots = min(n_gh, h_floor + max(0, rem - extra_g))
    src = (f"anti-serial request floor min(n,2) per active arm (floors={g_floor}/{h_floor}) + "
           f"measured workshare (gut {u_g}s vs gh {u_h}s) over remaining {rem} above floors "
           f"(machine capacity ref {capacity}); actual cross-process concurrency capped "
           f"by machine budget lease (facts parallelism) and global engine gate")
    return gut_slots, gh_slots, src


def _apply_explicit_slots(gut_slots: int, gh_slots: int, sw, gh) -> tuple:
    sources = {}
    if sw is not None:
        gut_slots = max(1, int(sw))
        sources["gut_parallelism"] = f"explicit shard_width={gut_slots} (explicit override)"
    else:
        sources["gut_parallelism"] = f"measured capacity split -> {gut_slots}"
    if gh is not None:
        gh_slots = max(1, int(gh))
        sources["gherkin_parallelism"] = f"explicit gherkin_shards={gh_slots} (explicit override)"
    else:
        sources["gherkin_parallelism"] = f"measured capacity split -> {gh_slots}"
    return gut_slots, gh_slots, sources


def optimal_renew_plan(*, machine: dict, unit_costs: dict | None,
                       n_gut: int, n_gh: int,
                       explicit_shard_width=None, explicit_gh_shards=None) -> dict:
    """按实测机器容量与各阶段单位成本算两臂并行预算与批数（纯函数）。

    - CPU 槽位 = int((cpu_count*(1−0.25) − load1)/2)（D-012，实测 cpu_count/load1）；
    - 内存槽位 = int((MemAvailable*(1−0.12) − 1920) / 实测引擎 RSS MiB)（D-012）；
    - 两槽位取小得机器容量；两臂都有活时按工作量比切分同一槽位总额（**两臂并
      行**且合计不超机器预算），单臂有活时独占可用预算；
    - 显式 `shard_width`/`gherkin_shards` 参数或环境变量覆盖自动值（来源如实写）。
    """
    cpu_slots, mem_slots, src_cpu, src_mem, cap_note = _capacity_slots(machine)
    capacity = max(1, min(cpu_slots, mem_slots))
    gut_slots, gh_slots, split_src = _split_arm_slots(capacity, n_gut, n_gh, unit_costs)
    gut_slots, gh_slots, sources = _apply_explicit_slots(
        gut_slots, gh_slots, explicit_shard_width, explicit_gh_shards)
    sources.update({"cpu_slots": src_cpu, "mem_slots": src_mem,
                    "total_slots": f"{cap_note} -> capacity={capacity}; {split_src}"})
    g_b, g_bs, g_src = _best_batches(n_gut, gut_slots or 1, unit_costs, "gut")
    h_b, h_bs, h_src = _best_batches(n_gh, gh_slots or 1, unit_costs, "gh")
    sources["gut_batches"], sources["gherkin_batches"] = g_src, h_src
    return {
        "total_slots": capacity,
        "gut_parallelism": gut_slots, "gherkin_parallelism": gh_slots,
        "gut_batches": g_b, "gherkin_batches": h_b,
        "gut_batch_size": g_bs, "gherkin_batch_size": h_bs,
        "capacity": {"cpu_slots": cpu_slots, "mem_slots": mem_slots,
                     "formula": cap_note},
        "sources": sources,
    }
