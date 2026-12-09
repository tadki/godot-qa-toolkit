"""Minimal exploratory shadow orchestration and report assembly (§SPEC-008/009/010/014).

Diagnostic-only by construction: no CI wiring, no thresholds, no average
score, no dynamic cache. The measurement layer is injected so unit/BDD tests
stay Godot-free while the real run uses the single-load map closure
(§SPEC-023). Per eligible file exactly two map queries are made: the unit
face (diagnostic block only) and the score lane = two-arm union
(§SPEC-023 D-013: coverage caliber aligned with `measure run` via
`coverage/union.py::union_file`; no same-recipe re-run, no `noise` block,
no coverage cache writes).
"""

from __future__ import annotations
from ..digest import sha256_text

import json
import time
from pathlib import Path

from .contract import build_shadow_record, classify_file_state
from .identity import file_profile, negative_disclosure

PERFORMANCE_FIELDS = ("complexity", "coverage", "risk_static", "extra_gut_rounds")

def build_performance_block(
    *,
    complexity_runs: dict,
    coverage_runs: list[dict],
    risk_static: dict,
    extra_gut_rounds: int,
) -> dict:
    baseline = complexity_runs.get("baseline_median_s") or 0.0
    head = complexity_runs.get("head_median_s") or 0.0
    ratio = (head / baseline) if baseline > 0 else 0.0
    coverage_rows = []
    for row in coverage_runs:
        base = row.get("baseline_median_s") or 0.0
        hd = row.get("head_median_s") or 0.0
        coverage_rows.append(
            {**row, "head_median_ratio": (hd / base) if base > 0 else 0.0}
        )
    return {
        "complexity": {**complexity_runs, "head_median_ratio": ratio},
        "coverage": coverage_rows,
        "risk_static": dict(risk_static),
        "extra_gut_rounds": extra_gut_rounds,
    }

def _function_stats(profile: dict, hits: set[int]) -> list[dict]:
    """Per-function probe totals/hits from the identity manifest."""
    by_function: dict[str, dict] = {}
    for row in profile["probes"]:
        fid = row["function_id"]
        if fid is None:
            continue
        bucket = by_function.setdefault(fid, {"total": 0, "covered": 0})
        bucket["total"] += 1
        if row["line"] in hits:
            bucket["covered"] += 1
    return [
        {"function_id": fid, "total": b["total"], "covered": b["covered"]}
        for fid, b in by_function.items()
    ]

def _file_state(run: dict) -> str:
    summary = run.get("summary", {})
    return classify_file_state(
        executable_probes=int(summary.get("total_lines") or 0),
        probes_fired=int(summary.get("probes_fired") or 0),
        hits=int(summary.get("covered_lines") or 0),
        gut_ok=bool(run.get("ok")),
        run_error=bool(summary.get("run_error")),
        timeout=bool(summary.get("timeout")),
        zero_tests=bool(summary.get("zero_tests")),
    )

def _records_for_file(
    profile: dict,
    hits: set[int],
    *,
    cov_source: str,
    state: str,
    per_entry: dict[str, dict] | None = None,
) -> list[dict]:
    """PR-C (§SPEC-027): when `per_entry` (fid → covered/total/state from the
    evidence bundle) is given, records consume the bundle's per-entry T/I/C
    directly; the probe-line aggregation stays as the fallback lane."""
    identities = {f["function_id"]: f for f in profile["functions"]}
    stats = {s["function_id"]: s for s in _function_stats(profile, hits)}
    records = []
    for fid, identity in identities.items():
        entry = (per_entry or {}).get(fid)
        stat = stats.get(fid)
        if entry is not None:
            covered, total = entry["covered"], entry["total"]
            record_state = entry["state"]
        elif state != "scored" or stat is None:
            covered = total = None
            record_state = state if state != "scored" else "unknown"
        else:
            covered, total = stat["covered"], stat["total"]
            record_state = "scored"
        records.append(
            build_shadow_record(
                function_id=fid,
                name=identity["name"],
                lex_path=identity["lex_path"],
                start_line=identity["start_line"],
                end_line=identity["end_line"],
                cc=identity["cc"],
                covered=covered,
                total=total,
                cov_source=cov_source,
                state=record_state,
                lambda_gap=identity.get("lambda_gap", 0),
                recipe={"cov_source": cov_source, "semantics": "statement_start_line"},
                blind_spots=[
                    "path coverage not measured",
                    "assertion effectiveness not measured",
                ],
            )
        )
    return records

def _per_entry_state(c_row: dict, i_row: dict, lambda_gap: int,
                     stale: bool) -> dict:
    """§8-4 车道链：stale → lambda_gap(cc_unmeasured) → total>0 scored →
    else unknown（无分母不臆造分数）。"""
    if stale:
        return {"covered": None, "total": None, "state": "stale"}
    covered = c_row.get("covered", 0)
    total = i_row.get("i_lines", 0)
    if lambda_gap > 0:
        # §8-4: 带分支 lambda 宿主的出分车道维持 cc_unmeasured（WP1c 前）
        return {"covered": None, "total": None, "state": "cc_unmeasured"}
    if total > 0:
        return {"covered": covered, "total": total, "state": "scored"}
    return {"covered": None, "total": None, "state": "unknown"}

