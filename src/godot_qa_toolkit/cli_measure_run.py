"""SEE-1772 §SPEC-001：measure run 判定域 handler。

从 cli.py 抽出：双臂报告判定、attribution 可用性、基线/不耐受配置
装载、recipe 装载、测量执行与报告写入、cmd_measure_run。共享契约经
``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

import sys

import argparse

import json

from pathlib import Path

from . import cli_envelope, cli_preflight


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
    """行映射可用性（A22 中央校验）：schema/臂执行证据/目标文件绑定/
    recipe 全部一致才算可用（定案 21：增量不可用的拒绝门作废）。

    union 不可认证 ≠ 产物不可用——陈旧产物不得冒充本轮可用证据。
    """
    if not attribution_out:
        return False
    import json as _json
    from pathlib import Path as _P

    try:
        from .measurement.recipe import build_recipe, recipe_hash as _raw_hash
        from .mutation.truth_select import arms_valid
        map_file = _P(attribution_out)
        doc = _json.loads(map_file.read_text(encoding="utf-8"))
        # 中央校验 1：臂执行完整性（probes/bundles/pairs）
        if not arms_valid(doc.get("arms_state") or {}):
            return False
        # project_root 由调用侧显式传入（--attribution-out/--out 可指到
        # 仓库外，路径算术猜根会把校验错归因为 recipe 漂移）。
        root = _P(project_root) if project_root \
            else _P(attribution_out).parent.parent
        # 中央校验 3：recipe 一致（当前树可复算同一 pristine 哈希）。
        if doc.get("recipe_hash_pristine"):
            recipe, error = build_recipe(root)
            if error is not None:
                return False
            # C3-R22（D3）：pristine 复算与 `_fresh_recipe_hash`/orchestrator
            # 同口径——剥离 toolchain（环境无关的磁盘树面）。
            if _raw_hash({k: v for k, v in recipe.items()
                          if k not in ("recipe_hash", "toolchain")}) != \
                    doc.get("recipe_hash_pristine"):
                return False
        # C3-R23（R1）：中央校验 3b——工具链面（存储注入域哈希 vs 现算）
        # 与新鲜度入口同一现算口径；漂移 = Godot/GUT/gqt 版本或 bin 指向
        # 变化，陈旧产物不得冒充本轮可用证据。
        stored_report = doc.get("report_recipe_hash")
        if isinstance(stored_report, str) and stored_report:
            from .mutation.truth_select import current_report_recipe_hash
            if current_report_recipe_hash(str(root)) != stored_report:
                return False
        # 中央校验 4：本轮时间锚（映射文件不早于本轮开始——替代原 mtime
        # 单点判新，仍保留防止上轮产物冒充）
        return map_file.stat().st_mtime >= run_started - 1.0
    except (OSError, ValueError):
        return False

def _acceptance_paused_single_arm(report: dict) -> bool:
    """SEE-1623 H4-A（Owner 2026-11-23 裁决 A）：暂停期间单臂可用判定。

    gherkin_arm 暂停披露在场 且 gut_full 臂 state=valid（臂门控已覆盖
    new_failures/超时/run_error/空测试面等 invalid 原因）→ 单臂可用。
    恢复双臂运行时无该披露 → 恒 False（回到 union 认证语义）。"""
    if not isinstance(report.get("gherkin_arm"), str):
        return False
    arms = report.get("arms") or []
    gut = next((a for a in arms
                if isinstance(a, dict) and a.get("arm") == "gut_full"), None)
    return bool(gut and gut.get("state") == "valid")

def _all_arms_valid(report: dict) -> bool:
    """每个在场臂 state=valid（arm 门控已覆盖 new_failures/超时/
    run_error/空测试面等 invalid 原因）；无 arms 块 = 无正面证据 → False。"""
    arms = report.get("arms") or []
    entries = [a for a in arms if isinstance(a, dict) and a.get("state")]
    return bool(entries) and all(a.get("state") == "valid" for a in entries)

def _dual_arm_uncertified(report: dict, attribution_out,
                          attribution_usable: bool) -> bool:
    """SEE-1667 D-001（Owner 2026-12-02 默认裁决）：默认双臂普通 run 的
    「产物可用但 union 未认证」档——两臂 valid、可测子集非空且全有效、
    union 因 vacuous / no_probe_fired 文件未认证、无归属请求。单臂暂停
    路径（single_arm_usable_gherkin_paused）与归属路径
    （artifacts_usable_union_uncertified）优先，零变化。"""
    if attribution_out is not None or attribution_usable:
        return False
    union = report.get("union") or {}
    measurable = union.get("measurable") or {}
    unmeasurable = union.get("unmeasurable") or []
    return (not union_certified(report)
            and _all_arms_valid(report)
            and bool(measurable.get("files"))
            and bool(measurable.get("all_valid"))
            and bool(unmeasurable))

def union_certified(report: dict) -> bool:
    return bool(report.get("ok"))

def _measure_run_summary(report: dict, attribution_out,
                         attribution_usable: bool) -> tuple[dict, bool]:
    """measure run 摘要 + 退出判定：区分映射可用与 union 未认证。

    SEE-1623 H4-A（Owner 裁决 A）：acceptance 暂停期间普通 run（无
    --test-attribution，即 attribution_out 缺省）按单臂可用语义——
    gut_full 有效且通过 → ok=true / exit 0、certification=uncertified、
    exit_semantics=single_arm_usable_gherkin_paused（保留
    gherkin_arm 暂停披露）；gut_full 无效/失败仍 failed / exit 1。
    归属路径（--test-attribution）与恢复双臂路径语义零变化。
    SEE-1667 D-001（Owner 2026-12-02 默认裁决）：普通 run 两臂 valid、
    可测子集全有效、只是合并结果因不可测文件未认证 → exit 0、
    exit_semantics=artifacts_usable_union_uncertified_dual_arm、
    certification=uncertified，stderr 由 cmd_measure_run 列不可测文件
    与原因；臂 invalid 等真失败仍 failed / exit 1。"""
    certified = union_certified(report)
    single_arm_usable = (attribution_out is None and not certified
                         and not attribution_usable
                         and _acceptance_paused_single_arm(report))
    dual_arm_uncertified = (not certified and not single_arm_usable
                            and _dual_arm_uncertified(report, attribution_out,
                                                      attribution_usable))
    if certified:
        certification, exit_semantics, ok = (
            "certified", "certified", True)
    elif single_arm_usable:
        certification, exit_semantics, ok = (
            "uncertified", "single_arm_usable_gherkin_paused", True)
    elif dual_arm_uncertified:
        certification, exit_semantics, ok = (
            "uncertified", "artifacts_usable_union_uncertified_dual_arm",
            True)
    elif attribution_usable:
        certification, exit_semantics, ok = (
            "uncertified", "artifacts_usable_union_uncertified", True)
    else:
        certification, exit_semantics, ok = ("unusable", "failed", False)
    summary = dict(report)
    summary.update({
        "certification": certification,
        "union_certified": certified,
        "attribution_usable": attribution_usable,
        "exit_semantics": exit_semantics,
    })
    if attribution_out:
        summary["attribution_map"] = str(attribution_out)
    return summary, ok

def _load_baseline_failures(bf_path) -> tuple:
    """§SPEC-064b：`--baseline-failures` 装载与形态校验（自 cmd_measure_run
    原样搬移）。返回 (error_payload, pairs)：error_payload 非 None 即调用方
    `cli_envelope._emit` 后终止；未请求时两者皆 None。"""
    if not bf_path:
        return None, None
    try:
        doc = json.loads(Path(bf_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return ({"tool": "measure.run", "ok": False,
                 "summary": {"error": f"baseline-failures load failed: {e}"},
                 "failures": [{"reason":
                               f"baseline-failures load failed: {e}"}]},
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
    from .measurement.recipe import verify_recipe

    recipe_path = Path(args.recipe)
    try:
        recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, {"tool": "measure.run", "ok": False,
                      "summary": {"error": f"recipe load failed: {e}"},
                      "failures": [{"reason": f"recipe load failed: {e}"}]}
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
    from .measurement.orchestrator import MeasurementError, run_measurement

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
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    except OSError as e:
        return cli_envelope._error_envelope(
            "measure.run",
            f"measurement report write failed: {out_path}: {e}")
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
    from .measurement.orchestrator import load_intolerant_config as _lic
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

    from .measurement.exclusion_face import unmatched_exclusions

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
        print(f"measure run: unmatched gut_dir exclusion(s): {unmatched}",
              file=sys.stderr)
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
    from .measurement.exclusion_face import unmatched_exclusions
    from .measurement.recipe import build_recipe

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
    try:
        out_path.write_text(
            json.dumps(recipe, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )
    except OSError as e:
        # §SPEC-001（B-BUG-001）：--out 写失败具名信封（带目标路径与原因），
        # 不再裸 FileNotFoundError；不自动建目录。
        return cli_envelope._emit(cli_envelope._error_envelope(
            "measure.suite", f"recipe write failed: {out_path}: {e}"))
    unmatched = unmatched_exclusions(args.project_root, recipe)
    if unmatched:
        print(f"measure suite: unmatched gut_dir exclusion(s): "
              f"{unmatched}", file=sys.stderr)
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
    try:
        report = run_measurement_diagnose(
            args.project_root, targets, recipe, keys,
            timeout_s=args.timeout, progress_out=args.out)
    except MeasurementError as e:
        return cli_envelope.emit_error('measure.diagnose', str(e))
    try:
        _P(args.out).write_text(
            _json.dumps(report, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
    except OSError as e:
        # §SPEC-007 同类收口：诊断报告写失败具名信封（带目标路径与原因）。
        return cli_envelope._emit(cli_envelope._error_envelope(
            "measure.diagnose",
            f"diagnostic report write failed: {args.out}: {e}"))
    ok, failures = _diagnose_gate(report)
    return cli_envelope._emit({"tool": "measure.diagnose", "ok": ok,
                  "summary": _diagnose_summary(report), "failures": failures})

def _gd_targets_under_roots(roots: list[Path]) -> list[str]:
    """SEE-1772 §SPEC-007 I2：枚举收口 measurement.enumerate_gd_files；
    本包装为既有 patch 缝保留（同名委托）。"""
    from .measurement.orchestrator import enumerate_gd_files
    return enumerate_gd_files(roots)
