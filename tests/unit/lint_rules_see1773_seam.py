"""SEE-1773 §SPEC-002 规范沉淀：测试 seam 与车道隔离 lint（非测试模块）。

E4 家族（实现与 E1–E3 分文件，同 lint_rules_* 形态；扫描域是 ``tests/``
全树，与 E1–E3 的 ``src/`` 扫描域互补）。

E4a ``seam_baseline_offenders``——tests 对 src 私有符号的引用白名单基线
（SEE-1768 §SPEC-005「约 344 处」的口径重置：旧数为窄口径单行导入，本
基线按 AST 四通道全口径钉死，见 ``seam_baseline_see1773.json``）。四通
道——
- A import 语句级：``from godot_qa_toolkit… import _x``（含括号多行、
  asname、私有模块点分导入）；
- B 属性访问级：接收者可静态解析为 src 模块别名的 ``<alias>._x``；
- C setattr 字符串级：``setattr/getattr/delattr(<模块别名或模块路径
  字符串>, "_x", …)`` 与 ``monkeypatch.setattr(…, "_x", …)``；
- D importlib 级：``importlib.import_module("godot_qa_toolkit…_x")``。
基线键 = (test 文件, src 模块路径, 符号)，值 = 处数；棘轮语义：新增键或
计数上升即红，下降允许（卫生自检提示摘条目），基线键在扫描中消失 =
陈旧条目红。新增私有引用必须先登记基线（经 Leader 复核）或改走公开
seam（``*_entry`` 门面 / ``tests/support`` 夹具）。

E4b ``lane_isolation_offenders``——unit 车道不得 import integration
车道驱动内部（tests/unit 内 ``import tests.integration.*`` / ``from
tests.integration … import …`` / spec_from_file_location 指向
tests/integration 文件）。既有耦合（SEE-1768 §4.6①）按
``_LANE_ISOLATION_ALLOW`` 登记（只减不增）；新增未登记即红。
integration→unit 的夹具复用面（sys.path 插 tests/unit）同表登记。
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE

_ROOT = Path(__file__).parents[2]
_BASELINE_JSON = Path(__file__).parent / "seam_baseline_see1773.json"

# E4b：unit 车道引用跨车道驱动内部的既有耦合登记（(unit 测试文件, 被引
# 驱动模块/文件名)；只减不增——收敛一处摘一条）。域 = tests.integration/
# tests.ci 包路径、integration+benchmarks 目录的裸名 import 与
# spec_from_file_location 加载（含模块级路径常量）。tests.support 是共享
# 夹具层（unit 消费属设计内行为，不在域）；subprocess 跑行为门
# （check_see1654/1659/governance_semantics_gate 等）不属 import 耦合。
_LANE_ISOLATION_ALLOW: "set[tuple[str, str]]" = {
    ("tests/unit/test_see1589_e2e_harness.py", "run_see1589_e2e"),
    ("tests/unit/test_qa_fix_d1d3_see1587.py", "run_see1587_line_benchmark"),
    ("tests/unit/test_qa_fix_d1d3_see1587.py", "run_see1587_e2e"),
    ("tests/unit/test_see1619_gherkin_perf.py", "run_see1619_gherkin_perf"),
    ("tests/unit/test_see1594_s5_flags_semantics.py",
     "run_see1594_mapping_perf"),
    ("tests/unit/test_see1594_governance_scan.py",
     "check_see1594_governance"),
    ("tests/unit/test_see1594_shape_scan.py", "check_see1594_shape"),
    ("tests/unit/test_see1706_facade_removed.py", "check_see1706_old_names"),
    ("tests/unit/test_eta_dynamic_score.py", "eta_dynamic_acceptance"),
    ("tests/unit/test_see1564_bench_fixes.py", "bench_ab_see1550"),
    ("tests/unit/test_see1564_bench_fixes.py", "bench_worker_channel"),
    ("tests/unit/test_isolation_runner_gate.py", "isolation_runner"),
    ("tests/unit/test_isolation_runner_gate.py", "isolation_contracts"),
    ("tests/unit/test_isolation_runner_shard.py", "isolation_runner"),
    ("tests/unit/test_isolation_runner_shard.py", "isolation_contracts"),
    ("tests/unit/test_isolation_gate_pins_see1695.py", "isolation_runner"),
    ("tests/unit/test_isolation_gate_pins_see1695.py", "isolation_probe"),
    ("tests/unit/test_g6_reconciliation_see1705.py", "isolation_contracts"),
}

# integration/bdd pytest 收集面内经 sys.path 插入的登记。SEE-1773 已把
# 四处冗余插入收敛删除（conftest.py:15 已全局插 tests/unit、src 包经
# editable 安装/PYTHONPATH 可导入）——空集守未来新增；pytest 外进程
# 消费的 support 自插不在此域。
_LANE_SYSPATH_ALLOW: "set[tuple[str, str]]" = set()


def iter_tests_py():
    """(rel, path)：tests/ 全树 Python 文件（含 support，供引用面全量）。"""
    for top in ("tests",):
        for p in sorted((_ROOT / top).rglob("*.py")):
            rel = f"{top}/" + p.relative_to(_ROOT / top).as_posix()
            yield rel, p


def tests_files():
    """[(rel, tree)]：tests/ 全树已解析 AST（进程内解析一次共享，
    SEE-1831 §SPEC-004；同一列表对象供各规则共享派生缓存）。"""
    return _CACHE.derived_tree(
        "tests_files", iter_tests_py,
        lambda: [(rel, _CACHE.parse_file(p, rel))
                 for rel, p in iter_tests_py()])


def src_module_set():
    """src/ 全模块点路径集合（from-import 绑定是否为子模块的判据）。"""
    src = _ROOT / "src" / "godot_qa_toolkit"
    return {"godot_qa_toolkit." + p.relative_to(src).as_posix()[:-3]
            .replace("/", ".") for p in src.rglob("*.py")}


def _aliases_from_import_nodes(import_nodes, module_set) -> "dict[str, str]":
    """tests 文件内 import 节点 → 绑定到 godot_qa_toolkit.* 模块的别名
    → 模块路径（原 _import_aliases 的单遍形态，免整树重走）。"""
    aliases: "dict[str, str]" = {}
    for node in import_nodes:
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
    return aliases


def _string_module_arg(node) -> "str | None":
    """setattr/getattr 首参的模块路径：直接 Str 常量，或经 importlib
    import_module 赋值变量（赋值源为 Str 常量）。"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str) \
            and node.value.startswith("godot_qa_toolkit"):
        return node.value
    return None


