"""SEE-1807 §SPEC-007：依赖声明轨单独存放，与自动选测取并集、只增不减。

聚焦统一 `select_tests`（与 §SPEC-008 独立目标、零共目标）；公开 `save_decl_deps`/
`load_decl_deps` 与 `ledger_entry.select_tests` 驱动，零引擎、零私有引用。
"""

from __future__ import annotations

import json

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapContractError

from tests.support import ledger_seed as seed

SCRIPT_A = "res://tests/unit/test_a.gd"
SCRIPT_B = "res://tests/unit/test_b.gd"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _proj(tmp_path, name="proj"):
    proj = seed.make_project(tmp_path, name, files={
        "prod.gd": seed.node_src(),
        "data.txt": "seed\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_b"]),
    }, features=())
    root = str(proj)
    ra = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a", SCRIPT_A,
                       {"prod.gd": [2]})
    seed.seed_ledger(proj, [ra])
    return proj, root


def test_decl_deps_stored_in_separate_file_not_heads_or_map(tmp_path):
    _proj_path, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_A: ["data.txt"]})
    p = ls.decl_deps_path(root)
    assert p.is_file()
    assert str(p).endswith(".qa-cache/ledger-v1/decl_deps.json")
    raw = json.loads(p.read_text(encoding="utf-8"))
    assert raw == {"schema_version": "gqt-ledger-decl-deps/1",
                   "deps": {SCRIPT_A: ["data.txt"]}}
    assert ls.load_decl_deps(root) == raw
    assert ls.read_heads(root)["method_heads"]  # heads 原样未被声明改写
    assert not (ls.ledger_dir(root).parent / "attribution-map.json").exists()


def test_declared_union_grows_alongside_record_track(tmp_path):
    proj, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_B: ["data.txt"]})
    (proj / "prod.gd").write_text(
        "extends Node\n# prod changed\n", encoding="utf-8")
    (proj / "data.txt").write_text("v2\n", encoding="utf-8")
    out = le.select_tests(root, ["prod.gd", "data.txt"])
    assert SCRIPT_A in out["scripts"] and SCRIPT_B in out["scripts"]
    assert out["sources"][SCRIPT_A] == ["record"]
    assert out["sources"][SCRIPT_B] == ["declared"]


def test_declared_change_of_only_declared_file_still_selects(tmp_path):
    _p, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_B: ["data.txt"]})
    out = le.select_tests(root, ["data.txt"])
    assert out["scripts"] == [SCRIPT_B]
    assert out["sources"] == {SCRIPT_B: ["declared"]}


def test_declared_and_auto_sources_coexist_without_overwrite(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "data.txt": "v\n",
        **{f"tests/unit/test_{i}.gd": seed.gut_src(["test_a"]) for i in range(6)},
    }, features=())
    root = str(proj)
    recs = [seed.make_rec(root, f"res://tests/unit/test_{i}.gd::test_a",
                          f"res://tests/unit/test_{i}.gd", {"prod.gd": [2]})
            for i in range(4)]
    seed.seed_ledger(proj, recs)
    deps = {f"res://tests/unit/test_{i}.gd": ["data.txt"] for i in range(2, 6)}
    ls.save_decl_deps(root, deps)
    out = le.select_tests(root, ["prod.gd", "data.txt"])
    for i in range(2, 4):
        assert out["sources"][f"res://tests/unit/test_{i}.gd"] == ["declared", "record"]
    assert out["sources"]["res://tests/unit/test_4.gd"] == ["declared"]
    assert len(out["scripts"]) == 6


def test_include_declared_false_only_explicit_opt_out(tmp_path):
    _p, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_B: ["data.txt"]})
    on = le.select_tests(root, ["data.txt"], include_declared=True)
    off = le.select_tests(root, ["data.txt"], include_declared=False)
    assert on["scripts"] == [SCRIPT_B]
    assert off == {"scripts": [], "expired_unfilled": [], "sources": {}}


def test_declared_keys_accept_identity_and_res_script_form(tmp_path):
    _p, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_A: ["data.txt"],
                             "res://tests/unit/test_b.gd::test_b": ["data.txt"]})
    out = le.select_tests(root, ["data.txt"])
    assert out["scripts"] == sorted([SCRIPT_A, SCRIPT_B])
    assert all(out["sources"][s] == ["declared"] for s in out["scripts"])


def test_declared_change_invalidates_then_clean_record_refreshes(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(), "data.txt": "v1\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    d1 = {"deps": {SCRIPT_A: ["data.txt"]}}
    ls.save_decl_deps(root, d1["deps"])
    rec = ls.make_record(
        root, lane="test", arm="gut_full", identity="res://tests/unit/test_a.gd::test_a",
        script=SCRIPT_A, lines={"prod.gd": [2]}, decl_deps=ls.load_decl_deps(root))
    seed.seed_ledger(proj, [rec])
    assert lk.record_mismatches(root, rec) == []

    ls.save_decl_deps(root, {SCRIPT_A: ["data.txt", "prod.gd"]})
    rec_now = ls.current_records(root)[0]
    mm = lk.record_mismatches(root, rec_now)
    assert any(m.get("reason") == "declared_changed" for m in mm)
    out = le.select_tests(root, ["data.txt"])
    assert SCRIPT_A in out["scripts"] and "declared" in out["sources"][SCRIPT_A]

    rec2 = ls.make_record(
        root, lane="test", arm="gut_full", identity=rec_now["identity"],
        script=SCRIPT_A, lines={"prod.gd": [2]},
        decl_deps=ls.load_decl_deps(root))
    ls.put_records(root, [rec2])
    assert lk.record_mismatches(root, rec2) == []


def test_bad_decl_deps_json_fail_loud_with_good_control(tmp_path):
    _p, root = _proj(tmp_path)
    ls.save_decl_deps(root, {SCRIPT_A: ["data.txt"]})
    assert le.select_tests(root, ["data.txt"])["scripts"] == [SCRIPT_A]
    ls.decl_deps_path(root).write_text("{broken", encoding="utf-8")
    with pytest.raises(MapContractError):
        le.select_tests(root, ["data.txt"])
