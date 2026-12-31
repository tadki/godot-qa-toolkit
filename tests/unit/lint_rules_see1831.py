"""SEE-1831 §SPEC-007 测试补丁面门（挂 seam 目标，与 E4a/E2 并列）。

判定「tests/ 对 src 模块名字的重绑事件」：目标经语法树解析（模块别名、
pkg 根点链、``Name=Name`` 传递、循环元组展开、同文件形参特化），档位六
档——private / reexported / defined_public / opaque / unattributed /
instance。判定依据定稿方案 §2.1 与交付口径 W1–W27：目标模块里不存在的名
字不判（W24）；标准库转出口不判（W23）；测试类 ``self``/``cls`` 与 pytest
夹具对象不判（W22）；tests 自己的模块不判（W25）；测试自建对象实例不判
（W26）；src 类对象的私有方法补丁归私有档（W27，方案 §2.1）；登记接缝只
在定义模块免判（W20）。实例档按 Owner D-009：拦新增、存量不动、不进清零
范围。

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
import json
from collections import defaultdict
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773 import src_files as _default_src_files
from tests.unit.lint_rules_see1773_seam import (
    collect_patch_nodes,
    tests_files as _default_tests_files,
)
from tests.unit.lint_rules_see1831_classify import (  # noqa: F401
    _SRC_PREFIX,
    _call_class_module,
    _call_target_and_symbol,
    _classify_symbol,
    _feed_node,
    _is_private,
    _literal_patch_table,
    _resolve_deferred,
    _Resolver,
    _INSTANCE_TIER,
    _LOCAL,
    _NONCONST,
    _UNRESOLVED,
)

_ROOT = Path(__file__).parents[2]
_BASELINE_JSON = Path(__file__).parent / "see1831_patch_gate_baseline.json"
_SRC_BASELINE_JSON = Path(__file__).parent / "see1831_src_seam_import_baseline.json"
_NARROW_JSON = Path(__file__).parent / "see1831_narrow_review.json"
_ZERO_SCOPE_JSON = Path(__file__).parent / "see1831_zero_scope_names.json"

_SRC_PREFIX = "godot_qa_toolkit"

# 接缝登记表：登记名只在定义模块免判（W20）；改表＝改架构承诺，同提交
# 补正反例并更新 docs/contract.md §3.2（初值＝交付口径第 4 条五名字）。
_SEAM_REGISTRY = {
    "godot_qa_toolkit.gutexec.engine": frozenset({
        "spawn_godot", "run_godot", "spawn_resident_worker",
        "spawn_worker_engine"}),
    "godot_qa_toolkit.gutexec.cold": frozenset({"run_once"}),
}

_PROVEN_TIERS = ("private", "reexported", "defined_public")
_NARROW_TIERS = ("opaque", "unattributed")
_INSTANCE_TIER = "instance"

_UNRESOLVED = "(unresolved)"
_NONCONST = "(nonconst)"

# 总量硬顶：门首基线（f6be5edd 生成）总处数，生成后不改（交付口径第 3 条）。
_INITIAL_EVENT_CAP = 2071


def _is_private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def load_patch_baseline() -> "dict[str, int]":
    data = json.loads(_BASELINE_JSON.read_text(encoding="utf-8"))
    return data["baseline"]


def load_src_seam_baseline() -> "dict[str, int]":
    data = json.loads(_SRC_BASELINE_JSON.read_text(encoding="utf-8"))
    return data["baseline"]


def load_narrow_review() -> list:
    data = json.loads(_NARROW_JSON.read_text(encoding="utf-8"))
    return data["entries"]


def load_zero_scope_names() -> dict:
    return json.loads(_ZERO_SCOPE_JSON.read_text(encoding="utf-8"))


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


def _tail_module(rel: str) -> str:
    """src 仓相对路径 → 模块全名（__init__.py 归包名本身）。"""
    tail = rel[len(f"src/{_SRC_PREFIX}/"):-3]
    if tail.endswith("/__init__"):
        tail = tail[:-len("/__init__")]
    return _SRC_PREFIX + ("." + tail.replace("/", ".") if tail else "")


# ---------------------------------------------------------------- src 命名空间

def _bind_import_kinds(stmt, table, mset, mod) -> None:
    if isinstance(stmt, ast.Import):
        for a in stmt.names:
            if a.name in mset:
                table[a.asname or a.name.split(".")[0]] = "import_src"
            else:
                table[a.asname or a.name.split(".")[0]] = "import_ext"
    elif isinstance(stmt, ast.ImportFrom):
        level = getattr(stmt, "level", 0) or 0
        base = stmt.module or ""
        if level:
            pkg = mod.split(".")
            pkg = pkg[:len(pkg) - (level - 1)] if level > 1 else pkg
            base = ".".join(pkg) + "." + base if base else ".".join(pkg)
        for a in stmt.names:
            full = f"{base}.{a.name}" if base else a.name
            if full in mset:
                table[a.asname or a.name] = "import_src"
            elif base.startswith(_SRC_PREFIX):
                table[a.asname or a.name] = "import_src"
            else:
                table[a.asname or a.name] = "import_ext"


def _top_level_binders(stmt, depth, mset):
    """顶层绑定语句；条件块（try/if）向下一至三层收集（延迟导入门面）。"""
    if depth <= 0:
        return []
    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Assign,
                         ast.AnnAssign, ast.FunctionDef,
                         ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt]
    out: list = []
    if isinstance(stmt, (ast.Try, ast.If)):
        for s in list(stmt.body) + list(getattr(stmt, "orelse", [])) \
                + list(getattr(stmt, "finalbody", [])):
            out.extend(_top_level_binders(s, depth - 1, mset))
        for h in getattr(stmt, "handlers", []):
            for s in h.body:
                out.extend(_top_level_binders(s, depth - 1, mset))
    return out


def src_namespace(files_s):
    """derived：({模块路径: {名字: 种类}})。种类 def/class/assign/
    import_src/import_ext——符号存在性与档位归类（defined_public /
    reexported / 标准库出口不判）的唯一数据源；只遍历缓存 AST 的顶层
    body，不重新解析文本（交付口径第 9 条）。"""
    def compute():
        mset: set = set()
        ns: dict = {}
        for rel, tree in files_s:
            if not rel.startswith(f"src/{_SRC_PREFIX}/"):
                continue
            mod = _tail_module(rel)
            mset.add(mod)
            table: dict = {}
            for st in getattr(tree, "body", []):
                for b in _top_level_binders(st, 3, mset):
                    if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        table[b.name] = "def"
                    elif isinstance(b, ast.ClassDef):
                        table[b.name] = "class"
                    elif isinstance(b, (ast.Import, ast.ImportFrom)):
                        _bind_import_kinds(b, table, mset, mod)
                    elif isinstance(b, (ast.Assign, ast.AnnAssign)):
                        targets = b.targets if isinstance(b, ast.Assign) \
                            else [b.target]
                        for t in targets:
                            if isinstance(t, ast.Name) \
                                    and not t.id.startswith("__"):
                                table[t.id] = "assign"
            ns[mod] = table
        return mset, ns

    return _CACHE.derived("see1831.src_ns", files_s, compute)


def patch_gate_events(files_t=None, files_s=None,
                      prefilter=True) -> "dict[str, int]":
    """全 tests 树的重绑事件计数（键＝档|测试文件|src 模块|符号）。

    ``prefilter=False`` 为预筛关断路径：call 列表换不经函数名预滤的全量
    （等价性对照用，判定结果必须与开启时逐项相等）。"""
    if files_t is None:
        files_t = _default_tests_files()
    if files_s is None:
        files_s = _default_src_files()
    # 扫描域 = 仓内测试文件：bazel 的 pytest venv（tests/unit/_test_*.venv/
    # site-packages）在 runfiles 运行时出现在 tests 树下，不属于仓内补丁面。
    files_t = [(rel, tree) for rel, tree in files_t if ".venv/" not in rel]
    mset, ns = src_namespace(files_s)
    mset_tests = _tests_module_set(files_t)

    def compute_events():
        events: dict = {}
        r = _Resolver(ns, mset, _SEAM_REGISTRY, mset_tests)
        # 局部绑定（首算边际预算：35K+ 节点循环内的属性查找开销）。
        r_func_params_get = r.func_params.get
        r_target = r.target
        r_classify = r.classify_target
        r_emit = r.emit
        r_func_args = r.func_args
        r_func_params = r.func_params
        r_classes_add = r.classes_local.add
        r_callsites_list = r.callsites_list
        r_mod_get = r.mod_alias.get
        r_local_get = r.local_alias.get
        r_loop_get = r.loop_alias.get
        r_inst_get = r.instances.get
        r_deferred_append = r.deferred.append
        r_deferred_seen = r.deferred_seen
        for rel, tree in files_t:
            nodes = collect_patch_nodes(tree)
            if not prefilter:
                nodes = _with_all_calls(tree, nodes)
            r.reset(tree, rel)
            for tag, node, func in nodes:
                # 高频标签内联（读属性 / attr 写全路径 / 普通 Name 调用点 /
                # 函数与类定义），免去每节点函数派发（首算边际预算）；与
                # _feed_node 的判定语义逐字一致（r.func 同步，局部导入键
                # (func, name) 才能命中），逐键对照见交付证据。
                if r.func != func:
                    r.func = func
                if tag == "attr":
                    if node.ctx.__class__ is ast.Load:
                        continue
                    sym = node.attr
                    if sym.startswith("__"):
                        continue
                    recv = node.value
                    if isinstance(recv, ast.Name):
                        rid = recv.id
                        if rid == "self" or rid == "cls":
                            continue
                        if rid in (r_func_params_get(func) or ()):
                            dkey = (func, rid, sym)
                            if dkey not in r_deferred_seen:
                                r_deferred_seen.add(dkey)
                                r_deferred_append((func, rid, sym))
                            continue
                        # Name 接收者快路径（与 name_target 语义一致）：别名/
                        # 实例/类绑定直接内联，免方法派发；模块级绑定优先查
                        # （(None, name) 命中率最高），函数级键仅在该文件存在
                        # 函数局部导入时才查（无局部导入则无遮蔽可能）。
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
                            if ns.get(bmod, {}).get(bcls) == "class" \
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
                if tag == "callany":
                    r_callsites_list.append(node)
                    continue
                if tag == "func":
                    r_func_args[node.name] = [a.arg for a in node.args.args]
                    r_func_params[node.name] = frozenset(
                        a.arg for a in node.args.args) \
                        | frozenset(a.arg for a in node.args.kwonlyargs) \
                        | frozenset(a.arg for a in node.args.posonlyargs)
                    continue
                if tag == "class":
                    r_classes_add(node.name)
                    continue
                if tag == "assign":
                    # 赋值族内联：别名传递 / 构造器实例 / 声明式表（与
                    # _feed_node assign 分支语义逐字一致）。
                    if isinstance(node, ast.Assign):
                        targets, value = node.targets, node.value
                    else:
                        targets, value = [node.target], node.value
                    if isinstance(value, ast.List) and targets \
                            and isinstance(targets[0], ast.Name):
                        for tmod, tsym in _literal_patch_table(value, r):
                            hit = _classify_symbol(tmod, tsym, ns, _SEAM_REGISTRY)
                            if hit is not None:
                                r_emit(hit[0], hit[1], hit[2])
                    if value is None:
                        continue
                    for t in targets:
                        if not isinstance(t, ast.Name):
                            continue
                        tkey = (func, t.id)
                        if isinstance(value, ast.Name):
                            vid = value.id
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
                        if isinstance(value, ast.Call):
                            cls_mod = _call_class_module(value, r)
                            if cls_mod is not None:
                                r.instances[tkey] = cls_mod
                    continue
                if tag == "call":
                    got = _call_target_and_symbol(node, r)
                    if got is None:
                        continue
                    target, sym, raw = got
                    if isinstance(raw, ast.Name):
                        rid = raw.id
                        if rid == "self" or rid == "cls":
                            continue
                        if rid in (r_func_params_get(func) or ()):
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
                        if not isinstance(elt, ast.Name):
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
                            if isinstance(t, ast.Name):
                                r.loop_alias[(func, t.id)] = tuple(mods)
                    continue
                _feed_node(r, tag, node, func)
            _resolve_deferred(r)
            for k, v in r.events.items():
                events[k] = events.get(k, 0) + v
        return events

    # 事件计数派生缓存：同一 (files_t, files_s, prefilter) 组合的重复调用
    # （真实树正门 + offenders + 报告）共享一次分类计算；键用文件 rel 元组
    # 指纹（id 复用会造成陈旧空结果命中），首算口径不受影响（派生缓存清空
    # 后仍实测一次全量）。
    fingerprint = (hash(tuple(rel for rel, _t in files_t)),
                   hash(tuple(rel for rel, _t in files_s)), prefilter)
    return _CACHE.derived(("see1831.patch_events", fingerprint),
                          files_t, compute_events)


def _with_all_calls(tree, nodes):
    """预筛关断：整表换成不经函数名预滤的收集结果（标签与作用域标注
    完全一致，仅 call 预滤不同——等价性对照用）。"""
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


# ---------------------------------------------------------------- src 侧小规则

def _resolve_from_module(importer_mod, node, mset):
    """ImportFrom 的来源模块（含相对导入）；不是确定模块时返回 None。"""
    level = getattr(node, "level", 0) or 0
    base = node.module or ""
    if level == 0:
        return base or None
    if not importer_mod:
        return None
    pkg = importer_mod.split(".")
    pkg = pkg[:len(pkg) - (level - 1)] if level > 1 else pkg
    if base:
        cand = ".".join(pkg) + "." + base
        while cand not in mset and "." in cand:
            cand = cand.rsplit(".", 1)[0]
        return cand if cand in mset else None
    while ".".join(pkg) not in mset and len(pkg) > 1:
        pkg = pkg[:-1]
    joined = ".".join(pkg)
    return joined if joined in mset else None


def src_seam_by_value_imports(files_s) -> "dict[str, int]":
    """登记接缝名的按值导入处（src 侧基线唯一数据源，交付口径第 6 条）。

    预筛：文件文本不含任一登记接缝名则整文件跳过（接缝名是按值导入的
    必要标识符，标识符级严格超集），绝大多数 src 文件免 walk。"""
    mset, _ns = src_namespace(files_s)
    seam_names = {n for names in _SEAM_REGISTRY.values() for n in names}
    counts: dict = {}
    for rel, tree in files_s:
        if not rel.startswith(f"src/{_SRC_PREFIX}/"):
            continue
        text = _CACHE.tree_text(tree)
        if text is not None and not any(n in text for n in seam_names):
            continue
        importer = _tail_module(rel)
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            target = _resolve_from_module(importer, node, mset)
            if target is None:
                continue
            for name in _SEAM_REGISTRY.get(target, ()):
                for a in node.names:
                    if a.name == name:
                        key = f"{importer}|{target}|{name}"
                        counts[key] = counts.get(key, 0) + 1
    return counts


def src_seam_import_offenders(files_s=None,
                              baseline=None) -> "list[str]":
    """门首提交后登记的接缝名不得被别的模块按值导入；既有按值导入处进
    只减不增基线（规则代码从 JSON 读取，不在代码里另写集合）。"""
    if files_s is None:
        files_s = _default_src_files()
    if baseline is None:
        baseline = load_src_seam_baseline()
    counts = src_seam_by_value_imports(files_s)
    problems: list = []
    for key in sorted(counts):
        n = counts[key]
        b = baseline.get(key)
        if b is None:
            problems.append(
                f"{key.replace('|', ' :: ')}: 接缝名被按值导入且未登记"
                "（src 侧小规则）—— 改为模块属性访问，或经 Leader 复核登记")
        elif n > b:
            problems.append(
                f"{key.replace('|', ' :: ')}: 按值导入 {b}→{n} 处上升"
                "（src 侧基线只减不增）")
    for key in sorted(set(baseline) - set(counts)):
        problems.append(
            f"{key.replace('|', ' :: ')}: src 侧基线条目已无对应按值导入"
            "（陈旧）—— 从 see1831_src_seam_import_baseline.json 摘除")
    return problems


# ---------------------------------------------------------------- 清零谓词

def bearer_modules(files_s=None, origin_names=None) -> "set[str]":
    """承接模块：当前 src 树顶层含有任一原始定义名（def/class）的模块
    （动态闭包，方案 §2.6；不绑模块名）。"""
    if files_s is None:
        files_s = _default_src_files()
    if origin_names is None:
        origin_names = set(load_zero_scope_names()["names"])
    _, ns = src_namespace(files_s)
    bearers: set = set()
    for mod, table in ns.items():
        for name, kind in table.items():
            if kind in ("def", "class") and name in origin_names:
                bearers.add(mod)
                break
    return bearers


def clearance_scope(events, origin_names, bearers) -> "dict[str, int]":
    """动态闭包谓词：非 opaque/unattributed/instance 档、符号 ∈ 原始定
    义名集合、目标模块 ∈ 承接模块的键（登记名在分类期已免判，天然不在
    事件里；opaque/归属未明/实例三档不在清零范围，交付口径第 5 条）。"""
    scope: dict = {}
    for key, n in events.items():
        tier, _rel, mod, sym = key.split("|", 3)
        if tier in _NARROW_TIERS or tier == _INSTANCE_TIER:
            continue
        if sym in origin_names and mod in bearers:
            scope[key] = n
    return scope


def clearance_offenders(events, origin_names=None, bearers=None) -> dict:
    """清零核对：范围内现存键（第④批逐批缩减到空即 §SPEC-008 完成）。"""
    if origin_names is None:
        origin_names = set(load_zero_scope_names()["names"])
    if bearers is None:
        bearers = bearer_modules(files_s=_default_src_files(),
                                 origin_names=origin_names)
    scope = clearance_scope(events, origin_names, bearers)
    return {"remaining": scope, "remaining_keys": len(scope),
            "remaining_events": sum(scope.values())}
