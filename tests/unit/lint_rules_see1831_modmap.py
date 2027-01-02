"""SEE-1831 §SPEC-007 门——modules 映射与符号分档共用件（无依赖底座）。

供 lint_rules_see1831_classify 与入口模块共同消费：src 前缀与键形常量、
私有名判定、点路径模块下沉、符号分档（登记表免判 W20 / 不存在不判 W24 /
标准库出口不判 W23）、``sys.modules`` 族映射的键判定（W29/W30/W40/W41 的
档位与键形，见 docs/contract.md §3.2）、映射取值的到达绑定（W44）与整键
接收者解析（W28d/W45）。本文件不 import 仓内其他测试模块。
"""
from __future__ import annotations

import ast

_SRC_PREFIX = "godot_qa_toolkit"
_INSTANCE_TIER = "instance"
_UNRESOLVED = "(unresolved)"
_NONCONST = "(nonconst)"
_NARROW_TIERS = ("opaque", "unattributed")
_LOCAL = "(local)"
# W30 整模块替换（sys.modules['模块路径'] = …）：档位与键形见
# docs/contract.md §3.2；目标已解析到 src 模块，无窄复核登记通道。
_MODULE_REPLACE_TIER = "module_replace"
_WHOLE_MODULE = "(module)"
# 确定性构造测试侧对象的内建名（W26 同族，C13：写其私有属性不判）。
_BUILTIN_LOCAL_FACTORIES = frozenset(
    {"type", "object", "super", "property", "classmethod", "staticmethod"})


def _is_private(name):
    return name.startswith("_") and not name.startswith("__")


def _descend_module(dotted: str, mset):
    """点路径 → (最长 src 模块前缀, 剩余段列表)。"""
    parts = dotted.split(".")
    for k in range(len(parts), 0, -1):
        cand = ".".join(parts[:k])
        if cand in mset:
            return cand, parts[k:]
    return None, None


def _classify_symbol(mod, sym, ns, registry):
    """符号 → (tier, mod, sym) 或 None：登记名定义点免判（W20）、不存在
    不判（W24）、标准库出口不判（W23）、公有绑定按种类分档。"""
    if sym in registry.get(mod, ()):
        return None
    table = ns.get(mod)
    if table is None or sym not in table:
        return None
    if _is_private(sym):
        return ("private", mod, sym)
    kind = table[sym]
    if kind in ("def", "class", "assign"):
        return ("defined_public", mod, sym)
    if kind == "import_src":
        return ("reexported", mod, sym)
    return None


def _modules_mapping_target(node, r) -> bool:
    """节点是否解析为 sys.modules 映射（W42/W43：``sys`` 字面、``import
    sys as 别名`` 的 ``.modules``、``from sys import modules`` 的名字）。"""
    if isinstance(node, ast.Attribute):
        if node.attr != "modules" or not isinstance(node.value, ast.Name):
            return False
        nm = node.value.id
        return nm == "sys" \
            or bool(r.sym_sys.get((r.func, nm))
                    or r.sym_sys.get((None, nm)))
    if isinstance(node, ast.Name):
        nm = node.id
        return bool(r.sym_modules.get((r.func, nm))
                    or r.sym_modules.get((None, nm)))
    return False


def _modules_store_slice(target, r):
    """赋值/删除目标是 modules 映射下标 → 键节点；否则 None。"""
    if not (isinstance(target, ast.Subscript)
            and _modules_mapping_target(target.value, r)):
        return None
    return target.slice


def _modules_key_emit(key, r) -> None:
    """modules 映射键落档（W29/W30/W40/W41/W47）。键恰为 src 模块路径 →
    整模块替换（module_replace 档）；单段尾径按其本档（私有/公有/登记
    名免判）；非 src 键、多段尾径、不存在的名字不判（W47）；非字面量键
    → 归属未明档（W41，符号位 (nonconst)）。"""
    if isinstance(key, ast.Constant) and isinstance(key.value, str):
        if not key.value.startswith(_SRC_PREFIX):
            return
        mod, rest = _descend_module(key.value, r.mset)
        if mod is None:
            return
        if not rest:
            r.emit(_MODULE_REPLACE_TIER, mod, _WHOLE_MODULE)
            return
        if len(rest) == 1:
            hit = _classify_symbol(mod, rest[0], r.ns, r.registry)
            if hit is not None:
                r.emit(hit[0], hit[1], hit[2])
        return
    r.emit("unattributed", _UNRESOLVED, _NONCONST)


def _modules_read_kind(value, r):
    """``modules['src 模块']`` 取值 → ("module", 路径)（W44 绑定别名）|
    ("nonsrc", None)（已解析、非 src，静默）| None（动态或非映射）。"""
    if not (isinstance(value, ast.Subscript)
            and _modules_mapping_target(value.value, r)):
        return None
    sl = value.slice
    if not (isinstance(sl, ast.Constant) and isinstance(sl.value, str)):
        return None
    if not sl.value.startswith(_SRC_PREFIX):
        return ("nonsrc", None)
    mod, rest = _descend_module(sl.value, r.mset)
    if mod is None or rest:
        return None
    return ("module", mod)


def _sys_modules_receiver_target(node, r):
    """K6/W45：``modules['src 模块路径']`` 整键作接收者 → ("module", …)。"""
    kind = _modules_read_kind(node, r)
    if kind is not None and kind[0] == "module":
        return ("module", (kind[1],))
    return None
