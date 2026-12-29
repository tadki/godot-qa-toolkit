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
