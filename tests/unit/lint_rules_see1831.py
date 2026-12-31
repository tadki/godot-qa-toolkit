"""SEE-1831 §SPEC-007 测试补丁面治理·门（第④-1 步立门，规则模块）。

判「补丁重绑事件」：``tests/`` 全树（含 ``tests/support`` 与 conftest）
里把 ``src`` 模块命名空间的名字换掉的语句。与 E4a（管"引用"）并列、
E4a/E2 判定零改动；``_PATCH_SEAM_NOTES`` 不动（其披露职责由本门基线
取代，文档注明）。

六档（基线键 = (档, 测试文件, src 模块, 符号)，值 = 处数）：
- ``private``       私有名：目标 src 模块、符号 ``_`` 开头。写法集合见
  正反例表（``tests/unit/test_see1831_patch_gate_cases.py`` 模块说明）：
  任意接收者（模块别名 / 点链模块引用 / 模块路径字符串）的三参
  ``setattr`` 与 ``monkeypatch.setattr``、``delattr`` 族、直接赋值族
  （含增广 / 标注 / ``del``）、``mock.patch`` 与 ``patch.object``、
  ``importlib.import_module`` 与 ``sys.modules`` 字面量、循环元组展开
  的静态解析、声明式字面量补丁表。
- ``reexported``    转进口公有名：目标模块只是转进口（符号在其顶部
  import 绑定，最终来源是 src）。
- ``defined_public`` 定义点公有名：公有函数 / 类 / 变量的绑定名打在
  定义模块上；接缝登记表里的名字例外（免判）。
- ``opaque``        不透明：目标是 src 模块但符号名不是常量（来自
  变量 / 调用 / 属性）。
- ``unknown``       归属未明：接收者解析不到已知模块，符号却是私有
  字面量或非常量。
- ``instance``      实例成员：接收者不是模块名而是实例对象、符号
  ``_`` 开头的属性补丁（自建 ``Mock``/``SimpleNamespace`` 等直接构造
  的接收者不判；经夹具 / 工厂函数取得的实例按 Owner 答复 D-009 进
  基线只减不增、不进清零范围）。

不判：环境变量、字典项、工作目录；标准库与第三方目标（含 src 模块
按值导入的标准库函数）；测试自建对象；目标模块里不存在的名字；
私有名的只读引用（归 E4a）。

基线 ``see1831_patch_gate_baseline.json`` 只在门首提交生成一次，之后
不重生成；棘轮四向（新键红 / 计数上升红 / 计数下降未收紧红 / 条目
消失未摘红）加总量硬顶（``_INITIAL_EVENT_CAP``），门输出附建议
base 值。目标已证明是 src 的三档（private/reexported/defined_public）
没有登记通道；``opaque``/``unknown`` 两档的新键走窄复核通道（带
``reason``，按测试文件计数限定，见 ``NARROW_REVIEW_LIMITS``）。

接缝登记表 ``_SEAM_REGISTRY``：初值为 ``gutexec/engine.py`` 的四个
进程拉起原语（``spawn_godot``/``run_godot``/``spawn_resident_worker``/
``spawn_worker_engine``）加 ``gutexec/cold.py`` 的 ``run_once``；
登记名只在定义点免判（打在转进口上的仍按 reexported 档判）。
``run_mutation`` 等候选逐名附审定材料（``_SEAM_CANDIDATES``），由
Leader 审定后入表；初版名单由 Leader 报 Owner 知会。

src 侧配套 ``src_seam_import_offenders``：门首提交之后登记的接缝名
不得被别的模块按值导入（否则打在定义点的补丁不生效）；engine 四原
语既有的按值导入处进只减不增基线 ``src_seam_import_baseline.json``；
``runner`` 侧的按值绑定是既有兼容桥语义，保留（见 ``_SRC_SIDE_ALLOW``）。

扫描域在场守卫：收集到的 ``tests`` 文件数不足 600 时判定直接抛出
哨兵错误（防扫描域意外塌缩成空集后全绿）。
"""
from __future__ import annotations

import ast
import json
import re
from collections import defaultdict
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773 import src_files as _src_files
from tests.unit.lint_rules_see1773_seam import (
    src_module_set as _src_module_set,
    tests_files as _tests_files,
)

