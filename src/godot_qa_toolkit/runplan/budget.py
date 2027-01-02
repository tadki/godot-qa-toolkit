"""runplan 预算换算与池扇出：唯一对接 gutexec.perf 的位置（ADR-0030）。

- 纯决策 ``plan_run`` 使用纯 ``perf.build_plan``（注入 ``machine_snapshot`` 时）或
  调用方注入的 ``perf_plan``（零账本、零租约、零采样 I/O）；
- 真跑 ``execute_run`` 在缺省路径经 ``perf.lease_scope``（内部 ``hold(resolve_entry_plan(...))``）
  持有真实预算租约，并把同一份计划交给 ``plan_run`` 算 ``P_eff``，保证「报的就是跑的」；
- 并发扇出只经 ``perf.thread_fanout``（P2 池构造单源），池宽严格取 ``plan.effective['parallelism']``。
"""

from __future__ import annotations

from contextlib import contextmanager
import math

from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.runplan.model import RunKind, RunPlanError
from godot_qa_toolkit.runplan.measured_capacity import machine_capacity, resolve_machine_inputs
from godot_qa_toolkit.runplan.batch_policy import (
    first_run_batch_sizes, first_run_sample_groups, uniform_sizes_plan)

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
                  machine_snapshot: dict | None = None,
                  measured_cap: int | None = None) -> tuple[int, str, dict, dict]:
    """纯静态预算解析：返回 ``(perf_cap, jobs_limit_reason, budget_summary, model_plan)``。

    ``perf_cap`` 经 ``perf.clamp_shards`` 计算，兼容入口画像缺键的外层窗口计划
    （不会回退成未钳原始请求宽）。续新实测预算路径显式传 ``measured_cap`` 时直接
    按实测公式容量给出（不走 `_perf_model` 的静态 weight/比例单价，§SPEC-065④）。
    """
    if measured_cap is not None and int(measured_cap) >= 1:
        cap = int(measured_cap)
        mp = (req or {}).get("measured_budget_params")
        fit_note = ""
        if mp:
            from godot_qa_toolkit.gutexec._perf_model import build_plan
            snap = machine_snapshot if machine_snapshot is not None else perf.sample_snapshot()
            m_plan = build_plan(dict(req), snap, {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0})
            fit = max(1, int((m_plan.get("effective") or {}).get("granted") or 1))
            cap = max(1, min(cap, fit))
            fit_note = f", budget-pool fit granted={fit}"
        reason = f"measured capacity formula lanes={cap} (measured_budget{fit_note})"
        summary = {"entry": entry, "unit": unit, "perf_cap": cap,
                   "jobs_limit_reason": "measured_formula",
                   "source": "measured_capacity_formula"}
        return cap, reason, summary, (perf_plan or {})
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
    """在飞并发严格等于 ``width``；有外层窗口时把窗口显式带入子线程（N2 跨线程传参）。"""
    outer_plan = perf.thread_window_plan()
    if outer_plan is None:
        return perf.thread_fanout(worker, list(legs), max(1, int(width)))

    def _with_window(leg):
        with perf.hold(outer_plan):
            return worker(leg)

    return perf.thread_fanout(_with_window, list(legs), max(1, int(width)))


__all__ = [
    "budget_session", "disclosure_for", "fanout", "make_perf_request",
    "memory_bucket_label", "profile_and_unit", "static_budget",
]


# 待 B06e 实测校准的遗留常量（非 Owner 裁决给定值）：Spec 批次表 B06e 行列出
# 「CPU：留 25% 余量、每路权重 2、取 1 分钟平均负载；内存：保留 12%、基础额
# 1920 MiB」为 B06e 待校准旧值；B06e 校准前沿用其公式形状并如实披露出处。
# 容量槽位代入实测机器负载/内存/峰值 RSS 计算。
# 续新分批启动开销占比 α（§SPEC-057② 政策值）：原 0.1（一成）为 D-014b 暂留待
# B06e 校准值。B06e 按 §SPEC-058①（比值 R=ideal/c 达一万时额外启动开销占比
# ≤1%）校准为 0.01（1%）：√(R) 批大小摊薄使额外波次 (waves−1)·c/ideal ≤
# 1/√R（在 R≥1e4 时自然 ≤1%），α=0.01 给出「预算允许额外波」的一致性上限。
_STARTUP_OVERHEAD_SHARE = 0.01


