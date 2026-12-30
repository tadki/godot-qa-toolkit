"""真机车道：由 tests/unit/test_see1769_exclude_paths.py 搬入的真机用例。"""

from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info

import pytest

from tests.support.exclude_paths_helpers import _project, _run_cli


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
