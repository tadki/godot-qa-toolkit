"""§SPEC-066（SEE-1659）静态钉点：`src/` 不得存在跨物理行的单引号
f-string。

跨物理行的单引号（非三引号）f-string 表达式是 PEP 701 语法，只在
Python 3.12+ 可解析；≤3.11 一律 `SyntaxError: unterminated string
literal`（v0.4.3 的 cli.py:606 与 executor.py:264 即因此在该版本导入
即崩，而 `requires-python` 声明 >=3.10）。本钉在 3.12 的 tokenize
FSTRING_START/FSTRING_END 词法上做配对扫描——3.12 能写出该写法，所以
钉在 3.12 的开发/CI 环境上有咬合力；在 ≤3.11 上该写法本身就是编译期
错误（由导入面兜住），词法层无可检测对象，扫描恒空。"""

from __future__ import annotations

import io
import tokenize
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "godot_qa_toolkit"


def _cross_line_single_quote_fstrings(path: Path) -> list[str]:
    fstring_start = getattr(tokenize, "FSTRING_START", None)
    fstring_end = getattr(tokenize, "FSTRING_END", None)
    if fstring_start is None or fstring_end is None:
        # ≤3.11：无 f-string 词法元；该写法在此版本是编译期错误，
        # 由导入/compileall 兜住，词法层恒无可检测对象。
        return []
    src = path.read_text(encoding="utf-8")
    out: list[str] = []
    stack: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == fstring_start:
                opener = tok.string
                triple = '"""' in opener or "'''" in opener
                stack.append((tok.start[0],
                              "triple" if triple else "single"))
            elif tok.type == fstring_end:
                if not stack:
                    continue
                start_row, style = stack.pop()
                if style == "single" and tok.end[0] != start_row:
                    rel = path.relative_to(SRC)
                    out.append(f"{rel}:{start_row}-{tok.end[0]}")
    except (tokenize.TokenError, SyntaxError):
        # 语法错误不属本钉的职责面（编译/导入面负责）。
        return out
    return out


def test_src_has_no_cross_line_single_quote_fstrings():
    """§SPEC-066(b)：`src/` 全部 `.py` 零跨物理行单引号 f-string。"""
    violations: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        violations.extend(_cross_line_single_quote_fstrings(path))
    assert violations == [], (
        "跨物理行的单引号 f-string 是 PEP 701 语法（仅 3.12+），"
        f"与 requires-python >=3.10 矛盾：{violations} — 改为先赋值"
        "再插值的 3.10 兼容写法")
