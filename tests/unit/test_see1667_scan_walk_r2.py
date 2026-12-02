"""SEE-1667 复核返工 R1：scanwalk 回归钉（§SPEC-003 判据澄清）。

- 不可读目录按不可读文件同纪律记账：arch/complexity 进 unparseable
  （计入 gate 判定）、parity 进 read_error/cc_unmeasured；三命令都是
  单个 JSON、零 traceback，不再裸抛 PermissionError。
- 目录符号链接不跟随（与基点 rglob 同口径）：`loop -> .` 不展开、
  同一违规不重复计数。
- complexity 输出顺序保持「全部 .gd 排序、后全部 .py 排序」。
- 对照：隐藏目录/依赖目录仍剪枝；显式传入隐藏目录下的路径仍生效。
"""

from __future__ import annotations

import json
import os
import stat

import pytest

from godot_qa_toolkit.cli import main as cli_main


def _write(p, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _locked_dir(tmp_path):
    d = tmp_path / "locked"
    d.mkdir()
    _write(d / "secret.gd", "extends Node\nfunc f() -> void:\n\tget_tree()\n")
    _write(tmp_path / "app.gd", "extends RefCounted\nfunc ok() -> int:\n\treturn 1\n")
    os.chmod(d, 0)
    return d


def _restore(d):
    os.chmod(d, 0o755)


@pytest.mark.parametrize("argv_tail,tool", [
    (["measure", "arch"], "measure.arch"),
    (["measure", "complexity", "--warn", "10", "--max", "15"],
     "measure.complexity"),
])
def test_unreadable_dir_accounted_single_json(tmp_path, capsys, argv_tail, tool):
    d = _locked_dir(tmp_path)
    try:
        rc = cli_main(argv_tail + [str(tmp_path)])
        captured = capsys.readouterr()
        doc = json.loads(captured.out)  # 恰好一个可解析 JSON
        assert rc == 1
        assert doc["ok"] is False
        assert doc["tool"] == tool
        assert doc["summary"]["unparseable"] >= 1, "不可读目录必须记账"
        assert any("locked" in str(f.get("file", "")) for f in doc["failures"])
        assert "Traceback" not in captured.err
    finally:
        _restore(d)


def test_unreadable_dir_parity_accounted(tmp_path, capsys):
    d = _locked_dir(tmp_path)
    try:
        # 复核第三批目标2：--report 指到 tmp_path——修前默认写 CWD 的
        # parity.json，快车道会在仓库根留未跟踪文件。
        report = tmp_path / "parity.json"
        rc = cli_main(["measure", "parity", str(tmp_path),
                       "--project-root", str(tmp_path),
                       "--report", str(report)])
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert rc == 0
        assert doc["summary"]["read_error"] >= 1, "不可读目录必须记账"
        assert any("locked" in f["file"] for f in doc["files"])
        assert "Traceback" not in captured.err
    finally:
        _restore(d)


def test_directory_symlink_not_followed(tmp_path, capsys):
    _write(tmp_path / "app.gd",
           "extends Node\nfunc f() -> void:\n\tget_tree()\n")
    (tmp_path / "loop").symlink_to(tmp_path, target_is_directory=True)
    rc = cli_main(["measure", "arch", str(tmp_path)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    files = {f["file"] for f in doc["failures"]}
    assert files == {str(tmp_path / "app.gd")}, files
    assert doc["summary"]["violations"] == 2  # extends + get_tree，仅一次
    assert not any("loop" in f for f in files)


def test_complexity_gd_then_py_order(tmp_path, capsys):
    for name in ("aaa.py", "bbb.gd", "mmm.py", "zzz.gd"):
        _write(tmp_path / name,
               "def a(x):\n    if x:\n        return 1\n    return 0\n"
               if name.endswith(".py")
               else "func a(x):\n\tif x:\n\t\treturn 1\n\treturn 0\n")
    deep = tmp_path / "sub"
    _write(deep / "mid.gd", "func deep(x):\n\tif x:\n\t\treturn 1\n\treturn 0\n")
    rc = cli_main(["measure", "complexity", str(tmp_path),
                   "--warn", "1", "--max", "1"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    order = [f["file"] for f in doc["failures"]]
    gd = [f for f in order if f.endswith(".gd")]
    py = [f for f in order if f.endswith(".py")]
    assert order == sorted(gd) + sorted(py), order


def test_control_pruning_and_explicit_hidden_path(tmp_path, capsys):
    _write(tmp_path / "app.gd", "extends RefCounted\nfunc ok() -> int:\n\treturn 1\n")
    _write(tmp_path / "node_modules" / "pkg.gd",
           "extends Node\nfunc f() -> void:\n\tget_tree()\n")
    hidden = _write(tmp_path / ".hidden" / "x.gd",
                    "extends Node\nfunc f() -> void:\n\tget_tree()\n")
    rc = cli_main(["measure", "arch", str(tmp_path)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0 and doc["ok"] is True
    rc = cli_main(["measure", "arch", str(hidden)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1 and doc["summary"]["violations"] == 2
