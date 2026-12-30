"""SEE-1667 §SPEC-009（R-BUG-4）：干净树上 `mutation --dry-run` 仍给出 plan。

无派生目标时 dry-run 不再停在目标推导的错误信封（修前 stdout 无 plan
键，runbook 首用路径「先 dry-run 拿 plan」拿不到）；改为 plan_blocked
形态——exit code 保持 1，stdout 带 plan 的问题清单与成本估计，并以
具名原因说明没有可变异目标。非 dry-run 的既有错误信封不变。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import subprocess

from godot_qa_toolkit.cli import main as cli_main


def _git_toy_repo(tmp_path):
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


def test_dry_run_clean_tree_still_emits_plan(tmp_path, capsys):
    root = _git_toy_repo(tmp_path)
    rc = cli_main(["mutation", "--dry-run", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["error"] == "plan_blocked"
    plan = doc["summary"]["plan"]
    assert plan["problems"], "plan must carry the named no-targets problem"
    hit = [p for p in plan["problems"]
           if p["code"] == "mutation_targets_missing"]
    assert hit and hit[0]["severity"] == "error"
    assert "no changed .gd files" in hit[0]["evidence"]["reason"]
    assert plan["estimated_costs"], "plan must carry cost estimates"
    assert "no changed .gd files" in doc["failures"][0]["reason"]


def test_non_dry_run_no_targets_error_envelope_unchanged(tmp_path, capsys):
    root = _git_toy_repo(tmp_path)
    rc = cli_main(["mutation", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert "no changed .gd files" in doc["summary"]["error"]
    assert "plan" not in doc["summary"], (
        "non-dry-run derivation failure keeps the bare error envelope")


def test_dry_run_with_changed_target_unaffected(tmp_path, capsys):
    root = _git_toy_repo(tmp_path)
    (root / "calc.gd").write_text(
        "extends RefCounted\n\n\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b + 1\n", encoding="utf-8")
    rc = cli_main(["mutation", "--dry-run", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert doc["summary"]["selection_mode"] == "plan_only"
    assert rc == 0


def test_dry_run_non_git_repo_fix_text_follows_cause(tmp_path, capsys):
    """复核返工顺手项：fix 文案随原因走——非 git 仓不套「改产品文件」。"""
    root = tmp_path / "plain"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="p"\n',
        encoding="utf-8")
    rc = cli_main(["mutation", "--dry-run", "--project-root", str(root)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["error"] == "plan_blocked"
    hit = [p for p in doc["summary"]["plan"]["problems"]
           if p["code"] == "mutation_targets_not_git"]
    assert hit
    assert "production .gd file" not in hit[0]["fix"], \
        "非 git 仓的原因不得套「改产品文件」文案"
    assert "pass target files explicitly" in hit[0]["fix"]
    assert "mutation_targets_not_git:" in doc["failures"][0]["reason"]
