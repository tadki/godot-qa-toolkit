"""SEE-1610 test 级筛选共享夹具（自 test_see1610_impl_test_filter 迁出，
S4：测试模块不得互相 import）。"""


from __future__ import annotations

import tests.unit.attribution_fixtures as attribution_fixtures

_SRC_LOOP = ("extends RefCounted\n\nfunc add(a, b):\n\treturn a + b\n\n"
             "func sub(a, b):\n\treturn a - b\n\nfunc mul(a, b):\n"
             "\treturn a * b\n\nfunc div(a, b):\n\treturn a / b\n")


def _fixture_project(tmp_path):
    from tests.unit.attribution_fixtures import install_recipe
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    for name, fn in (("test_a.gd", "t1"), ("test_b.gd", "t2")):
        (proj / "tests" / "unit" / name).write_text(
            f"extends GutTest\nfunc {fn}() -> void:\n\tpass\n", encoding="utf-8")
    target = proj / "calc.gd"
    target.write_text(_SRC_LOOP, encoding="utf-8")
    install_recipe(proj)
    return proj, target


def _feature_sha_1610(proj):
    """feature 指纹按目录实算（无 features 目录 → 空表，契约形状仍成立）。"""
    import hashlib

    feats = proj / "addons" / "gqt_gherkin" / "features"
    if not feats.is_dir():
        return {}
    return {p.stem.replace("-", "_"):
            hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(feats.glob("*.feature"))}


def _write_line_map_1610(proj, target):
    """行事实 /6 映射：4/7→test_a、7 兼 test_b、10→test_b；script 车道
    test_b 触达行 10；unattributed_files 含目标仅作选面不变性对照
    （D1 回退：名单不再触发整文件面，无 scope 键）。"""
    import hashlib
    import json
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, err = build_recipe(proj)
    assert err is None, err
    # C3-R23（R1）：夹具携带真实注入域存储哈希（工具链面进新鲜判定）
    raw = attribution_fixtures.report_recipe_hash(proj)
    pristine = attribution_fixtures.pristine_recipe_hash(proj)
    rel = str(target.resolve().relative_to(proj.resolve()))
    line_to_tests = {4: ["test_a.gd::t1"],
                     7: ["test_a.gd::t1", "test_b.gd::t2"],
                     10: ["test_b.gd::t2"]}
    test_to_lines: dict[str, dict[str, list[int]]] = {}
    for ln, ids in line_to_tests.items():
        for ident in ids:
            test_to_lines.setdefault(ident, {}).setdefault(rel, []).append(ln)
    face = {str(p.relative_to(proj)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((proj / "tests").rglob("*.gd"))}
    arm = {
        "test_to_files": {i: [rel] for i in test_to_lines},
        "test_to_functions": {}, "script_to_files": {}, "script_to_functions": {},
        "file_to_tests": {rel: sorted(test_to_lines)}, "file_to_scripts": {},
        "test_to_lines": {i: {rel: sorted(v)} for i, v in test_to_lines.items()},
        "script_to_lines": {"test_b.gd": {rel: [10]}},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in line_to_tests.items()}},
        "unattributed_files": [rel],
    }
    doc = {"schema_version": "test-attribution/7",
           "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
           "project_root": str(proj), "identity": "res://script::test_name",
           "causal": {"enabled": False},
           "file_sha256": {rel: hashlib.sha256(
               target.read_bytes()).hexdigest()},
           "target_files": [rel], "tests_face": face,
           "instrumentable_lines": {rel: list(range(1, 14))},
           "arms": {"gut_full": arm},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1}},
           "notes": [],
           # C3-R20 迁移（B）：契约认可的地图带判定表与 feature 指纹
           "test_verdicts": {i: {"verdict": "green",
                                 "classification": "pre_existing"}
                             for i in test_to_lines},
           "feature_sha256": _feature_sha_1610(proj)}
    out = proj / ".qa-cache" / "attribution-map.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(out)


def _seed_line_ledger_1610(proj, target):
    """B08-1 等价适配：与 `_write_line_map_1610` 同一行事实的账本种子——
    4/7→test_a、7 兼 test_b、10→test_b；script 车道 test_b 触达行 10。
    返回账本标识路径（选面信封 mapping.path 填充用）。"""
    from tests.unit.attribution_fixtures import line_facts_map

    rel = str(target.resolve().relative_to(proj.resolve()))
    line_facts_map(
        proj,
        {"test_a.gd::t1": {rel: [4, 7]},
         "test_b.gd::t2": {rel: [7, 10]}},
        instrumentable={rel: list(range(1, 14))},
        script_facts={"res://tests/unit/test_b.gd": {rel: [10]}})
    return str(proj / ".qa-cache" / "ledger-v1")