_ROOT = Path(__file__).parents[2]
_BASELINE_JSON = Path(__file__).parent / "see1831_patch_gate_baseline.json"
_SRC_SIDE_BASELINE_JSON = Path(__file__).parent / "src_seam_import_baseline.json"

MIN_TESTS_FILES = 600

_TIERS = ("private", "reexported", "defined_public", "opaque", "unknown",
          "instance")

# 门首提交钉定的初始总事件数硬顶（基线对账后写定；生成后不改）。
_INITIAL_EVENT_CAP = 0  # 门首提交流程填入实际值

# 接缝登记表初值（§SPEC-007 交付口径第 4 条：初值五个名字照
# description）。登记名只在定义点免判。
_SEAM_REGISTRY: "dict[str, set[str]]" = {
    "src/godot_qa_toolkit/gutexec/engine.py": {
        "spawn_godot", "run_godot", "spawn_resident_worker",
        "spawn_worker_engine",
    },
    "src/godot_qa_toolkit/gutexec/cold.py": {"run_once"},
}

# 门首提交之后登记的接缝名（本批为空集；后续批次追加须随台账）。
_SEAM_REGISTERED_AFTER_GATE: "set[tuple[str, str]]" = set()

# 候选审定材料（不入表，Leader 审定）：逐名附「为什么应作为接缝」的
# 事实依据与现存量（打补丁的测试文件数），供裁定。
_SEAM_CANDIDATES: "dict[str, dict[str, str]]" = {
    "godot_qa_toolkit.mutation.runner_batch.run_mutation": {
        "依据": "变异执行唯一公开入口；多个测试文件以其为编排级替身点",
        "现况": "定义于 mutation/runner_batch.py（第②批拆分承接）；"
                "打在 runner.run_mutation 的既有补丁经模块属性转发仍命中",
    },
    "godot_qa_toolkit.measurement.increment_baseline._run_baseline_snapshot": {
        "依据": "基线快照唯一入口；增量 / 测量测试以其为基线替身点",
        "现况": "定义于 measurement/increment_baseline.py",
    },
    "godot_qa_toolkit.gutexec.cold._seam_chain": {
        "依据": "冷腿接缝链装配点（RunRequest 缺省回落）；注入测试"
                "以其为总替身点",
        "现况": "定义于 gutexec/cold.py",
    },
}

# src 侧小规则：既有按值导入基线（(src 文件, 按值导入的接缝名)；只减
# 不增）。runner 侧的按值绑定是既有兼容桥语义（_SRC_SIDE_ALLOW 保留）。
_SRC_SEAM_IMPORT_BASELINE: "set[tuple[str, str]]" = {
    ("src/godot_qa_toolkit/gutexec/resident.py", "spawn_resident_worker"),
    ("src/godot_qa_toolkit/gutexec/resident.py", "run_godot"),
    ("src/godot_qa_toolkit/gutexec/cold.py", "spawn_godot"),
    ("src/godot_qa_toolkit/gherkin/addon.py", "spawn_godot"),
    ("src/godot_qa_toolkit/gherkin/mutate_runner.py", "spawn_godot"),
    ("src/godot_qa_toolkit/gherkin/suite.py", "spawn_godot"),
    ("src/godot_qa_toolkit/gherkin/run.py", "spawn_godot"),
    ("src/godot_qa_toolkit/measurement/shadowio.py", "spawn_godot"),
    ("src/godot_qa_toolkit/coverage/runner.py", "spawn_godot"),
    ("src/godot_qa_toolkit/mutation/identity.py", "run_godot"),
    ("src/godot_qa_toolkit/measurement/recipe.py", "run_godot"),
    ("src/godot_qa_toolkit/gutexec/_prewarm.py", "run_godot"),
    ("src/godot_qa_toolkit/projectroot.py", "run_godot"),
}

# runner 侧按值绑定（既有兼容桥语义，保留不判）。
_SRC_SIDE_ALLOW: "set[tuple[str, str]]" = {
    ("src/godot_qa_toolkit/mutation/runner_support.py", "resolve_exec_scheme"),
    ("src/godot_qa_toolkit/mutation/runhelp.py", "resolve_exec_scheme"),
    ("src/godot_qa_toolkit/mutation/worker_channel.py", "resolve_exec_scheme"),
}