def _derive_per_entry(
    bundle: dict,
    profile_functions: list[dict],
    source: str,
    registry: dict | None = None,
    probe_manifest: dict | None = None,
) -> tuple[dict[str, dict], bool]:
    """§SPEC-027 per-entry score_status derivation (§8-4 rules unchanged):
    stale = bundle target sha ≠ current source sha; cc_unmeasured = host
    lambda_gap > 0 (WP1c 前出分车道不变). Returns (per_entry, stale).

    `registry` is only the fallback function list when `profile_functions` is
    empty; the derivation reads only the bundle's C/I rows and the host
    lambda_gap — no manifest walk is needed here."""
    from ..registry.functions import build_file_registry

    current_sha = sha256_text(source)
    stale = bundle.get("target", {}).get("sha256") != current_sha
    if registry is None:
        registry = build_file_registry(source, file_label="")

    c_by_fid = {c["fid"]: c for c in bundle.get("C", [])}
    i_by_fid = {r["fid"]: r for r in bundle.get("I", [])}
    per_entry: dict[str, dict] = {}
    if not profile_functions:
        profile_functions = [
            {"function_id": e["fid"], "lambda_gap": e.get("lambda_gap", 0)}
            for e in registry.get("entries", []) if e.get("kind") == "func_def"
        ]
    for fn in profile_functions:
        fid = fn["function_id"]
        lambda_gap = fn.get("lambda_gap", 0)
        per_entry[fid] = _per_entry_state(
            c_by_fid.get(fid, {}), i_by_fid.get(fid, {}), lambda_gap, stale)
    return per_entry, stale

def _measure_measurements(label: str, source: str, measure,
                          core_tests: str, full_tests: "str | None") -> tuple:
    """§SPEC-023（D-013）两车道：core（unit 面，只出诊断）+ score（两臂
    并集出分）。同配方复跑删除（D-012 默认）。返回 (profile, core, score)。"""
    profile = file_profile(source, file_label=label)
    core = measure(label, source, core_tests, lane="core")
    score = measure(label, source, full_tests, lane="score")
    return profile, core, score

def _measure_records_lane(profile: dict, score, state: str,
                          source: str) -> list[dict]:
    """记录车道（§SPEC-027 PR-C）：bundle 在场消费 per-entry T/I/C 并派生
    score_status（stale/cc_unmeasured，见 _derive_per_entry），否则
    hits_lines 聚合回退。cov_source 如实标注两臂并集（D-013）。"""
    score_hits = set(score["summary"].get("hits_lines", ()))
    bundle = score.get("bundle")
    if bundle is not None:
        per_entry, _ = _derive_per_entry(
            bundle, profile["functions"], source
        )
        return _records_for_file(
            profile, score_hits, cov_source="two_arm_union", state=state,
            per_entry=per_entry,
        )
    return _records_for_file(
        profile, score_hits, cov_source="two_arm_union", state=state
    )

def _measure_coverage_diagnostic_block(profile: dict, label: str, core,
                                       score) -> dict:
    """§SPEC-023（Owner 2026-12-10 01:30 D 项）四组数诊断块——逐文件、
    逐函数都给：unit 面（`--core-tests` 目录）/ GUT 全量臂（`--full-tests`
    非默认时按给定目录取）/ Gherkin 臂 / 两臂并集。只有并集那组进 CRAP；
    各组都能从两臂行事实复算（行集随 score 车道 summary 的 union.arms
    披露）。默认面下恒有 unit ⊆ gut_full ⊆ union（非默认面各取各目录，
    子集关系不保证）。"""
    unit_hits = set(core["summary"].get("hits_lines", ()))
    score_summary = score.get("summary", {})
    union_meta = score_summary.get("union") or {}
    arms = {a["arm"]: set(a.get("lines") or ())
            for a in union_meta.get("arms", [])}
    gut_hits = arms.get("gut_full", set())
    gh_hits = arms.get("gherkin", set())
    union_hits = set(score_summary.get("hits_lines", ()))
    by_lane = {
        "unit": {s["function_id"]: s["covered"]
                 for s in _function_stats(profile, unit_hits)},
        "gut_full": {s["function_id"]: s["covered"]
                     for s in _function_stats(profile, gut_hits)},
        "gherkin": {s["function_id"]: s["covered"]
                    for s in _function_stats(profile, gh_hits)},
        "union": {s["function_id"]: s["covered"]
                  for s in _function_stats(profile, union_hits)},
    }
    per_function = [
        {
            "function_id": fid,
            "unit_covered": by_lane["unit"].get(fid, 0),
            "gut_full_covered": by_lane["gut_full"].get(fid, 0),
            "gherkin_covered": by_lane["gherkin"].get(fid, 0),
            "union_covered": by_lane["union"].get(fid, 0),
        }
        for fid in (f["function_id"] for f in profile["functions"])
    ]
    return {
        "file": label,
        "unit_covered_lines": len(unit_hits),
        "gut_full_covered_lines": len(gut_hits),
        "gherkin_covered_lines": len(gh_hits),
        "union_covered_lines": len(union_hits),
        "unit_wall_s": core["summary"].get("wall_s"),
        "union_wall_s": score_summary.get("wall_s"),
        "per_function": per_function,
    }

