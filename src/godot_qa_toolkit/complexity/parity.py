"""Full per-function CC parity over the neutral registry (§SPEC-019).

Oracle = registry func_def entries (raw-AST decision points — radon records
are never the oracle, §SPEC-004 discipline). Radon records come from the same
convert+sanitize pipeline as the collector, so parity measures the real
pipeline. Pairing is per bare name by occurrence order: equal counts pair 1:1
(both sides enumerate inner-class methods; radon's cc_visit output order is
NOT source order once classes are present — fixture-verified — so the radon
side is sorted by lineno before pairing), and any count divergence sends the
whole name group to identity_mismatch — never folded, never guessed.
`closure_ok` is the machine-checkable invariant that every registry entry
landed in exactly one lane.
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.registry.functions import build_file_registry
from godot_qa_toolkit.complexity.convert_errors import CONVERT_ERROR, classify_failure
from godot_qa_toolkit.complexity.sanitizer import sanitize_python_ir_identifiers
from godot_qa_toolkit.grammar_override import GrammarDriftError

PARITY_VERSION = "parity/1"
LANES = (
    "match",
    "lambda_gap",
    "lambda_disclosed",
    "missing_in_radon",
    "identity_mismatch",
    "mismatch",
    "cc_unmeasured",
)


def _row(fid, name, lane, cc_oracle=None, radon_cc=None, lambda_gap=None,
         pairing=None) -> dict:
    """One parity/1 row — the seven-key shape every lane emits."""
    return {
        "fid": fid,
        "name": name,
        "lane": lane,
        "cc_oracle": cc_oracle,
        "radon_cc": radon_cc,
        "lambda_gap": lambda_gap,
        "pairing": pairing,
    }


def _lane_for(cc_oracle: int, radon_cc: int | None,
              lambda_gap: int) -> str:
    if radon_cc is None:
        return "missing_in_radon"
    if radon_cc == cc_oracle:
        return "match"
    if cc_oracle > radon_cc and cc_oracle - radon_cc == lambda_gap:
        return "lambda_gap"
    return "mismatch"


def _radon_records(gd_source: str) -> list:
    """Radon Function records from the collector's exact pipeline."""
    from gdtoolkit.gd2py import convert_code
    from radon.complexity import cc_visit
    from radon.visitors import Function

    python_code = sanitize_python_ir_identifiers(convert_code(gd_source))
    return [
        b for b in cc_visit(python_code) if isinstance(b, Function)
    ]


def _lambda_rows(lambda_entries: list[dict]) -> list[dict]:
    return [
        _row(lam["fid"], lam["name"], "lambda_disclosed",
             cc_oracle=lam["cc_oracle"], lambda_gap=0, pairing="lambda")
        for lam in lambda_entries
    ]


def _named_group_rows(name: str, entries: list[dict],
                      radon_ccs: list[int]) -> list[dict]:
    """Occurrence pairing for one bare-name group; count divergence fails
    loud for the whole group instead of folding or guessing."""
    if len(entries) == len(radon_ccs):
        return [
            _row(
                entry["fid"],
                name,
                _lane_for(entry["cc_oracle"], radon_cc, entry["lambda_gap"]),
                cc_oracle=entry["cc_oracle"],
                radon_cc=radon_cc,
                lambda_gap=entry["lambda_gap"],
                pairing="occurrence",
            )
            for entry, radon_cc in zip(entries, radon_ccs)
        ]
    if not radon_ccs and len(entries) == 1:
        # 1:0 — e.g. a function literally named `def` sanitized to `def_`
        # before radon sees it: fail-loud missing lane. A whole group missing
        # (N:0, N>1) stays in identity_mismatch — pipeline anomaly, not a
        # known rename pattern.
        entry = entries[0]
        return [
            _row(entry["fid"], name, "missing_in_radon",
                 cc_oracle=entry["cc_oracle"], lambda_gap=entry["lambda_gap"])
        ]
    return [
        _row(entry["fid"], name, "identity_mismatch",
             cc_oracle=entry["cc_oracle"], lambda_gap=entry["lambda_gap"])
        for entry in entries
    ]


