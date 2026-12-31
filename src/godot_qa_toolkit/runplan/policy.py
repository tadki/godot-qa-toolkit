"""runplan 纯跑法决策：plan_run 核心（不拉引擎、不写文件、不持租约）。

决策顺序（§6.3 严格 6 阶段 DAG 与 Owner 三因素「①适合当前情况 → ②限制内尽量快 → ③性能预算」）：
第 0 步输入归一与 I-01～I-16 硬约束/参数/适配器守卫 → 第 1 步数据需求定钩子与宿主 →
第 2 步通道可行性过滤定通道 → 第 3 步批大小与批数（显式二选一/硬约束 isolation）→
第 4 步并行路数与 ``perf`` 动态预算封顶（硬约束 > 显式参数 > env 默认/收紧 cap > 自动默认）→
第 5 步生成 ``ExecutionPlan``（含每腿超时受续新剩余预算钳制与腿级路径占位绑定）。
"""

from __future__ import annotations

from dataclasses import asdict, replace
import math
import os
import time

from godot_qa_toolkit.gutexec.parse import GUT_SCRIPT_RES_PATH
from godot_qa_toolkit.gutexec.resident import HOST_SCRIPT_NAME
from godot_qa_toolkit.runplan import budget as _budget
from godot_qa_toolkit.runplan.guards import (
    check_adapters, check_invariants, check_option_values,
)
from godot_qa_toolkit.runplan.model import (
    ExecutionPlan, GHERKIN_KINDS, MUTATION_KINDS, PROBE_KINDS, PlannedLeg,
    RunKind, RunOptions, RunPlanError, RunSpec,
)

SMALL_BATCH_MAX = 4
RESIDENT_ENTRY = f"res://{HOST_SCRIPT_NAME}"

_COOL_ISOLATIONS = frozenset({"per_batch_user", "per_unit_user", "fresh", "hardlink_cow"})


def auto_num_batches(unit_count: int, cap: int) -> int:
    """自动批数：小批 ``N<=4`` 合为 1 批（不退化成一进程一脚本），大批 ``min(N, cap)``。

    物理依据：GUT 进程启动税固定，把 2～4 个脚本拆成 2～4 个单脚本进程会放大进程拉起次数；
    大批则按预算允许宽度切 ``min(N, P)`` 批（裁定附件 §7.4 oracle 大批口径）。
    """
    n = int(unit_count)
    if n <= 0:
        return 0
    if n <= SMALL_BATCH_MAX:
        return 1
    return max(1, min(n, max(1, int(cap))))


def _explicit_size_slices(units: list[str], sizes) -> list[list[str]]:
    """按显式批大小列表顺序切分（用于首轮拟合样本组）；剩余未分完单元追加到
    最后一片，保证不丢单元且片数与列表长度一致（除尾部全空被省略）。"""
    out: list[list[str]] = []
    pos, n = 0, len(units)
    for raw in sizes:
        take = max(1, int(raw))
        seg = list(units[pos:pos + take])
        pos += len(seg)
        if seg:
            out.append(seg)
    if pos < n:
        rest = list(units[pos:])
        if out:
            out[-1] = list(out[-1]) + rest
        else:
            out.append(rest)
    return out


def split_balanced(units: list[str], batches: int) -> list[list[str]]:
    """把精确脚本清单均衡切成 ``batches`` 个非空连续子批。"""
    n = len(units)
    b = max(1, min(int(batches), n))
    q, r = divmod(n, b)
    out: list[list[str]] = []
    start = 0
    for i in range(b):
        size = q + (1 if i < r else 0)
        out.append(list(units[start:start + size]))
        start += size
    return out


def _env_int(env_map: dict, key: str) -> int | None:
    raw = env_map.get(key)
    if raw is None or raw == "":
        return None
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return val if val >= 1 else None


def _is_gherkin(kind) -> bool:
    return kind in GHERKIN_KINDS


_NO_TIMEOUT_SENTINEL_S = 10 ** 9