# 窄复核通道计数限定（opaque/unknown 两档：按测试文件的登记键数上限）。
NARROW_REVIEW_LIMITS = {"per_file_keys": 20}


# ─────────────────────────── 接收者解析 ───────────────────────────

def _src_top_defs(src_map):
    """{(模块路径: {顶层绑定名: 'def'|'class'|'assign'|'import'})}。"""
    out = {}
    for mod, txt in src_map.items():
        names = {}
        try:
            t = ast.parse(txt)
        except SyntaxError:
            out[mod] = names
            continue
        for n in t.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names[n.name] = "def"
            elif isinstance(n, ast.ClassDef):
                names[n.name] = "class"
            elif isinstance(n, ast.Assign):
                for tg in n.targets:
                    for sub in ast.walk(tg):
                        if isinstance(sub, ast.Name):
                            names.setdefault(sub.id, "assign")
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                names.setdefault(n.target.id, "assign")
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    names.setdefault(a.asname or a.name.split(".")[0], "import")
        out[mod] = names
    return out


def _src_import_binds(src_map):
    """{(src 模块: {顶部 import 绑定名: 目标模块路径或名字})}。"""
    out = {}
    for mod, txt in src_map.items():
        binds = {}
        try:
            t = ast.parse(txt)
        except SyntaxError:
            out[mod] = binds
            continue
        for n in t.body:
            if isinstance(n, ast.ImportFrom) and n.module:
                for a in n.names:
                    nm = a.asname or a.name
                    binds[nm] = f"{n.module}.{a.name}"
            elif isinstance(n, ast.Import):
                for a in n.names:
                    nm = a.asname or a.name
                    binds[nm] = a.name
        out[mod] = binds
    return out


def _resolve_chain(first: str, attrs: "list[str]", aliases,
                   module_set) -> "str | None":
    """`first.a.b.c` 逐段解析成 godot_qa_toolkit.* 模块全名；失败 None。"""
    cur = aliases.get(first)
    if cur is None:
        if first == "godot_qa_toolkit":
            cur = "godot_qa_toolkit"
        else:
            return None
    for part in attrs:
        cand = f"{cur}.{part}"
        if cand in module_set:
            cur = cand
        else:
            break
    return cur if cur in module_set else None


_SELF_CTOR_TAIL = ("Mock", "MagicMock", "SimpleNamespace", "Namespace",
                   "FakeGodot", "FakeSession", "FakeLegs", "FakePopen")


def _self_constructed_names(tree) -> "set[str]":
    """被本地自建对象直接构造赋值的变量名（实例成员档排除集）。"""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            nm = None
            if isinstance(f, ast.Name):
                nm = f.id
            elif isinstance(f, ast.Attribute):
                nm = f.attr
            if nm and (nm in ("Mock", "MagicMock", "SimpleNamespace")
                       or nm.endswith(_SELF_CTOR_TAIL)
                       or nm.endswith(("Fake", "Stub"))):
                for sub in ast.walk(n):
                    if isinstance(sub, ast.Name) and isinstance(
                            sub.ctx, ast.Store):
                        out.add(sub.id)
    return out


# ─────────────────────────── 事件收集 ───────────────────────────

_PATCH_FUNCS = {"setattr", "delattr"}
_MOCK_MARKERS = ("monkeypatch", "mock", "mocker", "patch")
_PREFILTER_WORDS = ("setattr", "delattr", "monkeypatch", "mock.patch",
                    "patch.object", "import_module", "sys.modules")


def _patch_call_kind(node) -> "str | None":
    f = node.func
    if isinstance(f, ast.Name) and f.id in _PATCH_FUNCS:
        return f.id
    if isinstance(f, ast.Attribute):
        recv = f.value
        recv_name = ""
        if isinstance(recv, ast.Name):
            recv_name = recv.id
        elif isinstance(recv, ast.Attribute):
            recv_name = recv.attr
        if f.attr in _PATCH_FUNCS:
            return f.attr
        if f.attr == "patch" and recv_name in _MOCK_MARKERS:
            return "mock_patch"
        if f.attr == "patch_object" and recv_name in _MOCK_MARKERS:
            return "patch_object"
        if f.attr == "import_module":
            return "import_module"
    return None


