"""SEE-1631 C1：gherkin 归属的消费面与增量语义判据。

§SPEC-004/005：mutation 选面披露 gherkin 命中与消费方式；coverage 投影
在含 gherkin 边的 map 上行集/百分比 parity；增量续新——纯测试脚本变更
时 gherkin 边原样保留（身份稳定、不静默清空），生产/feature 变更触发
具名全脸回退（重绑、不交付半成品）。
"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

import tests.unit.attribution_fixtures as attribution_fixtures

from tests.unit.attribution_fixtures import install_recipe, line_facts_map


# --------------------------------------------------------------------------
# §SPEC-005：选面/投影消费含 gherkin 边的 map——parity + 具名披露
# --------------------------------------------------------------------------

def _seed_project(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
        encoding="utf-8")
    install_recipe(tmp_path)


def _doc_with_gherkin(tmp_path: Path, target_rel: str):
    """纯账本种子（B07a：mapping 测试用——零旧图文件写出）：GUT 探针记录
    行 5 + Gherkin 探针记录行 7 + meta.arms_state.gherkin valid。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    _seed_project(tmp_path)
    gut_facts = {"test_a.gd::test_x": {target_rel: [5]}}
    map_file = line_facts_map(tmp_path, gut_facts, instrumentable={
        target_rel: [5, 6, 7, 8]})
    root_s = str(tmp_path)
    ls.put_records(root_s, [ls.make_record(
        root_s, lane="test", arm="gherkin",
        identity="gherkin://feature/alpha::s0_01",
        script="res://addons/gqt_gherkin/features/alpha.feature",
        lines={target_rel: [7]}, verdict="green",
        feature_key="alpha",
        feature_path="addons/gqt_gherkin/features/alpha.feature")],
        meta_updates={"arms_state": {
            "gut_full": {"state": "valid", "invalid_reason": None,
                         "bundles": 1, "pairs": 1, "probes_fired": 640,
                         "vacuous": False},
            "gherkin": {"state": "valid", "invalid_reason": None,
                        "bundles": 1, "pairs": 1,
                        "probes_fired": 9, "vacuous": False}}})
    return map_file, {"source": "ledger"}


def _legacy_doc_with_gherkin(tmp_path: Path, target_rel: str):
    """B08 truth_select 测试专用过渡旧图种子（消费方 B08 才切账本）。"""
    gut_facts = {"test_a.gd::test_x": {target_rel: [5]}}
    gher_facts = {"gherkin://feature/alpha::s0_01": {target_rel: [7]}}
    from godot_qa_toolkit.attrmap import ledger_projection as lp, map_source as ams

    line_facts_map(tmp_path, gut_facts, instrumentable={
        target_rel: [5, 6, 7, 8]})
    doc = lp.project_legacy_doc(str(tmp_path))
    map_file = ams.default_map_path(tmp_path)
    garm = {"arm": "gherkin", "tests": 1, "scripts": 0, "files": 1,
            "pairs": 1, "script_pairs": 0, "function_pairs": 0,
            "line_pairs": 1, "script_line_pairs": 0,
            "test_to_files": {"gherkin://feature/alpha::s0_01":
                              [target_rel]},
            "script_to_files": {}, "test_to_functions": {},
            "script_to_functions": {},
            "file_to_tests": {target_rel: ["gherkin://feature/alpha::s0_01"]},
            "file_to_scripts": {},
            "test_to_lines": gher_facts, "script_to_lines": {},
            "line_to_tests": {target_rel: {"7":
                                           ["gherkin://feature/alpha::s0_01"]}},
            "feature_to_lines": {"alpha": {target_rel: [7]}},
            "line_to_features": {target_rel: {"7": ["alpha"]}},
            "gherkin_scenarios": {"gherkin://feature/alpha::s0_01": {
                "feature_key": "alpha", "scenario": "s",
                "scenario_line": 3, "test_name": "s0_01"}},
            "gherkin_unmapped_identities": 0}
    doc["arms"]["gherkin"] = garm
    doc["arms_state"]["gherkin"] = {"state": "valid", "invalid_reason": None,
                                    "bundles": 1, "pairs": 1,
                                    "probes_fired": 9, "vacuous": False}
    Path(map_file).write_text(json.dumps(doc), encoding="utf-8")
    return map_file, doc


def test_projection_parity_with_gherkin_edges(tmp_path):
    """投影行集/百分比与单一真源（gut_full 投影）parity——gherkin 边在场
    不得改变覆盖答案。"""
    from godot_qa_toolkit.coverage.mapping import project_file_coverage

    target = tmp_path / "prod.gd"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("extends Node\nfunc a() -> void:\n\tpass\n",
                      encoding="utf-8")
    rel = "prod.gd"
    map_file, doc = _doc_with_gherkin(tmp_path, rel)
    out = project_file_coverage(str(tmp_path), str(target))
    # 行集 parity：仅 gut_full 车道进入 covered（行 5），gherkin 行 7
    # 披露但不并入
    assert 5 in out["covered_lines"]
    assert 7 not in out["covered_lines"]
    assert out["coverage_percent"] == round(100.0 * 1 / 4, 2)


