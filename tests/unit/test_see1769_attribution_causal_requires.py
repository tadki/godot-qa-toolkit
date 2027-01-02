"""SEE-1769 §SPEC-006：`measure run --attribution-causal` 缺
`--test-attribution` 时在完整测量前具名失败（exit 1、单 JSON、零引擎）。

判据（J-006）：
- `summary.error == failures[0].reason` 且文案含
  `--attribution-causal requires --test-attribution` 与修正做法；
- 引擎账为 0、源树字节不变、`.qa-cache` 下没有新备份记录；
- 其余参数组合（同时带 `--test-attribution` 或两个都不带）不被本前置
  拦截（既有回归见 J-006 第二条 pytest 命令）。
"""


from __future__ import annotations

import hashlib  # gazelle:include_dep //:cli_subproc_py_info
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

from tests.unit.gherkin_fixtures import make_addon_project  # noqa: E402

TARGET_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func work(n: int) -> int:\n"
    "\tvar acc = 0\n"
    "\tfor i in range(n):\n"
    "\t\tacc += i\n"
    "\treturn acc\n"
)


def _tree_hashes(root: Path) -> dict[str, str]:
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(
            p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*")) if p.is_file()
    }


def _project(tmp_path: Path) -> Path:
    project = make_addon_project(tmp_path / "proj")
    (project / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="measure"\n',
        encoding="utf-8")
    (project / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (project / "tests" / "unit" / "test_ok.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
        encoding="utf-8")
    (project / "src_game").mkdir(parents=True, exist_ok=True)
    (project / "src_game" / "calc.gd").write_text(
        TARGET_SRC, encoding="utf-8")
    return project


def _recipe(project: Path, tmp_path: Path) -> Path:
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return path


def test_attribution_causal_without_test_attribution_fails_before_measure(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    recipe = _recipe(project, tmp_path)
    out = tmp_path / "report.json"
    marker = tmp_path / "engine_launched"
    wrapper = tmp_path / "godot-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"echo launched >> {marker}\n"
        "echo '4.6.2-stable.official.stub'\n"
        "exit 0\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    before = _tree_hashes(project)
    env = dict(os.environ)
    env.update({"PYTHONPATH": str(SRC), "GQT_GODOT_BIN": str(wrapper),
                "GQT_AUTO_IMPORT": "0"})
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure", "run",
         str(project / "src_game" / "calc.gd"),
         "--project-root", str(project), "--recipe", str(recipe),
         "--out", str(out), "--attribution-causal"],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert "Traceback" not in proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["tool"] == "measure.run"
    assert doc["ok"] is False
    msg = doc["summary"]["error"]
    assert msg == doc["failures"][0]["reason"], doc
    assert "--attribution-causal requires --test-attribution" in msg, msg
    assert "--test-attribution" in msg and "pass" in msg.lower(), msg
    assert not marker.exists(), "no engine process may be launched"
    assert not out.exists(), "no measurement report may be written"
    assert _tree_hashes(project) == before
    backups = project / ".qa-cache"
    assert not backups.exists() or not any(backups.rglob("started.json")), (
        "no backup records may be created before the causal precondition")


def test_causal_precheck_allows_valid_combinations(tmp_path: Path) -> None:
    from godot_qa_toolkit.cli import build_parser

    parser = build_parser()
    base = ["measure", "run", "x.gd", "--recipe", "r.json", "--out", "o.json"]
    causal = parser.parse_args(base + ["--attribution-causal"])
    both = parser.parse_args(base + ["--test-attribution",
                                     "--attribution-causal"])
    default = parser.parse_args(base)
    from godot_qa_toolkit.cli import _measure_causal_arg_error

    assert _measure_causal_arg_error(causal) is not None
    assert _measure_causal_arg_error(both) is None
    assert _measure_causal_arg_error(default) is None