def _attr_chain(node):
    """Attribute 链展开：`a.b.c` → (`a`, [`b`, `c`])；非链 None。"""
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        return cur.id, list(reversed(parts))
    return None


def _const_str(node) -> "str | None":
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _module_path_split(path: str, module_set) -> "tuple[str | None, str]":
    """最长模块前缀切分：路径串 → (模块全名或 None, 余尾符号)。"""
    parts = path.split(".")
    for i in range(len(parts), 0, -1):
        cand = ".".join(parts[:i])
        if cand in module_set:
            return cand, ".".join(parts[i:])
    return None, path


def _function_params(fn_node) -> "set[str]":
    a = fn_node.args
    out = {arg.arg for arg in a.posonlyargs + a.args + a.kwonlyargs}
    if a.vararg:
        out.add(a.vararg.arg)
    if a.kwarg:
        out.add(a.kwarg.arg)
    return out


def _walk_scoped(tree):
    """作用域感知遍历：(node, nearest_function_params | None)。
    模块级语句 params=None；函数体内的节点 params=最近函数的形参集
    （嵌套函数各自取自己的形参——同文件形参特化按函数作用域判，不按
    文件判，方案 2.1 实现要点）。"""
    results = []

    def visit(node, params):
        results.append((node, params))
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, _function_params(child))
            elif isinstance(child, ast.Lambda):
                a = child.args
                ps = {arg.arg for arg in a.posonlyargs + a.args + a.kwonlyargs}
                if a.vararg:
                    ps.add(a.vararg.arg)
                if a.kwarg:
                    ps.add(a.kwarg.arg)
                visit(child, ps)
            else:
                visit(child, params)

    visit(tree, None)
    return results


def collect_raw_events(tree):
    """单遍收集的粗事件列表（不含分档）。

    形态：
    - ("call", kind, recv_node, sym_const|None, sym_node, lineno)
    - ("attr", Attribute Store/Del 节点, lineno)
    - ("sysmod", 模块路径串, 符号, lineno)
    - ("table", 元组表元素 [(recv_expr, sym_const)], lineno)（声明式
      补丁表的静态解析产物）
    """
    out = []
    for node, params in _walk_scoped(tree):
        if isinstance(node, ast.Call):
            kind = _patch_call_kind(node)
            if kind in ("setattr", "delattr"):
                if len(node.args) >= 2:
                    out.append(("call", kind, node.args[0],
                                _const_str(node.args[1]), node.args[1],
                                node.lineno, params))
            elif kind == "mock_patch":
                if node.args and _const_str(node.args[0]) is not None:
                    first = _const_str(node.args[0])
                    if len(node.args) >= 2 and _const_str(node.args[1]) \
                            is not None and "." not in first:
                        out.append(("call", kind, ast.parse(
                            first, mode="eval").body,
                            _const_str(node.args[1]), node.args[1],
                            node.lineno, params))
                    else:
                        mod, _, sym = first.rpartition(".")
                        out.append(("call", kind,
                                    ast.parse(mod, mode="eval").body, sym,
                                    node.args[0], node.lineno, params))
            elif kind == "patch_object":
                if len(node.args) >= 2 and _const_str(node.args[1]) is not None:
                    out.append(("call", kind, node.args[0],
                                _const_str(node.args[1]), node.args[1],
                                node.lineno, params))
            elif kind == "import_module":
                if node.args and isinstance(node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str):
                    v = node.args[0].value
                    mod, _, sym = v.rpartition(".")
                    if sym.startswith("_"):
                        out.append(("sysmod", mod, sym, node.lineno, None))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store):
            v = node.value
            if isinstance(v, ast.Name) and v.id == "sys" \
                    or isinstance(v, ast.Attribute) and v.attr == "modules":
                key = _const_str(getattr(node.slice, "value", None))
                if key is not None and key.startswith("godot_qa_toolkit"):
                    mod, _, sym = key.rpartition(".")
                    if sym.startswith("_"):
                        out.append(("sysmod", mod, sym, node.lineno, None))
        elif isinstance(node, ast.Attribute) and isinstance(
                node.ctx, (ast.Store, ast.Del)) and node.attr.startswith("_"):
            out.append(("attr", node, node.lineno, params))
        elif isinstance(node, ast.Assign):
            # 声明式字面量补丁表：模块级/函数级 list/tuple of (recv, "sym", v)
            if isinstance(node.value, (ast.List, ast.Tuple)) and node.value.elts:
                first = node.value.elts[0]
                if isinstance(first, (ast.Tuple, ast.List)) \
                        and len(first.elts) >= 2 \
                        and _const_str(first.elts[1]) is not None:
                    pairs = []
                    for elt in node.value.elts:
                        if isinstance(elt, (ast.Tuple, ast.List)) \
                                and len(elt.elts) >= 2 \
                                and _const_str(elt.elts[1]) is not None:
                            pairs.append((elt.elts[0], _const_str(elt.elts[1])))
                    if pairs:
                        out.append(("table", pairs, node.lineno, None))
    return out


