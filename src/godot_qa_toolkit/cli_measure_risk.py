"""SEE-1772 §SPEC-001：measure risk 域 handler。

从 cli.py 抽出：目标路径与全集预检、性能输入装载、地图预热、报告
持久化与错误门、cmd_measure_risk。共享契约经 ``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

from pathlib import Path

import argparse

from .source_io import anchor_targets_to_project_root
import sys

import json

from . import cli_envelope, cli_preflight


def _risk_targets_outside_map_universe(project_root: str,
                                       paths: list) -> "tuple[list[str], list[str]]":
    """SEE-1667 B-BUG-013：risk 目标里落在地图宇宙之外的 rel 路径，
    返回 (outside, non_production)——non_production ⊆ outside，按
    classify.gd_universe 分类（重建不可能纳入的目标，指引必须直说）。

    地图读取走契约只读视图（定案 22：map 模块之外不裸读/自行查路径；
    SEE-1654 S6 结构钉）；无图 / 不新鲜 → 宇宙 = classify.gd_universe
    （即建图/续新将纳入的生产面），不抢在既有 warm-up 具名链之前下判。
    范围规则不可读时返回空（同上）。"""
    from .measurement.classify import ScopeError, gd_universe
    from .map_errors import MapContractError
    from .attrmap.map_read import view as _map_view
    from .mutation.truth_select import outside_production_universe

    root = Path(project_root).resolve()
    rels: list[str] = []
    for p in paths:
        ap = Path(p).resolve()
        try:
            rels.append(ap.relative_to(root).as_posix())
        except ValueError:
            rels.append(ap.as_posix())
    try:
        mv = _map_view(str(root))
        universe = set(mv.doc.get("file_sha256") or {})
    except MapContractError:
        try:
            universe = {u.removeprefix("res://")
                        for u in gd_universe(root)}
        except ScopeError:
            return [], []
    outside = [rel for rel in rels if rel not in universe]
    if not outside:
        return [], []
    # 预检复用 truth_select 的生产宇宙判定（R-BUG-7 通道同一出处）：
    # 同为 classify.gd_universe；ScopeError 保守按宇宙内（non_production
    # 不含该目标），与原双段式 scope 计算逐点等价。
    non_production = [rel for rel in outside
                      if outside_production_universe(str(root), rel)]
    return outside, non_production

def _load_performance_input(args: argparse.Namespace) -> tuple:
    """SEE-1623 H6：坏 JSON / 不可读 performance 文件转结构化信封——原始
    JSONDecodeError/OSError traceback 即工具崩溃形态（§5 exit 1 判定失败；
    stdout 恒有 JSON）。

    返回 (error_payload, performance_input)：error_payload 非 None 即调用方
    `cli_envelope._emit` 后终止；未请求 performance 文件时两者皆 None。"""
    if not args.performance_file:
        return None, None
    # SEE-1772 §SPEC-007 I8：形态不合此处的 reason_detail 带
    # type(e).__name__（简单 read_json_document 的 str(e) 不含），此站
    # 保留原 try/except 不收（inventory I8 处置列的"装载 6 处"此站豁免）。
    try:
        return None, json.loads(
            Path(args.performance_file).read_text(encoding="utf-8")
        )
    except (json.JSONDecodeError, OSError) as e:
        return ({
            "tool": "measure.risk",
            "ok": False,
            "summary": {
                "error": (f"performance file not usable: "
                          f"{args.performance_file}"),
                "reason": "performance_file_unparseable",
                "reason_detail": f"{type(e).__name__}: {e}",
                "suggested_action": (
                    "pass a JSON file written by a prior measure risk "
                    "report (performance block); check the path is readable"),
            },
            "failures": [{"reason": "performance_file_unparseable: "
                                    f"{type(e).__name__}: {e}"}],
        }), None

def _risk_core_tests_error(args: argparse.Namespace) -> str | None:
    """SEE-1769 §SPEC-011：生效的 `--core-tests` 路径必须存在且为目录
    （显式值或默认 `res://tests/unit/`）；`--skip-measure` 不测量故不校验。"""
    if getattr(args, "skip_measure", False):
        return None
    core = getattr(args, "core_tests", None)
    if core is None:
        core = "res://tests/unit/"
    text = str(core)
    if not text.strip():
        return ("measure risk: --core-tests path is empty — pass an existing "
                "GUT test directory via --core-tests")
    if text.startswith("res://"):
        rel = text[len("res://"):].lstrip("/")
        resolved = Path(args.project_root) / rel
    else:
        p = Path(text)
        resolved = p if p.is_absolute() else Path(args.project_root) / p
    if not resolved.is_dir():
        return (
            f"measure risk: --core-tests path does not exist: {text} "
            f"(resolved to {resolved}) — pass an existing GUT test "
            "directory via --core-tests (e.g. --core-tests "
            "res://tests/unit/)"
        )
    return None

def _risk_target_paths(args: argparse.Namespace) -> "tuple[list, dict | None]":
    """§SPEC-019/021：与 mutation/coverage 同口径——相对路径锚定项目根，
    不再按调用方 CWD 解析（同一写法在不同 CWD 下结果一致）。
    返回 (paths, missing_error)：missing_error 非 None 即调用方 `cli_envelope._emit`
    后终止。"""
    # SEE-1772 §SPEC-007 I9：锚定口径改调 source_io 公开原语（相对锚定
    # 项目根、绝对直过——与 mutation/coverage 同一实现）。
    paths = [Path(x) for x in anchor_targets_to_project_root(
        args.files, args.project_root)]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        return None, (
            {
                "tool": "measure.risk",
                "ok": False,
                "summary": {"error": f"target files not found: {missing}"},
                "failures": [{"reason": f"target files not found: {missing}"}],
            }
        )
    return paths, None

def _risk_universe_precheck(args: argparse.Namespace,
                            paths: list) -> "int | None":
    """SEE-1667 B-BUG-013：地图宇宙外目标在任何车道与 warm-up 之前具名
    失败（crap.md 的 target_not_in_map_universe 语义 + 重建指引；修前
    经 CoverageMappingError → tool_chain_gap 静默 ok=true，且越界文件
    还进 warm-up 烧 GUT 腿）。--skip-measure 与 mode=off 不走本预检。"""
    if args.skip_measure:
        return None
    from .attrmap.map_source import mode as _map_mode

    if _map_mode() == "off":
        return None
    outside, non_production = _risk_targets_outside_map_universe(
        args.project_root, paths)
    if not outside:
        return None
    # 复核第二批顺手项：全部越界目标都属非生产时，重建按构造无用——
    # suggested_action 不再以 rebuild 开头；action 与 head 单点合成，
    # 不再做前缀切片。
    if non_production and set(non_production) == set(outside):
        action = ("these are non-production files "
                  "(tests/non-production per scope rules); pass "
                  "production .gd targets")
    else:
        action = ("pass production .gd targets or "
                  "rebuild the map (`gqt measure map-update`)")
    head = f"{outside} — {action}"
    msg = "measure risk target_not_in_map_universe: " + head
    print(msg, file=sys.stderr)
    return cli_envelope._emit({
        "tool": "measure.risk", "ok": False,
        "summary": {
            "error": msg,
            "reason": "target_not_in_map_universe",
            "reason_detail": (
                "the attribution map does not bind these "
                "files (universe = production .gd per "
                ".gqt-scope.json rules / gutconfig face); "
                "measurement lanes would misroute them to "
                "tool_chain_gap"),
            "suggested_action": head + (
                " — rebuilding cannot include the "
                "non-production files "
                f"{non_production}: pass production .gd "
                "targets instead"
                if non_production and
                set(non_production) != set(outside) else ""),
            "targets_outside_universe": outside,
            **({"targets_non_production": non_production}
               if non_production else {}),
        },
        "failures": [{"reason":
                      "target_not_in_map_universe: "
                      + ", ".join(outside)}],
    })

def _measure_risk_map_warmup(project_root: str, files: list[str],
                             outcome_sink: "list | None" = None) -> None:
    """measure risk 首触预温（§SPEC-035/S1：map 维护只经契约 refresh——
    建图宇宙 = 范围规则生产全集；off 模式不触碰 map，既有 off 语义不变）。
    失败以具名异常原样上抛，由调用方转具名 JSON（台账留痕在续新链内）。
    SEE-1772 §SPEC-007 I5：实现收口 map_disclosure.warm_map_if_enabled
    公开单源（do_prewarm=False、timeout_s=None；SEE-1811 CR1b R1 起
    outcome_sink 透传，供上层把续新 outcome["perf"] 投影进信封）。"""
    from .attrmap.map_disclosure import warm_map_if_enabled
    warm_map_if_enabled(project_root, files, outcome_sink=outcome_sink)



def _risk_report_persist(report: dict, report_path) -> "int | None":
    """§SPEC-021：可选 JSON 文件报告写入失败必须非零披露（不静默/不裸
    traceback）；stdout 契约不变，仅把失败转成统一信封。"""
    _w_err = cli_envelope.write_json_report(report_path, report,
                                            trailing_newline=True)
    if _w_err is not None:
        return cli_envelope.emit_error(
            'measure.risk', f"report write failed: {report_path}: {_w_err}")
    return None

def _risk_gen_error_gate(args: argparse.Namespace,
                         report_path) -> "int | None":
    """SEE-1605 §SPEC-002：auto 生成/重建失败时禁止假 `ok:true`——报告仍
    落盘供诊断，但 CLI 信封具名失败并退出非零。台账是生成是否成功的唯一
    出处（显式 map/mode=off/warmed 复用不产生 generate/rebuild 事件，
    skip-measure 不消费映射，均不受影响）。"""
    if args.skip_measure:
        return None
    from .attrmap.map_source import ledger
    gen_error = next(
        (e.get("error") or "attribution map auto-generation failed"
         for e in ledger()["events"]
         if e.get("action") in ("generate", "rebuild")
         and not e.get("ok", False)),
        None)
    if gen_error is None:
        return None
    # §SPEC-009：同上——运行后台账翻转出口的 stderr 同步披露。
    msg = (f"attribution map auto-generation failed: {gen_error}; "
           f"coverage lanes are run_error — see {report_path}")
    print(msg, file=sys.stderr)
    return cli_envelope._emit({"tool": "measure.risk", "ok": False,
                  "summary": {"error": msg,
                              "report": str(report_path)},
                  "failures": [{"reason": msg}]})

def cmd_measure_risk(args: argparse.Namespace) -> int:
    from .risk.shadow import run_shadow_from_paths

    early = cli_preflight._apply_godot_bin_or_contract("measure.risk", args)
    if early is not None:
        return early
    rc = cli_preflight._resolve_project_root_or_contract(
        "measure.risk", args, target=(args.files[0] if args.files else None))
    if rc is not None:
        return rc
    paths, missing_err = _risk_target_paths(args)
    if missing_err is not None:
        return cli_envelope._emit(missing_err)
    _perf_err, performance_input = _load_performance_input(args)
    if _perf_err is not None:
        return cli_envelope._emit(_perf_err)
    from .risk.shadow import PerformanceInputError, validate_performance_input
    try:
        validate_performance_input(performance_input)
    except PerformanceInputError as e:
        # §SPEC-003（B-BUG-011）：退役键 / 非对象与同参数的非 JSON 失败
        # 同位具名拒绝（早于 map 预温与任何测量车道），fail-loud 保留。
        return cli_envelope._emit(cli_envelope._error_envelope("measure.risk", str(e)))
    rc = _risk_universe_precheck(args, paths)
    if rc is not None:
        return rc
    core_err = _risk_core_tests_error(args)
    if core_err is not None:
        print(core_err, file=sys.stderr)
        return cli_envelope.emit_error('measure.risk', core_err)
    _renewed: list = []
    rc = _risk_map_warmup(args, paths, outcome_sink=_renewed)
    if rc is not None:
        return rc
    report = run_shadow_from_paths(
        paths=paths,
        project_root=args.project_root,
        core_tests=args.core_tests,
        full_tests=args.full_tests,
        skip_measure=args.skip_measure,
        performance_input=performance_input,
    )
    report_path = Path(args.report)
    rc = _risk_report_persist(report, report_path)
    if rc is not None:
        return rc
    rc = _risk_gen_error_gate(args, report_path)
    if rc is not None:
        return rc
    scored = report["ranking"]["top"]
    eligible_files = report["confidence"]["sample_files"]
    negative_files = report["confidence"]["negative_files"]
    # SEE-1667 D-002（Owner 2026-12-02 默认裁决）：测量模式下没有任何
    # 合格文件（eligible==0 且 negative>0）不得静默 ok=true——报告仍
    # 落盘供诊断，信封具名失败 exit 1、stderr 同步；--skip-measure
    # 静态干跑只披露、不改退出码（该形态不走此分支上方 warm-up，且
    # eligible 语义为静态资格，直接按本判据在 skip 分支前放行）。"""
    if not args.skip_measure and eligible_files == 0 and negative_files > 0:
        msg = ("measure risk: no eligible files in measurement mode "
               f"({negative_files} negative file(s) routed to gap lanes — "
               f"see report {report_path})")
        print(msg, file=sys.stderr)
        return cli_envelope._emit({
            "tool": "measure.risk",
            "ok": False,
            "summary": {
                "report": str(report_path),
                "error": msg,
                "reason": "no_eligible_files",
                "evidence_level": "exploratory",
                "diagnostic_only": True,
                "dynamic_cache": False,
                "records": len(report["records"]),
                "scored": len(scored),
                "unknown_share": report["unknown"]["share"],
                "eligible_files": eligible_files,
                "negative_files": negative_files,
            },
            "failures": [{"reason": msg}],
        })
    _env = {
        "tool": "measure.risk",
        "ok": True,
        "summary": {
            "report": str(report_path),
            "evidence_level": "exploratory",
            "diagnostic_only": True,
            "dynamic_cache": False,
            "records": len(report["records"]),
            "scored": len(scored),
            "unknown_share": report["unknown"]["share"],
            "eligible_files": eligible_files,
            "negative_files": negative_files,
        },
        "failures": [],
    }
    # SEE-1811 CR1b R1：发生续新且 outcome 带 perf → 纯 dict 投影进
    # stdout 信封 summary.perf（零新 ask/租约；未续新/无 perf 不加键；
    # 已有 perf 不覆盖；落盘报告为 report 独立 dict，无 perf 渗入）。
    _perf_block = next(
        (_o.get("perf") for _o in _renewed
         if isinstance(_o, dict) and _o.get("perf")), None)
    if _perf_block is not None:
        _env["summary"].setdefault("perf", _perf_block)
    return cli_envelope._emit(_env)


