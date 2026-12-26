"""SEE-1817：同名脚本删除的账本写回——幸存者不受牵连（回归钉）。

C3-R24/决策 16：删除按完整路径身份精确生效。PR #137 的账本写回把
``dropped_scripts``（完整 rel）收 basename 比较，同名碰撞下把幸存脚本
的指针清掉（heads 在场对账路径）或在首次迁移继承中漏继承（heads 缺席
路径），投影后幸存者判定与行边整体消失——真机面见
``test_c3r24_identity_lanes_see1651`` 两例真机矩阵用例；本文件以公开名
假项目把同一行为钉在快车道（零真引擎）。"""


from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_store as ls

from tests.unit.attribution_fixtures import install_recipe

A_IDENT = "res://tests/a/test_green.gd::test_sign_positive"
B_IDENT = "res://tests/b/test_green.gd::test_sign_positive"
RERUN_IDENT = "res://tests/unit/test_calc.gd::test_calc"
B_ENTRY = {"verdict": "red", "classification": "pre_existing",
           "script": "res://tests/b/test_green.gd"}


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    install_recipe(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    for rel in ("tests/a", "tests/b", "tests/unit"):
        d = proj / rel
        d.mkdir(parents=True)
    (proj / "tests" / "a" / "test_green.gd").write_text(
        "extends GutTest\nfunc test_sign_positive() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "b" / "test_green.gd").write_text(
        "extends GutTest\nfunc test_sign_positive() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_calc() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _arm(idents: dict) -> dict:
    t2l = {i: {"prod.gd": [3]} for i in idents}
    return {
        "tests": len(idents), "scripts": len(idents), "files": 1,
        "pairs": len(idents), "script_pairs": 0, "function_pairs": 0,
        "line_pairs": len(idents), "script_line_pairs": 0,
        "test_to_files": {i: ["prod.gd"] for i in idents},
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {r: [i] for i, r in
                          ((i, "prod.gd") for i in idents)},
        "file_to_scripts": {},
        "test_to_lines": t2l, "script_to_lines": {},
        "line_to_tests": {"prod.gd": {"3": sorted(idents)}},
    }


def _doc(idents: dict, verdicts: dict, *, inc: "dict | None" = None) -> dict:
    doc = {
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": _arm(idents)},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": len(idents),
                                    "probes_fired": 4, "vacuous": False}},
        "test_verdicts": dict(verdicts),
    }
    if inc is not None:
        doc["increment"] = inc
    return doc


def _before_doc() -> dict:
    verdicts = {A_IDENT: {"verdict": "green"}, B_IDENT: dict(B_ENTRY),
                RERUN_IDENT: {"verdict": "green"}}
    return _doc({A_IDENT, B_IDENT, RERUN_IDENT}, verdicts)


def _after_doc() -> dict:
    """删 a/ 后的增量产物：a 剔除、b 与 rerun 脚本保留（合并口径）。"""
    verdicts = {B_IDENT: dict(B_ENTRY), RERUN_IDENT: {"verdict": "green"}}
    inc = {"mode": "incremental", "rerun_scripts": ["test_calc.gd"],
           "dropped_scripts": ["tests/a/test_green.gd"],
           "rerun_executions": [], "gherkin_rerun_features": [],
           "gherkin_dropped_features": [], "increments_since_full": 1}
    return _doc({B_IDENT, RERUN_IDENT}, verdicts, inc=inc)


def _assert_survivor_intact(proj: Path) -> None:
    heads = ls.read_heads(str(proj))
    assert A_IDENT not in (heads.get("method_heads") or {}), \
        sorted(heads.get("method_heads") or {})
    assert B_IDENT in (heads.get("method_heads") or {}), \
        sorted(heads.get("method_heads") or {})
    doc_p = lp.project_legacy_doc(str(proj))
    table = doc_p.get("test_verdicts") or {}
    assert A_IDENT not in table, sorted(table)
    assert table.get(B_IDENT) == dict(B_ENTRY), table.get(B_IDENT)
    t2l = ((doc_p.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    assert A_IDENT not in t2l, sorted(t2l)
    assert t2l.get(B_IDENT) == {"prod.gd": [3]}, t2l.get(B_IDENT)


def test_same_name_delete_incremental_keeps_survivor(tmp_path):
    """heads 在场：删 a/ 的增量写回只剔 a 的指针，幸存者 b 判定与行边
    原样保留（投影判定 == 写回前文档条目，逐位）。"""
    proj = _proj(tmp_path / "heads-present")
    before = _before_doc()
    li.ingest_writeback(str(proj), None, before,
                        frozenset({"gut_full"}))
    doc2 = _after_doc()
    li.ingest_writeback(str(proj),
                        json.loads(json.dumps(before)), doc2,
                        frozenset())
    _assert_survivor_intact(proj)


def test_same_name_delete_first_migration_inherits_survivor(tmp_path):
    """heads 缺席（首次迁移）：删 a/ 的首次增量写回继承幸存者 b 的判定
    与行边，input 取写回前快照；同名不得挡住继承（H-6(b)）。"""
    proj = _proj(tmp_path / "first-migration")
    before = _before_doc()
    doc2 = _after_doc()
    li.ingest_writeback(str(proj), json.loads(json.dumps(before)),
                        doc2, frozenset())
    _assert_survivor_intact(proj)
