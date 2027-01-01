"""SEE-1831 §SPEC-007 测试补丁面门（挂 seam 目标，与 E4a/E2 并列）。

判定「tests/ 对 src 模块名字的重绑事件」：目标经语法树解析（模块别名、
pkg 根点链、``Name=Name`` 传递、循环元组展开、同文件形参特化——含
keyword-only 形参按关键字实参归属（W32）、``import_module`` 字面量到达
的模块（W28）与 ``sys.modules`` 字面量写入（W29 私有/公有尾段、W30 整
模块替换，键形见 contract §3.2）），档位七档——private / reexported /
defined_public / opaque / unattributed / instance / module_replace。判
定依据定稿方案 §2.1 与交付口径 W1–W32：目标模块里不存在的名字不判
（W24）；标准库转出口不判（W23）；测试类 ``self``/``cls`` 与 pytest 夹
具对象不判（W22）；tests 自己的模块不判（W25）；测试自建对象实例不判
（W26，仅限调用目标可确定为测试树定义类或 mock 工厂的情形）；未知调
用的返回值不当作测试自建对象、私有属性写落归属未明档（W31）；src 类对
象的私有方法补丁归私有档（W27，方案 §2.1）；登记接缝只在定义模块免判
（W20）。实例档按 Owner D-009：拦新增、存量不动、不进清零范围。

基线在 ``f6be5edd`` 上一次生成（键＝档|测试文件|src 模块|符号，值＝处
数），四向 exact-match 加总量硬顶 ``_INITIAL_EVENT_CAP``；已证明目标是
src 的三档无登记通道；opaque / unattributed 新键走窄复核登记
（``see1831_narrow_review.json``，按文件加档计数限定，带 reason）。E4a、
E2 判定零改动；节点收集复用
``lint_rules_see1773_seam.collect_patch_nodes``（E4a 纯重构后的共享遍历），
src 符号表只遍历缓存 AST 的顶层 body（交付口径第 9 条：不重解析文本）。

文本预筛不可构造严格超集（归属未明档不需要任何标识符即可出现），故本门
不做文本预筛；候选预筛在共享收集器内完成且为判定面必要条件——call 函数
名标识符 ∈ ``_PATCH_CALL_NAMES``（标识符级），属性重绑要求 ``ctx`` ∈
{Store, Del}（结构必要条件）。
"""
from __future__ import annotations

import ast
import gc as _gc

# 热路径身份比较用的 AST 类常量（免每节点模块属性查找）。
_A_NAME = ast.Name
_A_CALL = ast.Call
_A_LIST = ast.List
_A_ASSIGN = ast.Assign
_A_IMPORT = ast.Import
_A_LOAD = ast.Load
_A_ATTRIBUTE = ast.Attribute
_A_CONSTANT = ast.Constant
import json
from collections import defaultdict
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773 import src_files as _default_src_files
from tests.unit.lint_rules_see1773_seam import (
    _is_sys_modules_store,
    collect_patch_nodes,
    tests_files as _default_tests_files,
)
from tests.unit.lint_rules_see1831_classify import (  # noqa: F401
    _SRC_PREFIX,
    _BUILTIN_LOCAL_FACTORIES,
    _call_class_module,
    _call_sys_modules_write,
    _call_target_and_symbol,
    _classify_symbol,
    _feed_node,
    _import_module_arrival_kind,
    _import_module_call_p,
    _import_module_literal_module,
    _is_private,
    _is_sys_modules_store as _is_sys_modules_store,
    _literal_patch_table,
    _modules_key_emit,
    _modules_read_kind,
    _modules_store_slice,
    _resolve_deferred,
    _string_patch_target,
    _Resolver,
    _INSTANCE_TIER,
    _NARROW_TIERS,
    _LOCAL,
    _NONCONST,
    _UNRESOLVED,
)
from tests.unit.lint_rules_see1831_src_side import (  # noqa: F401
    _src_files_no_gc as _src_files_no_gc,
    load_src_seam_baseline as load_src_seam_baseline,
    load_zero_scope_names as load_zero_scope_names,
    _SEAM_REGISTRY as _SEAM_REGISTRY,
    src_namespace as src_namespace,
    src_seam_by_value_imports as src_seam_by_value_imports,
    src_seam_import_offenders as src_seam_import_offenders,
    bearer_modules as bearer_modules,
    clearance_scope as clearance_scope,
    clearance_offenders as clearance_offenders,
)