def _convert_error_report(gd_source: str, file_label: str) -> dict:
    """SEE-1769 §SPEC-009: conversion/product validation failure is a named
    convert_error (distinct from read_error), routed to cc_unmeasured."""
    reason = classify_failure(gd_source, file_label)
    return {
        "file": file_label,
        "parse": CONVERT_ERROR,
        "reason": reason,
        "rows": [
            _row(f"{file_label}::<convert_error>", "<convert_error>",
                 "cc_unmeasured")
        ],
        "func_entries": 0,
        "lambda_entries": 0,
    }


def pair_file(gd_source: str, file_label: str,
              registry: dict | None = None) -> dict:
    """Build the per-file parity rows and lane counts (parity/1)."""
    if registry is None:
        registry = build_file_registry(gd_source, file_label)
    if registry["parse"] != "ok":
        return {
            "file": file_label,
            "parse": "error",
            "reason": registry.get("reason"),
            "rows": [
                _row(f"{file_label}::<unparseable>", "<unparseable>",
                     "cc_unmeasured")
            ],
            "func_entries": 0,
            "lambda_entries": 0,
        }

    try:
        radon = _radon_records(gd_source)
    except GrammarDriftError:
        # SEE-1769 ①e-2：语法漂移不吞成单文件 convert_error——具名上抛
        raise
    except Exception:  # noqa: BLE001 — conversion/product failures are data
        return _convert_error_report(gd_source, file_label)
    radon_by_name: dict[str, list[int]] = {}
    # radon's cc_visit output order does NOT follow source order once classes
    # are present (fixture-verified) — sorting by lineno restores the source
    # order that the occurrence pairing relies on.
    for block in sorted(radon, key=lambda b: b.lineno):
        radon_by_name.setdefault(block.name, []).append(int(block.complexity))

    func_entries = [e for e in registry["entries"] if e["kind"] == "func_def"]
    lambda_entries = [e for e in registry["entries"] if e["kind"] == "lambda"]

    by_name: dict[str, list[dict]] = {}
    for entry in func_entries:
        by_name.setdefault(entry["name"], []).append(entry)

    rows = _lambda_rows(lambda_entries)
    for name, entries in by_name.items():
        rows.extend(_named_group_rows(name, entries, radon_by_name.get(name, [])))

    return {
        "file": file_label,
        "parse": "ok",
        "rows": rows,
        "func_entries": len(func_entries),
        "lambda_entries": len(lambda_entries),
    }


def parity_file(gd_source: str, file_label: str,
                registry: dict | None = None) -> dict:
    """pair_file + closure metadata for one file."""
    report = pair_file(gd_source, file_label, registry=registry)
    report["lanes"] = {
        lane: sum(1 for r in report["rows"] if r["lane"] == lane)
        for lane in LANES
    }
    return report


def _collect_tasks(paths: list[Path], project_root: str,
                   unreadable_out: "list[tuple[Path, str]] | None" = None
                   ) -> list[tuple[str, str]]:
    """(abs_path, rel_label) worker tasks: recursive .gd walk under each path,
    deduplicated by resolved path (L3: the same three roots as the complexity
    gate). SEE-1667 A-BUG-09：与 complexity/arch 共用同一枚举出处
    （scanwalk 剪枝隐藏目录与依赖目录）——help 的 same-roots 承诺成立。
    复核返工 R1：不可读目录追加进 unreadable_out（调用方按 read_error
    同纪律记账），不抛出。"""
    from godot_qa_toolkit.scanwalk import iter_files

    tasks: list[tuple[str, str]] = []
    root = Path(project_root).resolve()
    seen: set[str] = set()
    for path in paths:
        p = Path(path)
        if p.is_dir():
            candidates, dirs_unreadable = iter_files(p, (".gd",))
            if unreadable_out is not None:
                unreadable_out.extend(dirs_unreadable)
        else:
            candidates = [p]
        for file_path in candidates:
            # SEE-1667 §SPEC-003（复核第三批目标4 / 探针 r3 E1）：.gd 符号
            # 链接成环时 pathlib resolve 抛 RuntimeError("Symlink loop")——
            # 按不可读文件同纪律转 read_error 记账，不再裸抛。
            try:
                resolved = str(Path(file_path).resolve())
            except (OSError, RuntimeError) as e:
                if unreadable_out is not None:
                    unreadable_out.append(
                        (Path(file_path),
                         f"unreadable: {type(e).__name__}: {e}"))
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                rel = str(Path(resolved).relative_to(root))
            except ValueError:
                rel = Path(file_path).name
            tasks.append((str(file_path), rel))
    return tasks