_PATCH_CALL_NAMES = frozenset({
    "setattr", "delattr", "getattr", "import_module", "patch", "object",
    "setitem", "dict", "update"})


def _is_sys_modules_store(node) -> bool:
    """``<modules 映射>[...] = …`` 的赋值/删除目标（标识符级必要条件：
    ``X.modules`` 属性形态或 ``from sys import modules`` 的裸名形态 +
    Subscript 目标；``sys`` 字面限定留在判定侧按导入绑定做；补丁面门
    W29/W30/W40/W41 的收集超集条件之一，E4a 四通道不消费 assign 类候
    选）。"""
    if not (isinstance(node, ast.Subscript)
            and isinstance(node.value, (ast.Attribute, ast.Name))):
        return False
    return isinstance(node.value, ast.Name) \
        or (node.value.attr == "modules"
            and isinstance(node.value.value, ast.Name))


def collect_patch_nodes(tree, all_calls=False) -> "list[tuple[str, ast.AST, str | None]]":
    """共享候选收集（SEE-1773 E4 与 SEE-1831 §SPEC-007 门共用同一遍走查）。

    单遍递归走查（与 ast.walk 同一节点覆盖面），每个候选带上所在函数名：
    - ``import``：Import / ImportFrom 全量；
    - ``attr``：Attribute 全量（读与写在分类侧按 ``ctx`` 区分）；
    - ``call``：函数名命中 ``_PATCH_CALL_NAMES`` 的调用（标识符级必要
      条件预滤，判定面各通道的调用写法函数名必在该集合内）；
    - ``assign``：Assign / AnnAssign（别名传递、构造器追踪、声明式补丁
      表的载体）；``for``：循环元组别名展开；``func``：函数定义（形参
      遮蔽与同文件形参特化的作用域依据）。
    每棵树按 ``id(tree)`` 缓存（树与结果强引用成对存，防 id 复用），
    合成「真实树 + 样本」列表的重复派生不再全树重走。"""
    key = (id(tree), bool(all_calls))
    hit = _COLLECT_CACHE.get(key)
    if hit is not None and hit[0] is tree:
        return hit[1]
    out: "list[tuple[str, ast.AST, str | None]]" = []

    def rec(node, func):
        t = node.__class__
        if t is ast.Import or t is ast.ImportFrom:
            out.append(("import", node, func))
        elif t is ast.Attribute:
            if node.ctx.__class__ is not ast.Load \
                    or (isinstance(node.value, ast.Name)
                        and node.attr.startswith("_")
                        and not node.attr.startswith("__")):
                out.append(("attr", node, func))
        elif t is ast.Call:
            f = node.func
            is_candidate = (f.__class__ is ast.Name
                            and f.id in _PATCH_CALL_NAMES) \
                or (f.__class__ is ast.Attribute
                    and f.attr in _PATCH_CALL_NAMES)
            if is_candidate:
                out.append(("call", node, func))
            elif f.__class__ is ast.Name:
                # 普通 Name 调用：同文件形参特化的调用点索引（SEE-1831
                # _resolve_deferred 消费，免去每文件 ast.walk）。all_calls
                # 路径同样保留（保证预筛开/关逐键相等）。
                out.append(("callany", node, func))
            elif f.__class__ is ast.Attribute \
                    and isinstance(f.value, ast.Name) \
                    and f.value.id in ("self", "cls"):
                # 测试类方法的 self/cls 调用点：方法形参特化的调用点索引
                # （W14/W32 同族，按方法名匹配；标识符级必要条件）。
                out.append(("callany", node, func))
            elif all_calls:
                out.append(("call", node, func))
        elif t is ast.Assign or t is ast.AnnAssign:
            targets = node.targets if t is ast.Assign else [node.target]
            if (any(x.__class__ is ast.Name for x in targets)
                    and (isinstance(node.value,
                                      (ast.Name, ast.Call, ast.List,
                                       ast.Subscript))
                         or node.value is None)) \
                    or any(_is_sys_modules_store(x) for x in targets):
                out.append(("assign", node, func))
        elif t is ast.Delete:
            # sys.modules 整键删除（W40，直接赋值族含删除）；收集超集，
            # 映射判定在判定侧按解析收紧。
            if any(_is_sys_modules_store(x) for x in node.targets):
                out.append(("assign", node, func))
        elif t is ast.For:
            if isinstance(node.iter, (ast.Tuple, ast.List)):
                out.append(("for", node, func))
        elif t is ast.ClassDef:
            out.append(("class", node, func))
        elif t is ast.FunctionDef or t is ast.AsyncFunctionDef:
            out.append(("func", node, func))
            for ch in ast.iter_child_nodes(node):
                rec(ch, node.name)
            return
        for ch in ast.iter_child_nodes(node):
            rec(ch, func)

    rec(tree, None)
    _COLLECT_CACHE[key] = (tree, out)
    return out


