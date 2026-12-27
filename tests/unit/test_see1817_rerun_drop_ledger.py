"""SEE-1817：重跑/删除身份的账本写回判别钉（Harden 补强）。

Tidy 披露 ``_inherited_line_records`` 的 ``:733``/``:736``（Gherkin 臂
首次迁移的重跑与删除分支）快车道未覆盖；GUT ``_heads_reconcile._one``
的重跑补建分支在 §SPEC-007 选择集内无判别。本文件以公开名假项目（零真
引擎）钉三条行为：
- Gherkin 首次迁移：重跑 feature 身份不继承（§SPEC-016 整体换出）、
  已删 feature 身份不继承，其余身份判定与行边原样继承；
- GUT heads 在场：重跑且零探针事实的身份经旧指针对账补 ``lines={}``
  替换（判定取产物 verdicts，没有就绿），不滞留旧行。"""


from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.gherkin.compile import build_ir

from tests.unit.attribution_fixtures import install_recipe

DEMO_FEATURE_REL = "addons/gqt_gherkin/features/demo.feature"
OTHER_FEATURE_REL = "addons/gqt_gherkin/features/other.feature"


def _gherkin_ident(proj: Path, feature_rel: str) -> str:
    """决策 19：身份 = `gherkin://feature/<key>::<test_name>`，第二段
    取公开 ``build_ir`` 的真实编译产物（attribution 规范身份同形），
    不手写合成。"""
    text = (proj / feature_rel).read_text(encoding="utf-8")
    ir = build_ir(text, feature_rel)
    return "gherkin://feature/" + Path(feature_rel).stem + "::" + \
        ir["cases"][0]["test_name"]
RERUN_IDENT = "res://tests/unit/test_zero.gd::test_zero"
KEEP_IDENT = "res://tests/unit/test_keep.gd::test_keep"
KEEP_ENTRY = {"verdict": "red", "classification": "pre_existing",
              "script": "res://tests/unit/test_keep.gd"}
OTHER_ENTRY = {"verdict": "red", "classification": "pre_existing",
               "script": "res://addons/gqt_gherkin/features/other.feature"}


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    install_recipe(proj)
    feats = proj / "addons" / "gqt_gherkin" / "features"
    (feats / "other.feature").write_text(
        "Feature: G\n  Scenario: t\n    Then hp is 1\n", encoding="utf-8")
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_zero.gd").write_text(
        "extends GutTest\nfunc test_zero() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_keep.gd").write_text(
        "extends GutTest\nfunc test_keep() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _arm(lines_by_ident: dict) -> dict:
    t2l = dict(lines_by_ident)
    l2t: dict = {}
    for ident, by_rel in t2l.items():
        for rel, values in by_rel.items():
            for ln in values:
                l2t.setdefault(rel, {}).setdefault(str(ln), []) \
                    .append(ident)
    return {
        "tests": len(t2l), "scripts": 0, "files": 1,
        "pairs": len(t2l), "script_pairs": 0, "function_pairs": 0,
        "line_pairs": len(t2l), "script_line_pairs": 0,
        "test_to_files": {i: ["prod.gd"] for i in t2l},
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {"prod.gd": sorted(t2l)},
        "file_to_scripts": {},
        "test_to_lines": t2l, "script_to_lines": {},
        "line_to_tests": l2t,
    }


def _gh_before_doc(demo_ident: str, other_ident: str) -> dict:
    return {
        "schema_version": "test-attribution/7",
        "arms": {
            "gut_full": {},
            "gherkin": _arm({demo_ident: {"prod.gd": [3]},
                             other_ident: {"prod.gd": [5]}}),
        },
        "arms_state": {
            "gut_full": {"state": "valid", "bundles": 1, "pairs": 0,
                         "probes_fired": 0, "vacuous": True},
            "gherkin": {"state": "valid", "bundles": 1, "pairs": 2,
                        "probes_fired": 4, "vacuous": False},
        },
        "test_verdicts": {demo_ident: {"verdict": "green"},
                          other_ident: dict(OTHER_ENTRY)},
    }


def _gh_after_doc(*, rerun=(), dropped=()) -> dict:
    """重跑/删除落 ``increment``，行表与 verdicts 全空（零探针事实）。"""
    inc = {"mode": "incremental", "rerun_scripts": [],
           "dropped_scripts": [], "rerun_executions": [],
           "gherkin_rerun_features": list(rerun),
           "gherkin_dropped_features": list(dropped),
           "increments_since_full": 1}
    return {
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": {}, "gherkin": _arm({})},
        "arms_state": {
            "gut_full": {"state": "valid", "bundles": 1, "pairs": 0,
                         "probes_fired": 0, "vacuous": True},
            "gherkin": {"state": "valid", "bundles": 1, "pairs": 0,
                        "probes_fired": 0, "vacuous": True},
        },
        "test_verdicts": {},
        "increment": inc,
    }


def _assert_gherkin_faces(proj: Path, demo_ident: str,
                          other_ident: str) -> None:
    doc_p = lp.project_legacy_doc(str(proj))
    gh_t2l = ((doc_p.get("arms") or {}).get("gherkin") or {}) \
        .get("test_to_lines") or {}
    assert demo_ident not in gh_t2l, sorted(gh_t2l)
    assert gh_t2l.get(other_ident) == {"prod.gd": [5]}, gh_t2l
    table = doc_p.get("test_verdicts") or {}
    assert demo_ident not in table, sorted(table)
    assert table.get(other_ident) == dict(OTHER_ENTRY), \
        table.get(other_ident)


def test_gherkin_first_migration_rerun_feature_not_inherited(tmp_path):
    """首次迁移：重跑 feature（零探针事实）身份不继承（§SPEC-016 整体
    换出），其余身份判定与行边原样继承（H-6(b)）。"""
    proj = _proj(tmp_path / "gh-rerun")
    demo_ident = _gherkin_ident(proj, DEMO_FEATURE_REL)
    other_ident = _gherkin_ident(proj, OTHER_FEATURE_REL)
    before = json.loads(json.dumps(
        _gh_before_doc(demo_ident, other_ident)))
    li.ingest_writeback(str(proj), before,
                        _gh_after_doc(rerun=("demo",)), frozenset())
    _assert_gherkin_faces(proj, demo_ident, other_ident)


def test_gherkin_first_migration_dropped_feature_not_inherited(tmp_path):
    """首次迁移：已删 feature 身份不继承（按 feature 键精确生效），
    其余身份判定与行边原样继承（H-6(b)）。"""
    proj = _proj(tmp_path / "gh-dropped")
    demo_ident = _gherkin_ident(proj, DEMO_FEATURE_REL)
    other_ident = _gherkin_ident(proj, OTHER_FEATURE_REL)
    before = json.loads(json.dumps(
        _gh_before_doc(demo_ident, other_ident)))
    li.ingest_writeback(str(proj), before,
                        _gh_after_doc(dropped=("demo",)), frozenset())
    _assert_gherkin_faces(proj, demo_ident, other_ident)


def _gut_before_doc() -> dict:
    return {
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": _arm({RERUN_IDENT: {"prod.gd": [3]},
                                   KEEP_IDENT: {"prod.gd": [5]}})},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 2, "probes_fired": 4,
                                    "vacuous": False}},
        "test_verdicts": {RERUN_IDENT: {"verdict": "green"},
                          KEEP_IDENT: dict(KEEP_ENTRY)},
    }


