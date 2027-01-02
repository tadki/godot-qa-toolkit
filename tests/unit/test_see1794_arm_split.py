"""SEE-1806 §SPEC-002：臂子键隔离失效面。

改 Gherkin harness / ops_version / 单条 .feature 只让 Gherkin 记录过期；
改 .gutconfig.json 执行结构与 GUT 插件只让 GUT 记录过期；未过期记录的
key 与指针逐一不变；一轮补跑即 fresh 且不触发全量；组合情形下其它
Gherkin 记录 key/指针不变。零真 Godot（公开名桩）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.measurement import toolchain
from tests.unit.attribution_fixtures import install_recipe
from tests.unit.test_see1794_ledger_projection import _doc

_GUT_METHOD = "res://tests/unit/test_a.gd::test_a"
_GUT_SCRIPT = "res://tests/unit/test_a.gd"
_GH_DEMO = "gherkin://feature/demo::s0"
_GH_OTHER = "gherkin://feature/other::s0"
_GUT_IDS = {_GUT_METHOD, _GUT_SCRIPT}
_GH_IDS = {_GH_DEMO, _GH_OTHER}


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    unit = proj / "tests" / "unit"
    unit.mkdir(parents=True, exist_ok=True)
    (unit / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    other = proj / "addons" / "gqt_gherkin" / "features" / "other.feature"
    other.write_text(
        "Feature: O\n  Scenario: o\n    Then hp is 1\n"
        "    # types: hp:int\n", encoding="utf-8")
    gut = proj / "addons" / "gut"
    gut.mkdir(parents=True, exist_ok=True)
    (gut / "plugin.cfg").write_text(
        '[plugin]\nname="GUT"\nversion="9.6.0"\n', encoding="utf-8")
    (gut / "core.gd").write_text("# gut core stub\n", encoding="utf-8")
    return proj


def _build(proj: Path) -> None:
    doc = _doc(proj, gut_idents=[_GUT_METHOD], script_idents=[_GUT_SCRIPT],
               gh_idents=[_GH_DEMO, _GH_OTHER])
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))


def _snapshot(proj: Path) -> "tuple[dict, dict]":
    heads = ls.read_heads(str(proj))
    pointers = {
        "method": dict(heads.get("method_heads") or {}),
        "script": dict(heads.get("script_heads") or {}),
    }
    keys = {r["identity"]: r["key"]
            for r in ls.current_records(str(proj))}
    return pointers, keys


def _stale_ids(state: dict) -> set:
    return {str(s.get("identity"))
            for s in state.get("stale_records") or () if s.get("identity")}


def _stub_increment(project_root, targets, recipe, baseline_path,
                    changed_files, out_path, *, plan=None, **kw):
    base = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
    base["increment"] = {
        "mode": "incremental", "reason": None,
        "changed_files": {}, "rerun_scripts": sorted(plan.inputs.gut_rerun),
        "dropped_scripts": sorted(plan.inputs.gut_dropped),
        "rerun_sources": {}, "gherkin_rerun_features": sorted(
            plan.inputs.feature_rerun),
        "gherkin_dropped_features": sorted(plan.inputs.feature_dropped),
        "increments_since_full": 1, "event_counts_stale": True,
        "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
        "rerun_executions": []}
    Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                              encoding="utf-8")
    return {"mode": "incremental"}


def _refresh_incremental(proj: Path, monkeypatch) -> dict:
    from godot_qa_toolkit.attrmap import map_generate
    from godot_qa_toolkit.measurement import increment as incr_mod

    def _no_full(*args, **kwargs):
        raise AssertionError("一轮补跑不得触发全量测量")

    monkeypatch.setattr(map_generate, "measure_map_doc", _no_full)
    monkeypatch.setattr(incr_mod, "run_attribution_increment",
                        _stub_increment)
    from godot_qa_toolkit.attrmap import ledger_renew
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True and out.get("already_fresh") is False
    return out


class TestSpec002ArmSplit:

    @pytest.mark.parametrize("drift", ["harness", "ops_version", "feature"])
    def test_gherkin_side_change_expires_only_gherkin(
            self, tmp_path, monkeypatch, drift):
        proj = _proj(tmp_path)
        _build(proj)
        ptr_before, key_before = _snapshot(proj)
        if drift == "harness":
            h = (proj / "addons" / "gqt_gherkin" / "harness.gd")
            h.write_text(h.read_text(encoding="utf-8") + "# harness v2\n",
                         encoding="utf-8")
            expect_field = "gherkin.wiring_sha256"
        elif drift == "ops_version":
            real = toolchain.gherkin_ops_version
            monkeypatch.setattr(toolchain, "gherkin_ops_version",
                                lambda: "ops-drifted/9")
            expect_field = "gherkin.ops_version"
            assert real() != "ops-drifted/9"
        else:
            feat = (proj / "addons" / "gqt_gherkin" / "features"
                    / "demo.feature")
            feat.write_text(feat.read_text(encoding="utf-8") + "# edit\n",
                            encoding="utf-8")
            expect_field = None
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        want_stale = _GH_IDS if drift != "feature" else {_GH_DEMO}
        assert _stale_ids(state) == want_stale
        if expect_field is not None:
            assert expect_field in {
                m.get("field") for m in state["mismatches"]}
        # 未过期记录的 key 与指针逐一不变
        ptr_mid, key_mid = _snapshot(proj)
        for ident in _GUT_IDS:
            assert key_mid[ident] == key_before[ident]
        if drift == "feature":
            assert key_mid[_GH_OTHER] == key_before[_GH_OTHER]
            assert ptr_mid["method"][_GH_OTHER] == \
                ptr_before["method"][_GH_OTHER]
        for table in ("method", "script"):
            for ident, ptr in ptr_before[table].items():
                if ident.startswith("gherkin://"):
                    continue
                assert ptr_mid[table][ident] == ptr
        _refresh_incremental(proj, monkeypatch)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        ptr_after, key_after = _snapshot(proj)
        for ident in _GUT_IDS:
            assert key_after[ident] == key_before[ident]
        if drift == "feature":
            assert key_after[_GH_OTHER] == key_before[_GH_OTHER]
            assert ptr_after["method"][_GH_OTHER] == \
                ptr_before["method"][_GH_OTHER]
        for table in ("method", "script"):
            for ident, ptr in ptr_before[table].items():
                if ident.startswith("gherkin://"):
                    continue
                assert ptr_after[table][ident] == ptr

    @pytest.mark.parametrize("drift", ["gutconfig", "gut_plugin"])
    def test_gut_side_change_expires_only_gut(self, tmp_path, monkeypatch,
                                              drift):
        proj = _proj(tmp_path)
        _build(proj)
        ptr_before, key_before = _snapshot(proj)
        if drift == "gutconfig":
            cfg = json.loads((proj / ".gutconfig.json").read_text(
                encoding="utf-8"))
            cfg["include_subdirs"] = False
            (proj / ".gutconfig.json").write_text(
                json.dumps(cfg), encoding="utf-8")
            expect_field = "gut_full.gutconfig.include_subdirs"
        else:
            core = proj / "addons" / "gut" / "core.gd"
            core.write_text(core.read_text(encoding="utf-8") + "# v2\n",
                            encoding="utf-8")
            expect_field = "gut_full.gut_plugin.sha256"
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert _stale_ids(state) == _GUT_IDS
        assert expect_field in {
            m.get("field") for m in state["mismatches"]}
        ptr_mid, key_mid = _snapshot(proj)
        for ident in _GH_IDS:
            assert key_mid[ident] == key_before[ident]
        for table in ("method", "script"):
            for ident, ptr in ptr_before[table].items():
                if ident.startswith("gherkin://"):
                    assert ptr_mid[table][ident] == ptr
        _refresh_incremental(proj, monkeypatch)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        ptr_after, key_after = _snapshot(proj)
        for ident in _GH_IDS:
            assert key_after[ident] == key_before[ident]
        for table in ("method", "script"):
            for ident, ptr in ptr_before[table].items():
                if ident.startswith("gherkin://"):
                    assert ptr_after[table][ident] == ptr

    def test_combo_gut_subkey_and_single_feature(self, tmp_path,
                                                monkeypatch):
        proj = _proj(tmp_path)
        _build(proj)
        ptr_before, key_before = _snapshot(proj)
        cfg = json.loads((proj / ".gutconfig.json").read_text(
            encoding="utf-8"))
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(
            json.dumps(cfg), encoding="utf-8")
        demo = (proj / "addons" / "gqt_gherkin" / "features"
                / "demo.feature")
        demo.write_text(demo.read_text(encoding="utf-8") + "# edit\n",
                        encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert _stale_ids(state) == _GUT_IDS | {_GH_DEMO}
        ptr_mid, key_mid = _snapshot(proj)
        assert key_mid[_GH_OTHER] == key_before[_GH_OTHER]
        assert ptr_mid["method"][_GH_OTHER] == \
            ptr_before["method"][_GH_OTHER]
        _refresh_incremental(proj, monkeypatch)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        ptr_after, key_after = _snapshot(proj)
        assert key_after[_GH_OTHER] == key_before[_GH_OTHER]
        assert ptr_after["method"][_GH_OTHER] == \
            ptr_before["method"][_GH_OTHER]
