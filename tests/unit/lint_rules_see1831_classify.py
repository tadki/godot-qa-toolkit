"""SEE-1831 §SPEC-007 门——分类机器（被 lint_rules_see1831 消费）。

目标解析与档位分类：接收者解析（模块别名/pkg 根点链/Name=Name 传递/循环
元组/构造器实例/形参特化）、符号档位归类、字符串两参切分、patch 族识别、
声明式字面量表、同文件形参特化的延迟归属。常量与规则语义见
lint_rules_see1831 模块说明；本文件不含门入口与基线判定。
"""
from __future__ import annotations

import ast

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773_seam import (
    _is_sys_modules_store,
    collect_patch_nodes,
)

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


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


# ---------------------------------------------------------------- 目标解析

def _descend_module(dotted: str, mset):
    """点路径 → (最长 src 模块前缀, 剩余段列表)。"""
    parts = dotted.split(".")
    for k in range(len(parts), 0, -1):
        cand = ".".join(parts[:k])
        if cand in mset:
            return cand, parts[k:]
    return None, None


class _Resolver:
    """单文件作用域解析器：别名 / 实例 / 形参 / 循环变量的在序映射。

    maps 以 (func, name) 键控（func=None 为模块级），局部名不跨函数泄漏；
    候选节点自带所在函数名（共享收集器记录），形参遮蔽按函数作用域判
    （W15，方案 §2.1 实现要点）。"""

    def __init__(self, ns, mset, registry, mset_tests=None):
        self.ns = ns
        self.mset = mset
        self.mset_tests = mset_tests or set()
        self.mset_all = mset | self.mset_tests
        self.registry = registry
        self.func = None
        self.rel = ""
        self.tree = None
        self.mod_alias: dict = {}
        self.local_alias: dict = {}
        self.pkg_roots: dict = {}
        self.instances: dict = {}
        self.loop_alias: dict = {}
        self.sym_std: dict = {}
        self.sym_src: dict = {}
        self.sym_tests: dict = {}
        self.classes_local: set = set()
        self.func_args: dict = {}
        self.func_params: dict = {}
        self.func_kwonly: dict = {}
        self.deferred: list = []
        self.deferred_seen: set = set()
        self.shadowed: set = set()
        self.callsites: dict = {}
        self.callsites_list: list = []
        self.events: dict = {}

    def reset(self, tree, rel) -> None:
        """单 Resolver 跨文件复用：每文件清空文件内作用域映射。"""
        self.tree = tree
        self.rel = rel
        self.func = None
        self.mod_alias.clear()
        self.local_alias.clear()
        self.pkg_roots.clear()
        self.instances.clear()
        self.loop_alias.clear()
        self.sym_std.clear()
        self.sym_src.clear()
        self.sym_tests.clear()
        self.func_args.clear()
        self.func_params.clear()
        self.func_kwonly.clear()
        self.deferred.clear()
        self.deferred_seen.clear()
        self.shadowed.clear()
        self.callsites.clear()
        self.callsites_list.clear()
        self.classes_local.clear()
        self.events.clear()

    # -- 接收者解析 -------------------------------------------------
    def name_target(self, name):
        key_f, key_n = (self.func, name), (None, name)
        if key_f in self.shadowed:
            return None
        inst = self.instances.get(key_f) or self.instances.get(key_n)
        if inst is not None:
            if inst == _LOCAL:
                return ("instance_local", None)
            return ("instance", inst)
        v = self.mod_alias.get(key_f) or self.mod_alias.get(key_n) \
            or self.local_alias.get(key_f) or self.local_alias.get(key_n) \
            or self.loop_alias.get(key_f) or self.loop_alias.get(key_n)
        if v is not None:
            mods = v if isinstance(v, tuple) else (v,)
            if mods:
                return ("module", mods)
        prefix = self.pkg_roots.get(name)
        if prefix:
            return ("module", (prefix,))
        bind_src = self.sym_src.get(key_f) or self.sym_src.get(key_n)
        if bind_src is not None:
            mod, _, cls = bind_src.rpartition(".")
            if self.ns.get(mod, {}).get(cls) == "class":
                return ("class", mod)
        if name in self.classes_local:
            return ("class_local", None)
        return None

    def target(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.startswith(_SRC_PREFIX):
                mod, rest = _descend_module(node.value, self.mset)
                if mod and not rest:
                    return ("module", (mod,))
            return None
        if isinstance(node, ast.Attribute):
            base, attrs = _chain_resolve(node, self)
            if base is not None and not attrs:
                return ("module", (base,))
            if base is not None and len(attrs) >= 1 \
                    and base in self.mset \
                    and self.ns.get(base, {}).get(attrs[0]) == "class":
                return ("class", base)
            return None
        if isinstance(node, ast.Name):
            return self.name_target(node.id)
        if isinstance(node, ast.Call):
            # W28/K3：import_module 字面量调用作接收者（到达模块）。
            mod = _import_module_literal_module(node, self)
            return ("module", (mod,)) if mod is not None else None
        if isinstance(node, ast.Subscript):
            # K6：sys.modules['src 模块路径'] 整键作接收者。
            return _sys_modules_receiver_target(node, self)
        return None

    # -- 事件 -------------------------------------------------------
    def emit(self, tier, mod, sym, n=1):
        key = f"{tier}|{self.rel}|{mod}|{sym}"
        self.events[key] = self.events.get(key, 0) + n

    def classify_target(self, target, sym):
        if target is None:
            return
        kind, val = target
        if kind == "module":
            if sym == _NONCONST:
                # 非常量名：档位取决于目标可解析性而非符号存在性（W19）。
                for mod in val:
                    if mod in self.mset:
                        self.emit("opaque", mod, sym)
                return
            for mod in val:
                if mod not in self.mset:
                    continue  # tests 自己的模块不判（W25）
                hit = _classify_symbol(mod, sym, self.ns, self.registry)
                if hit is not None:
                    self.emit(hit[0], hit[1], hit[2])
            return
        if kind == "class":
            # src 类对象上的私有方法补丁归私有名一档（W27，方案 §2.1）。
            if _is_private(sym):
                self.emit("private", val, sym)
            return
        if kind == "instance":
            if _is_private(sym) and val != _LOCAL:
                self.emit(_INSTANCE_TIER, val, sym)
            return
        # instance_local / class_local：测试自建对象不判（W22/W26）。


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


def _is_patch_callable(node, r: _Resolver) -> bool:
    """节点是否绑定 unittest.mock 的 patch（裸名 / mock.patch /
    unittest.mock.patch，W8–W10）。"""
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        bound = r.sym_std.get((r.func, cur.id)) \
            or r.sym_std.get((None, cur.id))
        if not bound:
            return False
        chain = [cur.id] + parts[::-1]
        return chain[-1] in ("patch", "object") and any(
            seg in ("mock", "unittest") for seg in chain[:-1]) \
            or (chain == [cur.id] and chain[-1] == "patch")
    return False


def _string_patch_target(dotted, r: _Resolver):
    """字符串目标 → (模块, 符号)：最长模块前缀切分，剩余恰一段才是符号。"""
    mod, rest = _descend_module(dotted, r.mset)
    if mod and len(rest) == 1:
        return (("module", (mod,)), rest[0])
    return None


def _import_module_literal_module(call, r: _Resolver):
    """W28：``import_module`` 字面量调用 → 到达的 src 模块路径或 None。

    两种形态：裸名（``from importlib import import_module``，须有 std
    绑定）与 ``importlib.import_module``（含中间属性链）；首参须是
    ``godot_qa_toolkit`` 前缀的字符串字面量且恰为一个 src 模块路径
    （带尾段的路径不绑定——到达的不是模块对象）。"""
    func = call.func
    if isinstance(func, ast.Name):
        if func.id != "import_module" \
                or not (r.sym_std.get((r.func, func.id))
                        or r.sym_std.get((None, func.id))):
            return None
    elif isinstance(func, ast.Attribute):
        if func.attr != "import_module":
            return None
        cur = func.value
        while isinstance(cur, ast.Attribute):
            cur = cur.value
        if not (isinstance(cur, ast.Name) and cur.id == "importlib"):
            return None
    else:
        return None
    if not call.args:
        return None
    arg = call.args[0]
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            and arg.value.startswith(_SRC_PREFIX)):
        return None
    mod, rest = _descend_module(arg.value, r.mset)
    if mod is None or rest:
        return None
    return mod


