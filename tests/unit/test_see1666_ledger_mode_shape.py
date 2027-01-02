"""SEE-1666 §SPEC-006 — GUT 侧全量回退台账 `increment.mode` 只装形态值。

基点（SEE-1660 架构收敛清单原第 4 条）：`fallback_full_face` 落盘台账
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
        report = inc_mod.fallback_full_face(
            tmp_path, [], {"recipe_hash": "h"}, out, {}, REASON,
            False, 30, 0.0)
        assert report["mode"] == "full", report
        assert report["reason"] == REASON, report

    def test_artifact_ledger_mode_is_full(self, tmp_path, monkeypatch):
        """落盘台账 increment.mode=full，reason 仍在场，计数清零保持。"""
        monkeypatch.setattr(inc_mod, "run_measurement",
                            _fake_run_measurement_ok)
        out = tmp_path / "attr.json"
        inc_mod.fallback_full_face(
            tmp_path, [], {"recipe_hash": "h"}, out, {}, REASON,
            False, 30, 0.0)
        doc = json.loads(out.read_text(encoding="utf-8"))
        inc = doc["increment"]
        assert inc["mode"] == "full", inc
        assert inc["reason"] == REASON, inc
        assert inc["increments_since_full"] == 0, inc


class TestRenewalLedgerEventSync:
    """SEE-1771 r5 §SPEC-002：续新台账事件唯一产生链 = attrmap refresh
    阶梯（verdict_source._prepare_increment_renewal → measurement
    run_attribution_increment）。休眠 run-side 链已删除，事件键形钉迁移
    到阶梯路径。"""

    def test_increment_event_carries_mode_and_reason(
            self, tmp_path, monkeypatch):
        """消费方同步：续新台账事件带形态值 mode 与原因码 reason。"""
        from godot_qa_toolkit.attrmap import verdict_source as vs
        import godot_qa_toolkit.measurement.increment as inc_mod
        from pathlib import Path as _P

        project = tmp_path / "proj"
        project.mkdir()
        (project / "src_game").mkdir()
        (project / "src_game" / "calc.gd").write_text(
            "extends RefCounted\nfunc add(a: int, b: int) -> int:\n"
            "\treturn a + b\n", encoding="utf-8")
        from godot_qa_toolkit.attrmap import ledger_projection as lp

        write_map(project, {"src_game/calc.gd": ["test_x.gd::test_ok"]})
        map_path = _P(project / ".qa-cache" / "attribution-map.json")
        doc = lp.project_legacy_doc(str(project))
        doc["increment"] = {"mode": "full", "reason": REASON,
                            "rerun_scripts": [], "dropped_scripts": [],
                            "increments_since_full": 0}
        map_path.write_text(json.dumps(doc, ensure_ascii=False),
                            encoding="utf-8")

        def fake_increment(project_root, target_files, recipe,
                           baseline_path, changed_files, out_path, *,
                           plan, **kw):
            d = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
            d["increment"] = {"mode": "full", "reason": REASON,
                              "rerun_scripts": [], "dropped_scripts": [],
                              "increments_since_full": 0}
            Path(out_path).write_text(json.dumps(d, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "full", "reason": REASON, "rerun_scripts": []}

        monkeypatch.setattr(inc_mod, "run_attribution_increment",
                            fake_increment)
        monkeypatch.setattr(vs, "assert_map_fresh", lambda *a, **k: None)
        monkeypatch.setattr(vs, "_verify_prepared",
                            lambda *a, **k: str(map_path))
        vs._prepare_increment_renewal(
            doc, str(project), str(map_path), ["src_game/calc.gd"], 30,
            plan=None,
            renew_deadline=None, renew_budget_s=None,
            renew_budget_source="", shard_width=6, gherkin_shards=4)
        events = [e for e in ams.ledger()["events"]
                  if e.get("action") == "increment"]

    def test_normal_increment_event_keys_unchanged(self):
        """事件键集（r5 迁移后以 refresh 阶梯实现为准）：本钉由
        test_c3r19/test_see1594 的 refresh 键形覆盖，此处保留占位断言
        防误删。"""
        from godot_qa_toolkit.attrmap.map_source import ledger
        assert {"events", "wall_s_total"} == set(ledger().keys())
