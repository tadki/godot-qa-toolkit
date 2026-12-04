"""SEE-1658/SEE-1684 静态 lint 门的规则实现与 AST 辅助（非测试模块）：
S5（标记文件直接 subprocess 拉引擎）与 S7（引擎 env 构造单源）两规则。

从 `tests/unit/lint_rules_see1658.py` 拆出（tidy：原文件超 800 行上限），
S5/S7 两节为原文件的逐字搬移——判定语义、点名文案与扫描域零变化；
S1-S4/S6/S3 与 AST 标记面识别留在原模块。本模块不带 `test_` 前缀、
不 import 任何 test_* 模块，落在 `_iter_test_py` 的扫描域内——S2 文本
面 / S4 / S6 对其生效（不含任何规则禁用字面量，自然通过）。
"""
from __future__ import annotations

import ast
import re

from tests.unit.lint_rules_see1658 import _marked_test_functions


# ─────────────────────────────── S5 ───────────────────────────────

_S5_SUBPROCESS_MEMBERS = {"run", "Popen", "call", "check_call", "check_output",
                          "getoutput", "getstatusoutput"}
_S5_PROBE_SOURCE_NAMES = {"require_real_godot", "real_godot_bin",
                          "_real_godot_bin"}

# argv[0] 字面量引擎名（含 shell 串命令形态）：首词为裸名或路径结尾的
# godot——`["godot", …]`、`["/path/to/Godot_v4", …]`、`"godot --headless …"`
# 都命中；`["python", "-m", "godot_qa_toolkit.cli"]`（首词 python）与
# 非首元素里的 godot 字样（KOL 路径等）不误报。
_S5_ENGINE_ARGV0 = re.compile(r"^\s*[^\s;&|]*[/\\]?godot", re.IGNORECASE)


def _subprocess_bindings(tree):
    """subprocess 绑定：(模块别名集, 成员直导入名集)——
    `import subprocess as sp` 与 `from subprocess import run as r` 都认；
    再把赋值别名回溯到不动点：`m2 = subprocess`（模块别名，两步可链）、
    `run2 = sp.run` / `run2 = run`（成员别名）。"""
    mods, members = {"subprocess"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "subprocess":
                    mods.add(a.asname or "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            for a in node.names:
                members.add(a.asname or a.name)
    for _round in range(8):
        changed = False
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)):
                continue
            t = node.targets[0].id
            v = node.value
            if isinstance(v, ast.Name) and v.id in mods and t not in mods:
                mods.add(t)
                changed = True
            elif isinstance(v, ast.Attribute) \
                    and isinstance(v.value, ast.Name) \
                    and v.value.id in mods \
                    and v.attr in _S5_SUBPROCESS_MEMBERS \
                    and t not in members:
                members.add(t)
                changed = True
            elif isinstance(v, ast.Name) and v.id in members \
                    and t not in members:
                members.add(t)
                changed = True
        if not changed:
            break
    return mods, members


def _probe_call_names(tree) -> set:
    """引擎探测调用名：support 单源名及其导入别名。"""
    names = set(_S5_PROBE_SOURCE_NAMES)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and \
                node.module.endswith("support.real_godot"):
            for a in node.names:
                if a.name in _S5_PROBE_SOURCE_NAMES:
                    names.add(a.asname or a.name)
    return names


def _engine_var_names(tree, probe_names) -> set:
    """一步回溯：绑定到探测调用的变量名（NAME = require_real_godot()）。"""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            f = node.value.func
            fname = None
            if isinstance(f, ast.Name):
                fname = f.id
            elif isinstance(f, ast.Attribute):
                fname = f.attr
            if fname in probe_names:
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        out.add(t.id)
    return out


