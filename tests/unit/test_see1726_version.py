"""SEE-1726 §SPEC-001 — 版本声明双源一致（pyproject ↔ GQT_VERSION = 0.4.5）。

§SPEC-050 处置注记：原「全仓 0.4.4 陈旧字面扫描 + allowlist」与「runbook 计数钉」
已退役——它们盯的是「文档残留旧版本号」这一发布流程问题（发布 checklist 职责），
且全仓扫描面恒等于声明类别面；依据见 D-015 台账。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_root_all_info

import re
from pathlib import Path

from godot_qa_toolkit.gherkin.addon import GQT_VERSION

REPO = Path(__file__).parents[2]
CURRENT_VERSION = "0.4.5"

_CURRENT_FILES = ("pyproject.toml", "README.md")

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
    assert hits >= 2  # pyproject + README 双源声明（§SPEC-050：去 runbook 计数钉）
