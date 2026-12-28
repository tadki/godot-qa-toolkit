"""exclude-paths 测试共用夹具（纯移动自 test_see1769_exclude_paths）。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.unit.gherkin_fixtures import make_addon_project

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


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