def _resolve_timeout_budget(options: RunOptions, timeout_s, renew_budget_s) -> tuple:
    no_timeout = timeout_s is None and options.timeout_s is None
    if no_timeout:
        req_timeout = _NO_TIMEOUT_SENTINEL_S
    else:
        req_timeout = (int(options.timeout_s) if options.timeout_s is not None
                       else int(timeout_s))
    explicit_budget = (options.renew_budget_s if options.renew_budget_s is not None
                       else renew_budget_s)
    if explicit_budget is not None:
        resolved = int(explicit_budget)
        source = "explicit"
    elif no_timeout:
        resolved = _NO_TIMEOUT_SENTINEL_S
        source = "none (explicit only)"
    else:
        resolved = max(60, 4 * req_timeout)
        source = "derived"
    budget_enabled = (explicit_budget is not None) or (not no_timeout)
    return no_timeout, req_timeout, resolved, budget_enabled, source


def _budget_ctx(options: RunOptions, timeout_s: int, renew_budget_s: int | None,
                clock) -> dict:
    """预算上下文：`timeout_s=None` 时不施加默认墙钟超时与总预算（显式才生效）。"""
    clk = clock if clock is not None else time.monotonic
    no_timeout, req_timeout, resolved_budget, budget_enabled, source = (
        _resolve_timeout_budget(options, timeout_s, renew_budget_s))
    if req_timeout < 1:
        raise RunPlanError("invalid_option", f"timeout_s must be >= 1, got {req_timeout}")
    t0 = float(clk())
    return {"timeout_req": req_timeout, "renew_budget_s": resolved_budget,
            "source": source, "no_timeout": no_timeout,
            "timeout_enabled": not no_timeout, "budget_enabled": budget_enabled,
            "deadline": t0 + resolved_budget, "t0": t0, "clock": clk}


def _hooks_for(request: RunSpec) -> str:
    pm = request.data_needs.probe_mode
    if pm == "attr":
        return "attr"
    if pm == "flags":
        return "flags_flusher"
    if request.data_needs.need_csv_reads and request.kind in (
            RunKind.GUT_ASSERT, RunKind.GHERKIN_ASSERT):
        return "test_mark"
    return "none"


def _pre_steps_for(request: RunSpec) -> list[str]:
    steps: list[str] = []
    if _is_gherkin(request.kind):
        steps.append("compile_suite")
    if request.data_needs.probe_mode != "none" or request.kind in PROBE_KINDS:
        steps.append("prepare_probe")
    if request.kind == RunKind.CODE_MUTATION:
        steps.append("inject_mutant")
    return steps


def _is_cool_anchor(request: RunSpec) -> bool:
    return request.leg_role in ("baseline", "parity", "canary")


def _auto_cold_reason(request: RunSpec, options: RunOptions) -> dict | None:
    if request.data_needs.probe_mode != "none" or request.kind in PROBE_KINDS:
        return {"factor": "suitability", "code": "instrumented_sink_exit_flush",
                "detail": "probe hooks and sinks drain at process exit; auto routes to cold"}
    if options.isolation == "per_unit_user":
        return {"factor": "suitability", "code": "per_unit_user_isolation",
                "detail": "per_unit_user forces fresh user:// per unit on cold channel"}
    if _is_cool_anchor(request):
        return {"factor": "suitability", "code": "cold_anchor_leg",
                "detail": f"leg_role={request.leg_role} always measured on cold channel"}
    if options.isolation in _COOL_ISOLATIONS:
        return {"factor": "suitability", "code": "cold_isolation_required",
                "detail": f"isolation={options.isolation} requires cold process env"}
    return None


def _default_mutation_scheme(request: RunSpec, opt_ch: str, options: RunOptions) -> str:
    if request.kind != RunKind.CODE_MUTATION:
        return ""
    if options.mutation_scheme:
        return str(options.mutation_scheme)
    return "worker-reset/1" if opt_ch == "worker" else "cold-shadow/1"


def _resolve_channel(request: RunSpec, options: RunOptions) -> tuple[str, str, list[dict]]:
    opt_ch = options.channel or "auto"
    exec_scheme = _default_mutation_scheme(request, opt_ch, options)
    if opt_ch != "auto":
        return ("worker_session" if opt_ch == "worker" else opt_ch), exec_scheme, []
    why = _auto_cold_reason(request, options)
    if why is not None:
        return "cold", exec_scheme, [why]
    if request.kind == RunKind.CODE_MUTATION and exec_scheme == "worker-reset/1":
        return "worker_session", exec_scheme, []
    reasons = [{"factor": "suitability", "code": "auto_cold_script_batch",
                "detail": "cold exact script batch avoids resident cross-leg state and default bail"}]
    return "cold", exec_scheme, reasons