def test_projection_discloses_gherkin_only_lines(tmp_path):
    from godot_qa_toolkit.coverage.mapping import project_file_coverage

    target = tmp_path / "prod.gd"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("extends Node\nfunc a() -> void:\n\tpass\n",
                      encoding="utf-8")
    rel = "prod.gd"
    _map_file, _doc = _doc_with_gherkin(tmp_path, rel)
    out = project_file_coverage(str(tmp_path), str(target))
    g = out.get("gherkin") or {}
    assert sorted(g.get("gherkin_only_lines") or []) == [7]
    assert g.get("covered_lines") == [7]
    assert "disclosed" in str(g.get("consumption"))


def test_resolve_selection_discloses_gherkin_overlap(tmp_path):
    """B08-1 等价适配：供面改账本 gherkin 记录（_doc_with_gherkin）。"""
    from godot_qa_toolkit.mutation.truth_select import resolve_selection

    target = tmp_path / "prod.gd"
    target.write_text("extends Node\nfunc a() -> void:\n\tpass\n",
                      encoding="utf-8")
    rel = "prod.gd"
    _map_file, _doc = _doc_with_gherkin(tmp_path, rel)
    sel = resolve_selection(str(tmp_path), str(target))
    g = sel.get("gherkin")
    assert g is not None
    assert "alpha" in (g.get("feature_keys") or [])
    assert 7 in (g.get("lines") or [])
    assert "gut" in str(g.get("consumption")).lower()


