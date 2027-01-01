"""SEE-1831② 零行为拆分：measurement 报告组装——failures/intolerant/union/crap/coverage-semantics 报告节与 `_assemble_report` 主组装（REPORT_VERSION/CERTIFICATION 钉值随之）。自 orchestrator.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.measurement.crapbuild import _SEM_STATEMENT

from pathlib import Path

def _report_failures_block(gated_arms: dict, arm_a: dict) -> dict:
    """§SPEC-060a：双臂失败集逐名披露（observed 全集 + new 相对基线）；
    baseline_count = gut_full 臂生效基线（显式提供或懒获取）。"""
    return {
        "baseline_count": ((arm_a.get("baseline_failures_meta") or {})
                           .get("count") or 0),
        "gated": any(v["new"] for v in gated_arms.values()),
        "arms": gated_arms,
    }


def _report_intolerant_block(intolerant_tests: list, arm_a: dict,
                             arm_b: dict) -> dict:
    """§SPEC-061b/063c：instrumentation-intolerant 具名排除披露——按
    (script, test) 身份匹配旁路门控，逐名给理由，并作为覆盖率盲点
    声明（非静默跳过；同名跨脚本不合并豁免）。

    SEE-1623 H5：suspected_draft = 懒基线实测证明「未插桩通过、插桩失败」
    的疑似不耐受声明草稿（可直接保存为 --intolerant-tests 输入）。"""
    return {
        "declared": [{"name": t["name"],
                      "reason": str(t.get("reason") or ""),
                      **({"script": str(t["script"])}
                         if t.get("script") else {})}
                     for t in intolerant_tests],
        "observed": sorted(
            set((arm_a.get("test_failures") or {})
                .get("instrumentation_intolerant") or [])
            | set((arm_b.get("test_failures") or {})
                  .get("instrumentation_intolerant") or [])),
        "suspected_draft": ((arm_a.get("suspected_intolerance_draft") or [])
                            + (arm_b.get("suspected_intolerance_draft")
                               or [])),
        "coverage_blind_spots": [t["name"] for t in intolerant_tests],
        "note": ("declared tests bypass the failure-gating comparison "
                 "only by (script, test) identity — a declaration "
                 "without script matches only unattributed failures, "
                 "and same-named tests in undeclared scripts are NOT "
                 "exempted; they cannot attest behavior under "
                 "instrumentation, so they are disclosed here and as "
                 "coverage blind spots — not silently skipped"),
    }


def _report_union_block(unions: list, comparable_reason: str | None,
                        scope_complete: bool, unmeasurable: list,
                        measurable_files: int,
                        measurable_valid: int) -> dict:
    """报告 union 块（valid/可测子集/不可测披露）。"""
    return {
        "valid": bool(unions) and all(u["valid"] for u in unions),
        "files": len(unions),
        "valid_files": sum(1 for u in unions if u["valid"]),
        "method": "line_union",
        "measurable": {
            "files": measurable_files,
            "valid": measurable_valid,
            "all_valid": (bool(measurable_files)
                          and measurable_valid == measurable_files),
        },
        "unmeasurable": unmeasurable,
    }


def _report_crap_block(crap_records: list, crap_lanes: dict,
                       crap_version: str, scope_complete: bool,
                       comparable_reason: str | None,
                       stability_baseline: str | None) -> dict:
    """报告 crap 块。§SPEC-070 FR-4/R26 + §SPEC-071 L2：顶层语义从
    **最终 records** 实测统计（含 ghost 回放对账后的形态），record/
    crap_line/counts 三处一致；两形态并存 → mixed。"""
    return {
        "version": crap_version,
        "evidence_level": "exploratory",
        "coverage_semantics_counts": {
            s: sum(1 for r in crap_records
                   if r["coverage_semantics"] == s)
            for s in {r["coverage_semantics"]
                      for r in crap_records}},
        "coverage_semantics": (
            "mixed" if len({r["coverage_semantics"]
                            for r in crap_records}) > 1
            else (crap_records[0]["coverage_semantics"]
                  if crap_records else _SEM_STATEMENT)),
        "path_coverage": "not_measured",
        "assertion_effectiveness": "not_measured",
        "method": "coverage-union/1 + func-registry",
        "records": crap_records,
        "summary": {
            "functions": len(crap_records),
            "scored": sum(1 for r in crap_records
                          if r["score_status"] == "scored"),
            "lanes": crap_lanes,
        },
        "comparable": scope_complete and comparable_reason is None,
        "comparable_reason": comparable_reason,
        "stability": {
            "baseline": stability_baseline,
            # §SPEC-060g：按函数实数计数（键集含 __file_vanished__
            # 哨兵，直接 len 会把整文件消失算成 1 个函数）
            "unstable_functions": sum(
                1 for r in crap_records
                if r.get("score_status") == "unstable"),
        },
    }


def _report_coverage_semantics_block(algo_used: str, prepared: dict) -> dict:
    """§SPEC-070 FR-4：块压缩近似语义显式披露——不得冒充逐语句精确
    statement_start_line（块内后继语句被运行期错误中止时仍计入覆盖）。"""
    return {
        "algo": algo_used,
        "block_compressed_files": sum(
            1 for item in prepared.values() if item.get("block_map")),
        "statement_files": sum(
            1 for item in prepared.values() if not item.get("block_map")),
        "semantics": (
            "block-entry hit expands to all statement start lines in "
            "the block (line-coverage approximation, not per-statement "
            "exact measurement); a runtime error aborting mid-block can "
            "mark later statements covered"),
    }


def _assemble_report(root: Path, recipe_hash: str, arm_a: dict, arm_b: dict,
                     unions: list, gated_arms: dict,
                     comparable_reason: str | None, scope_complete: bool,
                     crap_records: list, crap_lanes: dict,
                     crap_version: str, stability_baseline: str | None,
                     intolerant_tests: list, coverage_limitations: list,
                     unmeasurable: list, measurable_files: int,
                     measurable_valid: int, cache_hits: int,
                     cache_misses: int, algo_used: str, prepared: dict,
                     unmeasured: list, recovered: int, perf: dict) -> dict:
    """measurement-report/3 正文组装（块构建委托给 _report_*_block）。"""
    return {
        "report_version": REPORT_VERSION,
        "project_root": str(root),
        "recipe_hash": recipe_hash,
        "arms": [
            {k: v for k, v in arm.items()
             if k not in ("bundles_data", "attribution")}
            for arm in (arm_a, arm_b)
        ],
        "unions": unions,
        "failures": _report_failures_block(gated_arms, arm_a),
        "instrumentation_intolerant": _report_intolerant_block(
            intolerant_tests, arm_a, arm_b),
        # §SPEC-061c：工具无法确定性测量的文件（如插桩减速下晚挂载 UI）
        # 声明披露；对应 unstable 记录附具名理由
        "coverage_limitations": [
            {"file": l["file"], "reason": str(l["reason"])}
            for l in coverage_limitations],
        "union": _report_union_block(
            unions, comparable_reason, scope_complete, unmeasurable,
            measurable_files, measurable_valid),
        "crap": _report_crap_block(
            crap_records, crap_lanes, crap_version, scope_complete,
            comparable_reason, stability_baseline),
        "preparation": {
            "cache": {"hits": cache_hits, "misses": cache_misses,
                      "algo": algo_used},
        },
        "coverage_semantics": _report_coverage_semantics_block(
            algo_used, prepared),
        "unmeasured": unmeasured,
        "recovered_stale_backups": recovered,
        "performance": perf,
        "certification": dict(CERTIFICATION),
        "evidence_level": "exploratory",
        "diagnostic_only": True,
        "dynamic_cache": False,
        "ok": bool(unions) and all(u["valid"] for u in unions),
    }


REPORT_VERSION = "measurement-report/3"


# SEE-1587：行级主真值 schema——行事实（per-test covered line sets）是唯一
# 主数据，file/function 视图退为派生投影；旧 /5 产物 fail-loud 拒绝（无
# 兼容别名，消费方 load 即报 schema 不符）。
CERTIFICATION = {
    "status": "not_certified",
    "reason": "single round; WP5 owns two-round certification",
}
