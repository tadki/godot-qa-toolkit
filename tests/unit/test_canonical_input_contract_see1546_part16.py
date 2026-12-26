"""SEE-1562 R21 — §SPEC-067 canonical 外部 JSON 全量输入校验。

回归基线来自 Revy R20 定向复验（157 项扩展矩阵 + 6 项嵌套反例）：
recipe 的 toolchain / gut_face / gherkin_face / features / key、
exclusions scope/entry/reason，以及 stability-baseline 的
file/fid/function_id/covered_line_ids/total/crap_line/provenance
等全部下游直接消费字段，必须在编排/注入前系统校验；布尔不得当数字，
NaN/±Infinity 拒绝，total 仅有限整数值或 null，身份串 strip 后非空。
非法输入 API 统一 MeasurementError、真实 CLI 输出可解析 tool JSON
ok=false，不得 traceback 或静默失配；合法输入行为不变。
"""


from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.crapbuild import (
    _load_baseline_report,
)
from godot_qa_toolkit.measurement.orchestrator import (
    MeasurementError,
    run_measurement,
)
from godot_qa_toolkit.measurement.recipe import (
    RECIPE_VERSION,
    build_recipe,
    recipe_hash,
    verify_recipe,
)

REPO = Path(__file__).parents[2]


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="contract-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(
        "extends RefCounted\n\n\nfunc work(n: int) -> int:\n"
        "\tvar acc = 0\n\tfor i in range(n):\n\t\tacc += i\n\treturn acc\n")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _verify_recipe_err(doc) -> str:
    ok, reason = verify_recipe(doc)
    assert ok is False
    assert reason
    return reason


def _legal_recipe(**overrides) -> dict:
    # §SPEC-068：空 features/dirs 被拒绝——合法基底用非空面
    recipe = {
        "recipe_version": RECIPE_VERSION,
        "gut_face": {"dirs": ["res://tests/"]},
        # SEE-1624 D-n4/Final Review #9：gherkin_face 必需键封闭集合，
        # adapter 指纹（64-hex）与 harness 绑定为强制项。
        "gherkin_face": {
            "features": [{"key": "demo"}],
            "count": 1,
            "excluded": [],
            "harness": {"worker": "generated/gherkin_worker.gd",
                        "ops_version": "see1468-gherkin/2",
                        "wiring_sha256": "0" * 64},
            "adapter_source_sha256": "a" * 64,
            "adapter_source_files": 3,
        },
        "toolchain": {},
        "exclusions": [],
    }
    recipe.update(overrides)
    recipe["recipe_hash"] = recipe_hash(recipe)
    return recipe


# ---------------------------------------------------------------- recipe 面


def _baseline_doc(**overrides) -> dict:
    doc = {
        "unions": [{
            "file": "res://a.gd",
            "union": {"per_fid": [
                {"fid": "f", "covered_line_ids": [1], "total": 1}]},
        }],
        "crap": {"records": []},
    }
    doc.update(overrides)
    return doc


def _write_json(path: Path, doc) -> str:
    path.write_text(json.dumps(doc, allow_nan=True), encoding="utf-8")
    return str(path)


def _baseline_err(tmp_path: Path, doc) -> str:
    path = _write_json(tmp_path / "b.json", doc)
    with pytest.raises(MeasurementError) as ei:
        _load_baseline_report(path)
    return str(ei.value)

@pytest.mark.parametrize("covered", [[2.5], [-0.5], [1.5, 2]])
def test_baseline_non_integer_float_line_ids_rejected(tmp_path, covered):
    """§SPEC-068：数值行号须为有限整数——2.0 合法、2.5 拒绝。"""
    row = {"fid": "f", "covered_line_ids": covered, "total": 1}
    doc = _baseline_doc(unions=[{
        "file": "res://a.gd", "union": {"per_fid": [row]}}])
    assert "'covered_line_ids'" in _baseline_err(tmp_path, doc)
@pytest.mark.parametrize("total", [-1, -5, -2.0])
def test_baseline_negative_total_rejected(tmp_path, total):
    row = {"fid": "f", "covered_line_ids": [1], "total": total}
    doc = _baseline_doc(unions=[{
        "file": "res://a.gd", "union": {"per_fid": [row]}}])
    assert "'total' must be a" in _baseline_err(tmp_path, doc)
def test_baseline_integer_valued_float_and_compat_legal(tmp_path):
    """兼容行为不变：整值浮点行号/total、str/int 行集、union:null、
    total:null 全部保持合法。"""
    doc = {
        "unions": [
            {"file": "res://a.gd", "union": {"per_fid": [
                {"fid": "f", "covered_line_ids": ["0", 1, 2.0],
                 "total": 2.0},
                {"fid": "g", "covered_line_ids": [3.0], "total": None}]}},
            {"file": "res://gone.gd", "union": None},
        ],
        "crap": {"records": []},
    }
    path = _write_json(tmp_path / "b.json", doc)
    lines, _ = _load_baseline_report(path)
    assert lines["res://a.gd"]["f"] == (frozenset({"0", 1, 2.0}), 2)
    assert lines["res://a.gd"]["g"] == (frozenset({3.0}), 0)
    assert "res://gone.gd" not in lines
def test_baseline_duplicate_file_rejected(tmp_path):
    doc = _baseline_doc(unions=[
        {"file": "res://a.gd", "union": {"per_fid": []}},
        {"file": "res://a.gd", "union": {"per_fid": []}},
    ])
    assert "duplicate" in _baseline_err(tmp_path, doc)
def test_baseline_duplicate_fid_rejected(tmp_path):
    doc = _baseline_doc(unions=[{
        "file": "res://a.gd",
        "union": {"per_fid": [
            {"fid": "f", "covered_line_ids": [1], "total": 1},
            {"fid": "f", "covered_line_ids": [2], "total": 1},
        ]}}])
    assert "duplicate" in _baseline_err(tmp_path, doc)
def test_baseline_duplicate_function_id_rejected(tmp_path):
    doc = _baseline_doc(crap={"records": [
        {"function_id": "res://a.gd::f"},
        {"function_id": "res://a.gd::f"},
    ]})
    assert "duplicate" in _baseline_err(tmp_path, doc)