_COLLECT_CACHE: "dict[tuple[int, bool], tuple[ast.AST, list]]" = {}


def seam_references(tree, rel: str, module_set) -> "list[tuple[str, str, str]]":
    """[(test_rel, src 模块路径, 符号)]：四通道私有引用事件列表（不去重，
    保留同符号多处引用的事件级计数粒度；节点收集走共享的
    ``collect_patch_nodes``（SEE-1831 §SPEC-009 纯重构），A/A'/B/C/D 通道
    分类逻辑与分通道次序一字未改，事件输出与逐次 ast.walk 版本一致）。"""
    nodes = collect_patch_nodes(tree)
    import_nodes = [n for k, n, _ in nodes if k == "import"]
    attr_nodes = [n for k, n, _ in nodes if k == "attr"]
    call_nodes = [n for k, n, _ in nodes if k == "call"]
    aliases = _aliases_from_import_nodes(import_nodes, module_set)
    out: "list[tuple[str, str, str]]" = []
    for node in import_nodes:
        if isinstance(node, ast.ImportFrom):
            _ref_importfrom(node, rel, out)
        else:
            _ref_import(node, rel, out)
    for node in attr_nodes:
        _ref_attribute(node, rel, aliases, out)
    for node in call_nodes:
        _ref_call(node, rel, aliases, out)
    return out