_ROOT = Path(__file__).parents[2]
_BASELINE_JSON = Path(__file__).parent / "see1831_patch_gate_baseline.json"
_NARROW_JSON = Path(__file__).parent / "see1831_narrow_review.json"

_SRC_PREFIX = "godot_qa_toolkit"


_PROVEN_TIERS = ("private", "reexported", "defined_public")
_INSTANCE_TIER = "instance"

_UNRESOLVED = "(unresolved)"
_NONCONST = "(nonconst)"

# 总量硬顶：门首基线（f6be5edd 生成、判定面补齐后重生成）总处数，生成后
# 不改（交付口径第 3 条）。
_INITIAL_EVENT_CAP = 2091


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def load_patch_baseline() -> "dict[str, int]":
    data = json.loads(_BASELINE_JSON.read_text(encoding="utf-8"))
    return data["baseline"]


def load_narrow_review() -> list:
    data = json.loads(_NARROW_JSON.read_text(encoding="utf-8"))
    return data["entries"]


# ---------------------------------------------------------------- 模块集合

def _tests_module_set(files_t) -> "set[str]":
    """tests 包内模块名集合（含包名本身），供 W25 的 tests 模块绑定与
    点链解析；从 files_t 的 rel 路径派生，不读文件。"""
    out: set = {"tests"}
    for rel, _tree in files_t:
        if rel.startswith("tests/") and rel.endswith(".py"):
            parts = rel[:-3].split("/")
            for k in range(2, len(parts) + 1):
                out.add(".".join(parts[:k]))
    return out


_EMIT_CAND_CACHE: dict = {}

# 文件级活跃 call 名单（标识符级必要条件）：判定面可能由这些名字的调用
# 发事件。getattr 与裸 import_module 调用在本门从不发事件（前者只属 E4a
# 通道；后者只有作为赋值值或 setattr 接收者才被消费，两种形态各自带来
# assign/call(setattr) 活跃候选），不进名单。
_EMIT_CALL_NAMES = frozenset({
    "setattr", "delattr", "patch", "object", "setitem", "dict", "update"})
_MODULES_CALL_NAMES = frozenset({"setitem", "dict", "update"})

# 门侧工作视图缓存（按 nodes 列表对象强引用）：滤掉 callany（只作形参特
# 化调用点，循环尾统一物化）与私有名 Load 属性读（E4a B 通道候选，门内
# ctx=Load 直接 continue），使首算热环免每 run 重建过滤列表。
_GATE_NODES_CACHE: dict = {}


def _gate_nodes(nodes):
    key = id(nodes)
    hit = _GATE_NODES_CACHE.get(key)
    if hit is not None and hit[0] is nodes:
        return hit[1]
    out = [item for item in nodes
           if item[0] != "callany"
           and not (item[0] == "attr"
                    and item[1].ctx.__class__ is _A_LOAD)]
    _GATE_NODES_CACHE[key] = (nodes, out)
    return out


# 函数形参表预计算缓存：键取首尾 AST 对象身份（解析缓存保证 AST 稳定，
# files_t 列表在派生缓存清空后会重建为新对象，列表 id 不可作键）。
# func_args/func_params/func_kwonly 事实与内联逐字相同，在共享候选遍历
# （_COLLECT_CACHE）上一次性派生，首算热环内免 10K 级逐函数构建。
_FUNCINFO_CACHE: dict = {}


def _gate_funcinfo(files_t):
    if not files_t:
        return {}
    key = (len(files_t), id(files_t[0][1]), id(files_t[-1][1]))
    hit = _FUNCINFO_CACHE.get(key)
    if hit is not None and hit[0][0] is files_t[0][1] \
            and hit[0][1] is files_t[-1][1]:
        return hit[1]
    out: dict = {}
    for rel, tree in files_t:
        args: dict = {}
        params: dict = {}
        kwonly: dict = {}
        for tag, node, _f in collect_patch_nodes(tree):
            if tag != "func":
                continue
            a_node = node.args
            if not a_node.kwonlyargs and not a_node.posonlyargs:
                names = [a.arg for a in a_node.args]
                args[node.name] = names
                params[node.name] = tuple(names)
                continue
            names = [a.arg for a in a_node.posonlyargs + a_node.args]
            args[node.name] = names
            params[node.name] = frozenset(names) \
                | frozenset(a.arg for a in a_node.kwonlyargs)
            if a_node.kwonlyargs:
                kwonly[node.name] = tuple(a.arg for a in a_node.kwonlyargs)
        if args:
            out[rel] = (args, params, kwonly)
    _FUNCINFO_CACHE[key] = ((files_t[0][1], files_t[-1][1]), out)
    return out


