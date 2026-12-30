"""SEE-1769 §SPEC-005：`gherkin compile` 的 positional feature 与
`--keys` 互斥——同时给出时在任何写入前具名失败，不静默丢弃显式参数。

判据（J-005）：
- exit 1、stdout 恰一个 JSON、`summary.error == failures[0].reason` 且
  文案含 `--keys`；
- 加 `--write`：命令前后 `<P>/gherkin` 递归字节一致；
- 加 `--out-dir <D>`：`D` 不被创建也不被修改；
- 非法 key（不存在的 key、含 `--out-dir` 指向非空调用方目录）：既有
  `addon_error` / `suite_error` 具名失败不变，零写入。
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


def _run_cli(*argv: str) -> tuple[int, dict, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *argv],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    return proc.returncode, json.loads(proc.stdout), proc.stderr


def _tree_state(root: Path) -> list[tuple]:
    if not root.exists():
        return []
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out.append((rel, "dir"))
        else:
            out.append((rel, "file", hashlib.sha256(p.read_bytes()).hexdigest()))
    return out


def _project(tmp_path: Path) -> Path:
    return make_addon_project(tmp_path / "proj")


def test_positional_feature_plus_keys_fails_before_write(tmp_path: Path) -> None:
    project = _project(tmp_path)
    feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    before_tree = _tree_state(project)
    rc, doc, err = _run_cli(
        "gherkin", "compile", str(feature), "--keys", "demo",
        "--project-root", str(project), "--write")
    assert rc == 1, (rc, doc, err)
    assert "Traceback" not in err
    assert doc["tool"] == "gherkin"
    assert doc["ok"] is False
    assert doc["summary"]["error"] == doc["failures"][0]["reason"]
    assert "--keys" in doc["summary"]["error"], doc["summary"]
    assert not (project / "gherkin").exists(), "no products may be written"
    assert _tree_state(project) == before_tree


def test_positional_feature_plus_keys_out_dir_not_created_or_modified(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    absent = project / "private_out"
    before_tree = _tree_state(project)
    rc, doc, err = _run_cli(
        "gherkin", "compile", str(feature), "--keys", "demo",
        "--project-root", str(project), "--out-dir", str(absent))
    assert rc == 1, (rc, doc, err)
    assert doc["ok"] is False
    assert doc["summary"]["error"] == doc["failures"][0]["reason"]
    assert "--keys" in doc["summary"]["error"]
    assert not absent.exists(), "explicit out-dir must not be created"
    assert _tree_state(project) == before_tree

    existing = project / "existing_out"
    existing.mkdir()
    (existing / "caller.txt").write_text("keep\n", encoding="utf-8")
    before_existing = _tree_state(existing)
    before_tree2 = _tree_state(project)
    rc2, doc2, err2 = _run_cli(
        "gherkin", "compile", str(feature), "--keys", "demo",
        "--project-root", str(project), "--out-dir", str(existing),
        "--write")
    assert rc2 == 1, (rc2, doc2, err2)
    assert doc2["ok"] is False
    assert doc2["summary"]["error"] == doc2["failures"][0]["reason"]
    assert _tree_state(existing) == before_existing
    assert _tree_state(project) == before_tree2


def test_invalid_key_with_nonempty_out_dir_keeps_named_failure_zero_writes(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    out_dir = project / "caller_dir"
    out_dir.mkdir()
    (out_dir / "sentinel.txt").write_text("do not touch\n", encoding="utf-8")
    before_out = _tree_state(out_dir)
    before_project = _tree_state(project)
    rc, doc, err = _run_cli(
        "gherkin", "compile", "--keys", "no_such_key",
        "--project-root", str(project), "--out-dir", str(out_dir),
        "--write")
    assert rc == 1, (rc, doc, err)
    assert "Traceback" not in err
    assert doc["ok"] is False
    assert doc["summary"].get("addon_error") is True \
        or doc["summary"].get("suite_error") is True, doc["summary"]
    tag = "addon_error" if doc["summary"].get("addon_error") \
        else "suite_error"
    assert doc["failures"][0]["reason"] == \
        f"{tag}: {doc['summary']['error']}"
    assert "no_such_key" in doc["summary"]["error"]
    assert _tree_state(out_dir) == before_out
    assert _tree_state(project) == before_project
    assert list(project.glob(".gqt-run-*")) == []


def test_positional_feature_plus_keys_dry_compile_also_fails(
        tmp_path: Path) -> None:
    project = _project(tmp_path)
    feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    rc, doc, err = _run_cli(
        "gherkin", "compile", str(feature), "--keys", "demo",
        "--project-root", str(project))
    assert rc == 1, (rc, doc, err)
    assert doc["ok"] is False
    assert doc["summary"]["error"] == doc["failures"][0]["reason"]
    assert "--keys" in doc["summary"]["error"]
    assert not (project / "gherkin").exists()
