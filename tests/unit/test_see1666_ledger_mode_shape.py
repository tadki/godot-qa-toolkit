"""SEE-1666 §SPEC-006 — GUT 侧全量回退台账 `increment.mode` 只装形态值。

基点（SEE-1660 架构收敛清单原第 4 条）：`_fallback_full_face` 落盘台账
与增量管线返回值的 `mode` 装原因码（如 `new_prod_file_fallback`）——
`mode` 的契约是形态值（GUT 侧全量回退 = `full`，普通增量 =
`incremental`），原因码只能放 `reason`；消费方（续新台账事件
`amb._increment_apply` 的 `_record`）随契约同步，原因码披露
不得变少。臂级全量（feature 臂整臂重建，`_increment_ledger` D5 既有
写法）不在本 issue 范围，维持 `mode` 装臂级原因码。
"""

from __future__ import annotations
from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb

import json
from pathlib import Path

import godot_qa_toolkit.measurement.increment as inc_mod
from godot_qa_toolkit.mutation import truth_select
from tests.unit.attribution_fixtures import write_map

REASON = "new_prod_file_fallback"


def _fake_run_measurement_ok(root, targets, recipe, **kw):
    """成功全量重建替身：产物落 attribution_out，主测臂健康（report
    无 gut_full invalid 项）。"""
    Path(kw["attribution_out"]).write_text(json.dumps({
        "schema_version": "test-attribution/7",
        "target_files": list(targets),
        "arms": {"gut_full": {"test_to_files": {}, "script_to_files": {}}},
        "arms_state": {"gut_full": {"state": "valid"}},
        "test_verdicts": {},
    }, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "arms": []}


class TestFallbackFullFaceLedgerMode:
    def test_return_mode_is_shape_value(self, tmp_path, monkeypatch):
        """返回值 mode=形态值 full，原因码移到 reason（披露不变少）。"""
        monkeypatch.setattr(inc_mod, "run_measurement",
                            _fake_run_measurement_ok)
        out = tmp_path / "attr.json"
        report = inc_mod._fallback_full_face(
            tmp_path, [], {"recipe_hash": "h"}, out, {}, REASON,
            False, 30, 0.0)
        assert report["mode"] == "full", report
        assert report["reason"] == REASON, report

    def test_artifact_ledger_mode_is_full(self, tmp_path, monkeypatch):
        """落盘台账 increment.mode=full，reason 仍在场，计数清零保持。"""
        monkeypatch.setattr(inc_mod, "run_measurement",
                            _fake_run_measurement_ok)
        out = tmp_path / "attr.json"
        inc_mod._fallback_full_face(
            tmp_path, [], {"recipe_hash": "h"}, out, {}, REASON,
            False, 30, 0.0)
        doc = json.loads(out.read_text(encoding="utf-8"))
        inc = doc["increment"]
        assert inc["mode"] == "full", inc
        assert inc["reason"] == REASON, inc
        assert inc["increments_since_full"] == 0, inc


class TestRenewalLedgerEventSync:
    def test_increment_event_carries_mode_and_reason(
            self, tmp_path, monkeypatch):
        """消费方同步：续新台账事件带形态值 mode 与原因码 reason——
        原因码披露不得因 mode 改装形态值而消失。"""
        project = tmp_path / "proj"
        project.mkdir()
        (project / "src_game").mkdir()
        (project / "src_game" / "calc.gd").write_text(
            "extends RefCounted\nfunc add(a: int, b: int) -> int:\n"
            "\treturn a + b\n", encoding="utf-8")
        (project / "tests").mkdir()
        (project / "tests" / "test_x.gd").write_text(
            "extends RefCounted\n\nfunc test_ok() -> void:\n\tpass\n",
            encoding="utf-8")
        map_path = Path(write_map(project, {"src_game/calc.gd":
                                            ["test_x.gd::test_ok"]}))

        def fake_increment(project_root, target_files, recipe,
                           baseline_path, changed_files, out_path, **kw):
            doc = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
            doc["increment"] = {"mode": "full", "reason": REASON,
                                "rerun_scripts": [],
                                "dropped_scripts": [],
                                "increments_since_full": 0}
            Path(out_path).write_text(json.dumps(doc, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "full", "reason": REASON, "rerun_scripts": []}

        monkeypatch.setattr(inc_mod, "run_attribution_increment",
                            fake_increment)
        amb._increment_apply(str(project), str(map_path),
                                      ["src_game/calc.gd"], 30, 0.0)
        events = [e for e in ams.ledger()["events"]
                  if e.get("action") == "increment"]
        assert events, ams.ledger()["events"]
        event = events[-1]
        assert event["mode"] == "full", event
        assert event["reason"] == REASON, event

    def test_normal_increment_event_keys_unchanged(self, tmp_path,
                                                   monkeypatch):
        """默认路径（普通增量）续新台账事件与基点逐键一致——`reason`
        只在确有原因码时在场，普通增量不得多出 `reason: null` 键
        （Atlas 复核 R1：「除列出的缺陷行为外默认行为不变」）。"""
        from godot_qa_toolkit.measurement import recipe as recipe_mod

        project = tmp_path / "proj"
        project.mkdir()
        (project / "src_game").mkdir()
        (project / "src_game" / "calc.gd").write_text(
            "extends RefCounted\nfunc add(a: int, b: int) -> int:\n"
            "\treturn a + b\n", encoding="utf-8")
        (project / "tests").mkdir()
        (project / "tests" / "test_x.gd").write_text(
            "extends RefCounted\n\nfunc test_ok() -> void:\n\tpass\n",
            encoding="utf-8")
        map_path = Path(write_map(project, {"src_game/calc.gd":
                                            ["test_x.gd::test_ok"]}))

        monkeypatch.setattr(recipe_mod, "build_recipe", lambda p: ({}, None))
        monkeypatch.setattr(ams, "load_map",
                                                                                     lambda p: {"target_files": ["a.gd"]})
        monkeypatch.setattr(ams, "validate_refresh",
                                                                                       lambda a, b: None)
        monkeypatch.setattr(ams, "_ensure_map_dir_self_ignored",
                                                                                         lambda p: None)

        def fake_increment(project_root, target_files, recipe,
                           baseline_path, changed_files, out_path, **kw):
            # 真实 `_increment_emit` 返回形态（无 reason 键）
            Path(out_path).write_text("{}", encoding="utf-8")
            return {"mode": "incremental", "artifact": str(out_path),
                    "changed": {}, "rerun_scripts": [], "dropped": [],
                    "rerun_sources": {}, "merged_stats": {},
                    "event_counts_stale": True, "wall_s": 0.0,
                    "arm_exec_s": 0.0}

        monkeypatch.setattr(inc_mod, "run_attribution_increment",
                            fake_increment)
        import godot_qa_toolkit.attrmap.map_build as _amb
        monkeypatch.setattr(_amb.os, "replace", lambda a, b: None)
        ams.reset_ledger()
        amb._increment_apply(str(project), str(map_path),
                                      ["x.gd"], 180, 0.0)
        event = ams.ledger()["events"][-1]
        assert set(event) == {"action", "changed", "map", "mode",
                              "rerun_scripts", "wall_s", "ok"}, sorted(event)