def _is_private_name(name: str) -> bool:
    """下划线私有名（排除 dunder）。"""
    return name.startswith("_") and not name.startswith("__")


def _ref_importfrom(node, rel, out) -> None:
    """A 通道：from godot_qa_toolkit… import _x（含私有模块点分导入）。"""
    if not (node.module and node.module.startswith("godot_qa_toolkit")):
        return
    for a in node.names:
        if _is_private_name(a.name):
            out.append((rel, node.module, a.name))


def _ref_import(node, rel, out) -> None:
    """A' 通道：import godot_qa_toolkit…._x 私有模块点分导入。"""
    for a in node.names:
        tail = a.name.rsplit(".", 1)[-1]
        if a.name.startswith("godot_qa_toolkit") and _is_private_name(tail):
            out.append((rel, a.name.rsplit(".", 1)[0], tail))


def _ref_attribute(node, rel, aliases, out) -> None:
    """B 通道：接收者可解析为 src 模块别名的 <alias>._x。"""
    if not (isinstance(node.value, ast.Name) and _is_private_name(node.attr)):
        return
    target = aliases.get(node.value.id)
    if target:
        out.append((rel, target, node.attr))


def _ref_call(node, rel, aliases, out) -> None:
    """C/D 通道：setattr 族与 monkeypatch.setattr 的字符串私有名、
    importlib.import_module 的私有模块路径。"""
    if isinstance(node.func, ast.Name) \
            and node.func.id in ("setattr", "getattr", "delattr"):
        _ref_sym_call(node, rel, aliases, out)
    elif isinstance(node.func, ast.Attribute) \
            and node.func.attr == "setattr" \
            and isinstance(node.func.value, ast.Name) \
            and node.func.value.id == "monkeypatch":
        _ref_sym_call(node, rel, aliases, out)
    elif isinstance(node.func, ast.Attribute) \
            and node.func.attr == "import_module" and node.args:
        _ref_import_module(node, rel, out)


def _ref_sym_call(node, rel, aliases, out) -> None:
    """C 通道本体：首参模块（Str 常量或别名）、次参私有名字符串。"""
    if len(node.args) < 2:
        return
    first = node.args[0]
    mod = _string_module_arg(first) or aliases.get(
        first.id if isinstance(first, ast.Name) else "")
    sym = node.args[1]
    if mod and isinstance(sym, ast.Constant) \
            and isinstance(sym.value, str) and _is_private_name(sym.value):
        out.append((rel, mod, sym.value))


def _ref_import_module(node, rel, out) -> None:
    """D 通道本体：import_module("godot_qa_toolkit…._x")。"""
    sym = node.args[0]
    if isinstance(sym, ast.Constant) and isinstance(sym.value, str) \
            and sym.value.startswith("godot_qa_toolkit"):
        out.append((rel, sym.value.rsplit(".", 1)[0],
                    sym.value.rsplit(".", 1)[-1]))
