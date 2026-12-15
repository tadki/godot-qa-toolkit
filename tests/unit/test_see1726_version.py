"""SEE-1726 §SPEC-001 — 版本声明升级到 0.4.5（与发布 tag 对齐）。

判据：`pyproject.toml`、GQT_VERSION、当前安装/使用指引一致；历史/兼容性
旧值只允许存活在明确的豁免面（gherkin requires_gqt 兼容样本、模板示例、
录播夹具），逐条登记于 Doc 阶段文档（本测试是代码侧守门）。
"""

from __future__ import annotations

import re
from pathlib import Path

from godot_qa_toolkit.gherkin.addon import GQT_VERSION

REPO = Path(__file__).resolve().parents[2]
CURRENT_VERSION = "0.4.5"

# 允许保留旧版本值的文件（历史/兼容性样本）——其余当前声明面必须 = 0.4.5。
_HISTORICAL_ALLOWLIST = (
    "tests/unit/test_gherkin_preflight_see1624.py",
    "tests/unit/gherkin_fixtures.py",
    "tests/unit/test_gherkin_review_r4_see1624.py",
    "tests/unit/recordings/c3r6/template.json",
    "docs/templates/adoption_spec.md",
    "docs/contracts/gherkin.md",
    "src/godot_qa_toolkit/gherkin/addon.py",
    "tests/unit/test_see1726_version.py",  # 本测试的扫描目标字符串本身
)

_CURRENT_FILES = (
    "pyproject.toml", "README.md",
) + tuple(str(p.relative_to(REPO)) for p in (REPO / "docs/runbook").glob("*.md"))


_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"', re.M)


def _pyproject_version() -> str:
    """pyproject 的 [project].version（regex 解析，3.10 无 stdlib tomllib）。"""
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    m = _VERSION_RE.search(text)
    assert m is not None, "pyproject.toml missing [project] version"
    return m.group(1)


def test_pyproject_and_gqt_version_agree_on_045():
    assert _pyproject_version() == CURRENT_VERSION
    assert GQT_VERSION == f"v{CURRENT_VERSION}"


def test_current_version_declarations_carry_045():
    pats = (r"@v" + CURRENT_VERSION, r"`" + CURRENT_VERSION + r"`",
            r"gqt " + CURRENT_VERSION + r"\b",
            r"v" + CURRENT_VERSION + r" `--help`")
    hits = 0
    for rel in _CURRENT_FILES:
        text = (REPO / rel).read_text(encoding="utf-8")
        hits += sum(len(re.findall(p, text)) for p in pats)
    assert hits >= 4  # pyproject + README pin/versioning + runbook 对齐行


def test_no_stale_version_outside_historical_allowlist():
    offenders: dict[str, list[int]] = {}
    for p in REPO.rglob("*"):
        if not p.is_file():
            continue
        rel = str(p.relative_to(REPO))
        if rel.startswith((".git/", ".qa-cache/", "build/")):
            continue
        if p.suffix not in {".py", ".toml", ".md", ".json"}:
            continue
        if rel in _HISTORICAL_ALLOWLIST:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            if "0.4.4" in line:
                offenders.setdefault(rel, []).append(i)
    assert offenders == {}, f"陈旧版本声明残留: {offenders}"


def test_test_tree_imports_stay_py310_compatible():
    """CI 矩阵含 Python 3.10：测试树不得引入 3.11+ 的 stdlib 模块
    （tomllib 首发于 3.11；本仓 requires-python >=3.10）。"""
    import ast
    new_in_311 = {"tomllib", "tomli_w", "contextlib.chdir", "asyncio.Timeout",
                  "graphlib"}
    forbidden = {"tomllib", "tomli_w", "graphlib"}
    offenders = []
    for p in (REPO / "tests").rglob("*.py"):
        rel = str(p.relative_to(REPO))
        if rel.startswith("tests/support/"):
            continue  # 真机 support 可自带版本分支
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".")[0]]
            for n in names:
                if n in forbidden:
                    offenders.append(f"{rel}: {n}")
    assert not offenders, f"3.10 不可用 stdlib 引用: {offenders}"
