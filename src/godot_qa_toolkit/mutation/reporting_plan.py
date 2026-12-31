"""SEE-1831② 零行为拆分：执行计划与计划元数据披露——dry-run/各短路面、execution_plan 形态、plan 分区/id/原因/元数据与 `validate_plan`（consts _PLAN_* / _MAP_RENEW_COST / _PROOF_COST 随迁）。自 reporting.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.mutation.ops import Mutant  # noqa: F401 — 类型注解引用（字符串注解，不运行求值）

def _dry_run_result(file: str, mutants: list["Mutant"], budget: int,
                    scoped: bool | None = None,
                    total_sites: int | None = None,
                    estimate: dict | None = None) -> dict:
    """SPEC-009：清点模式——零 GUT 调用，mutant 清单即产出。

    §SPEC-1420-01：budget 截断时同步披露 total_sites（截断前全量位点数）。
    §SPEC-1420-18：estimate = 差分计数预估（retry_estimate/executed_estimate/
    diff_available）。
    """
    kinds: dict[str, int] = {}
    for m in mutants[:budget]:
        kinds[m.kind] = kinds.get(m.kind, 0) + 1
    summary = {"file": file, "mutants": len(mutants[:budget]),
               "dry_run": True, "kinds": kinds, "scoped": bool(scoped)}
    if total_sites is not None and total_sites > budget:
        summary["total_sites"] = total_sites
    if estimate:
        summary.update(estimate)
    # SEE-1610 §SPEC-PLAN Phase 0：dry-run 同构计划（零 GUT/零续新已由
    # 本路径构造保证；budget 参数不在 summary，经 extra 进组）。
    summary["execution_plan"] = _execution_plan(summary, extra={"budget":
                                                                budget})
    return {
        "tool": "mutation",
        "ok": True,
        "summary": summary,
        "failures": [],
    }


def _execution_plan(summary: dict, extra: "dict | None" = None) -> dict:
    """SEE-1610 §SPEC-PLAN Phase 0：只读执行计划聚合。

    把报告内**已算出**的值按 selection/route/budget/diff/preconditions
    五组重排为 Agent 可读计划——纯读 dict 键过滤（键按固定序收集，缺席
    不造），零副作用、零 GUT/import/map 触达（V1）；同输入同 JSON（V3）。
    extra：调用面想在 plan 里可见但未进 summary 的参数（如 dry-run 的
    budget）。"""
    src = dict(summary)
    if extra:
        src.update(extra)
    return {group: {k: src[k] for k in keys if k in src}
            for group, keys in _PLAN_GROUPS.items()}


def _plan_partitions(plan: dict) -> "tuple[dict, list[str]]":
    """五组计划 → (三分区视图, 未分类字段名单)（纯读重排）。"""
    out: dict[str, dict] = {"derived": {}, "observed": {}, "runtime": {}}
    unclassified: list[str] = []
    for group, fields in plan.items():
        for k, v in fields.items():
            part = _PLAN_FIELD_PARTITION.get(k)
            if part is not None:
                out[part].setdefault(group, {})[k] = v
            else:
                unclassified.append(f"{group}.{k}")
    return out, unclassified


def _plan_id(derived_view: dict) -> str:
    """plan_id：仅 hash derived 分区（observed/runtime 不参与）。"""
    import hashlib
    import json as _json
    payload = _json.dumps(derived_view, sort_keys=True,
                          ensure_ascii=False, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _map_state_block(map_state: "dict | None",
                     import_proof_present: "bool | None") -> dict:
    """缺/旧 map 与证明缺失 → would_renew + 具名缺失 + 成本（只读披露）。

    SEE-1615 §SPEC-MAPSTATE-A：present/fresh 原始探测值直出（来自
    map_preview_state 同源只读结果；None = 未探测/不可判定）——消费方
    无需解码 missing/reason；既有四键语义零变化。"""
    missing: list[str] = []
    costs: list[str] = []
    would_renew = None
    if map_state is not None:
        would_renew = (not map_state.get("present")) \
            or (map_state.get("fresh") is False)
        if not map_state.get("present"):
            missing.append("attribution_map")
        elif map_state.get("fresh") is False:
            missing.append("attribution_map_freshness")
        if would_renew:
            costs.append(_MAP_RENEW_COST)
    if import_proof_present is False:
        missing.append("prewarm_proof")
        costs.append(_PROOF_COST)
    return {"present": (map_state or {}).get("present"),
            "fresh": (map_state or {}).get("fresh"),
            "would_renew": would_renew, "missing": missing, "cost": costs,
            "reason": (map_state or {}).get("reason")}


def _plan_reasons(plan: dict, src: dict) -> list:
    """理由回答：route 披露优先，选面披露补充（都缺席则空列表）。"""
    route = plan.get("route") or {}
    reasons: list = list((route.get("worker_channel") or {})
                         .get("route_reasons") or [])
    sel = src.get("test_selection") or src.get("selection_disclosure") or {}
    if sel.get("reason"):
        reasons.append(sel["reason"])
    return reasons


def _plan_meta(plan: dict, src: dict, extra: "dict | None" = None,
               map_state: "dict | None" = None,
               import_proof_present: "bool | None" = None,
               static_preconditions: "dict | None" = None,
               expensive_operations: "list | None" = None) -> dict:
    """SEE-1606 §SPEC-P2：dry-run 计划预览元数据（只增键不改既有键）。

    - partitions：字段按 derived/observed/runtime 分区；
    - plan_id：仅 hash derived（同 derived 输入逐字节稳定，observed 变化
      不动 id）；
    - map_state：缺/旧 map 仅 would_renew+具名缺失+成本披露（探测只读，
      零续新）；
    - static_preconditions：独立只读静态前置块（import cache / gut_cmdln /
      godot binary，各带 ok 与证据来源；None = 未探测不造键）；
    - answers：通道/理由/失败路径/复用面四类机器问题；
    - assumptions：计划假设与 handler（handler=None 供 validate_plan
      lint——不作运行门）。"""
    partitions, unclassified = _plan_partitions(plan)
    if extra:
        for k, v in extra.items():
            part = _PLAN_FIELD_PARTITION.get(k)
            if part is not None:
                partitions[part].setdefault("budget", {})[k] = v
            else:
                unclassified.append(f"budget.{k}")
    block = _map_state_block(map_state, import_proof_present)
    route = plan.get("route") or {}
    out = {
        "plan_id": _plan_id(partitions["derived"]),
        "partitions": partitions,
        "unclassified_fields": sorted(set(unclassified)),
        "map_state": block,
    }
    # SEE-1615 §SPEC-DERIVED-A：未探测（None）→ 键缺席不造
    if static_preconditions is not None:
        out["static_preconditions"] = static_preconditions
    if expensive_operations is not None:
        out["expensive_operations"] = expensive_operations
    out.update({
        "answers": {
            "channel": route.get("exec_scheme"),
            "reasons": _plan_reasons(plan, src),
            "failure_paths": list(_PLAN_FAILURE_PATHS),
            "reuse_surface": dict(plan.get("diff") or {}),
        },
        "assumptions": [
            {"name": "route_stable", "handler": "route_drift_gate"},
            {"name": "selection_usable",
             "handler": None if block["would_renew"]
             else "selection_disclosure"},
        ],
    })
    return out


def validate_plan(meta: dict) -> list[str]:
    """SEE-1606 §SPEC-P2：计划静态完整性 lint（仅供 Agent/测试消费）。

    无 handler assumption / 未分类字段 → 具名问题；**不作运行门**——
    运行路径不调用本函数，lint 失败不改变任何结果契约。"""
    problems: list[str] = []
    for a in meta.get("assumptions") or []:
        if not a.get("handler"):
            problems.append(f"assumption_without_handler:{a.get('name')}")
    for f in meta.get("unclassified_fields") or []:
        problems.append(f"unclassified_field:{f}")
    return problems


# SEE-1606 §SPEC-DERIVED-A：组键表提为模块常量——三静态输入（显式
# --timeout / wiring hash / 显式 --tests glob）入 derived 域所辖组。
_PLAN_GROUPS = {
    "selection": ("selection_mode", "scoped", "test_selection",
                  "lines_selection", "selection_disclosure",
                  "explicit_tests_glob"),
    "route": ("exec_scheme", "inject_scheme", "slot_mode", "freshness",
              "worker_channel", "boot_wiring_hash"),
    "budget": ("budget", "explicit_timeout_s", "jobs",
               "adaptive_timeout_s", "timing_source"),
    "diff": ("baseline_reused", "resumed", "diff_available",
             "retry_estimate", "executed_estimate"),
    "preconditions": ("baseline_dirty", "baseline_failures",
                      "baseline_failure_names", "baseline_skip",
                      "kill_bail", "kill_bail_face", "kill_bail_scripts",
                      "test_filter"),
}


# SEE-1606 §SPEC-P2：字段分区——derived 仅由静态输入决定（plan_id 唯一
# 来源）；observed = 映射/环境实测事实；runtime = 执行期状态。五组内每个
# 已知字段都必须在此分类（validate_plan 对未分类字段 lint）。
_PLAN_FIELD_PARTITION = {
    # derived
    "selection_mode": "derived", "scoped": "derived",
    "lines_selection": "derived", "exec_scheme": "derived",
    "inject_scheme": "derived", "budget": "derived",
    "kill_bail": "derived", "kill_bail_face": "derived",
    "test_filter": "derived",
    # derived（§SPEC-DERIVED-A 三静态输入 + §SPEC-PLANFIELD-A jobs）
    "explicit_timeout_s": "derived", "boot_wiring_hash": "derived",
    "jobs": "derived",
    "explicit_tests_glob": "derived",
    # observed
    "test_selection": "observed", "selection_disclosure": "observed",
    "baseline_reused": "observed", "resumed": "observed",
    "diff_available": "observed", "retry_estimate": "observed",
    "executed_estimate": "observed", "baseline_dirty": "observed",
    "baseline_failures": "observed", "baseline_failure_names": "observed",
    "baseline_skip": "observed",
    # runtime
    "slot_mode": "runtime", "freshness": "runtime",
    "worker_channel": "runtime", "adaptive_timeout_s": "runtime",
    "timing_source": "runtime", "kill_bail_scripts": "runtime",
}


_MAP_RENEW_COST = "auto map-update (full-chain GUT renewal)"


_PROOF_COST = "godot --headless --import (single warm-up)"


_PLAN_FAILURE_PATHS = (
    "route_drift", "selection_map_unusable", "no_mapped_tests",
    "zero_ref_short_circuit", "baseline_timeout", "baseline_launch_failed",
    "baseline_skip_unsupported_face", "slot_provision_failed",
    "no_mutation_sites")
