"""SEE-1658 §SPEC-004/017/023 静态 lint 门（F1 交付：S1 / S2 / S4 / S6 / S7；
§SPEC-023 硬化：rel 前缀缺陷修复 + S2/S6 语义等价变体加强；
SEE-1684 M4 §SPEC-017：S3 / S5 新增，S7 改 AST 语义等价变体并扩到全部
标记文件——标记面按 AST 识别（pytestmark / 装饰器），bdd 不再漏扫）。

无 Godot 可跑（纯 AST / 文本扫描）。规则定义见 issue description
「规则定义」表；本文件是规则的机器化，改规则须同 PR 改这里。
规则实现与 AST 辅助在 `tests/unit/lint_rules_see1658.py`（tidy 补轮拆分：
判定语义、点名文案与扫描域零变化；本文件保留测试函数与规则字面量，
该模块落在 `_iter_test_py` 扫描域内，S2 文本面 / S4 / S6 对其生效）。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from tests.unit.lint_rules_see1658 import (
    MARKER,
    TESTS_DIR,
    _S7_ALLOW_FUNCS,
    _env_copy_hits,
    _environ_import_names,
    _fixture_registry,
    _iter_marked_files,
    _iter_test_py,
    _marked_test_functions,
    _os_aliases,
    _s2_env_direct_read_offenders,
    _s2_skip_family_offenders,
    _s2_which_probe_offenders,
    _s3_offenders,
    _s5_offenders,
    _s7_scan_units,
    _support_probe_names,
)

SUPPORT = TESTS_DIR / "support"
MARKED_COUNT_PIN = 55  # SEE-1674 §SPEC-021 +2（cap60 目录面真机两例）；SEE-1691 +3（真机 e2e：默认路径续行位点 / 卡尺复用 / A-EQUIV 对拍）；SEE-1695 M5：c3r6 case_b/case_d/case_e 改录制回放（-3）与 c3r6 重录比对三例（+3）相抵，钉死值不变；改数须同 PR 改本行

# S2 白名单：探测/隔离单源只允许在 tests/support 下定义
_S2_ALLOW_FILES = {"tests/support/real_godot.py"}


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

# 用例模块命名（pytest 收集面）。探测面 (c)–(e) 只对用例模块生效：
# tests/integration 下的 run_*.py 驱动脚本不是用例，env 读取是其合法接口
_TEST_MODULE = re.compile(r"(^|/)test_[^/]*\.py$")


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


# ─────────────────────────────── S3 ───────────────────────────────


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


def test_s3_hardened_scope_variants_named(tmp_path):
    """S3 加强负对照（§SPEC-028）：位置实参 scope 与模块常量 scope 两类
    语义等价写法必须与关键字 scope 同判——隐藏的共享态不能换写法绕过。"""
    def _user(consumed):
        return (
            "import pytest\n\n"
            "pytestmark = pytest.mark.real_godot\n\n\n"
            f"def test_consumes({consumed}):\n"
            f"    assert {consumed} is not None\n")

    positional = tmp_path / "defpos.py"
    positional.write_text(
        "import pytest\n\n\n"
        '@pytest.fixture("module")\n'
        "def rogue_positional():\n"
        "    return {}\n", encoding="utf-8")
    user_a = tmp_path / "userpos.py"
    user_a.write_text(_user("rogue_positional"), encoding="utf-8")
    const_scope = tmp_path / "defconst.py"
    const_scope.write_text(
        "import pytest\n\n"
        "SHARED_SCOPE = 'module'\n\n\n"
        "@pytest.fixture(scope=SHARED_SCOPE)\n"
        "def rogue_const():\n"
        "    return {}\n", encoding="utf-8")
    user_b = tmp_path / "userconst.py"
    user_b.write_text(_user("rogue_const"), encoding="utf-8")
    trees = {str(p): ast.parse(p.read_text(encoding="utf-8"))
             for p in (positional, user_a, const_scope, user_b)}
    offenders = _s3_offenders(trees, _fixture_registry(trees))
    named = {o for o in offenders if "rogue_positional" in o}, \
        {o for o in offenders if "rogue_const" in o}
    assert named[0], f"位置实参 scope 变体未被点名: {offenders}"
    assert named[1], f"模块常量 scope 变体未被点名: {offenders}"


def test_s3_hardened_exposure_variants_named(tmp_path):
    """S3 加强负对照（§SPEC-028）：经 function 夹具转手、autouse 非
    function 夹具、同名假白名单夹具（不引用模板工厂）三类变体必须
    被点名——共享态不得借道 function 夹具/autouse/同名登记绕过。"""
    handoff = tmp_path / "defhand.py"
    handoff.write_text(
        "import pytest\n\n\n"
        "@pytest.fixture(scope='module')\n"
        "def rogue_shared():\n"
        "    return {}\n\n\n"
        "@pytest.fixture\n"
        "def handoff(rogue_shared):\n"
        "    return rogue_shared\n", encoding="utf-8")
    user_a = tmp_path / "userhand.py"
    user_a.write_text(
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_handoff(handoff):\n"
        "    assert handoff is not None\n", encoding="utf-8")
    conftest = tmp_path / "conftest.py"
    conftest.write_text(
        "import pytest\n\n\n"
        "@pytest.fixture(autouse=True, scope='module')\n"
        "def rogue_autouse():\n"
        "    return {}\n", encoding="utf-8")
    user_b = tmp_path / "userauto.py"
    user_b.write_text(
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_autouse():\n"
        "    assert True\n", encoding="utf-8")
    fake = tmp_path / "deffake.py"
    fake.write_text(
        "import pytest\n\n\n"
        '@pytest.fixture(scope="module")\n'
        "def forms_template():\n"
        "    return {'fake': True}\n", encoding="utf-8")
    user_c = tmp_path / "userfake.py"
    user_c.write_text(
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_fake(forms_template):\n"
        "    assert forms_template is not None\n", encoding="utf-8")
    trees = {str(p): ast.parse(p.read_text(encoding="utf-8"))
             for p in (handoff, user_a, conftest, user_b, fake, user_c)}
    offenders = _s3_offenders(trees, _fixture_registry(trees))
    assert any("rogue_shared" in o and "handoff 转手" in o for o in offenders), \
        f"function 夹具转手变体未被点名: {offenders}"
    assert any("rogue_autouse" in o and "autouse" in o for o in offenders), \
        f"autouse 非 function 变体未被点名: {offenders}"
    assert any("forms_template" in o and "未引用只读模板工厂" in o
               for o in offenders), f"同名假白名单夹具未被点名: {offenders}"


# ─────────────────────────────── S5 ───────────────────────────────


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


def test_s5_hardened_variant_injections_named(tmp_path):
    """S5 加强负对照（§SPEC-028）：argv[0] 字面量引擎名、未列入成员集的
    subprocess 成员（getoutput）、两步别名（模块别名链）三类语义等价
    变体必须被点名；python -m CLI（首词非引擎）不误报。"""
    probe = tmp_path / "user.py"
    probe.write_text(
        "import pytest\n"
        "import subprocess\n"
        "import subprocess as sp\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_literal():\n"
        "    r = sp.run(['godot', '--headless', '--import', '--path',\n"
        "                '.'], capture_output=True)\n"
        "    assert r is not None\n\n\n"
        "def test_v_getoutput():\n"
        "    out = sp.getoutput('godot --version')\n"
        "    assert out\n\n\n"
        "def test_v_two_step():\n"
        "    real_godot = require_real_godot()\n"
        "    m2 = subprocess\n"
        "    r = m2.run([real_godot, '--headless', '--path', '.'],\n"
        "               capture_output=True)\n"
        "    assert r is not None\n\n\n"
        "def test_cli_ok():\n"
        "    r = sp.run(['python', '-m', 'godot_qa_toolkit.cli',\n"
        "                '--help'], capture_output=True)\n"
        "    assert r is not None\n", encoding="utf-8")
    tree = ast.parse(probe.read_text(encoding="utf-8"))
    offenders = _s5_offenders([("probe", probe, tree)])
    assert len(offenders) == 3, offenders
    assert all("直接 subprocess 拉引擎" in o for o in offenders), offenders
    # 字面量引擎 / getoutput / 两步别名三个注入点各自命中（行号互异）
    lines = {re.search(r"（L(\d+)）", o).group(1) for o in offenders}
    assert len(lines) == 3, offenders


# ─────────────────────────────── S7 ───────────────────────────────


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


def test_s7_hardened_alias_variants_named(tmp_path):
    """S7 加强负对照（§SPEC-028）：标注赋值别名、元组解包别名、海象
    别名三类裸别名语义等价变体必须点名；单键读取不误报。"""
    probe = tmp_path / "user.py"
    probe.write_text(
        "import os\n"
        "import pytest\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_annassign():\n"
        "    env: dict = os.environ\n"
        "    assert env\n\n\n"
        "def test_v_tuple():\n"
        "    env, other = os.environ, {}\n"
        "    assert env and other is not None\n\n\n"
        "def test_v_walrus():\n"
        "    if (env := os.environ):\n"
        "        assert env\n\n\n"
        "def test_single_key_ok():\n"
        "    assert os.environ.get('PATH')\n", encoding="utf-8")
    tree = ast.parse(probe.read_text(encoding="utf-8"))
    os_aliases = _os_aliases(tree)
    environ_names = _environ_import_names(tree)
    hits = []
    for fn, _scope in _marked_test_functions(tree):
        hits += _env_copy_hits(fn, os_aliases, environ_names)
    forms = [f for _n, f in hits]
    assert len(hits) == 3, hits
    assert any("标注赋值别名" in f for f in forms), forms
    assert any("元组解包别名" in f for f in forms), forms
    assert any("海象别名" in f for f in forms), forms


# ───────────── §SPEC-028 rev15：S3 实际生效定义 / autouse 生效面 ─────────────

_S3_MARK = "import pytest\n\npytestmark = pytest.mark.real_godot\n\n\n"


def _s3_scan(files: dict) -> list:
    trees = {rel: ast.parse(src, filename=rel) for rel, src in files.items()}
    return _s3_offenders(trees, _fixture_registry(trees))


def test_s3_effective_definition_shadowing_named():
    """S3 实际生效定义（§SPEC-028 rev15）：同名夹具按 pytest 语义解析
    ——同文件后定义覆盖、测试模块定义优先于 conftest、最近 conftest
    优先、无关文件的定义不参与（当同文件/conftest 有效时）。"""
    # #1：conftest function + 标记模块 module（模块定义生效）→ 点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 1\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "shared" in offenders[0], offenders
    assert "scope=module" in offenders[0], offenders
    # #2 反向：conftest module + 标记模块 function（模块定义生效）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture\ndef shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 同文件 function 在前、module 在后（后定义生效）→ 点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture\ndef shared():\n    return 1\n\n\n"
            "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # 同文件 module 在前、function 在后（后定义生效）→ 不点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 1\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 最近 conftest（unit 层 function）优先于上层 conftest（module）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 无关目录的 module 定义不压过消费者目录链上的 conftest function
    offenders = _s3_scan({
        "tests/other/ndef.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n"),
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders


def test_s3_autouse_effective_scope_named():
    """S3 autouse 生效面（§SPEC-028 rev15）：只对存在标记消费者的文件
    判定；同一 conftest 夹具对多文件按定义去重；同名时模块内定义覆盖
    conftest（生效定义非 function 才点名）。"""
    auto_def = (
        "import pytest\n\n\n"
        "@pytest.fixture(autouse=True, scope='module')\n"
        "def shared_auto():\n    return {}\n")
    # 未标记文件自身的 autouse 非 function 夹具 → 不点名
    offenders = _s3_scan({
        "tests/unit/test_plain.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def rogue_auto():\n    return {}\n\n\n"
            "def test_plain():\n    assert True\n"),
    })
    assert offenders == [], offenders
    # conftest autouse 但目录内无标记消费者 → 不点名
    offenders = _s3_scan({
        "tests/unit/conftest.py": auto_def,
        "tests/unit/test_plain.py": "def test_plain():\n    assert True\n",
    })
    assert offenders == [], offenders
    # conftest autouse + 两个标记文件 → 只点名一次（按定义去重）
    offenders = _s3_scan({
        "tests/unit/conftest.py": auto_def,
        "tests/unit/test_a.py": _S3_MARK + "def test_a():\n    assert True\n",
        "tests/unit/test_b.py": _S3_MARK + "def test_b():\n    assert True\n",
    })
    assert len(offenders) == 1 and "shared_auto" in offenders[0], offenders
    # 标记文件自身的 autouse 非 function 夹具 → 点名（既有面不回退）
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(autouse=True, scope='module')\n"
            "def rogue_auto():\n    return {}\n\n\n"
            "def test_uses():\n    assert True\n"),
    })
    assert len(offenders) == 1 and "rogue_auto" in offenders[0], offenders
    # function scope 的 autouse → 不点名（既有面不回退）
    offenders = _s3_scan({
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True)\ndef shared_auto():\n"
            "    return {}\n"),
        "tests/unit/test_a.py": _S3_MARK + "def test_a():\n    assert True\n",
    })
    assert offenders == [], offenders
    # 同名 autouse：conftest module 被模块内 function 定义覆盖 → 不点名
    offenders = _s3_scan({
        "tests/unit/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 'conftest'\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(autouse=True)\ndef auto_x():\n"
            "    return 'module'\n\n\n"
            "def test_uses():\n    assert True\n"),
    })
    assert offenders == [], offenders


def test_s3_whitelist_shadow_effective_named():
    """S3 白名单 shadow（§SPEC-028 rev15）：白名单核验按实际生效定义
    与节点身份判定——同名真定义在前、假定义在后（后者生效）必须点名；
    假定义在前、真定义在后反而不点名；conftest 假定义被模块真定义
    覆盖时不点名。"""
    tpl_import = ("from tests.support.real_godot import "
                  "build_real_project_template\n")
    real_def = (
        "@pytest.fixture(scope=\"module\")\n"
        "def forms_template(tmp_path_factory):\n"
        "    return build_real_project_template(\n"
        "        tmp_path_factory.mktemp('t') / 'p', godot_bin='g')\n")
    fake_def = (
        "@pytest.fixture(scope=\"module\")\n"
        "def forms_template():\n    return {'fake': True}\n")
    user = ("def test_uses(forms_template):\n"
            "    assert forms_template is not None\n")
    prelude = _S3_MARK + "import pytest\n" + tpl_import + "\n\n"

    offenders = _s3_scan({"tests/unit/test_user.py":
                          prelude + real_def + "\n\n" + fake_def
                          + "\n\n" + user})
    assert len(offenders) == 1 and "forms_template" in offenders[0], offenders
    assert "未引用只读模板工厂" in offenders[0], offenders
    offenders = _s3_scan({"tests/unit/test_user.py":
                          prelude + fake_def + "\n\n" + real_def
                          + "\n\n" + user})
    assert offenders == [], offenders
    offenders = _s3_scan({
        "tests/unit/conftest.py": "import pytest\n\n\n" + fake_def,
        "tests/unit/test_user.py": prelude + real_def + "\n\n" + user,
    })
    assert offenders == [], offenders


def test_s5_alias_fixpoint_multi_round_named():
    """S5 别名不动点（§SPEC-028 rev15 #4）：源序逆置的运行时合法两步
    绑定（依赖赋值先于其来源出现在 AST 遍历序）需要多轮回溯——单轮
    退化（range(1)）必须被本用例判红；单轮链作为对照。"""
    multi = (
        "import subprocess\n\n"
        "import pytest\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_chain():\n"
        "    sp3.run([require_real_godot(), '--headless', '--path', '.'])\n"
        "\n\n"
        "def _bind_member():\n"
        "    global sp3\n"
        "    sp3 = sp2\n\n\n"
        "def _bind_module():\n"
        "    global sp2\n"
        "    sp2 = subprocess\n")
    tree = ast.parse(multi)
    offenders = _s5_offenders([("probe", Path("/tmp/probe.py"), tree)])
    assert len(offenders) == 1, offenders
    assert "直接 subprocess 拉引擎" in offenders[0], offenders
    single = (
        "import subprocess as sp\n\n"
        "import pytest\n\n"
        "from tests.support.real_godot import require_real_godot\n\n"
        "pytestmark = pytest.mark.real_godot\n\n\n"
        "def test_v_two_step():\n"
        "    real_godot = require_real_godot()\n"
        "    m2 = sp\n"
        "    sp2 = m2\n"
        "    sp2.run([real_godot, '--headless', '--path', '.'])\n")
    tree = ast.parse(single)
    offenders = _s5_offenders([("probe", Path("/tmp/probe.py"), tree)])
    assert len(offenders) == 1, offenders


def test_s3_same_conftest_redefinition_effective_named():
    """S3 同一 conftest 内同名夹具重复定义（§SPEC-028 rev15 第 2 轮）：
    pytest 以**后定义覆盖**——先 function 后 module 时 module 生效（点名）；
    先 module 后 function 时 function 生效（不点名）；同文件模块级定义
    优先于类级；同一 conftest 的白名单真/假 shadow 也按生效定义判定。"""
    # #1：同一 conftest 先 function、后 module → 点名 module
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 1\n\n\n"
            "@pytest.fixture(scope='module')\n"
            "def shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # #2：同一 conftest 先 module、后 function → 不点名
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n\n\n"
            "@pytest.fixture\ndef shared():\n    return 2\n"),
        "tests/unit/test_user.py": (
            _S3_MARK + "def test_uses(shared):\n"
            "    assert shared is not None\n"),
    })
    assert offenders == [], offenders
    # 同文件同名：模块级（module）优先于类级（function）→ 点名
    offenders = _s3_scan({
        "tests/unit/test_user.py": (
            _S3_MARK + "@pytest.fixture(scope='module')\ndef shared():\n"
            "    return 1\n\n\n"
            "class TestGroup:\n"
            "    @pytest.fixture\n"
            "    def shared(self):\n        return 2\n\n\n"
            "def test_uses(shared):\n    assert shared is not None\n"),
    })
    assert len(offenders) == 1 and "scope=module" in offenders[0], offenders
    # 同一 conftest 白名单：真定义在前、假定义在后（假生效）→ 点名
    prelude = ("import pytest\n\n"
               "from tests.support.real_godot import "
               "build_real_project_template\n\n\n")
    real_def = ("@pytest.fixture(scope=\"module\")\n"
                "def forms_template(tmp_path_factory):\n"
                "    return build_real_project_template(\n"
                "        tmp_path_factory.mktemp('t') / 'p', godot_bin='g')\n")
    fake_def = ("@pytest.fixture(scope=\"module\")\n"
                "def forms_template():\n    return {'fake': True}\n")
    user = ("def test_uses(forms_template):\n"
            "    assert forms_template is not None\n")
    offenders = _s3_scan({
        "tests/conftest.py": prelude + real_def + "\n\n" + fake_def,
        "tests/unit/test_user.py": _S3_MARK + user,
    })
    assert len(offenders) == 1 and "forms_template" in offenders[0], offenders
    # 同一 conftest 白名单：假定义在前、真定义在后（真生效）→ 不点名
    offenders = _s3_scan({
        "tests/conftest.py": prelude + fake_def + "\n\n" + real_def,
        "tests/unit/test_user.py": _S3_MARK + user,
    })
    assert offenders == [], offenders


def test_s3_same_conftest_autouse_redefinition_named():
    """S3 同一 conftest 内 autouse 同名夹具重复定义：后定义覆盖的生效
    定义非 function 才点名——先 function 后 module（module 生效）点名；
    先 module 后 function（function 生效）不点名。"""
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True)\ndef auto_x():\n    return 1\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 2\n"),
        "tests/unit/test_user.py": _S3_MARK + "def test_uses():\n"
        "    assert True\n",
    })
    assert len(offenders) == 1 and "auto_x" in offenders[0], offenders
    assert "scope=module" in offenders[0], offenders
    offenders = _s3_scan({
        "tests/conftest.py": (
            "import pytest\n\n\n"
            "@pytest.fixture(autouse=True, scope='module')\n"
            "def auto_x():\n    return 1\n\n\n"
            "@pytest.fixture(autouse=True)\ndef auto_x():\n    return 2\n"),
        "tests/unit/test_user.py": _S3_MARK + "def test_uses():\n"
        "    assert True\n",
    })
    assert offenders == [], offenders
