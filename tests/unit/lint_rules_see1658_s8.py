"""SEE-1704 M6 静态 lint 门的 S8 规则（非测试模块）：src/ 内引擎拉起单点。

S8 管「直接创建 Godot 进程的代码」，不管统一入口的调用方（spawn_godot
的调用面属 M7 迁移，不算直接创建）。判定对象是 src/ 全树的 subprocess
过程创建调用（run / Popen / call / check_call / check_output / getoutput /
getstatusoutput），绑定面复用 S5 的 `_subprocess_bindings`（模块别名、
成员直导入、两步赋值别名至不动点——`import subprocess as sp` 与
`from subprocess import run` 都认），另认 `<expr>.subprocess.<成员>` 接
缝链形态（gutexec/resident 的 `_wc.subprocess.Popen` 写法）。

argv 引擎拉起判定（三类任一命中）：
- argv[0] 非字符串字面量（计算型路径——现网全部引擎拉起如此）；
  `sys.executable`（pip show / Python 自体，doctor 既有形态）除外；
- argv[0] 字面量引擎名（裸名/路径结尾/shell 串首词，S5 同款正则）；
- argv 含 Godot 导入模式特征（`--headless` 与 `--import` 字面量同现）。
非引擎子进程（git / stat / cp / find / pip / wslpath 等字面量 argv[0]
且无导入特征）不误报。

唯一放行文件：``src/godot_qa_toolkit/gutexec/engine.py``（启动层归一
落点：spawn_godot + run_godot + spawn_resident_worker 原语 + wslpath）。
豁免清单是固定具名条目（文件 + 类限定函数名），不按目录放行；每条在
交付树上恰好命中一次（零命中=条目陈旧须摘除、多命中=条目不精确，都
判红）。
"""
from __future__ import annotations

import ast

from tests.support.lint_tree_guard import require_tree_sentinels
from tests.unit.lint_rules_see1658 import TESTS_DIR
from tests.unit.lint_rules_see1658_s5_s7 import (
    _S5_ENGINE_ARGV0,
    _S5_SUBPROCESS_MEMBERS,
    _subprocess_bindings,
)
from tests.unit import lint_parse_cache as _CACHE

_REPO_ROOT = TESTS_DIR.parent
_SRC_DIR = _REPO_ROOT / "src"

_S8_ALLOWED_FILE = "src/godot_qa_toolkit/gutexec/engine.py"

# 具名豁免（文件, 类限定函数名）：保留不迁的直接拉起。
# - gherkin/mutate_runner.py _spawn_worker：SEE-1720 H-5 起经
#   engine.spawn_worker_engine 拉起（豁免条目摘除，放回照旧判红）。
# - gutexec/resident.py 的 Popen 已随 SEE-1705 M7 并入 engine（条目摘除，
#   放回照旧判红）。
_S8_ALLOW_FUNCS = set()

_GODOT_IMPORT_SIGNATURE = ("--headless", "--import")