def _measure_eligible_file(
    label: str,
    source: str,
    measure,
    core_tests: str,
    full_tests: str | None,
) -> dict:
    """Run one eligible file through the §SPEC-023 two-lane recipe (unit
    diagnostic + two-arm union score) and produce its records plus every
    report block it contributes. The caller owns all report accumulators."""
    static_t0 = time.monotonic()
    profile, core, score = _measure_measurements(
        label, source, measure, core_tests, full_tests)
    static_seconds = time.monotonic() - static_t0

    state = _file_state(score)
    records = _measure_records_lane(profile, score, state, source)
    return {
        "records": records,
        "unknown": (
            {"file": label, "reason": state, "count": len(records)}
            if state != "scored"
            else None
        ),
        "coverage_diagnostic": _measure_coverage_diagnostic_block(
            profile, label, core, score),
        "file": {
            "file": label,
            "profile": profile,
            "static_seconds": static_seconds,
            "state": state,
        },
    }

def _report_ranking_blocks(ranking: list[dict]) -> tuple:
    """排序切片 + unknown 统计（score 降序为报告契约）。"""
    scored = [r for r in ranking if r["score_status"] == "scored"]
    scored.sort(key=lambda r: (r["crap_line"]["score"] or 0.0), reverse=True)
    total_records = len(ranking)
    unknown_count = sum(1 for r in ranking if r["score_status"] != "scored")
    return scored, total_records, unknown_count

def _report_ranking_block(scored: list[dict]) -> dict:
    """ranking 报告块（top 投影 + 手动命名占位 + 外推警告）。"""
    return {
        "top": [
            {
                "function_id": r["function_id"],
                "score": r["crap_line"]["score"],
                "score_status": r["score_status"],
                "cc": r["cc"],
                "coverage": r["coverage"],
            }
            for r in scored
        ],
        "manual_named": [],
        "note": "2-3 files only; never extrapolate to the whole repo",
    }

def _report_gherkin_cost() -> dict:
    """gherkin_cost 块（诊断面固定占位 + 外推警告）。SEE-1624 D-n4：JSON
    旧 acceptance 计费键改 gherkin_cost。"""
    return {
        "samples": [],
        "extrapolation_assumption": (
            "one feature compile+run sample; linear scaling is assumed, "
            "not proven — full 36-feature cost is out of scope for M2"
        ),
    }


def _report_routing(scored: list[dict], negatives: list[dict],
                    unknown_count: int) -> dict:
    """routing 三计数（tidy 覆盖≥0.8 / harti 覆盖<0.5 / 工具链缺口）。"""
    return {
        "tidy": sum(1 for r in scored if (r["coverage"] or 0.0) >= 0.8),
        "harti_safety_net": sum(
            1 for r in scored if (r["coverage"] or 0.0) < 0.5
        ),
        "tool_chain_gap": len(negatives) + unknown_count,
    }


def _report_confidence(sample_files: int, negative_files: int) -> dict:
    """confidence 块（样本量 + 外推警告）。"""
    return {
        "sample_files": sample_files,
        "caveat": "2-3 files cannot be extrapolated to the whole repository",
        "negative_files": negative_files,
    }


def _coverage_caliber_block() -> dict:
    """§SPEC-023（D-013）出分口径披露：两臂并集，判定复用 union_file。"""
    return {
        "source": "two_arm_union",
        "arms": ["gut_full", "gherkin"],
        "verdict": "coverage-union/1",
        "invalid_semantics": ("arm invalid or missing (disabled) -> no "
                              "score, named union_invalid in records"),
        "unit_face": ("diagnostic only (coverage_diagnostic block; not "
                      "scored)"),
    }

def _report_document(
    *,
    ranking: list[dict],
    unknown: list[dict],
    coverage_diagnostic: list[dict],
    negatives: list[dict],
    per_file: list[dict],
    sample_files: int,
    negative_files: int,
) -> dict:
    """Freeze the §SPEC-010 report document (key order = JSON contract).

    §SPEC-023（D-013/D 项）：`noise` 块随同配方复跑一起删除；出分口径由
    `coverage_caliber` 披露，逐文件四组数诊断块为 `coverage_diagnostic`。"""
    scored, total_records, unknown_count = _report_ranking_blocks(ranking)
    return {
        "report": "shadow-report",
        "version": "shadow/2",
        "evidence_level": "exploratory",
        "diagnostic_only": True,
        "dynamic_cache": False,
        "metric": "crap_line",
        "metric_version": "crap-line/1",
        "unknown": {
            "count": unknown_count,
            "total": total_records,
            "share": (unknown_count / total_records) if total_records else 0.0,
            "reasons": unknown,
        },
        "ranking": _report_ranking_block(scored),
        "coverage_caliber": _coverage_caliber_block(),
        "coverage_diagnostic": coverage_diagnostic,
        "gherkin_cost": _report_gherkin_cost(),
        "routing": _report_routing(scored, negatives, unknown_count),
        "confidence": _report_confidence(sample_files, negative_files),
        "negatives": negatives,
        "files": per_file,
        "records": ranking,
    }
