"""SEE-1769 §SPEC-007：`measure suite --exclude gut_dir:<形态>:<理由>` 的
等价路径形态与子目录排除必须一致生效；未命中时具名披露。

判据（J-007）：
- 参数化等价形态 `tests/old`、`res://tests/old`、`res://tests/old/`、
  `./tests/old`、`/tests/old` 经 `measure suite --exclude` 写进 recipe 后
  `measure run` 的懒基线面与插桩分片面都不含 `tests/old` 下的脚本；
- 子目录排除：`.gutconfig.json` 面目录 `res://tests` + `include_subdirs`
  为真时排除 `tests/unit/legacy`，该子目录脚本不执行、其余照跑（真机
  证据见文件尾 `real_godot` 用例）；
- 未命中：排除条目匹配不到任何面目录时 `summary.unmatched_exclusions`
  点名并打一行 stderr，`ok` 不翻；
- `gut run` 读 `.gqt-scope.json` 的 `tests.exclude` 用同一判定出处。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

from gherkin_fixtures import make_addon_project  # noqa: E402

FORMS = [
    "tests/old",
    "res://tests/old",
    "res://tests/old/",
    "./tests/old",
    "/tests/old",
]


def _project(tmp_path: Path) -> Path:
    project = make_addon_project(tmp_path / "proj", gutconfig=False)
    (project / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="ex"\n',
        encoding="utf-8")
    (project / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests"], "include_subdirs": True,
        "prefix": "test_"}), encoding="utf-8")
    for rel in ("tests/unit/test_keep.gd",
                "tests/unit/legacy/test_legacy.gd",
                "tests/old/test_old.gd"):
        p = project / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("extends GutTest\nfunc test_ok():\n\tassert_true(true)\n",
                     encoding="utf-8")
    return project


def _run_cli(*argv: str) -> tuple[int, dict, str]:
    # S7 单源：CLI 子进程 env 经 tests/support 工厂构造（保留 GQT_* 开关）
    from tests.support.real_godot import engine_subprocess_env

    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *argv],
        capture_output=True, text=True,
        env=engine_subprocess_env(keep_gqt_switches=True,
                                  extra={"PYTHONPATH": str(SRC)}),
        cwd=str(REPO), timeout=120)
    return proc.returncode, json.loads(proc.stdout), proc.stderr


@pytest.mark.parametrize("form", FORMS)
def test_equivalent_path_forms_exclude_dir_from_run_faces(
        tmp_path: Path, form: str) -> None:
    project = _project(tmp_path)
    recipe = tmp_path / "recipe.json"
    rc, suite_doc, err = _run_cli(
        "measure", "suite", "--project-root", str(project), "--out",
        str(recipe), "--exclude", f"gut_dir:{form}:excluded-old-tests")
    assert rc == 0, (form, rc, suite_doc, err)
    recipe_doc = json.loads(recipe.read_text(encoding="utf-8"))

    from godot_qa_toolkit.measurement.arms_stage import _arm_plans
    from godot_qa_toolkit.measurement.orchestrator import (
        _gutconfig_face_args, gut_dirs_after_exclusions)

    dirs = gut_dirs_after_exclusions(recipe_doc)
    assert "tests/old" not in dirs and "res://tests/old" not in dirs, dirs
    face = _gutconfig_face_args(recipe_doc)
    assert all("tests/old" not in a for a in face), face
    plans = _arm_plans(project, recipe_doc, None, 2)
    joined = json.dumps(plans)
    assert "tests/old" not in joined, plans
    # 被排除目录的脚本不在任何面：其余脚本仍被收集
    assert any("tests/unit" in json.dumps(p) for p in plans), plans


def test_subdirectory_exclusion_removes_only_that_subtree(tmp_path: Path) -> None:
    project = _project(tmp_path)
    recipe = tmp_path / "recipe.json"
    rc, suite_doc, err = _run_cli(
        "measure", "suite", "--project-root", str(project), "--out",
        str(recipe), "--exclude",
        "gut_dir:tests/unit/legacy:legacy-tests-excluded")
    assert rc == 0, (rc, suite_doc, err)
    recipe_doc = json.loads(recipe.read_text(encoding="utf-8"))
    from godot_qa_toolkit.measurement.exclusion_face import (
        gut_face_gut_args, scripts_for_dir)
    from godot_qa_toolkit.measurement.orchestrator import (
        gut_dirs_after_exclusions)

    dirs = gut_dirs_after_exclusions(recipe_doc)
    assert dirs == ["res://tests"], dirs
    args = gut_face_gut_args(project, recipe_doc)
    assert any(a.startswith("-gdir=") for a in args), args
    scripts = scripts_for_dir(project, recipe_doc, "res://tests")
    assert all("legacy" not in s for s in scripts), scripts
    assert any(s.endswith("tests/unit/test_keep.gd") for s in scripts), scripts


def test_unmatched_exclusion_is_named_and_does_not_flip_ok(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    recipe = tmp_path / "recipe.json"
    rc, doc, err = _run_cli(
        "measure", "suite", "--project-root", str(project), "--out",
        str(recipe), "--exclude",
        "gut_dir:tests/does_not_exist:no-such-dir")
    assert rc == 0, (rc, doc, err)
    assert doc["ok"] is True
    recipe_doc = json.loads(recipe.read_text(encoding="utf-8"))
    from godot_qa_toolkit.measurement.exclusion_face import (
        unmatched_exclusions)

    unmatched = unmatched_exclusions(project, recipe_doc)
    assert "tests/does_not_exist" in unmatched, unmatched
    assert any("does_not_exist" in str(x) for x in doc["summary"].get(
        "unmatched_exclusions", [])), doc["summary"]
    assert "tests/does_not_exist" in err, err


def test_gut_run_uses_same_tests_exclude_predicate_for_subdirs(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "dir", "value": "src"}]},
        "tests": {"exclude": [{"kind": "dir", "value": "tests/unit/legacy",
                               "reason": "legacy excluded"}]},
    }), encoding="utf-8")
    rc, doc, err = _run_cli(
        "gut", "run", "--project-root", str(project), "--jobs", "1",
        "--tests", "res://tests/unit/legacy/")
    # 目录面若仍含 legacy，会枚举出它的测试；被排除即空选面具名失败
    assert rc == 1, (rc, doc, err)
    assert doc["summary"]["error"].startswith("empty selection"), doc


# ---------- 真机组：真实引擎执行证据 ----------

@pytest.mark.real_godot
def test_real_godot_subdir_exclusion_execution_evidence(tmp_path) -> None:
    from tests.support.real_godot import (engine_import_project,
                                          require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    import shutil

    project = _project(tmp_path)
    shutil.copytree(require_gut_addon_src(), project / "addons" / "gut",
                    dirs_exist_ok=True)
    engine_import_project(project, godot_bin=godot_bin, timeout=600)
    recipe = tmp_path / "recipe.json"
    rc, suite_doc, err = _run_cli(
        "measure", "suite", "--project-root", str(project), "--out",
        str(recipe), "--exclude",
        "gut_dir:tests/unit/legacy:legacy-tests-excluded")
    assert rc == 0, (rc, suite_doc, err)
    recipe_doc = json.loads(recipe.read_text(encoding="utf-8"))
    from godot_qa_toolkit.measurement.exclusion_face import gut_face_gut_args

    args = gut_face_gut_args(project, recipe_doc)
    # S5 单源：真机引擎拉起一律经 tests/support 的 run_engine（env 走
    # engine_subprocess_env 单源工厂）。
    from tests.support.real_godot import run_engine

    proc = run_engine(
        [godot_bin, "--headless", "--path", str(project),
         "-s", "res://addons/gut/gut_cmdln.gd", *args, "-gexit"],
        godot_bin=godot_bin, timeout=300)
    out = (proc.stdout or "") + (proc.stderr or "")
    assert "tests/unit/test_keep.gd" in out, out[-2000:]
    assert "legacy" not in out.lower(), out[-2000:]
