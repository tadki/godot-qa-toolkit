"""Token-level identifier sanitization on the CONVERTED Python IR (WP1a).

gd2py converts GDScript to Python one identifier at a time, so an identifier
named `def` is emitted verbatim as a Python assignment target (`def = ...`)
and radon's compile() rejects the whole file. Per §SPEC-001 the sanitization
happens on gd2py's *output* — the Python IR — not on the GDScript source:
Python's tokenizer already isolates string/comment tokens. The sanitized
text is an in-memory measurement projection only — neither the GDScript
source nor the IR is ever written back to disk.

SEE-1769 §SPEC-003（Owner 裁决的 D-003 方案 B）：消毒面从「只认 `def` 的
follower 规则」放宽为按位置判定的全部 Python 关键字——下一个有效 token 是
`=`（赋值目标），或前一个有效 token 是 `def` / `class` / `for`（函数名 /
类声明名 / 循环变量）。真关键字的使用位置（`if` / `and` / `return None` 等
）不命中任一形态，原样保留。改名报告（含角色）供 risk 的
`sanitized_ir_projection` 车道收窄消费：只有被改名的函数名或类声明名才使
文件不可评分，局部变量改名不影响资格。
"""

from __future__ import annotations

import io
import keyword as _keyword
import token as _token
import tokenize
from dataclasses import dataclass, field

# Tokens that can sit between a NAME and the token that reveals its role
# (e.g. line continuations, blank lines) carry no position semantics.
_ROLE_OPAQUE = (
    _token.NL,
    _token.NEWLINE,
    _token.COMMENT,
    _token.INDENT,
    _token.DEDENT,
    _token.ENDMARKER,
)

_ROLE_FUNCTION = "function_name"
_ROLE_CLASS = "class_name"
_ROLE_LOOP = "loop_variable"
_ROLE_ASSIGN = "assignment"

# 声明头关键字 → 改名角色（SEE-1769 方案 B）。
_DECL_HEAD_ROLES = {"def": _ROLE_FUNCTION, "class": _ROLE_CLASS,
                    "for": _ROLE_LOOP}


@dataclass(frozen=True)
class SanitizeReport:
    """改名报告：risk 车道判定消费角色；不重复跑第二次转换。"""

    renames: list[dict] = field(default_factory=list)

    @property
    def has_function_or_class_rename(self) -> bool:
        return any(r["role"] in (_ROLE_FUNCTION, _ROLE_CLASS)
                   for r in self.renames)


def _pick_replacement(names: set[str], keyword: str) -> str:
    candidate = keyword + "_"
    while candidate in names:
        candidate += "_"
    return candidate


def sanitize_python_ir(python_code: str) -> "tuple[str, SanitizeReport]":
    """按位置判定改名全部与 Python 关键字冲突的标识符（单趟 tokenize）。

    - 下一个有效 token 是 `=` → 赋值目标（`var from = 1` → `from = 1`）；
    - 前一个有效 token 是 `def` / `class` / `for` → 函数名 / 类声明名 /
      循环变量（GDScript `func from():` → Python `def from():`）；
    - 真关键字使用位置（语句头、运算符等）不命中任一形态，原样保留。
    行结构不变，radon 行号保持有效；返回 (改写后源码, 改名报告)。
    """
    tokens = list(tokenize.generate_tokens(io.StringIO(python_code).readline))
    names = {t.string for t in tokens if t.type == _token.NAME}
    keywords = {kw for kw in names if _keyword.iskeyword(kw)}
    if not keywords:
        return python_code, SanitizeReport()

    replacements: dict[str, str] = {
        kw: _pick_replacement(names, kw) for kw in keywords
    }
    spans: list[tuple[tuple[int, int], str, str, str]] = []
    for index, tok in enumerate(tokens):
        if tok.type != _token.NAME or not _keyword.iskeyword(tok.string):
            continue
        prev = next((x for x in reversed(tokens[:index])
                     if x.type not in _ROLE_OPAQUE), None)
        nxt = next((x for x in tokens[index + 1:]
                    if x.type not in _ROLE_OPAQUE), None)
        if nxt is not None and nxt.type == _token.OP and nxt.string == "=":
            role = _ROLE_ASSIGN
        elif prev is not None and prev.type == _token.NAME \
                and prev.string in _DECL_HEAD_ROLES:
            role = _DECL_HEAD_ROLES[prev.string]
        else:
            continue  # 真关键字使用位置或其它非标识符位置——原样保留
        spans.append((tok.start, tok.string, replacements[tok.string], role))

    report = SanitizeReport(renames=[])
    if not spans:
        return python_code, report
    lines = python_code.splitlines(keepends=True)
    seen: set[str] = set()
    for (row, col), kw, replacement, role in spans:
        line = lines[row - 1]
        if line[col : col + len(kw)] != kw:
            # tokenize positions are authoritative; a mismatch means the
            # input was mutated between tokenize and rewrite — fail loudly.
            raise ValueError(
                f"sanitizer rewrite missed '{kw}' at line {row} col {col}: "
                f"{line!r}"
            )
        lines[row - 1] = line[:col] + replacement + line[col + len(kw) :]
        key = f"{row}:{col}:{kw}"
        if key not in seen:
            seen.add(key)
            report.renames.append({
                "keyword": kw,
                "replacement": replacement,
                "role": role,
                "line": row,
            })
    return "".join(lines), report


def sanitize_python_ir_identifiers(python_code: str,
                                   keyword: "str | None" = None) -> str:
    """兼容入口：只返回改写后源码（改名报告见 `sanitize_python_ir`）。

    `keyword` 形参保留以兼容既有调用面（WP1a def-only 时代）；按
    SEE-1769 §SPEC-003 放宽后不再限定单个关键字，全部 Python 关键字按
    位置判定统一改名。
    """
    code, _report = sanitize_python_ir(python_code)
    return code
