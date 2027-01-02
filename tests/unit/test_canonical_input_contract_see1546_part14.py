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

import json  # gazelle:include_dep //:cli_subproc_py_info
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


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


def _write_json(path: Path, doc) -> str:
    path.write_text(json.dumps(doc, allow_nan=True), encoding="utf-8")
    return str(path)


def _cli(recipe_doc, tmp_path: Path, extra_args=(), stdin=None):
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps(recipe_doc, allow_nan=True),
                      encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in ("HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                        "PYTHONUSERBASE", "PYTHONPATH")}
    env.update({
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "XDG_DATA_HOME": str(tmp_path / "xdg"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "PYTHONPATH": str(REPO / "src"),
        "GQT_GODOT_BIN": os.environ.get(
            "GQT_GODOT_BIN", sys.executable),
    })
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","measure", "run",
         "/nonexistent-root", "--project-root", "/nonexistent-project",
         "--recipe", str(recipe), "--out", str(tmp_path / "out.json"),
         *extra_args],
        cwd=str(REPO), env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1
    # stdout 必须整体可解析为 tool JSON（即无 traceback 泄漏）
    payload = json.loads(proc.stdout)
    assert payload["tool"] == "measure.run"
    assert payload["ok"] is False
    return payload


def _full_recipe(project: Path, tmp_path: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe

def test_baseline_legal_control_and_union_null(tmp_path):
    doc = {
        "unions": [
            {"file": "res://a.gd",
             "union": {"per_fid": [
                 {"fid": "f", "covered_line_ids": ["0", "1", 2], "total": 3},
                 {"fid": "g", "covered_line_ids": [4], "total": None},
                 {"fid": "h", "covered_line_ids": [5], "total": 2.0}]}},
            {"file": "res://gone.gd", "union": None},
        ],
        "crap": {"records": [
            {"function_id": "res://a.gd::f",
             "score_status": "scored",
             "crap_line": {"score": 1.0},
             "provenance": {"arm": "gut_full"}},
            {"function_id": "res://a.gd::g"},
        ]},
    }
    path = _write_json(tmp_path / "b.json", doc)
    lines, records = _load_baseline_report(path)
    assert lines["res://a.gd"]["f"] == (frozenset({"0", "1", 2}), 3)
    assert lines["res://a.gd"]["g"] == (frozenset({4}), 0)
    assert lines["res://a.gd"]["h"] == (frozenset({5}), 2)
    assert "res://gone.gd" not in lines
    assert records["res://a.gd::f"]["crap_line"] == {"score": 1.0}
    assert records["res://a.gd::g"] == {"function_id": "res://a.gd::g"}
@pytest.mark.parametrize("toolchain", [7, "x", ["gqt_version"], 1.5, True])
def test_api_run_canonical_bad_toolchain_is_domain_error(
        project, tmp_path, toolchain):
    """R20-H1：toolchain 非 dict 原在 `inject_toolchain`（orchestrator.py:315）
    崩溃——必须在编排前转 MeasurementError。"""
    recipe = _full_recipe(project, tmp_path)
    recipe["toolchain"] = toolchain
    recipe["recipe_hash"] = recipe_hash(recipe)
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe)
@pytest.mark.parametrize("gut_face", [None, 7, "x", []])
def test_api_run_canonical_bad_gut_face_is_domain_error(
        project, tmp_path, gut_face):
    """R20-H1：gut_face 缺失/非 dict 原在分片计划（orchestrator.py:616）
    崩溃。"""
    recipe = _full_recipe(project, tmp_path)
    if gut_face is None:
        recipe.pop("gut_face")
    else:
        recipe["gut_face"] = gut_face
    recipe["recipe_hash"] = recipe_hash(recipe)
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe)
@pytest.mark.parametrize("gherkin_face", [None, 7, "x",
                                             {"features": 7},
                                             {"features": [{"source": "s"}]}])
def test_api_run_canonical_bad_gherkin_face_is_domain_error(
        project, tmp_path, gherkin_face):
    """R20-H1：gherkin_face/features/key 原在 feature key 展开
    （orchestrator.py:878 / 1448）崩溃或静默错配。"""
    recipe = _full_recipe(project, tmp_path)
    if gherkin_face is None:
        recipe.pop("gherkin_face")
    else:
        recipe["gherkin_face"] = gherkin_face
    recipe["recipe_hash"] = recipe_hash(recipe)
    with pytest.raises(MeasurementError):
        run_measurement(project, _targets(project), recipe)
def test_real_cli_rejects_non_dict_recipe_root(tmp_path):
    payload = _cli([1, 2], tmp_path)
    assert "must be a JSON object" in payload["summary"]["error"]
def test_real_cli_rejects_bad_exclusion_row(tmp_path):
    payload = _cli({
        "recipe_version": RECIPE_VERSION,
        "exclusions": ["x"],
        "recipe_hash": "x",
    }, tmp_path)
    assert "exclusion row must be an object" in payload["summary"]["error"]
def test_real_cli_rejects_bad_toolchain(tmp_path):
    payload = _cli(_legal_recipe(toolchain=7), tmp_path)
    assert "toolchain" in payload["summary"]["error"]