def _gut_after_doc() -> dict:
    """重跑 test_zero.gd，行表与 verdicts 均零探针事实（S5b 形态）；
    执行账在场（真实零探针命中运行会留 rerun_executions 记录）。"""
    inc = {"mode": "incremental",
           "rerun_scripts": ["tests/unit/test_zero.gd"],
           "dropped_scripts": [],
           "rerun_executions": [
               {"script": "tests/unit/test_zero.gd", "rc": 0,
                "evidence": {
                    "executed": ["res://tests/unit/test_zero.gd"],
                    "pairs": [["res://tests/unit/test_zero.gd",
                               "test_zero"]],
                    "failing": []}}],
           "gherkin_rerun_features": [], "gherkin_dropped_features": [],
           "increments_since_full": 1}
    return {
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": _arm({})},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 0, "probes_fired": 0,
                                    "vacuous": True}},
        "test_verdicts": {},
        "increment": inc,
    }


def test_gut_incremental_rerun_zero_fact_replaces_pointer(tmp_path):
    """heads 在场：重跑且零探针事实的身份经旧指针对账补 ``lines={}``
    替换（判定取产物 verdicts，没有就绿），不滞留旧行；未重跑身份的
    判定与行边不动（H-6(d)）。"""
    proj = _proj(tmp_path / "gut-rerun-zero")
    before = json.loads(json.dumps(_gut_before_doc()))
    li.ingest_writeback(str(proj), None, before, frozenset({"gut_full"}))
    li.ingest_writeback(str(proj), before, _gut_after_doc(), frozenset())
    heads = ls.read_heads(str(proj))
    assert RERUN_IDENT in (heads.get("method_heads") or {}), \
        sorted(heads.get("method_heads") or {})
    assert RERUN_IDENT not in (heads.get("script_heads") or {}), \
        sorted(heads.get("script_heads") or {})
    assert KEEP_IDENT in (heads.get("method_heads") or {}), \
        sorted(heads.get("method_heads") or {})
    doc_p = lp.project_legacy_doc(str(proj))
    t2l = ((doc_p.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    assert RERUN_IDENT not in t2l, sorted(t2l)
    assert t2l.get(KEEP_IDENT) == {"prod.gd": [5]}, t2l.get(KEEP_IDENT)
    table = doc_p.get("test_verdicts") or {}
    assert RERUN_IDENT not in table, sorted(table)
    assert table.get(KEEP_IDENT) == dict(KEEP_ENTRY), \
        table.get(KEEP_IDENT)


def test_planned_rerun_without_exec_evidence_keeps_old_pointer(tmp_path):
    """对照边界（防洗白裁定）：计划列了重跑（rerun_scripts）但执行账为空
    （rerun_executions=[]）→ 不算跑过，旧指针不动、不补 lines={} 洗白；
    KEEP_IDENT 原行边保持原样。与上条「有执行账的零探针重跑清旧行」
    并排锁死两条契约。"""
    proj = _proj(tmp_path / "gut-rerun-no-ev")
    before = json.loads(json.dumps(_gut_before_doc()))
    li.ingest_writeback(str(proj), None, before, frozenset({"gut_full"}))
    after = _gut_after_doc()
    after["increment"]["rerun_executions"] = []
    li.ingest_writeback(str(proj), before, after, frozenset())
    doc_p = lp.project_legacy_doc(str(proj))
    t2l = ((doc_p.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    assert t2l.get(RERUN_IDENT) == {"prod.gd": [3]}, t2l.get(RERUN_IDENT)
    assert t2l.get(KEEP_IDENT) == {"prod.gd": [5]}, t2l.get(KEEP_IDENT)
