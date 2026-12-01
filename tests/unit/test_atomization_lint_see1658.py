"""SEE-1658 §SPEC-004/017/023 静态 lint 门（F1 交付：S1 / S2 / S4 / S6 / S7；
§SPEC-023 硬化：rel 前缀缺陷修复 + S2/S6 语义等价变体加强）。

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
# S7 白名单：真机子进程 env 构造 idiom 只允许出现在单源与具名适配器
_S7_ALLOW_FILES = {"tests/support/real_godot.py",
                   "tests/unit/test_c3r6_fakekill_see1631.py"}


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
        # (c) skip 家族实参里的引擎可用性文案 / 单源探测条件引用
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
                offenders.append(f"{rel}: 引擎可用性 skip（{hit}）")
        # (d) PATH 级引擎探测：shutil.which("godot"/"gut*")——绕开单源
        # 在快车道也能借 PATH 摸到真引擎（机器相关）
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "which" and node.args \
                    and isinstance(node.args[0], ast.Constant) \
                    and isinstance(node.args[0].value, str) \
                    and ("godot" in node.args[0].value.lower()
                         or "gut" in node.args[0].value.lower()):
                offenders.append(
                    f"{rel}: 自带探测 shutil.which(...)（L{node.lineno}）")
        # (e) 引擎二进制 os.environ 直读——仅真机组用例：未标记用例读到的
        # GQT_GODOT_BIN 必然是 conftest 注入的 stub（机器无关）；marked
        # 用例绕开单源直读才是真实旁路面（躲开具名失败与 stub 过滤）
        if MARKER in text and "def test_" in text:
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) \
                        and isinstance(node.func, ast.Attribute) \
                        and node.func.attr == "get" \
                        and isinstance(node.func.value, ast.Attribute) \
                        and node.func.value.attr == "environ" and node.args \
                        and isinstance(node.args[0], ast.Constant) \
                        and node.args[0].value == "GQT_GODOT_BIN":
                    offenders.append(
                        f"{rel}: 自带探测 os.environ.get(GQT_GODOT_BIN)"
                        f"（L{node.lineno}）")
                if isinstance(node, ast.Subscript) \
                        and isinstance(node.value, ast.Attribute) \
                        and node.value.attr == "environ" \
                        and isinstance(node.ctx, ast.Load) \
                        and isinstance(node.slice, ast.Constant) \
                        and node.slice.value == "GQT_GODOT_BIN":
                    offenders.append(
                        f"{rel}: 自带探测 os.environ[\"GQT_GODOT_BIN\"] 读"
                        f"（L{node.lineno}）")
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


# ─────────────────────────────── S7 ───────────────────────────────


def test_s7_engine_env_construction_single_source():
    offenders = []
    idiom = 'os.environ.items() if not k.startswith("GQT_")'
    marked_files = set()
    for rel, p in _iter_test_py():
        if not rel.startswith("tests/unit/"):
            continue
        text = p.read_text(encoding="utf-8")
        if MARKER in text and ("def test_" in text):
            marked_files.add(rel)
    for rel in sorted(marked_files):
        p = TESTS_DIR / rel.removeprefix("tests/")
        text = p.read_text(encoding="utf-8")
        if rel in _S7_ALLOW_FILES:
            continue
        if idiom in text or "dict(os.environ)" in text \
                or "dict(_os.environ)" in text:
            offenders.append(
                f"{rel}: 引擎子进程 env 未走 tests/support 单源")
    support = (SUPPORT / "real_godot.py").read_text(encoding="utf-8")
    assert "def engine_subprocess_env" in support, (
        "S7 单源工厂缺失：tests/support/real_godot.engine_subprocess_env")
    assert not offenders, "S7 违规：\n" + "\n".join(offenders)
