"""runplan 不可能/互斥/禁止组合守卫（I-01～I-16）与参数/适配器前置校验。

每个检查纯函数只读 ``(request, options, ctx)``，命中时返回原因详情字符串，
由 ``check_invariants`` 统一包装成带稳定 ``reason_code``（``I-01``…``I-16``）的
``RunPlanError``；未命中返回 ``None``。纯函数、零副作用、零业务包 import。
"""

from __future__ import annotations

from godot_qa_toolkit.runplan.model import (
    GHERKIN_KINDS, MUTATION_KINDS, PROBE_KINDS, RunKind, RunPlanError,
    VALID_CHANNELS, VALID_ISOLATIONS,
)

# ctx 预解析键：kind, probe_mode, hooks_requested, worker_channel_requested,
# cold_channel_requested, resident_channel_requested

def _wants_worker_channel(options, ctx) -> bool:
    if options.mutation_scheme == "worker-reset/1":
        return True
    return options.channel == "worker"


def _i01(request, options, ctx) -> str | None:
    if ctx["probe_mode"] in ("flags", "attr") and options.channel == "resident":
        return f"probe_mode={ctx['probe_mode']} with channel=resident (I-01: sink drains at process exit)"
    return None


def _i02(request, options, ctx) -> str | None:
    needs_sink = (ctx["probe_mode"] != "none" or request.data_needs.need_csv_reads
                  or ctx["kind"] in PROBE_KINDS)
    if options.isolation == "fresh" and needs_sink:
        return "isolation=fresh destroys XDG/user:// on exit before sink/CSV readback (I-02)"
    return None


def _clean_hook_intents(hook_intents) -> set:
    return {h for h in hook_intents if h not in ("", "none")}


def _double_hook_conflict(intents: set, explicit_mark: bool, probe_mode: str) -> bool:
    if len(intents) > 1:
        return True
    return explicit_mark and ("attr" in intents or probe_mode == "attr")


def _i03(request, options, ctx) -> str | None:
    intents = _clean_hook_intents(request.hook_intents)
    explicit_mark = ctx["context"].get("mark_current_test") is True
    if _double_hook_conflict(intents, explicit_mark, ctx["probe_mode"]):
        return f"multiple pre-run hooks requested: {sorted(intents)} (I-03: -gpre_run_script is scalar)"
    return None


def _i04(request, options, ctx) -> str | None:
    mpp = options.mutants_per_process
    if ctx["kind"] == RunKind.CODE_MUTATION and mpp is not None and mpp > 1:
        return f"mutants_per_process={mpp} on one process overwrites target .gd on disk (I-04)"
    return None


def _i05(request, options, ctx) -> str | None:
    if ctx["kind"] != RunKind.CODE_MUTATION or not ctx["worker_channel_requested"]:
        return None
    if request.autoload_target or request.gut_domain_target:
        return "target in autoload table or GUT domain cannot use worker-reset/1 (I-05)"
    if request.closure_scene_cached or request.closure_autoload:
        return "closure scene cache / autoload overlap forbids worker-reset/1 (I-05)"
    return None


def _i06(request, options, ctx) -> str | None:
    if request.leg_role in ("baseline", "parity", "canary") and ctx["worker_channel_requested"]:
        return f"leg_role={request.leg_role} is a cold authority anchor and cannot use worker channel (I-06)"
    return None


def _i07(request, options, ctx) -> str | None:
    if options.channel != "resident":
        return None
    if options.isolation not in (None, "auto", "slot_env"):
        return f"per-leg isolation={options.isolation!r} cannot apply on spawn-once resident session (I-07)"
    bad_ctx = ("per_leg_env_extra", "raw_gut_args", "custom_script", "per_leg_timeout")
    hit = [k for k in bad_ctx if ctx["context"].get(k)]
    return f"resident session cannot vary per leg: {hit} (I-07)" if hit else None


def _i08(request, options, ctx) -> str | None:
    if options.bail is True and ctx["kind"] not in MUTATION_KINDS:
        return "bail=True on non-mutation assertion leg truncates later scripts silently (I-08)"
    return None