def _run_tasks(tasks: list[tuple[str, str]],
               project_root: "str | None" = None) -> list[tuple[str, dict, dict]]:
    """池宽由 perf 计划给（§2.5 measure parity 行，SEE-1803 第 3 轮）：
    计划授予 0/单任务走既有串行分支；池构造经 Hold.pool 预算工厂
    （§4.6 P2 收敛），BrokenProcessPool/OSError 回退语义不变；返修
    （R3 HIGH-1）：串行/回退分支同处 hold 生命周期，租约路径结束即释放。
    SEE-1809 返修：project_root 恢复缺省（既有 1 参调用形态兼容；
    仅进 perf 请求遥测面，None 不参与任何计划判定）。"""
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool
    from godot_qa_toolkit.gutexec import perf

    plan = perf.resolve_entry_plan("parity", {
        "entry": "parity", "units": {"ast_worker": 8},
        "requested_jobs": 8, "timeout_s": 600,
        "project_root": str(project_root) if project_root is not None
        else None})
    workers = int(((plan.get("run") or {}).get("pool") or {})
                  .get("max_workers") or 0)
    with perf.hold(plan) as h:
        if len(tasks) > 1 and workers > 1:
            try:
                with h.pool(ProcessPoolExecutor) as pool:
                    return list(pool.map(_parity_file_task, tasks))
            except (OSError, PermissionError, BrokenProcessPool):
                # process-pool unavailable or a worker crashed at startup —
                # serial fallback keeps the run complete (obs-1)
                pass
        return [_parity_file_task(t) for t in tasks]


def _aggregate_results(
    results: list[tuple[str, dict, dict]],
) -> tuple[list[dict], dict[str, dict], dict]:
    """Fold per-file results into the parity/1 summary (closure invariant
    appended last), file reports sorted by label, and the registry snapshot
    transport for --registry-out."""
    file_reports: list[dict] = []
    snapshot_files: dict[str, dict] = {}
    summary = {
        "files": 0,
        "func_entries": 0,
        "lambda_entries": 0,
        "inner_class_method_entries": 0,
        "inner_class_files": 0,
        "lambda_gap_total": 0,
        "unparseable": 0,
        "parse_error": 0,
        "read_error": 0,
        "convert_error": 0,
        **{lane: 0 for lane in LANES},
    }
    for rel, report, registry in results:
        summary["files"] += 1
        summary["func_entries"] += report["func_entries"]
        summary["lambda_entries"] += report["lambda_entries"]
        if report["parse"] == "error":
            summary["parse_error"] += 1
        if report["parse"] == "read_error":
            summary["read_error"] += 1
        if report["parse"] == CONVERT_ERROR:
            summary["convert_error"] += 1
        if report["parse"] != "ok":
            summary["unparseable"] += 1
        for lane, count in report["lanes"].items():
            summary[lane] += count
        file_reports.append(report)
        summary["inner_class_method_entries"] += sum(
            1
            for e in registry["entries"]
            if e["kind"] == "func_def" and e["lex_scope"]
        )
        if registry.get("inner_classes"):
            summary["inner_class_files"] += 1
        # lane rows count hosts; the disclosed gap magnitude is summed
        # separately (plan §4.4 counts lambda occurrences, not hosts)
        summary["lambda_gap_total"] += sum(
            e["lambda_gap"] for e in registry["entries"] if e["kind"] == "func_def"
        )
        snapshot_files[rel] = registry

    lanes_total = sum(summary[lane] for lane in LANES)
    # read_error files route one cc_unmeasured lane row each but contribute no
    # AST entries (parse errors contribute neither a lane row nor entries, so
    # they close at 0==0) — the baseline counts one pseudo-entry per
    # read-error file to keep the invariant exact
    closure_baseline = (
        summary["func_entries"]
        + summary["lambda_entries"]
        + summary["parse_error"]
        + summary["read_error"]
        + summary["convert_error"]
    )
    summary["closure_ok"] = lanes_total == closure_baseline
    file_reports.sort(key=lambda r: r["file"])
    return file_reports, snapshot_files, summary


