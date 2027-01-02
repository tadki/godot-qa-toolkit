"""B08b U3 小夹具真机 E2E：Gherkin D-007 严格 ok 与成本探针保护。

小夹具一次 --import 冻结为只读模板，逐用例真拷贝克隆；全部用例标
``real_godot``，真拉 Godot/GUT 引擎跑编译产物。导出 ``COVERED_ROUTES``
为裁决附件 §7.3 ``GH-*`` 枚举内本文件实测通过的类别子集。
"""

from __future__ import annotations

import atexit
from functools import lru_cache
import json
import shutil
import tempfile
from pathlib import Path

import pytest

from godot_qa_toolkit import cli_gherkin
from godot_qa_toolkit.gherkin import compile as g_compile
from godot_qa_toolkit.gherkin import run as g_run
from godot_qa_toolkit.gherkin import suite as g_suite
from tests.support.real_godot import (
    build_real_project_template, engine_subprocess_env,
    require_gut_addon_src, require_real_godot,
    restore_gqt_env, set_gqt_env, snapshot_gqt_env,
)
from tests.support.runplan_e2e_verify import verify_routes_covered
from tests.unit.attribution_fixtures import install_recipe
from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD

_OBSERVED_ROUTES: set = set()
pytestmark = pytest.mark.real_godot

COVERED_ROUTES = frozenset({
    "GH-ONE-KEY", "GH-SUITE-OK-GREEN", "GH-SUITE-RED-STRICT",
    "GH-PROBE-OK-KEEP",
})

HARNESS_GD = (
    "extends RefCounted\n"
    "func smoke_check() -> bool:\n\treturn true\n"
    "func reset() -> void:\n\tpass\n"
    "func init_case(_case: Dictionary) -> String:\n\treturn \"\"\n"
    "func run_step(_step: Dictionary, _case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "func check_expectations(case: Dictionary) -> String:\n"
    "\tvar vals: Dictionary = case.get(\"values\", {})\n"
    "\tif str(vals.get(\"hp\", \"\")) != str(vals.get(\"left\", \"\")):\n"
    "\t\treturn \"expectation mismatch: hp=%s left=%s\" % "
    "[str(vals.get(\"hp\", \"\")), str(vals.get(\"left\", \"\"))]\n"
    "\treturn \"\"\n"
    "func query_state(_slot: String) -> void:\n\tpass\n"
)
FEATURE_TPL = (
    "Feature: {key}\n"
    "  Scenario Outline: s\n"
    "    Then hp is <left>\n"
    "    # types: <hp>:int, <left>:numeric\n"
    "    Examples:\n"
    "      | hp | left |\n"
    "      | 7  | {left} |\n"
)


def _release_template(tpl) -> None:
    tpl.release()
    shutil.rmtree(tpl.root.parent, ignore_errors=True)


@lru_cache(maxsize=1)
def _cached_gherkin_template(godot_bin: str):
    base = Path(tempfile.mkdtemp(prefix="gqt-u3-gh-tpl-", dir="/tmp"))
    root = base / "proj"
    root.mkdir(parents=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\n'
        'config/name="see1807_u3_gherkin_fixture"\n', encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/"], "include_subdirs": True,
        "prefix": "test_", "should_exit": True}), encoding="utf-8")
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut")
    install_recipe(root)
    addon = root / "addons" / "gqt_gherkin"
    feats = addon / "features"
    feats.mkdir(parents=True, exist_ok=True)
    (addon / "plugin.cfg").write_text(
        '[plugin]\nname="GQTGherkin"\n', encoding="utf-8")
    (addon / "schema.json").write_text(
        json.dumps(VALID_SCHEMA, ensure_ascii=False, indent=2),
        encoding="utf-8")
    (addon / "validator.gd").write_text(VALIDATOR_OK_GD, encoding="utf-8")
    (addon / "harness.gd").write_text(HARNESS_GD, encoding="utf-8")
    (feats / "u3_green.feature").write_text(
        FEATURE_TPL.format(key="u3_green", left=7), encoding="utf-8")
    (feats / "u3_red.feature").write_text(
        FEATURE_TPL.format(key="u3_red", left=9), encoding="utf-8")
    tpl = build_real_project_template(
        root, godot_bin=godot_bin, timeout=600,
        env=engine_subprocess_env(extra={"GQT_GODOT_BIN": godot_bin},
                                  home_root=base / "home"))
    atexit.register(_release_template, tpl)
    return tpl


@pytest.fixture
def gh_proj(tmp_path):
    tpl = _cached_gherkin_template(require_real_godot())
    root = tpl.clone(tmp_path / "proj")
    snap = snapshot_gqt_env()
    set_gqt_env({
        "GQT_GODOT_BIN": tpl.godot_bin,
        "GQT_MEASUREMENT_INTOLERANT_TESTS": "",
    })
    yield root, tpl.godot_bin
    restore_gqt_env(snap)


def _compile_keys(root: Path, keys: list[str], suite_dir: Path) -> dict:
    rec = g_suite.compile_keys_to_suite(str(root), keys, suite_dir)
    assert not rec.get("error"), rec
    return rec


def test_gh_one_key_real(gh_proj, tmp_path):
    root, _bin = gh_proj
    _suite, err = g_compile.compile_feature(
        root / "addons/gqt_gherkin/features/u3_green.feature", root)
    assert err is None, err
    out = g_run.run_suite(str(root), "u3_green")
    assert out["ok"] is True, out
    assert (root / "gherkin/generated/u3_green.manifest.json").is_file()
    _OBSERVED_ROUTES.add("GH-ONE-KEY")


def test_gh_suite_ok_green_real(gh_proj, tmp_path):
    root, _bin = gh_proj
    sd = g_suite.create_suite_dir(root)
    rec = _compile_keys(root, ["u3_green"], sd)
    record = g_suite.run_suite_dir(root, Path(rec["suite_dir"]))
    env = g_run.gherkin_result_envelope(record)
    assert record["reconcile_ok"] is True
    assert record["ok"] is True and env["ok"] is True
    assert env["failures"] == []
    _OBSERVED_ROUTES.add("GH-SUITE-OK-GREEN")


def test_gh_suite_red_strict_real(gh_proj, tmp_path, capsys):
    root, _bin = gh_proj
    sd = g_suite.create_suite_dir(root)
    rec = _compile_keys(root, ["u3_red"], sd)
    record = g_suite.run_suite_dir(root, Path(rec["suite_dir"]))
    env = g_run.gherkin_result_envelope(record)
    assert record["reconcile_ok"] is True
    assert record["tests_green"] is False
    assert record["ok"] is False and env["ok"] is False
    assert record["cleanup"] == "kept-on-failure"
    assert env["failures"] and env["failures"][0]["scenario"] == "s"
    assert env["failures"][0]["line"] >= 1
    _OBSERVED_ROUTES.add("GH-SUITE-RED-STRICT")


def test_gh_probe_ok_keep_real(gh_proj, tmp_path):
    root, _bin = gh_proj
    out = g_suite.run_gherkin_probe(str(root), ["u3_red"])
    assert out.get("skipped_reason") is None, out
    assert out["suite_ok"] is True
    assert out["reconciliation"]["ok"] is False
    _OBSERVED_ROUTES.add("GH-PROBE-OK-KEEP")


def test_routes_self_certified():
    verify_routes_covered(_OBSERVED_ROUTES, COVERED_ROUTES)