def _i09(request, options, ctx) -> str | None:
    legacy = ctx["context"].get("use_legacy_selection_face") is True
    if legacy and len(request.units) > 1 and options.channel != "resident":
        return "explicit multi-script list via legacy Selection.scripts cold face (I-09)"
    return None


def _i10(request, options, ctx) -> str | None:
    if options.selector == "gselect" and len(request.units) > 0 and options.channel != "resident":
        return "exact script face must not use substring -gselect selector (I-10)"
    return None


def _i11(request, options, ctx) -> str | None:
    if request.recurse is False and options.channel in (None, "auto", "cold"):
        return "recurse=False with cold channel follows .gutconfig include_subdirs=true (I-11)"
    return None


def _i12(request, options, ctx) -> str | None:
    shared = ctx["context"].get("csv_log_path")
    if shared and request.data_needs.need_csv_reads and ctx["parallelism_hint"] > 1:
        return f"concurrent legs share GQT_CSV_READ_LOG={shared!r} without flock (I-12)"
    return None


def _i13(request, options, ctx) -> str | None:
    shared_xdg = ctx["context"].get("shared_xdg_home")
    if shared_xdg and ctx["probe_mode"] != "none" and ctx["parallelism_hint"] > 1:
        return f"concurrent run_uuids share xdg_home={shared_xdg!r} (I-13: reader deletes whole xdg)"
    return None


def _i14(request, options, ctx) -> str | None:
    if ctx["context"].get("expect_raw_gut_args_account") is True:
        return "raw_gut_args skips standard account parsing; use ScriptBatch primitive (I-14)"
    return None


_FORCE_K1_ENTRIES = frozenset({"gherkin_run", "gherkin_mutate", "measure_diagnose"})


def _i15(request, options, ctx) -> str | None:
    if options.perf_entry not in _FORCE_K1_ENTRIES:
        return None
    wants_parallel = (options.parallelism is not None and options.parallelism > 1)
    g_req = options.gherkin_num_batches
    wants_multi_g = (g_req is not None and g_req != 1)
    if wants_parallel or wants_multi_g:
        return f"profile {options.perf_entry} is force_k1 and forbids multi-shard engine bundle (I-15)"
    return None


def _i16(request, options, ctx) -> str | None:
    if options.isolation != "hardlink_cow":
        return None
    writes = request.mutates_workspace_inplace or ctx["kind"] in PROBE_KINDS or ctx["kind"] in MUTATION_KINDS
    if writes:
        return "in-place .gd rewrite on hardlink COW slot would write through to source tree (I-16)"
    return None


def _unsupported_isolation(request, options, ctx) -> str | None:
    # N2：runplan U1 不提供 hardlink COW 槽工作区——无论是否伴随写场景都具名拒绝
    # （写场景已先被 I-16 命中，此处兜住其余组合，绝不在 effective.isolation 虚报）。
    if options.isolation == "hardlink_cow":
        return ("hardlink_cow slot workspaces are not provided by runplan U1; use the "
                "default per-leg env isolation or inject a workspace-aware session")
    return None


_INVARIANT_CHECKS = (
    ("I-01", _i01), ("I-02", _i02), ("I-03", _i03), ("I-04", _i04),
    ("I-05", _i05), ("I-06", _i06), ("I-07", _i07), ("I-08", _i08),
    ("I-09", _i09), ("I-10", _i10), ("I-11", _i11), ("I-12", _i12),
    ("I-13", _i13), ("I-14", _i14), ("I-15", _i15), ("I-16", _i16),
    ("unsupported_isolation", _unsupported_isolation),
)


def _hint_parallelism(options, env_map) -> int:
    if options.parallelism is not None:
        return max(1, int(options.parallelism))
    raw = options.num_batches or options.gherkin_num_batches or env_map.get("GQT_MAP_SHARD_WIDTH")
    try:
        return max(1, int(raw)) if raw is not None else 2
    except (TypeError, ValueError):
        return 2


def build_guard_context(request, options, env_map) -> dict:
    opt_ch = options.channel
    return {
        "kind": request.kind,
        "probe_mode": request.data_needs.probe_mode,
        "context": request.context or {},
        "worker_channel_requested": _wants_worker_channel(options, {}),
        "parallelism_hint": _hint_parallelism(options, env_map),
        "requested_channel": opt_ch,
    }


