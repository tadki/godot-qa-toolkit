"""SEE-1807 §SPEC-002：删 `.gd` 三类选测并集与插桩差集排除已删文件。

按裁定附件 C2：本批聚焦 `select_tests` 与 `compute_instrument_targets`
（`put_records` 预置 + 公开原语），不断言 B05 才接通的 `map_contract.refresh`
端到端续新闭环。记录 `lines`/`input_files` 清理用公开原语
`ledger_key.remove_rel_data_from_records` 验证，其它文件数据保留作正向对照。
"""

from __future__ import annotations

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls

from tests.support import ledger_seed as seed


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


IDENT_COV = "res://tests/unit/test_cov.gd::test_a"
IDENT_CODE = "res://tests/unit/test_code.gd::test_a"
IDENT_DIRECT = "res://tests/unit/test_direct.gd::test_a"


def _project_and_seed(tmp_path, *, delete=True):
    proj = seed.make_project(tmp_path, files={
        "deleted_prod.gd": seed.node_src(),
        "keep_prod.gd": seed.node_src(),
        "consumer_code.gd": seed.node_src(preloads=["deleted_prod.gd"]),
        "tests/unit/test_cov.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_code.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_via_code.gd": seed.gut_src(
            ["test_a"], preloads=["consumer_code.gd"]),
        "tests/unit/test_direct.gd": seed.gut_src(
            ["test_a"], preloads=["deleted_prod.gd"]),
        "tests/unit/test_unrelated.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    recs = [
        seed.make_rec(root, IDENT_COV, "res://tests/unit/test_cov.gd",
                      {"deleted_prod.gd": [2], "keep_prod.gd": [5]}),
        seed.make_rec(root, IDENT_CODE, "res://tests/unit/test_code.gd",
                      {"consumer_code.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_unrelated.gd::test_a",
                      "res://tests/unit/test_unrelated.gd",
                      {"keep_prod.gd": [9]}),
    ]
    seed.seed_ledger(proj, recs)
    if delete:
        (proj / "deleted_prod.gd").unlink()
    return proj, root


def test_removed_prod_three_tracks_all_present(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    out = le.select_tests(root, ["deleted_prod.gd"])
    scripts = set(out["scripts"])
    # ① 上次覆盖过它的记录脚本
    assert "res://tests/unit/test_cov.gd" in scripts
    # ② 引用了它的代码的测试（覆盖引用代码的记录测试与穿透测试）
    assert "res://tests/unit/test_code.gd" in scripts
    assert "res://tests/unit/test_via_code.gd" in scripts
    # ③ 直接引用它的测试
    assert "res://tests/unit/test_direct.gd" in scripts
    assert "record" in out["sources"]["res://tests/unit/test_cov.gd"]
    assert "static" in out["sources"]["res://tests/unit/test_direct.gd"]
    assert "res://tests/unit/test_unrelated.gd" not in scripts


def test_removed_prod_exact_expected_union_on_controlled_tree(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    out = le.select_tests(root, changed_files=["deleted_prod.gd"],
                          include_static=True, include_declared=False)
    assert set(out["scripts"]) == {
        "res://tests/unit/test_cov.gd",
        "res://tests/unit/test_code.gd",
        "res://tests/unit/test_via_code.gd",
        "res://tests/unit/test_direct.gd",
    }
    assert "res://deleted_prod.gd" not in out["scripts"]


def test_removed_prod_not_in_instrument_targets(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    assert lsel.compute_instrument_targets(root, ["deleted_prod.gd"]) == []
    both = lsel.compute_instrument_targets(
        root, ["deleted_prod.gd", "keep_prod.gd"])
    assert both == ["keep_prod.gd"]


def test_removed_prod_lines_and_inputs_cleaned_keep_other_rel(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    updated = lk.remove_rel_data_from_records(root, "deleted_prod.gd")
    assert updated, "覆盖被删文件的记录应被清理重算"
    cur = ls.current_records(root)
    for rec in cur:
        assert "deleted_prod.gd" not in (rec.get("lines") or {})
        assert "deleted_prod.gd" not in (rec.get("input_files") or {})
    cov_rec = [r for r in cur if r["identity"] == IDENT_COV][0]
    assert cov_rec["lines"].get("keep_prod.gd") == [5]
    assert "keep_prod.gd" in cov_rec["input_files"]


def test_removed_prod_cleaning_recomputes_record_key_not_stale_input(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    before_keys = {r["identity"]: r["key"] for r in ls.current_records(root)}
    lk.remove_rel_data_from_records(root, "deleted_prod.gd")
    after = {r["identity"]: r for r in ls.current_records(root)}
    assert after[IDENT_COV]["key"] != before_keys[IDENT_COV]
    assert after[IDENT_CODE]["key"] == before_keys[IDENT_CODE]


def test_removed_prod_selection_before_cleanup_matches_records(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    lk.remove_rel_data_from_records(root, "deleted_prod.gd")
    after = le.select_tests(root, ["deleted_prod.gd"])
    assert set(after["scripts"]) == {
        "res://tests/unit/test_code.gd",
        "res://tests/unit/test_via_code.gd",
        "res://tests/unit/test_direct.gd",
    }


def test_removed_prod_facades_deep_equal(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    exp = lsel.select_tests(root, ["deleted_prod.gd"])
    assert le.select_tests(root, ["deleted_prod.gd"]) == exp
    assert le.select_tests(root, ["deleted_prod.gd"]) == le.select_tests(
        root, changed_files=["deleted_prod.gd"])


def test_removed_prod_unrelated_file_change_does_not_pull_deleted_cov(tmp_path):
    _proj, root = _project_and_seed(tmp_path)
    out = le.select_tests(root, ["keep_prod.gd"])
    assert "res://tests/unit/test_cov.gd" in out["scripts"]
    assert "res://tests/unit/test_direct.gd" not in out["scripts"]


def test_removed_prod_lines_only_not_target_files_still_classified_removed(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "gone_only_lines.gd": seed.node_src(),
        "tests/unit/test_cov_only.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_cov_only.gd::test_a",
                        "res://tests/unit/test_cov_only.gd",
                        {"gone_only_lines.gd": [2]})
    seed.seed_ledger(proj, [rec], target_files=[])
    (proj / "gone_only_lines.gd").unlink()
    assert lsel.classify_change(root, "gone_only_lines.gd") == "prod_removed"
    out = le.select_tests(root, ["gone_only_lines.gd"])
    assert "res://tests/unit/test_cov_only.gd" in out["scripts"]
