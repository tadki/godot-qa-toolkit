"""Complexity collector over gdtoolkit's parser + radon (SEE-1268 M1).

Uses gdtoolkit's gd2py conversion and radon's cc_visit programmatically
(the gdradon CLI has text-only output). gd2py preserves control-flow shape —
exactly what cyclomatic complexity needs — so function-level cc numbers match
what `gdradon cc` prints.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gdtoolkit.gd2py import convert_code
from lark.exceptions import LarkError
from radon.complexity import cc_visit
from radon.visitors import Function

from .sanitizer import sanitize_python_ir_identifiers


def _function_blocks(blocks: list) -> list:
    # radon's cc_visit returns Class and Function blocks; a Class block is an
    # aggregate over its methods (SEE-1546 WP1a) — keeping it double-counts
    # inner-class code as one pseudo-function. Methods themselves come back as
    # Function blocks, so filtering by type loses no real function.
    return [b for b in blocks if isinstance(b, Function)]


@dataclass(frozen=True)
class FunctionComplexity:
    file: str
    name: str
    complexity: int
    line: int


def collect_file(path: str | Path) -> tuple[list[FunctionComplexity], str | None]:
    """Collect one file. Returns (functions, error) — error is set when the
    file cannot be converted (gd2py chokes on GDScript identifiers that are
    Python keywords, e.g. `var def`). Callers decide how to weigh it."""
    try:
        src = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [], f"unreadable: {e}"
    if str(path).endswith(".py"):
        return _collect_python_source(src, file_name=str(path))
    try:
        return _collect_source(src, file_name=str(path)), None
    except RadonVisitError as e:
        return [], f"radon visit failed: {e}"
    except (LarkError, SyntaxError) as e:
        # gd2py first parses via a lark grammar (Python-keyword identifiers like
        # `var def` → UnexpectedToken/UnexpectedCharacters, both LarkError),
        # then the emitted code is compile()-checked (a syntax error like
        # `def = 1`) which surfaces as Python SyntaxError. Both mean "this file
        # cannot be measured" — a structural failure to report, never a crash.
        return [], f"gd2py conversion failed: {type(e).__name__}: {e}"


def collect_paths(paths: list[str | Path]) -> tuple[list[FunctionComplexity], list[dict]]:
    """Collect complexity for every .gd/.py file under the given paths.

    Returns (functions, unparseable) where unparseable lists files that could
    not be measured — a real signal (gate counts them as failures), but never
    a crash: one bad file must not hide the metrics of the rest.
    """
    results: list[FunctionComplexity] = []
    unparseable: list[dict] = []
    for root in paths:
        p = Path(root)
        # SEE-1667 A-BUG-09：扫描面与 arch/parity 同源（scanwalk 剪枝
        # 隐藏目录与依赖目录）；.py 面沿用同一口径（dev-forge 复杂度门）。
        # 复核返工 R1：不可读目录按不可读文件同纪律进 unparseable；
        # 输出顺序保持基点口径——全部 .gd 排序在前、全部 .py 排序在后。
        from ..scanwalk import iter_files
        if p.is_dir():
            gd_files, unreadable_gd = iter_files(p, (".gd",))
            py_files, unreadable_py = iter_files(p, (".py",))
            files = gd_files + py_files
            # 复核第二批 S1：同一不可读目录只记一次（两个后缀趟共用枚举，
            # 目录记账按路径去重）。
            seen_unreadable: set[str] = set()
            for d, reason in unreadable_gd + unreadable_py:
                key = str(d)
                if key in seen_unreadable:
                    continue
                seen_unreadable.add(key)
                unparseable.append({"file": key,
                                    "reason": f"unreadable dir: {reason}"})
        else:
            files = [p]
        for f in files:
            funcs, error = collect_file(f)
            if error is not None:
                unparseable.append({"file": str(f), "reason": error})
            results.extend(funcs)
    return results, unparseable


def _collect_source(src: str, file_name: str) -> list[FunctionComplexity]:
    # WP1a §SPEC-001: gd2py emits identifier-position `def` verbatim (`def = …`)
    # and radon rejects the whole file — sanitize the *converted Python IR*
    # before radon sees it; the GDScript source passes through untouched.
    python_code = sanitize_python_ir_identifiers(convert_code(src))
    # Attribution matters for diagnosis: convert_code failures mean the GDScript
    # itself could not be transpiled; cc_visit failures mean conversion succeeded
    # but the emitted Python is still invalid for radon (e.g. a Python-keyword
    # identifier like `var lambda` that the WP1a sanitizer does not cover). Both
    # surface as SyntaxError at the caller, so the phase must be captured here —
    # a shared "gd2py conversion failed" label sent us chasing a nonexistent
    # transpiler bug (SEE-1367 §SPEC-017).
    try:
        blocks = cc_visit(python_code)
    except SyntaxError as e:
        raise RadonVisitError(
            f"radon cc_visit failed on converted source (likely Python-keyword "
            f"identifier outside the WP1a sanitizer scope, e.g. `var lambda`): {e}"
        ) from e
    return [
        FunctionComplexity(
            file=file_name,
            name=b.name,
            complexity=int(b.complexity),
            line=int(b.lineno),
        )
        for b in _function_blocks(blocks)
    ]


class RadonVisitError(ValueError):
    """Converted GDScript could not be processed by radon's cc_visit."""


def _collect_python_source(src: str, file_name: str) -> tuple[list[FunctionComplexity], str | None]:
    """LOW-2 文件类型分流：.py 直接走 radon Python AST（gd2py 对 Python 源码恒报错）。
    radon cc_visit 对含顶层 block 的源码要求末尾换行，否则抛 TypeError——
    视为结构性失败而非 crash，与 .gd 的 unparseable 语义对齐。"""
    try:
        blocks = cc_visit(src)
    except (SyntaxError, TypeError) as e:
        return [], f"python ast conversion failed: {type(e).__name__}: {e}"
    return [
        FunctionComplexity(
            file=file_name,
            name=b.name,
            complexity=int(b.complexity),
            line=int(b.lineno),
        )
        for b in _function_blocks(blocks)
    ], None
