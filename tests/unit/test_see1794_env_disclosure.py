"""SEE-1806 §SPEC-004：账本路径失配披露与各入口一致。

覆盖：失配逐记录带子键点路径且不截断；status/view/line_to_features/
select_tests/export_legacy_map 结论一致；无 attribution-map.json 自洽
（含补跑写回）；旧六面会判过期的变化账本判新鲜且零引擎；旧两面 → 三层
环境失配按顶层键分组（每条记录环境失配条目上限 4）。"""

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
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read
from godot_qa_toolkit.attrmap import map_status
from godot_qa_toolkit.attrmap.map_fresh import assert_map_fresh
from godot_qa_toolkit.attrmap.map_view import MapView
from godot_qa_toolkit.map_errors import BaselineSourceError, MapContractError
from tests.unit.test_see1794_env_subkeys import _build, _keys, _proj
from tests.unit.test_see1794_ledger_projection import _doc

_SCRIPT = "res://tests/unit/test_a.gd"
_GH = "gherkin://feature/demo::s0"


def _build_many(proj: Path) -> list:
    gut = [f"{_SCRIPT}::test_{i}" for i in range(8)]
    doc = _doc(proj, gut_idents=gut, script_idents=[_SCRIPT],
               gh_idents=[_GH])
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))
    return gut + [_SCRIPT, _GH]


def _drift_env(monkeypatch):
    real = toolchain_face.env_subkeys

    def _drifted(root, arm, lane):
        env = copy.deepcopy(real(root, arm, lane))
        env["common"]["gqt_version"] = "drifted-gqt"
        if arm == "gut_full":
            env["gut_full"]["gutconfig"]["prefix"] = "drifted_"
        else:
            env["gherkin"]["ops_version"] = "drifted-ops"
        return env

    monkeypatch.setattr(toolchain_face, "env_subkeys", _drifted)
    return real


def _env_items(mismatches: list) -> list:
    return [m for m in mismatches if m.get("kind") == "env_subkey"]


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


def _no_engine(*args, **kwargs):
    raise AssertionError("零引擎路径不得拉起引擎")


def _assert_drifted_state(proj: Path, identities) -> dict:
    state = ledger_gate.records_state(str(proj))
    assert state["fresh"] is False
    env_mm = _env_items(state["mismatches"])
    assert len(env_mm) == 20, len(env_mm)  # pin: implementation-behavior: env_mm 差异清单首屏披露条数上限 20
    assert {m["identity"] for m in env_mm} == set(identities)
    assert {m.get("field") for m in env_mm} == {
        "common.gqt_version", "gut_full.gutconfig.prefix",
        "gherkin.ops_version"}
    assert all(m["reason"] == "env_changed" and "expected" in m
               and "actual" in m for m in env_mm)
    assert len(state["stale_records"]) == len(identities)
    return state


def _drifted_line_and_select(proj: Path, identities) -> bool:
    lf = lq.line_to_features(str(proj), "prod.gd", 2)
    sel = lq.select_tests(str(proj))
    assert lf["stale"] is True
    assert lf["expired_tests"] or lf["expired_script_windows"]
    assert _env_items(lf["details"])
    return set(sel["expired_unfilled"]) == identities


def _assert_zero_engine_refresh(proj: Path) -> None:
    map_file = proj / ".qa-cache" / "attribution-map.json"
    before = map_file.read_bytes() if map_file.is_file() else None
    out = mc.refresh(str(proj), [], timeout_s=60)
    assert out["fresh"] is True and out.get("already_fresh") is True
    after = map_file.read_bytes() if map_file.is_file() else None
    assert after == before


def _assert_view_and_queries_agree(proj: Path, identities) -> None:
    with pytest.raises(MapContractError) as view_err:
        map_read.view(str(proj))
    assert {s["identity"] for s in view_err.value.stale_records} == \
        identities
    assert len(_env_items(view_err.value.mismatches)) == 20  # pin: implementation-behavior: 视图错误里 _env_items 差异条目首屏展示恰 20 条
    assert _drifted_line_and_select(proj, identities)


