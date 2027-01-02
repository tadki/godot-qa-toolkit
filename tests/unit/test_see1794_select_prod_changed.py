"""SEE-1807 §SPEC-001：改老 `.gd` 选测 = 上次覆盖 ∪ 直接引用；插桩只给改动文件。

只测 B03 已交付的 `select_tests` 与 `compute_instrument_targets`（C2 递进范围）；
全链 `map_contract.refresh` 写回与 `records_state` 收敛由 B05 在 `ledger_renew`
闭环后验证，本文件不跑端到端 `refresh`。零私有引用（E4a 零新增），零引擎。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read as mr

from tests.support import ledger_seed as seed


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _files():
    return {
        "prod.gd": seed.node_src(),
        "other.gd": seed.node_src(),
        "tests/unit/helper_a.gd": seed.node_src(preloads=["prod.gd"]),
        "tests/unit/test_cov.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_direct.gd": seed.gut_src(
            ["test_a"], preloads=["prod.gd"]),
        "tests/unit/test_indirect.gd": seed.gut_src(
            ["test_a"], preloads=["tests/unit/helper_a.gd"]),
        "tests/unit/test_unrelated.gd": seed.gut_src(["test_a"]),
    }


def _seed_proj(tmp_path: Path) -> str:
    proj = seed.make_project(tmp_path, files=_files(), features=())
    root = str(proj)
    cov = seed.make_rec(root, "res://tests/unit/test_cov.gd::test_a",
                        "res://tests/unit/test_cov.gd", {"prod.gd": [2, 3]})
    win = seed.make_rec(root, "res://tests/unit/test_cov.gd",
                        "res://tests/unit/test_cov.gd", {"prod.gd": [4]},
                        lane="script")
    return seed.seed_ledger(proj, [cov, win])


def test_changed_prod_exact_union_cover_and_direct_only(tmp_path):
    root = _seed_proj(tmp_path)
    out = le.select_tests(root, ["prod.gd"])
    assert set(out) == {"scripts", "expired_unfilled", "sources"}
    assert set(out["scripts"]) == {
        "res://tests/unit/test_cov.gd", "res://tests/unit/test_direct.gd"}
    assert out["sources"]["res://tests/unit/test_cov.gd"] == ["record"]
    assert out["sources"]["res://tests/unit/test_direct.gd"] == ["static"]
    assert "res://tests/unit/test_indirect.gd" not in out["scripts"]


def test_changed_prod_instrument_only_changed_prod(tmp_path):
    root = _seed_proj(tmp_path)
    assert lsel.compute_instrument_targets(root, ["prod.gd"]) == ["prod.gd"]
    both = lsel.compute_instrument_targets(root, ["prod.gd", "other.gd"])
    assert both == ["other.gd", "prod.gd"]
    assert "prod.gd" not in lsel.compute_instrument_targets(
        root, ["other.gd"])


def test_changed_prod_helper_or_test_change_not_instrumented(tmp_path):
    root = _seed_proj(tmp_path)
    assert lsel.compute_instrument_targets(
        root, ["tests/unit/helper_a.gd"]) == []
    assert lsel.compute_instrument_targets(
        root, ["tests/unit/test_cov.gd"]) == []
    assert lsel.compute_instrument_targets(
        root, ["prod.gd", "tests/unit/helper_a.gd"]) == ["prod.gd"]


def test_fake_runner_receives_changed_instrument_and_selected_scripts(tmp_path):
    root = _seed_proj(tmp_path)
    sel = le.select_tests(root, ["prod.gd"])
    inst = lsel.compute_instrument_targets(root, ["prod.gd"], selection=None)
    received = {}

    def _fake_runner(script_list, instrument_list):
        received["scripts"] = list(script_list)
        received["instruments"] = list(instrument_list)
        return {"ran": len(script_list)}

    res = _fake_runner(sel["scripts"], inst)
    assert res["ran"] == 2
    assert received["instruments"] == ["prod.gd"]
    assert set(received["scripts"]) == set(sel["scripts"])


def test_changed_prod_input_normalization_and_outside_value_error(tmp_path):
    root = _seed_proj(tmp_path)
    proj = Path(root)
    a = le.select_tests(root, ["prod.gd"])
    b = le.select_tests(root, ["res://prod.gd"])
    c = le.select_tests(root, [str(proj / "prod.gd")])
    assert a == b == c
    with pytest.raises(ValueError):
        le.select_tests(root, [str(tmp_path / "outside.gd")])


def test_changed_prod_all_public_entries_deep_equal(tmp_path):
    root = _seed_proj(tmp_path)
    expected = lsel.select_tests(root, ["prod.gd"])
    assert le.select_tests(root, ["prod.gd"]) == expected
    assert lq.select_tests(root, ["prod.gd"]) == expected
    assert mr.select_tests(root, ["prod.gd"]) == expected
    assert mc.select_tests(root, ["prod.gd"]) == expected


def test_changed_prod_expired_unfilled_invariants(tmp_path):
    proj = seed.make_project(tmp_path, files=_files(), features=())
    root = str(proj)
    r1 = seed.make_rec(root, "res://tests/unit/test_cov.gd::test_a",
                       "res://tests/unit/test_cov.gd", {"prod.gd": [2, 3]})
    r2 = seed.make_rec(root, "res://tests/unit/test_unrelated.gd::test_a",
                       "res://tests/unit/test_unrelated.gd", {"other.gd": [2]})
    seed.seed_ledger(proj, [r1, r2])
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n# drift\n", encoding="utf-8")
    out = le.select_tests(root, ["prod.gd"])
    assert out["expired_unfilled"]
    assert set(out["expired_unfilled"]) <= {
        r["identity"] for r in ls.current_records(root)}
    assert "res://tests/unit/test_cov.gd::test_a" in out["expired_unfilled"]
    assert all(
        ident.partition("::")[0] in out["scripts"]
        for ident in out["expired_unfilled"])
    for r in ls.current_records(root):
        mm = lk.record_mismatches(root, r)
        hit = any(m.get("file") == "prod.gd" for m in mm)
        assert (r["identity"] in out["expired_unfilled"]) == hit
