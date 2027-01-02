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


def _in_process_cli_baseline(project: Path, tmp_path: Path,
                             baseline_doc) -> dict:
    """baseline 在双臂之后加载，真实子进程会拉起整条 GUT 流水线；
    进程内 CLI（build_parser → args.func，与二进制同一代码路径）+
    FakeGodot 保持真实 CLI 语义且不依赖真机。"""
    import io
    import subprocess as sp
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    from tests.support.canonical_report import FakeGodot

    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_legal_recipe()), encoding="utf-8")
    baseline = _write_json(tmp_path / "baseline.json", baseline_doc)
    out_path = tmp_path / "out.json"
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path),
        "--stability-baseline", baseline,
        "--out", str(out_path)])
    # §SPEC-075：CI 纯净环境无 godot——CLI 前置校验需 GQT_GODOT_BIN
    # 指向存在且可执行的二进制（FakeGodot 负责 GUT 执行，不依赖真机）
    old_bin = os.environ.get("GQT_GODOT_BIN")
    os.environ["GQT_GODOT_BIN"] = sys.executable
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run"
    assert payload["ok"] is False
    assert payload["summary"]["measurement_error"] is True
    return payload


def _write_json(path: Path, doc) -> str:
    path.write_text(json.dumps(doc, allow_nan=True), encoding="utf-8")
    return str(path)

def test_real_cli_rejects_bad_gut_face(tmp_path):
    payload = _cli(_legal_recipe(gut_face=7), tmp_path)
    assert "gut_face" in payload["summary"]["error"]
def test_real_cli_rejects_bad_baseline_replay_field(project, tmp_path):
    payload = _in_process_cli_baseline(project, tmp_path, _baseline_doc(
        crap={"records": [{"function_id": "res://a.gd::f",
                           "crap_line": 7}]}))
    assert "crap_line" in payload["summary"]["error"]
def test_real_cli_rejects_bool_total_baseline(project, tmp_path):
    payload = _in_process_cli_baseline(project, tmp_path, _baseline_doc(
        unions=[{
            "file": "res://a.gd",
            "union": {"per_fid": [{"fid": "f", "covered_line_ids": [1],
                                   "total": True}]}}]))
    assert "'total' must be a" in payload["summary"]["error"]
def test_build_rejects_blank_entry_like_verify(project):
    """§SPEC-068 跨命令反例①：空白 entry 不得再由 build 产出后被 verify
    拒绝——build 与 verify 对 entry 采用同一 strip 非空规则。"""
    recipe, error = build_recipe(project, exclusions=[
        {"scope": "gut_dir", "entry": "   ", "reason": "r"}])
    assert recipe is None and error and "scope/entry" in error
@pytest.mark.parametrize("dirs", [
    [1], ["res://a/", ""], ["   "], "res://tests/", {"a": 1},
])
def test_build_rejects_illegal_gutconfig_dirs(project, dirs):
    """§SPEC-068 跨命令反例②：gutconfig dirs 含非 str / 空白项或非列表
    时 build 直接拒绝——不再产出会被自家 verify 拒绝的 recipe。"""
    (project / ".gutconfig.json").write_text(json.dumps({"dirs": dirs}))
    recipe, error = build_recipe(project)
    assert recipe is None and error and "dirs" in error, dirs
def test_build_verify_roundtrip_legal_control(project):
    """合法路径不变：build 产物（非空 dirs/features）必过 verify。"""
    recipe, error = build_recipe(project)
    assert error is None
    assert verify_recipe(recipe) == (True, None)
def test_verify_dirs_elements_strip_aligned_with_build():
    """§SPEC-068/R23 残余：verify 侧 gut_face.dirs 元素与 build 同一
    strip 非空规则——纯空白元素拒绝、含空白但非空白目录合法。"""
    reason = _verify_recipe_err(_legal_recipe(gut_face={"dirs": ["   "]}))
    assert "dirs" in reason
    ok, err = verify_recipe(
        _legal_recipe(gut_face={"dirs": [" res://tests/"]}))
    assert (ok, err) == (True, None)
def test_verify_rejects_empty_faces_structural_errors_first():
    """§SPEC-068：空 features/dirs 拒绝（与 build 非空要求一致）；面结构
    错误优先于面空性——dirs 空列表不得抢在 gherkin_face 类型错之前。"""
    recipe = {
        "recipe_version": RECIPE_VERSION,
        "gut_face": {"dirs": []},
        "gherkin_face": {"features": []},
        "toolchain": {},
        "exclusions": [],
    }
    recipe["recipe_hash"] = recipe_hash(recipe)
    reason = _verify_recipe_err(recipe)
    assert "dirs" in reason or "features" in reason
    # 结构错误优先：gherkin_face 类型错不被 dirs 空列表抢先
    recipe2 = {
        "recipe_version": RECIPE_VERSION,
        "gut_face": {"dirs": []},
        "gherkin_face": 7,
        "toolchain": {},
        "exclusions": [],
    }
    recipe2["recipe_hash"] = recipe_hash(recipe2)
    assert "gherkin_face" in _verify_recipe_err(recipe2)
@pytest.mark.parametrize("scope", [[], {}, ["gut_dir"], {"a": 1}])
def test_verify_rejects_unhashable_scope_gracefully(scope):
    """§SPEC-069 hardener: a non-str / unhashable exclusion scope must be a
    graceful domain rejection — never a TypeError escaping from the
    `scope not in LEGAL_SCOPES` frozenset membership test."""
    reason = _verify_recipe_err(_legal_recipe(exclusions=[
        {"scope": scope, "entry": "x", "reason": "r"}]))
    assert "scope" in reason
def test_verify_rejects_empty_dirs_with_valid_features():
    """§SPEC-069 hardener: empty `gut_face.dirs` is rejected on its own even
    when the acceptance face is structurally valid and non-empty (the face
    emptiness gate must not rely on another face being empty to fire)."""
    reason = _verify_recipe_err(_legal_recipe(gut_face={"dirs": []}))
    assert "dirs" in reason
def test_verify_rejects_empty_features_with_valid_dirs():
    """§SPEC-069 hardener: empty `gherkin_face.features` is rejected on its
    own even when the gut face is structurally valid and non-empty."""
    reason = _verify_recipe_err(_legal_recipe(gherkin_face={"features": []}))
    assert "features" in reason