def _file_has_emit_candidates(nodes) -> bool:
    """文件候选里是否含可能发事件的类别（活跃 call / Store-Del attr /
    声明表或 modules 写赋值）。结果按 nodes 列表对象缓存（强引用持
    nodes 防 id 复用）。"""
    key = id(nodes)
    hit = _EMIT_CAND_CACHE.get(key)
    if hit is not None and hit[0] is nodes:
        return hit[1]
    flag = False
    for tag, node, _f in nodes:
        if tag == "call":
            f = node.func
            na = f.attr if f.__class__ is _A_ATTRIBUTE else \
                (f.id if f.__class__ is _A_NAME else None)
            if na in _EMIT_CALL_NAMES:
                flag = True
                break
            continue
        if tag == "attr" and node.ctx.__class__ is not _A_LOAD:
            flag = True
            break
        if tag == "assign":
            val = getattr(node, "value", None)
            if (val is not None and val.__class__ is ast.List) \
                    or _has_sys_modules_store(node):
                flag = True
                break
    _EMIT_CAND_CACHE[key] = (nodes, flag)
    return flag


def _has_sys_modules_store(node) -> bool:
    """assign/delete 候选是否为 ``X.modules[...] = …`` 形态（W29/W30/W40
    判定面的文件级在场必要条件；``sys`` 字面限定在判定侧按导入绑定收
    紧）。"""
    targets = getattr(node, "targets", None)
    if targets is None:
        targets = [node.target]
    return any(_is_sys_modules_store(x) for x in targets)