def _shadow_collect(eligible_sources: dict[str, str], measure,
                    core_tests: str,
                    full_tests: "str | None") -> tuple:
    """逐 eligible 文件跑 §SPEC-023 两车道配方并聚合各报告块。"""
    ranking: list[dict] = []
    unknown: list[dict] = []
    coverage_diagnostic: list[dict] = []
    per_file: list[dict] = []
    for label, source in eligible_sources.items():
        outcome = _measure_eligible_file(
            label, source, measure, core_tests, full_tests
        )
        ranking.extend(outcome["records"])
        if outcome["unknown"] is not None:
            unknown.append(outcome["unknown"])
        coverage_diagnostic.append(outcome["coverage_diagnostic"])
        per_file.append(outcome["file"])
    return ranking, unknown, coverage_diagnostic, per_file

def _shadow_negatives(negative_sources: dict[str, str]) -> list[dict]:
    """负例 → 测量缺口车道行（gap_lane/eligible/reason 披露）。
    SEE-1667 B-BUG-012：车道与原因按形态识别写明（属性 setter/纯数据/
    信号类等 GDScript 4 惯用法修前 gap_lane=null、reason=null 零静默）。
    SEE-1717 §SPEC-025（GQT-002，D-006）：每行附连坐范围——
    `affected_functions`（因此整文件没出分的函数数）与
    `lambda_host_functions`（其中的 lambda 宿主数）；无负例零键增量。"""
    negatives = []
    for label, source in negative_sources.items():
        profile = file_profile(source, file_label=label)
        lane, reason = negative_disclosure(profile, source)
        functions = profile.get("functions") or []
        hosts = {e.get("host_fid") or e.get("fid")
                 for e in (profile.get("lambda_entries") or [])}
        negatives.append(
            {
                "file": label,
                "gap_lane": lane,
                "eligible": profile["eligible"],
                "reason": reason,
                "affected_functions": len(functions),
                "lambda_host_functions": len(hosts),
            }
        )
    return negatives

def run_shadow(
    *,
    eligible_sources: dict[str, str],
    negative_sources: dict[str, str],
    measure,
    core_tests: str = "res://tests/unit/",
    full_tests: str | None = None,
) -> dict:
    """Assemble the exploratory shadow report.

    `measure(file_label, source, tests_glob, lane="core") -> dict` returns
    the coverage runner contract plus a "hits_lines" set under summary (see
    `default_measure`); the map closure also returns the two-arm union
    disclosure under "union" for lane="score". Tests inject deterministic
    fakes."""
    ranking, unknown, coverage_diagnostic, per_file = _shadow_collect(
        eligible_sources, measure, core_tests, full_tests)
    negatives = _shadow_negatives(negative_sources)
    return _report_document(
        ranking=ranking, unknown=unknown,
        coverage_diagnostic=coverage_diagnostic,
        negatives=negatives, per_file=per_file,
        sample_files=len(eligible_sources),
        negative_files=len(negative_sources))
def partition_sources(
    paths: list[Path], project_root: str | None = None
) -> tuple[dict[str, str], dict[str, str]]:
    """Split candidate files by static eligibility (§SPEC-008): eligible files
    are measured with all functions participating; the lambda / inner-class /
    var-def negatives route to their measurement-gap lanes and never consume
    a GUT round. Labels stay project-root-relative so the measurement adapter
    can resolve the real file path."""
    eligible: dict[str, str] = {}
    negatives: dict[str, str] = {}
    read_errors: list[str] = []
    root = Path(project_root).resolve() if project_root else None
    for path in paths:
        from ..source_io import read_gd_source

        source, read_error = read_gd_source(path)
        if read_error is not None:
            # §SPEC-028: unreadable files route to the read_error gap lane —
            # the scan continues for the remaining files, never crashes
            label = (
                str(path.resolve().relative_to(Path(project_root).resolve()))
                if project_root and path.resolve().is_relative_to(
                    Path(project_root).resolve())
                else path.name
            )
            negatives[label] = ""
            read_errors.append(label)
            continue
        if root is not None:
            try:
                label = str(path.resolve().relative_to(root))
            except ValueError:
                label = path.name
        else:
            label = path.name
        profile = file_profile(source, file_label=label)
        if profile["eligible"]:
            eligible[label] = source
        else:
            negatives[label] = source
    for label in read_errors:
        negatives.setdefault(label, "")
    return eligible, negatives