def _sys_modules_receiver_target(node, r: _Resolver):
    """K6：``sys.modules['src 模块路径']`` 整键作接收者 → ("module", …)。"""
    base = node.value
    if not (isinstance(base, ast.Attribute) and base.attr == "modules"
            and isinstance(base.value, ast.Name) and base.value.id == "sys"):
        return None
    sl = node.slice
    if not (isinstance(sl, ast.Constant) and isinstance(sl.value, str)
            and sl.value.startswith(_SRC_PREFIX)):
        return None
    mod, rest = _descend_module(sl.value, r.mset)
    if mod is None or rest:
        return None
    return ("module", (mod,))


def _sys_modules_store_emit(target, r: _Resolver) -> None:
    """W29/W30：``sys.modules[字面量] = …`` 落档。键恰为 src 模块路径 →
    整模块替换（module_replace 档，键形见 contract §3.2）；单段私有/公
    有尾段按其本档归类（W29）；非 src 键不判（W23 同口径）、多段尾径
    与模块里不存在的名字不判（W24 同口径）。"""
    sl = target.slice
    if not (isinstance(sl, ast.Constant) and isinstance(sl.value, str)
            and sl.value.startswith(_SRC_PREFIX)):
        return
    mod, rest = _descend_module(sl.value, r.mset)
    if mod is None:
        return
    if not rest:
        r.emit(_MODULE_REPLACE_TIER, mod, _WHOLE_MODULE)
        return
    if len(rest) == 1:
        hit = _classify_symbol(mod, rest[0], r.ns, r.registry)
        if hit is not None:
            r.emit(hit[0], hit[1], hit[2])


