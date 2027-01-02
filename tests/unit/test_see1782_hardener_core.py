"""SEE-1782 §SPEC-009 Harden：核心判定与正门契约面判别力补强。

全部断言只走公开接口/外部行为（不引用 src 私有名）；针对本轮冻结
位点清单（harden-evidence/mutation-sites.json）中初跑存活的位点补严。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest


from godot_qa_toolkit import map_decision, map_facts, toolchain_face
from godot_qa_toolkit.attrmap import (
    map_build,
    map_contract,
    map_fresh,
    map_read,
    map_status,
    map_view,
)
from godot_qa_toolkit.coverage import mapping as cov_mapping
from godot_qa_toolkit.map_errors import MapContractError
from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)


def _classes(**over):
    out = {k: [] for k in (
        "test_changed", "test_new", "test_removed", "test_face_changed",
        "prod_changed", "prod_new", "prod_removed", "content_changed",
        "content_new", "content_removed", "feature_changed", "feature_new",
        "feature_removed", "untracked_removed", "unknown")}
    out.update(over)
    return out


# ───────────────────────── map_contract 预算解析 ─────────────────────────
def test_renew_budget_env_floor_and_invalid_fallback(monkeypatch):
    monkeypatch.setenv(map_contract.ENV_MAP_RENEW_BUDGET_S, "0")
    budget, source = map_contract.resolve_renew_budget_s(540)
    assert budget == 1, (budget, source)
    assert "GQT_MAP_RENEW_BUDGET_S=0" in source
    monkeypatch.setenv(map_contract.ENV_MAP_RENEW_BUDGET_S, "-9")
    neg, _ = map_contract.resolve_renew_budget_s(540)
    assert neg == 1
    monkeypatch.setenv(map_contract.ENV_MAP_RENEW_BUDGET_S, "abc")
    derived, dsrc = map_contract.resolve_renew_budget_s(540)
    assert derived == 4 * 540, (derived, dsrc)
    assert "derived" in dsrc


def test_refresh_rejects_products_missing_verdict_table(tmp_path, monkeypatch):
    # B08-3a (b)：薄门面契约失败出口保留 `MapContractError`（保护意图：
    # 装填产物缺表/未守恒时以具名 MapContractError 失败而不返回坏图）
    from godot_qa_toolkit.attrmap import ledger_entry as le

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setattr(le, "freshness_state",
                        lambda r, *a, **k: {"present": True, "fresh": False})

    def _bad_map(*a, **k):
        raise MapContractError(
            "refresh produced a map without `test_verdicts` (table missing)")

    monkeypatch.setattr(le, "refresh_ledger", _bad_map)
    with pytest.raises(MapContractError) as ei:
        map_contract.refresh(str(tmp_path), ["prod.gd"])
    assert "refresh produced a map without" in str(ei.value), str(ei.value)
    assert "test_verdicts" in str(ei.value)


# ───────────────────────── map_read 只读正门 ─────────────────────────
def test_view_rejects_missing_map_with_named_error(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(MapContractError) as ei:
        map_read.view(str(empty))
    assert "no attribution map at the default location" in str(ei.value), \
        str(ei.value)


def test_view_rejects_stale_map(tmp_path):
    # B08-3a (a)：账本种子供面；内容漂移导致账本失配
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "stale_view", files={
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    (proj / "prod.gd").write_text("extends Node\n# drifted\n",
                                  encoding="utf-8")
    with pytest.raises(MapContractError) as ei:
        map_read.view(str(proj))
    assert "is not fresh" in str(ei.value), str(ei.value)
    assert "prod.gd" in str(ei.value)


# ───────────────────────── map_status 因素探测 ─────────────────────────
def test_status_flags_invalid_arm_edges_exposed(tmp_path):
    # B08-3a (b)：status 不读旧 JSON 臂边；invalid 臂边不出场由账本查询
    # `gherkin_face_for` consumption 门守住（即使盘上放毒化 invalid 臂旧图）
    from tests.support import ledger_seed as seed

    proj = _make_project(tmp_path)
    gut_rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                            "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [gut_rec])
    doc = _fresh_doc(proj)
    doc["arms"]["gherkin"] = {"test_to_lines": {"x": {}}}
    doc["arms_state"]["gherkin"] = {"state": "invalid",
                                    "invalid_reason": "new_failures"}
    _write_map(proj, doc)
    st = map_status.status(str(proj), ["prod.gd"])
    assert st.get("present") is True and st.get("fresh") is True, st
    assert isinstance(st.get("view"), map_view.MapView)
    assert "doc" not in vars(st["view"])


def test_status_reports_removed_feature_drift(tmp_path):
    # B08-3a (b)：账本 Gherkin 记录覆盖 feature_path；删 feature 文件 → 记录失配
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "f_removed", files={
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
        "addons/gqt_gherkin/features/demo.feature": "Feature: D\n  Scenario: s\n",
        "addons/gqt_gherkin/features/keep.feature": "Feature: K\n",
    }, features=())
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(proj)
    gut_rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                            "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    gh_rec = seed.make_rec(
        str(proj), "gherkin://feature/demo::s0",
        "res://addons/gqt_gherkin/features/demo.feature",
        {"prod.gd": [2]}, lane="test", arm="gherkin",
        feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    seed.seed_ledger(proj, [gut_rec, gh_rec])
    (proj / "addons" / "gqt_gherkin" / "features" / "demo.feature").unlink()
    st = map_status.status(str(proj), ["prod.gd"])
    assert st.get("fresh") is False, st
    assert st.get("factors") or st.get("mismatches")


# ───────────────────────── map_fresh 断言门 ─────────────────────────
def test_assert_map_fresh_accepts_mixed_valid_and_invalid_arms(tmp_path):
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms_state"]["gherkin"] = {"state": "invalid",
                                    "invalid_reason": "old"}
    map_fresh.assert_map_fresh(str(proj), doc, ["prod.gd"])


# ───────────────────────── map_view 视图断言/可执行红集 ────────────────
def test_executable_reds_excludes_gherkin_identities(tmp_path):
    # B08-3a (a)：账本种子供面（verdict_facts 只取 gut_full/test/probe 车道）
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "ex_reds", files={
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(proj)
    (proj / "addons" / "gqt_gherkin" / "features" / "demo.feature").write_text(
        "Feature: demo\n  Scenario: s0\n", encoding="utf-8")
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]},
                        verdict="red", classification="pre_existing")
    gh = seed.make_rec(
        str(proj), "gherkin://feature/demo::s0",
        "res://addons/gqt_gherkin/features/demo.feature",
        {"prod.gd": [2]}, lane="test", arm="gherkin",
        feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature",
        verdict="red")
    seed.seed_ledger(proj, [rec, gh])
    reds = map_view.MapView(str(proj)).executable_reds()
    assert "gherkin://feature/demo::s0" not in reds, reds
    assert "res://tests/unit/test_a.gd::t1" in reds, reds


def test_red_entry_missing_classification_defaults_to_new(tmp_path):
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "red_cls", files={
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]},
                        verdict="red", classification=None)
    seed.seed_ledger(proj, [rec])
    reds = map_view.MapView(str(proj)).executable_reds()
    assert reds["res://tests/unit/test_a.gd::t1"][0] == "new", reds


# ───────────────────────── map_decision 分类/失效面 ─────────────────────────
def test_classify_unchanged_content_is_content_new(tmp_path):
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    data = proj / "data.tres"
    data.write_text("[gd_resource]\n", encoding="utf-8")
    doc["production_content_sha256"] = {
        "data.tres": hashlib.sha256(data.read_bytes()).hexdigest()}
    classes = map_decision.classify_changes(proj, ["data.tres"], doc)
    assert classes["content_new"] == ["data.tres"], classes
    assert classes["content_changed"] == [], classes


def test_classify_prod_with_fn_edges_is_prod_changed(tmp_path):
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    arm = doc["arms"]["gut_full"]
    arm["file_to_tests"] = {}
    arm["file_to_scripts"] = {}
    arm["script_to_functions"] = {}
    arm["test_to_functions"] = {
        "res://tests/unit/test_a.gd::test_a": ["prod.gd::fn"]}
    classes = map_decision.classify_changes(proj, ["prod.gd"], doc)
    assert classes["prod_changed"] == ["prod.gd"], classes
    assert classes["prod_new"] == [], classes


def test_invalidation_feature_new_enters_feature_rerun():
    baseline = {"arms": {"gut_full": {}}, "feature_sha256": {}}
    classes = _classes(
        feature_new=["addons/gqt_gherkin/features/beta.feature"])
    inv = map_decision.compute_invalidation(
        Path("/nonexistent-root"), baseline, classes, None)
    assert "beta" in inv["feature_rerun"], inv


def test_invalidation_legacy_gherkin_arm_uses_test_to_lines(tmp_path):
    proj = _make_project(tmp_path)
    baseline = {
        "arms": {
            "gut_full": {},
            "gherkin": {
                "feature_to_lines": {},
                "test_to_lines": {
                    "gherkin://feature/alpha::s0": {"prod.gd": [1]}},
            },
        },
        "feature_sha256": {},
    }
    classes = _classes(prod_changed=["prod.gd"])
    inv = map_decision.compute_invalidation(proj, baseline, classes, None)
    assert "alpha" in inv["feature_rerun"], inv


def test_plan_invalid_gherkin_arm_is_not_inheritable(tmp_path):
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gherkin"] = {"feature_to_lines": {"demo": {}},
                              "test_to_lines": {}}
    doc["arms_state"]["gherkin"] = {"state": "invalid"}
    inputs, _extra = map_decision.build_increment_plan(
        proj, {"recipe_hash": doc.get("report_recipe_hash")}, doc, [], 0,
        renewal_due=False)
    assert inputs.feature_inheritable is False


def test_invalidation_prod_removed_uses_script_to_lines_lane(tmp_path):
    proj = _make_project(tmp_path)
    baseline = {"arms": {"gut_full": {
        "test_to_lines": {},
        "test_to_functions": {},
        "script_to_functions": {},
        "script_to_lines": {
            "res://tests/x/test_s.gd": {"prod.gd": [1]}},
    }}}
    classes = _classes(prod_removed=["prod.gd"])
    inv = map_decision.compute_invalidation(proj, baseline, classes, None)
    assert "test_s.gd" in inv["rerun"], inv


def test_non_gd_test_prefixed_file_not_in_test_lane(tmp_path):
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    (proj / "tests" / "unit" / "test_x.tscn").write_text(
        "[gd_scene]\n", encoding="utf-8")
    classes = map_decision.classify_changes(
        proj, ["tests/unit/test_x.tscn"], doc)
    assert classes["test_new"] == [], classes
    assert classes["test_changed"] == [], classes


# ───────────────────────── map_facts 事实谓词 ─────────────────────────
def test_arms_valid_zero_bundles_with_pairs_is_false():
    assert map_facts.arms_valid(
        {"gut_full": {"bundles": 0, "pairs": 5,  # pin: implementation-behavior: 零 bundle 非有效对照 arms 状态下探针已发 10 次
                      "probes_fired": 10}}) is False


def test_gherkin_feature_of_rejects_non_canonical_identity():
    assert map_facts.gherkin_feature_of(
        "res://tests/unit/test_a.gd::t1") is None
    assert map_facts.gherkin_feature_of(
        "gherkin://feature/alpha::s0") == "alpha"


# ───────────────────────── toolchain_face 工具链面 hash ─────────────────
def test_report_recipe_hash_tracks_godot_bin_target(tmp_path, monkeypatch):
    proj = _make_project(tmp_path)

    def _bin(name, version):
        p = tmp_path / name
        p.write_text(
            '#!/bin/sh\nif [ "$1" = "--version" ]; then '
            f'echo "{version}"; exit 0; fi\nexit 0\n', encoding="utf-8")
        p.chmod(0o755)
        return str(p)

    monkeypatch.setenv("GQT_GODOT_BIN", _bin("godot-a", "1.2.3-stable"))
    h1 = toolchain_face.current_report_recipe_hash(str(proj))
    monkeypatch.setenv("GQT_GODOT_BIN", _bin("godot-b", "4.5.6-stable"))
    h2 = toolchain_face.current_report_recipe_hash(str(proj))
    assert h1 and h2 and h1 != h2, (h1, h2)


# ───────────────────────── coverage mapping 投影/gherkin 披露 ─────────────
def test_gherkin_projection_lines_unions_script_lane():
    garm = {
        "test_to_lines": {"gherkin://feature/a::s0": {"prod.gd": [7]}},
        "script_to_lines": {"res://tests/x/test_s.gd": {"prod.gd": [3, 4]}},
    }
    assert cov_mapping.gherkin_projection_lines(garm, "prod.gd") == {3, 4, 7}
