"""SEE-1818 hardener：新语义变异边际缺口的行为补测（快车道，公开名）。"""

from __future__ import annotations

import json
import time
import types
from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_renew
from godot_qa_toolkit.attrmap import ledger_scope
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_generate
from godot_qa_toolkit.attrmap import map_status
from godot_qa_toolkit.gutexec import test_mark
from godot_qa_toolkit.gutexec import version_probe
from godot_qa_toolkit.measurement import env_subkey
from godot_qa_toolkit.measurement import increment as incr_mod
from tests.unit.test_see1794_env_subkeys import _proj
from tests.unit.test_see1794_ledger_projection import _doc
from tests.unit.test_see1806_env_subkey import _project as _env_project

IDA = "res://tests/unit/test_a.gd::test_a"
IDB = "res://tests/unit/test_b.gd::test_b"


def _seed_two_gut(proj: Path) -> None:
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
        encoding="utf-8")
    doc = _doc(proj, gut_idents=[IDA, IDB])
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))


def test_h04_records_state_without_ledger_heads_is_fresh(tmp_path):
    """无账本（无 heads）路径判新鲜、无失配（不是过期）。"""
    proj = tmp_path / "empty"
    proj.mkdir()
    state = ledger_gate.records_state(str(proj))
    assert state["fresh"] is True
    assert state["mismatches"] == [] and state["stale_records"] == []
    assert state["missing"] == []
    assert state["targets"] == {"added": [], "removed": [], "recheck": []}


def test_h05_recheck_when_registered_file_has_no_recorded_sha(tmp_path):
    """已登记文件缺历史摘要时按漂移保守进入 recheck。"""
    proj = _proj(tmp_path)
    heads = {"target_files": ["prod.gd"], "meta": {}}
    targets = ledger_scope.compute_targets(str(proj), heads, {})
    assert targets["added"] == [] and targets["removed"] == []
    assert targets["recheck"] == ["prod.gd"]


def test_h07_recheck_candidates_only_registered_files(tmp_path):
    """universe 中未登记的新增文件只进 added，不得混入 recheck。"""
    proj = _proj(tmp_path)
    (proj / "prod2.gd").write_text("extends Node\nfunc f() -> void:\n\tpass\n",
                                   encoding="utf-8")
    scope = json.loads((proj / ".gqt-scope.json").read_text(encoding="utf-8"))
    scope["production"]["include"].append(
        {"kind": "file", "value": "prod2.gd"})
    (proj / ".gqt-scope.json").write_text(json.dumps(scope), encoding="utf-8")
    heads = {
        "target_files": ["prod.gd"],
        "meta": {"file_sha256": {
            "prod.gd": digest.sha256_file(proj / "prod.gd")}},
    }
    targets = ledger_scope.compute_targets(str(proj), heads, {})
    assert targets["added"] == ["prod2.gd"]
    assert targets["recheck"] == []
    assert targets["removed"] == []


def test_h09_scope_diff_bookkeeping_stores_scope_rules(tmp_path):
    """差集簿记写入 meta.scope_rules 快照（非空占位）。"""
    proj = _proj(tmp_path)
    (proj / "prod2.gd").write_text("extends Node\n", encoding="utf-8")
    snap = toolchain_face.scope_rules_snapshot(str(proj))
    ledger_scope.update_after_scope_diff(
        str(proj), added=["prod2.gd"], recheck=[],
        new_targets=["prod.gd", "prod2.gd"], scope_snapshot=snap)
    heads = ls.read_heads(str(proj)) or {}
    assert (heads.get("meta") or {}).get("scope_rules") == snap


def test_h32_scope_rules_snapshot_keeps_include_exclude(tmp_path):
    """生产规则快照 include/exclude 方向不得互换。"""
    proj = _proj(tmp_path)
    snap = toolchain_face.scope_rules_snapshot(str(proj))
    assert snap == {"production": {
        "include": [["file", "prod.gd"]], "exclude": []}}