def resolve_receiver(recv_node, aliases, module_set, self_ctor):
    """接收者 → (src 模块全名 | "__instance__" | "__unknown__")。"""
    if isinstance(recv_node, ast.Constant) and isinstance(
            recv_node.value, str) and recv_node.value.startswith(
            "godot_qa_toolkit"):
        mod, _ = _module_path_split(recv_node.value, module_set)
        return mod or "__unknown__"
    if isinstance(recv_node, ast.Attribute):
        chain = _attr_chain(recv_node)
        if chain is not None:
            first, attrs = chain
            resolved = _resolve_chain(first, attrs, aliases, module_set)
            if resolved is not None:
                return resolved
        return "__instance__"
    if isinstance(recv_node, ast.Name):
        nm = recv_node.id
        if nm in aliases:
            return aliases[nm]
        if nm == "godot_qa_toolkit":
            return "godot_qa_toolkit"
        return "__instance__"
    return "__instance__"


def classify_events(raw, aliases, module_set, self_ctor, src_defs,
                    src_imports, test_rel):
    """粗事件 → 六档细事件 [(tier, src_mod, symbol, lineno, kind)]。"""
    out = []
    for ev in raw:
        kind = ev[0]
        if kind == "attr":
            node, lineno, params = ev[1], ev[2], ev[3]
            chain = _attr_chain(node)
            if chain is None:
                continue
            first, attrs = chain
            resolved = _resolve_chain(first, attrs, aliases, module_set)
            if resolved is None:
                sym = attrs[-1] if attrs else ""
                if sym.startswith("_"):
                    out.append(("instance", "(instance)", sym, lineno, "attr"))
                continue
            sym = attrs[-1] if attrs else ""
            registry = _SEAM_REGISTRY.get(
                "src/" + resolved.replace(".", "/") + ".py", set())
            if sym and sym in registry and sym in src_defs.get(
                    resolved, set()):
                continue  # 接缝登记表定义点免判
            if params and first in params:
                continue  # 形参同名遮蔽（函数作用域判）：局部对象非模块补丁
            out.extend(_classify_one(resolved, sym, lineno, "attr",
                                     test_rel, src_defs, src_imports))
            continue
        if kind == "table":
            pairs, lineno, params = ev[1], ev[2], ev[3]
            for recv_node, sym in pairs:
                mod = resolve_receiver(recv_node, aliases, module_set,
                                       self_ctor)
                out.extend(_classify_one(mod, sym, lineno, "table", test_rel,
                                         src_defs, src_imports))
            continue
        if kind == "sysmod":
            mod, sym, lineno = ev[1], ev[2], ev[3]
            out.append(("private", mod, sym, lineno, "sysmod"))
            continue
        _, call_kind, recv_node, sym_const, sym_node, lineno, params = ev
        sym = sym_const if sym_const is not None else (
            _const_str(sym_node) if isinstance(sym_node, ast.Constant) else
            None)
        # 形参同名遮蔽（按函数作用域判）：接收者名是当前函数形参时，
        # 它是局部对象不是模块 → 不按模块别名解析（零事件；方案 2.1
        # 实现要点 + 未实测项已补正反例）。
        if params and isinstance(recv_node, ast.Name) \
                and recv_node.id in params:
            continue
        mod = resolve_receiver(recv_node, aliases, module_set, self_ctor)
        out.extend(_classify_one(mod, sym, lineno, call_kind, test_rel,
                                 src_defs, src_imports))
    return out


