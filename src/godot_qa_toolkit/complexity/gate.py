"""Complexity gate: machine pass/fail verdict over collected metrics (SEE-1268 M1).

P0' ruling: thresholds are machine-decidable. Defaults — fail above
max_complexity, warn-only above warn_complexity — are overridable so the Team
Lead tunes the "度" per scenario without touching tool code.
"""

from __future__ import annotations

from dataclasses import dataclass

from godot_qa_toolkit.complexity.collector import collect_paths_with_stats

DEFAULT_WARN_COMPLEXITY = 10  # radon rank B boundary
DEFAULT_MAX_COMPLEXITY = 15   # radon rank C boundary — hard fail


@dataclass(frozen=True)
class GateConfig:
    warn_complexity: int = DEFAULT_WARN_COMPLEXITY
    max_complexity: int = DEFAULT_MAX_COMPLEXITY

    def __post_init__(self) -> None:
        if self.max_complexity < self.warn_complexity:
            raise ValueError(
                f"max_complexity ({self.max_complexity}) must be >= "
                f"warn_complexity ({self.warn_complexity})"
            )


def run_gate(paths: list[str], config: GateConfig | None = None) -> dict:
    cfg = config or GateConfig()
    functions, unparseable, scanned_files, empty_paths = (
        collect_paths_with_stats(paths))

    violations = [
        {
            "file": f.file,
            "name": f.name,
            "line": f.line,
            "complexity": f.complexity,
            "threshold": cfg.max_complexity,
        }
        for f in functions
        if f.complexity > cfg.max_complexity
    ]
    warnings = [
        {
            "file": f.file,
            "name": f.name,
            "line": f.line,
            "complexity": f.complexity,
            "threshold": cfg.warn_complexity,
        }
        for f in functions
        if cfg.warn_complexity < f.complexity <= cfg.max_complexity
    ]

    failures = violations + unparseable
    if scanned_files == 0 and not unparseable:
        failures.append({
            "reason": (f"no_candidate_files: no .gd/.py candidate files "
                       f"under paths: {[str(p) for p in paths]}")})
    return {
        "tool": "measure.complexity",
        "ok": not failures,
        "config": {"warn_complexity": cfg.warn_complexity, "max_complexity": cfg.max_complexity},
        "summary": {
            "functions": len(functions),
            "max_seen": max((f.complexity for f in functions), default=0),
            "violations": len(violations),
            "warnings": len(warnings),
            "unparseable": len(unparseable),
            "scanned_files": scanned_files,
            "empty_paths": list(empty_paths),
        },
        "failures": failures,
        "warnings": warnings,
    }
