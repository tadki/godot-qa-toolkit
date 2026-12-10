"""SEE-1728 LOW-1 + D-3（§SPEC-007）——投影前置拒绝原因可见、文案如实。

`measure risk` 报告 unknown.reasons[] 带车道层具名原因（detail 键，无具名
原因零键增量）；coverage_caliber.invalid_semantics 与 records 实际字样
一致（不再写 records 里不存在的 union_invalid）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

class TestSpec007ProjectionReasonVisible:
    def test_unknown_entry_carries_named_reason(self):
        score = {"ok": False,
                 "summary": {"run_error": True,
                             "error": "projection_failed: attribution "
                                      "map schema 'x' != 'y'"}}
        from godot_qa_toolkit.risk.shadow import _unknown_entry

        entry = _unknown_entry("res://src/f.gd", "run_error", 3, score)
        assert entry == {"file": "res://src/f.gd", "reason": "run_error",
                         "count": 3,
                         "detail": "projection_failed: attribution map "
                                   "schema 'x' != 'y'"}

    def test_unknown_entry_zero_key_increment_without_error(self):
        from godot_qa_toolkit.risk.shadow import _unknown_entry

        entry = _unknown_entry("res://src/f.gd", "run_error", 3,
                               {"ok": False, "summary": {"run_error": True}})
        assert entry == {"file": "res://src/f.gd", "reason": "run_error",
                         "count": 3}

    def test_invalid_semantics_matches_records_wording(self):
        from godot_qa_toolkit.risk.shadow import _coverage_caliber_block

        text = _coverage_caliber_block()["invalid_semantics"]
        assert "union_invalid in records" not in text, (
            "records 里没有 union_invalid 字样——文案必须与实际一致")
        assert "score_status" in text and "unknown.reasons" in text