def _classify_one(mod, sym, lineno, call_kind, test_rel, src_defs,
                  src_imports):
    if mod == "__unknown__":
        if sym and (sym.startswith("_") or sym is None):
            return [("unknown", "(unresolved)", sym or "(nonconst)",
                     lineno, call_kind)]
        return []
    if mod == "__instance__":
        if sym and sym.startswith("_"):
            return [("instance", "(instance)", sym, lineno, call_kind)]
        return []
    names = src_defs.get(mod, set())
    if sym is None:
        return [("opaque", mod, "(nonconst)", lineno, call_kind)]
    registry = _SEAM_REGISTRY.get(
        "src/" + mod.replace(".", "/") + ".py", set())
    if sym in names:
        if sym in registry:
            return []  # 接缝登记表定义点免判
        if sym.startswith("_"):
            return [("private", mod, sym, lineno, call_kind)]
        return [("defined_public", mod, sym, lineno, call_kind)]
    binds = src_imports.get(mod, {})
    if sym in binds:
        return [("reexported", mod, sym, lineno, call_kind)]
    if sym.startswith("_"):
        # 私有名在目标模块不存在：非重绑事件 → 不判
        return []
    # 公有名在目标模块不存在 → 不判
    return []


def patch_gate_events(files_t=None, files_s=None) -> "dict[tuple[str, str, str, str], list[int]]":
    """{(档, 测试文件, src 模块, 符号): [行号...]}（共享派生缓存；
    含扫描域在场守卫）。门内部自持 src + tests 两棵树。"""

    if files_t is None:
        files_t = _tests_files()
    if files_s is None:
        files_s = _src_files

    def compute():
        if len(files_t) < MIN_TESTS_FILES:
            raise RuntimeError(
                f"扫描域在场守卫失败：tests 文件数 {len(files_t)} < "
                f"{MIN_TESTS_FILES}（SEE-1831 §SPEC-007）——扫描域意外塌缩，"
                "判定拒绝输出")
        module_set = _src_module_set()
        # src 信息从 src_files() 独立获取（不走 files_t 参数——files_t 只含 tests 树）
        from tests.unit.lint_rules_see1773 import src_files as _get_src_files
        src_map = {}
        for rel, tree in _get_src_files():
            if rel.startswith("src/godot_qa_toolkit"):
                mod = rel[len("src/"):-3].replace("/", ".")
                src_map[mod] = _CACHE.tree_text(tree) or ""
        src_defs = _src_top_defs(src_map)
        src_imports = _src_import_binds(src_map)
        out: "dict[tuple[str, str, str, str], list[int]]" = defaultdict(list)
        for rel, tree in files_t:
            if not rel.startswith("tests/"):
                continue
            text = _CACHE.tree_text(tree)
            # 合成样本（tree_text=None）跳过预筛但照常判定
            if text is not None:
                if not any(w in text for w in _PREFILTER_WORDS) \
                        and not re.search(r"\.\w+\s*=[^=]", text) \
                        and not re.search(r"\.\w+\s*\+=|\bdel\s+\w+\.\w+", text):
                    continue
            if not any(w in text for w in _PREFILTER_WORDS) \
                    and not re.search(r"\.\w+\s*=[^=]", text) \
                    and not re.search(r"\.\w+\s*\+=|\bdel\s+\w+\.\w+", text):
                continue
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name in module_set:
                            aliases[a.asname or a.name.split(".")[0]] = a.name
                elif isinstance(node, ast.ImportFrom) and node.module \
                        and node.module.startswith("godot_qa_toolkit"):
                    for a in node.names:
                        full = f"{node.module}.{a.name}"
                        if full in module_set:
                            aliases[a.asname or a.name] = full
            self_ctor = _self_constructed_names(tree)
            raw = collect_raw_events(tree)
            evs = classify_events(raw, aliases, module_set, self_ctor,
                                  src_defs, src_imports, rel)
            for tier, src_mod, sym, lineno, kind in evs:
                out[(tier, rel, src_mod, sym)].append(lineno)
        return dict(out)

    return _CACHE.derived("see1831.patch_events", files_t, compute)


