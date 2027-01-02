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

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parents[2]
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
    # SEE-1769 §SPEC-003（D-003 修复）：`var from`（convert_bad.gd）经语法
    # 覆盖层 + 放宽后的消毒器已可测——parse 从 convert_error 翻为 ok；
    # read_error 与正常文件的隔离不变。convert_error 车道的产物级分支与
    # 闭包算术由本文件的 test_convert_error_product_branch_pinned 与
    # test_wp1b_hardener 的合成成员钉住。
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
    assert bad["parse"] == "ok", bad
    assert bad["rows"], "formerly-convert-bad file must yield parity rows"
    assert by_name["read_bad.gd"]["parse"] == "read_error"
    assert by_name["read_bad.gd"]["reason"], "read_error keeps its reason"
    assert by_name["ok.gd"]["parse"] == "ok"
    summary = payload["summary"]
    assert summary["convert_error"] == 0, summary
    assert summary["read_error"] == 1, summary
    assert summary["closure_ok"] is True, summary
    assert report_path.is_file()


def test_complexity_convert_error_failure_reason(tmp_path: Path) -> None:
    # SEE-1769 §SPEC-003：convert_bad.gd（`var from`）修复后可测 rc=0；
    # convert_error: 前缀纪律由语法错误文件（grammar 层拒绝）钉住。
    tree = _make_tree(tmp_path)
    rc0, out0, err0 = _run_cli(
        ["measure", "complexity", str(tree / "convert_bad.gd")], cwd=REPO)
    assert rc0 == 0, (rc0, out0, err0)
    payload0 = json.loads(out0)
    assert payload0["ok"] is True
    assert payload0["summary"]["unparseable"] == 0
    rc, out, err = _run_cli(
        ["measure", "complexity", str(tree / "syntax_bad.gd")], cwd=REPO)
    assert rc == 1, (rc, out, err)
    payload = json.loads(out)
    assert payload["ok"] is False
    reasons = [f.get("reason", "") for f in payload["failures"]]
    assert any(r.startswith("convert_error:") for r in reasons), reasons
    assert all("." in r and ".gd" in r
               for r in reasons if r.startswith("convert_error:")), reasons
    assert any("syntax_bad.gd" in r for r in reasons), reasons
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
    # SEE-1769 §SPEC-003：convert_bad.gd（`var from`）修复后 eligible——
    # risk 车道从 convert_error 翻为可评分；convert_error 车道的登记机器
    # 由 test_risk_convert_error_lane_machinery_pinned 钉住。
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
    assert rows == [], report["negatives"]
    # 修复前该文件不可评分（sample_files=0）；现在 eligible 计入样本。
    assert report["confidence"]["sample_files"] == 1


def test_risk_convert_error_lane_machinery_pinned(monkeypatch) -> None:
    """risk 的 convert_error 车道登记机器：转换/产物校验失败 → 整文件
    negatives 行 `gap_lane="convert_error"`、reason 以 `convert_error:`
    开头（SEE-1769 §SPEC-003 后自然人群缩小，机器以替身驱动钉住）。"""
    import godot_qa_toolkit.risk.identity as identity_mod
    from godot_qa_toolkit.risk.identity import file_profile

    def _boom(source, label):
        return None, (
            f"convert_error: converted Python IR sanitization failed for "
            f"{label}: ValueError: substitute boom — machine-driven pin"
        )

    monkeypatch.setattr(identity_mod, "convert_and_validate", _boom)
    profile = file_profile("func ok() -> int:\n\treturn 1\n",
                           file_label="boom.gd")
    assert profile["eligible"] is False
    assert profile["gap_lane"] == "convert_error", profile["gap_lane"]
    assert profile["gap_reason"].startswith("convert_error:"), \
        profile["gap_reason"]
    assert "boom.gd" in profile["gap_reason"]


def test_convert_error_product_branch_pinned(monkeypatch) -> None:
    """convert_and_validate 的产物级失败分支：消毒器异常 → convert_error:
    具名消息（含文件标签与 'sanitization failed'），不与 grammar 层拒绝
    混同（SEE-1769 §SPEC-003 后 keyword 冲突不再自然产该失败，以替身
    钉住分支存在）。"""
    import godot_qa_toolkit.complexity.convert_errors as ce
    from godot_qa_toolkit.complexity.convert_errors import convert_and_validate

    def _boom(code):
        raise ValueError("sanitizer rewrite missed 'def'")

    monkeypatch.setattr(ce, "sanitize_python_ir", _boom)
    code, error = convert_and_validate("func ok() -> int:\n\treturn 1\n",
                                       "product_bad.gd")
    assert code is None
    assert error is not None
    assert error.startswith("convert_error:"), error
    assert "product_bad.gd" in error
    assert "sanitization failed" in error, error
