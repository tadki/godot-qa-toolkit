"""SEE-1772 §SPEC-001：measure 各面板 handler（arch/complexity/parity/
registry-diff/scope/suite/coverage/diagnose）。

从 cli.py 抽出。共享契约经 ``cli_support.X`` 晚绑定。"""

from __future__ import annotations

from pathlib import Path

import argparse
import sys

import json

from . import cli_support


def cmd_measure_arch(args: argparse.Namespace) -> int:
    # gdtoolkit 依赖延迟导入（同 complexity/mutation——§SPEC-114 最小 CI 面）。
    from .arch.gate import run_arch_gate

    return cli_support._emit(run_arch_gate(args.paths))

def cmd_measure_complexity(args: argparse.Namespace) -> int:
    from .complexity.gate import GateConfig, run_gate

    # When --max is lowered below --warn, warn collapses with it: an explicit
    # strict max means "everything above max fails", nothing merely warns.
    warn = min(args.warn, args.max)
    config = GateConfig(warn_complexity=warn, max_complexity=args.max)
    return cli_support._emit(run_gate(args.paths, config))

def cmd_measure_parity(args: argparse.Namespace) -> int:
    from .complexity.parity import parity_paths
    from .registry.snapshot import (SNAPSHOT_VERSION, SnapshotWriteError,
                                    save_snapshot)

    rc = cli_support._resolve_project_root_or_contract(
        "measure.parity", args, target=(args.paths[0] if args.paths else None))
    if rc is not None:
        return rc
    paths = [Path(p) for p in args.paths]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        return cli_support._emit(
            {
                "tool": "measure.parity",
                "ok": False,
                "summary": {"error": f"paths not found: {missing}"},
                "failures": [{"reason": f"paths not found: {missing}"}],
            }
        )
    report = parity_paths(paths, args.project_root)
    snapshot_files = report.pop("_snapshot_files", {})
    if args.registry_out:
        try:
            save_snapshot(
                {
                    "snapshot_version": SNAPSHOT_VERSION,
                    "project_root": args.project_root,
                    # census fields the §SPEC-017 jq gate reads from the snapshot
                    "summary": {
                        "func_entries": report["summary"]["func_entries"],
                        "lambda_entries": report["summary"]["lambda_entries"],
                        "unparseable": report["summary"]["unparseable"],
                        "inner_class_files":
                            report["summary"]["inner_class_files"],
                    },
                    "files": snapshot_files,
                },
                args.registry_out,
            )
        except SnapshotWriteError as e:
            # §SPEC-002（A-BUG-03）：写盘失败具名信封——先落盘的产物不翻
            # 转出口，不假 ok=true；错误文本带目标路径与原因。
            return cli_support._emit(cli_support._error_envelope("measure.parity", str(e)))
    report["summary"]["registry_out"] = args.registry_out
    try:
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
    except OSError as e:
        # §SPEC-021 同款：可选 JSON 报告写失败非零披露，stdout 契约不变。
        return cli_support._emit(cli_support._error_envelope(
            "measure.parity",
            f"parity report write failed: {args.report}: {e}"))
    report["summary"]["report"] = args.report
    return cli_support._emit(report)

def cmd_measure_registry_diff(args: argparse.Namespace) -> int:
    from .registry.snapshot import (SnapshotFormatError, SnapshotWriteError,
                                    diff_registries, load_snapshot,
                                    save_snapshot)

    try:
        old = load_snapshot(args.old)
        new = load_snapshot(args.new)
    except SnapshotFormatError as e:
        # §SPEC-004（A-BUG-04/21）：形态不符具名拒绝——parity 报告、
        # `{}` 等不再进入 diff，也不再有裸 AttributeError。
        return cli_support._emit(
            {
                "tool": "measure.registry-diff",
                "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": f"snapshot format invalid: {e}"}],
            }
        )
    except (OSError, ValueError) as e:
        # json.JSONDecodeError is a ValueError subclass: unparseable or
        # missing snapshots fail loud with the unified contract (ok=false)
        return cli_support._emit(
            {
                "tool": "measure.registry-diff",
                "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": f"snapshot load failed: {e}"}],
            }
        )
    diff = diff_registries(old, new)
    if args.out:
        try:
            save_snapshot(diff, args.out)
        except SnapshotWriteError as e:
            # §SPEC-002（A-176）：差分落盘失败具名信封，带目标路径与原因。
            return cli_support._emit(cli_support._error_envelope("measure.registry-diff", str(e)))
        diff["summary"]["out"] = args.out
    return cli_support._emit(diff)

