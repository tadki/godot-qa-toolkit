"""SEE-1807 B05b：§SPEC-010 选测真图回放核心（纯读账本比对，与 CLI 包装分离便于单测）。

比对语义（可执行脚本 / feature 集合层面，绝不把 `::test` 方法 identity 直接与脚本路径比）：
- GUT 方法记录（`lane="test"`）：可执行项 = 记录 `script`（`res://...gd`），缺 `script` 字段时取
  `identity` 的 `::` 前段（与 `select_tests["scripts"]` 的 GUT 项同语义）；
- GUT 脚本车道记录（`lane="script"`）：可执行项 = 记录 `script`（`res://...gd` 脚本路径）；
- Gherkin 记录（`arm="gherkin"` 或 `identity` 以 `gherkin://` 开头）：可执行项 =
  `res://<feature_path>`（与 `select_tests["scripts"]` 的 `.feature` 项同语义）。
- 某记录对生产文件 `rel` 「有覆盖」定义：`rel` 出现在 `rec["lines"]` 且该行列表非空（含过期记录，
  与 `ledger_select` 「上次覆盖」口径一致）；生产文件取 `toolchain_face.production_gd_universe`。
"""

from __future__ import annotations

import time
from pathlib import Path

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_store as ls

__all__ = [
    "CONVERSION_RULE",
    "collect_covered_items",
    "record_executable_item",
    "run_select_replay",
    "validate_isolated_project_root",
]

CONVERSION_RULE = (
    "expected executable items per production file = unique executable face of current "
    "ledger records whose non-empty lines[rel] cover rel: GUT (lane=test or lane=script) -> "
    "record script res://...gd (fallback identity segment before '::'); Gherkin "
    "(arm='gherkin' or identity startswith 'gherkin://') -> 'res://' + feature_path; "
    "compared directly against select_tests(project_root, [rel])['scripts'] (set superset); "
    "method identities are only attached for diagnostics, never compared to script paths"
)

_ISOLATED_TMP_ROOT = Path("/tmp")


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _norm(v) -> str:
    return _s(v).removeprefix("res://")


def _as_res(v) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


# ───────────────── 1. 路径守卫与覆盖换算（纯函数） ─────────────────


def _is_inside_tmp(resolved: Path) -> bool:
    return resolved.is_relative_to(_ISOLATED_TMP_ROOT) and resolved != _ISOLATED_TMP_ROOT


def validate_isolated_project_root(project_root) -> Path:
    """路径安全守卫：解析后须在 `/tmp` 内、不含 `.git` 且含 `project.godot`（非法抛 `ValueError`）。"""
    if not _s(project_root).strip():
        raise ValueError("project_root is empty")
    raw = Path(_s(project_root))
    resolved = raw.resolve()
    if not _is_inside_tmp(resolved):
        raise ValueError(
            f"project_root must resolve strictly inside /tmp (got {resolved} from {raw}); "
            "refusing non-isolated source or main checkout")
    if (resolved / ".git").exists():
        raise ValueError(f"project_root {resolved} contains .git — not an isolated export")
    if not (resolved / "project.godot").is_file():
        raise ValueError(f"project_root {resolved} has no project.godot (not a Godot project dir)")
    return resolved


def _is_gherkin_rec(r: dict) -> bool:
    return r.get("arm") == ls.ARM_GHERKIN or _s(r.get("identity")).startswith("gherkin://")


def _gherkin_item(r: dict) -> "str | None":
    fp = r.get("feature_path")
    if fp:
        return _as_res(fp)
    sc = _s(r.get("script"))
    return _as_res(sc) if sc.endswith(".feature") else None


def _gut_item(r: dict) -> "str | None":
    sc = _s(r.get("script")) or _s(r.get("identity")).partition("::")[0]
    return _as_res(sc) if sc else None