def _call_target_and_symbol(node, r: _Resolver):
    """setattr 族 / patch 族调用 → (目标, 符号或 _NONCONST) 或 None。

    三参与关键字传参同形（W11）；两参字符串形态按最长模块前缀切分
    （W2/W3，第二实参为替身值不参与判定）；``patch`` 族只认字符串目标，
    ``patch.object`` 认 (接收者, 名字)。"""
    func = node.func
    args = list(node.args)
    kws = {k.arg: k.value for k in node.keywords if k.arg}
    name_attr = func.attr if isinstance(func, ast.Attribute) \
        else (func.id if isinstance(func, ast.Name) else None)
    if name_attr is None:
        return None
    if name_attr in ("setattr", "delattr"):
        if len(args) == 2 and isinstance(args[0], ast.Constant) \
                and isinstance(args[0].value, str) \
                and args[0].value.startswith(_SRC_PREFIX):
            got = _string_patch_target(args[0].value, r)
            return (got[0], got[1], None) if got else None
        target = args[0] if args else kws.get("target")
        sym_node = args[1] if len(args) > 1 else kws.get("name")
        if target is None:
            return None
        if sym_node is None or not isinstance(sym_node, ast.Constant) \
                or not isinstance(sym_node.value, str):
            return (r.target(target), _NONCONST, target)
        return (r.target(target), sym_node.value, target)
    if name_attr == "object":
        if not isinstance(func, ast.Attribute) \
                or not _is_patch_callable(func.value, r):
            return None
        target = args[0] if args else kws.get("target")
        sym_node = args[1] if len(args) > 1 else kws.get("name")
        if target is None:
            return None
        if sym_node is None or not isinstance(sym_node, ast.Constant) \
                or not isinstance(sym_node.value, str):
            return (r.target(target), _NONCONST, target)
        return (r.target(target), sym_node.value, target)
    if name_attr == "patch":
        if not _is_patch_callable(func, r):
            return None
        if args and isinstance(args[0], ast.Constant) \
                and isinstance(args[0].value, str) \
                and args[0].value.startswith(_SRC_PREFIX):
            got = _string_patch_target(args[0].value, r)
            return (got[0], got[1], None) if got else None
        return None
    return None


