"""SEE-1658/SEE-1684 静态 lint 门的规则实现与 AST 辅助（非测试模块）。

从 `tests/unit/test_atomization_lint_see1658.py` 拆出（tidy 补轮：原文件
884 行 > 800 上限），测试函数留在原文件。本模块不带 `test_` 前缀、
不 import 任何 test_* 模块，落在 `_iter_test_py` 的扫描域内——S2 文本
面 / S4 / S6 对其生效（不含任何规则禁用字面量，自然通过）。

判定语义、点名文案与扫描域零变化：除 `_env_copy_hits` 拆为「模块级
谓词 + 单节点形态判定 + 遍历入口」（遍历顺序与 7 类形态文案逐字保持）
外，其余全部为原文件的逐字搬移。

SEE-1684 §SPEC-028 hardener 加强（只挡语义等价的违规变体，不放宽
任何现有规则、不新增豁免）：
- S7 新增标注赋值 / 元组解包 / 海象三类裸别名形态；
- S3 识别位置实参 scope、模块常量 scope、经 function 夹具转手与
  autouse 暴露面，白名单夹具逐条核验须真实引用模板工厂（同名假
  夹具不再按名字放行）；
- S5 成员集补 getoutput / getstatusoutput，argv[0] 字面量引擎名
  入判定，subprocess 模块/成员别名回溯至不动点（两步别名）。

rev15 收口（同名夹具与 autouse 的判定语义）：S3 按 pytest **实际生效
定义**判定——同文件同名夹具后定义覆盖、测试模块定义优先于 conftest、
最近 conftest 优先；白名单核验按定义节点身份（同名真/假定义不互相
放行）；autouse 只对存在标记消费者的文件生效，同一夹具按定义去重。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parents[1]
MARKER = "real_godot"

_LINT_FILE = "tests/unit/test_atomization_lint_see1658.py"


def _iter_test_py():
    for p in sorted(TESTS_DIR.rglob("*.py")):
        # §SPEC-023：rel 带全仓前缀。裸 relative_to(TESTS_DIR) 产出
        # 「unit/…」形态，而 S2/S7 的白名单与 S7 的 marked 扫描门都以
        # 「tests/…」前缀匹配——前缀不一致曾使 S7 的 marked 扫描整体
        # 失效（死代码），S2 的 support 豁免失配（碰巧无违规）。
        rel = "tests/" + p.relative_to(TESTS_DIR).as_posix()
        if rel == _LINT_FILE:
            continue  # 规则文件自身不进扫描（规则字符串含被禁字面量）
        yield rel, p


# ─────────────────────────────── S2 ───────────────────────────────

# 引擎可用性 skip 文案签名（§SPEC-023③：mark.skip / skipif / 变量承载
# / 大小写变体都要咬合；只作用于 skip 家族调用的实参，不碰 assert 消息）
_SKIP_REASON_SIG = re.compile(
    r"real[\s_-]*(godot|gut)"
    r"|((godot|gut|engine)[\s\S]{0,40}"
    r"(unavailable|not[ _-]available|not[ _-]found|missing|absent))"
    r"|((unavailable|not[ _-]available|not[ _-]found|missing|absent)"
    r"[\s\S]{0,40}(godot|gut|engine))",
    re.IGNORECASE)


def _skip_call_nodes(tree):
    """skip 家族调用：pytest.skip / pytest.mark.skip / skipif / xfail，
    以及模块级 pytestmark = pytest.mark.skip(...) 的调用侧。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in ("skip", "skipif", "xfail"):
            out.append((node, f".{node.func.attr}"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "pytestmark":
                    for sub in ast.walk(node.value):
                        if isinstance(sub, ast.Call) \
                                and isinstance(sub.func, ast.Attribute) \
                                and sub.func.attr in ("skip", "skipif", "xfail"):
                            out.append((sub, "pytestmark"))
    return out


def _module_const_for(tree, name):
    """模块级 `NAME = "字面量"` 一步回溯（变量承载 skip 理由的写法）。"""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    v = node.value
                    if isinstance(v, ast.Constant) and isinstance(v.value, str):
                        return v.value
    return None


def _support_probe_names(tree):
    """从 tests.support.real_godot 导入的探测名（skipif 条件引用面）。"""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and \
                node.module.endswith("support.real_godot"):
            for a in node.names:
                names.add(a.asname or a.name)
    return names


def _s2_skip_family_offenders(rel, tree, imported_support):
    """(c) skip 家族实参里的引擎可用性文案 / 单源探测条件引用。"""
    out = []
    for call, form in _skip_call_nodes(tree):
        hit = None
        for node in ast.walk(call):
            s = None
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value
            elif isinstance(node, ast.Name):
                s = _module_const_for(tree, node.id)
            if s and _SKIP_REASON_SIG.search(s):
                hit = f"{form} 文案「{s[:48]}」"
                break
            if isinstance(node, ast.Name) and node.id in imported_support:
                hit = f"{form} 条件引用单源探测 {node.id}"
                break
        if hit:
            out.append(f"{rel}: 引擎可用性 skip（{hit}）")
    return out


def _s2_which_probe_offenders(rel, tree):
    """(d) PATH 级引擎探测：shutil.which("godot"/"gut*")——绕开单源
    在快车道也能借 PATH 摸到真引擎（机器相关）。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "which" and node.args \
                and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str) \
                and ("godot" in node.args[0].value.lower()
                     or "gut" in node.args[0].value.lower()):
            out.append(
                f"{rel}: 自带探测 shutil.which(...)（L{node.lineno}）")
    return out


def _s2_env_direct_read_offenders(rel, tree):
    """(e) 引擎二进制 os.environ 直读——仅真机组用例：未标记用例读到的
    GQT_GODOT_BIN 必然是 conftest 注入的 stub（机器无关）；marked
    用例绕开单源直读才是真实旁路面（躲开具名失败与 stub 过滤）。"""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) \
                and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "get" \
                and isinstance(node.func.value, ast.Attribute) \
                and node.func.value.attr == "environ" and node.args \
                and isinstance(node.args[0], ast.Constant) \
                and node.args[0].value == "GQT_GODOT_BIN":
            out.append(
                f"{rel}: 自带探测 os.environ.get(GQT_GODOT_BIN)"
                f"（L{node.lineno}）")
        if isinstance(node, ast.Subscript) \
                and isinstance(node.value, ast.Attribute) \
                and node.value.attr == "environ" \
                and isinstance(node.ctx, ast.Load) \
                and isinstance(node.slice, ast.Constant) \
                and node.slice.value == "GQT_GODOT_BIN":
            out.append(
                f"{rel}: 自带探测 os.environ[\"GQT_GODOT_BIN\"] 读"
                f"（L{node.lineno}）")
    return out


# ─────────────── AST 标记面识别（SEE-1684 M4，S3/S5/S7 共用） ───────────────

# pytest-bdd 步骤函数装饰器（整文件标记的 bdd 模块里同样消费夹具）
_STEP_DECORATORS = ("given", "when", "then")


def _module_marked(tree) -> bool:
    """模块级 `pytestmark` 携带 real_godot（单标记或列表均认）。"""
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "pytestmark"
                   for t in node.targets):
            continue
        for sub in ast.walk(node.value):
            if isinstance(sub, ast.Attribute) and sub.attr == MARKER:
                return True
    return False


def _decorator_marked(node) -> bool:
    """函数/类装饰器携带 pytest.mark.real_godot。"""
    for dec in getattr(node, "decorator_list", None) or []:
        for sub in ast.walk(dec):
            if isinstance(sub, ast.Attribute) and sub.attr == MARKER:
                return True
    return False


def _marked_test_functions(tree):
    """标记用例函数列表 [(FunctionDef, scope)]。

    scope=module：整文件 pytestmark → 全部 test_* 函数；
    scope=class / function：命中装饰器的类（展开到类内 test_*）/ 函数。"""
    out = []
    if _module_marked(tree):
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name.startswith("test_"):
                out.append((node, "module"))
        return out
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and _decorator_marked(node):
            for sub in ast.walk(node):
                if isinstance(sub, ast.FunctionDef) \
                        and sub.name.startswith("test_") \
                        and sub not in seen:
                    seen.add(sub)
                    out.append((sub, "class"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                and node.name.startswith("test_") \
                and _decorator_marked(node) and node not in seen:
            seen.add(node)
            out.append((node, "function"))
    return out


def _step_functions(tree):
    """pytest-bdd 步骤函数（given/when/then 装饰）。"""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            d = dec.func if isinstance(dec, ast.Call) else dec
            if isinstance(d, ast.Attribute) and d.attr in _STEP_DECORATORS:
                out.append(node)
                break
    return out


def _iter_marked_files():
    """(rel, path, tree)——AST 判定携带 real_godot 标记的测试文件
    （模块 pytestmark 或任意 test_ 函数/类装饰器）。"""
    for rel, p in _iter_test_py():
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        if _module_marked(tree) or _marked_test_functions(tree):
            yield rel, p, tree


# ─────────────────────────────── S3 ───────────────────────────────

# S3 白名单：真机标记用例可消费的非 function 夹具——只读模板工厂
# （A2）与 pytest 框架自带（tmp_path_factory 为 session 作用域）。
_S3_ALLOW_NONFUNCTION_FIXTURES = {
    "tmp_path_factory",
    "forms_template",
    "worker_battery_template",
    "d2_template",
    "h1_template",
    "map_source_template",
    "r6_template",
    # SEE-1691 真机 e2e：模块级只读模板（经 build_real_project_template
    # 工厂建好并冻结，含建好的归属映射；每用例真拷贝克隆）
    "see1691_template",
    # SEE-1695 M5：重录比对共享模板态（build_serial_template_state 建好
    # 并冻结；三条重录用例在模块内共享，每用例真拷贝克隆）
    "rerecord_state",
}


def _fixture_defs_in_tree(tree) -> list:
    """[(定义节点, 是否类级)]：模块级与类级夹具定义分开标记。

    类级夹具不进模块级测试的可见面——同文件同名时模块级定义优先
    （pytest 语义）。"""
    out: list = []

    def collect(stmts, class_level):
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((st, class_level))
            elif isinstance(st, ast.ClassDef):
                collect(st.body, True)
    collect(tree.body, False)
    return out


def _fixture_registry(trees_by_rel) -> dict:
    """name → [entry]。定义在标记文件或 conftest 里都算（§SPEC-017 S3）。

    scope 缺省 function；识别关键字实参、位置实参（`@pytest.fixture(
    "module")`）与模块常量 scope（`scope=SHARED` 一步回溯）三类写法。
    autouse 标记单独记（autouse 夹具不进用例签名也会对标记用例生效）。
    同名夹具的多条定义全部保留——「实际生效定义」由 `_effective_fixture`
    按 pytest 语义解析（§SPEC-028 rev15），本表不预判谁生效。
    entry 字段：scope / autouse / node / rel / tree / class_level。"""
    reg: dict = {}
    for rel, tree in trees_by_rel.items():
        for node, class_level in _fixture_defs_in_tree(tree):
            for dec in node.decorator_list:
                d = dec.func if isinstance(dec, ast.Call) else dec
                if not (isinstance(d, ast.Attribute) and d.attr == "fixture"):
                    continue
                scope, autouse = "function", False
                if isinstance(dec, ast.Call):
                    for a in dec.args:
                        if isinstance(a, ast.Constant) \
                                and isinstance(a.value, str):
                            scope = str(a.value)
                    for kw in dec.keywords:
                        if kw.arg == "scope":
                            v = kw.value
                            if isinstance(v, ast.Constant) \
                                    and isinstance(v.value, str):
                                scope = str(v.value)
                            elif isinstance(v, ast.Name):
                                c = _module_const_for(tree, v.id)
                                if isinstance(c, str):
                                    scope = c
                        elif kw.arg == "autouse":
                            if isinstance(kw.value, ast.Constant) \
                                    and kw.value.value:
                                autouse = True
                reg.setdefault(node.name, []).append(
                    {"scope": scope, "autouse": autouse, "node": node,
                     "rel": rel, "tree": tree, "class_level": class_level})
    return reg


def _requested_fixture_names(fn_node) -> list:
    """形参夹具 + usefixtures 字面量（消费面）。"""
    names = [a.arg for a in fn_node.args.args]
    names += [a.arg for a in fn_node.args.kwonlyargs]
    for dec in fn_node.decorator_list:
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) \
                and dec.func.attr == "usefixtures":
            for a in dec.args:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    names.append(a.value)
    return names


# 模板工厂构造名（A2 唯一入口）：白名单核验要求夹具定义真实引用其一
# （直接调用，或经同文件 helper 间接——d2 电池的 _build_template 形态）。
_S3_FACTORY_CALLEES = ("build_real_project_template", "RealProjectTemplate")


def _conftest_depth(def_rel: Path, consumer_rel: Path):
    """conftest 定义对消费者文件的目录深度（同目录 0，逐级上溯 +1）；
    该 conftest 不在消费者目录链上则 None（不生效）。"""
    if def_rel.name != "conftest.py":
        return None
    cdir = def_rel.parent
    depth = 0
    cur = consumer_rel.parent
    while True:
        if cur == cdir:
            return depth
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent
        depth += 1


def _effective_fixture(name, consumer_rel, registry, allow_global=True):
    """pytest 实际生效定义（§SPEC-028 rev15）：

    1. 消费者所在文件内的同名定义——**后定义覆盖**（同文件多条取行号
       最大者），且模块级定义优先于类级（类夹具不进模块级可见面）；
       测试模块的定义优先于 conftest。
    2. 否则最近的适用 conftest.py（同目录优先，逐级上溯）；**同一
       conftest 内多条同名定义同样后定义覆盖**（模块级优先于类级）。
    3. 否则（allow_global）注册面全域回退——兼容「夹具挪进 conftest」的
       注入形态（既有门用例的负对照依赖此面）；按 (文件, 行号) 确定化。
       autouse 不适用回退（无关文件的 autouse 对消费者不生效）。
    """
    entries = registry.get(name) or []
    if not entries:
        return None
    consumer = Path(consumer_rel)

    def _order_key(e):
        # 模块级优先（True > False），同组内后定义覆盖
        return (not e.get("class_level"), e["node"].lineno)

    same = [e for e in entries if Path(e["rel"]) == consumer]
    if same:
        return max(same, key=_order_key)
    best, best_depth = None, None
    for e in entries:
        depth = _conftest_depth(Path(e["rel"]), consumer)
        if depth is None:
            continue
        if best is None or depth < best_depth:
            best, best_depth = e, depth
        elif depth == best_depth and _order_key(e) > _order_key(best):
            # 同一 conftest 内多条同名定义：后定义覆盖（pytest 语义）
            best = e
    if best is not None:
        return best
    if not allow_global:
        return None
    other = [e for e in entries
             if Path(e["rel"]) != consumer
             and Path(e["rel"]).name != "conftest.py"]
    if other:
        return max(other, key=lambda e: (Path(e["rel"]).as_posix(),
                                         e["node"].lineno))
    return None


def _factory_reachable_nodes(tree) -> set:
    """同树内「（直接或经同文件调用链）引用模板工厂」的**定义节点**集合。

    按节点身份（id）而非函数名——同名真/假定义不得互相放行（§SPEC-028
    rev15：白名单只按名字登记的漏报收口）。"""
    fn_nodes: dict = {}
    direct: set = set()
    callees: dict = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        fn_nodes[id(node)] = node
        names = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call):
                f = sub.func
                if isinstance(f, ast.Name):
                    names.add(f.id)
                    if f.id in _S3_FACTORY_CALLEES:
                        direct.add(id(node))
                elif isinstance(f, ast.Attribute) \
                        and f.attr in _S3_FACTORY_CALLEES:
                    direct.add(id(node))
        callees[id(node)] = names
    reach = set(direct)
    reach_names = {fn_nodes[i].name for i in reach}
    changed = True
    while changed:
        changed = False
        for nid, node in fn_nodes.items():
            if nid in reach:
                continue
            if callees[nid] & reach_names:
                reach.add(nid)
                reach_names.add(node.name)
                changed = True
    return reach


def _fixture_exposure(fn_node, consumer_rel, registry) -> list:
    """标记消费方够得着的夹具 [(name, chain, entry)]。

    从签名/usefixtures 出发；function 夹具的依赖在**其定义文件**上下文
    解析（pytest 语义：conftest 夹具的依赖在 conftest 上下文解析）；
    白名单名也返回（供白名单核验按实际生效定义判定）。"""
    out = []
    seen: set = set()
    frontier = [(n, [n], consumer_rel)
                for n in _requested_fixture_names(fn_node)]
    while frontier:
        name, chain, ctx = frontier.pop(0)
        key = (name, ctx)
        if key in seen:
            continue
        seen.add(key)
        e = _effective_fixture(name, ctx, registry)
        if e is None:
            continue
        out.append((name, chain, e))
        if name in _S3_ALLOW_NONFUNCTION_FIXTURES:
            continue
        if e["scope"] != "function":
            continue
        for dep in _requested_fixture_names(e["node"]):
            if (dep, e["rel"]) not in seen:
                frontier.append((dep, chain + [dep], e["rel"]))
    return out


def _autouse_exposure(rel, registry) -> list:
    """对 rel 生效的 autouse 非 function 夹具 [(name, entry)]。

    pytest 语义：autouse 无须进签名——定义在同文件或消费者目录链上的
    conftest.py 才生效；同名多处定义按实际生效定义解析（模块内定义覆盖
    conftest）；不含注册面全域回退（无关文件的 autouse 不生效）。"""
    out = []
    for name, entries in registry.items():
        if not any(e["autouse"] for e in entries):
            continue
        e = _effective_fixture(name, rel, registry, allow_global=False)
        if e is None or not e["autouse"] or e["scope"] == "function":
            continue
        out.append((name, e))
    return out


def _s3_offenders(trees_by_rel, registry) -> list:
    offenders = []
    reach_by_rel = {rel: _factory_reachable_nodes(tree)
                    for rel, tree in trees_by_rel.items()}
    seen_autouse: set = set()
    for rel, tree in trees_by_rel.items():
        consumers = list(_marked_test_functions(tree))
        if _module_marked(tree):
            seen_ids = {id(n) for n, _ in consumers}
            consumers += [(n, "step") for n in _step_functions(tree)
                          if id(n) not in seen_ids]
        for fn, _scope in consumers:
            for name, chain, e in _fixture_exposure(fn, rel, registry):
                if name in _S3_ALLOW_NONFUNCTION_FIXTURES:
                    if e["scope"] == "function":
                        continue
                    if id(e["node"]) in reach_by_rel[e["rel"]]:
                        continue
                    offenders.append(
                        f"{rel}: 白名单夹具 {name}（实际生效定义于 "
                        f"{e['rel']}，scope={e['scope']}）未引用只读模板"
                        "工厂（build_real_project_template / "
                        f"RealProjectTemplate）（L{e['node'].lineno}）——"
                        "白名单不按名字放行未经工厂的共享态")
                    continue
                if e["scope"] == "function":
                    continue
                via = "" if len(chain) == 1 else \
                    f"（经 {' -> '.join(chain[:-1])} 转手）"
                offenders.append(
                    f"{rel}: 标记用例消费非 function 夹具 {name}"
                    f"（实际生效定义于 {e['rel']}，scope={e['scope']}）"
                    f"不在只读模板工厂白名单{via}（L{fn.lineno}）")
        if not consumers:
            # autouse 只对存在标记消费者的文件判定（§SPEC-028 rev15）：
            # 未标记文件自身的 autouse 非 function 夹具不构成暴露面。
            continue
        for name, e in _autouse_exposure(rel, registry):
            if name in _S3_ALLOW_NONFUNCTION_FIXTURES:
                continue
            key = (name, e["rel"])
            if key in seen_autouse:
                continue
            seen_autouse.add(key)
            offenders.append(
                f"{rel}: autouse 非 function 夹具 {name}"
                f"（scope={e['scope']}，定义于 {e['rel']}）对标记用例"
                f"生效但不在只读模板工厂白名单（L{e['node'].lineno}）")
    return offenders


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