def record_executable_item(rec) -> "str | None":
    """把一条账本记录换算为 `select_tests["scripts"]` 同语义的执行项（规则见模块 docstring）。"""
    r = _d(rec)
    if _is_gherkin_rec(r):
        return _gherkin_item(r)
    return _gut_item(r)


def collect_covered_items(records, prod_universe) -> dict:
    """汇总 `{生产 rel: {可执行项: [记录 identity 排序]}}`（只统计 `lines[rel]` 非空覆盖）。"""
    prod = {_norm(r) for r in prod_universe}
    raw_map: dict = {}
    for rec in _l(records):
        _absorb_rec_lines(raw_map, _d(rec), prod)
    return {rel: {item: sorted(ids) for item, ids in sorted(items.items())}
            for rel, items in sorted(raw_map.items())}


def _absorb_rec_lines(raw_map: dict, r: dict, prod: set) -> None:
    item = record_executable_item(r)
    ident = _s(r.get("identity"))
    for k, vals in _d(r.get("lines")).items():
        rel = _norm(k)
        if _is_covered_prod_rel(rel, vals, item, prod):
            raw_map.setdefault(rel, {}).setdefault(item, set()).add(ident)


def _is_covered_prod_rel(rel: str, vals, item, prod: set) -> bool:
    return bool(item) and rel in prod and bool(_l(vals))


# ───────────────── 2. 默认实现与小型格式化 helper ─────────────────


def _default_build_fn(root, timeout_s):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.refresh_ledger(root, files=None, timeout_s=int(timeout_s), renew_budget_s=None)


def _default_selection_fn(root, files):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.select_tests(root, files)


def _shared_context_selection_fn(context):
    """B06d-2：共用一个选测只读上下文并省略全库 `expired_unfilled` 的批量
    回放选测函数（`scripts`/`sources` 与默认路径逐项一致）。上下文经可更新
    持有者复用（L6）：失效重建出的新上下文回填持有者，后续调用继续复用——
    否则一次失效之后每次调用都整建重建。"""
    from godot_qa_toolkit.attrmap import ledger_cache as lc
    from godot_qa_toolkit.attrmap import ledger_select as lsel

    holder = {"ctx": context}

    def _select(root, files):
        holder["ctx"] = lc.ensure_select_context(root, holder["ctx"])
        return lsel.select_tests_for_changes(
            root, files, context=holder["ctx"], include_expired_unfilled=False)

    return _select


def _default_freshness_fn(root):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.freshness_state(root)


def _build_brief(outcome, elapsed_s: float) -> dict:
    o = _d(outcome)
    ex = _d(o.get("executor"))
    return {
        "elapsed_s": round(elapsed_s, 3), "fresh": bool(o.get("fresh")),
        "already_fresh": bool(o.get("already_fresh")), "channel": ex.get("channel"),
        "selected_scripts_count": len(_l(o.get("selected_scripts"))),
        "instrumented_files_count": len(_l(o.get("instrumented_files"))),
    }


def _compact_freshness(fs: dict) -> dict:
    f = _d(fs)
    return {
        "present": bool(f.get("present")), "fresh": bool(f.get("fresh")),
        "would_refresh": f.get("would_refresh"), "reason": f.get("reason"),
        "mismatches_count": len(_l(f.get("mismatches"))),
        "stale_records_count": len(_l(f.get("stale_records"))),
        "missing_count": len(_l(f.get("missing"))),
    }


def _lane_counts(records) -> dict:
    out = {"records_total": len(records), "gut_test_records": 0,
           "gut_script_records": 0, "gherkin_records": 0}
    for rec in records:
        r = _d(rec)
        key = _lane_key(r)
        out[key] += 1
    return out


def _lane_key(r: dict) -> str:
    if _is_gherkin_rec(r):
        return "gherkin_records"
    return "gut_script_records" if r.get("lane") == ls.LANE_SCRIPT else "gut_test_records"


