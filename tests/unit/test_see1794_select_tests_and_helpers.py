"""SEE-1807 §SPEC-004：测试脚本改/增/删与 mock、helper 改动选测。

按 C2 聚焦 `select_tests` 与 `compute_instrument_targets`（指针剔除用公开
`merge_heads` 原语验证；全链 `refresh` 写回与 `csv_reads` 清理由 B04/B05 落地，
本文件不断言端到端 `refresh`）。零引擎、零私有引用。
"""

from __future__ import annotations

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls

from tests.support import ledger_seed as seed

SCRIPT_A = "res://tests/unit/test_a.gd"
IDENT_A = "res://tests/unit/test_a.gd::test_a"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _two_tests_proj(tmp_path, name="proj"):
    proj = seed.make_project(tmp_path, name, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_b"]),
    }, features=("demo",))
    root = str(proj)
    ra = seed.make_rec(root, IDENT_A, SCRIPT_A, {"prod.gd": [2]})
    rb = seed.make_rec(root, "res://tests/unit/test_b.gd::test_b",
                       "res://tests/unit/test_b.gd", {"prod.gd": [2]})
    win = seed.make_rec(root, SCRIPT_A, SCRIPT_A, {"prod.gd": [2]}, lane="script")
    seed.seed_ledger(proj, [ra, rb, win])
    return proj, root


def test_test_script_changed_selects_only_itself(tmp_path):
    proj, root = _two_tests_proj(tmp_path)
    (proj / "tests/unit/test_a.gd").write_text(
        seed.gut_src(["test_a", "test_a2"]), encoding="utf-8")
    out = le.select_tests(root, ["tests/unit/test_a.gd"])
    assert out["scripts"] == [SCRIPT_A]
    assert out["sources"][SCRIPT_A] == ["record"]
    assert lsel.compute_instrument_targets(root, ["tests/unit/test_a.gd"]) == []


def test_test_script_added_selects_only_itself_not_all(tmp_path):
    proj, root = _two_tests_proj(tmp_path)
    seed.write_rel(proj, "tests/unit/test_added.gd", seed.gut_src(["test_n"]))
    out = le.select_tests(root, ["tests/unit/test_added.gd"])
    assert out["scripts"] == ["res://tests/unit/test_added.gd"]
    assert lsel.compute_instrument_targets(
        root, ["tests/unit/test_added.gd"]) == []


def test_test_script_deleted_not_selected_or_expired(tmp_path):
    proj, root = _two_tests_proj(tmp_path)
    (proj / "tests/unit/test_a.gd").unlink()
    out = le.select_tests(root, ["tests/unit/test_a.gd"])
    assert out == {"scripts": [], "expired_unfilled": [], "sources": {}}
    assert lsel.compute_instrument_targets(
        root, ["tests/unit/test_a.gd"]) == []


def test_test_script_deleted_pointer_prune_public_store(tmp_path):
    _proj, root = _two_tests_proj(tmp_path)
    heads_before = ls.read_heads(root)
    assert IDENT_A in heads_before["method_heads"]
    assert SCRIPT_A in heads_before["script_heads"]
    ls.merge_heads(root, {"remove_methods": [IDENT_A],
                          "remove_scripts": [SCRIPT_A]})
    after = ls.read_heads(root)
    assert IDENT_A not in after["method_heads"]
    assert SCRIPT_A not in after["script_heads"]
    assert "res://tests/unit/test_b.gd::test_b" in after["method_heads"]


def test_deleted_test_script_declared_deps_does_not_resurrect(tmp_path):
    proj, root = _two_tests_proj(tmp_path)
    seed.write_rel(proj, "data.txt", "v1\n")
    ls.save_decl_deps(root, {SCRIPT_A: ["data.txt"]})
    (proj / "tests/unit/test_a.gd").unlink()
    out = le.select_tests(root, ["data.txt", "tests/unit/test_a.gd"])
    assert SCRIPT_A not in out["scripts"]


def test_helper_two_hop_and_deep_chain_over_eight_selected(tmp_path):
    files = {"tests/unit/helpers/chain_h0.gd": seed.node_src()}
    for i in range(1, 10):
        files[f"tests/unit/helpers/chain_h{i}.gd"] = seed.node_src(
            preloads=[f"tests/unit/helpers/chain_h{i - 1}.gd"])
    files["tests/unit/test_deep.gd"] = seed.gut_src(
        ["test_a"], preloads=["tests/unit/helpers/chain_h9.gd"])
    files["tests/unit/test_none.gd"] = seed.gut_src(["test_a"])
    proj = seed.make_project(tmp_path, files=files, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    out = le.select_tests(root, ["tests/unit/helpers/chain_h0.gd"])
    assert "res://tests/unit/test_deep.gd" in out["scripts"]
    assert "res://tests/unit/test_none.gd" not in out["scripts"]
    assert "static" in out["sources"]["res://tests/unit/test_deep.gd"]


def test_helper_input_files_record_track_hits_without_static_ref(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "tests/unit/dyn_helper.gd": seed.node_src(),
        "tests/unit/test_dyn.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_dyn.gd::test_a",
                        "res://tests/unit/test_dyn.gd",
                        {"tests/unit/dyn_helper.gd": [4]})
    seed.seed_ledger(proj, [rec])
    out = le.select_tests(root, ["tests/unit/dyn_helper.gd"])
    assert "res://tests/unit/test_dyn.gd" in out["scripts"]
    assert "record" in out["sources"]["res://tests/unit/test_dyn.gd"]
    assert lsel.compute_instrument_targets(
        root, ["tests/unit/dyn_helper.gd"]) == []


def test_helper_change_no_longer_zero_selection_and_no_instrument(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "tests/unit/h_used.gd": seed.node_src(),
        "tests/unit/test_user.gd": seed.gut_src(
            ["test_a"], preloads=["tests/unit/h_used.gd"]),
    }, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    out = le.select_tests(root, ["tests/unit/h_used.gd"])
    assert out["scripts"] == ["res://tests/unit/test_user.gd"]
    assert lsel.compute_instrument_targets(root, ["tests/unit/h_used.gd"]) == []


def test_mock_change_selects_mock_consumers(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "tests/mocks/mock_actor.gd": seed.node_src(),
        "tests/unit/test_mock.gd": seed.gut_src(
            ["test_a"], preloads=["tests/mocks/mock_actor.gd"]),
        "tests/unit/test_clean.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    out = le.select_tests(root, ["tests/mocks/mock_actor.gd"])
    assert out["scripts"] == ["res://tests/unit/test_mock.gd"]
    assert out["sources"]["res://tests/unit/test_mock.gd"] == ["static"]


def test_feature_change_selects_only_gherkin_item_not_gut(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=("demo",))
    root = str(proj)
    f_rel = "addons/gqt_gherkin/features/demo.feature"
    gh = seed.make_rec(
        root, "gherkin://feature/demo::s0",
        "res://" + f_rel, {"prod.gd": [2]}, arm="gherkin",
        feature_key="demo", feature_path=f_rel)
    seed.seed_ledger(proj, [gh])
    (proj / f_rel).write_text("Feature: demo\n  Scenario: s0\n# changed\n",
                              encoding="utf-8")
    out = le.select_tests(root, [f_rel])
    assert out["scripts"] == ["res://" + f_rel]
    assert all(not s.startswith("res://tests/") for s in out["scripts"])
    assert "gherkin://feature/demo::s0" in out["expired_unfilled"]