def _resolve_channel_checked(request: RunSpec, options: RunOptions) -> tuple[str, str, list[dict]]:
    """N2：常驻会话 env 在 spawn 定死，逐腿 CSV 日志路径必须走冷通道（自动改道并披露）。"""
    channel, exec_scheme, reasons = _resolve_channel(request, options)
    if channel == "resident" and request.data_needs.need_csv_reads:
        reasons.append({"factor": "suitability", "code": "resident_csv_env_fixed",
                        "detail": "resident session env is fixed at spawn; per-leg CSV log "
                                  "paths require the cold channel"})
        channel = "cold"
    return channel, exec_scheme, reasons


def _bail_for(request: RunSpec, options: RunOptions) -> bool:
    if request.kind not in MUTATION_KINDS:
        return False
    return True if options.bail is None else bool(options.bail)


def _reps_for(request: RunSpec, options: RunOptions, reasons: list[dict]) -> int:
    if request.kind == RunKind.GHERKIN_PROBE:
        return _gherkin_reps(options)
    if options.reps not in (None, 1):
        reasons.append({"factor": "suitability", "code": "reps_fixed_1",
                        "detail": f"{request.kind.value} is single-round by contract"})
    return 1


def _gherkin_reps(options: RunOptions) -> int:
    return max(1, int(options.reps)) if options.reps is not None else 1


def _initial_parallel_request(request: RunSpec, options: RunOptions, n: int, perf_cap: int) -> int:
    if options.parallelism is not None:
        return int(options.parallelism)
    if options.num_batches is not None:
        return min(n, int(options.num_batches))
    if options.batch_size is not None:
        return max(1, math.ceil(n / int(options.batch_size)))
    if options.gherkin_num_batches is not None and _is_gherkin(request.kind):
        return min(n, int(options.gherkin_num_batches))
    return min(n, perf_cap)


def _apply_env_caps(p_req: int, options: RunOptions, env_map: dict,
                    reasons: list[dict]) -> tuple[int, bool]:
    env_cap = (options.env_cap if options.env_cap is not None
               else _env_int(env_map, "GQT_MUTATION_JOBS_CAP"))
    p_env = min(p_req, env_cap) if env_cap is not None else p_req
    env_tightened = p_env < p_req
    if env_tightened:
        reasons.append({"factor": "option", "code": "env_cap_clamped",
                        "jobs_limit_reason": "jobs_cap", "from": p_req, "to": p_env})
    slots_cap = _env_int(env_map, "GQT_GLOBAL_GODOT_SLOTS")
    p_slot = min(p_env, slots_cap) if slots_cap is not None else p_env
    if p_slot < p_env:
        reasons.append({"factor": "option", "code": "global_slots_cap",
                        "jobs_limit_reason": "jobs_cap", "from": p_env, "to": p_slot})
    return p_slot, env_tightened


def _parallelism_ceiling(request: RunSpec, options: RunOptions, env_map: dict,
                         n: int, perf_cap: int, budget_sum: dict,
                         reasons: list[dict]) -> int:
    p_req = _initial_parallel_request(request, options, n, perf_cap)
    p_slot, env_tightened = _apply_env_caps(p_req, options, env_map, reasons)
    p_perf = max(1, min(p_slot, perf_cap))
    if p_perf < p_slot:
        reasons.append({"factor": "perf", "code": "budget_clamped",
                        "jobs_limit_reason": budget_sum["jobs_limit_reason"],
                        "from": p_slot, "to": p_perf})
        budget_sum["budget_clamped"] = True
    elif env_tightened:
        # ADR-0030：env 上限最紧（请求先被 env 压低且未被更紧的 perf cap 覆盖）保持 jobs_cap。
        budget_sum["jobs_limit_reason"] = "jobs_cap"
    if options.parallelism == 1:
        reasons.append({"factor": "option", "code": "explicit_serial",
                        "detail": "parallelism=1 is always serial (ADR-0030)"})
        return 1
    return max(1, p_perf)


def _num_batches_opt(n: int, options: RunOptions, reasons: list[dict]) -> int | None:
    if options.num_batches is None:
        return None
    b = min(int(options.num_batches), n)
    if b < int(options.num_batches):
        reasons.append({"factor": "option", "code": "batches_clamped_to_units",
                        "from": int(options.num_batches), "to": b})
    return b