# ───────────────── 3. 阶段组装（建账、守卫、回放） ─────────────────


def _guard_report(reason: str, built: bool, ctx: dict) -> tuple:
    report = {
        "script": "see1794_select_replay", "ok": False, "built_ledger": bool(built),
        "failure_reason": reason, "conversion_rule": CONVERSION_RULE,
        "stats": ctx.get("stats") or {},
    }
    for k in ("build", "freshness", "error"):
        if k in ctx:
            report[k] = ctx[k]
    return report, 1


def _run_initial_build(root: str, timeout_s, bfn) -> tuple:
    t0 = time.monotonic()
    try:
        outcome = bfn(root, timeout_s)
    except Exception as e:  # noqa: BLE001 — 具名失败写入 JSON 报告后 rc=1，不吞不错报
        mm = getattr(e, "mismatches", None)
        info = {
            "stats": {"build_elapsed_s": round(time.monotonic() - t0, 3)},
            "error": {"type": type(e).__name__, "message": _s(e)[:4000],
                      "mismatches": _l(mm) if mm is not None else None},
        }
        return False, None, _guard_report(f"ledger_build_failed:{type(e).__name__}", False, info)
    brief = _build_brief(outcome, time.monotonic() - t0)
    return True, brief, None


def _base_stats(lane: dict, build_info) -> dict:
    lane = dict(lane)
    lane["build_elapsed_s"] = _d(build_info).get("elapsed_s", 0.0)
    return {**lane, "covered_prod_files_count": 0, "verified_files_count": 0,
            "files_passed": 0, "files_failed": 0, "expected_items_total": 0,
            "hit_items_total": 0, "missing_items_total": 0}


def _prepare_stage(root: str, build_if_missing: bool, timeout_s, bfn, ffn) -> tuple:
    """返回 `(ctx, early_result_or_None)`。"""
    heads = ls.read_heads(root)
    build_info = None
    built = False
    if heads is None:
        if not build_if_missing:
            ctx = {"stats": {}}
            return ctx, _guard_report("no_ledger_heads_and_replay_only", False, ctx)
        built, build_info, err = _run_initial_build(root, timeout_s, bfn)
        if err is not None:
            return {}, err
    ctx = {"built": built, "build_info": build_info}
    ctx["records"] = ls.current_records(root) if ls.read_heads(root) is not None else []
    ctx["stats"] = _base_stats(_lane_counts(ctx["records"]), build_info)
    ctx["freshness"] = _compact_freshness(ffn(root))
    return ctx, None


def _guard_covered_data(ctx: dict) -> tuple:
    records = ctx["records"]
    if not records:
        return None, _guard_report("empty_ledger_records", ctx["built"], ctx)
    prod_universe = set(toolchain_face.production_gd_universe(ctx["root"]))
    ctx["stats"]["production_gd_universe_count"] = len(prod_universe)
    covered = collect_covered_items(records, prod_universe)
    ctx["covered"] = covered
    ctx["stats"]["covered_prod_files_count"] = len(covered)
    ctx["stats"]["expected_items_total"] = sum(len(v) for v in covered.values())
    if not covered:
        return None, _guard_report("no_covered_production_files", ctx["built"], ctx)
    return covered, None


def _report_envelope(ok: bool, built: bool, mode: str, ctx: dict, t_start: float) -> dict:
    ctx["stats"]["total_elapsed_s"] = round(time.monotonic() - t_start, 3)
    report = {
        "script": "see1794_select_replay", "ok": bool(ok), "built_ledger": bool(built),
        "mode": mode, "conversion_rule": CONVERSION_RULE,
        "stats": ctx["stats"], "freshness": ctx["freshness"],
    }
    if ctx.get("build_info") is not None:
        report["build"] = ctx["build_info"]
    return report


