"""Pure Core 架构守卫 gate（SEE-1426 P1，§SPEC-1426-01）。

沿 complexity gate 模式：collector 产出违规事实，gate 归并为统一 JSON 契约
{tool, ok, summary, failures}。ok = 无违规且无 unparseable（unmeasured =
fail signal，绝不静默跳过——complexity 同款纪律）。
"""

from __future__ import annotations

from godot_qa_toolkit.arch.collector import ArchViolation, collect_paths_with_stats


def run_arch_gate(paths: list[str]) -> dict:
    violations, unparseable, scanned_files, empty_paths = (
        collect_paths_with_stats(paths))
    failures = (
        [{"file": v.file, "line": v.line, "rule": v.rule, "message": v.message}
         for v in violations]
        + unparseable
    )
    if scanned_files == 0 and not unparseable:
        failures.append({
            "reason": (f"no_candidate_files: no .gd candidate files under "
                       f"paths: {[str(p) for p in paths]}")})
    by_rule: dict[str, int] = {}
    for v in violations:
        by_rule[v.rule] = by_rule.get(v.rule, 0) + 1
    return {
        "tool": "measure.arch",
        "ok": not failures,
        "summary": {
            "files": len({v.file for v in violations}),
            "violations": len(violations),
            "unparseable": len(unparseable),
            "scanned_files": scanned_files,
            "empty_paths": list(empty_paths),
            "by_rule": by_rule,
        },
        "failures": failures,
    }