def patch_gate_events(files_t=None, files_s=None,
                      prefilter=True) -> "dict[str, int]":
    """全 tests 树的重绑事件计数（键＝档|测试文件|src 模块|符号）。

    ``prefilter=False`` 为预筛关断路径（等价性对照用，判定须逐项相等）。"""
    if files_t is None:
        files_t = _default_tests_files()
    if files_s is None:
        files_s = _src_files_no_gc()

    def _filter_no_venv():
        # 扫描域 = 仓内测试文件（bazel 的 runfiles venv 树不属于补丁面）。
        return [(rel, tree) for rel, tree in files_t if ".venv/" not in rel]

    # 过滤结果同样缓存，使同一输入列表多次调用共享稳定 id、命中事件派生缓存。
    files_t = _CACHE.derived(
        "see1831.patch_files_no_venv", files_t, _filter_no_venv)
    mset, ns = src_namespace(files_s)
    mset_tests = _tests_module_set(files_t)
    # 解析器外层构造、闭包共享（r 作形参会让文件自扫描生自指事件）。
    r = _Resolver(ns, mset, _SEAM_REGISTRY, mset_tests)
    fileinfo = _gate_funcinfo(files_t)

    def compute_events():
        events: dict = {}
        # 全量分类期间暂停 GC（freeze_once 同精神；已关则保持关闭）。
        gc_was = _gc.isenabled()
        _gc.disable()
        try:
            return _compute_events_body(events)
        finally:
            if gc_was:
                _gc.enable()

    def _compute_events_body(events):
        # 局部绑定（首算边际预算：35K+ 节点循环内的属性查找开销）。
        r_func_params_get = r.func_params.get
        r_target = r.target
        r_classify = r.classify_target
        r_emit = r.emit
        r_func_args = r.func_args
        r_func_params = r.func_params
        r_func_kwonly = r.func_kwonly
        r_classes_add = r.classes_local.add
        r_classes_local = r.classes_local
        r_mod_get = r.mod_alias.get
        r_local_get = r.local_alias.get
        r_loop_get = r.loop_alias.get
        r_inst_get = r.instances.get
        r_deferred_append = r.deferred.append
        r_deferred_seen = r.deferred_seen
        r_symsrc_get = r.sym_src.get
        r_sym_src = r.sym_src
        r_mset = r.mset
        r_mset_tests = r.mset_tests
        r_mod_alias = r.mod_alias
        r_sym_std = r.sym_std
        r_sym_std_get = r.sym_std.get
        r_sym_tests_get = r.sym_tests.get
        r_pkg_roots = r.pkg_roots
        cur_func = None
        for rel, tree in files_t:
            nodes = collect_patch_nodes(tree)
            if not prefilter:
                nodes = _with_all_calls(tree, nodes)
            if not _file_has_emit_candidates(nodes):
                continue  # 无调用/属性写/声明表候选的文件不可能产生补丁事件
            r.reset(tree, rel)
            fi = fileinfo.get(rel)
            if fi is not None:
                # func 分支的形参事实由 _gate_funcinfo 预计算（逐字同构）。
                r.func_args.update(fi[0])
                r.func_params.update(fi[1])
                r.func_kwonly.update(fi[2])
            for tag, node, func in _gate_nodes(nodes):
                # 高频标签内联（判定语义与 _feed_node 逐字一致，r.func
                # 同步、局部导入键 (func, name) 才能命中）。
                if func is not cur_func:
                    r.func = func
                    cur_func = func
                if tag == "attr":
                    if node.ctx.__class__ is _A_LOAD:
                        continue
                    sym = node.attr
                    if sym.startswith("__"):
                        continue
                    recv = node.value
                    if recv.__class__ is _A_NAME:
                        rid = recv.id
                        if rid == "self" or rid == "cls":
                            continue
                        if rid in (r_func_params_get(func) or ()) \
                                and r_local_get((func, rid)) is None \
                                and (func, rid) not in r.shadowed:
                            # 形参遮蔽（W15）；重绑定的形参落常规解析（D10）。
                            dkey = (func, rid, sym)
                            if dkey not in r_deferred_seen:
                                r_deferred_seen.add(dkey)
                                r_deferred_append((func, rid, sym))
                            continue
                        # Name 接收者快路径（name_target 同义，模块级键优先）。
                        key_n = (None, rid)
                        key_f = (func, rid)
                        inst = r_inst_get(key_n) or r_inst_get(key_f)
                        if inst is not None:
                            if inst != _LOCAL and _is_private(sym):
                                r_emit(_INSTANCE_TIER, inst, sym)
                            continue
                        v = r_mod_get(key_n) or r_mod_get(key_f) \
                            or r_local_get(key_n) or r_local_get(key_f) \
                            or r_loop_get(key_f) or r_loop_get(key_n)
                        if v is not None:
                            for mod in (v if isinstance(v, tuple) else (v,)):
                                if mod in mset:
                                    hit = _classify_symbol(mod, sym, ns,
                                                           _SEAM_REGISTRY)
                                    if hit is not None:
                                        r_emit(hit[0], hit[1], hit[2])
                            continue
                        prefix = r.pkg_roots.get(rid)
                        if prefix:
                            hit = _classify_symbol(prefix, sym, ns, _SEAM_REGISTRY)
                            if hit is not None:
                                r_emit(hit[0], hit[1], hit[2])
                            continue
                        bind_src = r.sym_src.get(key_n) or r.sym_src.get(key_f)
                        if bind_src is not None:
                            bmod, _, bcls = bind_src.rpartition(".")
                            t3 = ns.get(bmod)
                            if t3 is not None                                     and t3.get(bcls) == "class" \
                                    and _is_private(sym):
                                r_emit("private", bmod, sym)
                            continue
                        if _is_private(sym):
                            r_emit("unattributed", _UNRESOLVED, sym)
                        continue
                    target = r_target(recv)
                    if target is not None:
                        r_classify(target, sym)
                        continue
                    if sym.startswith("_"):
                        r_emit("unattributed", _UNRESOLVED, sym)
                    continue
                if tag == "func":
                    # 形参事实由 _gate_funcinfo 在文件开头整表装载（预计
                    # 算逐字同构），热环内免逐函数构建。
                    continue
                if tag == "class":
                    r_classes_add(node.name)
                    continue
                if tag == "assign":
                    # 赋值族内联（别名/构造器实例/声明式表，同 _feed_node）。
                    if node.__class__ is _A_ASSIGN:
                        targets, value = node.targets, node.value
                    elif node.__class__ is ast.Delete:
                        # W40：modules 映射整键删除。
                        for t in node.targets:
                            sl = _modules_store_slice(t, r)
                            if sl is not None:
                                _modules_key_emit(sl, r)
                        continue
                    else:
                        targets, value = [node.target], node.value
                    if value.__class__ is _A_LIST and targets \
                            and targets[0].__class__ is _A_NAME:
                        for tmod, tsym in _literal_patch_table(value, r):
                            hit = _classify_symbol(tmod, tsym, ns, _SEAM_REGISTRY)
                            if hit is not None:
                                r_emit(hit[0], hit[1], hit[2])
                    if value is None:
                        continue
                    for t in targets:
                        if t.__class__ is not ast.Name:
                            # modules 映射写入（W29/W30/W41，判定按绑定收紧）。
                            sl = _modules_store_slice(t, r)
                            if sl is not None:
                                _modules_key_emit(sl, r)
                            continue
                        tkey = (func, t.id)
                        if value.__class__ is _A_NAME:
                            vid = value.id
                            if func is None:
                                # 模块级赋值：两作用域键相同，免重复键构
                                # 造与同一键的重复查找。
                                v = r_mod_get((None, vid)) \
                                    or r_local_get((None, vid)) \
                                    or r_loop_get((None, vid))
                                if v is not None:
                                    r.local_alias[tkey] = v
                                    continue
                                inst = r_inst_get((None, vid))
                            else:
                                v = r_mod_get((func, vid)) or r_mod_get((None, vid)) \
                                    or r_local_get((func, vid)) \
                                    or r_local_get((None, vid)) \
                                    or r_loop_get((func, vid)) \
                                    or r_loop_get((None, vid))
                                if v is not None:
                                    r.local_alias[tkey] = v
                                    continue
                                inst = r_inst_get((func, vid)) \
                                    or r_inst_get((None, vid))
                            if inst is not None:
                                r.instances[tkey] = inst
                                continue
                        if value.__class__ is _A_CALL:
                            # W28/W33/W34：import_module 按导入绑定解析；
                            # 字面量恰为 src 模块 → 模块别名；绝对非 src
                            # 模块路径 → 已解析、非 src（静默）；其余（相
                            # 对/带尾段/非字面量）→ 不绑定（W34 归属未明）。
                            if _import_module_call_p(value, r):
                                kind = _import_module_arrival_kind(value, r)
                                if kind[0] == "module":
                                    r.local_alias[tkey] = kind[1]
                                elif kind[0] == "nonsrc":
                                    r.instances[tkey] = _LOCAL
                                continue
                            vf = value.func
                            if vf.__class__ is _A_NAME:
                                vid2 = vf.id
                                key_f2 = (func, vid2)
                                key_n2 = (None, vid2)
                                bind2 = r_symsrc_get(key_f2) \
                                    or r_symsrc_get(key_n2)
                                bmod2, _, bcls2 = bind2.rpartition(".") \
                                    if bind2 else ("", "", "")
                                t2 = ns.get(bmod2) if bind2 else None
                                if t2 is not None \
                                        and t2.get(bcls2) == "class":
                                    r.instances[tkey] = bmod2
                                elif vid2 in r_classes_local \
                                        or vid2 in _BUILTIN_LOCAL_FACTORIES \
                                        or r_mod_get(key_f2) \
                                        or r_mod_get(key_n2) \
                                        or r_local_get(key_f2) \
                                        or r_local_get(key_n2) \
                                        or r_sym_std_get(key_f2) \
                                        or r_sym_std_get(key_n2) \
                                        or r_sym_tests_get(key_f2) \
                                        or r_sym_tests_get(key_n2):
                                    # W26：已知的测试侧工厂（tests 导入
                                    # 符号、本文件类、std/mock 名、内建
                                    # 构造器）保持自建语义。
                                    r.instances[tkey] = _LOCAL
                                # W31：未知调用返回值不绑定，私有属性写
                                # 落归属未明档。
                            else:
                                cls_mod = _call_class_module(value, r)
                                if cls_mod is not None:
                                    r.instances[tkey] = cls_mod
                            continue
                        if value.__class__ is ast.Subscript:
                            # W44：modules['src 模块'] 字面取值 → 模块别
                            # 名；非 src 字面键 → 已解析、非 src（静默）；
                            # 非字面量键 → 不绑定（动态落归属未明）。
                            kind = _modules_read_kind(value, r)
                            if kind is not None:
                                if kind[0] == "module":
                                    r.local_alias[tkey] = kind[1]
                                else:
                                    r.instances[tkey] = _LOCAL
                                continue
                    continue
                if tag == "call":
                    # 快路径：两参位置式 setattr/delattr（其余走原函数）。
                    nf = node.func
                    na = nf.attr if nf.__class__ is _A_ATTRIBUTE else \
                        (nf.id if nf.__class__ is _A_NAME else None)
                    # modules 映射的 setitem/patch.dict/update 写形态
                    # （W35–W39/W41/W47）。
                    if na in _MODULES_CALL_NAMES \
                            and _call_sys_modules_write(node, r):
                        continue
                    # 仅 setattr 内联；delattr 留在 classify 唯一活路径
                    # （双路径冗余会让单点变异杀不死）。
                    if na == "setattr" and len(node.args) == 2 \
                            and not node.keywords:
                        a0, a1 = node.args
                        if a0.__class__ is _A_CONSTANT \
                                and isinstance(a0.value, str) \
                                and a0.value.startswith(_SRC_PREFIX):
                            got = _string_patch_target(a0.value, r)
                            if got is not None:
                                r_classify(got[0], got[1])
                            continue
                        sym = a1.value if (a1.__class__ is _A_CONSTANT
                                           and isinstance(a1.value,
                                                          str)) \
                            else _NONCONST
                        raw = a0
                        target = r_target(raw)
                    else:
                        got = _call_target_and_symbol(node, r)
                        if got is None:
                            continue
                        target, sym, raw = got
                    if raw.__class__ is _A_NAME:
                        rid = raw.id
                        if rid == "self" or rid == "cls":
                            continue
                        if rid in (r_func_params_get(func) or ()) \
                                and r_local_get((func, rid)) is None \
                                and (func, rid) not in r.shadowed:
                            dkey = (func, rid, sym)
                            if dkey not in r_deferred_seen:
                                r_deferred_seen.add(dkey)
                                r_deferred_append((func, rid, sym))
                            continue
                    if target is not None:
                        r_classify(target, sym)
                        continue
                    if sym == _NONCONST or _is_private(sym):
                        r_emit("unattributed", _UNRESOLVED, sym)
                    continue
                if tag == "for":
                    iter_node = node.iter
                    elts = iter_node.elts if isinstance(iter_node,
                                                        (ast.Tuple,
                                                         ast.List)) else None
                    if elts is None:
                        continue
                    mods = []
                    ok = True
                    for elt in elts:
                        if elt.__class__ is not ast.Name:
                            ok = False
                            break
                        v = r_mod_get((func, elt.id)) or r_mod_get((None, elt.id)) \
                            or r_local_get((func, elt.id)) \
                            or r_local_get((None, elt.id))
                        if v is None:
                            ok = False
                            break
                        mods.append(v)
                    if ok and mods:
                        targets = node.target.elts if isinstance(
                            node.target, ast.Tuple) else [node.target]
                        for t in targets:
                            if t.__class__ is _A_NAME:
                                r.loop_alias[(func, t.id)] = tuple(mods)
                    continue
                # import 内联（语义与 _feed_node import 分支一致）。
                if node.__class__ is _A_IMPORT:
                    for a in node.names:
                        nm = a.name
                        if nm in r_mset:
                            if a.asname:
                                r_mod_alias[(None, a.asname)] = nm
                            else:
                                r_pkg_roots[nm.partition(".")[0]] \
                                    = _SRC_PREFIX
                        elif nm.startswith("tests.") or nm == "tests":
                            if a.asname:
                                r_mod_alias[(None, a.asname)] = nm
                            else:
                                r_pkg_roots[nm.partition(".")[0]] = "tests"
                        else:
                            root = nm.partition(".")[0]
                            if root == "unittest" or root == "mock":
                                r_sym_std[(None, a.asname or root)] = True
                            elif nm == "sys":
                                r.sym_sys[(None, a.asname or "sys")] = True
                            elif root == "importlib":
                                r.sym_importlib_mod[(None, a.asname
                                                     or root)] = True
                    continue
                base = node.module or ""
                for a in node.names:
                    an = a.name
                    bind = a.asname or an
                    full = f"{base}.{an}" if base else an
                    if base == "unittest.mock" \
                            and (an == "mock" or an == "patch"):
                        r_sym_std[(None, bind)] = True
                    elif full in r_mset:
                        r_mod_alias[(None, bind)] = full
                    elif full in r_mset_tests or base == "tests" \
                            or base.startswith("tests."):
                        r_mod_alias[(None, bind)] = full
                    elif base == "unittest" and an == "mock":
                        r_sym_std[(None, bind)] = True
                    elif base == "sys" and an == "modules":
                        r.sym_modules[(None, bind)] = True
                    elif base == "importlib" and an == "import_module":
                        r.sym_import_fn[(None, bind)] = True
                    elif base.startswith(_SRC_PREFIX):
                        r_sym_src[(None, bind)] = full
                    elif base == "tests" or base.startswith("tests."):
                        # tests 包内符号导入：不进模块名绑定（W25 由模块
                        # 名绑定承接），记 tests 侧符号面供 W26/W31 工厂判别。
                        r_sym_tests[(None, bind)] = full
                    else:
                        r_sym_std[(None, bind)] = True
            if r.deferred:
                r.callsites_list.extend(
                    item[1] for item in nodes if item[0] == "callany")
                r.func = nodes[-1][2] if nodes else None
            _resolve_deferred(r)
            for k, v in r.events.items():
                events[k] = events.get(k, 0) + v
        return events

    fingerprint = (hash(tuple(rel for rel, _t in files_t)),
                   hash(tuple(rel for rel, _t in files_s)), prefilter)
    # 事件派生缓存：键用 rel 元组指纹（id 复用会命中陈旧结果）。
    return _CACHE.derived(("see1831.patch_events", fingerprint),
                          files_t, compute_events)