def _risk_static_block(report: dict) -> dict:
    """§SPEC-014 static-layer budget: per-file static seconds vs the measured
    (unit + union lanes) wall clock, read from the assembled report's own
    rows."""
    static_max = max(
        (float(f.get("static_seconds", 0.0)) for f in report["files"]), default=0.0
    )
    measured_wall = sum(
        float(entry.get("union_wall_s") or 0.0)
        for entry in report["coverage_diagnostic"]
    ) + sum(
        float(entry.get("unit_wall_s") or 0.0)
        for entry in report["coverage_diagnostic"]
    )
    return {
        "max_seconds_per_file": round(static_max, 4),
        "max_share_of_total": (
            round(static_max / (static_max + measured_wall), 4)
            if (static_max + measured_wall) > 0
            else 0.0
        ),
    }


class PerformanceInputError(ValueError):
    """`--performance-file` 内容不合法（非 JSON 对象 / 退役键）——
    fail-loud 具名拒绝，CLI 边界转统一信封（§SPEC-003）。"""


def _json_type_label(value) -> str:
    """JSON 值类型标注（错误文案用）：null 显式报 null，不写 NoneType。"""
    return "null" if value is None else type(value).__name__


def _require_number(container: dict, key: str, where: str) -> None:
    """数值消费字段的形态校验（Atlas 复核 R2）：在场且非 null 时必须是
    数字（bool 不是数）——下游按 `or 0.0` + 比较 + 除法消费。"""
    value = container.get(key)
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PerformanceInputError(
            f"performance input {where}.{key} must be a number "
            f"(got {type(value).__name__}) — null/missing is accepted "
            f"and consumed as 0.0")


def validate_performance_input(perf_in) -> None:
    """性能输入契约校验（§SPEC-003/B-BUG-011）：合法 JSON 非对象与退役键
    `acceptance_cost` 都在此具名拒绝——与同参数的非 JSON 失败同位（早于
    任何测量车道）；退役键不被静默丢弃（SEE-1624 D-n4 fail-loud 保留）。

    Atlas 复核 R2 深化（§SPEC-066/067 标准：外部 JSON 输入被下游直接
    消费的全部字段在启动前校验完）——`complexity`（对象，含两个数值
    字段）、`coverage`（对象列表，行含两个数值字段）、`gherkin_cost`
    （对象）三类被消费字段形态不符时同位具名拒绝，不再在测量车道跑完
    后裸抛 AttributeError/ValueError。字段缺失/null 由 `or 0.0` 容忍，
    照常通过。"""
    if perf_in is None:
        return
    if not isinstance(perf_in, dict):
        raise PerformanceInputError(
            "performance input must be a JSON object — pass the "
            "`performance` block of a prior `measure risk` report "
            f"(got {type(perf_in).__name__})")
    if "acceptance_cost" in perf_in:
        raise PerformanceInputError(
            "performance input key 'acceptance_cost' is retired — "
            "shadow/2 consumes 'gherkin_cost' (fail-loud: the retired key "
            "is never dropped silently)")
    # Atlas 复核 R3（值域扫描 482 例中仅有的 2 例）：容器键按「在场」判
    # 断，不得把 null 当缺席——下游 `perf_in.get(key, default)` 在键在场
    # 时返回 null 本身（default 不生效），`NoneType.get` 裸抛。产出形态
    # 里 complexity 恒为对象、coverage 恒为数组，null 按形态不符拒绝。
    if "complexity" in perf_in:
        complexity = perf_in["complexity"]
        if not isinstance(complexity, dict):
            raise PerformanceInputError(
                "performance input 'complexity' must be a JSON object "
                f"(got {_json_type_label(complexity)}) — "
                "expected the complexity block of a prior `measure risk` "
                "performance output")
        _require_number(complexity, "baseline_median_s", "complexity")
        _require_number(complexity, "head_median_s", "complexity")
    if "coverage" in perf_in:
        coverage = perf_in["coverage"]
        if not isinstance(coverage, list):
            raise PerformanceInputError(
                "performance input 'coverage' must be a JSON array of "
                f"objects (got {_json_type_label(coverage)}) — "
                "expected the per-lane coverage rows of a prior "
                "`measure risk` performance output")
        for i, row in enumerate(coverage):
            if not isinstance(row, dict):
                raise PerformanceInputError(
                    "performance input "
                    f"'coverage[{i}]' is not a JSON object "
                    f"(got {type(row).__name__})")
            _require_number(row, "baseline_median_s", f"coverage[{i}]")
            _require_number(row, "head_median_s", f"coverage[{i}]")
    gherkin_cost = perf_in.get("gherkin_cost")
    if gherkin_cost is not None and not isinstance(gherkin_cost, dict):
        raise PerformanceInputError(
            "performance input 'gherkin_cost' must be a JSON object "
            f"(got {type(gherkin_cost).__name__}) — it is merged into "
            "the report's gherkin_cost block")