def check_invariants(request, options, env_map) -> None:
    ctx = build_guard_context(request, options, env_map)
    for code, check in _INVARIANT_CHECKS:
        detail = check(request, options, ctx)
        if detail is not None:
            raise RunPlanError(code, detail)


def _check_positive_int(name: str, value) -> None:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        raise RunPlanError("invalid_option", f"{name} must be int >= 1, got {value!r}")


def _check_positive_fields(options) -> None:
    fields = ("parallelism", "num_batches", "batch_size", "gherkin_num_batches",
              "renew_budget_s", "timeout_s", "env_cap", "mutants_per_process")
    for field_name in fields:
        _check_positive_int(field_name, getattr(options, field_name))


def _check_enum_options(options) -> None:
    checks = (("channel", options.channel, VALID_CHANNELS),
              ("isolation", options.isolation, VALID_ISOLATIONS),
              ("selector", options.selector, frozenset({"exact", "gselect"})))
    for name, val, allowed in checks:
        if val is not None and val not in allowed:
            raise RunPlanError("invalid_option", f"unknown {name} {val!r}")


def _check_pair_and_factor(options) -> None:
    if options.num_batches is not None and options.batch_size is not None:
        raise RunPlanError("ambiguous_batching", "specify either num_batches or batch_size, not both")
    tf = options.timeout_factor
    # N7：非数值/bool 输入统一具名拒绝，不裸抛 TypeError、不蒙混为 1。
    if tf is not None and (isinstance(tf, bool) or not isinstance(tf, (int, float)) or tf <= 0):
        raise RunPlanError("invalid_option", f"timeout_factor must be a number > 0, got {tf!r}")


def check_option_values(options) -> None:
    _check_positive_fields(options)
    _check_enum_options(options)
    _check_pair_and_factor(options)


def _is_probe_need(request) -> bool:
    # N3：GHERKIN_PROBE 的探针面由 GherkinSuiteAdapter 依 kind 自理（leg.hooks
    # 恒 none，插桩经 adapter wave/pre_run_hook_res 注入），不要求 probe_sink；
    # 显式 probe_mode=attr/flags 只对非 Gherkin kind 生效。
    if request.kind in (RunKind.GUT_PROBE, RunKind.GUT_FLAGS_PROBE):
        return True
    return request.data_needs.probe_mode in ("attr", "flags") and request.kind not in GHERKIN_KINDS


def _is_gherkin_need(request) -> bool:
    kinds = (RunKind.GHERKIN_ASSERT, RunKind.GHERKIN_DIAG_TIMING, RunKind.GHERKIN_IR_MUTATION)
    return request.kind in kinds


def _is_gherkin_probe(request) -> bool:
    return request.kind == RunKind.GHERKIN_PROBE


def _is_mutation_need(request) -> bool:
    return request.kind == RunKind.CODE_MUTATION


def _is_preflight_need(request) -> bool:
    return request.kind == RunKind.ENGINE_PREFLIGHT


_ADAPTER_RULES = (
    ("missing_probe_adapter", "probe", _is_probe_need),
    ("missing_gherkin_adapter", "gherkin", _is_gherkin_need),
    ("missing_gherkin_adapter", "gherkin", _is_gherkin_probe),
    ("missing_mutation_adapter", "mutation", _is_mutation_need),
    ("missing_preflight_adapter", "preflight", _is_preflight_need),
)


def _adapter_availability(adapters) -> frozenset:
    if adapters is None:
        return frozenset()
    pairs = (("probe", adapters.probe_sink), ("gherkin", adapters.gherkin_suite),
             ("mutation", adapters.mutation_protocol), ("preflight", adapters.preflight))
    present = [k for k, obj in pairs if obj is not None]
    return frozenset(present)


def check_adapters(request, options, adapters) -> None:
    """领域数据需求所需适配器必须显式注入；普通 GUT 断言内建无需适配器。"""
    avail = _adapter_availability(adapters)
    for code, key, need_fn in _ADAPTER_RULES:
        if not need_fn(request):
            continue
        if key not in avail:
            raise RunPlanError(code, f"{request.kind.value} needs {key} adapter (fail-closed)")


__all__ = ["check_adapters", "check_invariants", "check_option_values"]