def _first_run_batch_block(n: int, width: int, u: float, c: float, cost_src: str, label: str) -> tuple | None:
    """§SPEC-068③ 首轮无实测拟合：不拿裸启动墙钟当每批启动开销切波数，安排两组
    相差 ≥2 倍、各 ≥2 批的拟合样本组（本轮内即可产出拟合样本）。

    返回标准 der 结构（额外含 ``size_groups`` 与 ``batch_sizes_plan``）；``n < 6``
    无法容纳两组各 2 批时返回 ``None``，由标准路径回退并在 fit_status_note 说明。
    """
    sizes = first_run_batch_sizes(n, width)
    groups = first_run_sample_groups(n, width)
    if not sizes or not groups:
        return None
    b_count = len(sizes)
    bs = max(sizes)
    waves = -(-b_count // max(1, width))
    ideal = u * n / max(1, width)
    s_budget = max(c, _STARTUP_OVERHEAD_SHARE * ideal)
    loss_worst = round(min(n, min(width, b_count) * bs) / n, 6)
    loss_single = round(bs / n, 6)
    note = ("first-run sample plan: two batch-size groups (ratio >=2x) with >=2 "
            "batches each sized by unit count, NOT sliced by bare-boot wall; "
            "bare_boot wall recorded for reference only, subsequent waves use this round's measured fit")
    src = (f"batches from estimated {label}_unit_s={u}, cold_start_s={c} "
           f"(provenance={cost_src}; first-run sample groups={groups}, "
           f"batch_sizes_plan={sizes}; {note})")
    der = {
        "unit_s": u, "cold_start_s": c, "cost_source": cost_src,
        "n": n, "workers": width, "ideal_work_s": round(ideal, 4),
        "startup_budget_s": round(s_budget, 4), "waves_max": max(waves, 1),
        "target_batch_size": bs, "batches": b_count, "batch_size": bs,
        "waves": waves, "startup_overhead_s": round(max(0, waves - 1) * c, 4),
        "loss_share": loss_worst, "loss_share_worst": loss_worst,
        "loss_share_single_batch": loss_single,
        "loss_share_semantics": ("loss_share = worst-case loss share min(workers, batches)*batch_size/n "
                                 "(all in-flight batches lost); loss_share_single_batch = bs/n (single batch)"),
        "min_batch_work_over_c": round((n // max(1, b_count)) * u / max(c, 1e-9), 4),
        "bound_binding": False, "policy_overhead_share": _STARTUP_OVERHEAD_SHARE,
        "policy_note": "overhead share 0.01 calibrated in B06e per §SPEC-058",
        "estimated": True,
        "estimate_sources": [f"{label}_unit_s/u from estimate ({cost_src})",
                             f"{label}_startup_s/c not used to slice first-run sample waves (plan by sample groups)"],
        "fit_status_note": note, "size_groups": [list(g) for g in groups],
        "batch_sizes_plan": sizes,
        "bare_boot_wall_used_for_batching": False,
    }
    return b_count, bs, src, der


def derive_renew_batches(n: int, width: int, unit_costs: dict | None, label: str,
                         wave_budget: bool = True) -> tuple:
    """按 §SPEC-057/058/068 推导批数与批大小（纯函数，口径见 ADR-0034）。

    - 已有实测拟合：理想工作时间 ``ideal = u*n/width``，启动预算 ``s_budget =
      max(c, α*ideal)``（α=0.01 校准政策值），额外波次启动开销 ``(waves−1)*c ≤
      s_budget``；比值 R=ideal/c≥1e4 时占比 ≤1%，R≥1e6 时最小批有效工作时间 ≥900c；
    - 首轮无实测拟合：走 ``_first_run_batch_block`` 样本组计划（不按裸启动 c 切波）；
    - 中断损失份额披露最坏情况 ``min(width, batches)*batch_size/n`` 与单批
      ``batch_size/n`` 两份；估计计划标 ``estimated=True``。
    """
    uc = unit_costs or {}
    u = _num(uc.get(f"{label}_unit_s"), 0.0)
    c = _num(uc.get(f"{label}_startup_s"), 0.0)
    cost_src = str(uc.get(f"{label}_cost_source") or "caller measured unit_costs")
    is_est = cost_src.startswith("first-run estimate") or cost_src.startswith("estimated")
    u_tag = "estimated" if is_est else "measured"
    skip_reason = str(uc.get(f"{label}_fit_skipped_reason") or "")
    fit_note = (f"fit not established ({skip_reason}); still estimated" if skip_reason
                else ("measured fit not available; estimated parameters used" if is_est
                      else "measured OLS fit in use"))
    if u <= 0:
        u = 1e-3
    c = max(c, 1e-6)
    alpha = _STARTUP_OVERHEAD_SHARE
    if n <= 0:
        return 0, 0, f"{label}: empty work", {
            "unit_s": u, "cold_start_s": c, "n": n, "workers": width,
            "ideal_work_s": 0.0, "startup_budget_s": 0.0, "waves_max": 1,
            "target_batch_size": 0, "batches": 0, "batch_size": 0, "waves": 0,
            "startup_overhead_s": 0.0, "loss_share": 0.0, "loss_share_worst": 0.0,
            "loss_share_single_batch": 0.0,
            "loss_share_semantics": "loss_share = worst case min(workers,batches)*bs/n; single = bs/n",
            "min_batch_work_over_c": 0.0, "bound_binding": False,
            "policy_overhead_share": alpha,
            "policy_note": "overhead share 0.01 calibrated in B06e per §SPEC-058",
            "estimated": is_est, "estimate_sources": [] if not is_est else [cost_src],
            "fit_status_note": fit_note, "cost_source": cost_src}
    if cost_src.startswith("first-run estimate") and wave_budget:
        first = _first_run_batch_block(n, width, u, c, cost_src, label)
        if first is not None:
            if skip_reason:
                first[3]["fit_status_note"] = (
                    first[3]["fit_status_note"] + f"; prior fit not established ({skip_reason}); still estimated")
            return first
        fit_note = "total n < 6 too small for two sample groups (>=2 batches each); still estimated"
    ideal = u * n / max(1, width)
    s_budget = max(c, alpha * ideal)
    waves_max = max(1, int(s_budget // c))
    target = max(1, int(math.ceil(math.sqrt(n * c / (u * max(1, width))))))
    by_target = int(math.ceil(n / target))
    by_budget = waves_max * max(1, width)
    ratio_r = ideal / c
    b_cap_unit = (max(1, n // max(1, math.ceil(900.0 * c / u)))
                  if ratio_r >= 1000000.0 else n)
    b_count = min(n, b_cap_unit, max(max(1, width), min(by_target, by_budget)))
    if not wave_budget:
        b_count = min(n, max(max(1, width), by_target))
    bs = -(-n // b_count)
    waves = -(-b_count // max(1, width))
    overhead_s = round(max(0, waves - 1) * c, 4)
    loss_worst = round(min(n, min(width, b_count) * bs) / n, 6)
    loss_single = round(bs / n, 6)
    src = (f"batches from {u_tag} {label}_unit_s={u}, cold_start_s={c} "
           f"(provenance={cost_src}): ideal_work_s={ideal:.3f}, "
           f"startup_budget_s={s_budget:.3f} (alpha={alpha} calibrated B06e), "
           f"waves_max={waves_max}, target_batch_size={target}, "
           f"batches={b_count}, batch_size={bs}, waves={waves}, "
           f"loss_share(worst)={loss_worst}, loss_share_single={loss_single}, "
           f"estimated={is_est}")
    der = {
        "unit_s": u, "cold_start_s": c, "cost_source": cost_src,
        "n": n, "workers": width, "ideal_work_s": round(ideal, 4),
        "startup_budget_s": round(s_budget, 4), "waves_max": waves_max,
        "target_batch_size": target, "batches": b_count, "batch_size": bs,
        "waves": waves, "startup_overhead_s": overhead_s,
        "loss_share": loss_worst, "loss_share_worst": loss_worst,
        "loss_share_single_batch": loss_single,
        "loss_share_semantics": ("loss_share/loss_share_worst = worst-case share min(workers,batches)*batch_size/n "
                                 "(all in-flight batches lost); loss_share_single_batch = batch_size/n (single batch)"),
        "min_batch_work_over_c": round((n // max(1, b_count)) * u / max(c, 1e-9), 4),
        "bound_binding": by_target > by_budget, "policy_overhead_share": alpha,
        "policy_note": "overhead share 0.01 calibrated in B06e per §SPEC-058",
        "estimated": is_est,
        "estimate_sources": ([f"{label}_unit_s={u} (source={cost_src})",
                              f"{label}_startup_s={c} (source={cost_src})"] if is_est else []),
        "fit_status_note": fit_note,
        "batch_sizes_plan": uniform_sizes_plan(n, b_count),
    }
    return b_count, bs, src, der


def _num(v, default=0.0) -> float:
    return float(default if v is None else v)


def _capacity_slots(machine: dict) -> tuple:
    """按 §SPEC-065 实测公式计算两路槽位（CPU/内存同构，不借 max(1,…) 放大）。"""
    inp = resolve_machine_inputs(machine, sample_cpu=False)
    cap = machine_capacity(cpu_input=inp["cpu"], mem_input=inp["mem"])
    src_cpu = (f"cpu_slots = floor((limit={cap['cpu']['limit_cores']} - "
               f"current_busy={cap['cpu']['current_cpu_cores']}) / per_lane={cap['cpu']['per_lane_cpu_cores']}) "
               f"= {cap['cpu_lanes']}; sources={cap['cpu']['sources']}")
    src_mem = (f"mem_slots = floor((avail={cap['mem']['avail_mib']} - reserve={cap['mem']['reserve_mib']} - "
               f"base={cap['mem']['base_mib']}) / per_lane={cap['mem']['per_lane_mem_mib']}) "
               f"= {cap['mem_lanes']}; sources={cap['mem']['sources']}")
    cap_note = (f"min(cpu_slots={cap['cpu_lanes']}, mem_slots={cap['mem_lanes']}) = {cap['capacity_slots']}"
                + (f"; zero_reason: {cap['zero_reason']}" if cap["zero_reason"] else ""))
    return (cap["cpu_lanes"], cap["mem_lanes"], src_cpu, src_mem, cap_note,
            cap["zero_reason"], inp["estimated_fields"])


def _split_arm_slots(capacity: int, n_gut: int, n_gh: int, unit_costs) -> tuple:
    """把总机器容量分配给两臂：合计严格不超过 ``capacity``（§SPEC-065③ 不放大）。

    容量够保底时保留各活跃臂保底 min(n_arm, 2)（仅在该保底不破总容量时）；容量
    为 0 时两臂均 0（由调用方处理零路原因）。
    """
    cap = max(0, int(capacity))
    if cap <= 0 or (n_gut <= 0 and n_gh <= 0):
        return 0, 0, "capacity=0 (no positive headroom) or no work — slots not amplified"
    if n_gut <= 0:
        return 0, min(n_gh, cap), "gherkin-only work, full capacity"
    if n_gh <= 0:
        return min(n_gut, cap), 0, "GUT-only work, full capacity"
    uc = unit_costs or {}
    u_g, u_h = max(1e-6, _num(uc.get("gut_unit_s"), 1.0)), max(1e-6, _num(uc.get("gh_unit_s"), 1.0))
    g_floor, h_floor = min(n_gut, 2), min(n_gh, 2)
    if g_floor + h_floor > cap:
        # 容量不够两臂保底：按比例分配 cap，保证 g + h == cap（不超额）
        g = min(cap, max(1, int(round(cap * (n_gut * u_g) / max(1e-9, n_gut * u_g + n_gh * u_h)))))
        return g, cap - g, f"capacity {cap} below anti-serial floors; split proportional to work without exceeding capacity"
    rem = cap - g_floor - h_floor
    denom = max(1e-9, n_gut * u_g + n_gh * u_h)
    extra_g = int(round(rem * (n_gut * u_g) / denom))
    gut_slots = min(n_gut, g_floor + extra_g)
    gh_slots = min(n_gh, cap - gut_slots)
    # 若 n_gh 小导致余槽未分尽，把剩余可分配容量补给 GUT（不超 n_gut）
    leftover = cap - gut_slots - gh_slots
    if leftover > 0:
        gut_slots = min(n_gut, gut_slots + leftover)
        gh_slots = min(n_gh, cap - gut_slots)
    src = (f"capacity={cap} split across both arms (floors {g_floor}/{h_floor} within capacity, "
           f"workshare gut {u_g}s vs gh {u_h}s), sum <= capacity")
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
    """按 §SPEC-065 实测机器容量与各阶段单位成本算两臂并行预算与批数（纯函数）。"""
    cpu_slots, mem_slots, src_cpu, src_mem, cap_note, zero_reason, est_fields = _capacity_slots(machine)
    est_fields = list(est_fields) + [k for k in (machine.get("estimated_fields_note") or []) if k not in est_fields]
    capacity = min(cpu_slots, mem_slots)
    gut_slots, gh_slots, split_src = _split_arm_slots(capacity, n_gut, n_gh, unit_costs)
    gut_slots, gh_slots, sources = _apply_explicit_slots(
        gut_slots, gh_slots, explicit_shard_width, explicit_gh_shards)
    sources.update({"cpu_slots": src_cpu, "mem_slots": src_mem,
                    "total_slots": f"{cap_note}; {split_src}"})
    g_b, g_bs, g_src, g_der = derive_renew_batches(n_gut, max(1, gut_slots), unit_costs, "gut")
    h_b, h_bs, h_src, h_der = derive_renew_batches(n_gh, max(1, gh_slots), unit_costs, "gh")
    if capacity == 0:
        g_b, g_bs, h_b, h_bs = 0, 0, 0, 0
    sources["gut_batches"], sources["gherkin_batches"] = g_src, h_src
    out = {
        "total_slots": capacity,
        "gut_parallelism": gut_slots, "gherkin_parallelism": gh_slots,
        "gut_batches": g_b, "gherkin_batches": h_b,
        "gut_batch_size": g_bs, "gherkin_batch_size": h_bs,
        "batch_derivation": {"gut": g_der, "gherkin": h_der},
        "capacity": {"cpu_slots": cpu_slots, "mem_slots": mem_slots,
                     "formula": cap_note, "zero_reason": zero_reason,
                     "estimated_fields": est_fields},        "sources": sources,
        "estimated_fields": est_fields + (
            ["gut_unit_s", "gut_startup_s"] if g_der.get("estimated") else [])
            + (["gh_unit_s", "gh_startup_s"] if h_der.get("estimated") else []),
        "measured_inputs": resolve_machine_inputs(machine, sample_cpu=False),
    }
    if zero_reason:
        out["zero_capacity_reason"] = zero_reason
    return out