def run_shadow_from_paths(
    *,
    paths: list[Path],
    project_root: str,
    core_tests: str = "res://tests/unit/",
    full_tests: str | None = None,
    measure=None,
    skip_measure: bool = False,
    performance_input: dict | None = None,
) -> dict:
    """CLI entry: partition paths, measure eligible files, assemble report."""
    validate_performance_input(performance_input)
    perf_in = performance_input or {}
    eligible, negatives = partition_sources(paths, project_root)
    # SEE-1717 GQT-017/§SPEC-023：动态面默认走单次装载闭包（图一次读入，
    # 逐文件查询 O(1)）；S-1：core_tests/full_tests 透传闭包（非默认
    # 目录按给定目录取面）。注入的 measure 供测试替身与既有契约不受影响。
    measure_fn = measure or map_scan_measure(project_root,
                                             core_tests=core_tests)

    def _skip(_label: str, _source: str, _tests: "str | None",
              lane: str = "core") -> dict:
        return {
            "ok": False,
            "summary": {
                "run_error": True,
                "error": "measurement skipped (static-only dry run)",
            },
        }

    report = run_shadow(
        eligible_sources=eligible,
        negative_sources=negatives,
        measure=_skip if skip_measure else measure_fn,
        core_tests=core_tests,
        full_tests=full_tests,
    )
    report["performance"] = build_performance_block(
        complexity_runs=perf_in.get(
            "complexity", {"baseline_median_s": 0.0, "head_median_s": 0.0}),
        coverage_runs=perf_in.get("coverage", []),
        risk_static=_risk_static_block(report),
        extra_gut_rounds=0,
    )
    if perf_in.get("gherkin_cost"):
        report["gherkin_cost"].update(perf_in["gherkin_cost"])
    return report

def _measure_once(label: str, source: str, tests_glob: "str | None",
                  project_root: str, evidence_dir, evidence_out) -> dict:
    """单次 coverage run + wall_s 入账 + bundle 快照差定位（fail-loud：
    evidence 消失/多义绝不返回无证据 measure 结果，D-WP2C-1 裁决）。"""
    from ..coverage.runner import run_coverage

    # §SPEC-030 / D-WP2C-1: snapshot the evidence dir's bundle set before
    # the run — summary carries no run_uuid (§SPEC-026 stdout freeze), so
    # the adapter locates this run's bundle by snapshot diff instead.
    bundles_before = _evidence_bundle_names(evidence_dir)
    start = time.monotonic()
    result = run_coverage(
        file_path=str(Path(project_root) / label),
        project_root=project_root,
        min_percent=0.0,
        tests_glob=tests_glob,
        evidence_out=evidence_out,
    )
    wall = time.monotonic() - start
    summary = dict(result.get("summary", {}))
    summary["wall_s"] = round(wall, 3)
    out = {"ok": result.get("ok"), "summary": summary}
    if evidence_dir is not None:
        new_bundles = sorted(
            _evidence_bundle_names(evidence_dir) - bundles_before
        )
        if len(new_bundles) == 1:
            bundle_path = evidence_dir / new_bundles[0]
            out["bundle"] = json.loads(
                bundle_path.read_text(encoding="utf-8")
            )
        else:
            # fail-loud (D-WP2C-1 ruling): silent bundle loss is exactly
            # the defect class this fix eliminates — never return a
            # measure result whose evidence vanished or is ambiguous
            raise RuntimeError(
                f"evidence bundle for {label!r}: expected exactly 1 new "
                f"bundle in {evidence_dir}, found {len(new_bundles)} "
                f"(new: {sorted(new_bundles)}; run ok={out['ok']}, "
                f"run_error={summary.get('run_error')})"
            )
    return out

def default_measure(project_root: str, evidence_out=None):
    """Real measurement adapter: one coverage run per (file, tests_glob).

    PR-C (§SPEC-027): with `evidence_out`, each run produces a
    coverage-evidence/2 bundle and the adapter returns its per-entry T/I/C in
    the `bundle` key — the shadow consumes bundles instead of hits_lines.
    Bundles are reused as explicit outputs; no extra GUT rounds are added
    (§SPEC-027 extra_gut_rounds==0)."""
    from ..coverage.runner import run_coverage  # governance anchor: single truth source

    evidence_dir = Path(evidence_out) if evidence_out else None
    if evidence_dir is not None:
        evidence_dir.mkdir(parents=True, exist_ok=True)

    def measure(label: str, source: str, tests_glob: str | None,
                lane: str = "core") -> dict:
        return _measure_once(label, source, tests_glob, project_root,
                             evidence_dir,
                             str(evidence_dir) if evidence_dir else None)

    return measure


def _read_latest_map_doc(map_path: Path) -> "tuple":
    """一次读入最新地图 doc（SEE-1717 GQT-017 单次装载点；测试以此为
    装载计数锚）。不可读返回 (None, 0.0)——调用方如实出 0% 覆盖。"""
    import json as _json
    import time as _time

    t0 = _time.monotonic()
    try:
        doc = _json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    return doc, round(_time.monotonic() - t0, 3)


