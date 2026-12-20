"""SEE-1772 §SPEC-006：measure 五条不拉起 Godot 的只读命令（arch、
complexity、parity、registry-diff、scope）。

门梯契约（4.2 分组规则）：输入契约相同且零引擎的命令同模块；共享契约面
经 ``cli_preflight.X`` 晚绑定。本模块禁止导入 gutexec/coverage/mutation
（边界 lint 钉住）。"""

from __future__ import annotations

import argparse
import json

from pathlib import Path

from . import cli_envelope, cli_preflight

def cmd_measure_arch(args: argparse.Namespace) -> int:
    # gdtoolkit 依赖延迟导入（同 complexity/mutation——§SPEC-114 最小 CI 面）。
    from .arch.gate import run_arch_gate

    return cli_envelope._emit(run_arch_gate(args.paths))

def cmd_measure_complexity(args: argparse.Namespace) -> int:
    from .complexity.gate import GateConfig, run_gate

    # When --max is lowered below --warn, warn collapses with it: an explicit
    # strict max means "everything above max fails", nothing merely warns.
    warn = min(args.warn, args.max)
    config = GateConfig(warn_complexity=warn, max_complexity=args.max)
    return cli_envelope._emit(run_gate(args.paths, config))

def cmd_measure_parity(args: argparse.Namespace) -> int:
    from .complexity.parity import parity_paths
    from .registry.snapshot import (SNAPSHOT_VERSION, SnapshotWriteError,
                                    save_snapshot)

    rc = cli_preflight._resolve_project_root_or_contract(
        "measure.parity", args, target=(args.paths[0] if args.paths else None))
    if rc is not None:
        return rc
    paths = [Path(p) for p in args.paths]
    missing = [str(p) for p in paths if not p.exists()]
    if missing:
        return cli_envelope.emit_error('measure.parity', f'paths not found: {missing}')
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
            return cli_envelope._emit(cli_envelope._error_envelope("measure.parity", str(e)))
    report["summary"]["registry_out"] = args.registry_out
    _w_err = cli_envelope.write_json_report(args.report, report,
                                            trailing_newline=True)
    if _w_err is not None:
        e = _w_err
    if _w_err is not None:
        # §SPEC-021 同款：可选 JSON 报告写失败非零披露，stdout 契约不变。
        return cli_envelope._emit(cli_envelope._error_envelope(
            "measure.parity",
            f"parity report write failed: {args.report}: {e}"))
    report["summary"]["report"] = args.report
    return cli_envelope._emit(report)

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
        return cli_envelope._emit(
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
        return cli_envelope._emit(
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
            return cli_envelope._emit(cli_envelope._error_envelope("measure.registry-diff", str(e)))
        diff["summary"]["out"] = args.out
    return cli_envelope._emit(diff)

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
        # （ensure_ascii=False、indent=2）——经统一 `cli_envelope._emit` 出口。
        if not root.is_dir():
            return cli_envelope._emit({"tool": "measure.scope", "ok": False,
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
            return cli_envelope.emit_error('measure.scope', str(e))
    try:
        u = discover_scope(root)
    except ScopeError as e:
        return cli_envelope.emit_error('measure.scope', str(e))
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
    # SEE-1772 §SPEC-006：输出改经家族唯一写出口 _emit（字节不变：
    # ensure_ascii=False + indent=2 + 换行；ok=true → 退出码 0）。
    return cli_envelope._emit(payload)
