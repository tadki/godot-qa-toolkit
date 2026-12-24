"""SEE-1796 §SPEC-017 边界 lint 规则（非测试模块）：

P1 ``perf_probe_offenders``——机器负载/内存探针代码只允许出现在
perf 的探针与执行器文件（``gutexec/perf.py``、``gutexec/_perf_probe.py``、
``gutexec/_perf_run.py``）。判定：字符串常量命中探针标记集
（/proc/meminfo、/proc/loadavg、/proc/self/cgroup、/proc/self/status、
smaps_rollup、MemAvailable、MemFree、mem_available、loadavg、VmHWM、
memory.max/high/current、cpu.max）。存量例外以 ``_PROBE_BASELINE``
登记（只摘不增）+ 卫生自检（基线条目必须与真实树一致）。

P2 ``perf_pool_offenders``——进程池/线程池直接构造（``ProcessPoolExecutor``
/``ThreadPoolExecutor`` 的调用或模块级 seam 赋值）只允许出现在 perf
执行器 ``gutexec/_perf_run.py``。存量例外以 ``_POOL_BASELINE`` 登记
（(文件, 计数) 精确等值，只摘不增）+ 卫生自检。

判定域：``src/`` 全树 Python 文件（AST：字符串常量、Call、Assign）。
"""

from __future__ import annotations

import ast
from pathlib import Path

PERF_ALLOWED_PROBE_FILES = (
    "src/godot_qa_toolkit/gutexec/perf.py",
    "src/godot_qa_toolkit/gutexec/_perf_probe.py",
    "src/godot_qa_toolkit/gutexec/_perf_run.py",
    # SEE-1802 2B：入口门/引擎门/引擎 VmHWM 采样实现体（perf 自有文件，
    # 设计 §310/311 的引擎采样 /proc 读取单源于此）。
    "src/godot_qa_toolkit/gutexec/_perf_entry.py",
)

PERF_ALLOWED_POOL_FILES = ("src/godot_qa_toolkit/gutexec/_perf_run.py",)

PROBE_MARKERS = (
    "/proc/meminfo", "/proc/loadavg", "/proc/self/cgroup",
    "/proc/self/status", "smaps_rollup", "statm",
    "MemAvailable", "MemFree", "loadavg", "VmHWM",
    "memory.max", "memory.high", "memory.current", "cpu.max",
)

POOL_NAMES = ("ProcessPoolExecutor", "ThreadPoolExecutor")

# 存量基线（只摘不增）：探针标记 (文件, 标记, 计数)；
# P2 基线 (文件, 名称, 计数)。
_PROBE_BASELINE = {
    ("src/godot_qa_toolkit/stagetiming.py", "VmHWM"): 1,
    ("src/godot_qa_toolkit/stagetiming.py", "/proc/self/status"): 1,
}

_POOL_BASELINE = {
    ("src/godot_qa_toolkit/gutrun.py", "ThreadPoolExecutor"): 1,
    ("src/godot_qa_toolkit/measurement/arms.py", "ThreadPoolExecutor"): 2,
    ("src/godot_qa_toolkit/complexity/parity.py", "ProcessPoolExecutor"): 1,
    ("src/godot_qa_toolkit/mutation/executor.py", "ProcessPoolExecutor"): 1,
    ("src/godot_qa_toolkit/mutation/caliper_parallel.py",
     "ProcessPoolExecutor"): 1,
}


def iter_src_py():
    src = Path(__file__).resolve().parents[2] / "src"
    for p in sorted(src.rglob("*.py")):
        yield "src/" + p.relative_to(src).as_posix(), p


def src_files():
    return [(rel, ast.parse(p.read_text(encoding="utf-8"), filename=rel))
            for rel, p in iter_src_py()]


def perf_probe_offenders(files) -> list:
    counts: dict = {}
    for rel, tree in files:
        if rel in PERF_ALLOWED_PROBE_FILES:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and \
                    isinstance(node.value, str) and \
                    id(node) not in docstrings:
                for marker in PROBE_MARKERS:
                    if marker in node.value:
                        key = (rel, marker)
                        counts[key] = counts.get(key, 0) + 1
    out = []
    for key, n in sorted(counts.items()):
        base = _PROBE_BASELINE.get(key)
        if base is None:
            out.append(f"{key[0]}: 探针标记 {key[1]!r} x{n}（P1）—— "
                       "负载读取只允许在 perf 探针/执行器文件")
        elif n > base:
            out.append(f"{key[0]}: 探针标记 {key[1]!r} {base}->{n}（P1）—— "
                       "超基线")
    return out


