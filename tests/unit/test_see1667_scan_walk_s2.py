"""SEE-1667 编码第二批 S1 残余三例的常驻行为钉（§SPEC-003 判据澄清；
复核第三批目标3——回退 scanwalk.py 与 complexity/collector.py 到
722cda1 时本文件变红）。

- 符号链接指向不可读目录内的条目：三命令单 JSON 零 traceback、记账；
- 断链的 *.gd：按不可读文件记账并让 gate 判红（不静默跳过）；
- 同一个不可读目录在 complexity 里只记一次。
"""

from __future__ import annotations

import json
import os
import shutil

import pytest

from godot_qa_toolkit.cli import main as cli_main


def _locked_tree(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "secret.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tget_tree()\n", encoding="utf-8")
    visible = tmp_path / "visible"
    visible.mkdir()
    (visible / "into_locked.gd").symlink_to(locked / "secret.gd")
    (tmp_path / "app.gd").write_text("extends RefCounted\nfunc ok() -> int:"
                                     "\n\treturn 1\n", encoding="utf-8")
    os.chmod(locked, 0)
    return locked


@pytest.mark.parametrize("argv,tool", [
    (["measure", "arch"], "measure.arch"),
    (["measure", "complexity"], "measure.complexity"),
])
def test_symlink_into_unreadable_dir_accounted(tmp_path, capsys, argv, tool):
    locked = _locked_tree(tmp_path)
    try:
        rc = cli_main(argv + [str(tmp_path)])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert doc["ok"] is False
        assert doc["tool"] == tool
        assert doc["summary"]["unparseable"] >= 1
    finally:
        os.chmod(locked, 0o755)


def test_symlink_into_unreadable_dir_parity_accounted(tmp_path, capsys):
    locked = _locked_tree(tmp_path)
    try:
        report = tmp_path / "parity.json"
        rc = cli_main(["measure", "parity", str(tmp_path),
                       "--project-root", str(tmp_path),
                       "--report", str(report)])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert doc["summary"]["read_error"] >= 1
    finally:
        os.chmod(locked, 0o755)


def test_broken_gd_symlink_accounted_and_gate_red(tmp_path, capsys):
    (tmp_path / "dangling.gd").symlink_to(tmp_path / "nowhere.gd")
    (tmp_path / "app.gd").write_text("extends RefCounted\nfunc ok() -> "
                                     "int:\n\treturn 1\n", encoding="utf-8")
    rc = cli_main(["measure", "arch", str(tmp_path)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["unparseable"] >= 1
    assert any("dangling.gd" in str(f.get("file", ""))
               for f in doc["failures"])


def test_same_unreadable_dir_counted_once_in_complexity(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    os.chmod(locked, 0)
    try:
        rc = cli_main(["measure", "complexity", str(tmp_path),
                       "--warn", "10", "--max", "15"])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 1
        locked_rows = [f for f in doc["failures"]
                       if "locked" in str(f.get("file", ""))]
        assert len(locked_rows) == 1, locked_rows
    finally:
        os.chmod(locked, 0o755)


def test_suffix_mismatched_symlink_not_accounted(tmp_path, capsys):
    """复核第三批目标3 + 第五批改场景（探针 r4 G2）：后缀不匹配的符号
    链接指向**被扫描树之外**不可读目录里的目标（目标所在目录 chmod 000）
    ——不 stat 目标、不进候选、不记账、不判红。"""
    outside = tmp_path.parent / (tmp_path.name + "-locked")
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    os.chmod(outside, 0)
    try:
        (tmp_path / "notes.txt").symlink_to(outside / "secret.txt")
        (tmp_path / "app.gd").write_text(
            "extends RefCounted\nfunc ok() -> int:\n\treturn 1\n",
            encoding="utf-8")
        rc = cli_main(["measure", "arch", str(tmp_path)])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert doc["ok"] is True
        assert doc["summary"]["unparseable"] == 0
    finally:
        os.chmod(outside, 0o755)
        shutil.rmtree(outside, ignore_errors=True)


def test_enterable_but_not_statable_dir_as_root_accounted(tmp_path, capsys):
    """复核第五批目标1（探针 r4 G1）：被扫描目录「可读但不可进入」（mode
    0444：能列目录，不能 stat 里面的条目）且被**显式当作扫描根**传入
    （arch / complexity 的 paths 与 parity 的 --project-root 都传 0444
    目录本身，与探针 r4 G1 同形）——三命令单 JSON、零 traceback、记账；
    处理器内不得再 stat 条目（修前处理器里的 entry.is_dir() 对同一
    PermissionError 重抛裸 traceback）。"""
    d = tmp_path / "r-only"
    d.mkdir()
    (d / "inner.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tget_tree()\n", encoding="utf-8")
    os.chmod(d, 0o444)  # 可读（能列目录）不可进入（不能 stat 条目）
    try:
        for argv, tool in (
                (["measure", "arch"], "measure.arch"),
                (["measure", "complexity"], "measure.complexity")):
            rc = cli_main(argv + [str(d)])
            captured = capsys.readouterr()
            doc = json.loads(captured.out)
            assert rc == 1
            assert doc["ok"] is False
            assert doc["tool"] == tool
            assert doc["summary"]["unparseable"] >= 1
            assert "Traceback" not in captured.err
        report = tmp_path / "parity.json"
        rc = cli_main(["measure", "parity", str(d),
                       "--project-root", str(d),
                       "--report", str(report)])
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert rc == 0
        assert doc["summary"]["read_error"] >= 1
        assert "Traceback" not in captured.err
        assert "Traceback" not in captured.err
    finally:
        os.chmod(d, 0o755)


def test_parity_symlink_loop_accounted_single_json(tmp_path, capsys):
    """探针 r3 E1：.gd 符号链接成环 → parity 单 JSON、零 traceback、
    记账（read_error），不再裸 RuntimeError: Symlink loop。"""
    (tmp_path / "node.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tget_tree()\n", encoding="utf-8")
    (tmp_path / "a.gd").symlink_to(tmp_path / "b.gd")
    (tmp_path / "b.gd").symlink_to(tmp_path / "a.gd")
    report = tmp_path / "parity.json"
    rc = cli_main(["measure", "parity", str(tmp_path),
                   "--project-root", str(tmp_path),
                   "--report", str(report)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 0
    assert doc["ok"] is True
    assert "Traceback" not in captured.err
    loop_rows = [f for f in doc["files"] if f["file"].endswith(
        ("a.gd", "b.gd"))]
    assert loop_rows, "环符号链接必须记账"
    assert all(f["parse"] == "read_error" for f in loop_rows)
    assert doc["summary"]["read_error"] >= 2