def _call_class_module(call, r: _Resolver):
    """构造器调用 → 类的定义模块（仅 src 类，W21 追踪用）；已知的测试侧
    工厂（tests 导入符号、本文件类、std/mock 名）与已解析接收者的方法链
    返回 _LOCAL（W26：写其私有属性不判）；其余 None（W31：未知调用的返
    回值不再当作测试自建对象，私有属性写落归属未明档）。"""
    func = call.func
    if isinstance(func, ast.Name):
        bind = r.sym_src.get((r.func, func.id)) \
            or r.sym_src.get((None, func.id))
        if bind is not None:
            mod, _, cls = bind.rpartition(".")
            if r.ns.get(mod, {}).get(cls) == "class":
                return mod
        if func.id in r.classes_local:
            return _LOCAL
        if r.sym_std.get((r.func, func.id)) \
                or r.sym_std.get((None, func.id)) \
                or r.sym_tests.get((r.func, func.id)) \
                or r.sym_tests.get((None, func.id)) \
                or r.mod_alias.get((r.func, func.id)) \
                or r.mod_alias.get((None, func.id)) \
                or r.local_alias.get((r.func, func.id)) \
                or r.local_alias.get((None, func.id)):
            return _LOCAL
        return None
    if isinstance(func, ast.Attribute):
        base, attrs = _chain_resolve(func, r)
        if base in r.mset and len(attrs) == 1 \
                and r.ns.get(base, {}).get(attrs[0]) == "class":
            return base
        if base is not None:
            # src 类链 / src 模块方法调用 / tests 侧工厂：保持自建语义
            # （W31 只收窄「解析不到」的调用，不扩大既有静默面）。
            return _LOCAL
        root = func.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name) \
                and (r.sym_std.get((r.func, root.id))
                     or r.sym_std.get((None, root.id))):
            return _LOCAL
        return None
    return None


def _chain_resolve(node, r: _Resolver):
    """属性链 → (最长模块前缀〔src 或 tests〕, 剩余属性段)。逐级下降：
    中间段是子模块则继续前进，否则记为属性。"""
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if not isinstance(cur, ast.Name):
        return None, None
    base = r.mod_alias.get((r.func, cur.id)) \
        or r.mod_alias.get((None, cur.id)) \
        or r.local_alias.get((r.func, cur.id)) \
        or r.local_alias.get((None, cur.id))
    if base is None:
        base = r.pkg_roots.get(cur.id)
    if base is None:
        return None, None
    attrs = []
    for part in parts[::-1]:
        cand = base + "." + part
        if cand in r.mset_all:
            base = cand
        else:
            attrs.append(part)
    return base, attrs


def _literal_patch_table(value, r: _Resolver):
    """声明式字面量补丁表（Name = [(site, "模块路径", "符号"), ...]）→
    [(模块, 符号)]；模块字段须命中 src 模块集（静态解析通道，交付口径
    第 2 条；不占用窄复核名额）。"""
    rows = []
    for elt in value.elts:
        if not isinstance(elt, ast.Tuple) or len(elt.elts) < 3:
            continue
        mod_c, sym_c = elt.elts[1], elt.elts[2]
        if not (isinstance(mod_c, ast.Constant)
                and isinstance(mod_c.value, str)
                and mod_c.value in r.mset
                and isinstance(sym_c, ast.Constant)
                and isinstance(sym_c.value, str)
                and sym_c.value):
            continue
        rows.append((mod_c.value, sym_c.value))
    return rows