def _with_all_calls(tree, nodes):
    """预筛关断：换不经函数名预滤的收集结果（等价性对照用）。"""
    return collect_patch_nodes(tree, all_calls=True)


def patch_gate_report(files_t=None, files_s=None) -> dict:
    """趋势报告：分档计数、窄复核登记覆盖的键单列（交付口径第 7 条）。"""
    events = patch_gate_events(files_t, files_s)
    caps = {(e["file"], e["tier"]): e["cap"]
            for e in load_narrow_review()}
    per_tier: dict = {}
    narrow_covered = []
    for key, n in sorted(events.items()):
        tier, rel = key.split("|", 2)[:2]
        per_tier[tier] = per_tier.get(tier, 0) + n
        if tier in _NARROW_TIERS and (rel, tier) in caps:
            narrow_covered.append({"key": key, "count": n,
                                   "cap": caps[(rel, tier)]})
    return {"per_tier": per_tier, "total": sum(per_tier.values()),
            "narrow_covered": narrow_covered, "cap": _INITIAL_EVENT_CAP}


def baseline_problems(events, baseline, cap,
                      narrow_entries=()) -> "list[str]":
    """四向 exact-match 棘轮 + 总量硬顶 + 窄复核放行（纯函数，自检直
    测）；下降与上升的提示文案都带建议 base 值（交付口径第 3 条）。"""
    problems: list = []
    for e in narrow_entries:
        problems.extend(narrow_review_problems([e]))
    caps: dict = {}
    for e in narrow_entries:
        if e.get("tier") in _NARROW_TIERS:
            caps[(e["file"], e["tier"])] = e["cap"]
    # 窄复核按（文件, 档）合计处数判定（交付口径第 7 条补注）。
    narrow_totals: dict = defaultdict(int)
    for key, n in events.items():
        tier, rel = key.split("|", 2)[:2]
        if tier in _NARROW_TIERS:
            narrow_totals[(rel, tier)] += n
    for key in sorted(events):
        n = events[key]
        b = baseline.get(key)
        tier, rel = key.split("|", 2)[:2]
        if b is None:
            if tier in _NARROW_TIERS:
                limit = caps.get((rel, tier))
                if limit is not None and narrow_totals[(rel, tier)] <= limit:
                    continue
                if limit is None:
                    problems.append(
                        f"{key.replace('|', ' :: ')}: 新增 {tier} 档补丁 x{n}"
                        "（窄复核）—— 经 Leader 复核登记"
                        " see1831_narrow_review.json（文件+档+计数上限+reason）"
                        "，或改走公开接缝")
                else:
                    problems.append(
                        f"{key.replace('|', ' :: ')}: {tier} 补丁合计 "
                        f"{narrow_totals[(rel, tier)]} 超出窄复核登记上限 "
                        f"{limit} —— 涨限须再复核登记")
            else:
                problems.append(
                    f"{key.replace('|', ' :: ')}: 新增 {tier} 档补丁 x{n}"
                    "（已证明目标是 src，无登记通道）—— 改走公开接缝或接缝登记表")
        elif n > b:
            if tier in _NARROW_TIERS:
                limit = caps.get((rel, tier))
                if limit is not None and narrow_totals[(rel, tier)] <= limit:
                    continue
            problems.append(
                f"{key.replace('|', ' :: ')}: 补丁 {b}→{n} 处上升（只减不增）"
                f"—— 建议复核后收紧基线到 {n}")
        elif n < b:
            problems.append(
                f"{key.replace('|', ' :: ')}: 补丁 {b}→{n} 处下降未收紧"
                f"—— 建议把基线值改为 {n}")
    for key in sorted(set(baseline) - set(events)):
        problems.append(
            f"{key.replace('|', ' :: ')}: 基线条目已无对应补丁（陈旧）"
            "—— 从 see1831_patch_gate_baseline.json 摘除")
    total_b = sum(baseline.values())
    if total_b > cap:
        problems.append(
            f"基线总处数 {total_b} 超出总量硬顶 {cap}"
            "（_INITIAL_EVENT_CAP）—— 基线只允许减少")
    total_e = sum(events.values())
    if total_e > cap:
        problems.append(
            f"当前树总处数 {total_e} 超出总量硬顶 {cap}—— 判定面或基线异常")
    return problems