def cmd_measure_scope(args: argparse.Namespace) -> int:
    """§SPEC-031（R4）只读命令：范围解析结果打印（逐目录计数 + 带理由
    排除清单 + 引用警告）——QA 在真副本上逐目录对账用（零写入零 GUT）。

    SEE-1667 R-BUG-6：无旗标时沿家族契约从 CWD 向上发现 `project.godot`
    （projectroot 单一解析源）；整条路径都没有才具名失败（与
    `measure suite` 同族文案），不再静默把 CWD 当项目根输出全生产分析。"""
    from .measurement.classify import ScopeError, discover_scope

    if args.project_root:
        root = Path(args.project_root).resolve()
        # §SPEC-031/C3-R21（LOW ①）：不存在的项目根具名失败——缺目录不是
        # 「未配置走默认」，不得 ok=true + defaults_used。
        # SEE-1769 §SPEC-012：三条失败路径与成功路径同一序列化口径
        # （ensure_ascii=False、indent=2）——经统一 `cli_support._emit` 出口。
        if not root.is_dir():
            return cli_support._emit({"tool": "measure.scope", "ok": False,
                          "summary": {"project_root": str(root),
                                      "error": f"project root not found: "
                                               f"{root}"},
                          "failures": [{"reason":
                                        f"project root not found: {root}"}]})
    else:
        from .projectroot import ProjectRootError, resolve_project_root
        try:
            root = resolve_project_root(None)
        except ProjectRootError as e:
            return cli_support._emit({"tool": "measure.scope", "ok": False,
                          "summary": {"error": str(e)},
                          "failures": [{"reason": str(e)}]})
    try:
        u = discover_scope(root)
    except ScopeError as e:
        return cli_support._emit({"tool": "measure.scope", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    d = u["disclosure"]
    payload = {"tool": "measure.scope", "ok": True,
               "failures": [],
               "summary": {
                   "project_root": str(root),
                   "rules_file_present": d["rules_file_present"],
                   "rules_sha256": d["rules_sha256"],
                   "defaults_used": d["defaults_used"],
                   "unconfigured_hint": d["unconfigured_hint"],
                   "counts": d["counts"],
                   "universe_count": d["universe_count"],
                   "gd_count": len(u["gd"]),
                   "production": u["production"],
                   "non_production": u["non_production"],
                   "test": u["test"],
                   "non_test": u["non_test"],
                   "per_dir_counts": d["per_dir_counts"],
                   "gut_dirs_effective": d["gut_dirs_effective"],
                   "gut_dirs_excluded": d["gut_dirs_excluded"],
                   "features_excluded": d["features_excluded"],
                   "excluded_production": d["excluded_production"],
                   "excluded_production_stats":
                       d["excluded_production_stats"],
                   "excluded_reference_warnings":
                       d["excluded_reference_warnings"],
               }}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0

def cmd_measure_suite(args: argparse.Namespace) -> int:
    from .measurement.exclusion_face import unmatched_exclusions
    from .measurement.recipe import build_recipe

    rc = cli_support._resolve_project_root_or_contract("measure.suite", args)
    if rc is not None:
        return rc
    exclusions = []
    for raw in args.exclude:
        # D-W3A-1: entry may contain `://` (res://… schemes) — take scope at
        # the FIRST colon and reason at the LAST; everything between is the
        # entry. Missing any of the three segments stays fail-loud.
        scope, _, remainder = raw.partition(":")
        entry, sep, reason = remainder.rpartition(":")
        if not scope or not sep or not entry or not reason:
            error = (f"--exclude expects scope:entry:reason (entry may contain "
                     f"':' as in res://…), got {raw!r}")
            return cli_support._emit({
                "tool": "measure.suite",
                "ok": False,
                "summary": {"error": error},
                "failures": [{"reason": error}],
            })
        exclusions.append({"scope": scope, "entry": entry, "reason": reason})
    recipe, error = build_recipe(
        args.project_root, exclusions=exclusions,
    )
    if error is not None:
        return cli_support._emit({
            "tool": "measure.suite",
            "ok": False,
            "summary": {"error": error},
            "failures": [{"reason": error}],
        })
    out_path = Path(args.out)
    try:
        out_path.write_text(
            json.dumps(recipe, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
    except OSError as e:
        # §SPEC-001（B-BUG-001）：--out 写失败具名信封（带目标路径与原因），
        # 不再裸 FileNotFoundError；不自动建目录。
        return cli_support._emit(cli_support._error_envelope(
            "measure.suite", f"recipe write failed: {out_path}: {e}"))
    unmatched = unmatched_exclusions(args.project_root, recipe)
    if unmatched:
        print(f"measure suite: unmatched gut_dir exclusion(s): "
              f"{unmatched}", file=sys.stderr)
    return cli_support._emit({
        "tool": "measure.suite",
        "ok": True,
        "summary": {
            "recipe_version": recipe["recipe_version"],
            "recipe_hash": recipe["recipe_hash"],
            "out": str(out_path),
            "gut_dirs": len(recipe["gut_face"]["dirs"]),
            "gherkin_features": recipe["gherkin_face"]["count"],
            "exclusions": len(recipe["exclusions"]),
            "unmatched_exclusions": unmatched,
        },
        "failures": [],
    })

def cmd_measure_coverage(args: argparse.Namespace) -> int:
    from .coverage.runner import run_coverage

    # §SPEC-1525-001/002：godot-bin 覆盖先行——映射构建/增量仍需要 Godot
    # （新鲜投影不启动进程时可无执行成本，但构建阶段必须能解析二进制）。
    early = cli_support._apply_godot_bin_or_contract("measure.coverage", args)
    if early is not None:
        return early
    rc = cli_support._resolve_project_root_or_contract("measure.coverage", args,
                                           target=getattr(args, "file", None))
    if rc is not None:
        return rc
    from .coverage.evidence import prune_sinks as _prune
    from pathlib import Path as _P

    if not getattr(args, "prune_sinks", None) and not args.file:
        return cli_support._emit({
            "tool": "measure.coverage",
            "ok": False,
            "summary": {"error": "measure mode requires a target file "
                               "(or --prune-sinks)"},
            "failures": [{"reason": "measure mode requires a target file"}],
        })
    if getattr(args, "prune_sinks", None):
        # --prune-sinks 仅清理旧文件，绝不产生覆盖答案（§SPEC-027 A16）。
        result = _prune(args.project_root,
                        retention_days=getattr(args, "retain_days", 7))
        result.update({"tool": "measure.coverage", "ok": True})
        return cli_support._emit(result)
    from .gutexec.engine import BinaryConfigError
    # 缺 godot 时不预导入（新鲜投影不需要）；映射缺失/失效时构建阶段会
    # fail-loud（BinaryConfigError 由下方领域 JSON 出口收口）。
    _gcmd, _gok, _greason = cli_support._godot_bin_ready(_P(args.project_root))
    if _gok:
        rc = cli_support._bootstrap_import_or_contract("measure.coverage", args)
        if rc is not None:
            return rc
    try:
        result = run_coverage(
            file_path=args.file,
            project_root=args.project_root,
            min_percent=args.min_percent,
            timeout_s=getattr(args, "timeout", None),
            tests_glob=args.tests,
            evidence_out=getattr(args, "evidence_out", None),
        )
    except BinaryConfigError as e:
        return cli_support._emit({"tool": "measure.coverage", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    except FileNotFoundError as e:
        result = {
            "tool": "measure.coverage",
            "ok": False,
            "summary": {"file": args.file, "error": str(e)},
            "failures": [{"reason": str(e)}],
        }
    except cli_support._lark_unexpected_input() as e:
        # SEE-1623 H6：非 .gd 目标 / 畸形 .gd 的解析异常转结构化信封——
        # stdout 恒有 JSON、零 traceback 泄漏（§5：判定侧输入畸形 =
        # 判定失败 exit 1，不是用法错误 exit 2）。
        return cli_support._emit({
            "tool": "measure.coverage",
            "ok": False,
            "summary": {
                "file": str(args.file),
                "error": "coverage target is not parseable GDScript",
                "reason": "target_not_parseable_gdscript",
                "reason_detail": str(e),
                "suggested_action": (
                    "pass a .gd GDScript file as the coverage target; "
                    "if the target is a .gd file, fix the syntax error "
                    "at the cited line/column (parse detail in "
                    "reason_detail)"),
            },
            "failures": [{"reason":
                          f"target_not_parseable_gdscript: {str(e)[:200]}"}],
        })
    return cli_support._emit(result)

def _diagnose_summary(report: dict) -> dict:
    return {
        "report_version": report["report_version"],
        "instrumentation": report["instrumentation"],
        "features": [
            {"key": f["key"],
             "baseline_wall_s": f["baseline"].get("wall_s"),
             "instrumented_wall_s": f["instrumented"].get("wall_s"),
             "instrumented_timed_out": f["instrumented"].get("timed_out"),
             "wait_commands": f["wait_commands"],
             "attribution": f["attribution"]}
            for f in report["features"]],
    }

def _diagnose_gate(report: dict) -> tuple[bool, list[dict]]:
    """§SPEC-070 FR-5：diagnose 不再恒 ok=true——任一 feature 插桩腿
    超时即为失败并具名披露。"""
    timed_out = [f["key"] for f in report.get("features", [])
                 if (f.get("instrumented") or {}).get("timed_out")]
    failures = [{"reason": f"feature instrumented leg timed out: {k}"}
                for k in timed_out]
    return (not timed_out), failures

def cmd_measure_diagnose(args: argparse.Namespace) -> int:
    """§SPEC-048 diagnostic-only gherkin 计时模式。"""
    import json as _json

    from pathlib import Path as _P

    from .measurement.diagnose import (
        MeasurementError,
        run_measurement_diagnose,
    )
    from .measurement.recipe import verify_recipe

    rc = cli_support._resolve_project_root_or_contract(
        "measure.diagnose", args,
        target=(args.roots[0] if getattr(args, "roots", None) else None))
    if rc is not None:
        return rc

    rc = cli_support._apply_godot_bin_or_contract("measure.diagnose", args)
    if rc is not None:
        return rc

    # §SPEC-075/076：拉起任何 Godot 子进程前校验解析结果——不可用即领域错误
    godot_cmd, godot_ok, godot_reason = cli_support._godot_bin_ready(_P(args.project_root))
    if not godot_ok:
        return cli_support._emit_godot_unavailable("measure.diagnose", godot_cmd,
                                       godot_reason)

    recipe_path = _P(args.recipe)
    try:
        recipe = _json.loads(recipe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return cli_support._emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": f"recipe load failed: {e}"},
                      "failures": [{"reason": f"recipe load failed: {e}"}]})
    ok, reason = verify_recipe(recipe)
    if not ok:
        return cli_support._emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": f"recipe invalid: {reason}"},
                      "failures": [{"reason": f"recipe invalid: {reason}"}]})
    targets = cli_support._gd_targets_under_roots([_P(r) for r in args.roots])
    if not targets:
        return cli_support._emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": "no .gd targets under roots"},
                      "failures": [{"reason": "no .gd targets"}]})
    keys = [k.strip() for k in args.features.split(",") if k.strip()]
    try:
        report = run_measurement_diagnose(
            args.project_root, targets, recipe, keys,
            timeout_s=args.timeout, progress_out=args.out)
    except MeasurementError as e:
        return cli_support._emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": str(e)},
                      "failures": [{"reason": str(e)}]})
    try:
        _P(args.out).write_text(
            _json.dumps(report, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
    except OSError as e:
        # §SPEC-007 同类收口：诊断报告写失败具名信封（带目标路径与原因）。
        return cli_support._emit(cli_support._error_envelope(
            "measure.diagnose",
            f"diagnostic report write failed: {args.out}: {e}"))
    ok, failures = _diagnose_gate(report)
    return cli_support._emit({"tool": "measure.diagnose", "ok": ok,
                  "summary": _diagnose_summary(report), "failures": failures})