def _batch_size_opt(n: int, options: RunOptions, reasons: list[dict]) -> int | None:
    if options.batch_size is None:
        return None
    b = min(max(1, math.ceil(n / int(options.batch_size))), n)
    if options.parallelism == 1 and b > 1:
        reasons.append({"factor": "option", "code": "explicit_batches_serial",
                        "detail": f"{b} explicit batches run serially at parallelism=1"})
    return b


def _explicit_batch_count(request: RunSpec, options: RunOptions, n: int,
                          reasons: list[dict]) -> int | None:
    if options.isolation == "per_unit_user":
        return _per_unit_batch_count(options, n, reasons)
    for fn in (_num_batches_opt, _batch_size_opt):
        b = fn(n, options, reasons)
        if b is not None:
            return b
    if options.gherkin_num_batches is not None and _is_gherkin(request.kind):
        return min(int(options.gherkin_num_batches), n)
    return None


def _per_unit_batch_count(options: RunOptions, n: int, reasons: list[dict]) -> int:
    override = (options.batch_size not in (None, 1)
                or options.num_batches not in (None, n))
    if override:
        reasons.append({"factor": "suitability", "code": "per_unit_user_forces_batch_1",
                        "detail": "per_unit_user hard constraint forces batch_size=1"})
    return n


def _coalesce_auto_batches(n: int, p_cap_eff: int, reasons: list[dict]) -> int:
    b_auto = auto_num_batches(n, p_cap_eff)
    if b_auto == 1 and n > 1:
        reasons.append({"factor": "speed", "code": "small_batch_coalesce",
                        "detail": f"{n} scripts share one cold process to amortize engine boot"})
    return b_auto


def _auto_or_parallel_batches(request: RunSpec, options: RunOptions, env_map: dict,
                              n: int, p_cap_eff: int, reasons: list[dict]) -> int:
    if options.parallelism is not None:
        return 1 if options.parallelism == 1 else max(1, min(n, p_cap_eff))
    env_key = "GQT_MAP_GHERKIN_SHARDS" if _is_gherkin(request.kind) else "GQT_MAP_SHARD_WIDTH"
    env_w = _env_int(env_map, env_key)
    if env_w is not None:
        reasons.append({"factor": "option", "code": "env_shard_width_default",
                        "env_key": env_key, "value": env_w})
        return min(env_w, n)
    return _coalesce_auto_batches(n, p_cap_eff, reasons)


def _batch_count(request: RunSpec, options: RunOptions, env_map: dict, n: int,
                 p_cap_eff: int, reasons: list[dict]) -> int:
    b_explicit = _explicit_batch_count(request, options, n, reasons)
    if b_explicit is not None:
        return b_explicit
    return _auto_or_parallel_batches(request, options, env_map, n, p_cap_eff, reasons)


def _batch_opt_hint(options: RunOptions, n: int, is_gh: bool) -> int | None:
    if options.num_batches is not None:
        return min(n, int(options.num_batches))
    if options.batch_size is not None:
        return min(n, max(1, math.ceil(n / int(options.batch_size))))
    if options.gherkin_num_batches is not None and is_gh:
        return min(n, int(options.gherkin_num_batches))
    return None


def _req_hint(request: RunSpec, options: RunOptions, env_map: dict, n: int) -> int:
    if options.parallelism is not None:
        return min(n, max(1, int(options.parallelism)))
    b_opt = _batch_opt_hint(options, n, _is_gherkin(request.kind))
    if b_opt is not None:
        return b_opt
    env_key = "GQT_MAP_GHERKIN_SHARDS" if _is_gherkin(request.kind) else "GQT_MAP_SHARD_WIDTH"
    env_w = _env_int(env_map, env_key)
    return min(n, env_w) if env_w is not None else min(n, 32)


def _leg_base_timeout(request: RunSpec, options: RunOptions, req_timeout: int) -> int:
    if request.kind in MUTATION_KINDS and options.timeout_factor is not None:
        base_est = float((request.context or {}).get("baseline_elapsed_s", 0.0) or 0.0)
        return max(req_timeout, int(base_est * float(options.timeout_factor)) + 1)
    return req_timeout


