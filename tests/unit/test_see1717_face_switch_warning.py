"""SEE-1717 §SPEC-013 — 换面警示（GQT-006）。

显式 `--tests` 窄于目标位点的归因测试面时，selection meta 携带
`explicit_tests_narrower` 精简警示并由调用方打一行 stderr；覆盖全部归因
测试面时不警示；不扩大用户的显式选择。

H-1（Leader 复核）：地图身份是 `script.gd::test` 测试身份——夹具必须用
真实身份形态，归一面按 `::` 截到脚本路径后再与选中面同口径求差。
"""


from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.mutation import testscan
from godot_qa_toolkit.mutation.runhelp import _resolve_auto_glob


def _write_map(root: Path, rel: str, lines_to_tests: dict) -> None:
    """lines_to_tests: {行号: [测试脚本相对路径（不含 res:// 与 .gd）]}。

    身份形态与真实地图一致：`res://<脚本路径>.gd::<测试名>`。"""
    cache = root / ".qa-cache"
    cache.mkdir(parents=True, exist_ok=True)
    l2t = {str(ln): [f"res://tests/unit/{t}.gd::test_{t.split('/')[-1]}"
                     for t in tests]
           for ln, tests in lines_to_tests.items()}
    doc = {
        "schema_version": "test-attribution/7",
        "arms": {"gut_full": {"line_to_tests": {rel: l2t}}},
        "tests_face": {f"tests/unit/{t}.gd": "x" for t in
                       {t for tests in lines_to_tests.values() for t in tests}},
    }
    (cache / "attribution-map.json").write_text(json.dumps(doc),
                                                encoding="utf-8")


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "utils").mkdir(parents=True)
    (root / "tests" / "unit" / "keeper").mkdir(parents=True)
    (root / "tests" / "unit" / "excluded").mkdir(parents=True)
    (root / "utils" / "tiny.gd").write_text("extends RefCounted\n")
    (root / "tests" / "unit" / "keeper" / "test_a.gd").write_text(
        "extends RefCounted\n")
    (root / "tests" / "unit" / "excluded" / "test_b.gd").write_text(
        "extends RefCounted\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="see1717-face"\n')
    # B07b 账本口径：testscan 归因脚本集走账本行事实（两身份覆盖行 12）
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.digest import sha256_file
    root_s = str(root)
    recs = [
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/unit/keeper/test_a.gd::t1",
                       script="res://tests/unit/keeper/test_a.gd",
                       lines={"utils/tiny.gd": [12]}, verdict="green"),
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/unit/excluded/test_b.gd::t2",
                       script="res://tests/unit/excluded/test_b.gd",
                       lines={"utils/tiny.gd": [12]}, verdict="green"),
    ]
    universe = toolchain_face.production_gd_universe(root_s)
    ls.put_records(root_s, recs, meta_updates={
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 2, "probes_fired": 3,
                                    "vacuous": False}},
        "file_sha256": {rel: sha256_file(root / rel) for rel in universe
                        if (root / rel).is_file()},
        "tests_face": {}, "feature_sha256": {}})
    ls.merge_heads(root_s, {"target_files": universe,
                            "instrumentable_lines": {"utils/tiny.gd": [12]},
                            "file_identities": {}})
    return root


def test_narrower_explicit_face_sets_warning(tmp_path, capsys):
    root = _project(tmp_path)
    _write_map(root, "utils/tiny.gd",
               {12: ["keeper/test_a", "excluded/test_b"]})
    meta = {"source": "explicit_tests", "tests": [], "zero_ref": False,
            "mapping": None, "ambiguous_names": []}
    glob, meta = _resolve_auto_glob(
        "res://tests/unit/keeper", "res://utils/tiny.gd", str(root), meta,
        select_mode="line")
    assert meta.get("source") == "explicit_tests"
    warn = meta.get("explicit_tests_narrower")
    assert warn is not None
    assert warn.get("attribution_scripts") == 2
    assert warn.get("selected_scripts") == 1
    err = capsys.readouterr().err
    assert "explicit --tests" in err
    assert "narrower" in err


def test_full_coverage_explicit_face_warns_nothing(tmp_path, capsys):
    """H-1 判据：显式面覆盖全部归因脚本（真实身份形态）→ 不警示、零键。"""
    root = _project(tmp_path)
    _write_map(root, "utils/tiny.gd",
               {12: ["keeper/test_a", "excluded/test_b"]})
    meta = {"source": "explicit_tests", "tests": [], "zero_ref": False,
            "mapping": None, "ambiguous_names": []}
    _resolve_auto_glob("res://tests/unit", "res://utils/tiny.gd", str(root),
                       meta, select_mode="line")
    assert meta.get("explicit_tests_narrower") is None
    assert "narrower" not in capsys.readouterr().err


def test_compare_faces_pure(tmp_path):
    narrower = testscan.face_switch_warning(
        {"res://tests/a.gd", "res://tests/b.gd"}, {"res://tests/a.gd"})
    assert narrower is not None
    assert testscan.face_switch_warning(
        {"res://tests/a.gd"}, {"res://tests/a.gd", "res://tests/b.gd"}) is None
    assert testscan.face_switch_warning(set(), {"res://tests/a.gd"}) is None