def _assert_all_entries_fresh_or_exported(proj: Path, map_file: Path) -> None:
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    assert map_status.status(str(proj), [])["fresh"] is True
    assert isinstance(map_read.view(str(proj)), MapView)
    assert lp.export_legacy_map(str(proj)) == str(map_file)


def _assert_entries_fresh(proj: Path) -> None:
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    st = map_status.status(str(proj), [])
    assert st["fresh"] is True and isinstance(st.get("view"), MapView)
    assert isinstance(map_read.view(str(proj)), MapView)
    assert lq.line_to_features(str(proj), "prod.gd", 2)["stale"] is False
    assert lq.select_tests(str(proj))["expired_unfilled"] == []


class TestSpec004EnvDisclosure:

    def test_env_mismatch_per_record_dot_paths_not_truncated(
            self, tmp_path, monkeypatch):
        proj = _proj(tmp_path)
        identities = _build_many(proj)
        _drift_env(monkeypatch)
        state = _assert_drifted_state(proj, identities)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert len(_env_items(st["mismatches"])) == 20  # pin: implementation-behavior: st 状态逐记录路径展开差异列表同样保留 20 条
        assert {s["identity"] for s in st["stale_records"]} == \
            set(identities)
        assert state["stale_records"]

    def test_entries_agree_on_stale_and_fresh(self, tmp_path, monkeypatch):
        proj = _proj(tmp_path)
        identities = set(_build_many(proj))
        map_file = proj / ".qa-cache" / "attribution-map.json"
        map_file.parent.mkdir(parents=True, exist_ok=True)
        map_file.write_text("sentinel", encoding="utf-8")
        real_env = _drift_env(monkeypatch)
        _assert_drifted_state(proj, identities)
        _assert_view_and_queries_agree(proj, identities)
        assert lp.export_legacy_map(str(proj)) is None
        assert map_file.read_text(encoding="utf-8") == "sentinel"
        monkeypatch.setattr(toolchain_face, "env_subkeys", real_env)
        _assert_all_entries_fresh_or_exported(proj, map_file)

    def test_no_attribution_map_file_self_consistent(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate

        proj = _proj(tmp_path)
        _build(proj)
        map_file = proj / ".qa-cache" / "attribution-map.json"
        assert not map_file.exists()
        _assert_entries_fresh(proj)
        monkeypatch.setattr(map_generate, "measure_map_doc", _no_engine)
        _assert_zero_engine_refresh(proj)
        map_file.write_text("{corrupt", encoding="utf-8")
        _assert_entries_fresh(proj)
        _assert_zero_engine_refresh(proj)

    def test_no_map_expired_record_refresh_round_writeback(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import ledger_renew
        from godot_qa_toolkit.measurement import increment as incr_mod

        proj = _proj(tmp_path)
        _build(proj)
        map_file = proj / ".qa-cache" / "attribution-map.json"
        assert not map_file.exists()
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        (proj / "project.godot").write_text(
            pg.replace("res://autoload/event_bus.gd",
                       "res://autoload/other_bus.gd"), encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is False
        old_keys = _keys(proj)
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment)
        out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
        assert out["fresh"] is True and out.get("already_fresh") is False
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert map_file.is_file()
        assert _keys(proj) != old_keys
        assert isinstance(map_read.view(str(proj)), MapView)

    def test_old_six_face_stale_ledger_fresh_zero_engine(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        proj = _proj(tmp_path)
        _build(proj)
        map_file = proj / ".qa-cache" / "attribution-map.json"
        lp.export_legacy_map(str(proj))
        old_doc = json.loads(map_file.read_text(encoding="utf-8"))
        old_keys = _keys(proj)
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        (proj / "project.godot").write_text(
            pg.replace("viewport_width=640", "viewport_width=1440"),
            encoding="utf-8")
        scope = json.loads((proj / ".gqt-scope.json").read_text())
        scope["tests"]["exclude"][0]["reason"] = "reason changed"
        (proj / ".gqt-scope.json").write_text(
            json.dumps(scope), encoding="utf-8")
        current = toolchain_face.fresh_recipe_hash(str(proj))
        assert old_doc["recipe_hash_pristine"] != current
        with pytest.raises(BaselineSourceError):
            assert_map_fresh(str(proj), old_doc, [])
        assert map_status.status(str(proj), [])["fresh"] is True
        monkeypatch.setattr(map_generate, "measure_map_doc", _no_engine)
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _no_engine)
        export_before = map_file.read_bytes()
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True and out.get("already_fresh") is True
        # mc.refresh fresh 短路不重写旧图；账本新鲜由 status/records_state 判，
        # assert_map_fresh 仅留作已退役旧六面的过期对照。
        assert map_file.read_bytes() == export_before, "fresh 短路不改写旧导出文件"
        assert map_status.status(str(proj), [])["fresh"] is True
        assert _keys(proj) == old_keys

    def test_old_two_face_env_mismatch_top_level_grouped_bound(self,
                                                               tmp_path,
                                                               monkeypatch):
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        old_env = {"recipe_hash_pristine": "old-pristine",
                   "report_recipe_hash": "old-report"}
        rec = lk.make_record(
            str(proj), lane="test", arm="gut_full",
            identity="res://tests/unit/test_a.gd::test_a",
            script="res://tests/unit/test_a.gd",
            lines={"prod.gd": [2]}, production_rels=["prod.gd"],
            env_subkey=old_env)
        ls.put_records(str(proj), [rec])
        state = ledger_gate.records_state(str(proj))
        env_mm = [m for m in state["mismatches"]
                  if m.get("kind") == "env_subkey"]
        assert len(env_mm) == 4, env_mm
        assert {m["field"] for m in env_mm} == {
            "common", "gut_full", "recipe_hash_pristine",
            "report_recipe_hash"}
        assert all("." not in m["field"] for m in env_mm)
        assert all("expected" in m and "actual" in m for m in env_mm)
        assert len(state["stale_records"]) == 1

    def test_old_two_face_env_payload_digest_bounded(self, tmp_path,
                                                     monkeypatch):
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        old_env = {"recipe_hash_pristine": "old-pristine",
                   "report_recipe_hash": "old-report"}
        rec = lk.make_record(
            str(proj), lane="test", arm="gut_full",
            identity="res://tests/unit/test_a.gd::test_a",
            script="res://tests/unit/test_a.gd",
            lines={"prod.gd": [2]}, production_rels=["prod.gd"],
            env_subkey=old_env)
        ls.put_records(str(proj), [rec])
        state = ledger_gate.records_state(str(proj))
        env_mm = [m for m in state["mismatches"]
                  if m.get("kind") == "env_subkey"]
        assert len(env_mm) == 4, env_mm
        assert all(len(json.dumps(m)) < 512 for m in env_mm)
        assert len(json.dumps(env_mm)) < 4096  # pin: implementation-behavior: json.dumps 序列化披露体量必须小于 4096 字节

    def test_gherkin_invalid_arm_features_all_missing_refresh_named_no_full(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import ledger_legs
        from tests.support import ledger_seed as seed

        seed.install_fake_env(monkeypatch)
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _build(proj)
        heads = ls.read_heads(str(proj))
        states = dict((heads.get("meta") or {}).get("arms_state") or {})
        states["gherkin"] = {"state": "invalid", "invalid_reason": "boom"}
        ls.merge_heads(str(proj), {"meta": {"arms_state": states},
                                   "remove_methods": [
                                       i for i in heads["method_heads"]
                                       if i.startswith("gherkin://")]})
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert any(m.get("identity") == "gherkin://feature/demo"
                   for m in state["missing"])
        called = {"measure": 0}

        def _no_full(*args, **kwargs):
            called["measure"] += 1
            raise AssertionError("不得走全量")

        class _GhNotRunRunner(seed.FakeLegRunner):
            def measure_gherkin(self, *a, **kw):
                out = super().measure_gherkin(*a, **kw)
                out["not_run"] = list(out.get("feature_keys") or ["demo"])
                return out

        monkeypatch.setattr(map_generate, "measure_map_doc", _no_full)
        monkeypatch.setattr(ledger_legs, "LedgerLegRunner",
                            lambda: _GhNotRunRunner(lines={"prod.gd": [2]}))
        seed.install_no_map_perf_wrap(monkeypatch)
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert called["measure"] == 0
        assert "gherkin" in str(ei.value)

    def test_gherkin_disabled_state_with_switch_on_is_missing(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _build(proj)
        heads = ls.read_heads(str(proj))
        states = dict((heads.get("meta") or {}).get("arms_state") or {})
        states["gherkin"] = {"state": "disabled"}
        ls.merge_heads(str(proj), {"meta": {"arms_state": states},
                                   "remove_methods": [
                                       i for i in heads["method_heads"]
                                       if i.startswith("gherkin://")]})
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert any(m.get("arm") == "gherkin" for m in state["missing"])

    def test_gherkin_no_records_no_state_with_feature_is_missing(
            self, tmp_path, monkeypatch):
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _build(proj)
        heads = ls.read_heads(str(proj))
        states = dict((heads.get("meta") or {}).get("arms_state") or {})
        states.pop("gherkin", None)
        ls.merge_heads(str(proj), {"meta": {"arms_state": states},
                                   "remove_methods": [
                                       i for i in heads["method_heads"]
                                       if i.startswith("gherkin://")]})
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert any(m.get("identity") == "gherkin://feature/demo"
                   for m in state["missing"])

    def test_missing_record_gut_and_known_empty_script(self, tmp_path):
        import hashlib

        proj = _proj(tmp_path)
        _build(proj)
        new = proj / "tests" / "unit" / "test_new.gd"
        new.write_text("extends GutTest\n", encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert any(m.get("file") == "tests/unit/test_new.gd"
                   for m in state["missing"])
        plan = ledger_gate.rerun_plan(str(proj))
        assert "test_new.gd" in plan.inputs.gut_rerun
        assert plan.would_refresh == "increment"
        heads = ls.read_heads(str(proj))
        face = dict((heads.get("meta") or {}).get("tests_face") or {})
        face["tests/unit/test_new.gd"] = hashlib.sha256(
            new.read_bytes()).hexdigest()
        ls.merge_heads(str(proj), {"meta": {"tests_face": face}})
        state2 = ledger_gate.records_state(str(proj))
        assert state2["fresh"] is True and state2["missing"] == []

    def test_missing_gherkin_feature_respects_arm_state(self, tmp_path,
                                                        monkeypatch):
        proj = _proj(tmp_path)
        _build(proj)
        extra = proj / "addons" / "gqt_gherkin" / "features" / "wip2.feature"
        extra.write_text("Feature: W\n", encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert any(m.get("identity") == "gherkin://feature/wip2"
                   for m in state["missing"])
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        state2 = ledger_gate.records_state(str(proj))
        assert state2["fresh"] is True and state2["missing"] == []

    def test_known_feature_fingerprint_exempts_missing_for_valid_arm(
            self, tmp_path):
        """SEE-1823：Gherkin 臂 valid 且 meta.feature_sha256 同 sha 的盘上
        feature 视为已知（零探针事实的通过型 feature 不落身份记录），
        不报 missing_record；内容改仍判缺、invalid 臂不豁免。"""
        proj = _proj(tmp_path)
        _build(proj)
        heads = ls.read_heads(str(proj))
        ls.merge_heads(str(proj), {"remove_methods": [
            i for i in heads["method_heads"]
            if i.startswith("gherkin://")]})
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is True and state["missing"] == []
        feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        orig = feat.read_text(encoding="utf-8")
        feat.write_text(orig + "# drift\n", encoding="utf-8")
        drifted = ledger_gate.records_state(str(proj))
        assert any(m.get("identity") == "gherkin://feature/demo"
                   for m in drifted["missing"])
        feat.write_text(orig, encoding="utf-8")
        states = dict((ls.read_heads(str(proj)).get("meta") or {}).get(
            "arms_state") or {})
        states["gherkin"] = {"state": "invalid", "invalid_reason": "x"}
        ls.merge_heads(str(proj), {"meta": {"arms_state": states}})
        invalid = ledger_gate.records_state(str(proj))
        assert invalid["fresh"] is False
        assert any(m.get("identity") == "gherkin://feature/demo"
                   for m in invalid["missing"])

    def test_ledger_seeding_records_from_arm_keeps_valid_arm_fresh(
            self, tmp_path):
        """SEE-1823 夹具自守（SEE-1817 D-001）：经 records_from_arm +
        put_records 种真实账本记录与 meta 指纹键后，valid Gherkin 臂无
        盘上 feature 判缺，行事实经投影可达。"""
        from godot_qa_toolkit.gherkin.compile import build_ir
        from godot_qa_toolkit.map_facts import features_disk_sha256

        proj = _proj(tmp_path)
        _build(proj)
        heads = ls.read_heads(str(proj))
        ls.merge_heads(str(proj), {"remove_methods": [
            i for i in heads["method_heads"]
            if i.startswith("gherkin://")]})
        feat_rel = "addons/gqt_gherkin/features/demo.feature"
        ir = build_ir((proj / feat_rel).read_text(encoding="utf-8"), feat_rel)
        ident = "gherkin://feature/demo::" + ir["cases"][0]["test_name"]
        recs = li.records_from_arm(
            str(proj), ls.ARM_GHERKIN,
            {"test_to_lines": {ident: {"prod.gd": [2]}},
             "script_to_lines": {}},
            verdicts={ident: {"verdict": "green"}})
        ls.put_records(str(proj), recs, meta_updates={
            "feature_sha256": {
                k: sha for k, (_rel, sha) in
                features_disk_sha256(proj).items()}})
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        doc = lp.project_legacy_doc(str(proj))
        assert doc["arms"]["gherkin"]["test_to_lines"][ident] == \
            {"prod.gd": [2]}

    def test_rerun_plan_drops_deleted_script(self, tmp_path):
        proj = _proj(tmp_path)
        _build(proj)
        (proj / "tests" / "unit" / "test_a.gd").unlink()
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        plan = ledger_gate.rerun_plan(str(proj), state=state)
        assert plan.inputs.gut_dropped == ("tests/unit/test_a.gd",)
        assert plan.inputs.gut_rerun == ()
        assert plan.inputs.feature_rerun == ()

    # ─────────── 硬验证 ③④ ───────────

    def _two_gut(self, proj: Path) -> "tuple[str, str]":
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text("extends GutTest\nfunc test_b() -> void:\n\tpass\n",
                      encoding="utf-8")
        ida = "res://tests/unit/test_a.gd::test_a"
        idb = "res://tests/unit/test_b.gd::test_b"
        doc = _doc(proj, gut_idents=[ida, idb])
        li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
        return ida, idb

    def test_verification3_still_stale_named_failure_no_full(
            self, tmp_path, monkeypatch):
        """③ 桩一条过期记录补跑后仍失配：refresh 具名失败、旧指针未
        指向未刷新对象、旧导出字节不变、measure_map_doc 调用 0。"""
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        ida, idb = self._two_gut(proj)
        map_file = proj / ".qa-cache" / "attribution-map.json"
        lp.export_legacy_map(str(proj))
        old_export = map_file.read_bytes()
        heads_before = ls.read_heads(str(proj))
        ptr_a = heads_before["method_heads"][ida]
        ptr_b = heads_before["method_heads"][idb]
        obj_b_before = ls.read_object(str(proj), ptr_b)
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert {str(s["identity"]) for s in state["stale_records"]} == \
            {idb}

        def _noop_increment(project_root, targets, recipe, baseline_path,
                            changed_files, out_path, *, plan=None, **kw):
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            base["increment"] = {
                "mode": "incremental", "reason": None, "changed_files": {},
                "rerun_scripts": [], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [], "increments_since_full": 1,
                "event_counts_stale": True, "arm_exec_s": 0.0,
                "gherkin_leg_exec_s": 0.0, "rerun_executions": []}
            Path(out_path).write_text(
                json.dumps(base, ensure_ascii=False), encoding="utf-8")
            return {"mode": "incremental"}

        called = {"measure": 0}

        def _no_full(*args, **kwargs):
            called["measure"] += 1
            raise AssertionError("不得走全量测量通道")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no_full)
        from godot_qa_toolkit.attrmap import ledger_renew

        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _noop_increment)
        with pytest.raises(MapContractError) as ei:
            ledger_renew.refresh_ledger_round(str(proj), [], 60)
        assert "refresh still stale after ledger renewal" in str(ei.value)
        assert any(m.get("identity") == idb
                   for m in (ei.value.mismatches or []))
        assert ei.value.stale_records
        assert called["measure"] == 0
        heads_after = ls.read_heads(str(proj))
        assert heads_after["method_heads"][idb] == ptr_b, \
            "旧指针不得被指向未刷新对象"
        assert heads_after["method_heads"][ida] == ptr_a
        assert ls.read_object(str(proj), ptr_b) == obj_b_before
        assert map_file.read_bytes() == old_export, "旧导出字节不变"

    def test_verification4_selective_renewal_matches_full_retest(
            self, tmp_path, monkeypatch):
        """④ 受控扰动组合：以「全部测试重测一遍」的行覆盖与判定为独立
        真值，断言只补过期记录后投影表与真值一致，未过期记录 key 与
        指针不动。"""
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        ida, idb = self._two_gut(proj)
        heads_before = ls.read_heads(str(proj))
        ptr_a = heads_before["method_heads"][ida]
        key_a = ls.read_object(str(proj), ptr_a)["key"]
        obj_a_path = ls.objects_dir(str(proj)) / f"{ptr_a}.json"
        obj_a_bytes = obj_a_path.read_bytes()
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# v2\n",
                      encoding="utf-8")

        # 独立真值：全部测试重测（确定行事实：B 多覆盖 prod.gd 第 3 行且判红）
        truth_base = tmp_path / "truth"
        truth_base.mkdir()
        truth_proj = _proj(truth_base)
        t_tb = truth_proj / "tests" / "unit" / "test_b.gd"
        t_tb.write_text(tb.read_text(encoding="utf-8"), encoding="utf-8")
        t_ida, t_idb = "res://tests/unit/test_a.gd::test_a", \
            "res://tests/unit/test_b.gd::test_b"
        truth_doc = _doc(truth_proj, gut_idents=[t_ida, t_idb])
        t_arm = truth_doc["arms"]["gut_full"]
        t_arm["test_to_lines"][t_idb] = {"prod.gd": [2, 3]}
        t_arm["line_to_tests"]["prod.gd"]["3"] = [t_idb]
        truth_doc["test_verdicts"][t_idb] = {
            "verdict": "red", "classification": "new"}
        li.ingest_writeback(str(truth_proj), None, truth_doc,
                            frozenset({"gut_full"}))
        truth = lp.project_legacy_doc(str(truth_proj))
        assert truth["arms"]["gut_full"]["test_to_lines"][t_idb] == \
            {"prod.gd": [2, 3]}
        assert truth["test_verdicts"][t_idb]["verdict"] == "red"

        def _stub_retest(project_root, targets, recipe, baseline_path,
                         changed_files, out_path, *, plan=None, **kw):
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            arm = base["arms"]["gut_full"]
            arm["test_to_lines"][idb] = {"prod.gd": [2, 3]}
            arm["line_to_tests"]["prod.gd"]["3"] = [idb]
            base["test_verdicts"][idb] = {
                "verdict": "red", "classification": "new"}
            base["increment"] = {
                "mode": "incremental", "reason": None, "changed_files": {},
                "rerun_scripts": ["test_b.gd"], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [], "increments_since_full": 1,
                "event_counts_stale": True, "arm_exec_s": 0.0,
                "gherkin_leg_exec_s": 0.0, "rerun_executions": []}
            Path(out_path).write_text(
                json.dumps(base, ensure_ascii=False), encoding="utf-8")
            return {"mode": "incremental"}

        monkeypatch.setattr(map_generate, "measure_map_doc",
                            lambda *a, **k: (_ for _ in ()).throw(
                                AssertionError("不得走全量")))
        from godot_qa_toolkit.attrmap import ledger_renew

        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_retest)
        out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
        assert out["fresh"] is True
        main = lp.project_legacy_doc(str(proj))
        for key in ("test_to_lines", "script_to_lines", "line_to_tests",
                    "file_to_tests", "test_to_files"):
            assert main["arms"]["gut_full"][key] == \
                truth["arms"]["gut_full"][key], key
        assert main["test_verdicts"] == truth["test_verdicts"]
        heads_after = ls.read_heads(str(proj))
        assert heads_after["method_heads"][ida] == ptr_a
        assert ls.read_object(str(proj), ptr_a)["key"] == key_a
        assert obj_a_path.read_bytes() == obj_a_bytes
