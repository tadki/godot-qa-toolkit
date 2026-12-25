"""SEE-1772 §SPEC-006：`measure coverage` 单命令模块。

门梯独有（先 godot-bin，Godot 就绪才做导入引导，单文件目标），按分组
规则单独成模块；`_lark_unexpected_input` 只有本模块使用，归此。共享契约
面经 ``cli_preflight.X`` 晚绑定。"""

from __future__ import annotations

import argparse

from . import cli_envelope, cli_preflight

def cmd_measure_coverage(args: argparse.Namespace) -> int:
    from .coverage.runner import run_coverage

    # §SPEC-1525-001/002：godot-bin 覆盖先行——映射构建/增量仍需要 Godot
    # （新鲜投影不启动进程时可无执行成本，但构建阶段必须能解析二进制）。
    early = cli_preflight._apply_godot_bin_or_contract("measure.coverage", args)
    if early is not None:
        return early
    rc = cli_preflight._resolve_project_root_or_contract("measure.coverage", args,
                                           target=getattr(args, "file", None))
    if rc is not None:
        return rc
    from .coverage.evidence import prune_sinks as _prune
    from pathlib import Path as _P

    if not getattr(args, "prune_sinks", None) and not args.file:
        return cli_envelope._emit({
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
        return cli_envelope._emit(result)
    from .gutexec.engine import BinaryConfigError
    # 缺 godot 时不预导入（新鲜投影不需要）；映射缺失/失效时构建阶段会
    # fail-loud（BinaryConfigError 由下方领域 JSON 出口收口）。
    _gcmd, _gok, _greason = cli_preflight._godot_bin_ready(_P(args.project_root))
    if _gok:
        rc = cli_preflight._bootstrap_import_or_contract("measure.coverage", args)
        if rc is not None:
            return rc
    # §SPEC-005 P4a：显式 prepare_fn 注入——映射缺失/过期时的续新委托
    # `attrmap.map_contract.refresh`（组合适配：签名与 mapping 侧调用
    # 一致；coverage 只读域不再自行 import map_contract）。
    # SEE-1811 CR1b R1：闭包捕获续新 outcome（其 perf 为当次续新计划
    # 披露），成功后纯 dict 投影进 stdout 信封 summary.perf。
    from .attrmap.map_contract import refresh as _map_refresh
    _renewed: list = []

    def _prepare_capture(*a, **k):
        _out = _map_refresh(*a, **k)
        _renewed.append(_out)
        return _out

    try:
        result = run_coverage(
            file_path=args.file,
            project_root=args.project_root,
            min_percent=args.min_percent,
            timeout_s=getattr(args, "timeout", None),
            tests_glob=args.tests,
            evidence_out=getattr(args, "evidence_out", None),
            prepare_fn=_prepare_capture,
        )
    except BinaryConfigError as e:
        return cli_envelope.emit_error('measure.coverage', str(e))
    except FileNotFoundError as e:
        result = {
            "tool": "measure.coverage",
            "ok": False,
            "summary": {"file": args.file, "error": str(e)},
            "failures": [{"reason": str(e)}],
        }
    except _lark_unexpected_input() as e:
        # SEE-1623 H6：非 .gd 目标 / 畸形 .gd 的解析异常转结构化信封——
        # stdout 恒有 JSON、零 traceback 泄漏（§5：判定侧输入畸形 =
        # 判定失败 exit 1，不是用法错误 exit 2）。
        return cli_envelope._emit({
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
    # SEE-1811 CR1b R1：发生续新且 outcome 带 perf → 纯 dict 投影进
    # stdout 信封 summary.perf（零新 ask/租约；未续新/无 perf 不加键；
    # 已有 perf 不覆盖；落盘报告由 run_coverage 自写，不经此 dict）。
    if result.get("ok") and isinstance(result.get("summary"), dict):
        _perf_block = next(
            (_o.get("perf") for _o in _renewed
             if isinstance(_o, dict) and _o.get("perf")), None)
        if _perf_block is not None:
            result["summary"].setdefault("perf", _perf_block)
    return cli_envelope._emit(result)


def _lark_unexpected_input() -> "tuple[type, ...]":
    """lark 解析异常族（UnexpectedCharacters/UnexpectedToken 的公共基类）。

    延迟导入保持 §SPEC-114 最小 CI 面（gdtoolkit/lark 缺席环境不因本
    except 分支收集失败）。"""
    from lark.exceptions import UnexpectedInput
    return (UnexpectedInput,)
