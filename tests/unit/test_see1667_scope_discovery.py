"""SEE-1667 §SPEC-010（R-BUG-6）：`measure scope` 缺省项目根沿家族契约发现。

无旗标时从 CWD 向上查找最近的 `project.godot`（与 `measure suite` 同一
发现契约）；整条路径都没有才具名失败（family 文案 + `pass --project-root
explicitly`），exit 1、单个 ok=false JSON。显式 `--project-root` 分支
行为不变（不存在的显式路径仍是具名的 project root not found）。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main


def _make_project(root):
    root.mkdir(parents=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="p"\n',
        encoding="utf-8")
    (root / "scenes").mkdir()
    return root


def test_no_project_godot_anywhere_named_failure(tmp_path, capsys, monkeypatch):
    cwd = tmp_path / "plain"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    rc = cli_main(["measure", "scope"])
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert rc == 1
    assert doc["ok"] is False
    assert "could not discover a Godot project root" in doc["summary"]["error"]
    assert "pass --project-root explicitly" in doc["summary"]["error"]
    assert doc["failures"][0]["reason"] == doc["summary"]["error"]


def test_discovers_upward_from_subdirectory(tmp_path, capsys, monkeypatch):
    root = _make_project(tmp_path / "proj")
    monkeypatch.chdir(root / "scenes")
    rc = cli_main(["measure", "scope"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
    assert doc["summary"]["project_root"] == str(root)


def test_cwd_is_project_root_unchanged(tmp_path, capsys, monkeypatch):
    root = _make_project(tmp_path / "proj")
    monkeypatch.chdir(root)
    rc = cli_main(["measure", "scope"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["summary"]["project_root"] == str(root)


def test_explicit_missing_root_named_failure_unchanged(tmp_path, capsys):
    rc = cli_main(["measure", "scope", "--project-root",
                   str(tmp_path / "nowhere")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert f"project root not found: {tmp_path / 'nowhere'}" \
        in doc["summary"]["error"]
