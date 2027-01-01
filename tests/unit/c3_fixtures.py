"""SEE-1831② test_c3_integration_* 拆分共享 helper（逐字搬移）。"""

from __future__ import annotations

import json
import pytest


_PROCESS_LEAKED_GQT_SWITCHES = (
    "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
    "GQT_MUTATION_CHECK_BASELINE",
    "GQT_MEASUREMENT_INTOLERANT_TESTS",
    "GQT_MUTATION_AUTO_PREPARE",
)


@pytest.fixture(autouse=True)

def _scrub_process_leaked_gqt_switches(monkeypatch):
    for _key in _PROCESS_LEAKED_GQT_SWITCHES:
        monkeypatch.delenv(_key, raising=False)


def _r2_project(tmp_path) -> "object":
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc.gd")\n'
        "func test_a():\n\tassert_eq(C.new().f(1), 1)\n")
    (proj / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    return proj


def _r2_stale_invalid_arm_map(tmp_path):
    """构造 otherwise-fresh 但保留 invalid gherkin 臂边的 map（§SPEC-015
    视图断言触发面）。"""
    import hashlib as _hl

    proj = _r2_project(tmp_path)
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(proj)
    ensure_addon_metadata(proj)
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": _fresh_recipe_hash(str(proj)),
           "project_root": str(proj),
           "file_sha256": {"calc.gd": _hl.sha256(
               (proj / "calc.gd").read_bytes()).hexdigest()},
           "target_files": ["calc.gd"],
           "tests_face": {"tests/unit/test_a.gd": _hl.sha256(
               (proj / "tests" / "unit" / "test_a.gd")
               .read_bytes()).hexdigest()},
           "arms": {"gut_full": {"test_to_lines": {}},
                    "gherkin": {"test_to_lines": {"x": {}}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False},
                          "gherkin": {"state": "invalid"}},
           "instrumentable_lines": {"calc.gd": [1]},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    return proj, map_file