# ─────────────────────────── 门与基线 ───────────────────────────

def load_patch_baseline() -> "dict[tuple[str, str, str, str], int]":
    data = json.loads(_BASELINE_JSON.read_text(encoding="utf-8"))
    out = {}
    for k, v in data["baseline"].items():
        tier, test_rel, src_mod, sym = k.split("|", 3)
        out[(tier, test_rel, src_mod, sym)] = v
    return out


def _baseline_key(tier, test_rel, src_mod, sym) -> str:
    return "|".join((tier, test_rel, src_mod, sym))


def patch_gate_offenders(files) -> "list[str]":
    """§SPEC-007 门：六档补丁重绑事件与基线比对（四向棘轮 + 总量硬顶），
    末条输出建议 base 值。"""
    n_files = len(files)
    if n_files < MIN_TESTS_FILES:
        raise RuntimeError(
            f"扫描域在场守卫失败：tests 文件数 {n_files} < "
            f"{MIN_TESTS_FILES}（SEE-1831 §SPEC-007）——扫描域意外塌缩，"
            "判定拒绝输出")
    cur = patch_gate_events(files)
    base = load_patch_baseline()

    problems = []
    for k in sorted(cur):
        tier, test_rel, src_mod, sym = k
        n = len(cur[k])
        b = base.get(k)
        if b is None:
            narrow = tier in ("opaque", "unknown")
            problems.append(
                f"{test_rel} :: {src_mod} :: {sym}（{tier} 档）：新增补丁"
                f"重绑 x{n}（§SPEC-007）—— "
                + ("opaque/unknown 档新键走窄复核通道登记（reason + "
                   "per_file_keys 限定）" if narrow else
                   "目标已证明是 src 的档位没有登记通道，新增即红；改走"
                   "公开接缝或经 Leader 复核按迁移登记"))
        elif n > b:
            problems.append(
                f"{test_rel} :: {src_mod} :: {sym}（{tier} 档）：补丁重绑"
                f"计数上升 {b}->{n}（§SPEC-007）—— 基线只减不增")
    for k in sorted(base):
        tier, test_rel, src_mod, sym = k
        n = len(cur.get(k, []))
        if k not in cur:
            problems.append(
                f"{test_rel} :: {src_mod} :: {sym}（{tier} 档）：基线条目"
                "已无补丁（§SPEC-007 条目消失未摘）—— 基线收紧到当前值")
        elif n < base[k]:
            problems.append(
                f"{test_rel} :: {src_mod} :: {sym}（{tier} 档）：补丁重绑"
                f"计数下降 {base[k]}->{n} 未收紧（§SPEC-007）—— 基线收紧"
                "到当前值")

    total = sum(len(v) for v in cur.values())
    if _INITIAL_EVENT_CAP and total > _INITIAL_EVENT_CAP:
        problems.append(
            f"补丁重绑事件总量 {total} 超过门首硬顶 {_INITIAL_EVENT_CAP}"
            "（§SPEC-007 总量硬顶）")

    suggest = {}
    for k in sorted(base):
        n = len(cur.get(k, []))
        if k in cur and n != base[k]:
            suggest[_baseline_key(*k)] = n
    for k in sorted(set(base) - set(cur)):
        suggest[_baseline_key(*k)] = 0
    if suggest:
        problems.append("建议 base 值: " + json.dumps(
            suggest, ensure_ascii=False, sort_keys=True))
    return problems


# ─────────────────────────── src 侧小规则 ───────────────────────────

