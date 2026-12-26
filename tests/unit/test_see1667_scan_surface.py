"""SEE-1667 §SPEC-003（A-BUG-09）：complexity / arch / parity 扫描面统一。

三命令共用同一目录枚举出处：隐藏目录与依赖目录（.venv、node_modules、
.git、.godot、.qa-cache）不进扫描面；complexity 的 .py 面沿用同一剪枝
口径；显式传入的路径本身在隐藏目录下时仍生效（只剪枝根之下的子目录）；
同一棵树三命令的 .gd 文件集一致。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main


def _write(p, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _high_cc_py() -> str:
    lines = ["def a(x):"]
    for i in range(1, 17):
        lines.append("    " * i + f"if x > {i}:")
        lines.append("    " * (i + 1) + f"return {i}")
    lines.append("    return 0")
    return "\n".join(lines) + "\n"


def _high_cc_gd() -> str:
    lines = ["func a(x):"]
    for i in range(1, 17):
        lines.append("\t" * i + f"if x > {i}:")
        lines.append("\t" * (i + 1) + f"return {i}")
    lines.append("\treturn 0")
    return "\n".join(lines) + "\n"


def _build_tree(tmp_path):
    root = tmp_path / "proj"
    _write(root / ".venv/lib/site-packages/pkg/mod.py", _high_cc_py())
    _write(root / "node_modules/foo/index.py", _high_cc_py())
    _write(root / "node_modules/foo/helper.gd", _high_cc_gd())
    _write(root / "node_modules/foo/btn.gd",
           "class_name B\n\n\nextends Button\n\n\nfunc v() -> int:\n\treturn 1\n")
    _write(root / ".hidden/x.gd", _high_cc_gd())
    _write(root / ".qa-cache/x/stale.gd", _high_cc_gd())
    _write(root / ".godot/imported/cached.gd", _high_cc_gd())
    _write(root / ".git/hooks/pre.gd", _high_cc_gd())
    _write(root / "app.gd", "func ok(x):\n\treturn x\n")
    _write(root / "app.py", "def ok(x):\n    return x\n")
    return root


def test_complexity_ignores_hidden_and_dependency_dirs(tmp_path, capsys):
    root = _build_tree(tmp_path)
    rc = cli_main(["measure", "complexity", str(root),
                   "--warn", "10", "--max", "15"])
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert rc == 0
    assert doc["ok"] is True
    assert doc["summary"]["violations"] == 0
    assert "node_modules" not in out
    assert ".venv" not in out
    assert ".hidden" not in out


def test_complexity_still_scans_py_at_root(tmp_path, capsys):
    root = _build_tree(tmp_path)
    _write(root / "hot.py", _high_cc_py())
    rc = cli_main(["measure", "complexity", str(root),
                   "--warn", "10", "--max", "15"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["violations"] == 1
    assert doc["failures"][0]["file"].endswith("hot.py")


def test_arch_ignores_dependency_dirs(tmp_path, capsys):
    root = _build_tree(tmp_path)
    rc = cli_main(["measure", "arch", str(root)])
    out = capsys.readouterr().out
    doc = json.loads(out)
    assert rc == 0
    assert doc["ok"] is True
    assert "node_modules" not in out


def test_parity_matches_complexity_gd_face(tmp_path, capsys):
    root = _build_tree(tmp_path)
    report = tmp_path / "parity.json"
    rc = cli_main(["measure", "parity", str(root), "--project-root", str(root),
                   "--report", str(report)])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    files = [f["file"] for f in doc["files"]]
    assert files and all(f.endswith("app.gd") for f in files)
    assert not any("node_modules" in f for f in files)
    assert report.is_file()


def test_explicit_path_under_hidden_dir_still_scanned(tmp_path, capsys):
    root = _build_tree(tmp_path)
    rc = cli_main(["measure", "complexity",
                   str(root / ".hidden" / "x.gd"),
                   "--warn", "10", "--max", "15"])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["violations"] == 1


def test_shared_enumeration_same_gd_set(tmp_path):
    from godot_qa_toolkit.scanwalk import iter_files

    root = _build_tree(tmp_path)
    gd, _unreadable = iter_files(root, (".gd",))
    assert {p.name for p in gd} == {"app.gd"}
    both, _unreadable = iter_files(root, (".gd", ".py"))
    assert {p.name for p in both} == {"app.gd", "app.py"}
