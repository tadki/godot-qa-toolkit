"""SEE-1772 §SPEC-006：家族唯一的 stdout JSON 写出口与规范失败信封。

_emit 是唯一把 JSON 写到 stdout 的地方；emit_error/_error_envelope 是
规范失败形态的构造与输出出口（键序与键集见 _error_envelope）。
_usage_exit 提供用法错误的统一退出码。其余模块只能调用本模块，
不得直接写 stdout（边界 lint 钉住，stderr 提示不在限制内）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

def _emit_godot_unavailable(tool: str, cmd: str, reason: str = "") -> int:
    detail = f": {reason}" if reason else ""
    return _emit({"tool": tool, "ok": False,
                  "summary": {"error": f"godot binary not found or not "
                                       f"executable: {cmd}{detail} "
                                       f"(set GQT_GODOT_BIN or --godot-bin)"},
                  "failures": [{"reason": "godot binary unavailable"}]})

def _emit(result: dict) -> int:
    # SEE-1811 §SPEC-023（性能模块入口收敛）——summary.perf 单点投影：
    # ① 核心运行模块经 `perf.note_command_perf_block` 登记的命令级块
    #   （coverage/risk/map-update 的地图续新、measure run、gut run）
    #   优先；② 入口门已持计划（perf.entry_plan）时按其 disclosure 兜底
    #   （嵌套 hold 仅 _depth 计数，零新 ask、零新租约）。已有 perf 或
    #   失败信封不落（零键增量）；登记块读后清，防跨命令残留。
    from godot_qa_toolkit.gutexec import perf as _perf
    block = _perf.command_perf_block()
    _perf.clear_command_perf_block()
    if result.get("ok") and isinstance(result.get("summary"), dict) \
            and "perf" not in result["summary"]:
        if block is None:
            plan = _perf.entry_plan()
            if plan is not None:
                block = _perf.disclosure_block(plan)
        if block is not None:
            result["summary"]["perf"] = block
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0 if result["ok"] else 1

def emit_error(tool: str, msg: str) -> int:
    """统一失败出口（SEE-1772 §SPEC-001 信封单源）：构造 _error_envelope
    形态（summary.error 与 failures[].reason 同文）并经 _emit 输出——
    返回值即退出码。键序与键集见 _error_envelope。"""
    return _emit(_error_envelope(tool, msg))

def _error_envelope(tool: str, msg: str) -> dict:
    """统一失败信封（tool / ok=false / summary.error / failures[].reason）。
    键序即 stdout 键序——各叶子命令的具名失败出口共用此同形构造；
    summary.error 与 failures[].reason 文案不同的出口（如 registry-diff
    形态拒绝）不在此形内，保持就地构造。"""
    return {"tool": tool, "ok": False,
            "summary": {"error": msg},
            "failures": [{"reason": msg}]}

def _usage_exit(message: str) -> int:
    """§5 用法/装载错误档：stderr 可读提示，stdout 无 JSON，exit 2。"""
    print(f"gqt: usage error — {message}", file=sys.stderr)
    return 2


# SEE-1772 §SPEC-007 I8：cli 家族 JSON 文件装载单源。返回 (doc, None) 或
# (None, error_str)——信封形态由调用方拼装（tool 名与文案各异，不在此
# 处归一）。
def read_json_document(path) -> "tuple[object, str | None]":
    import json as _json

    try:
        return _json.loads(Path(path).read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, str(e)


# SEE-1772 §SPEC-007 I8：cli 家族 JSON 报告落盘单源。indent=1/2、
# trailing_newline（suite/diagnose/parity/risk-persist 带，run 报告不带）、
# mkdir（run 的报告落盘建父目录）四种既有行为用参数显式表达；返回
# error_str 或 None，信封由调用方拼装（字节不变）。
def write_json_report(path, payload: dict, indent: int = 2,
                      trailing_newline: bool = False,
                      mkdir: bool = False) -> "str | None":
    import json as _json

    path = Path(path)
    try:
        if mkdir:
            path.parent.mkdir(parents=True, exist_ok=True)
        doc = _json.dumps(payload, ensure_ascii=False, indent=indent)
        if trailing_newline:
            doc += "\n"
        path.write_text(doc, encoding="utf-8")
    except OSError as e:
        return str(e)
    return None


# SEE-1772 §SPEC-007 I8 类3：unmatched_exclusions stderr 提示单源。
def print_unmatched_exclusions(tool_prefix: str, unmatched: list) -> None:
    """unmatched gut_dir exclusion(s) 的 stderr 提示（suite 与 run 共用）。"""
    import sys as _sys
    print(f"{tool_prefix}: unmatched gut_dir exclusion(s): "
          f"{unmatched}", file=_sys.stderr)

# e2e11b qa probe comment
# e2e11b qa probe comment 2
