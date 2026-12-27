"""SEE-1805 §SPEC-010：覆盖轨独立（D7）——覆盖率、CRAP、变异的输入只
来自探针实测记录：声明边/静态未踩 preload/非 probe 对象不进投影与导出。

零真 Godot；只读消费既有公开投影面（coverlink / risk.formula）。"""


from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit import coverlink
from godot_qa_toolkit.risk.formula import crap_line_score

from tests.unit.attribution_fixtures import (
    install_recipe,
    pristine_recipe_hash,
    report_recipe_hash,
)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


IDENT = "res://tests/unit/test_a.gd::test_a"
SCRIPT = "res://tests/unit/test_a.gd"


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_c.gd").write_text(
        'extends GutTest\nconst P = preload("res://prod.gd")\n'
        "func test_c() -> void:\n\tpass\n", encoding="utf-8")
    return proj


def _tests_face_of(proj: Path) -> dict:
    return {str(p.relative_to(proj)): _sha(p)
            for p in sorted((proj / "tests").rglob("*.gd"))}


def _doc(proj: Path) -> dict:
    t2l = {IDENT: {"prod.gd": [2]}}
    s2l = {SCRIPT: {"prod.gd": [3]}}
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": report_recipe_hash(proj),
        "recipe_hash_pristine": pristine_recipe_hash(proj),
        "recipe_buildable": True,
        "project_root": str(proj),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": _sha(proj / "prod.gd")},
        "target_files": ["prod.gd"],
        "tests_face": _tests_face_of(proj),
        "instrumentable_lines": {"prod.gd": [2, 3, 4]},
        "production_content_sha256": {"prod.gd": _sha(proj / "prod.gd")},
        "feature_sha256": {},
        "arms": {"gut_full": {
            "tests": 1, "scripts": 1, "files": 1, "pairs": 1,
            "script_pairs": 1, "function_pairs": 1, "line_pairs": 1,
            "script_line_pairs": 1,
            "test_to_files": {IDENT: ["prod.gd"]},
            "test_to_functions": {IDENT: ["func_f"]},
            "script_to_files": {SCRIPT: ["prod.gd"]},
            "script_to_functions": {SCRIPT: []},
            "file_to_tests": {"prod.gd": [IDENT]},
            "file_to_scripts": {"prod.gd": [SCRIPT]},
            "test_to_lines": t2l, "script_to_lines": s2l,
            "line_to_tests": {"prod.gd": {"2": [IDENT]}}}},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 1, "probes_fired": 4,
                                    "vacuous": False}},
        "test_verdicts": {IDENT: {"verdict": "green"}},
        "identity_collisions": [],
        "notes": [],
    }


def _seed(tmp_path: Path):
    """探针记录覆盖 prod.gd:[2]；非 probe 记录宣称覆盖 [4]；声明依赖与
    静态未踩 preload 只作输入侧，不产生覆盖边。meta 携带真实执行证据
    （ingest_writeback 同形态：arms_state/file_sha256/快照面）。"""
    proj = _proj(tmp_path)
    doc = _doc(proj)
    probe = lk.make_record(
        str(proj), lane="test", arm="gut_full", identity=IDENT,
        script=SCRIPT, lines={"prod.gd": [2]},
        production_rels=["prod.gd"], functions=["func_f"])
    window = lk.make_record(
        str(proj), lane="script", arm="gut_full", identity=SCRIPT,
        script=SCRIPT, lines={"prod.gd": [3]},
        production_rels=["prod.gd"])
    ls.put_records(str(proj), [probe, window], meta_updates={
        k: doc[k] for k in ("arms_state", "file_sha256", "tests_face",
                            "production_content_sha256", "feature_sha256",
                            "report_recipe_hash", "recipe_hash_pristine",
                            "recipe_buildable")})
    ls.merge_heads(str(proj), {
        "instrumentable_lines": doc["instrumentable_lines"],
        "target_files": list(doc["target_files"])})
    derived = lk.make_record(
        str(proj), lane="test", arm="gut_full",
        identity="res://tests/unit/test_a.gd::test_ghost",
        script=SCRIPT, lines={"prod.gd": [4]}, production_rels=["prod.gd"])
    derived["source"] = "derived"
    ls.write_object(str(proj), derived)
    ls.merge_heads(str(proj), {"method_heads":
                               {derived["identity"]: derived["key"]}})
    ls.save_decl_deps(str(proj), {
        "res://tests/unit/test_b.gd": ["prod.gd"]})
    return proj, doc


