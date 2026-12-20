"""SEE-1772 §SPEC-006：家族唯一的 stdout JSON 写出口与规范失败信封。

_emit 是唯一把 JSON 写到 stdout 的地方；emit_error/_error_envelope 是
规范失败形态的构造与输出出口（键序与键集见 _error_envelope）。
_usage_exit 提供用法错误的统一退出码。其余模块只能调用本模块，
不得直接写 stdout（边界 lint 钉住，stderr 提示不在限制内）。"""

from __future__ import annotations

import json
import sys

def _emit_godot_unavailable(tool: str, cmd: str, reason: str = "") -> int:
    detail = f": {reason}" if reason else ""
    return _emit({"tool": tool, "ok": False,
                  "summary": {"error": f"godot binary not found or not "
                                       f"executable: {cmd}{detail} "
                                       f"(set GQT_GODOT_BIN or --godot-bin)"},
                  "failures": [{"reason": "godot binary unavailable"}]})

def _emit(result: dict) -> int:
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

# `<file>#<lines>`：行级地址写法（file 必须以 .gd 结尾，spec 为单行/区间/多段）。

def _usage_exit(message: str) -> int:
    """§5 用法/装载错误档：stderr 可读提示，stdout 无 JSON，exit 2。"""
    print(f"gqt: usage error — {message}", file=sys.stderr)
    return 2
