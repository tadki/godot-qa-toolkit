"""SEE-1769 §SPEC-009：gd2py 转换 / 转换产物校验失败独立归类为
`convert_error`，与真实读取失败 `read_error` 可区分，诊断指向 GDScript 来源。

判据（J-009）：
- parity：转换产物非法的文件 `files[].parse == "convert_error"`，
  `summary.convert_error == 1`；真实读取失败仍是 `read_error`；闭合自洽。
- complexity 与 arch 的 `failures[].reason` 以 `convert_error:` 开头。
- risk 对同一文件给出同一分类（negatives 行 `gap_lane == "convert_error"`）。
- 诊断文案含 GDScript 文件路径、失败阶段与可行动原因，并带 GDScript 行号
  （不只有不可见中间 Python 的行号）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

OK_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func one() -> int:\n"
    "\tif 1:\n"
    "\t\treturn 1\n"
    "\treturn 0\n"
)

# GDScript 合法（gdtoolkit parser 接受）；gd2py 产物 `from = 1` 不是合法
# Python（Python 关键字作标识符）→ 转换成功但产物校验失败。
CONVERT_BAD_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func probe() -> int:\n"
    "\tvar from = 1\n"
    "\treturn from\n"
)

SYNTAX_BAD_SRC = "func broken(:\n\treturn 1\n"


def _make_tree(tmp_path: Path) -> Path:
    tree = tmp_path / "proj"
    tree.mkdir()
    (tree / "ok.gd").write_text(OK_SRC, encoding="utf-8")
    (tree / "convert_bad.gd").write_text(CONVERT_BAD_SRC, encoding="utf-8")
    (tree / "read_bad.gd").write_bytes(
        b"func f():\n\treturn 1\n\xff\xfe invalid\n")
    (tree / "syntax_bad.gd").write_text(SYNTAX_BAD_SRC, encoding="utf-8")
    return tree


def _run_cli(args: list[str], cwd: Path) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["GQT_AUTO_IMPORT"] = "0"
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *args],
        capture_output=True, text=True, env=env, cwd=str(cwd), timeout=180)
    return proc.returncode, proc.stdout, proc.stderr


def test_parity_convert_error_distinct_from_read_error(tmp_path: Path) -> None:
    tree = _make_tree(tmp_path)
    report_path = tmp_path / "parity.json"
    rc, out, err = _run_cli(
        ["measure", "parity", str(tree / "ok.gd"),
         str(tree / "convert_bad.gd"), str(tree / "read_bad.gd"),
         "--project-root", str(tree), "--report", str(report_path)],
        cwd=REPO)
    assert rc == 0, (rc, out, err)
    assert "Traceback" not in err
    payload = json.loads(out)
    by_name = {Path(f["file"]).name: f for f in payload["files"]}
    bad = by_name["convert_bad.gd"]
    assert bad["parse"] == "convert_error", bad
    assert bad["reason"].startswith("convert_error:"), bad["reason"]
    assert "convert_bad.gd" in bad["reason"]
    assert "conversion" in bad["reason"] or "product" in bad["reason"]
    assert "GDScript source line 5" in bad["reason"], bad["reason"]
    assert "Python keyword" in bad["reason"], bad["reason"]
    assert by_name["read_bad.gd"]["parse"] == "read_error"
    assert by_name["ok.gd"]["parse"] == "ok"
    summary = payload["summary"]
    assert summary["convert_error"] == 1, summary
    assert summary["read_error"] == 1, summary
    assert summary["closure_ok"] is True, summary
    assert report_path.is_file()


def test_complexity_convert_error_failure_reason(tmp_path: Path) -> None:
    tree = _make_tree(tmp_path)
    for name in ("convert_bad.gd", "syntax_bad.gd"):
        rc, out, err = _run_cli(
            ["measure", "complexity", str(tree / name)], cwd=REPO)
        assert rc == 1, (name, rc, out, err)
        payload = json.loads(out)
        assert payload["ok"] is False
        reasons = [f.get("reason", "") for f in payload["failures"]]
        assert any(r.startswith("convert_error:") for r in reasons), reasons
        assert all("." in r and ".gd" in r
                   for r in reasons if r.startswith("convert_error:")
                   ), reasons
        assert any(name in r for r in reasons), reasons
        assert any("GDScript" in r for r in reasons), reasons


def test_arch_convert_error_failure_reason(tmp_path: Path) -> None:
    tree = _make_tree(tmp_path)
    rc, out, err = _run_cli(
        ["measure", "arch", str(tree / "syntax_bad.gd")], cwd=REPO)
    assert rc == 1, (rc, out, err)
    payload = json.loads(out)
    assert payload["ok"] is False
    reasons = [f.get("reason", "") for f in payload["failures"]]
    assert reasons and all(r.startswith("convert_error:") for r in reasons), \
        reasons
    assert any("syntax_bad.gd" in r for r in reasons), reasons
    # Product-invalid but GDScript-valid file parses for arch: no false failure.
    rc2, out2, err2 = _run_cli(
        ["measure", "arch", str(tree / "convert_bad.gd")], cwd=REPO)
    assert rc2 == 0, (rc2, out2, err2)
    assert json.loads(out2)["failures"] == []


def test_risk_same_convert_error_classification(tmp_path: Path) -> None:
    tree = _make_tree(tmp_path)
    report_path = tmp_path / "shadow.json"
    rc, out, err = _run_cli(
        ["measure", "risk", str(tree / "convert_bad.gd"),
         "--project-root", str(tree), "--skip-measure",
         "--report", str(report_path)], cwd=REPO)
    assert rc == 0, (rc, out, err)
    payload = json.loads(out)
    assert payload["ok"] is True
    report = json.loads(report_path.read_text(encoding="utf-8"))
    rows = [n for n in report["negatives"]
            if Path(n["file"]).name == "convert_bad.gd"]
    assert len(rows) == 1, report["negatives"]
    row = rows[0]
    assert row["gap_lane"] == "convert_error", row
    assert row["eligible"] is False, row
    assert row["reason"].startswith("convert_error:"), row["reason"]
    assert "convert_bad.gd" in row["reason"]
    assert "GDScript source line 5" in row["reason"]
    assert report["confidence"]["sample_files"] == 0
