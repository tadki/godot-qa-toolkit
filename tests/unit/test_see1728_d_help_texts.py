"""SEE-1728 D-1/D-2（§SPEC-008）——两处帮助文案如实。

`gqt gut run --help` 不再带 issue 内部编号 §SPEC-027、透传句不分通道；
`measure risk --core-tests` 的帮助写明只进 coverage_diagnostic 诊断块。
"""

from __future__ import annotations

import sys
from pathlib import Path

from godot_qa_toolkit import cli_preflight
import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

class TestSpec008HelpTexts:
    def _help(self, argv, monkeypatch, capsys):
        from godot_qa_toolkit import cli

        monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub", True, ""))
        with pytest.raises(SystemExit) as ei:
            cli.main(argv)
        assert ei.value.code in (0, 2)
        # argparse 按终端宽折行——短语级断言先做空白归一
        return " ".join(capsys.readouterr().out.split())

    def test_gut_run_help_no_issue_number_no_channel_split(
            self, monkeypatch, capsys):
        out = self._help(["gut", "--help"], monkeypatch, capsys)
        assert "§SPEC-027" not in out
        assert "passed through verbatim" in out
        assert "cold" not in out.lower() or "every channel" in out

    def test_measure_risk_core_tests_help_is_honest(
            self, monkeypatch, capsys):
        out = self._help(["measure", "risk", "--help"], monkeypatch, capsys)
        assert "GUT dir for the core recipe" not in out
        assert "coverage_diagnostic" in out