def _one_planned_leg(request: RunSpec, idx: int, chunk: list[str], channel: str,
                     exec_scheme: str, hooks: str, width: int, bail: bool,
                     reps: int, leg_timeout: int) -> PlannedLeg:
    leg_id = f"leg-{idx:04d}"
    is_gut_face = request.kind not in GHERKIN_KINDS and request.kind != RunKind.CODE_MUTATION
    face = {"script_batch": list(chunk)} if is_gut_face else {"units": list(chunk)}
    entry_script = GUT_SCRIPT_RES_PATH if channel == "cold" else RESIDENT_ENTRY
    env_spec = ({"GQT_CSV_READ_LOG": f"planned://{leg_id}/csv.jsonl"}
                if request.data_needs.need_csv_reads else {})
    return PlannedLeg(
        leg_id=leg_id, group_id=f"wave-{idx // max(1, width)}", channel=channel,
        kind=request.kind.value, units=list(chunk), entry_script=entry_script,
        argv_face=face, hooks=hooks, env_spec=env_spec, timeout_s=leg_timeout,
        bail=bool(bail and request.kind in MUTATION_KINDS), reps=int(reps),
        pre_steps=_pre_steps_for(request), exec_scheme=exec_scheme)


def _make_legs(request: RunSpec, channel: str, exec_scheme: str, hooks: str,
               b_slices: list[list[str]], width: int, bail: bool, reps: int,
               base_timeout: int, bctx: dict) -> list[PlannedLeg]:
    now = float(bctx["clock"]())
    remaining = int(math.ceil(bctx["deadline"] - now))
    if remaining < 1:
        raise RunPlanError("renew_budget_exhausted",
                           f"renew budget {bctx['renew_budget_s']}s already exhausted before dispatch")
    leg_timeout = max(1, min(int(base_timeout), remaining))
    return [_one_planned_leg(request, i, chunk, channel, exec_scheme, hooks, width,
                             bail, reps, leg_timeout)
            for i, chunk in enumerate(b_slices)]


def _effective_isolation(options: RunOptions, channel: str) -> str:
    if options.isolation not in (None, "auto"):
        return str(options.isolation)
    return "per_batch_user" if channel == "cold" else "slot_env"


def _effective_block(request: RunSpec, channel: str, exec_scheme: str, hooks: str,
                     legs: list[PlannedLeg], width: int, reps: int,
                     eff_timeout: int, bctx: dict, options: RunOptions) -> dict:
    b0 = legs[0].bail if legs else False
    max_bs = max(len(lg.units) for lg in legs) if legs else 0
    eff = {
        "kind": request.kind.value, "channel": channel, "exec_scheme": exec_scheme,
        "parallelism": width, "num_batches": len(legs), "batch_size": max_bs,
        "bail": bool(b0), "reps": int(reps), "hooks": hooks,
        "isolation": _effective_isolation(options, channel),
        "timeout_s": int(eff_timeout), "renew_budget_s": int(bctx["renew_budget_s"]),
        "timeout_enabled": bool(bctx.get("timeout_enabled", True)),
        "renew_budget_enabled": bool(bctx.get("budget_enabled", True)),
        "no_timeout": bool(bctx.get("no_timeout", False)),
        "arms_parallel": bool(options.arms_parallel), "hooks_per_leg_max": 1,
    }
    if _is_gherkin(request.kind):
        eff["gherkin_num_batches"] = len(legs)
    return eff


def _dedup_units(request: RunSpec, reasons: list[dict]) -> list[str]:
    raw = list(request.units)
    dedup = list(dict.fromkeys(raw)) if raw else (
        ["preflight"] if request.kind == RunKind.ENGINE_PREFLIGHT else [])
    if not dedup:
        raise RunPlanError("empty_units", f"{request.kind.value} requires non-empty units")
    if len(dedup) < len(raw):
        reasons.append({"factor": "suitability", "code": "dedup_units",
                        "detail": "duplicate unit paths deduplicated before planning"})
    return dedup


def _budget_and_caps(req_norm: RunSpec, opts: RunOptions, env_map: dict, bctx: dict,
                     channel: str, n: int, perf_plan, machine_snapshot):
    entry, unit = _budget.profile_and_unit(req_norm.kind, opts)
    p_hint = _req_hint(req_norm, opts, env_map, n)
    est_bs = max(1, math.ceil(n / max(1, p_hint)))
    perf_req = _budget.make_perf_request(
        entry, unit, p_hint, bctx["timeout_req"], req_norm.project_root,
        channel, est_bs, bool(opts.arms_parallel))
    if opts.measured_params:
        perf_req["measured_budget_params"] = dict(opts.measured_params)
    perf_cap, _why, budget_sum, _model = _budget.static_budget(
        entry, unit, perf_req, perf_plan, machine_snapshot,
        measured_cap=opts.measured_perf_cap)
    return entry, perf_req, perf_cap, budget_sum


