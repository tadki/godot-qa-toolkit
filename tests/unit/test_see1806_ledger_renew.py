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
from godot_qa_toolkit.attrmap import ledger_key as lk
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
        assert calls.get("measure") == 1, \
            "T added 补测一次 + 记录过期增量腿一次（测量不再全量）"
        assert calls.get("incr") == 1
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

    # ─────────── 批 4 窄修：完整通道有效性闸 / 证据写回 / 停用 Gherkin ───────

    def _expire_gut(self, proj: Path) -> None:
        cfg = json.loads((proj / ".gutconfig.json").read_text())
        cfg["prefix"] = "check_"
        (proj / ".gutconfig.json").write_text(json.dumps(cfg),
                                              encoding="utf-8")

    def test_full_channel_invalid_gut_arm_blocks_writeback(
            self, tmp_path, monkeypatch):
        """问题 1①：完整通道产物 GUT 臂 invalid（行表/判定空、excluded
        空）→ 不写回，GUT 指针/key/对象字节不变、具名失败列出身份、
        完整通道 1 次、旧导出不变。"""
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
        heads0 = ls.read_heads(str(proj))
        ptrs0 = dict(heads0["method_heads"])
        objs0 = {i: _obj_bytes(proj, ptrs0[i]) for i in (IDA, IDB)}
        self._expire_gut(proj)

        def _invalid_product(root):
            doc = _doc(Path(root), gut_idents=[])
            doc["arms_state"]["gut_full"] = {
                "state": "invalid",
                "invalid_reason": "gut arm failed: V2 red"}
            return doc

        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls, build_doc=_invalid_product))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError("不得走增量")))
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        msg = str(ei.value)
        assert "arm=gut_full" in msg and "state='invalid'" in msg
        assert "gut arm failed: V2 red" in msg
        assert IDA in msg and IDB in msg
        assert {str(s["identity"])
                for s in (ei.value.stale_records or [])} == {IDA, IDB}
        assert calls.get("measure") == 1
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"] == ptrs0
        for ident in (IDA, IDB):
            assert ls.read_object(str(proj), ptrs0[ident])["key"] == \
                ptrs0[ident]
            assert _obj_bytes(proj, ptrs0[ident]) == objs0[ident]
        assert map_file.read_bytes() == old_export

    def test_full_channel_unproven_identity_keeps_old_pointer(
            self, tmp_path, monkeypatch):
        """问题 1②：产物 valid 但 test_b 既不在行表也不在判定表 → 该
        身份旧指针/对象不变，test_a 照常更新，最终具名失败。"""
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
        heads0 = ls.read_heads(str(proj))
        ptr_a0 = heads0["method_heads"][IDA]
        ptr_b0 = heads0["method_heads"][IDB]
        obj_b0 = _obj_bytes(proj, ptr_b0)
        self._expire_gut(proj)

        def _partial_product(root):
            return _doc(Path(root), gut_idents=[IDA])

        calls: dict = {}
        seen: dict = {}
        real_ingest = li.ingest_writeback

        def _capture(root, before, after, full_arms, **kw):
            seen["inc"] = dict(after.get("increment") or {})
            return real_ingest(root, before, after, full_arms, **kw)

        monkeypatch.setattr(li, "ingest_writeback", _capture)
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls, build_doc=_partial_product))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError("不得走增量")))
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert seen["inc"]["rerun_scripts"] == ["test_a.gd"], \
            "无证据身份不得进 rerun_scripts"
        assert "refresh still stale after ledger renewal" in str(ei.value)
        assert IDB in str(ei.value)
        assert {str(s["identity"])
                for s in (ei.value.stale_records or [])} == {IDB}
        assert calls.get("measure") == 1
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][IDA] != ptr_a0, "有证据身份照常更新"
        assert heads1["method_heads"][IDB] == ptr_b0
        assert _obj_bytes(proj, ptr_b0) == obj_b0
        assert map_file.read_bytes() == old_export
        assert ledger_gate.records_state(str(proj))["fresh"] is False

    def test_writeback_heads_reconcile_no_evidence_keeps_pointer(
            self, tmp_path, monkeypatch):
        """问题 1 写回层兜底：rerun_scripts 含 test_b 但产物无任何执行
        证据（不在行表/判定表/执行账）→ 旧指针不动；有判定表证据的
        零命中身份仍可替换。"""
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _two_gut(proj)
        heads0 = ls.read_heads(str(proj))
        ptr_b0 = heads0["method_heads"][IDB]
        obj_b0 = _obj_bytes(proj, ptr_b0)
        baseline = lp.project_legacy_doc(str(proj))
        produced = _doc(proj, gut_idents=[IDA])
        produced["increment"] = {
            "rerun_scripts": ["test_a.gd", "test_b.gd"],
            "dropped_scripts": [], "rerun_executions": [],
            "gherkin_rerun_features": [], "gherkin_dropped_features": [],
            "increments_since_full": 1}
        li.ingest_writeback(str(proj), baseline, produced, frozenset())
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][IDB] == ptr_b0
        assert _obj_bytes(proj, ptr_b0) == obj_b0
        # 零命中但有判定表证据：补 lines={} 新记录
        produced2 = _doc(proj, gut_idents=[],
                         verdicts={IDB: {"verdict": "green"}})
        produced2["increment"] = produced["increment"]
        li.ingest_writeback(str(proj), baseline, produced2, frozenset())
        rec_b = [r for r in ls.current_records(str(proj), lane="test")
                 if r["identity"] == IDB][0]
        assert rec_b["lines"] == {} and rec_b["verdict"] == "green"

    def test_gherkin_paused_freezes_records_and_reopen_reenables(
            self, tmp_path, monkeypatch):
        """问题 2：停用 Gherkin 时公共环境变化后 refresh 成功、GUT 更新、
        Gherkin 记录/指针/对象字节不动、导出无 Gherkin 边与判定；撤销
        开关后 status 不新鲜列出 Gherkin 记录、refresh 补跑后新鲜。"""
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _two_gut(proj, with_gherkin=True)
        heads0 = ls.read_heads(str(proj))
        gh_ptr = heads0["method_heads"][GH]
        gh_obj = _obj_bytes(proj, gh_ptr)
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        (proj / "project.godot").write_text(
            pg.replace("res://autoload/event_bus.gd",
                       "res://autoload/other_bus.gd"), encoding="utf-8")
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert {str(s["identity"])
                for s in state["stale_records"]} == {IDA, IDB}
        plan = ledger_gate.rerun_plan(str(proj), state=state)
        assert plan.inputs.feature_rerun == ()
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        heads1 = ls.read_heads(str(proj))
        assert heads1["method_heads"][GH] == gh_ptr
        assert _obj_bytes(proj, gh_ptr) == gh_obj
        assert heads1["method_heads"][IDA] != heads0["method_heads"][IDA]
        map_file = proj / ".qa-cache" / "attribution-map.json"
        exported = json.loads(map_file.read_text(encoding="utf-8"))
        assert exported["arms"].get("gherkin") in (None, {})
        assert not [k for k in exported["test_verdicts"]
                    if str(k).startswith("gherkin://")]
        assert exported["arms_state"]["gherkin"]["state"] == "disabled"
        # 撤销开关：按记录正常判过期并补跑
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert any(m.get("identity") == GH for m in st["mismatches"])
        calls2: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _stub_full(calls2))
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment(calls2))
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert out2["fresh"] is True
        assert ledger_gate.records_state(str(proj))["fresh"] is True

    def test_full_channel_arms_skips_paused_gherkin(self, tmp_path,
                                                    monkeypatch):
        """问题 2 重跑计划：臂停用时不把 Gherkin 计入完整通道全臂过期。"""
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        monkeypatch.setattr(ledger_renew, "FULL_ARM_ALL_EXPIRED_THRESHOLD",
                            1)
        proj = _proj(tmp_path)
        _two_gut(proj, with_gherkin=True)
        stale = {"stale_records": [
            {"identity": IDA}, {"identity": IDB}, {"identity": GH}]}
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        assert set(ledger_renew.full_channel_arms(str(proj), stale)) == {
            "gut_full"}
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED")
        assert set(ledger_renew.full_channel_arms(str(proj), stale)) == {
            "gut_full", "gherkin"}