def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 `src/` 仓相对前缀。"""
    items = [("src/" + p.relative_to(_SRC_DIR).as_posix(), p)
             for p in sorted(_SRC_DIR.rglob("*.py"))]
    # runfiles 未挂 src 树时禁止 0 文件静默判绿。
    require_tree_sentinels(items, [
        "src/godot_qa_toolkit/digest.py",
        "src/godot_qa_toolkit/gutexec/engine.py",
    ])
    yield from items


def src_files():
    """[(rel, tree)]：src/ 全树的已解析 AST（S8 扫描域；进程内解析一次
    共享，SEE-1831 §SPEC-004）。"""
    return _CACHE.derived_tree(
        "src_files", iter_src_py,
        lambda: [(rel, _CACHE.parse_file(p, rel))
                 for rel, p in iter_src_py()])


def _host_functions(tree):
    """[(节点, 限定名|None)]：模块级函数（名字）与类级方法（类限定名，
    类可嵌套）。函数体内的嵌套定义不是宿主（不下探函数体）；命中取
    位置最内层（``_innermost_host``）。"""
    out = []

    def collect(stmts, prefix):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((st, f"{prefix}.{st.name}" if prefix else st.name))
            elif isinstance(st, ast.ClassDef):
                collect(st.body, f"{prefix}.{st.name}" if prefix else st.name)

    collect(tree.body, None)
    return out


def _innermost_host(hosts, node):
    """位置覆盖 node 的最内层宿主限定名；模块级语句返回 None。

    （行, 列）元组比较——跨行节点不能拿列号直比（末行列宽与语句长度
    无关）。"""
    start = (node.lineno, node.col_offset)
    end = (node.end_lineno, node.end_col_offset)
    best = None
    for fn, name in hosts:
        if (fn.lineno, fn.col_offset) <= start \
                and end <= (fn.end_lineno, fn.end_col_offset):
            if best is None or (fn.lineno, fn.col_offset) > \
                    (best[0].lineno, best[0].col_offset):
                best = (fn, name)
    return best[1] if best is not None else None


def _is_sys_executable(expr) -> bool:
    """`sys.executable` 形态（Python 解释器自体，非引擎）。"""
    return (isinstance(expr, ast.Attribute) and expr.attr == "executable"
            and isinstance(expr.value, ast.Name)
            and expr.value.id == "sys")


def _argv0_of(node):
    """subprocess 调用的 argv[0] 表达式；argv[0] 为字面量字符串时返回
    (expr, True)，非字面量返回 (expr, False)，无实参返回 (None, True)。"""
    if not node.args:
        return None, True
    argv = node.args[0]
    first = argv.elts[0] if (isinstance(argv, (ast.List, ast.Tuple, ast.Set))
                             and argv.elts) else argv
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first, True
    return first, False


def _has_import_signature(node) -> bool:
    """argv 全树的字符串字面量同现 `--headless` + `--import`（Godot 导入
    模式特征，无论 argv[0] 写法）。"""
    seen = set()
    for arg in node.args:
        for n in ast.walk(arg):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) \
                    and n.value.strip() in _GODOT_IMPORT_SIGNATURE:
                seen.add(n.value.strip())
    return seen == set(_GODOT_IMPORT_SIGNATURE)


def _is_engine_launch(node) -> bool:
    argv0, literal = _argv0_of(node)
    if argv0 is not None:
        if literal:
            if _S5_ENGINE_ARGV0.match(argv0.value):
                return True
        elif not _is_sys_executable(argv0):
            return True
    return _has_import_signature(node)


def _is_subprocess_proc_call(node, mods, members) -> bool:
    """subprocess 过程创建调用判定：`<别名>.<成员>(...)` / `<成员>(...)`
    （from-import 绑定）/ `<expr>.subprocess.<成员>(...)`（接缝链）。"""
    f = node.func
    if isinstance(f, ast.Attribute) and f.attr in _S5_SUBPROCESS_MEMBERS:
        v = f.value
        if isinstance(v, ast.Name) and v.id in mods:
            return True
        if isinstance(v, ast.Attribute) and v.attr == "subprocess":
            return True
        return False
    return isinstance(f, ast.Name) and f.id in members


def _engine_launch_hits(files):
    """[(rel, node, host)]：src/ 全树引擎拉起命中（subprocess 过程
    创建 + 引擎 argv 判定）。``launch_offenders`` 与 ``exemption_hygiene``
    共用同一扫描（同一 files 列表共享派生结果，SEE-1831 §SPEC-004），
    遍历次序与判定拆分前后逐项一致。"""

    def scan():
        for rel, tree in files:
            mods, members = _subprocess_bindings(tree)
            hosts = _host_functions(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not _is_subprocess_proc_call(node, mods, members):
                    continue
                if not node.args or not _is_engine_launch(node):
                    continue
                yield rel, node, _innermost_host(hosts, node)

    return _CACHE.derived("s8.launch_hits", files,
                          lambda: list(scan()))


def launch_offenders(files, allow_funcs=_S8_ALLOW_FUNCS) -> list:
    """[(rel, tree)] 内的引擎拉起违规文案（文件、行号、宿主名点名）。
    engine.py 内不判；具名豁免条目内的命中计 1 次并放行。"""
    offenders = []
    for rel, node, host in _engine_launch_hits(files):
        if rel == _S8_ALLOWED_FILE:
            continue
        entry = (rel, host) if host is not None else None
        if entry is not None and entry in allow_funcs:
            continue
        offenders.append(
            f"{rel}: src/ 内直接拉起 Godot 进程"
            f"（L{node.lineno}，宿主 {host or '模块级'}）——"
            "启动层归一：引擎拉起只允许出现在 gutexec/engine.py（S8）")
    return offenders


def exemption_hygiene(files, allow_funcs=_S8_ALLOW_FUNCS) -> list:
    """豁免条目恰好命中一次的自检：零命中=条目陈旧（对应拉起已不在，
    摘除条目）；多命中=条目不精确（一个具名函数只应含一处拉起）。"""
    hit_counts = {entry: 0 for entry in allow_funcs}
    for rel, _node, host in _engine_launch_hits(files):
        entry = (rel, host) if host is not None else None
        if entry is not None and entry in hit_counts:
            hit_counts[entry] += 1
    out = []
    for entry, n in hit_counts.items():
        if n == 0:
            out.append(f"S8 豁免条目 {entry[0]}::{entry[1]} 命中 0 次"
                       "（条目陈旧：对应拉起已不存在，摘除豁免）")
        elif n > 1:
            out.append(f"S8 豁免条目 {entry[0]}::{entry[1]} 命中 {n} 次"
                       "（应为 1：一个具名函数只应含一处直接拉起）")
    return out


def offenders(files, allow_funcs=_S8_ALLOW_FUNCS) -> list:
    """S8 全量违规文案：拉起违规 + 豁免条目卫生自检。"""
    return launch_offenders(files, allow_funcs) + \
        exemption_hygiene(files, allow_funcs)