def map_scan_measure(project_root: str, core_tests: str = "res://tests/unit/"):
    """SEE-1717 GQT-017/§SPEC-023：单次装载的覆盖查找闭包——`measure
    risk` 不再对每个（文件 × 测试面）各自走一轮 `run_coverage`（其内含图
    的契约校验/选面/证据编排，目标数增长时线性放大）。

    两车道（`measure(label, source, tests_glob, lane=...)`）：

    - `lane="core"`：unit 面诊断（GUT 臂 face 过滤投影；不含 gherkin 边），
      只进 `coverage_diagnostic`，不出分；
    - `lane="score"`：出分车道 = GUT 臂（`tests_glob` 为 `--full-tests`
      非默认面时按该目录取，None = 全臂）∪ Gherkin 臂行事实，二者各与
      可执行行取交后由 `coverage/union.py::union_file` 判定并集（复用
      `measure run` 的既有实现，不另写一套）；臂无效/缺席（disabled
      占位）→ 具名 `union_invalid:` 不出分——与 `measure run` 的无分
      口径一致（D-013 Owner 裁决）。

    §SPEC-023（D-012 默认）：两车道都 `write_cache=False`——`measure
    risk` 不写覆盖缓存条目；mutation 预筛不受影响（仍带身份包先读缓存、
    未命中再从图投影）。同配方复跑已删除（每文件恰好两次查询）。

    S-1（Leader 复核）：覆盖行集仍由 coverage 模块的既有投影给出（单源
    ——`coverlink.project_coverage_from_map` 承接身份归属、拒绝门、
    instrumentable 交集、face 过滤等全部既有行为），本闭包只把**图的
    装载降为一次**（doc 一次读入，逐文件查询零二次装载）。

    并集判定的身份替身：地图不存 run_uuid / probe manifest 摘要，故以
    「臂名 + 行事实」摘要作 run_uuid 替身（同图两臂必异，保留
    run_uuid_reuse 判定）、以图级探针面摘要作 probe manifest 替身（同图
    两臂必同；跨图拼接必失配）。S-4：`arms_state.probes_fired` 非数字时
    按 0 处理（具名不抛）。地图不可读 → 具名 run_error（不伪造覆盖）。"""
    from pathlib import Path as _P

    from ..coverage.mapping import (filter_selection_face,
                                    _gherkin_projection_lines)
    from ..coverage.union import UNION_VERSION, union_file
    from ..digest import canonical_json
    from ..mutation.coverlink import (map_fp_for_doc,
                                      project_coverage_from_map)

    root = _P(project_root)
    map_path = root / ".qa-cache" / "attribution-map.json"
    doc, scan_wall = _read_latest_map_doc(map_path)
    rows_all = {}
    tests_face_all: dict = {}
    probes_fired = 0
    probes_error: "str | None" = None
    map_fp: "dict | None" = None
    garm: dict = {}
    gherkin_state: dict = {}
    arm_states: dict = {}
    manifest_sha = ""
    if isinstance(doc, dict):
        arms = doc.get("arms") or {}
        rows_all = (arms.get("gut_full") or {}).get("line_to_tests") or {}
        garm = arms.get("gherkin") or {}
        tests_face_all = doc.get("tests_face") or {}
        arm_states = doc.get("arms_state") or {}
        gherkin_state = arm_states.get("gherkin") or {}
        try:
            probes_fired = int(
                (arm_states.get("gut_full") or {}).get("probes_fired") or 0)
        except (TypeError, ValueError):
            # S-4：非数字执行证据 = 具名 malformed（与旧路径
            # _cov_probes_evidence 的失败语义一致），不抛裸 ValueError。
            probes_error = ("attribution map execution evidence malformed "
                            "(probes_fired not numeric)")
        # 图级探针面摘要（union 臂记录的 probe manifest 替身；同图两臂
        # 必同，跨图拼接必失配）。
        manifest_sha = sha256_text(canonical_json(
            doc.get("instrumentable_lines") or {}))
        # SEE-1717 S-10：地图级指纹一次算齐（地图内容/执行证据/测试面
        # 三族摘要），逐文件投影复用——不再逐文件复算整图摘要。
        map_fp = map_fp_for_doc(str(root), doc, tests_face_all)

    def _gut_projection(rel: str, tests_glob: "str | None") -> tuple:
        """GUT 臂 face 过滤投影（两车道共用；write_cache=False）。"""
        rows = rows_all.get(rel) or {}
        # 行事实身份是 `script.gd::test`——投影缝按脚本段归属（见
        # _projection_matcher），这里归一到脚本路径。
        identities = sorted({str(t).split("::", 1)[0]
                             for tests in rows.values() for t in tests},
                            key=str)
        if not identities:
            # 无行事实的合成/新图（virgin 首触等）——候选身份回落地图
            # tests_face（selection 面 = 映射中的测试脚本集；键为仓内相对
            # 路径，补 res:// 前缀与行事实身份同口径）。
            identities = sorted(
                {(k if k.startswith("res://") else f"res://{k}")
                 for k in tests_face_all.keys()}, key=str)
        try:
            sel = (list(filter_selection_face(identities, tests_glob))
                   if tests_glob else identities)
        except Exception as e:  # noqa: BLE001 — 旧 _cov_fail 形态：单文件
            # 具名 run_error（如 empty selection face 哨兵），不炸整批。
            return None, None, f"projection_failed: {e}"
        covered, why = project_coverage_from_map(
            str(root), doc, str(root / rel), sel, tests_glob,
            current_recipe_pristine=doc.get("recipe_hash_pristine"),
            tests_face=doc.get("tests_face"), map_fp=map_fp,
            write_cache=False)
        if covered is None:
            return None, None, f"projection_failed: {why}"
        try:
            inst = {int(x) for x in
                    ((doc.get("instrumentable_lines") or {}).get(rel) or [])}
        except (TypeError, ValueError):
            inst = set()
        return (covered & inst if inst else covered), inst, None

    def _arm_record(arm: str, rel: str, lines: set, inst: set,
                    state_rec: dict) -> dict:
        """地图事实 → union_file 臂记录（run_uuid/probe manifest 为
        图内确定性替身，见函数 docstring）。"""
        state = state_rec.get("state") or "disabled"
        reason = state_rec.get("invalid_reason")
        if reason is None and state != "valid":
            reason = state
        facts = canonical_json({"arm": arm, "file": rel,
                                "lines": sorted(lines)})
        return {
            "arm": arm,
            "run_uuid": sha256_text(facts),
            "file": rel,
            "target_sha256": (doc.get("file_sha256") or {}).get(rel, ""),
            "probe_manifest_sha256": manifest_sha,
            "recipe_hash": doc.get("recipe_hash_pristine"),
            "state": state,
            "state_reason": reason,
            "C": {rel: sorted(lines)},
            "I": {rel: len(inst)},
            "probes_total": len(inst),
            "wall_s": 0.0,
        }

    def measure(label: str, source: str, tests_glob: "str | None",
                lane: str = "core") -> dict:
        if doc is None:
            return {"ok": False,
                    "summary": {"run_error": True,
                                "error": "attribution map unavailable"}}
        if probes_error is not None:
            return {"ok": False,
                    "summary": {"run_error": True, "error": probes_error}}
        rel = str(label)
        if rel.startswith("res://"):
            rel = rel[len("res://"):]
        gut_covered, inst, why = _gut_projection(rel, tests_glob)
        if why is not None:
            return {"ok": False,
                    "summary": {"run_error": True, "error": why}}
        inst = inst or set()
        base_summary = {
            "total_lines": len(inst) if inst else len(gut_covered),
            # 执行证据哨兵：来自地图 arms_state（建图时探针确实点火）
            # ——投影的执行证据单源。
            "probes_fired": probes_fired,
            "probes_source": "map_arms_state",
            "wall_s": scan_wall,
        }
        if lane != "score":
            return {"ok": True,
                    "summary": {**base_summary,
                                "hits_lines": sorted(gut_covered),
                                "covered_lines": len(gut_covered)}}
        gh_lines = _gherkin_projection_lines(garm, rel)
        gh_lines = gh_lines & inst if inst else gh_lines
        gut_rec = _arm_record("gut_full", rel, gut_covered, inst,
                              arm_states.get("gut_full") or {})
        gh_rec = _arm_record("gherkin", rel, gh_lines, inst, gherkin_state)
        verdict = union_file(gut_rec, gh_rec)
        if not verdict.get("valid"):
            return {"ok": False,
                    "summary": {"run_error": True,
                                "error": ("union_invalid: "
                                          f"{verdict.get('invalid_reason')}")}}
        union_hits: set[int] = set()
        for row in verdict["union"]["per_fid"]:
            union_hits |= set(row["covered_line_ids"])
        return {"ok": True,
                "summary": {
                    **base_summary,
                    "hits_lines": sorted(union_hits),
                    "covered_lines": len(union_hits),
                    "coverage_caliber": "two_arm_union",
                    "union": {
                        "verdict": UNION_VERSION,
                        "valid": True,
                        "invalid_reason": None,
                        "arms": [
                            {"arm": "gut_full",
                             "covered": len(gut_covered),
                             "lines": sorted(gut_covered),
                             "state": gut_rec["state"]},
                            {"arm": "gherkin",
                             "covered": len(gh_lines),
                             "lines": sorted(gh_lines),
                             "state": gh_rec["state"]},
                        ],
                        "gherkin_contribution_lines": sorted(
                            gh_lines - gut_covered),
                    },
                }}

    return measure


def _evidence_bundle_names(evidence_dir: Path | None) -> set[str]:
    """Names of bundle files (coverage-evidence/2) in the evidence dir —
    `*.record.json` run records are lifecycle state, not bundles."""
    if evidence_dir is None or not evidence_dir.is_dir():
        return set()
    return {
        p.name for p in evidence_dir.glob("*.json")
        if not p.name.endswith(".record.json")
    }
