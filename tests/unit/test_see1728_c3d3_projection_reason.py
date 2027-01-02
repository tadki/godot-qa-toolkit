"""SEE-1728 LOW-1 + D-3（§SPEC-007）——投影前置拒绝原因可见、文案如实。

`measure risk` 报告 unknown.reasons[] 带车道层具名原因（detail 键，无具名
原因零键增量）；coverage_caliber.invalid_semantics 与 records 实际字样
一致（不再写 records 里不存在的 union_invalid）。
"""


from __future__ import annotations

import sys  # gazelle:include_dep //src/godot_qa_toolkit/mutation
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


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
        assert "union_invalid" not in text, (
            "records 里没有 union_invalid 字样——文案必须与实际一致"
            f"（不得出现任何 union_invalid 变体）：{text!r}")
        assert "arm invalid or missing" in text, (
            f"文案必须如实描述真实拒绝面（arm invalid）：{text!r}")
        assert "score_status" in text and "unknown.reasons" in text




class TestSpec007RealProjectionRejectPath:
    """R-5（复核返修）：具名原因必须从**真实投影拒绝路径**（地图 schema
    失配 → project_coverage_from_map 的 _projection_map_reject）走到报告
    消费面的 unknown.reasons[].detail，而不是手拼 score 喂给 _unknown_entry。"""

    GD_SOURCE = ("extends Node\n\n\nfunc foo() -> void:\n"
                 "\tpass\n")

    def test_real_projection_reject_reason_reaches_unknown_detail(
            self, tmp_path):
        import json as _json
        from godot_qa_toolkit.risk.map_measure import map_scan_measure
        from godot_qa_toolkit.risk.shadow import _measure_eligible_file

        from godot_qa_toolkit.measurement.attribution import (
            ATTRIBUTION_SCHEMA)

        root = tmp_path / "proj"
        (root / "tests" / "unit").mkdir(parents=True)
        (root / "tests" / "unit" / "test_a.gd").write_text("# t\n",
                                                            encoding="utf-8")
        # B07a 等价适配：账本臂状态无效（bundles=0 → arms_valid=False）命中
        # map_measure 的臂有效拒绝门（原 _projection_map_reject 的
        # 「arms invalid」门在账本口径下的等价形态）。
        from godot_qa_toolkit.attrmap import ledger_store as ls
        root_s = str(root)
        ls.put_records(root_s, [], meta_updates={
            "arms_state": {"gut_full": {"state": "invalid", "bundles": 0,
                                        "pairs": 0, "probes_fired": 0,
                                        "vacuous": False}},
            "file_sha256": {}, "tests_face": {}, "feature_sha256": {}})
        ls.merge_heads(root_s, {"target_files": [],
                                "instrumentable_lines": {},
                                "file_identities": {}})
        measure = map_scan_measure(root_s)
        score = measure("res://src/f.gd", self.GD_SOURCE,
                        "res://tests/unit/", lane="score")
        assert score["ok"] is False
        assert score["summary"]["error"] == (
            "projection_failed: attribution map arms invalid")
        outcome = _measure_eligible_file(
            "res://src/f.gd", self.GD_SOURCE, measure,
            "res://tests/unit/", None)
        assert outcome["unknown"]["detail"] == score["summary"]["error"] == (
            "projection_failed: attribution map arms invalid"), (
            "车道层的具名拒绝原因必须原样到达报告消费面")