def _build_only_result(ctx: dict, t_start: float) -> tuple:
    f = ctx["freshness"]
    ok = bool(f["present"] and f["fresh"])
    report = _report_envelope(ok, ctx["built"], "build_only", ctx, t_start)
    if not ok:
        report["failure_reason"] = "build_only_not_fresh"
    return report, (0 if ok else 1)


def _run_per_file_loop(root: str, covered: dict, sfn) -> tuple:
    per_file, failures = [], []
    for rel, item_map in covered.items():
        t0 = time.monotonic()
        sel = _d(sfn(root, [rel]))
        scripts = {_s(s) for s in _l(sel.get("scripts"))}
        expected = set(item_map)
        missing = sorted(expected - scripts)
        hit = len(expected & scripts)
        per_file.append({"file": rel, "expected_count": len(expected),
                         "hit_count": hit, "selected_scripts_count": len(scripts),
                         "missing_count": len(missing),
                         "elapsed_s": round(time.monotonic() - t0, 3)})
        if missing:
            failures.append({
                "file": rel, "expected_count": len(expected), "hit_count": hit,
                "missing_count": len(missing), "selected_scripts_count": len(scripts),
                "missing_items": missing,
                "missing_identities_by_item": {item: item_map[item] for item in missing},
            })
    return per_file, failures


def _accum_replay_stats(st: dict, per_file: list) -> None:
    st["verified_files_count"] = len(per_file)
    st["files_passed"] = st["files_failed"] = st["hit_items_total"] = st["missing_items_total"] = 0
    for x in per_file:
        st["files_passed"] += int(x["missing_count"] == 0)
        st["files_failed"] += int(x["missing_count"] > 0)
        st["hit_items_total"] += x["hit_count"]
        st["missing_items_total"] += x["missing_count"]


def _full_replay_ok(st: dict, failures: list) -> bool:
    checks = (not failures, st["files_failed"] == 0,
              st["verified_files_count"] == st["covered_prod_files_count"],
              st["covered_prod_files_count"] > 0)
    return all(checks)


def _full_replay_result(root: str, ctx: dict, sfn, t_start: float) -> tuple:
    st = ctx["stats"]
    per_file, failures = _run_per_file_loop(root, ctx["covered"], sfn)
    _accum_replay_stats(st, per_file)
    ok = _full_replay_ok(st, failures)
    report = _report_envelope(ok, ctx["built"], "full_replay", ctx, t_start)
    report["per_file"] = per_file
    report["failures"] = failures
    if not ok:
        report["failure_reason"] = ("files_with_missing_expected_items"
                                    if failures else "verification_incomplete")
    return report, (0 if ok else 1)


def _or_default(v, default_fn):
    return default_fn if v is None else v


def run_select_replay(project_root, *, build_if_missing=True, replay=True,
                      timeout_s=1800, build_fn=None, selection_fn=None,
                      freshness_fn=None) -> tuple:
    """执行建账（可选 P15）与选测回放，返回 `(report_dict, rc)`；普通失败落 `rc=1` 不伪造 PASS。"""
    root = _s(Path(project_root).resolve())
    t_start = time.monotonic()
    bfn = _or_default(build_fn, _default_build_fn)
    if selection_fn is None:
        # B06d-2：默认批量回放共用一个选测只读上下文并省略全库
        # expired_unfilled（scripts/sources 与默认路径逐项一致）。
        from godot_qa_toolkit.attrmap import ledger_cache as lc

        sfn = _shared_context_selection_fn(lc.build_select_context(root))
    else:
        sfn = selection_fn
    ffn = _or_default(freshness_fn, _default_freshness_fn)
    ctx, early = _prepare_stage(root, build_if_missing, timeout_s, bfn, ffn)
    if early is not None:
        return early
    ctx["root"] = root
    _, cov_err = _guard_covered_data(ctx)
    if cov_err is not None:
        return cov_err
    if not replay:
        return _build_only_result(ctx, t_start)
    return _full_replay_result(root, ctx, sfn, t_start)
