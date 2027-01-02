"""SEE-1807 §SPEC-003（含 P8 裁定）：新增 `.gd` 跑全部测试、只插新文件。

P8：「全部测试」= 全部 GUT 可执行测试脚本 ∪ 全部 Gherkin `.feature`
（`res://<feature_path>`）。聚焦 `select_tests` 与 `compute_instrument_targets`
（C2：不在本批断言 B05 `map_contract.refresh` 端到端真跑建账）。零引擎。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import map_facts, toolchain_face
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_select as lsel

from tests.support import ledger_seed as seed


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _base_project(tmp_path, name="proj"):
    proj = seed.make_project(tmp_path, name, files={
        "old_prod.gd": seed.node_src(),
        "pkg/existing.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/helper_not_test.gd": seed.node_src(),
        "tests/other/test_b.gd": seed.gut_src(["test_b"]),
    }, features=("alpha", "beta"))
    root = str(proj)
    seed.seed_ledger(proj, [])
    return proj, root


def test_new_prod_scripts_exact_all_gut_union_all_gherkin(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "brand_new.gd").write_text(
        seed.node_src(), encoding="utf-8")
    out = le.select_tests(root, ["brand_new.gd"])
    gut_all = set(toolchain_face.gut_test_scripts(root))
    gh_all = {"res://" + rel for _k, (rel, _s) in map_facts.features_disk_sha256(
        Path(root)).items()}
    assert len(gut_all) == 2, gut_all
    assert "res://tests/unit/helper_not_test.gd" not in gut_all
    assert set(out["scripts"]) == gut_all | gh_all
    assert "res://addons/gqt_gherkin/features/alpha.feature" in out["scripts"]
    assert "res://addons/gqt_gherkin/features/beta.feature" in out["scripts"]
    assert all(v == ["static"] for v in out["sources"].values())


def test_new_prod_instrument_targets_only_new_file(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "pkg" / "fresh.gd").write_text(
        seed.node_src(), encoding="utf-8")
    inst = lsel.compute_instrument_targets(root, ["pkg/fresh.gd"])
    assert inst == ["pkg/fresh.gd"]
    assert "old_prod.gd" not in inst and "pkg/existing.gd" not in inst


def test_new_prod_fake_runner_gets_all_tests_and_new_only_instruments(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "brand_new.gd").write_text(
        seed.node_src(), encoding="utf-8")
    sel = le.select_tests(root, ["brand_new.gd"])
    inst = lsel.compute_instrument_targets(root, ["brand_new.gd"])
    seen = {}

    def _fake_runner(scripts, instruments):
        seen["scripts"] = list(scripts)
        seen["instruments"] = list(instruments)
        return {"ok": True}

    assert _fake_runner(sel["scripts"], inst) == {"ok": True}
    assert seen["instruments"] == ["brand_new.gd"]
    assert len(seen["scripts"]) == len(set(seen["scripts"])) == 4


def test_new_test_script_is_test_rule_not_prod_new_all_track(tmp_path):
    _proj, root = _base_project(tmp_path)
    rel = "tests/unit/test_fresh.gd"
    (tmp_path / "proj" / rel).write_text(seed.gut_src(["test_z"]), encoding="utf-8")
    out = le.select_tests(root, [rel])
    assert out["scripts"] == ["res://tests/unit/test_fresh.gd"]
    assert lsel.compute_instrument_targets(root, [rel]) == []


def test_new_scene_mounted_new_script_triggers_new_code_track(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "hud_new.gd").write_text(seed.node_src(), encoding="utf-8")
    tscn_rel = "scenes/hud_new.tscn"
    seed.write_rel(tmp_path / "proj", tscn_rel, seed.tscn_src(["hud_new.gd"]))
    out = le.select_tests(root, [tscn_rel])
    gut_all = set(toolchain_face.gut_test_scripts(root))
    assert gut_all <= set(out["scripts"])
    assert "res://addons/gqt_gherkin/features/alpha.feature" in out["scripts"]


def test_new_prod_classify_change_label(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "new_c.gd").write_text(seed.node_src(), encoding="utf-8")
    assert lsel.classify_change(root, "new_c.gd") != lsel.classify_change(root, "old_prod.gd")
    assert lsel.classify_change(root, "new_c.gd") != lsel.classify_change(
        root, "tests/unit/helper_not_test.gd")


def test_new_prod_schema_sorted_unique_sources_keys(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "new_d.gd").write_text(seed.node_src(), encoding="utf-8")
    out = le.select_tests(root, ["new_d.gd"])
    assert set(out) == {"scripts", "expired_unfilled", "sources"}
    assert out["scripts"] == sorted(set(out["scripts"]))
    assert set(out["sources"]) == set(out["scripts"])
    assert all(set(v) <= {"record", "declared", "static"}
               for v in out["sources"].values())


def test_new_prod_multiple_new_files_still_only_new_instruments(tmp_path):
    _proj, root = _base_project(tmp_path)
    (tmp_path / "proj" / "n1.gd").write_text(seed.node_src(), encoding="utf-8")
    (tmp_path / "proj" / "pkg" / "n2.gd").write_text(seed.node_src(), encoding="utf-8")
    inst = lsel.compute_instrument_targets(root, ["pkg/n2.gd", "n1.gd"])
    assert inst == ["n1.gd", "pkg/n2.gd"]
    out = le.select_tests(root, ["n1.gd", "pkg/n2.gd"])
    assert len(out["scripts"]) == 4