def _assemble_plan(request, options, legs, eff: dict, reasons, budget_sum,
                   perf_req, timing_shape) -> ExecutionPlan:
    return ExecutionPlan(
        kind=request.kind.value, requested=_options_summary(options),
        effective=eff, reasons=reasons, legs=legs, budget=budget_sum,
        timing_shape=timing_shape, perf_request=perf_req)


def build_plan(request: RunSpec, options: RunOptions | None = None, *,
               timeout_s: int = 600, renew_budget_s: int | None = None,
               machine_snapshot: dict | None = None,
               perf_plan: dict | None = None, adapters=None,
               env: dict | None = None, clock=None) -> ExecutionPlan:
    """纯决策入口（``plan_run`` 委托）：零引擎、零文件写入、零租约、不改调用方对象。

    ``env=None`` 时读取当前进程 ``os.environ`` 只读快照（供 env cap/分片 env 默认生效）；
    显式传 ``env`` 字典时完全按传入字典解析（测试可用 ``env={}`` 完全隔离全局环境）。
    """
    opts = options if options is not None else RunOptions()
    env_map = dict(os.environ) if env is None else dict(env)
    check_option_values(opts)
    check_invariants(request, opts, env_map)
    check_adapters(request, opts, adapters)
    bctx = _budget_ctx(opts, timeout_s, renew_budget_s, clock)
    reasons: list[dict] = []
    units = _dedup_units(request, reasons)
    req_norm = replace(request, units=tuple(units))
    n = len(units)
    channel, exec_scheme, ch_reasons = _resolve_channel_checked(req_norm, opts)
    reasons.extend(ch_reasons)
    # N2：slot_env 仅在常驻通道（真实槽工作区）兑现；冷通道一律具名拒绝不虚报。
    if opts.isolation == "slot_env" and channel != "resident":
        raise RunPlanError("unsupported_isolation",
                           "slot_env is only implemented for the resident channel "
                           "(real slot workspace); cold legs use per-leg env isolation")
    hooks = _hooks_for(req_norm)
    bail = _bail_for(req_norm, opts)
    reps = _reps_for(req_norm, opts, reasons)
    entry, perf_req, perf_cap, budget_sum = _budget_and_caps(
        req_norm, opts, env_map, bctx, channel, n, perf_plan, machine_snapshot)
    p_ceiling = _parallelism_ceiling(request, opts, env_map, n, perf_cap, budget_sum, reasons)
    b_count = _batch_count(request, opts, env_map, n, p_ceiling, reasons)
    width = max(1, min(b_count, p_ceiling))
    if channel == "resident" and width != 1:
        reasons.append({"factor": "suitability", "code": "resident_single_session_serial",
                        "detail": "resident legs share one slot-workspace session and run "
                                  "sequentially with allow_bail=False (session reopened only "
                                  "on session death or per-leg timeout budget change)"})
        width = 1
    if opts.explicit_batch_sizes:
        slices = _explicit_size_slices(units, opts.explicit_batch_sizes)
        b_count = max(1, len(slices))
        width = max(1, min(b_count, p_ceiling))
    else:
        slices = split_balanced(units, b_count)
    base_timeout = _leg_base_timeout(req_norm, opts, bctx["timeout_req"])
    legs = _make_legs(req_norm, channel, exec_scheme, hooks, slices, width, bail,
                      reps, base_timeout, bctx)
    eff_timeout = min(int(base_timeout), int(bctx["renew_budget_s"]))
    eff = _effective_block(request, channel, exec_scheme, hooks, legs,
                           width, reps, eff_timeout, bctx, opts)
    budget_sum.update({"renew_budget_source": bctx["source"],
                       "requested_parallelism": opts.parallelism})
    timing_shape = {"channel": channel, "exec_scheme": exec_scheme,
                    "parallelism": width, "batch_size": eff["batch_size"],
                    "bail": eff["bail"], "hooks": hooks}
    return _assemble_plan(request, options, legs, eff, reasons, budget_sum,
                          perf_req, timing_shape)


def _options_summary(options: RunOptions | None) -> dict:
    if options is None:
        return {}
    return asdict(options)


__all__ = ["SMALL_BATCH_MAX", "auto_num_batches", "build_plan", "split_balanced"]