def _counted(refs) -> "dict[tuple[str, str, str], int]":
    counts: "dict[tuple[str, str, str], int]" = {}
    for key in refs:
        counts[key] = counts.get(key, 0) + 1
    return counts


def load_baseline() -> "dict[str, dict[str, int]]":
    """基线 JSON → {"test_rel|src_rel|symbol": count}（键序稳定）。"""
    data = json.loads(_BASELINE_JSON.read_text(encoding="utf-8"))
    return data["baseline"]


def _key(t: tuple[str, str, str]) -> str:
    return f"{t[0]}|{t[1]}|{t[2]}"


def seam_reference_counts(files) -> "dict[tuple[str, str, str], int]":
    """全 tests 树的四通道引用计数（键集与基线同构；同一 files 列表
    重复调用共享派生结果；子串预筛：源文本无 ``godot_qa_toolkit`` 的
    共享解析树四通道全不可能命中，跳过——合成树照常全查）。"""

    def compute() -> "dict[tuple[str, str, str], int]":
        module_set = src_module_set()
        counts: "dict[tuple[str, str, str], int]" = {}
        for rel, tree in files:
            text = _CACHE.tree_text(tree)
            if text is not None and "godot_qa_toolkit" not in text:
                continue
            for key, n in _counted(
                    seam_references(tree, rel, module_set)).items():
                counts[key] = counts.get(key, 0) + n
        return counts

    return _CACHE.derived("seam.reference_counts", files, compute)


def seam_baseline_offenders(files,
                            baseline=None) -> "list[str]":
    """E4a：tests→src 私有引用与基线比对（只减不增）。"""
    if baseline is None:
        baseline = load_baseline()
    counts = {_key(k): v for k, v in
              seam_reference_counts(files).items()}
    problems: "list[str]" = []
    for key, n in sorted(counts.items()):
        base = baseline.get(key)
        if base is None:
            problems.append(
                f"{key.replace('|', ' :: ')}: 新增 tests→src 私有引用 x{n}"
                "（E4a）—— 未登记基线；改走公开 seam（*_entry 门面 / "
                "tests/support 夹具）或经 Leader 复核后登记基线")
        elif n > base:
            problems.append(
                f"{key.replace('|', ' :: ')}: 私有引用 {base}→{n} 处上升"
                "（E4a）—— 基线只减不增")
    for key in sorted(set(baseline) - set(counts)):
        problems.append(
            f"{key.replace('|', ' :: ')}: 基线条目已无引用（E4a 陈旧条目）"
            "—— 从 seam_baseline_see1773.json 摘除")
    for key, base in sorted(baseline.items()):
        cur = counts.get(key, 0)
        if 0 < cur < base:
            problems.append(
                f"{key.replace('|', ' :: ')}: 私有引用 {base}→{cur} 处下降"
                "（E4a 卫生自检）—— 从基线摘除登记值到当前值")
    return problems


_CROSS_LANE_PREFIXES = ("tests.integration", "tests.ci")
_CROSS_LANE_PACKAGES = ("tests.integration", "tests.ci")


def _cross_lane_driver_names() -> "set[str]":
    """integration/benchmarks/ci 车道的驱动/探针脚本文件名（stem 集合）
    ——裸名 import、包级 from-import 与 spec 加载的判定参照。"""
    names: "set[str]" = set()
    for sub in ("tests/integration", "benchmarks", "tests/ci"):
        d = _ROOT / sub
        if d.is_dir():
            names.update(p.stem for p in d.glob("*.py"))
    return names