def test_resolve_selection_no_gherkin_block_when_absent(tmp_path):
    """无 gherkin 臂（旧形态/暂停产物）→ 披露块缺席（形状零变化）。
    B08-1 等价适配：账本供面 + 摘除 gherkin 臂状态与 feature 登记
    （merge_heads meta 整键替换，需自合并历史）。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.mutation.truth_select import resolve_selection

    target = tmp_path / "prod.gd"
    target.write_text("extends Node\nfunc a() -> void:\n\tpass\n",
                      encoding="utf-8")
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "tests" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
        encoding="utf-8")
    install_recipe(tmp_path)
    line_facts_map(tmp_path, {"res://tests/test_a.gd::test_x":
                              {"prod.gd": [5]}},
                   instrumentable={"prod.gd": [5, 6]})
    root_s = str(tmp_path)
    # B08-1：账本供面后摘除 demo.feature（install_recipe 带出）——磁盘
    # 无 feature → M 判据零 gherkin 期望；账本无 gherkin 记录 →
    # gherkin_face_for 以「无 gherkin 记录行」路径返回 None（披露块缺席
    # 语义与旧形态一致）。known-shas 豁免要求 gherkin 臂 valid（非 valid
    # 不豁免），故不能走 meta 摘除路线。
    (tmp_path / "addons" / "gqt_gherkin" / "features" / "demo.feature") \
        .unlink()
    del ls
    sel = resolve_selection(str(tmp_path), str(target))
    assert sel.get("gherkin") is None


# --------------------------------------------------------------------------
# §SPEC-004：增量——feature 分类、失效面、具名回退、gherkin 边不静默清空
# --------------------------------------------------------------------------

def _baseline_doc(tmp_path: Path) -> dict:
    from godot_qa_toolkit.measurement.recipe import build_recipe, recipe_hash
    from godot_qa_toolkit.measurement.attribution import ATTRIBUTION_SCHEMA

    install_recipe(tmp_path)
    recipe, error = build_recipe(tmp_path)
    assert error is None
    raw = recipe_hash({k: v for k, v in recipe.items() if k != "recipe_hash"})
    pristine = attribution_fixtures.pristine_recipe_hash(tmp_path)
    gher_ident = "gherkin://feature/alpha::s0_01"
    return {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(tmp_path),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": "x"},
        "target_files": ["prod.gd"],
        "tests_face": {}, "instrumentable_lines": {"prod.gd": [5]},
        "arms": {
            "gut_full": {"test_to_files": {}, "script_to_files": {},
                         "tests": 0, "scripts": 0, "files": 0, "pairs": 0,
                         "function_pairs": 0, "test_to_functions": {},
                         "script_to_functions": {}, "file_to_tests": {},
                         "file_to_scripts": {}, "line_pairs": 0,
                         "script_line_pairs": 0, "test_to_lines": {},
                         "script_to_lines": {}, "line_to_tests": {}},
            "gherkin": {
                "test_to_lines": {gher_ident: {"prod.gd": [7]}},
                "script_to_lines": {},
                "test_to_files": {gher_ident: ["prod.gd"]},
                "file_to_tests": {"prod.gd": [gher_ident]},
                "line_to_tests": {"prod.gd": {"7": [gher_ident]}},
                "feature_to_lines": {"alpha": {"prod.gd": [7]}},
                "line_to_features": {"prod.gd": {"7": ["alpha"]}},
                "gherkin_scenarios": {gher_ident: {
                    "feature_key": "alpha", "scenario": "s",
                    "scenario_line": 3, "test_name": "s0_01"}},
                "gherkin_unmapped_identities": 0},
        },
        "arms_state": {
            "gut_full": {"state": "valid", "bundles": 1, "pairs": 0,
                         "probes_fired": 5, "vacuous": False},
            "gherkin": {"state": "valid", "bundles": 1, "pairs": 1,
                        "probes_fired": 9, "vacuous": False}},
        "notes": [],
    }


def test_classify_feature_change_known_key(tmp_path):
    from godot_qa_toolkit.measurement.increment import classify_changes

    feat = tmp_path / "addons" / "gqt_gherkin" / "features" / "alpha.feature"
    feat.parent.mkdir(parents=True, exist_ok=True)
    feat.write_text("Feature: alpha\n", encoding="utf-8")
    baseline = _baseline_doc(tmp_path)
    out = classify_changes(tmp_path, [str(feat)], baseline)
    assert out["feature_changed"] == ["addons/gqt_gherkin/features/"
                                      "alpha.feature"]
    assert out["unknown"] == []


def test_classify_feature_new_key(tmp_path):
    from godot_qa_toolkit.measurement.increment import classify_changes

    feat = tmp_path / "addons" / "gqt_gherkin" / "features" / "beta.feature"
    feat.parent.mkdir(parents=True, exist_ok=True)
    feat.write_text("Feature: beta\n", encoding="utf-8")
    baseline = _baseline_doc(tmp_path)
    out = classify_changes(tmp_path, [str(feat)], baseline)
    assert out["feature_new"] and not out["unknown"]


def test_classify_feature_removed(tmp_path):
    from godot_qa_toolkit.measurement.increment import classify_changes

    baseline = _baseline_doc(tmp_path)
    out = classify_changes(
        tmp_path, ["addons/gqt_gherkin/features/alpha.feature"], baseline)
    assert out["feature_removed"] == ["addons/gqt_gherkin/features/"
                                      "alpha.feature"]


def test_invalidation_reruns_gherkin_touching_features(tmp_path):
    from godot_qa_toolkit.measurement.increment import (
        classify_changes,
        compute_invalidation,
    )

    baseline = _baseline_doc(tmp_path)
    # prod.gd 必须可分类为 prod 变更：给它基线 gut 边（file_to_tests）
    baseline["arms"]["gut_full"]["file_to_tests"] = {"prod.gd": []}
    (tmp_path / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    classes = classify_changes(tmp_path, ["prod.gd"], baseline)
    assert classes["prod_changed"] == ["prod.gd"]
    inv = compute_invalidation(tmp_path, baseline, classes, None)
    assert "alpha" in inv["feature_rerun"]


def test_feature_invalidation_takes_incremental_path(tmp_path):
    """SEE-1631 §SPEC-016（Owner 裁决）：feature 失效面不再一刀切整臂
    回退——低于 gherkin 比例上限时走增量；新增 feature 也不再触发整臂
    回退（并入重跑面）。（C3-R32 §1.4：仲裁在计划层——`decide` 对
    低面 feature 重跑给 rerun 动作，形参面收窄不改语义。）"""
    from godot_qa_toolkit.map_plan import (
        ArmPlan, FactorReport, PlanInputs, decide,
    )

    for rerun in (("alpha",), ("beta",)):
        plan = decide(FactorReport(True, ()),
                      PlanInputs(feature_rerun=rerun))
        assert plan.would_refresh == "increment", rerun
        assert plan.feature.action == "rerun", rerun
        assert plan.gut.action == "keep", rerun
    empty = decide(FactorReport(True, ()), PlanInputs())
    assert empty.would_refresh is None
    assert empty.feature.action == "keep"


def test_increment_artifact_carries_gherkin_arm(tmp_path):
    """纯测试脚本变更（无生产/feature 变更）：gherkin 臂原样保留进产物，
    不因增量被静默清空（§SPEC-004）。"""
    from godot_qa_toolkit.measurement.increment import (
        _build_increment_artifact,
    )

    baseline = _baseline_doc(tmp_path)
    merged = dict(baseline["arms"]["gut_full"])
    artifact = _build_increment_artifact(
        baseline, merged, {"recipe_hash": baseline["report_recipe_hash"]},
        tmp_path, {"prod_changed": [], "prod_new": [], "prod_removed": [],
                   "test_changed": ["tests/test_a.gd"], "test_new": [],
                   "test_removed": [], "feature_changed": [], "feature_new":
                   [], "feature_removed": [], "unknown": []},
        ["test_a"], {"rerun": {"test_a"}, "dropped": set(),
                     "feature_rerun": set(), "sources": {}},
        0, 1.0, [])
    arms = artifact.get("arms") or {}
    assert "gut_full" in arms
    assert (arms.get("gherkin") or {}).get("feature_to_lines") == \
        {"alpha": {"prod.gd": [7]}}
    assert artifact["arms_state"]["gherkin"]["pairs"] == 1
