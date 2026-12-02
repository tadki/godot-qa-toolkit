"""SEE-1658 §SPEC-004/017/023 静态 lint 门（F1 交付：S1 / S2 / S4 / S6 / S7；
§SPEC-023 硬化：rel 前缀缺陷修复 + S2/S6 语义等价变体加强；
SEE-1684 M4 §SPEC-017：S3 / S5 新增，S7 改 AST 语义等价变体并扩到全部
标记文件——标记面按 AST 识别（pytestmark / 装饰器），bdd 不再漏扫）。

无 Godot 可跑（纯 AST / 文本扫描）。规则定义见 issue description
「规则定义」表；本文件是规则的机器化，改规则须同 PR 改这里。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parents[1]
SUPPORT = TESTS_DIR / "support"
MARKER = "real_godot"
MARKED_COUNT_PIN = 52  # SEE-1674 §SPEC-021 +2（cap60 目录面真机两例）；改数须同 PR 改本行

# S2 白名单：探测/隔离单源只允许在 tests/support 下定义
_S2_ALLOW_FILES = {"tests/support/real_godot.py"}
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
}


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


def _parse(rel: str, p: Path):
    return ast.parse(p.read_text(encoding="utf-8"), filename=rel)


# ─────────────────────────────── S1 ───────────────────────────────


def test_s1_marker_registered_and_strict_pinned(request):
    ini_markers = {m.strip().split(":", 1)[0]
                   for m in request.config.getini("markers")}
    assert MARKER in ini_markers, (
        "real_godot marker 未注册（conftest pytest_configure）")


def _count_marked_real_godot_items():
    """真实收集计数（parametrize / bdd 场景都精确）。

    必须用**子进程**收集：进程内嵌套 pytest.main 会污染外层会话的
    插件状态（bdd contract 钩子挂在同一 Config 对象上）。"""
    import re
    import subprocess
    import sys

    r = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-m", MARKER,
         "--collect-only", "-q", "-p", "no:cacheprovider"],
        capture_output=True, text=True, timeout=300)
    # -q --collect-only 输出为「文件: 条数」汇总行（非逐 id 行）
    per_file = {}
    for ln in r.stdout.splitlines():
        m = re.fullmatch(r"(tests/\S+): (\d+)", ln.strip())
        if m:
            per_file[m.group(1)] = int(m.group(2))
    total = sum(per_file.values())
    return total, per_file


def test_s1_marked_real_godot_count_pinned():
    got, per_file = _count_marked_real_godot_items()
    assert got == MARKED_COUNT_PIN, (
        f"real_godot 收集条数 {got} != 钉死值 {MARKED_COUNT_PIN}"
        "（改数须同 PR 改 MARKED_COUNT_PIN）；\n" + str(per_file))


def test_s1b_unregistered_marker_fails_under_strict_markers():
    """S1b（SEE-1658 §SPEC-004）：严格 marker 行为探针——未注册
    marker 必须让 pytest 收集期直接报错（--strict-markers 真生效，
    不是名义检查）。探针文件写进 tests/ 树内使 pyproject 的
    rootdir 配置生效，跑完即删；带未注册 marker 不计入 S1 钉死值。"""
    import subprocess
    import sys

    probe = TESTS_DIR / "unit" / "test_see1658_strict_probe_tmp.py"
    assert not probe.exists(), f"探针文件残留：{probe}"
    probe.write_text(
        "import pytest\n\n\n"
        "@pytest.mark.gqt_see1658_unknown_probe\n"
        "def test_unknown_marker_probe():\n"
        "    assert True\n",
        encoding="utf-8")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pytest",
             "tests/unit/test_see1658_strict_probe_tmp.py",
             "--collect-only", "-q", "-p", "no:cacheprovider"],
            capture_output=True, text=True, timeout=120,
            cwd=str(TESTS_DIR.parent))
    finally:
        probe.unlink(missing_ok=True)
    combined = (r.stdout or "") + (r.stderr or "")
    assert r.returncode != 0, (
        "未注册 marker 未被拒绝——--strict-markers 未生效\n" + combined)
    assert "gqt_see1658_unknown_probe" in combined, (
        "收集失败原因与未注册 marker 无关：\n" + combined)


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

# 用例模块命名（pytest 收集面）。探测面 (c)–(e) 只对用例模块生效：
# tests/integration 下的 run_*.py 驱动脚本不是用例，env 读取是其合法接口
_TEST_MODULE = re.compile(r"(^|/)test_[^/]*\.py$")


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


def test_s2_no_engine_availability_skips_or_probes_outside_support():
    offenders = []
    for rel, p in _iter_test_py():
        if rel in _S2_ALLOW_FILES or rel.startswith("tests/support/"):
            continue
        text = p.read_text(encoding="utf-8")
        if 'pytest.skip("real godot' in text or \
                'pytest.skip("real GUT' in text or \
                'pytest.skip("real Godot' in text:
            offenders.append(f"{rel}: 引擎可用性 skip")
        for probe in ("def _godot_available", "def _real_godot",
                      "def _find_gut", "def _gut_addon_src",
                      "def _gut_addon_source", "_GUT_SOURCES = ["):
            if probe in text:
                offenders.append(f"{rel}: 自带探测 {probe}")
        if not _TEST_MODULE.search(rel):
            continue
        tree = ast.parse(text, filename=rel)
        imported_support = _support_probe_names(tree)
        offenders += _s2_skip_family_offenders(rel, tree, imported_support)
        offenders += _s2_which_probe_offenders(rel, tree)
        if MARKER in text and "def test_" in text:
            offenders += _s2_env_direct_read_offenders(rel, tree)
    assert not offenders, "S2 违规：\n" + "\n".join(offenders)


# ─────────────────────────────── S4 ───────────────────────────────


def test_s4_no_test_module_imports():
    offenders = []
    for rel, p in _iter_test_py():
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                parts = name.split(".")
                if parts and parts[0].startswith("test_"):
                    offenders.append(f"{rel}: import {name} (L{node.lineno})")
    assert not offenders, "S4 违规（测试模块互相 import）：\n" + "\n".join(offenders)


# ─────────────────────────────── S6 ───────────────────────────────


def test_s6_no_machine_path_literals():
    offenders = []
    banned = ("/mnt/d/GodotProjects", "/home/jerry")
    # §SPEC-023③：同一本机位置的别种拼法（用户名 / 盘符 / Windows 形态）
    banned_res = (
        (re.compile(r"[/\\]{1,2}(?:home|Users)[/\\]{1,2}jerry"),
         "本机用户主目录（/home|Users/jerry）"),
        (re.compile(r"[/\\]{1,2}mnt[/\\]{1,2}[A-Za-z][/\\]{1,2}"
                    r"(?:GodotProjects|KingOfLikes)"),
         "本机项目根挂载拼法（/mnt/<盘>/GodotProjects|KingOfLikes）"),
        (re.compile(r"[A-Za-z]:[/\\]{1,2}(?:GodotProjects|KingOfLikes"
                    r"|Users[/\\]{1,2}jerry)"),
         "本机项目根 Windows 拼法（X:\\GodotProjects|KingOfLikes|Users\\jerry）"),
    )
    for rel, p in _iter_test_py():
        text = p.read_text(encoding="utf-8")
        for lit in banned:
            if lit in text:
                offenders.append(f"{rel}: {lit}")
        for rx, label in banned_res:
            m = rx.search(text)
            if m:
                offenders.append(
                    f"{rel}: 写死本机路径（{label}）「{m.group(0)}」")
    assert not offenders, "S6 违规（写死本机路径）：\n" + "\n".join(offenders)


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


def _fixture_registry(trees_by_rel) -> dict:
    """name → scope。定义在标记文件或 conftest 里都算（§SPEC-017 S3）；
    scope 字面量缺失按 function。"""
    reg: dict = {}
    for _rel, tree in trees_by_rel.items():
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                d = dec.func if isinstance(dec, ast.Call) else dec
                if not (isinstance(d, ast.Attribute) and d.attr == "fixture"):
                    continue
                scope = "function"
                if isinstance(dec, ast.Call):
                    for kw in dec.keywords:
                        if kw.arg == "scope" and isinstance(kw.value, ast.Constant):
                            scope = str(kw.value.value)
                reg[node.name] = scope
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


def _s3_offenders(trees_by_rel, registry) -> list:
    offenders = []
    for rel, tree in trees_by_rel.items():
        consumers = list(_marked_test_functions(tree))
        if _module_marked(tree):
            seen = {id(n) for n, _ in consumers}
            consumers += [(n, "step") for n in _step_functions(tree)
                          if id(n) not in seen]
        for fn, _scope in consumers:
            for name in _requested_fixture_names(fn):
                scope = registry.get(name)
                if scope is None or scope == "function":
                    continue
                if name in _S3_ALLOW_NONFUNCTION_FIXTURES:
                    continue
                offenders.append(
                    f"{rel}: 标记用例消费非 function 夹具 {name}"
                    f"（scope={scope}）不在只读模板工厂白名单"
                    f"（L{fn.lineno}）")
    return offenders


def test_s3_marked_nonfunction_fixtures_whitelisted():
    trees_by_rel = {}
    for rel, p in _iter_test_py():
        trees_by_rel[rel] = ast.parse(p.read_text(encoding="utf-8"),
                                      filename=rel)
    registry = _fixture_registry(trees_by_rel)
    offenders = _s3_offenders(trees_by_rel, registry)
    assert not offenders, "S3 违规：\n" + "\n".join(offenders)


def test_s3_violation_injection_named(tmp_path):
    """S3 负对照（违规注入不带 marker，不动 S1 钉死值）：夹具定义在
    标记文件之外（等价于挪进 conftest——注册表面覆盖 tests/** 全域），
    标记用例消费 module 级 rogue 夹具必须被点名。"""
    fixture_def = tmp_path / "fixturedef.py"
    fixture_def.write_text(
        "import pytest\n\n\n"
        "@pytest.fixture(scope='module')\n"
        "def rogue_module_fixture():\n"
        "    return 1\n", encoding="utf-8")
    user_file = tmp_path / "user.py"
    user_file.write_text(
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_consumes_rogue(rogue_module_fixture):\n"
        "    assert True\n", encoding="utf-8")
    trees = {str(fixture_def): ast.parse(fixture_def.read_text(encoding="utf-8")),
             str(user_file): ast.parse(user_file.read_text(encoding="utf-8"))}
    registry = _fixture_registry(trees)
    offenders = _s3_offenders(trees, registry)
    assert offenders, "注入的 module 级夹具消费未被 S3 点名"
    assert any("rogue_module_fixture" in o for o in offenders), offenders


# ─────────────────────────────── S5 ───────────────────────────────

_S5_SUBPROCESS_MEMBERS = {"run", "Popen", "call", "check_call", "check_output"}
_S5_PROBE_SOURCE_NAMES = {"require_real_godot", "real_godot_bin",
                          "_real_godot_bin"}


def _subprocess_bindings(tree):
    """subprocess 绑定：(模块别名集, 成员直导入名集)——
    `import subprocess as sp` 与 `from subprocess import run as r` 都认。"""
    mods, members = {"subprocess"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "subprocess":
                    mods.add(a.asname or "subprocess")
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            for a in node.names:
                members.add(a.asname or a.name)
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
    或 godot 命名的变量。非引擎调用（python -m CLI / cp -a / 假宿主）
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


def test_s5_marked_files_no_direct_engine_subprocess():
    offenders = _s5_offenders(list(_iter_marked_files()))
    assert not offenders, "S5 违规：\n" + "\n".join(offenders)


def test_s5_violation_injection_named(tmp_path):
    """S5 负对照：别名写法（import subprocess as sp）+ 探测绑定变量的
    引擎拉起必须被点名；python -m CLI 形态不得误报。"""
    probe = tmp_path / "user.py"
    probe.write_text(
        "import pytest\n"
        "import subprocess as sp\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def _launch(root):\n"
        "    real_godot = require_real_godot()\n"
        "    sp.run([real_godot, '--headless', '--import', '--path',\n"
        "            str(root)], capture_output=True, timeout=10)\n\n\n"
        "def test_launches_engine(tmp_path):\n"
        "    import sys\n"
        "    import subprocess as sp2\n"
        "    sp2.run([sys.executable, '-m', 'godot_qa_toolkit.cli',\n"
        "             '--help'], capture_output=True)\n",
        encoding="utf-8")
    tree = ast.parse(probe.read_text(encoding="utf-8"))
    offenders = _s5_offenders([("probe", probe, tree)])
    assert len(offenders) == 1, offenders
    assert "S5" in offenders[0] and "直接 subprocess 拉引擎" in offenders[0]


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


def _env_copy_hits(fn, os_aliases, environ_names) -> list:
    """标记用例函数体内的「os.environ 整表取用」语义等价变体。

    允许单键读取（os.environ.get("K") / os.environ["K"]）；挡
    copy/items/keys/values 链、dict(...)、{**environ}、environ | {...}、
    裸别名赋值（env = os.environ）、整表迭代与整表作实参。"""
    def is_environ_expr(n) -> bool:
        if isinstance(n, ast.Attribute) and n.attr == "environ" \
                and isinstance(n.value, ast.Name) \
                and n.value.id in os_aliases:
            return True
        return isinstance(n, ast.Name) and n.id in environ_names

    def contains_environ(n) -> bool:
        return any(is_environ_expr(x) for x in ast.walk(n))

    hits = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr in _S7_ENV_COPY_METHODS \
                and is_environ_expr(node.func.value):
            hits.append((node, f"os.environ.{node.func.attr}()"))
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "dict" and (
                any(contains_environ(a) for a in node.args)
                or any(contains_environ(kw.value) for kw in node.keywords)):
            hits.append((node, "dict(os.environ ...)"))
            continue
        if isinstance(node, ast.Dict) and any(
                k is None and contains_environ(v)
                for k, v in zip(node.keys, node.values)):
            hits.append((node, "{**os.environ}"))
            continue
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) \
                and (contains_environ(node.left)
                     or contains_environ(node.right)):
            hits.append((node, "os.environ | {...}"))
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and is_environ_expr(node.value):
            hits.append((node, "env = os.environ 裸别名"))
            continue
        if isinstance(node, (ast.For, ast.comprehension)) \
                and not isinstance(node.iter, ast.Call) \
                and is_environ_expr(node.iter):
            hits.append((node, "整表迭代 os.environ"))
            continue
        if isinstance(node, ast.Call) and (
                any(is_environ_expr(a) for a in node.args)
                or any(is_environ_expr(kw.value) for kw in node.keywords)):
            hits.append((node, "os.environ 整表作实参"))
            continue
    return hits


def test_s7_engine_env_construction_single_source():
    offenders = []
    for rel, _p, tree in _iter_marked_files():
        os_aliases = _os_aliases(tree)
        environ_names = _environ_import_names(tree)
        seen = set()
        for unit, name in _s7_scan_units(tree):
            if name is not None and (rel, name) in _S7_ALLOW_FUNCS:
                continue
            for node, form in _env_copy_hits(unit, os_aliases, environ_names):
                key = (name, node.lineno, node.col_offset)
                if key in seen:
                    continue
                seen.add(key)
                where = f"{name}()" if name else "模块级"
                offenders.append(
                    f"{rel}: {where} 引擎子进程 env 未走 tests/support "
                    f"单源（{form}，L{node.lineno}）（S7）")
    support = (SUPPORT / "real_godot.py").read_text(encoding="utf-8")
    assert "def engine_subprocess_env" in support, (
        "S7 单源工厂缺失：tests/support/real_godot.engine_subprocess_env")
    assert not offenders, "S7 违规：\n" + "\n".join(offenders)


_S7_REACHABLE_HELPER_PROBE = (
    "import os\n"
    "import pytest\n\n"
    "from tests.support.real_godot import require_real_godot\n\n"
    "pytestmark = pytest.mark.real_godot\n\n\n"
    "def _env_helper():\n"
    "    return dict(os.environ)\n\n\n"
    "@pytest.fixture\n"
    "def a_fixture():\n"
    "    return os.environ.copy()\n\n\n"
    "def test_uses_helper():\n"
    "    assert _env_helper() and a_fixture\n")

_S7_REACHABLE_STEP_PROBE = (
    "import os\n"
    "import pytest\n"
    "from pytest_bdd import given\n\n"
    "pytestmark = pytest.mark.real_godot\n\n\n"
    "@given('a step that builds env')\n"
    "def a_step():\n"
    "    return {**os.environ}\n")

_S7_REACHABLE_FAST_PROBE = (
    "import os\n"
    "import pytest\n\n"
    "from tests.support.real_godot import require_real_godot\n\n\n"
    "def test_unmarked_fast_lane():\n"
    "    env = {**os.environ}\n"
    "    assert env\n")


def test_s7_violation_injection_reachable_units(tmp_path):
    """S7 扩面负对照（复核 R2）：helper / 夹具 / 模块标记文件的 bdd
    步骤函数里的 env 构造都必须被点名；未标记 test_ 函数（快车道）
    不得误报。"""
    helper_probe = tmp_path / "helper_probe.py"
    helper_probe.write_text(_S7_REACHABLE_HELPER_PROBE, encoding="utf-8")
    step_probe = tmp_path / "step_probe.py"
    step_probe.write_text(_S7_REACHABLE_STEP_PROBE, encoding="utf-8")
    offenders = []
    for probe in (helper_probe, step_probe):
        tree = ast.parse(probe.read_text(encoding="utf-8"))
        os_aliases = _os_aliases(tree)
        environ_names = _environ_import_names(tree)
        for unit, name in _s7_scan_units(tree):
            for node, form in _env_copy_hits(unit, os_aliases, environ_names):
                offenders.append((probe.name, name, form))
    named = {(p, n) for p, n, _f in offenders}
    assert ("helper_probe.py", "_env_helper") in named, offenders
    assert ("helper_probe.py", "a_fixture") in named, offenders
    assert ("helper_probe.py", "test_uses_helper") not in named, offenders
    assert ("step_probe.py", "a_step") in named, offenders
    assert any("{**os.environ}" in f for _p, _n, f in offenders), offenders
    # 快车道未标记 test_ 函数的 env 构造不得进扫描面（同文件零改动）
    fast_probe = tmp_path / "fast_probe.py"
    fast_probe.write_text(_S7_REACHABLE_FAST_PROBE, encoding="utf-8")
    tree = ast.parse(fast_probe.read_text(encoding="utf-8"))
    units = _s7_scan_units(tree)
    assert not any(
        isinstance(u, ast.FunctionDef) and u.name == "test_unmarked_fast_lane"
        for u, _n in units), "未标记 test_ 函数不应成为扫描单元"


def test_s7_violation_injection_m1_qa_variants(tmp_path):
    """S7 负对照：M1 QA 点名的三个语义等价变体（{**os.environ}、
    os.environ.copy()、env = os.environ）+ dict(...) 形态全部点名；
    单键读取（os.environ.get("K")）不得误报。"""
    probe = tmp_path / "user.py"
    probe.write_text(
        "import os\n"
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_env_copy_star():\n"
        "    env = {**os.environ, 'X': '1'}\n"
        "    assert env\n\n\n"
        "def test_env_copy_method():\n"
        "    env = os.environ.copy()\n"
        "    assert env\n\n\n"
        "def test_env_copy_dict():\n"
        "    env = dict(os.environ, K='1')\n"
        "    assert env\n\n\n"
        "def test_env_alias():\n"
        "    env = os.environ\n"
        "    assert env\n\n\n"
        "def test_single_key_read_ok():\n"
        "    assert os.environ.get('PATH')\n", encoding="utf-8")
    tree = ast.parse(probe.read_text(encoding="utf-8"))
    os_aliases = _os_aliases(tree)
    environ_names = _environ_import_names(tree)
    hits = []
    for fn, _scope in _marked_test_functions(tree):
        hits += _env_copy_hits(fn, os_aliases, environ_names)
    forms = [f for _n, f in hits]
    assert len(hits) == 4, hits
    assert any("{**os.environ}" in f for f in forms), forms
    assert any("os.environ.copy()" in f for f in forms), forms
    assert any("dict(os.environ ...)" in f for f in forms), forms
    assert any("裸别名" in f for f in forms), forms