def _argv_has_engine(argv, engine_vars, probe_names) -> bool:
    """引擎 argv 判定：任一元素（含子树）命中探测调用、探测绑定变量，
    或 godot 命名的变量；argv[0] 为字面量引擎名（裸名/路径结尾/shell
    串首词）也命中。非引擎调用（python -m CLI / cp -a / 假宿主）
    不误报。"""
    if isinstance(argv, (ast.List, ast.Tuple, ast.Set)):
        elements = argv.elts
    else:
        elements = [argv]
    for el in elements:
        for n in ast.walk(el):
            if isinstance(n, ast.Name) and (
                    n.id in engine_vars or "godot" in n.id.lower()):
                return True
            if isinstance(n, ast.Call):
                f = n.func
                fname = f.id if isinstance(f, ast.Name) else (
                    f.attr if isinstance(f, ast.Attribute) else None)
                if fname in probe_names:
                    return True
    first = elements[0] if elements else None
    if first is not None:
        for n in ast.walk(first):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) \
                    and _S5_ENGINE_ARGV0.match(n.value):
                return True
    return False


def _s5_offenders(marked_files) -> list:
    offenders = []
    for rel, _p, tree in marked_files:
        mods, members = _subprocess_bindings(tree)
        probe_names = _probe_call_names(tree)
        engine_vars = _engine_var_names(tree, probe_names)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Attribute) \
                    and f.attr in _S5_SUBPROCESS_MEMBERS \
                    and isinstance(f.value, ast.Name) \
                    and f.value.id in mods:
                pass
            elif isinstance(f, ast.Name) and f.id in members:
                pass
            else:
                continue
            if not node.args:
                continue
            if _argv_has_engine(node.args[0], engine_vars, probe_names):
                offenders.append(
                    f"{rel}: 标记文件直接 subprocess 拉引擎"
                    f"（L{node.lineno}）——引擎拉起必须走"
                    " tests/support 单点（S5）")
    return offenders


# ─────────────────────────────── S7 ───────────────────────────────

_S7_ENV_COPY_METHODS = {"copy", "items", "keys", "values"}

# 具名豁免：(文件, 顶层/类级函数名)——真机用例够不着的非引擎 env 构造，
# 或被未标记用例钉住、M1 登记的具名适配器模式。豁免以「文件+函数名」
# 显式登记（复核 R2 要求），不靠缩小扫描面：
# - test_c3r6_fakekill_see1631._child_env：M1 登记的 env 适配器（未标记
#   用例 test_r8_child_env_isolated_from_leaked_switches 钉其本体语义）；
#   r6_template / r6_project 两个夹具按同款适配器约定把进程 env 交给它
#   过滤 GQT_*——同一家族的调用点。
# - test_see1674_cap60._build_session_fixture / _build_capped_host_fixture：
#   快车道未标记用例钉住的 Python 假宿主进程 env（{**os.environ} 传给
#   假宿主 subprocess）——非引擎子进程，且只被未标记用例消费。
_S7_ALLOW_FUNCS = {
    ("tests/unit/test_c3r6_fakekill_see1631.py", "_child_env"),
    ("tests/unit/test_c3r6_fakekill_see1631.py", "r6_template"),
    ("tests/unit/test_c3r6_fakekill_see1631.py", "r6_project"),
    ("tests/unit/test_see1674_cap60.py", "_build_session_fixture"),
    ("tests/unit/test_see1674_cap60.py", "_build_capped_host_fixture"),
}


def _s7_scan_units(tree):
    """[(节点, 名字|None)]：标记文件内真机用例够得着的扫描单元。

    模块级顶层语句（名字 None）+ 顶层/类级函数（夹具、helper、bdd
    步骤、标记的 test_ 函数）。未标记的 test_ 函数（快车道面）不进
    扫描面；嵌套定义由宿主单元覆盖，不单列（宿主豁免即整体豁免）。"""
    marked = {id(fn) for fn, _s in _marked_test_functions(tree)}
    out = [(stmt, None) for stmt in tree.body
           if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef,
                                    ast.ClassDef))]

    def collect(stmts):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if st.name.startswith("test_") and id(st) not in marked:
                    continue
                out.append((st, st.name))
            elif isinstance(st, ast.ClassDef):
                collect(st.body)
    collect(tree.body)
    return out


