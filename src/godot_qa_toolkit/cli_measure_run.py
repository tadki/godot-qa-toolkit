"""SEE-1772 §SPEC-001：measure run 判定域 handler。

从 cli.py 抽出：双臂报告判定、attribution 可用性、基线/不耐受配置
装载、recipe 装载、测量执行与报告写入、cmd_measure_run。共享契约经
``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

import sys

import argparse


from pathlib import Path

from godot_qa_toolkit import cli_envelope, cli_preflight


def _measure_timeout_arg_error(args: argparse.Namespace) -> str | None:
    """SEE-1623 M4：measure 面 --timeout 下限（Refacty L9：负值被接受，
    两臂瞬间超时）。"""
    if getattr(args, "timeout", None) is not None and args.timeout < 1:
        return f"--timeout must be >= 1 (got {args.timeout})"
    return None

def _measure_causal_arg_error(args: argparse.Namespace) -> str | None:
    """SEE-1769 §SPEC-006：`--attribution-causal` 依赖 `--test-attribution`。

    入口具名前置失败（不静默降级继续完整测量），文案给可执行修正做法。"""
    if getattr(args, "attribution_causal", False) \
            and not getattr(args, "test_attribution", False):
        return ("--attribution-causal requires --test-attribution — pass "
                "both flags together (e.g. --test-attribution "
                "--attribution-causal) or drop --attribution-causal")
    return None

def _attribution_args(args: argparse.Namespace
                      ) -> tuple[bool, str | None, bool]:
    """§SPEC-083：`--test-attribution` 开关与其产物路径的默认推导。

    仅在开关开启时落到 `<--out>.attribution.json`（产物随报告落盘；
    定案 20：路径参数退役）。`--attribution-causal`（R2）依附归属
    开关：开关未开时忽略。"""
    enabled = bool(getattr(args, "test_attribution", False))
    out = f"{args.out}.attribution.json" if enabled else None
    causal = bool(getattr(args, "attribution_causal", False)) and enabled
    return enabled, out, causal

def _attribution_usable(attribution_out, run_started: float,
                        project_root: str | None = None) -> bool:
    """薄委托（SEE-1772 §SPEC-007 I14）：A22 中央校验判定域在
    measurement.run_exit.attribution_usable——保留模块级 patch 缝。"""
    from godot_qa_toolkit.measurement.run_exit import attribution_usable
    return attribution_usable(attribution_out, run_started,
                              project_root=project_root)

def _acceptance_paused_single_arm(report: dict) -> bool:
    """薄委托（SEE-1772 §SPEC-007 I13）：判定域在
    measurement.run_exit.acceptance_paused_single_arm。"""
    from godot_qa_toolkit.measurement.run_exit import acceptance_paused_single_arm
    return acceptance_paused_single_arm(report)

def _all_arms_valid(report: dict) -> bool:
    """薄委托（SEE-1772 §SPEC-007 I13）：判定域在
    measurement.run_exit.all_arms_valid。"""
    from godot_qa_toolkit.measurement.run_exit import all_arms_valid
    return all_arms_valid(report)

def _dual_arm_uncertified(report: dict, attribution_out,
                          attribution_usable: bool) -> bool:
    """薄委托（SEE-1772 §SPEC-007 I13）：判定域在
    measurement.run_exit.dual_arm_uncertified。"""
    from godot_qa_toolkit.measurement.run_exit import dual_arm_uncertified
    return dual_arm_uncertified(report, attribution_out, attribution_usable)

def union_certified(report: dict) -> bool:
    """薄委托（SEE-1772 §SPEC-007 I13）：判定域在
    measurement.run_exit.union_certified。"""
    from godot_qa_toolkit.measurement.run_exit import union_certified
    return union_certified(report)

def _measure_run_summary(report: dict, attribution_out,
                         attribution_usable: bool) -> tuple[dict, bool]:
    """薄委托（SEE-1772 §SPEC-007 I13）：摘要组装 + 退出判定域在
    measurement.run_exit.measure_run_summary——既有 patch 缝（模块级
    本名替换）经 cmd_measure_run 的模块全局查名继续生效。"""
    from godot_qa_toolkit.measurement.run_exit import measure_run_summary
    return measure_run_summary(report, attribution_out, attribution_usable)

def _load_baseline_failures(bf_path) -> tuple:
    """§SPEC-064b：`--baseline-failures` 装载与形态校验（自 cmd_measure_run
    原样搬移）。返回 (error_payload, pairs)：error_payload 非 None 即调用方
    `cli_envelope._emit` 后终止；未请求时两者皆 None。"""
    if not bf_path:
        return None, None
    doc, _e = cli_envelope.read_json_document(bf_path)
    if _e is not None:
        # str(e) 与原 except 形态的 f"{e}" 字节一致（OSError/ValueError）
        return ({"tool": "measure.run", "ok": False,
                 "summary": {"error": f"baseline-failures load failed: {_e}"},
                 "failures": [{"reason":
                               f"baseline-failures load failed: {_e}"}]},
                None)
    pairs = doc.get("pairs") if isinstance(doc, dict) else doc
    if not isinstance(pairs, list) \
            or not all(isinstance(x, list) and len(x) == 2
                       and all(isinstance(y, str) for y in x)
                       for x in pairs):
        return ({"tool": "measure.run", "ok": False,
                 "summary": {"error":
                             "baseline-failures must be a JSON "
                             "array of [script, test] pairs (or "
                             "{\"pairs\": [...]}) — bare names are "
                             "identity-ambiguous (§SPEC-064b)"},
                 "failures": [{"reason": "baseline-failures "
                                         "malformed"}]},
                None)
    return None, {(x[0], x[1]) for x in pairs}

def _load_run_recipe(args: argparse.Namespace) -> "tuple[dict | None, dict | None]":
    """recipe 装载与校验（原 cmd_measure_run 头段搬移）。§SPEC-019：
    recipe 校验（输入契约）先于项目根解析，保持既有错误优先级。
    返回 (recipe, error)：error 非 None 即调用方 `cli_envelope._emit` 后终止。"""
    from godot_qa_toolkit.measurement.recipe import verify_recipe

    recipe_path = Path(args.recipe)
    recipe, _e = cli_envelope.read_json_document(recipe_path)
    if _e is not None:
        return None, {"tool": "measure.run", "ok": False,
                      "summary": {"error": f"recipe load failed: {_e}"},
                      "failures": [{"reason": f"recipe load failed: {_e}"}]}
    ok, reason = verify_recipe(recipe)
    if not ok:
        return None, {"tool": "measure.run", "ok": False,
                      "summary": {"error": f"recipe invalid: {reason}"},
                      "failures": [{"reason": f"recipe invalid: {reason}"}]}
    return recipe, None

def _run_measurement_or_emit(args: argparse.Namespace, roots, targets,
                             recipe, probe_keys, baseline_failures,
                             intolerant_config
                             ) -> "tuple[dict | None, str | None, dict | None]":
    """run_measurement 调用 + MeasurementError 信封（原主体 try 块搬移）。
    返回 (report, attribution_out, error)：error 非 None 即调用方 `cli_envelope._emit`
    后终止。"""
    from godot_qa_toolkit.measurement.orchestrator import MeasurementError, run_measurement
    from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError, BudgetWaitTimeoutError

    test_attribution, attribution_out, attribution_causal = (
        _attribution_args(args))
    try:
        report = run_measurement(
            args.project_root, targets, recipe,
            probe_keys=probe_keys, timeout_s=args.timeout,
            evidence_out=getattr(args, "evidence_dir", None),
            scope_roots=[str(r) for r in roots],
            stability_baseline=getattr(args, "stability_baseline", None),
            shard_width=getattr(args, "shard_width", 6),
            gherkin_shards=getattr(args, "gherkin_shards", 4),
            shard_log_dir=getattr(args, "shard_log_dir", None),
            baseline_failures=baseline_failures,
            intolerant_config=intolerant_config,
            gherkin_repeats=getattr(args, "gherkin_repeats", 3),
            test_attribution=test_attribution,
            attribution_out=attribution_out,
            attribution_causal=attribution_causal,
            arms_parallel=bool(getattr(args, "arms_parallel", False)),
            gherkin_adaptive=bool(
                getattr(args, "gherkin_adaptive", False)))
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1802 2B 返修（中 2）：预算异常 except 放最前——直调处理器
        # 预算失败具名信封（exit 1、单 JSON、reason 短码），与
        # map/gherkin/gut run 出口一致（库函数具名上抛语义不变）。
        code = ("budget_wait_timeout"
                if isinstance(e, BudgetWaitTimeoutError)
                else "budget_unavailable")
        return None, None, (
            {"tool": "measure.run", "ok": False,
             "summary": {"error": str(e)},
             "failures": [{"reason": code}]})
    except MeasurementError as e:
        return None, None, (
            {"tool": "measure.run", "ok": False,
             "summary": {"error": str(e), "measurement_error": True},
             "failures": [{"reason": f"measurement_error: {e}"}]})
    return report, attribution_out, None

def _write_measurement_report(report: dict, out_path) -> "dict | None":
    """§SPEC-007 同类收口：测量报告写失败具名信封（带目标路径与原因）；
    自动建父目录的既有行为不变，建目录与写两步的 OSError 都收口
    （Atlas 复核 R1：父目录建不出来时不再裸抛）。"""
    _w_err = cli_envelope.write_json_report(out_path, report, indent=2,
                                            mkdir=True)
    if _w_err is not None:
        return cli_envelope._error_envelope(
            "measure.run",
            f"measurement report write failed: {out_path}: {_w_err}")
    return None

def _disclose_dual_arm_unmeasurable(report: dict) -> None:
    """SEE-1667 D-001：union 未认证但产物可用——stderr 列不可测文件与
    原因（机器信封 stdout 契约不变）。"""
    for u in (report.get("union") or {}).get("unmeasurable") or []:
        print(f"measure: unmeasurable file {u.get('file')}: "
              f"{u.get('reason')}", file=sys.stderr)

def _measure_run_targets(args: argparse.Namespace) -> "tuple[list, list, dict | None]":
    """roots/targets 解析（原 cmd_measure_run 中段搬移）。返回
    (roots, targets, error)：error 非 None 即调用方 `cli_envelope._emit` 后终止。"""
    roots = [Path(r) for r in args.roots]
    targets = _gd_targets_under_roots(roots)
    if not targets:
        return None, None, (
            {"tool": "measure.run", "ok": False,
             "summary": {"error": "no .gd targets under roots"},
             "failures": [{"reason": "no .gd targets"}]})
    return roots, targets, None

def _measure_run_inputs(args: argparse.Namespace) -> "tuple[list | None, object, object, dict | None]":
    """probe_keys 归一 + `--baseline-failures` / `--intolerant-tests`
    装载（原中段搬移）。返回 (probe_keys, baseline_failures,
    intolerant_config, error)：error 非 None 即调用方 `cli_envelope._emit` 后终止。"""
    probe_keys = (args.gherkin_probe_keys or None)
    if probe_keys:
        probe_keys = [k.strip() for k in probe_keys.split(",") if k.strip()]
    _bf_err, baseline_failures = _load_baseline_failures(
        getattr(args, "baseline_failures", None))
    if _bf_err is not None:
        return None, None, None, _bf_err
    from godot_qa_toolkit.measurement.recipe import load_intolerant_config as _lic
    _it_err, intolerant_config = _lic(
        getattr(args, "intolerant_tests", None))
    if _it_err is not None:
        return None, None, None, _it_err
    return probe_keys, baseline_failures, intolerant_config, None

def _measure_run_launch_ready(args: argparse.Namespace) -> "int | None":
    """§SPEC-075/076：拉起任何 Godot 子进程前校验解析结果——不可用即
    领域错误；随后 bootstrap 导入桩。"""
    godot_cmd, godot_ok, godot_reason = cli_preflight._godot_bin_ready(
        Path(args.project_root))
    if not godot_ok:
        return cli_envelope._emit_godot_unavailable("measure.run", godot_cmd, godot_reason)
    return cli_preflight._bootstrap_import_or_contract("measure.run", args)

def cmd_measure_run(args: argparse.Namespace) -> int:
    import time as _time

    from godot_qa_toolkit.measurement.exclusion_face import unmatched_exclusions

    from pathlib import Path as _P

    run_started = _time.time()
    # SEE-1623 M4：负 timeout 此前被接受（两臂瞬间超时）——用法层即拒。
    _num_err = _measure_timeout_arg_error(args)
    if _num_err is not None:
        return cli_envelope._usage_exit(_num_err)
    _causal_err = _measure_causal_arg_error(args)
    if _causal_err is not None:
        return cli_envelope.emit_error('measure.run', _causal_err)
    rc = cli_preflight._apply_godot_bin_or_contract("measure.run", args)
    if rc is not None:
        return rc

    recipe, recipe_err = _load_run_recipe(args)
    if recipe_err is not None:
        return cli_envelope._emit(recipe_err)
    # §SPEC-019：recipe 校验（输入契约）先于项目根解析，保持既有错误优先级。
    rc = cli_preflight._resolve_project_root_or_contract(
        "measure.run", args, target=(args.roots[0] if args.roots else None))
    if rc is not None:
        return rc
    roots, targets, targets_err = _measure_run_targets(args)
    if targets_err is not None:
        return cli_envelope._emit(targets_err)
    probe_keys, baseline_failures, intolerant_config, inputs_err = (
        _measure_run_inputs(args))
    if inputs_err is not None:
        return cli_envelope._emit(inputs_err)
    rc = _measure_run_launch_ready(args)
    if rc is not None:
        return rc
    report, attribution_out, meas_err = _run_measurement_or_emit(
        args, roots, targets, recipe, probe_keys, baseline_failures,
        intolerant_config)
    if meas_err is not None:
        return cli_envelope._emit(meas_err)
    out_path = _P(args.out)
    # SEE-1811 §SPEC-023：落盘 measurement-report/3 顶层键面不变——orchestrator
    # 挂的 perf 块经 perf 登记单点投影进 CLI summary（_emit 追加在末键，与
    # 旧处理器手工赋值同位同值），滤除副本用于写盘与摘要组装。
    report = {k: v for k, v in report.items() if k != "perf"}
    write_err = _write_measurement_report(report, out_path)
    if write_err is not None:
        return cli_envelope._emit(write_err)
    attribution_usable = _attribution_usable(
        attribution_out, run_started, project_root=args.project_root)
    summary, ok = _measure_run_summary(report, attribution_out,
                                       attribution_usable)
    unmatched = unmatched_exclusions(args.project_root, recipe)
    summary["unmatched_exclusions"] = unmatched
    if unmatched:
        cli_envelope.print_unmatched_exclusions("measure run", unmatched)
    if ok and summary.get("exit_semantics") == \
            "artifacts_usable_union_uncertified_dual_arm":
        _disclose_dual_arm_unmeasurable(report)
    return cli_envelope._emit({"tool": "measure.run", "ok": ok, "summary": summary,
                  "failures": ([] if ok else
                               [{"reason": "union invalid or arms invalid"}])})


# ── SEE-1772 §SPEC-006：measure 配方一族并入（suite/diagnose 与两个
# 诊断辅助、目标枚举辅助）——suite 生成配方（会拉起一次 godot --version
# 探测版本），run 与 diagnose 消费配方并拉起测量；两者共享“配方 + roots”
# 输入契约与 verify_recipe。门序为外部行为，逐字保留，不抽公共前置段。

def cmd_measure_suite(args: argparse.Namespace) -> int:
    from godot_qa_toolkit.measurement.exclusion_face import unmatched_exclusions
    from godot_qa_toolkit.measurement.recipe import build_recipe

    rc = cli_preflight._resolve_project_root_or_contract("measure.suite", args)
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
            return cli_envelope.emit_error('measure.suite', error)
        exclusions.append({"scope": scope, "entry": entry, "reason": reason})
    recipe, error = build_recipe(
        args.project_root, exclusions=exclusions,
    )
    if error is not None:
        return cli_envelope.emit_error('measure.suite', error)
    out_path = Path(args.out)
    _w_err = cli_envelope.write_json_report(out_path, recipe, indent=2,
                                            trailing_newline=True)
    if _w_err is not None:
        # §SPEC-001（B-BUG-001）：--out 写失败具名信封（带目标路径与原因），
        # 不再裸 FileNotFoundError；不自动建目录。
        return cli_envelope._emit(cli_envelope._error_envelope(
            "measure.suite", f"recipe write failed: {out_path}: {_w_err}"))
    unmatched = unmatched_exclusions(args.project_root, recipe)
    if unmatched:
        cli_envelope.print_unmatched_exclusions("measure suite", unmatched)
    return cli_envelope._emit({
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
    """薄委托（SEE-1772 §SPEC-007 I15）：门判定域在
    measurement.diagnose.diagnose_gate——保留模块级 patch 缝。"""
    from godot_qa_toolkit.measurement.diagnose import diagnose_gate
    return diagnose_gate(report)

def cmd_measure_diagnose(args: argparse.Namespace) -> int:
    """§SPEC-048 diagnostic-only gherkin 计时模式。"""
    import json as _json

    from pathlib import Path as _P

    from godot_qa_toolkit.measurement.diagnose import (
        MeasurementError,
        run_measurement_diagnose,
    )
    from godot_qa_toolkit.measurement.recipe import verify_recipe

    rc = cli_preflight._resolve_project_root_or_contract(
        "measure.diagnose", args,
        target=(args.roots[0] if getattr(args, "roots", None) else None))
    if rc is not None:
        return rc

    rc = cli_preflight._apply_godot_bin_or_contract("measure.diagnose", args)
    if rc is not None:
        return rc

    # §SPEC-075/076：拉起任何 Godot 子进程前校验解析结果——不可用即领域错误
    godot_cmd, godot_ok, godot_reason = cli_preflight._godot_bin_ready(_P(args.project_root))
    if not godot_ok:
        return cli_envelope._emit_godot_unavailable("measure.diagnose", godot_cmd,
                                       godot_reason)

    recipe_path = _P(args.recipe)
    try:
        recipe = _json.loads(recipe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return cli_envelope.emit_error('measure.diagnose', f'recipe load failed: {e}')
    ok, reason = verify_recipe(recipe)
    if not ok:
        return cli_envelope.emit_error('measure.diagnose', f'recipe invalid: {reason}')
    targets = _gd_targets_under_roots([_P(r) for r in args.roots])
    if not targets:
        return cli_envelope._emit({"tool": "measure.diagnose", "ok": False,
                      "summary": {"error": "no .gd targets under roots"},
                      "failures": [{"reason": "no .gd targets"}]})
    keys = [k.strip() for k in args.features.split(",") if k.strip()]
    from godot_qa_toolkit.gutexec.perf import BudgetUnavailableError, BudgetWaitTimeoutError
    try:
        report = run_measurement_diagnose(
            args.project_root, targets, recipe, keys,
            timeout_s=args.timeout, progress_out=args.out)
    except (BudgetWaitTimeoutError, BudgetUnavailableError) as e:
        # SEE-1802 2B 返修（中 2）：预算异常 except 放最前——直调处理器
        # 预算失败具名信封（exit 1、单 JSON、reason 短码）。
        code = ("budget_wait_timeout"
                if isinstance(e, BudgetWaitTimeoutError)
                else "budget_unavailable")
        return cli_envelope._emit({"tool": "measure.diagnose",
                                   "ok": False,
                                   "summary": {"error": str(e)},
                                   "failures": [{"reason": code}]})
    except MeasurementError as e:
        return cli_envelope.emit_error('measure.diagnose', str(e))
    _d_err = cli_envelope.write_json_report(args.out, report, indent=1,
                                            trailing_newline=True)
    if _d_err is not None:
        e = _d_err
        # §SPEC-007 同类收口：诊断报告写失败具名信封（带目标路径与原因）。
        return cli_envelope._emit(cli_envelope._error_envelope(
            "measure.diagnose",
            f"diagnostic report write failed: {args.out}: {e}"))
    ok, failures = _diagnose_gate(report)
    return cli_envelope._emit({"tool": "measure.diagnose", "ok": ok,
                  "summary": _diagnose_summary(report), "failures": failures})

def _gd_targets_under_roots(roots: list[Path]) -> list[str]:
    """SEE-1772 §SPEC-007 I2：枚举收口 source_io.enumerate_gd_files；
    本包装为既有 patch 缝保留（同名委托）。"""
    from godot_qa_toolkit.source_io import enumerate_gd_files
    return enumerate_gd_files(roots)
