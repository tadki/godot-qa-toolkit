"""SEE-1807 §SPEC-005：`.tscn` 选测（D15：挂老脚本改/新增有引用 =
直接引用测试 ∪ 挂载脚本记录；新增且无人引用选空；挂新脚本按新增代码）。

用真实 `.tscn` `ext_resource` 文本让 `gdself` 解析挂载关系与引用方；聚焦
`select_tests` 与 `compute_instrument_targets`（C2）。零引擎、零私有引用。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read as mr

from tests.support import ledger_seed as seed


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _scene_project(tmp_path):
    files = {
        "scripts/player.gd": seed.node_src(),
        "scenes/heart.tscn": seed.tscn_src(["scripts/player.gd"]),
        "tests/unit/test_direct_scene.gd": seed.gut_src(
            ["test_a"], preloads=["scenes/heart.tscn"]),
        "tests/unit/test_cov_player.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_unrelated.gd": seed.gut_src(["test_a"]),
    }
    proj = seed.make_project(tmp_path, files=files, features=("demo",))
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_cov_player.gd::test_a",
                        "res://tests/unit/test_cov_player.gd",
                        {"scripts/player.gd": [2]})
    seed.seed_ledger(proj, [rec])
    return proj, root


def test_scene_with_old_script_changed_direct_union_mounted_records(tmp_path):
    _proj, root = _scene_project(tmp_path)
    tpath = Path(root) / "scenes/heart.tscn"
    tpath.write_text(tpath.read_text(encoding="utf-8").replace(
        'name="Root"', 'name="RootRenamed"'), encoding="utf-8")
    out = le.select_tests(root, ["scenes/heart.tscn"])
    assert set(out["scripts"]) == {
        "res://tests/unit/test_direct_scene.gd",
        "res://tests/unit/test_cov_player.gd",
    }
    assert out["sources"]["res://tests/unit/test_cov_player.gd"] == ["record"]
    assert out["sources"]["res://tests/unit/test_direct_scene.gd"] == ["static"]


def test_new_unreferenced_scene_selects_empty(tmp_path):
    proj, root = _scene_project(tmp_path)
    seed.write_rel(proj, "scenes/brand_new_unreferenced.tscn",
                   seed.tscn_src(["scripts/player.gd"]).replace(
                       'name="Root"', 'name="BrandNewNode"'))
    out = le.select_tests(root, ["scenes/brand_new_unreferenced.tscn"])
    assert out["scripts"] == []
    assert lsel.compute_instrument_targets(
        root, ["scenes/brand_new_unreferenced.tscn"]) == []


def test_new_referenced_scene_follows_old_script_rule(tmp_path):
    proj, root = _scene_project(tmp_path)
    seed.write_rel(proj, "scenes/referenced_new.tscn",
                   seed.tscn_src(["scripts/player.gd"]))
    seed.write_rel(proj, "tests/unit/test_new_scene.gd", seed.gut_src(
        ["test_a"], preloads=["scenes/referenced_new.tscn"]))
    out = le.select_tests(root, ["scenes/referenced_new.tscn"])
    assert set(out["scripts"]) == {
        "res://tests/unit/test_new_scene.gd",
        "res://tests/unit/test_cov_player.gd",
    }


def test_scene_mounting_new_script_uses_prod_new_all_track(tmp_path):
    proj, root = _scene_project(tmp_path)
    seed.write_rel(proj, "scripts/widget_fresh.gd", seed.node_src())
    seed.write_rel(proj, "scenes/widget_fresh.tscn",
                   seed.tscn_src(["scripts/widget_fresh.gd"]))
    out = le.select_tests(root, ["scenes/widget_fresh.tscn"])
    gut_all = set(toolchain_face.gut_test_scripts(root))
    assert gut_all <= set(out["scripts"])
    assert "res://addons/gqt_gherkin/features/demo.feature" in out["scripts"]
    assert lsel.compute_instrument_targets(
        root, ["scenes/widget_fresh.tscn", "scripts/widget_fresh.gd"]) == [
            "scripts/widget_fresh.gd"]


def test_pure_scene_change_instrument_targets_empty_and_mixed_gd(tmp_path):
    _proj, root = _scene_project(tmp_path)
    assert lsel.compute_instrument_targets(root, ["scenes/heart.tscn"]) == []
    mixed = lsel.compute_instrument_targets(
        root, ["scenes/heart.tscn", "scripts/player.gd"])
    assert mixed == ["scripts/player.gd"]


def test_scene_without_script_or_deleted_scene_safe_schema(tmp_path):
    proj, root = _scene_project(tmp_path)
    plain_rel = "scenes/plain_no_script.tscn"
    seed.write_rel(proj, plain_rel,
                   '[gd_scene format=3]\n[node name="A" type="Node"]\n')
    fi = dict(ls.read_heads(root).get("file_identities") or {})
    fi[plain_rel] = {"path": "res://" + plain_rel, "stem": "plain_no_script"}
    ls.merge_heads(root, {"file_identities": fi})
    out_plain = le.select_tests(root, [plain_rel])
    assert set(out_plain) == {"scripts", "expired_unfilled", "sources"}
    (proj / "scenes/heart.tscn").unlink()
    out_del = le.select_tests(root, ["scenes/heart.tscn"])
    assert set(out_del) == {"scripts", "expired_unfilled", "sources"}
    assert lsel.compute_instrument_targets(root, ["scenes/heart.tscn"]) == []


def test_scene_public_entries_deep_equal(tmp_path):
    _proj, root = _scene_project(tmp_path)
    exp = lsel.select_tests(root, ["scenes/heart.tscn"])
    assert le.select_tests(root, ["scenes/heart.tscn"]) == exp
    assert mr.select_tests(root, ["scenes/heart.tscn"]) == exp
    assert mc.select_tests(root, ["scenes/heart.tscn"]) == exp


def test_scene_declaration_union_still_applies(tmp_path):
    proj, root = _scene_project(tmp_path)
    seed.write_rel(proj, "data.flag", "on\n")
    ls.save_decl_deps(root, {"res://tests/unit/test_unrelated.gd": ["data.flag"]})
    out = le.select_tests(root, ["scenes/heart.tscn", "data.flag"])
    assert "res://tests/unit/test_unrelated.gd" in out["scripts"]
    assert "declared" in out["sources"]["res://tests/unit/test_unrelated.gd"]
