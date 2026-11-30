"""SEE-1658 §SPEC-004/017 静态 lint 门（F1 交付：S1 / S2 / S4 / S6 / S7）。

无 Godot 可跑（纯 AST / 文本扫描）。规则定义见 issue description
「规则定义」表；本文件是规则的机器化，改规则须同 PR 改这里。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parents[1]
SUPPORT = TESTS_DIR / "support"
MARKER = "real_godot"
MARKED_COUNT_PIN = 50  # §SPEC-017 初值；改数须同 PR 改本行

# S2 白名单：探测/隔离单源只允许在 tests/support 下定义
_S2_ALLOW_FILES = {"tests/support/real_godot.py"}
# S7 白名单：真机子进程 env 构造 idiom 只允许出现在单源与具名适配器
_S7_ALLOW_FILES = {"tests/support/real_godot.py",
                   "tests/unit/test_c3r6_fakekill_see1631.py"}


_LINT_FILE = "unit/test_atomization_lint_see1658.py"


def _iter_test_py():
    for p in sorted(TESTS_DIR.rglob("*.py")):
        rel = p.relative_to(TESTS_DIR).as_posix()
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
    for rel, p in _iter_test_py():
        text = p.read_text(encoding="utf-8")
        for lit in banned:
            if lit in text:
                offenders.append(f"{rel}: {lit}")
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
        p = TESTS_DIR / rel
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