def _src_seam_by_value_imports(files):
    """{(src 文件, 按值导入的接缝名): 行号}。只收集「导入来源是接缝
    定义模块（或其转出点）」的 from-import / 带别名 import 顶层绑定；
    同模块自定义名（定义即消费）不属按值导入。"""
    seam_owners = {}
    for mod, names in _SEAM_REGISTRY.items():
        seam_owners[mod[len("src/"):-3].replace("/", ".")] = names
    out = {}
    for rel, tree in files:
        if not rel.startswith("src/godot_qa_toolkit"):
            continue
        mod = rel[len("src/"):-3].replace("/", ".")
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.module:
                owner_mod = n.module
                owner_names = seam_owners.get(owner_mod, set())
                if not owner_names:
                    continue
                for a in n.names:
                    nm = a.asname or a.name
                    if a.name in owner_names:
                        out[(rel, nm)] = n.lineno
            elif isinstance(n, ast.Import):
                for a in n.names:
                    owner_mod = a.name
                    owner_names = seam_owners.get(owner_mod, set())
                    if owner_names and a.asname:
                        out[(rel, a.asname)] = n.lineno
    return out


def src_seam_import_offenders(files) -> "list[str]":
    """src 侧小规则：既有按值导入基线只减不增 + 未登记新导入红；
    runner 侧既有兼容桥绑定按 _SRC_SIDE_ALLOW 保留。"""
    imports = _src_seam_by_value_imports(files)
    problems = []
    for (rel, name) in sorted(_SRC_SEAM_IMPORT_BASELINE - set(imports)):
        problems.append(
            f"{rel}: 既有接缝按值导入 {name} 已不在树上"
            "（src 侧基线条目陈旧）—— 摘除登记")
    for (rel, name), lineno in sorted(imports.items()):
        if (rel, name) in _SRC_SIDE_ALLOW:
            continue
        if (rel, name) not in _SRC_SEAM_IMPORT_BASELINE:
            problems.append(
                f"{rel}:L{lineno}: 接缝名 {name} 被按值导入且未登记进 "
                "src_seam_import_baseline（src 侧小规则）—— 改为模块属性"
                "访问，或经 Leader 复核登记进只减不增基线")
    return problems


# ─────────────────────────── 起点清零谓词 ───────────────────────────

_ORIGIN_DEFN_FILES = (
    "src/godot_qa_toolkit/measurement/arms.py",
    "src/godot_qa_toolkit/mutation/runner.py",
)


def origin_definition_names(txt_by_file) -> "set[str]":
    """起点清零范围的原始定义名集合：arms.py 与 runner.py 在拆分前
    （`bca18d8f` 前形态）的顶层函数 / 类定义名并集（方案 2.6）。
    txt_by_file: {文件相对路径: 源文本}。"""
    names = set()
    for rel in _ORIGIN_DEFN_FILES:
        txt = txt_by_file.get(rel)
        if txt is None:
            continue
        try:
            t = ast.parse(txt)
        except SyntaxError:
            continue
        for n in t.body:
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
                names.add(n.name)
    return names


def bearer_modules(files, origin_names) -> "set[str]":
    """当前 src 树的承接模块：顶层（含嵌套）定义名命中原始定义名集合
    的 src 模块（方案 2.6「按符号闭包归集，不绑模块名」）。"""
    out = set()
    for rel, tree in files:
        if not rel.startswith("src/godot_qa_toolkit"):
            continue
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.ClassDef)) \
                    and n.name in origin_names:
                out.add(rel)
                break
    return out


def clearance_predicate(tier, src_mod, sym, origin_names, bearers,
                        src_defs) -> bool:
    """动态闭包谓词（方案 2.6 主判据，未实测项已补合成正反例）：
    True = 事件在起点清零范围内。

    条件：符号 ∈ 原始定义名集合，且目标模块 ∈ 当前树的承接模块，
    且（新增安全护栏）符号确实定义在该承接模块上；不透明 / 归属未明 /
    实例成员三档不在清零范围。键换宿主（新承接模块）负例仍被计入：
    谓词只看「符号 ∈ 原始集 ∧ 模块 ∈ 承接集」，不锚死具体文件。"""
    if tier in ("opaque", "unknown", "instance"):
        return False
    if sym not in origin_names:
        return False
    if src_mod not in bearers:
        return False
    return sym in src_defs.get(src_mod, set())