class TestSpec006CrapLineCoverage:
    """§SPEC-006 补测（CRAP 行覆盖）：批 1～5 新增函数缺失行直测；私有
    辅助直接调用做单测，monkeypatch 只落公开名（产品模块公开函数/标准库
    公开方法）。"""

    def test_restore_export_branches(self, tmp_path, monkeypatch):
        """``_restore_export``：before=None 删现存导出（正常与 unlink
        OSError 吞掉两形）、before 有值时导出缺失/字节漂移写回旧字节。"""
        import pathlib

        root = str(tmp_path)
        p = Path(root) / ".qa-cache" / "attribution-map.json"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"stale")
        ledger_renew._restore_export(root, None)
        assert not p.exists()
        ledger_renew._restore_export(root, b"old")
        assert p.read_bytes() == b"old"
        p.write_bytes(b"drift")
        ledger_renew._restore_export(root, b"old")
        assert p.read_bytes() == b"old"

        def _boom(self):
            raise OSError(1, "unlink blocked")

        p.write_bytes(b"stale")
        monkeypatch.setattr(pathlib.Path, "unlink", _boom)
        ledger_renew._restore_export(root, None)
        assert p.read_bytes() == b"stale"

    def test_since_full_falls_back_to_meta_increment(self):
        """``_since_full``：calibration 缺失/为 None 时回退读
        meta.increment.increments_since_full；全缺为 0。"""
        heads = {"calibration": {"increments_since_full": None},
                 "meta": {"increment": {"increments_since_full": 5}}}
        assert ledger_gate._since_full(heads) == 5
        assert ledger_gate._since_full({
            "meta": {"increment": {"increments_since_full": 3}}}) == 3
        assert ledger_gate._since_full({}) == 0

    def test_evidence_ident_gherkin_feature(self):
        """``_evidence_ident``：``gherkin://`` 身份行表有证据且 feature
        键非空 → 并入 gh_features；无证据不入。"""
        gh_features: set = set()
        ledger_renew._evidence_ident(
            GH, (frozenset(), frozenset()), (frozenset({GH}), frozenset()),
            set(), gh_features)
        assert gh_features == {"demo"}
        gh2: set = set()
        ledger_renew._evidence_ident(
            GH, (frozenset(), frozenset()), (frozenset(), frozenset()),
            set(), gh2)
        assert gh2 == set()

    def test_flatten_env_leaves_leaf_shapes(self):
        """``_flatten_env_leaves``：非 dict 与空 dict 是叶子（前缀拼点
        路径；无前缀的空 dict 丢弃）。"""
        assert lk._flatten_env_leaves("v", prefix="a.b") == {"a.b": "v"}
        assert lk._flatten_env_leaves({}, prefix="empty") == {"empty": {}}
        assert lk._flatten_env_leaves({}) == {}

    def test_eval_and_renew_or_settle_named_fail(self, tmp_path,
                                                 monkeypatch):
        """``_eval_and_renew_or_settle``：评估后仍不 fresh 且计划
        would_refresh 为 None → ledger_round_fail 具名失败（异常携带
        mismatches/stale_records）。"""
        import types

        state = {"fresh": False,
                 "mismatches": [{"identity": IDA, "reason": "stale"}],
                 "stale_records": [{"identity": IDB}]}
        plan = types.SimpleNamespace(would_refresh=None)
        monkeypatch.setattr(ledger_gate, "evaluate_ledger",
                            lambda root: (state, plan))
        with pytest.raises(MapContractError,
                           match="ledger_records_stale") as ei:
            ledger_renew._eval_and_renew_or_settle(
                str(tmp_path), None, False, {}, 30, renew_deadline=None,
                renew_budget_s=0, renew_budget_source="test",
                shard_width=0, gherkin_shards=0, t_start_wall=0.0)
        assert ei.value.mismatches == [{"identity": IDA, "reason": "stale"}]
        assert ei.value.stale_records == [{"identity": IDB}]
