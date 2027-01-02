"""SEE-1667 §SPEC-017（并入项 2 / SCAN-18）：dry-run 对缺失的显式目标与
实跑同构。

单文件目标存在性校验提到 plan_only 早退之前：显式目标不存在时 dry-run
与实跑同为具名 `mutation target not found`、exit 1，不再出 rc=0 的
计划面；实跑行为不变（`tests/unit/test_see1576_r4_r5.py` 的既有钉
保持绿）。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import subprocess

from godot_qa_toolkit.cli import main as cli_main


def _toy_repo(tmp_path):
    root = tmp_path / "toy"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="toy"\n',
        encoding="utf-8")
    (root / "calc.gd").write_text(
        "extends RefCounted\n\n\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b\n", encoding="utf-8")
    for argv in (
        ["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c",
         "user.email=t@l", "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *argv], check=True,
                       capture_output=True)
    return root


def test_dry_run_missing_explicit_target_named_failure(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    rc = cli_main(["mutation", "nonexistent.gd", "--project-root",
                   str(root), "--dry-run"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert "mutation target not found" in doc["summary"]["error"]
    assert "nonexistent.gd" in doc["summary"]["error"]


def test_dry_run_missing_target_select_full_named_failure(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    rc = cli_main(["mutation", "nonexistent.gd", "--project-root",
                   str(root), "--dry-run", "--select", "full"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert "mutation target not found" in doc["summary"]["error"]


def test_real_run_missing_target_unchanged(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    rc = cli_main(["mutation", "nonexistent.gd", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert "mutation target not found" in doc["summary"]["error"]


def test_dry_run_existing_target_plan_only_unchanged(tmp_path, capsys):
    root = _toy_repo(tmp_path)
    rc = cli_main(["mutation", "calc.gd", "--project-root", str(root),
                   "--dry-run"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["summary"]["selection_mode"] == "plan_only"