def _lane_path_strings(tree, driver_names: "set[str]") -> "set[str]":
    """文件内字符串常量指向的跨车道脚本文件名（含模块级路径常量的
    BinOp 段与 spec_from_file_location 的变量 location）。"""
    # 仅当文件确有 spec 加载/import_module 调用时才扫 .py 路径常量
    # ——subprocess 跑行为门的文件（路径常量进 argv）不属 import 耦合。
    has_spec_load = any(
        isinstance(node, ast.Call)
        and ((isinstance(node.func, ast.Attribute)
              and node.func.attr in ("spec_from_file_location",
                                     "import_module"))
             or (isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Attribute)
                 and node.func.value.attr == "util"
                 and node.func.attr == "spec_from_file_location"))
        for node in ast.walk(tree))
    if not has_spec_load:
        return set()
    out: "set[str]" = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            v = node.value
            # BinOp 拼路径的最右段只有文件名（目录段在别的常量里）——
            # 以「.py 结尾且 stem 命中驱动名集」判定；__init__ 是包标记
            # 非驱动。
            if v.endswith(".py"):
                stem = v.rsplit("/", 1)[-1][:-3]
                if stem in driver_names and stem != "__init__":
                    out.add(stem)
    return out


def _spec_load_targets(tree, driver_names: "set[str]") -> "set[str]":
    """unit 车道引用的跨车道驱动模块名（登记粒度 = 被引驱动模块/文件名，
    不是被 import 的具体符号）。四形态：包路径 ImportFrom/Import、裸名
    import、import_module 字符串、spec_from_file_location 的 location
    （含 BinOp 拼路径，取最右段字符串常量去 .py）。"""
    out = _lane_import_targets(tree, driver_names)
    out |= _lane_call_targets(tree, driver_names)
    out |= _lane_path_strings(tree, driver_names)
    return out


def _lane_import_targets(tree, driver_names) -> "set[str]":
    """包路径形态：ImportFrom/Import 指向跨车道前缀或裸名命中驱动集。"""
    out: "set[str]" = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module \
                and node.module.startswith(_CROSS_LANE_PREFIXES):
            if node.module in _CROSS_LANE_PACKAGES:
                out.update(a.name for a in node.names
                           if a.name in driver_names)
            else:
                out.add(node.module.rsplit(".", 1)[-1])
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.startswith(_CROSS_LANE_PREFIXES):
                    out.add(a.name.rsplit(".", 1)[-1])
                elif a.name in driver_names:
                    out.add(a.name)
    return out


def _lane_call_targets(tree, driver_names) -> "set[str]":
    """调用形态：import_module 的字符串与 spec_from_file_location 的
    location。"""
    out: "set[str]" = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = node.func.id if isinstance(node.func, ast.Name) else \
            getattr(node.func, "attr", None)
        if fname == "import_module" and node.args:
            out |= _import_module_target(node.args[0], driver_names)
        elif fname == "spec_from_file_location" and node.args:
            out |= _spec_location_target(node.args, driver_names)
    return out


def _import_module_target(arg, driver_names) -> "set[str]":
    """import_module 首参字符串的目标名。"""
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
        return set()
    v = arg.value
    if v.startswith(_CROSS_LANE_PREFIXES):
        return {v.rsplit(".", 1)[-1]}
    return {v} if v in driver_names else set()


def _spec_location_target(args, driver_names) -> "set[str]":
    """spec_from_file_location 的 location 参数目标（args[:2] 内找
    BinOp 最右段或直接常量的 .py 文件名）。"""
    out: "set[str]" = set()
    for arg in args[:2]:
        seg = arg
        while isinstance(seg, ast.BinOp):
            seg = seg.right
        if isinstance(seg, ast.Constant) and isinstance(seg.value, str):
            v = seg.value.rsplit("/", 1)[-1].removesuffix(".py")
            if v in driver_names:
                out.add(v)
    return out