def _scope_measure_stub(added_rel: str, extra_rel: str):
    """桩完整产物：目标文件行事实 + 一个越界文件行（验证按目标过滤）。"""
    a_ident = IDA

    def _stub(root, targets, recipe, *, attribution_out,
              timeout_s=None, **kw):
        names = [Path(str(t)).name for t in targets]
        assert names == [added_rel], names
        lines = {added_rel: [2, 3], extra_rel: [9]}
        doc = {
            "schema_version": "test-attribution/7",
            "arms": {
                "gut_full": {
                    "test_to_lines": {a_ident: dict(lines)},
                    "script_to_lines": {},
                    "test_to_functions": {a_ident: [f"{added_rel}::h"]},
                    "script_to_functions": {}},
                "gherkin": {
                    "feature_to_lines": {}, "script_to_lines": {},
                    "feature_to_functions": {}, "script_to_functions": {}}},
            "arms_state": {"gut_full": {"state": "valid"},
                           "gherkin": {"state": "disabled"}},
            "target_files": [added_rel],
            "file_sha256": {
                added_rel: digest.sha256_file(Path(root) / added_rel)},
            "production_content_sha256": {
                added_rel: digest.sha256_file(Path(root) / added_rel)},
            "instrumentable_lines": {added_rel: [1, 2, 3]},
        }
        Path(attribution_out).write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return {"mode": "full"}
    return _stub


def test_h14_scope_merge_ignores_non_target_rows(tmp_path, monkeypatch):
    """范围差集 ③ 并入只收本次目标文件的实测行（越界 rel 不进记录）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=[IDA],
               script_idents=["res://tests/unit/test_a.gd"])
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))
    (proj / "prod_new.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "extra.gd").write_text("extends Node\n", encoding="utf-8")
    scope = json.loads((proj / ".gqt-scope.json").read_text(encoding="utf-8"))
    scope["production"]["include"].append(
        {"kind": "file", "value": "prod_new.gd"})
    (proj / ".gqt-scope.json").write_text(json.dumps(scope), encoding="utf-8")
    monkeypatch.setattr(map_generate, "measure_map_doc",
                        _scope_measure_stub("prod_new.gd", "extra.gd"))
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True
    recs = {r["identity"]: r for r in ls.current_records(str(proj))}
    rec = recs[IDA]
    assert rec["lines"].get("prod_new.gd") == [2, 3]
    assert "extra.gd" not in rec["lines"]
    assert "extra.gd" not in (rec.get("input_files") or {})


def test_h17_pure_scope_diff_reports_scope_diff_channel(tmp_path,
                                                        monkeypatch):
    """纯范围移出轮（零引擎、无续新）执行器披露 channel=scope_diff。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _proj(tmp_path)
    (proj / "prod2.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    scope = json.loads((proj / ".gqt-scope.json").read_text(encoding="utf-8"))
    scope["production"]["include"].append(
        {"kind": "file", "value": "prod2.gd"})
    (proj / ".gqt-scope.json").write_text(json.dumps(scope), encoding="utf-8")
    doc = _doc(proj, gut_idents=[IDA],
               script_idents=["res://tests/unit/test_a.gd"],
               target_files=("prod.gd", "prod2.gd"))
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))
    scope["production"]["include"] = [
        e for e in scope["production"]["include"]
        if e.get("value") != "prod2.gd"]
    (proj / ".gqt-scope.json").write_text(json.dumps(scope), encoding="utf-8")

    def _no_engine(*args, **kwargs):
        raise AssertionError("纯移出轮不得拉起测量")

    monkeypatch.setattr(map_generate, "measure_map_doc", _no_engine)
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True
    assert out["executor"]["channel"] == "scope_diff"


