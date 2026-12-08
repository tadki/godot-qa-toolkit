"""SEE-1717 §SPEC-013 — 换面警示（GQT-006）。

显式 `--tests` 窄于目标位点的归因测试面时，selection meta 携带
`explicit_tests_narrower` 精简警示并由调用方打一行 stderr；覆盖全部归因
测试面时不警示；不扩大用户的显式选择。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.mutation import testscan
from godot_qa_toolkit.mutation.runhelp import _resolve_auto_glob


def _write_map(root: Path, rel: str, lines_to_tests: dict) -> None:
    """lines_to_tests: {行号: [脚本相对路径（不含 res:// 与 .gd 后缀）]}。"""
    cache = root / ".qa-cache"
    cache.mkdir(parents=True, exist_ok=True)
    l2t = {str(ln): [f"res://tests/unit/{t}.gd" for t in tests]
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
    return root


def test_narrower_explicit_face_sets_warning(tmp_path, capsys):
    root = _project(tmp_path)
    _write_map(root, "utils/tiny.gd", {12: ["keeper/test_a", "excluded/test_b"]})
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
    root = _project(tmp_path)
    _write_map(root, "utils/tiny.gd", {12: ["keeper/test_a", "excluded/test_b"]})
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