def test_non_probe_declared_static_edges_excluded_from_projection(
        tmp_path):
    """非 probe 记录、声明边、静态未踩 preload 都不产生投影覆盖边。"""
    proj, _doc0 = _seed(tmp_path)
    proj_doc = lp.project_legacy_doc(str(proj))
    assert proj_doc is not None
    arm = proj_doc["arms"]["gut_full"]
    assert arm["line_to_tests"]["prod.gd"] == {"2": [IDENT]}, \
        "只有探针记录的边出场（derived 的行 4 与声明/静态无边）"
    assert arm["test_to_lines"] == {IDENT: {"prod.gd": [2]}}
    assert "test_ghost" not in proj_doc["test_verdicts"]
    assert arm["test_to_functions"] == {IDENT: ["func_f"]}


def test_exported_map_and_coverage_projection_probe_only(tmp_path,
                                                         monkeypatch):
    """导出图与 coverlink 投影只含探针覆盖行（derived 的 [4] 不入场）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj, _doc0 = _seed(tmp_path)
    out = lp.export_legacy_map(str(proj))
    assert out is not None
    doc = json.loads(Path(out).read_text(encoding="utf-8"))
    assert doc["arms"]["gut_full"]["line_to_tests"]["prod.gd"] == \
        {"2": [IDENT]}
    covered, why = coverlink.project_coverage_from_map(
        str(proj), doc, str(proj / "prod.gd"), [SCRIPT], "res://tests/",
        current_recipe_pristine=pristine_recipe_hash(proj),
        tests_face=_tests_face_of(proj), write_cache=False)
    assert covered is not None, why
    # 双车道并集（现行口径）：探针 test 车道 [2] ∪ 探针夹具窗口车道 [3]；
    # derived 宣称的行 4 不入场
    assert covered == {2, 3}, covered
    assert 4 not in covered


def test_crap_inputs_derive_only_from_probe_records(tmp_path, monkeypatch):
    """CRAP 输入：coverage 基数只来自探针记录（可插桩 3 行、探针覆盖 1
    行 → 1/3；行 4 属非 probe 宣称不得计入）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj, _doc0 = _seed(tmp_path)
    out = lp.export_legacy_map(str(proj))
    doc = json.loads(Path(out).read_text(encoding="utf-8"))
    covered, why = coverlink.project_coverage_from_map(
        str(proj), doc, str(proj / "prod.gd"), [SCRIPT], "res://tests/",
        current_recipe_pristine=pristine_recipe_hash(proj),
        tests_face=_tests_face_of(proj), write_cache=False)
    assert covered is not None, why
    instrumentable = doc["instrumentable_lines"]["prod.gd"]
    assert instrumentable == [2, 3, 4]
    ratio = len(covered) / len(instrumentable)
    assert ratio == pytest.approx(2 / 3), ratio
    assert crap_line_score(4, ratio) == crap_line_score(4, 2 / 3)
    assert crap_line_score(4, 1.0) != crap_line_score(4, ratio), \
        "若 derived 行 4 被计入 coverage，CRAP 值会改变"


def test_mutation_inputs_line_to_tests_and_functions_probe_only(
        tmp_path, monkeypatch):
    """变异输入面（line_to_tests / test_to_functions）只含探针边。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj, _doc0 = _seed(tmp_path)
    out = lp.export_legacy_map(str(proj))
    doc = json.loads(Path(out).read_text(encoding="utf-8"))
    arm = doc["arms"]["gut_full"]
    assert arm["line_to_tests"]["prod.gd"] == {"2": [IDENT]}
    assert arm["test_to_functions"] == {IDENT: ["func_f"]}
    assert arm["test_to_lines"][IDENT] == {"prod.gd": [2]}
    from godot_qa_toolkit.attrmap import map_view

    v = map_view.MapView(str(proj), doc)
    assert v.executable_reds() == {}
    assert v.projection_inputs("prod.gd") == [2, 3, 4]
