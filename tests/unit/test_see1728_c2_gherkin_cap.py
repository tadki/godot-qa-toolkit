"""SEE-1728 CR-L2（§SPEC-006）——gherkin 失败明细拼接后整体有界。

`_failure_details` 的断言消息 + 引擎片段拼接不超过契约 400 字，断言消息
在前、引擎片段在后；短消息路径语义不变。
"""


from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


class TestSpec006GherkinDetailBounded:
    def test_long_message_plus_engine_capped_400(self):
        from godot_qa_toolkit.gherkin.run import _failure_details

        msg = "assert failed: " + "x" * 300
        out = (f"* test_long\n    [Failed]: {msg}\n"
               "    Unexpected Errors:\n      [1] <engine noise padded>"
               + "y" * 400)
        stderr = ("ERROR: boom\n[0] test_long "
                  "(res://tests/gen/step_impl.gd:7)\n"
                  + "z" * 400)
        det = _failure_details(out, stderr)
        d = det["test_long"]
        assert len(d) <= 400, f"拼接后整体必须 ≤400，实得 {len(d)}"  # pin: implementation-behavior: gherkin 披露截断后文本长度不超过 400 字
        assert d.startswith(msg[:20]), "断言消息在前"
        assert "engine:" in d


# -------------------------------------- §SPEC-007 LOW-1 + D-3 / 008 D 文案


