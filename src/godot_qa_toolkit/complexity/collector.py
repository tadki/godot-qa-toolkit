"""Complexity collector over gdtoolkit's parser + radon (SEE-1268 M1).

Uses gdtoolkit's gd2py conversion and radon's cc_visit programmatically
(the gdradon CLI has text-only output). gd2py preserves control-flow shape —
exactly what cyclomatic complexity needs — so function-level cc numbers match
what `gdradon cc` prints.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lark.exceptions import LarkError
from radon.complexity import cc_visit
from radon.visitors import Function

from godot_qa_toolkit.complexity.convert_errors import (
    ConvertError,
    classify_failure,
    convert_and_validate,
    product_error_message,
)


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
    except ConvertError as e:
        return [], str(e)
    except (LarkError, SyntaxError) as e:
        # Fallback path: the shared classifier ran inside _collect_source, so
        # reaching here means an unexpected conversion-layer exception.
        return [], classify_failure(src, str(path), e)


def collect_paths_with_stats(
        paths: list[str | Path]) -> tuple[list[FunctionComplexity],
                                          list[dict], int, list[str]]:
    """Collect complexity + scan-size audit (SEE-1769 §SPEC-004).

    Returns (functions, unparseable, scanned_files, empty_paths). Paths that
    exist but yield zero candidate files are named in empty_paths so the gate
    can distinguish an empty scan from a clean measured face.
    """
    results: list[FunctionComplexity] = []
    unparseable: list[dict] = []
    scanned_files = 0
    empty_paths: list[str] = []
    for root in paths:
        p = Path(root)
        # SEE-1667 A-BUG-09：扫描面与 arch/parity 同源（scanwalk 剪枝
        # 隐藏目录与依赖目录）；.py 面沿用同一口径（dev-forge 复杂度门）。
        # 复核返工 R1：不可读目录按不可读文件同纪律进 unparseable；
        # 输出顺序保持基点口径——全部 .gd 排序在前、全部 .py 排序在后
        # （单趟遍历后按后缀过滤，子序与原两趟遍历逐一相同）。
        from godot_qa_toolkit.scanwalk import iter_files
        if p.is_dir():
            walked, unreadable = iter_files(p, (".gd", ".py"))
            files = ([f for f in walked if f.name.endswith(".gd")]
                     + [f for f in walked if f.name.endswith(".py")])
            # scanwalk 的不可读记账（目录 iterdir 失败 + 条目 stat 失败）
            # 与后缀无关，两趟遍历各自记到同一集合，去重后即单趟遍历的
            # 顺序——原「同一不可读目录只记一次」的路径去重随之不再需要。
            for d, reason in unreadable:
                unparseable.append({"file": str(d), "reason": reason})
            if not files:
                empty_paths.append(str(root))
            scanned_files += len(files)
        else:
            files = [p]
            if p.exists() or p.is_symlink():
                scanned_files += 1
        for f in files:
            funcs, error = collect_file(f)
            if error is not None:
                unparseable.append({"file": str(f), "reason": error})
            results.extend(funcs)
    return results, unparseable, scanned_files, empty_paths


def collect_paths(paths: list[str | Path]
                  ) -> tuple[list[FunctionComplexity], list[dict]]:
    """Collect complexity for every .gd/.py file under the given paths.

    Returns (functions, unparseable) where unparseable lists files that could
    not be measured — a real signal (gate counts them as failures), but never
    a crash: one bad file must not hide the metrics of the rest.
    """
    functions, unparseable, _scanned, _empty = collect_paths_with_stats(paths)
    return functions, unparseable


def _collect_source(src: str, file_name: str) -> list[FunctionComplexity]:
    # SEE-1769 §SPEC-009: conversion and product validation share one classifier
    # so convert_error always names the GDScript source/stage; sanitize the
    # converted Python IR only (the GDScript source is never rewritten).
    python_code, error = convert_and_validate(src, file_name)
    if error is not None:
        raise ConvertError(error)
    try:
        blocks = cc_visit(python_code)
    except SyntaxError as e:
        raise ConvertError(
            product_error_message(file_name, src, python_code, e)) from e
    return [
        FunctionComplexity(
            file=file_name,
            name=b.name,
            complexity=int(b.complexity),
            line=int(b.lineno),
        )
        for b in _function_blocks(blocks)
    ]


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