def _feed_node(r: _Resolver, tag, node, func) -> None:
    r.func = func
    if tag == "attr":
        # 热路径快速返回：读上下文不构成重绑（占属性节点大头）。
        if node.ctx.__class__ is ast.Load:
            return
        sym = node.attr
        if sym.startswith("__"):
            return
        recv = node.value
        if isinstance(recv, ast.Name):
            if recv.id in ("self", "cls"):
                return
            if recv.id in (r.func_params.get(func) or ()):
                # 形参遮蔽优先于模块别名（W15）；归属走同文件形参特化（W14）。
                dkey = (func, recv.id, sym)
                if dkey not in r.deferred_seen:
                    r.deferred_seen.add(dkey)
                    r.deferred.append((func, recv.id, sym))
                return
        target = r.target(node.value)
        if target is not None:
            r.classify_target(target, sym)
            return
        if _is_private(sym):
            r.emit("unattributed", _UNRESOLVED, sym)
        return
    if tag == "callany":
        if isinstance(node.func, ast.Name):
            r.callsites.setdefault(node.func.id, []).append(node)
        return
    if tag == "class":
        r.classes_local.add(node.name)
        return
    if tag == "call":
        got = _call_target_and_symbol(node, r)
        if got is None:
            return
        target, sym, raw = got
        if isinstance(raw, ast.Name):
            if raw.id in ("self", "cls"):
                return
            if raw.id in (r.func_params.get(func) or ()):
                dkey = (func, raw.id, sym)
                if dkey not in r.deferred_seen:
                    r.deferred_seen.add(dkey)
                    r.deferred.append((func, raw.id, sym))
                return
        if target is not None:
            r.classify_target(target, sym)
            return
        if sym == _NONCONST or _is_private(sym):
            r.emit("unattributed", _UNRESOLVED, sym)
        return
    if tag == "import":
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in r.mset:
                    if a.asname:
                        r.mod_alias[(None, a.asname)] = a.name
                    else:
                        r.pkg_roots[a.name.split(".")[0]] = _SRC_PREFIX
                elif a.name.startswith("tests.") or a.name == "tests":
                    if a.asname:
                        r.mod_alias[(None, a.asname)] = a.name
                    else:
                        r.pkg_roots[a.name.split(".")[0]] = "tests"
                elif a.name.split(".")[0] in ("unittest", "mock"):
                    r.sym_std[(None, a.asname
                               or a.name.split(".")[0])] = True
            return
        base = node.module or ""
        for a in node.names:
            full = f"{base}.{a.name}" if base else a.name
            bind = a.asname or a.name
            if base == "unittest.mock" and a.name in ("mock", "patch"):
                r.sym_std[(None, bind)] = True
            elif full in r.mset:
                r.mod_alias[(None, bind)] = full
            elif full in r.mset_tests or base == "tests" \
                    or base.startswith("tests."):
                r.mod_alias[(None, bind)] = full
            elif base == "unittest" and a.name == "mock":
                r.sym_std[(None, bind)] = True
            elif base.startswith(_SRC_PREFIX):
                r.sym_src[(None, bind)] = full
            elif base == "tests" or base.startswith("tests."):
                # tests 包内符号导入：不进模块名绑定（W25 由模块名绑定
                # 承接），记 tests 侧符号面供 W26/W31 的工厂判别。
                r.sym_tests[(None, bind)] = full
            else:
                r.sym_std[(None, bind)] = True
        return
    if tag == "assign":
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        else:
            targets, value = [node.target], node.value
        if isinstance(value, ast.List) and targets \
                and isinstance(targets[0], ast.Name):
            for mod, sym in _literal_patch_table(value, r):
                hit = _classify_symbol(mod, sym, r.ns, r.registry)
                if hit is not None:
                    r.emit(hit[0], hit[1], hit[2])
        if value is None:
            return
        for t in targets:
            if not isinstance(t, ast.Name):
                if _is_sys_modules_store(t):
                    _sys_modules_store_emit(t, r)
                continue
            key = (func, t.id)
            had_alias = key in r.mod_alias or key in r.local_alias \
                or (None, t.id) in r.mod_alias
            if isinstance(value, ast.Name):
                v = r.mod_alias.get((func, value.id)) \
                    or r.mod_alias.get((None, value.id)) \
                    or r.local_alias.get((func, value.id)) \
                    or r.local_alias.get((None, value.id)) \
                    or r.loop_alias.get((func, value.id)) \
                    or r.loop_alias.get((None, value.id))
                if v is not None:
                    r.local_alias[key] = v
                    continue
                inst = r.instances.get((func, value.id)) \
                    or r.instances.get((None, value.id))
                if inst is not None:
                    r.instances[key] = inst
                    continue
            # 别名被同名赋值覆盖：此后该名字在本作用域不再指向模块
            # （方案 §2.1 opaque 档的「别名被覆盖」形态）。
            if had_alias:
                r.shadowed.add(key)
                r.shadowed.discard((None, t.id))
                r.local_alias.pop(key, None)
                r.local_alias.pop((None, t.id), None)
            if isinstance(value, ast.Call):
                # W28：import_module 字面量到达模块 → 绑模块别名。
                got_mod = _import_module_literal_module(value, r)
                if got_mod is not None:
                    r.local_alias[key] = got_mod
                    continue
                cls_mod = _call_class_module(value, r)
                if cls_mod is not None:
                    r.instances[key] = cls_mod
        return
    if tag == "for":
        iter_node = node.iter
        elts = iter_node.elts if isinstance(iter_node, (ast.Tuple,
                                                        ast.List)) else None
        if elts is None:
            return
        mods = []
        for elt in elts:
            if not isinstance(elt, ast.Name):
                return
            v = r.mod_alias.get((func, elt.id)) \
                or r.mod_alias.get((None, elt.id)) \
                or r.local_alias.get((func, elt.id)) \
                or r.local_alias.get((None, elt.id))
            if v is None:
                return
            mods.append(v)
        targets = node.target.elts if isinstance(node.target,
                                                 ast.Tuple) else [node.target]
        for t in targets:
            if isinstance(t, ast.Name):
                r.loop_alias[(func, t.id)] = tuple(mods)
        return
    if tag == "func":
        a_node = node.args
        # 位置索引含仅位置形参（posonly 只能按位置传，idx 对齐调用点
        # 实参序）；kw-only 形参单列（W32 按关键字实参归属）。
        r.func_args[node.name] = [a.arg
                                  for a in a_node.posonlyargs + a_node.args]
        r.func_params[node.name] = frozenset(r.func_args[node.name]) \
            | frozenset(a.arg for a in a_node.kwonlyargs)
        if a_node.kwonlyargs:
            r.func_kwonly[node.name] = tuple(a.arg
                                             for a in a_node.kwonlyargs)
        return



