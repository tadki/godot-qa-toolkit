"""SEE-1668 §SPEC-011：`--no-clean` help 文案对齐实际清理语义。

SEE-1665 之后默认 clean 的语义已变（只清理能确认归属的顶层工具产物，
不伸入调用方目录），help 仍写 `instead of clean-then-generate` 与实际
行为不符。判据：`gqt gherkin compile --help` 里该行不再含
`instead of clean-then-generate`，按实际清理语义描述；零行为变化
（既有 compile 测试不改不删且全过）。

自包含：CLI help 行为断言（subprocess，PYTHONPATH 固定本树）。
"""

import os  # gazelle:include_dep //:cli_subproc_py_info
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent.parent


def _compile_help_text() -> str:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "gherkin",
         "compile", "--help"],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_no_clean_help_drops_stale_phrasing():
    """`instead of clean-then-generate` 不再出现在 --no-clean 行。"""
    text = _compile_help_text()
    assert "clean-then-generate" not in text


def test_no_clean_help_describes_actual_cleanup_semantics():
    """help 按实际清理语义描述：默认 clean 只清理工具自有顶层产物，
    --no-clean 是跳过该清理、保留既有产物。"""
    text = _compile_help_text()
    assert "--no-clean" in text
    # 实际语义关键词（clean 只碰工具自有产物；--no-clean 保留既有产物）
    assert "tool-owned" in text or "tool owned" in text
    assert "keep existing generated artifacts" in text


def test_compile_flag_still_parses_and_defaults_clean():
    """零行为变化：--no-clean 仍是可选开关，默认 clean=True 语义不变。"""
    from godot_qa_toolkit.cli import build_parser

    args = build_parser().parse_args(
        ["gherkin", "compile", "some.feature", "--project-root", "."])
    assert args.no_clean is False  # 默认 clean
    args2 = build_parser().parse_args(
        ["gherkin", "compile", "some.feature", "--project-root", ".",
         "--no-clean"])
    assert args2.no_clean is True