def lane_isolation_offenders(files) -> "list[str]":
    """E4b：unit 车道 import integration 驱动内部（只减不增）。"""
    problems: "list[str]" = []
    seen: "set[tuple[str, str]]" = set()
    driver_names = _cross_lane_driver_names()
    for rel, tree in files:
        if not rel.startswith("tests/unit/"):
            continue
        for target in _spec_load_targets(tree, driver_names):
            # 白名单按「驱动模块名或文件名」登记；路径形态归一到文件名
            # （spec_from_file_location 传 .py 路径）。
            norm = target.rsplit("/", 1)[-1].removesuffix(".py")
            seen.add((rel, norm))
            if (rel, norm) not in _LANE_ISOLATION_ALLOW:
                problems.append(
                    f"{rel}: unit 车道引用 integration 驱动内部 {norm}"
                    "（E4b）—— unit 不得 import integration 驱动内部；"
                    "收敛到共享夹具或经登记后保留")
    for key in sorted(_LANE_ISOLATION_ALLOW - seen):
        problems.append(
            f"{key[0]}: E4b 登记条目 {key[1]} 已无引用（陈旧条目）"
            "—— 摘除登记（收敛完成面）")
    return problems


def lane_syspath_offenders(files) -> "list[str]":
    """E4c：integration/bdd pytest 收集面内 sys.path 插入登记（只减不增）。"""
    problems: "list[str]" = []
    seen: "set[tuple[str, str]]" = set()
    for rel, tree in files:
        if not _in_collectable_lane(rel):
            continue
        for target in _syspath_insert_targets(tree):
            seen.add((rel, target))
    for key in sorted(seen):
        if key not in _LANE_SYSPATH_ALLOW:
            problems.append(
                f"{key[0]}: pytest 收集面内 sys.path 插 {key[1]}（E4c）"
                "—— conftest 已全局插入；删除冗余插入或登记车道交叉引用")
    for key in sorted(_LANE_SYSPATH_ALLOW - seen):
        problems.append(
            f"{key[0]}: E4c 登记条目 {key[1]} 已无对应 sys.path 插入"
            "（陈旧条目）—— 摘除登记（收敛完成面）")
    return problems


def _in_collectable_lane(rel: str) -> bool:
    """pytest 收集面内的 integration/bdd 测试文件。"""
    return (rel.startswith("tests/integration/test_")
            or rel.startswith("tests/bdd/test_"))


def _syspath_insert_targets(tree) -> "set[str]":
    """E4c：sys.path 的 insert(...) 目标段归一（tests/unit / src）。"""
    out: "set[str]" = set()
    for node in ast.walk(tree):
        if _is_sys_path_insert(node):
            out |= _insert_arg_targets(node.args)
    return out


def _is_sys_path_insert(node) -> bool:
    """E4c：sys.path 的 insert 调用形态。"""
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "insert"
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "path"
            and isinstance(node.func.value.value, ast.Name)
            and node.func.value.value.id == "sys")


def _insert_arg_targets(args) -> "set[str]":
    """insert 实参的目标归一：BinOp 最右段（Path(...)/"unit"）或以
    tests/unit / src 结尾的直接常量。"""
    out: "set[str]" = set()
    for arg in args:
        arg = _unwrap_str_call(arg)
        out |= _binop_target(arg) or _const_target(arg) or set()
    return out


def _unwrap_str_call(arg):
    """剥 str(...) 包裹。"""
    if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)
            and arg.func.id == "str" and arg.args):
        return arg.args[0]
    return arg


def _binop_target(arg) -> "set[str] | None":
    """BinOp 拼路径的最右段字符串 → tests/<段>。"""
    if not (isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Div)):
        return None
    seg = arg
    while isinstance(seg, ast.BinOp):
        seg = seg.right
    if isinstance(seg, ast.Constant) and isinstance(seg.value, str):
        return {f"tests/{seg.value}"}
    return None


def _const_target(arg) -> "set[str] | None":
    """以 tests/unit 或 src 结尾的直接字符串常量。"""
    if (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            and (arg.value.endswith("tests/unit")
                 or arg.value.endswith("src"))):
        return {"tests/unit" if arg.value.endswith("unit") else "src"}
    return None
def offenders(files) -> "list[str]":
    """E4 家族聚合（E4a–E4c）。"""
    return seam_baseline_offenders(files) \
        + lane_isolation_offenders(files) \
        + lane_syspath_offenders(files)