def _resolve_deferred(r: _Resolver) -> None:
    """同文件形参特化（W14）：形参接收者的候选按该函数全部调用点实参归
    属；无调用点或任一实参不可解析为 src 模块 → 不产生事件（W15）。"""
    if not r.deferred:
        return
    sites: dict = {}
    for node in r.callsites_list:
        if isinstance(node.func, ast.Name):
            sites.setdefault(node.func.id, []).append(node)
    for func, param, sym in r.deferred:
        arg_names = r.func_args.get(func) or []
        kwonly = param in (r.func_kwonly.get(func) or ())
        if param in arg_names:
            idx = arg_names.index(param)
        elif not kwonly:
            continue
        calls = sites.get(func) or []
        if not calls:
            # W15：本文件无任何以模块实参的调用点 → 不产生事件。
            continue
        mods: list = []
        ok = True
        for cs in calls:
            if kwonly:
                # W32：kw-only 形参按关键字实参归属（按位置传在运行期
                # 本就不成立，等价于实参不可归属）。
                arg = None
                for kw in cs.keywords:
                    if kw.arg == param:
                        arg = kw.value
                        break
            else:
                arg = cs.args[idx] if len(cs.args) > idx else None
                for kw in cs.keywords:
                    if kw.arg == param:
                        arg = kw.value
            t = r.target(arg) if arg is not None else None
            if t is None or t[0] != "module":
                ok = False
                break
            mods.extend(t[1])
        if not ok:
            # 调用点存在但实参运行期不可归属 → 归属未明档（窄复核通道）。
            r.emit("unattributed", _UNRESOLVED, sym)
            continue
        for mod in dict.fromkeys(mods):
            hit = _classify_symbol(mod, sym, r.ns, r.registry)
            if hit is not None:
                r.emit(hit[0], hit[1], hit[2])


