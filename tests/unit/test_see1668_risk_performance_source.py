"""SEE-1668 §SPEC-012（账本 D-001，Owner 裁定方案 A）：
`--performance-file` 的来源说法对齐代码。

被消费的 `complexity` / `coverage` / `gherkin_cost` 三类键只有
`measure risk` 报告写出，help 与产品提示却写「上一份 `measure run` 报告」。
按裁定只改文案并指向 `measure risk` 报告；`measure run` 的输出契约不动。

判据：`gqt measure risk --help` 与 risk/shadow.py 的提示不再把来源写成
`measure run` 报告（--performance-file 相关行）；`pytest -k "risk"` 全过。

自包含：CLI help 行为断言 + 校验拒绝消息契约断言（零真机依赖）。
"""

import os  # gazelle:include_dep //:cli_subproc_py_info
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent.parent

from godot_qa_toolkit.risk.shadow import PerformanceInputError


def _risk_help_text() -> str:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure", "risk",
         "--help"],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


class TestHelpTextSourceSaysRiskReport:
    def test_performance_file_help_points_at_risk_report(self):
        """--performance-file help 行不再写 measure run 报告。"""
        text = _risk_help_text()
        assert "measure run" not in text
        # 新文案指向 measure risk 报告
        assert "measure risk" in text

    def test_help_still_lists_consumed_keys(self):
        """被消费的三类键说明保留（文案改源不改消费面描述）。"""
        text = _risk_help_text()
        assert "complexity" in text
        assert "gherkin_cost" in text


class TestValidationMessagesSayRiskReport:
    def test_non_object_rejection_names_risk_report(self):
        """合法 JSON 非对象输入的具名拒绝：来源说法指向 measure risk 报告。"""
        with assert_rejection_message("measure risk"):
            _validate(["not", "an", "object"])

    def test_complexity_type_rejection_names_risk_report(self):
        """complexity 形态不符的具名拒绝：来源说法指向 measure risk 报告。"""
        with assert_rejection_message("measure risk"):
            _validate({"complexity": [1, 2, 3]})

    def test_coverage_type_rejection_names_risk_report(self):
        """coverage 形态不符的具名拒绝：来源说法指向 measure risk 报告。"""
        with assert_rejection_message("measure risk"):
            _validate({"coverage": {"rows": True}})


def _validate(perf_in):
    from godot_qa_toolkit.risk.shadow import validate_performance_input

    validate_performance_input(perf_in)


def assert_rejection_message(fragment: str):
    """捕获 PerformanceInputError 并断言消息含 fragment 的上下文管理器。"""
    import contextlib
    import re as _re

    @contextlib.contextmanager
    def _cm():
        import pytest

        with pytest.raises(PerformanceInputError) as exc:
            yield
        msg = str(exc.value)
        assert fragment in msg, msg
        assert not _re.search(r"measure run", msg), msg

    return _cm()
