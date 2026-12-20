"""SEE-1773 §SPEC-001/002 规范沉淀：隐式状态与测试边界 lint 规则（非测试模块）。

沿用 SEE-1658 M6 / SEE-1772 L 家族形态：规则实现在 ``lint_rules_*`` 模块、
用例在 ``test_atomization_lint_*``，随 pytest 全量执行（ci-pytest 快车道）。
规则代号 E1–E4（SEE-1773）。

E1 ``env_switch_registry_offenders``——env 开关登记完整性（§SPEC-001 A3
的 lint 化）。背景：CLI 旗标开关已上收 ``run_switches`` 会话槽（不再写
``os.environ``）；``src/`` 内剩余的 ``os.environ`` 写点（子进程继承面）
必须逐键登记进 ``cli.py`` ``_CLI_PROC_ENV_KEYS`` 进程级恢复枚举，新增开
关漏登记即红。扫描域：``src/`` 全树 Python 模块的 os.environ 写点
（Subscript Store 赋值与 ``setdefault`` 调用；``pop``/``del``/``clear``
是恢复/清理语义不算写点）。键名取 Str 常量，或经本文件模块级字符串常量
赋值回溯（``_ENV_X = "GQT_..."`` 形态）；恢复枚举自身的循环变量赋值
（键为 Name 无常量绑定）不命中。判定两条：
- src 写点的每个 ``GQT_*`` 键 ∈ ``_CLI_PROC_ENV_KEYS``；
- 枚举条目必须有 src 写点，或在 ``_DEFENSIVE_RESTORE_KEYS`` 防御性恢复
  登记（无写点但保留恢复的有意条目，如 ``GQT_ATTRIBUTION_MAP_MODE``），
  陈旧枚举条目即红。
非 ``GQT_`` 前缀键（如 ``PATH``）不在本门扫描域。
"""
from __future__ import annotations

import ast
from pathlib import Path


def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).resolve().parents[2] / "src"
    for p in sorted(src.rglob("*.py")):
        yield "src/" + p.relative_to(src).as_posix(), p


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST。"""
    return [(rel, ast.parse(p.read_text(encoding="utf-8"), filename=rel))
            for rel, p in iter_src_py()]


_CLI_MODULE = "src/godot_qa_toolkit/cli.py"

# 防御性恢复登记：枚举内无 src 写点但有意保留恢复的键（module-map §4.1
# 登记口径；GQT_ATTRIBUTION_MAP_MODE 是用户配置面，cli 仅防御性恢复）。
_DEFENSIVE_RESTORE_KEYS = {"GQT_ATTRIBUTION_MAP_MODE"}


def _module_const_strs(tree) -> "dict[str, str]":
    """模块级字符串常量表（键名回溯用）。"""
    out: "dict[str, str]" = {}
    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) \
                and isinstance(node.target, ast.Name) \
                and node.value is not None:
            target, value = node.target.id, node.value
        if target is not None and isinstance(value, ast.Constant) \
                and isinstance(value.value, str):
            out[target] = value.value
    return out


def _os_environ_alias(tree) -> "str | None":
    """``import os as <alias>`` 的别名；无别名导入返回 None。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "os" and alias.asname:
                    return alias.asname
    return None


def _is_os_environ_expr(node, os_alias: "str | None") -> bool:
    """节点是否为 ``os.environ``（含 ``_os.environ`` 别名形态）。"""
    if not (isinstance(node, ast.Attribute)
            and node.attr == "environ"
            and isinstance(node.value, ast.Name)):
        return False
    name = node.value.id
    return name == "os" or (os_alias is not None and name == os_alias)


def _resolve_key(node, consts: "dict[str, str]") -> "str | None":
    """写点键名：Str 常量直取；Name 经模块级字符串常量回溯。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in consts:
        return consts[node.id]
    return None


def env_write_points(tree) -> "list[tuple[int, str]]":
    """[(lineno, key)]：os.environ 写点（Subscript Store 赋值 +
    ``setdefault`` 调用）；只返回 ``GQT_`` 前缀键。"""
    os_alias = _os_environ_alias(tree)
    consts = _module_const_strs(tree)
    out: "list[tuple[int, str]]" = []
    for node in ast.walk(tree):
        key = None
        if (isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Store)
                and _is_os_environ_expr(node.value, os_alias)):
            key = _resolve_key(node.slice, consts)
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute)
              and node.func.attr == "setdefault"
              and _is_os_environ_expr(node.func.value, os_alias)
              and node.args):
            key = _resolve_key(node.args[0], consts)
        if key is not None and key.startswith("GQT_"):
            out.append((getattr(node, "lineno", 0), key))
    return out


def restore_enum_keys(files) -> "tuple[str, ...] | None":
    """``cli.py`` 顶层 ``_CLI_PROC_ENV_KEYS`` 元组常量；缺席返回 None。"""
    for rel, tree in files:
        if rel == _CLI_MODULE:
            for node in tree.body:
                if (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id == "_CLI_PROC_ENV_KEYS"
                        and isinstance(node.value, ast.Tuple)):
                    return tuple(
                        elt.value for elt in node.value.elts
                        if isinstance(elt, ast.Constant)
                        and isinstance(elt.value, str))
            return None
    return None


def env_switch_registry_offenders(files) -> "list[str]":
    """E1：src ``GQT_*`` 写点与恢复枚举的双向一致性。"""
    problems: "list[str]" = []
    enum = restore_enum_keys(files)
    if enum is None:
        return [f"{_CLI_MODULE}: _CLI_PROC_ENV_KEYS 缺席或形态不符—— E1；"
                "进程级恢复枚举必须为字符串元组常量"]
    writes: "dict[str, list[tuple[str, int]]]" = {}
    for rel, tree in files:
        for lineno, key in env_write_points(tree):
            writes.setdefault(key, []).append((rel, lineno))
    for key in sorted(writes):
        if key not in enum:
            sites = ", ".join(f"{rel}:L{n}" for rel, n in writes[key])
            problems.append(
                f"{sites}: os.environ 写点 {key} 未登记进 "
                f"_CLI_PROC_ENV_KEYS 进程级恢复枚举（E1）——新增开关漏登记"
                "即泄漏；补枚举或改经 run_switches 会话槽显式注入")
    for key in enum:
        if key not in writes and key not in _DEFENSIVE_RESTORE_KEYS:
            problems.append(
                f"{_CLI_MODULE}: _CLI_PROC_ENV_KEYS 条目 {key} 无 src 写点"
                "且不在防御性恢复登记（E1）——陈旧枚举条目；补写点、移除"
                "条目或登记 _DEFENSIVE_RESTORE_KEYS")
    return problems


def offenders(files) -> "list[str]":
    """E 家族聚合（当前仅 E1）。"""
    return env_switch_registry_offenders(files)