def narrow_review_problems(entries) -> "list[str]":
    """窄复核登记校验：已证明是 src 的档、非法上限、缺 reason、重复条目
    一律拒绝（交付口径第 7 条：逃逸尝试被拒）。"""
    problems: list = []
    seen: set = set()
    for e in entries:
        tier = e.get("tier")
        rel = e.get("file")
        cap = e.get("cap")
        if tier in _PROVEN_TIERS:
            problems.append(
                f"窄复核登记被拒：{rel} 档 {tier} —— 已证明目标是 src 的档"
                "没有登记通道")
        elif tier not in _NARROW_TIERS:
            problems.append(
                f"窄复核登记被拒：{rel} 档 {tier} —— 非可登记档位")
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
            problems.append(
                f"窄复核登记被拒：{rel} 档 {tier} —— 计数上限必须为正整数")
        if not (e.get("reason") or "").strip():
            problems.append(
                f"窄复核登记被拒：{rel} 档 {tier} —— 缺 reason"
                "（调用点核查结论）")
        pair = (rel, tier)
        if pair in seen:
            problems.append(
                f"窄复核登记被拒：{rel} 档 {tier} —— 重复条目")
        seen.add(pair)
    return problems


def patch_gate_offenders(files) -> "list[str]":
    """门入口（签名固定 (files)，src 树内部自取）：在场守卫 + 基线比对 +
    src 侧小规则。"""
    problems: list = []
    if len(files) < 600:
        problems.append(
            f"扫描域失效：测试文件数 {len(files)} < 600（E5 在场守卫）")
    events = patch_gate_events(files)
    if not events:
        problems.append("扫描域失效：真实树零补丁事件（E5 在场守卫）")
    baseline = load_patch_baseline()
    if not baseline:
        problems.append("基线为空（E5 判定面失效风险）")
    problems.extend(baseline_problems(events, baseline,
                                      _INITIAL_EVENT_CAP,
                                      load_narrow_review()))
    problems.extend(src_seam_import_offenders())
    return problems