def _docstring_nodes(tree):
    """收集 module/class/function 级 docstring 的 Constant 节点 id。"""
    out = set()
    if tree.body and isinstance(tree.body[0], ast.Expr) and \
            isinstance(tree.body[0].value, ast.Constant):
        out.add(id(tree.body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) and \
                    isinstance(node.body[0].value, ast.Constant):
                out.add(id(node.body[0].value))
    return out


def perf_probe_baseline_stale(files) -> list:
    counts: dict = {}
    for rel, tree in files:
        if rel in PERF_ALLOWED_PROBE_FILES:
            continue
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and \
                    isinstance(node.value, str) and \
                    id(node) not in docstrings:
                for marker in PROBE_MARKERS:
                    if marker in node.value:
                        key = (rel, marker)
                        counts[key] = counts.get(key, 0) + 1
    out = []
    for key, base in sorted(_PROBE_BASELINE.items()):
        n = counts.get(key)
        if n is None:
            out.append(f"P1 基线条目 {key} 已不在真实树——摘除登记")
        elif n < base:
            out.append(f"P1 基线条目 {key} {base}->{n}——只摘不增，摘除登记")
    return out


def perf_pool_offenders(files) -> list:
    counts: dict = {}
    for rel, tree in files:
        if rel in PERF_ALLOWED_POOL_FILES:
            continue
        # M8: 解析 import 别名
        aliases: dict = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and \
                    node.module and "concurrent" in node.module:
                for a in node.names:
                    if a.name in POOL_NAMES:
                        aliases[a.asname or a.name] = a.name
            elif isinstance(node, ast.Import):
                for a in node.names:
                    tail = a.name.rsplit(".", 1)[-1]
                    if tail in POOL_NAMES:
                        aliases[a.asname or tail] = tail
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name):
                    name = aliases.get(fn.id, fn.id)
                elif isinstance(fn, ast.Attribute):
                    name = fn.attr
            elif isinstance(node, ast.Assign) and \
                    isinstance(node.value, ast.Name):
                name = node.value.id
            if name in POOL_NAMES:
                key = (rel, name)
                counts[key] = counts.get(key, 0) + 1
    out = []
    for key, n in sorted(counts.items()):
        base = _POOL_BASELINE.get(key)
        if base is None:
            out.append(f"{key[0]}: 池构造 {key[1]} x{n}（P2）—— "
                       "进程池/线程池构造只允许在 perf 执行器")
        elif n > base:
            out.append(f"{key[0]}: 池构造 {key[1]} {base}->{n}（P2）—— "
                       "超基线")
    return out


def perf_pool_baseline_stale(files) -> list:
    counts: dict = {}
    for rel, tree in files:
        if rel in PERF_ALLOWED_POOL_FILES:
            continue
        aliases: dict = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and \
                    node.module and "concurrent" in node.module:
                for a in node.names:
                    if a.name in POOL_NAMES:
                        aliases[a.asname or a.name] = a.name
            elif isinstance(node, ast.Import):
                for a in node.names:
                    tail = a.name.rsplit(".", 1)[-1]
                    if tail in POOL_NAMES:
                        aliases[a.asname or tail] = tail
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name):
                    name = aliases.get(fn.id, fn.id)
                elif isinstance(fn, ast.Attribute):
                    name = fn.attr
            elif isinstance(node, ast.Assign) and \
                    isinstance(node.value, ast.Name):
                name = node.value.id
            if name in POOL_NAMES:
                key = (rel, name)
                counts[key] = counts.get(key, 0) + 1
    out = []
    for key, base in sorted(_POOL_BASELINE.items()):
        n = counts.get(key)
        if n is None:
            out.append(f"P2 基线条目 {key} 已不在真实树——摘除登记")
        elif n < base:
            out.append(f"P2 基线条目 {key} {base}->{n}——只摘不增，摘除登记")
    return out

