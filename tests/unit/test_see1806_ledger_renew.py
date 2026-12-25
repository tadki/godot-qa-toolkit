"""SEE-1806 §SPEC-005：账本路径单轮续新（批 4 收口）。

单轮顺序与引擎次数、未重跑记录逐字节不变、部分重跑失败指针与臂状态
不动（具名失败带属性）、增量基线取自投影、records 一次装载计数、
`_evaluate_fresh` 透传计划、装填前校验不作第二套判据、执行器选择（裁定
D：阈值/全臂过期）。零真 Godot（公开名桩）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_renew
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_status
from godot_qa_toolkit.attrmap.map_fresh import assert_map_fresh
from godot_qa_toolkit.map_errors import BaselineSourceError, MapContractError
from tests.unit.test_see1794_env_subkeys import _proj
from tests.unit.test_see1794_ledger_projection import _doc

IDA = "res://tests/unit/test_a.gd::test_a"
IDB = "res://tests/unit/test_b.gd::test_b"
GH = "gherkin://feature/demo::s0"


def _two_gut(proj: Path, *, with_gherkin: bool = False) -> None:
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
        encoding="utf-8")
    kw = {"gut_idents": [IDA, IDB]}
    if with_gherkin:
        kw["gh_idents"] = [GH]
    doc = _doc(proj, **kw)
    arms = {"gut_full"} | ({"gherkin"} if with_gherkin else set())
    li.ingest_writeback(str(proj), None, doc, frozenset(arms))


def _obj_bytes(proj: Path, key: str) -> bytes:
    return (ls.objects_dir(str(proj)) / f"{key}.json").read_bytes()


def _stub_increment(calls: dict, *, mutate=None):
    def _stub(project_root, targets, recipe, baseline_path, changed_files,
              out_path, *, plan=None, **kw):
        calls["incr"] = calls.get("incr", 0) + 1
        calls["incr_kw"] = dict(kw)
        calls["out_path"] = str(out_path)
        base = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        calls["baseline"] = copy.deepcopy(base)
        if mutate is not None:
            mutate(base, plan)
        if "increment" not in base:
            base["increment"] = {
                "mode": "incremental", "reason": None, "changed_files": {},
                "rerun_scripts": sorted(plan.inputs.gut_rerun),
                "dropped_scripts": sorted(plan.inputs.gut_dropped),
                "rerun_sources": {},
                "gherkin_rerun_features": sorted(
                    plan.inputs.feature_rerun),
                "gherkin_dropped_features": sorted(
                    plan.inputs.feature_dropped),
                "increments_since_full": 1, "event_counts_stale": True,
                "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
                "rerun_executions": []}
        Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                                  encoding="utf-8")
        return {"mode": "incremental"}
    return _stub


def _stub_full(calls: dict, *, build_doc=None):
    def _stub(root, targets, recipe, *, attribution_out,
              timeout_s=None, **kw):
        calls["measure"] = calls.get("measure", 0) + 1
        if build_doc is None:
            doc = lp.project_legacy_doc(str(root))
        else:
            doc = build_doc(root)
        Path(attribution_out).write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return {"mode": "full"}
    return _stub


class TestLedgerRenewRound:

    def test_single_round_counts_baseline_from_projection(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        expected_baseline = lp.project_legacy_doc(str(proj))
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert "ledger_fallback" not in out
        assert calls.get("incr") == 1 and calls.get("measure", 0) == 0
        assert out["executor"]["channel"] == "incremental"
        assert out["executor"]["full_arms"] == {}
        assert calls["baseline"] == expected_baseline, \
            "增量基线必须取自账本投影（含对齐自检字段）"
        cur_pristine = toolchain_face.fresh_recipe_hash(str(proj))
        cur_report = toolchain_face.current_report_recipe_hash(str(proj))
        assert calls["baseline"]["recipe_hash_pristine"] == cur_pristine
        assert calls["baseline"]["report_recipe_hash"] == cur_report
        assert calls["incr_kw"].get("current_env_hashes") is True
        map_file = (proj / ".qa-cache" / "attribution-map.json").resolve()
        assert Path(calls["out_path"]).resolve() != map_file, \
            "增量产物写私有路径，不直接覆盖兼容图"
        assert map_file.is_file()
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        st = map_status.status(str(proj), [])
        assert st["fresh"] is True and st["would_refresh"] is None
        assert st["reason"] is None

    def test_unrerun_record_bytes_unchanged(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        heads0 = ls.read_heads(str(proj))
        ptr_a = heads0["method_heads"][IDA]
        obj_a = _obj_bytes(proj, ptr_a)
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][IDA] == ptr_a
        assert _obj_bytes(proj, ptr_a) == obj_a
        assert heads1["method_heads"][IDB] != heads0["method_heads"][IDB]

    def test_partial_gherkin_failure_pointers_and_state_untouched(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _two_gut(proj, with_gherkin=True)
        lp.export_legacy_map(str(proj))
        map_file = proj / ".qa-cache" / "attribution-map.json"
        old_export = map_file.read_bytes()
        heads0 = ls.read_heads(str(proj))
        gh_ptr = heads0["method_heads"][GH]
        gh_obj = _obj_bytes(proj, gh_ptr)
        old_state = (heads0["meta"]["arms_state"]["gherkin"])
        (proj / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\nfunc test_a() -> void:\n\tpass\n# v2\n",
            encoding="utf-8")
        feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        feat.write_text(feat.read_text(encoding="utf-8") + "# edit\n",
                        encoding="utf-8")

        def _mutate(base, plan):
            base["arms"].pop("gherkin", None)
            base["arms_state"]["gherkin"] = {
                "state": "invalid", "invalid_reason": "feature arm failed"}
            base["test_verdicts"] = {
                k: v for k, v in base["test_verdicts"].items()
                if not str(k).startswith("gherkin://")}

        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls, mutate=_mutate))
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "refresh still stale after ledger renewal" in str(ei.value)
        assert any(m.get("identity") == GH
                   for m in (ei.value.mismatches or []))
        assert any(s.get("identity") == GH
                   for s in (ei.value.stale_records or []))
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][GH] == gh_ptr, \
            "部分重跑失败 Gherkin 指针不动"
        assert _obj_bytes(proj, gh_ptr) == gh_obj
        assert heads1["meta"]["arms_state"]["gherkin"] == old_state, \
            "部分重跑失败 Gherkin 臂状态沿用旧值"
        assert heads1["method_heads"][IDA] != heads0["method_heads"][IDA], \
            "有效跑完的 GUT 记录照写"
        assert map_file.read_bytes() == old_export
        state = ledger_gate.records_state(str(proj))
        assert {str(s["identity"]) for s in state["stale_records"]} == {GH}

    def test_generic_error_wrapped_keeps_mismatch_attrs(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")

        def _boom(*args, **kwargs):
            raise RuntimeError("engine exploded")

        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full({}))
        monkeypatch.setattr(incr_mod, "run_attribution_increment", _boom)
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "engine exploded" in str(ei.value)
        assert any(m.get("identity") == IDB
                   for m in (ei.value.mismatches or []))
        assert any(s.get("identity") == IDB
                   for s in (ei.value.stale_records or []))

    def test_records_single_load_under_status(self, tmp_path,
                                               monkeypatch):
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        n = len(ls.current_records(str(proj)))
        assert n >= 2
        calls = {"n": 0}
        real = ls.read_object

        def _counting(root, key):
            calls["n"] += 1
            return real(root, key)

        monkeypatch.setattr(ls, "read_object", _counting)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is True
        assert calls["n"] <= n + 2, calls

    def test_evaluate_fresh_passes_plan_through(self, tmp_path,
                                                monkeypatch):
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _two_gut(proj, with_gherkin=True)
        heads = ls.read_heads(str(proj))
        states = dict((heads.get("meta") or {}).get("arms_state") or {})
        states["gherkin"] = {"state": "invalid", "invalid_reason": "x"}
        ls.merge_heads(str(proj), {
            "meta": {"arms_state": states},
            "remove_methods": [i for i in heads["method_heads"]
                               if i.startswith("gherkin://")]})
        state = ledger_gate.records_state(str(proj))
        plan = ledger_gate.rerun_plan(str(proj), state=state)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert st["would_refresh"] == plan.would_refresh == "full"
        assert st["reason"] == plan.reason
        assert st["reason"] != "ledger_records_stale"

    def test_new_production_file_and_expired_record_no_legacy_content_block(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        (proj / "prod_new.gd").write_text(
            "extends Node\nfunc g() -> void:\n\tpass\n", encoding="utf-8")
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["production"]["include"].append(
            {"kind": "file", "value": "prod_new.gd"})
        (proj / ".gqt-scope.json").write_text(
            json.dumps(scope), encoding="utf-8")
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        captured: dict = {}

        def _mutate(base, plan):
            base["production_content_sha256"].pop("prod_new.gd", None)
            base["file_sha256"].pop("prod_new.gd", None)
            captured["doc"] = copy.deepcopy(base)

        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls, mutate=_mutate))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls.get("incr") == 1 and calls.get("measure", 0) == 0
        with pytest.raises(BaselineSourceError):
            assert_map_fresh(str(proj), captured["doc"], [])
        assert ledger_gate.records_state(str(proj))["fresh"] is True

    def test_executor_selection_threshold_full_channel(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        monkeypatch.setattr(ledger_renew, "FULL_ARM_ALL_EXPIRED_THRESHOLD",
                            2)
        proj = _proj(tmp_path)
        _two_gut(proj, with_gherkin=True)
        heads0 = ls.read_heads(str(proj))
        gh_ptr = heads0["method_heads"][GH]
        gh_obj = _obj_bytes(proj, gh_ptr)
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(json.dumps(cfg),
                                              encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert {str(s["identity"]) for s in state["stale_records"]} == {
            IDA, IDB}
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))

        def _no_incr(*args, **kwargs):
            raise AssertionError("全臂过期达阈值不得走增量腿")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert out["executor"]["channel"] == "full_measurement"
        assert "gut_full" in out["executor"]["full_arms"]
        assert calls.get("measure") == 1
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][GH] == gh_ptr, "另一臂指针不动"
        assert _obj_bytes(proj, gh_ptr) == gh_obj, "另一臂 key 不动"

    def test_executor_selection_below_threshold_incremental(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        monkeypatch.setattr(ledger_renew, "FULL_ARM_ALL_EXPIRED_THRESHOLD",
                            5)
        proj = _proj(tmp_path)
        _two_gut(proj)
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(json.dumps(cfg),
                                              encoding="utf-8")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert out["executor"]["channel"] == "incremental"
        assert out["executor"]["full_arms"] == {}
        assert calls.get("measure", 0) == 0 and calls.get("incr") == 1

    def test_executor_selection_full_channel_not_called_twice(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        monkeypatch.setattr(ledger_renew, "FULL_ARM_ALL_EXPIRED_THRESHOLD",
                            2)
        proj = _proj(tmp_path)
        _two_gut(proj)
        lp.export_legacy_map(str(proj))
        map_file = proj / ".qa-cache" / "attribution-map.json"
        old_export = map_file.read_bytes()
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(json.dumps(cfg),
                                              encoding="utf-8")
        calls: dict = {}

        def _bad_product(root):
            doc = lp.project_legacy_doc(str(root))
            state = dict(doc.get("arms_state") or {})
            gut = dict(state.get("gut_full") or {
                "state": "valid", "bundles": 1, "pairs": 2,
                "probes_fired": 6, "vacuous": False})
            gut["excluded_tests"] = ["tests/unit/test_a.gd",
                                     "tests/unit/test_b.gd"]
            state["gut_full"] = gut
            doc["arms_state"] = state
            return doc

        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls, build_doc=_bad_product))

        def _no_incr(*args, **kwargs):
            raise AssertionError("全通道失败后不得改走增量/全量兜底")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "refresh still stale after ledger renewal" in str(ei.value)
        assert any(m.get("identity") in (IDA, IDB)
                   for m in (ei.value.mismatches or []))
        assert calls.get("measure") == 1, "完整通道不得被二次调用"
        assert map_file.read_bytes() == old_export

    def test_status_plan_passthrough_for_missing_record(self, tmp_path,
                                                       monkeypatch):
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        new = proj / "tests" / "unit" / "test_new.gd"
        new.write_text("extends GutTest\n", encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        plan = ledger_gate.rerun_plan(str(proj), state=state)
        st = map_status.status(str(proj), [])
        want_wr = plan.would_refresh \
            if plan.would_refresh is not None else "increment"
        want_reason = plan.reason if plan.reason is not None \
            else "ledger_records_stale"
        assert st["would_refresh"] == want_wr
        assert st["reason"] == want_reason

    def test_retired_switch_fails_loud_as_domain_error(self, tmp_path,
                                                       monkeypatch):
        from godot_qa_toolkit.measurement import orchestrator
        from godot_qa_toolkit.measurement.errors import MeasurementError

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        monkeypatch.setenv("GQT_MEASUREMENT_ACCEPTANCE_DISABLED", "0")
        with pytest.raises(MeasurementError, match="retired"):
            orchestrator.gherkin_arm_disabled()
        with pytest.raises(MapContractError, match="retired"):
            map_status.status(str(proj), [])