def _parity_file_task(task: tuple[str, str]) -> tuple[str, dict, dict]:
    """Worker: (abs_path, rel_label) → (label, parity report, registry).

    Module-level pure function so parity_paths can fan out across a process
    pool — the AST face (lark parse + oracle counters) and the radon face are
    independent per file.
    复核第二批 S6（§SPEC-018a）：worker 内任何解析/读盘异常隔离为本文件
    的 read_error 记账（cc_unmeasured 车道，闭包兼容）——不再让单文件的
    gd2py/lark 异常穿池炸掉整个 run（KOL 全树实测的裸 traceback）。
    """
    path, label = task
    try:
        return _parity_file_task_inner(path, label)
    except GrammarDriftError:
        # SEE-1769 ①e-2：漂移穿池上抛（cli.main 转单 JSON 信封），不在
        # diagnostic-only 车道里静默成 read_error
        raise
    except Exception as e:  # noqa: BLE001 — 单文件异常隔离进记账
        report = {
            "file": label,
            "parse": "read_error",
            "reason": f"{type(e).__name__}: {e}",
            "rows": [
                _row(f"{label}::<read_error>", "<read_error>", "cc_unmeasured")
            ],
            "lanes": {"cc_unmeasured": 1},
            "func_entries": 0,
            "lambda_entries": 0,
        }
        return label, report, {"entries": [], "inner_classes": []}


def _parity_file_task_inner(path: str, label: str) -> tuple[str, dict, dict]:
    from godot_qa_toolkit.source_io import read_gd_source

    gd_source, read_error = read_gd_source(path)
    if read_error is not None:
        # §SPEC-028: a read failure isolates to this file and routes to the
        # cc_unmeasured lane exactly like a parse error (closure-compatible)
        report = {
            "file": label,
            "parse": "read_error",
            "reason": read_error,
            "rows": [
                _row(f"{label}::<read_error>", "<read_error>", "cc_unmeasured")
            ],
            "lanes": {"cc_unmeasured": 1},
            "func_entries": 0,
            "lambda_entries": 0,
        }
        return label, report, {"entries": [], "inner_classes": []}
    registry = build_file_registry(gd_source, file_label=label)
    report = parity_file(gd_source, file_label=label, registry=registry)
    return label, report, registry


def parity_paths(paths: list[Path], project_root: str) -> dict:
    """Run parity over recursive .gd files under each path (L3: the same
    three roots as the complexity gate). 复核返工 R1：不可读目录按
    read_error 同纪律记账（cc_unmeasured 车道一条，闭包口径不变）。"""
    unreadable: "list[tuple[Path, str]]" = []
    tasks = _collect_tasks(paths, project_root, unreadable_out=unreadable)
    results = _run_tasks(tasks, project_root)
    for d, reason in unreadable:
        label = str(d)
        results.append((label, {
            "file": label,
            "parse": "read_error",
            "reason": reason,
            "rows": [
                _row(f"{label}::<read_error>", "<read_error>", "cc_unmeasured")
            ],
            "lanes": {"cc_unmeasured": 1},
            "func_entries": 0,
            "lambda_entries": 0,
        }, {"entries": [], "inner_classes": []}))
    file_reports, snapshot_files, summary = _aggregate_results(results)
    return {
        "tool": "measure.parity",
        "ok": True,
        "report_version": PARITY_VERSION,
        "diagnostic_only": True,
        "summary": summary,
        "files": file_reports,
        "_snapshot_files": snapshot_files,
    }
