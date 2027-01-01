"""SEE-1623 M10 — 空测试面哨兵 + 映射 universe 缺目标行为钉。

根因（SEE-1622 Refacty F3/F5，组8 定向复核翻转确认）：
- 零测试面（tests 目录存在但 0 测试）→ gut_full 臂自报 state=valid
  且无具名原因（唯一线索 attribution_usable=false）；
- 预存映射 universe 不含目标 → coverage 硬失败且先白跑一次 gut_full
  臂（unknown_changed_paths 必失败），错误前缀双写；无映射直跑同目标
  却成功。

行为契约：空测试面 → 臂具名 invalid（empty_test_face）；universe 缺
目标 → 零 GUT 具名失败（target_not_in_map_universe，指向重建路径）；
错误信封单前缀（F4）。
"""


from __future__ import annotations

import json
import subprocess as sp
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from tests.support import s63_lazy_baseline as s63
from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
from godot_qa_toolkit.mutation.truth_select import resolve_selection


class TestTargetNotInMapUniverse:
    def test_unbound_target_named_before_any_arms(self, tmp_path,
                                                  monkeypatch):
        """预存账本 target_files 不含目标 → 具名 MutationSelectionError 且
        零测量臂（不白跑）；重建指引随 detail 出信封。B08-1 等价适配：
        账本供面（target_files 仅注册 a.gd——与旧 doc target_files 语义
        同构；fx 的 universe=生产全集不适配「部分绑定」场景，故手动
        put_records/merge_heads，不做 fresh 断言——gate 在 fresh 评估前
        触发，M/T 差集不参与判定）。"""
        from godot_qa_toolkit.attrmap import ledger_store as ls
        from godot_qa_toolkit.digest import sha256_file

        root = tmp_path / "proj"
        root.mkdir()
        (root / "src").mkdir()
        (root / "src" / "a.gd").write_text("extends RefCounted\n")
        (root / "src" / "other.gd").write_text("extends RefCounted\n")
        root_s = str(root)
        ls.put_records(root_s, [], meta_updates={
            "arms_state": {"gut_full": {"state": "valid",
                                        "invalid_reason": None,
                                        "bundles": 1, "pairs": 0,
                                        "probes_fired": 12,
                                        "vacuous": False}},
            "file_sha256": {"src/a.gd": sha256_file(root / "src/a.gd")},
            "tests_face": {}, "feature_sha256": {}})
        ls.merge_heads(root_s, {"target_files": ["src/a.gd"],
                                "instrumentable_lines": {"src/a.gd": [2, 3]},
                                "file_identities": {}})
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        from godot_qa_toolkit.mutation import truth_select as ts
        del ts
        ams._fresh_recipe_hash.cache_clear()

        def _boom(*a, **k):
            raise AssertionError("measurement arm must not run for an "
                                 "unbound target")

        monkeypatch.setattr(
            "godot_qa_toolkit.measurement.orchestrator.run_measurement",
            _boom)
        with pytest.raises(MutationSelectionError) as ei:
            resolve_selection(str(root), str(root / "src" / "other.gd"))
        assert ei.value.reason == "target_not_in_map_universe"
        assert "does not bind" in str(ei.value)
        assert "map-update" in str(ei.value)


class TestSinglePrefixEnvelope:
    def test_stale_error_detail_not_double_prefixed(self, tmp_path,
                                                    monkeypatch):
        """stale 错误信封单前缀（F4：reason 不因 str(e) 再拼一次）。"""
        from godot_qa_toolkit.coverage import mapping as cm

        err = cm.CoverageMappingError("some_reason", "detail bits")
        assert str(err) == "some_reason: detail bits"
        assert err.reason == "some_reason"