def _risk_map_warmup(args: argparse.Namespace, paths: list,
                     outcome_sink: "list | None" = None) -> "int | None":
    """SEE-1605 §SPEC-001：首触 auto 生成须一次覆盖全部请求文件的首层目录——
    逐车道各自续新只绑定当前文件目录，跨目录文件会退化为逐车道增量
    （virgin 上即 QA 实测的静默落空）。预温（契约 refresh）生成失败 =
    本轮测量面不可用，具名中止（台账已留痕），不带病进入车道循环。"""
    if args.skip_measure:
        return None
    from .map_errors import MapContractError
    from .attrmap.map_source import (MutationSelectionError,
                                     SelectionError)
    from .attrmap.verdict_source import BaselineSourceError
    try:
        _measure_risk_map_warmup(args.project_root,
                                 [str(p) for p in paths],
                                 outcome_sink=outcome_sink)
    except (MutationSelectionError, SelectionError, MapContractError,
            BaselineSourceError) as e:
        # §SPEC-009：具名原因同步走 stderr 披露，不得以空 stderr 仅留
        # 机器信封（stdout JSON 契约不变）。
        msg = (f"attribution map auto-generation failed: {e}; "
               "aborting before measurement lanes")
        print(msg, file=sys.stderr)
        return cli_envelope.emit_error('measure.risk', msg)
    return None