def _os_aliases(tree) -> set:
    out = {"os"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "os":
                    out.add(a.asname or "os")
    return out


def _environ_import_names(tree) -> set:
    """`from os import environ [as X]` 带入的裸名。"""
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "os":
            for a in node.names:
                if a.name == "environ":
                    out.add(a.asname or a.name)
    return out


def _env_is_environ_expr(n, os_aliases, environ_names) -> bool:
    if isinstance(n, ast.Attribute) and n.attr == "environ" \
            and isinstance(n.value, ast.Name) \
            and n.value.id in os_aliases:
        return True
    return isinstance(n, ast.Name) and n.id in environ_names


def _env_contains_environ(n, os_aliases, environ_names) -> bool:
    return any(_env_is_environ_expr(x, os_aliases, environ_names)
               for x in ast.walk(n))


def _env_copy_form(node, os_aliases, environ_names):
    """单个 AST 节点的「os.environ 整表取用」形态文案（未命中 None）；
    7 类分支判定与文案逐字保持原 `_env_copy_hits` 循环体。"""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr in _S7_ENV_COPY_METHODS \
            and _env_is_environ_expr(node.func.value, os_aliases,
                                     environ_names):
        return f"os.environ.{node.func.attr}()"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id == "dict" and (
            any(_env_contains_environ(a, os_aliases, environ_names)
                for a in node.args)
            or any(_env_contains_environ(kw.value, os_aliases, environ_names)
                   for kw in node.keywords)):
        return "dict(os.environ ...)"
    if isinstance(node, ast.Dict) and any(
            k is None and _env_contains_environ(v, os_aliases, environ_names)
            for k, v in zip(node.keys, node.values)):
        return "{**os.environ}"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) \
            and (_env_contains_environ(node.left, os_aliases, environ_names)
                 or _env_contains_environ(node.right, os_aliases,
                                          environ_names)):
        return "os.environ | {...}"
    if isinstance(node, ast.Assign) and len(node.targets) == 1 \
            and isinstance(node.targets[0], ast.Name) \
            and _env_is_environ_expr(node.value, os_aliases, environ_names):
        return "env = os.environ 裸别名"
    if isinstance(node, ast.AnnAssign) and node.value is not None \
            and isinstance(node.target, ast.Name) \
            and _env_is_environ_expr(node.value, os_aliases, environ_names):
        return "env: dict = os.environ 标注赋值别名"
    if isinstance(node, ast.Assign) and node.targets \
            and isinstance(node.targets[0], (ast.Tuple, ast.List)) \
            and isinstance(node.value, (ast.Tuple, ast.List)) \
            and any(_env_contains_environ(v, os_aliases, environ_names)
                    for v in node.value.elts):
        return "元组解包别名 env, … = os.environ, …"
    if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name) \
            and _env_is_environ_expr(node.value, os_aliases, environ_names):
        return "海象别名 (env := os.environ)"
    if isinstance(node, (ast.For, ast.comprehension)) \
            and not isinstance(node.iter, ast.Call) \
            and _env_is_environ_expr(node.iter, os_aliases, environ_names):
        return "整表迭代 os.environ"
    if isinstance(node, ast.Call) and (
            any(_env_is_environ_expr(a, os_aliases, environ_names)
                for a in node.args)
            or any(_env_is_environ_expr(kw.value, os_aliases, environ_names)
                   for kw in node.keywords)):
        return "os.environ 整表作实参"
    return None


def _env_copy_hits(fn, os_aliases, environ_names) -> list:
    """标记用例函数体内的「os.environ 整表取用」语义等价变体。

    允许单键读取（os.environ.get("K") / os.environ["K"]）；挡
    copy/items/keys/values 链、dict(...)、{**environ}、environ | {...}、
    裸别名赋值（env = os.environ）、标注赋值别名（env: dict = os.environ）、
    元组解包别名、海象别名（env := os.environ）、整表迭代与整表作实参。"""
    hits = []
    for node in ast.walk(fn):
        form = _env_copy_form(node, os_aliases, environ_names)
        if form is not None:
            hits.append((node, form))
    return hits