def test_h18_full_channel_round_counts_increment(tmp_path, monkeypatch):
    """完整通道轮（裁定 D）在产物 increment 上计一次 increments_since_full。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    monkeypatch.setattr(ledger_renew, "FULL_ARM_ALL_EXPIRED_THRESHOLD", 2)
    proj = _proj(tmp_path)
    _seed_two_gut(proj)
    cfg = json.loads((proj / ".gutconfig.json").read_text(encoding="utf-8"))
    cfg["prefix"] = "check_"
    (proj / ".gutconfig.json").write_text(json.dumps(cfg), encoding="utf-8")

    def _stub_full(root, targets, recipe, *, attribution_out,
                   timeout_s=None, **kw):
        produced = lp.project_legacy_doc(str(root))
        Path(attribution_out).write_text(
            json.dumps(produced, ensure_ascii=False), encoding="utf-8")
        return {"mode": "full"}

    monkeypatch.setattr(map_generate, "measure_map_doc", _stub_full)
    monkeypatch.setattr(
        incr_mod, "run_attribution_increment",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("全臂过期不得走增量腿")))
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True
    assert out["executor"]["channel"] == "full_measurement"
    heads = ls.read_heads(str(proj))
    assert heads["calibration"]["increments_since_full"] == 1


def test_h21_full_gut_writeback_refreshes_file_identities(tmp_path):
    """整臂 GUT 写回时以共享 gdself 索引刷新 heads.file_identities。"""
    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=[IDA])
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    heads = ls.read_heads(str(proj))
    identities = heads.get("file_identities") or {}
    assert "prod.gd" in identities
    assert identities["prod.gd"]["path"] == "res://prod.gd"
    assert identities["prod.gd"]["stem"] == "prod"


def test_h23_errored_rerun_execution_not_treated_as_ran(tmp_path):
    """rerun_executions 带 error_kind 的脚本不计跑成：不按产物行重建旧记录。"""
    proj = _proj(tmp_path)
    (proj / "prod2.gd").write_text("extends Node\n", encoding="utf-8")
    _seed_two_gut(proj)
    heads0 = ls.read_heads(str(proj))
    ptr_b0 = heads0["method_heads"][IDB]
    recs0 = {r["identity"]: r for r in ls.current_records(str(proj))}
    lines_b0 = recs0[IDB]["lines"]
    doc2 = _doc(proj, gut_idents=[IDA, IDB])
    doc2["arms"]["gut_full"]["test_to_lines"][IDB] = {
        "prod.gd": [2], "prod2.gd": [1]}
    doc2["increment"] = {
        "rerun_scripts": ["tests/unit/test_a.gd",
                          "tests/unit/test_b.gd"],
        "dropped_scripts": [],
        "rerun_executions": [{
            "script": "tests/unit/test_b.gd", "rc": 0,
            "error_kind": "timeout",
            "evidence": {"executed": [], "pairs": [], "failing": []}}],
        "gherkin_rerun_features": [], "gherkin_dropped_features": [],
        "increments_since_full": 1,
    }
    li.ingest_writeback(str(proj), _doc(proj, gut_idents=[IDA, IDB]),
                        doc2, frozenset())
    heads = ls.read_heads(str(proj))
    assert heads["method_heads"][IDB] == ptr_b0
    recs = {r["identity"]: r for r in ls.current_records(str(proj))}
    assert recs[IDB]["lines"] == lines_b0
    assert "prod2.gd" not in recs[IDB]["lines"]


def test_h24_duration_window_latest_in_window_run_wins(tmp_path):
    """同一身份窗内多次 run：取时间较晚者。"""
    proj = _proj(tmp_path)
    summary = proj / li.DURATION_SUMMARY_REL
    summary.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    summary.write_text(json.dumps({"runs": {
        "run-old": {"wall_ts": now - 20,
                    "durations": {IDA: 1.0}},
        "run-new": {"wall_ts": now - 5,
                    "durations": {IDA: 2.5}}}}, ensure_ascii=False),
        encoding="utf-8")
    got = li.load_duration_window(str(proj), t_start=now - 60)
    assert got == {IDA: pytest.approx(2.5)}


def test_h28_remove_rel_inputs_only_record_stripped(tmp_path):
    """文件仅出现在 input_files（如声明依赖）而不在 lines 时同样摘除。"""
    proj = _proj(tmp_path)
    rec = lk.make_record(
        str(proj), lane="test", arm="gut_full", identity=IDA,
        script="res://tests/unit/test_a.gd", lines={},
        production_rels=["prod.gd"],
        decl_deps={"res://tests/unit/test_a.gd": ["prod.gd"]})
    assert "prod.gd" in rec["input_files"]
    assert "prod.gd" not in rec["lines"]
    ls.put_records(str(proj), [rec])
    updated = lk.remove_rel_data_from_records(str(proj), "prod.gd")
    assert len(updated) == 1
    assert "prod.gd" not in updated[0]["input_files"]
    assert updated[0]["key"] != rec["key"]


def test_h29_batch_env_subkeys_evaluates_common_once(tmp_path, monkeypatch):
    """批内环境子键上下文：公共层（含版本探测）跨槽位只求值一次。"""
    proj, _binary = _env_project(tmp_path, monkeypatch)
    calls: list = []
    patched = version_probe.godot_version_probe

    def _counting(binary, timeout_s=60):
        calls.append(1)
        return patched(binary, timeout_s=timeout_s)

    monkeypatch.setattr(version_probe, "godot_version_probe", _counting)
    provider = env_subkey.batch_env_subkeys(str(proj))
    gut = provider(str(proj), "gut_full", "test")
    gh = provider(str(proj), "gherkin", "test")
    assert gut["common"] == gh["common"]
    assert len(calls) == 1, calls


def test_h33_stage_cleans_hook_on_exception(tmp_path):
    """stage 在 with 体内抛异常时同样清理钩子文件与 .uid 边车。"""
    proj = tmp_path / "proj"
    proj.mkdir()
    seen: dict = {}
    with pytest.raises(RuntimeError):
        with test_mark.stage(str(proj)) as res:
            hook = proj / res.removeprefix("res://")
            side = hook.with_name(hook.name + ".uid")
            side.write_text("x", encoding="utf-8")
            seen["hook"], seen["side"] = hook, side
            assert hook.is_file() and side.is_file()
            raise RuntimeError("boom")
    assert not seen["hook"].exists()
    assert not seen["side"].exists()


def test_h34_argv_with_hook_without_gexit_appends(tmp_path):
    """无 -gexit 时标记键追加在末尾（不得插到脚本参数之前）。"""
    out = test_mark.argv_with_hook(
        ["res://addons/gut/gut_cmdln.gd", "-gdir=res://t"],
        "res://addons/gqt_test_mark_abc.gd")
    assert out == ["res://addons/gut/gut_cmdln.gd", "-gdir=res://t",
                   f"{test_mark.MARK_ARGV_KEY}=res://addons/"
                   "gqt_test_mark_abc.gd"]


def test_h37_status_display_fallback_when_plan_action_none(tmp_path,
                                                           monkeypatch):
    """非 fresh 且计划未给动作时，status 展示兜底 increment/原因。"""
    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=[IDA])
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    stale = {"fresh": False, "mismatches": [
        {"identity": IDA, "kind": "input", "file": "prod.gd",
         "reason": "changed"}], "stale_records": []}
    monkeypatch.setattr(ledger_gate, "records_state",
                        lambda root, **kw: stale)
    monkeypatch.setattr(
        ledger_gate, "rerun_plan",
        lambda root, **kw: types.SimpleNamespace(would_refresh=None,
                                                 reason=None))
    st = map_status.status(str(proj), [])
    assert st["fresh"] is False
    assert st["would_refresh"] == "increment"
    assert st["reason"] == "ledger_records_stale"
