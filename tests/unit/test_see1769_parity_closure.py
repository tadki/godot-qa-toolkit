"""SEE-1769 §SPEC-008：parity `closure_ok` 在多类文件并存时口径自洽。

判据（J-008）：
- 经 `parity_paths()` 真实聚合一棵同时含正常文件、真实语法错误文件、
  读取失败文件与「修复前转换失败」文件的临时树（SEE-1769 §SPEC-003 后
  `var from` 形态已可测，convert_error 计 0；该车道闭包算术由
  test_wp1b_hardener 的合成 convert_error 成员钉住）；
- `summary.closure_ok == true`；`summary.parse_error` / `convert_error` /
  `read_error` 与树中实况一致；
- 车道行数之和与 closure 基线相等（不手造空 lanes）。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

GOOD_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func work(n: int) -> int:\n"
    "\tif n > 0:\n"
    "\t\treturn n\n"
    "\treturn 0\n"
)

# SEE-1769 §SPEC-003（D-003 修复）：`var from` 经语法覆盖层 + 放宽后的
# 消毒器已可测——本文件从 convert_error 成员变为 ok 成员；convert_error
# 车道的闭包算术改由 test_wp1b 的合成成员钉住。
CONVERT_BAD_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func probe() -> int:\n"
    "\tvar from = 1\n"
    "\treturn from\n"
)

SYNTAX_BAD_SRC = "func broken(:\n\treturn 1\n"


def _tree(tmp_path: Path) -> Path:
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "good.gd").write_text(GOOD_SRC, encoding="utf-8")
    (tree / "syntax_bad.gd").write_text(SYNTAX_BAD_SRC, encoding="utf-8")
    (tree / "convert_bad.gd").write_text(CONVERT_BAD_SRC, encoding="utf-8")
    (tree / "read_bad.gd").write_bytes(
        b"func f():\n\treturn 1\n\xff\xfe invalid\n")
    return tree


def test_parity_closure_self_consistent_across_file_classes(
        tmp_path: Path) -> None:
    from godot_qa_toolkit.complexity.parity import parity_paths

    tree = _tree(tmp_path)
    report = parity_paths([tree], project_root=str(tree))
    summary = report["summary"]
    files = report["files"]
    by_name = {Path(f["file"]).name: f for f in files}

    assert by_name["good.gd"]["parse"] == "ok"
    assert by_name["syntax_bad.gd"]["parse"] == "error"
    assert by_name["read_bad.gd"]["parse"] == "read_error"
    # SEE-1769 §SPEC-003：`var from` 修复后可测——convert_error 成员归零，
    # 该车道的闭包算术（+1 基线 / 一条 cc_unmeasured 伪行）由
    # test_wp1b_hardener 的合成 convert_error 成员钉住。
    assert by_name["convert_bad.gd"]["parse"] == "ok"

    counts = Counter(f["parse"] for f in files)
    assert summary["parse_error"] == counts["error"] == 1
    assert summary["read_error"] == counts["read_error"] == 1
    assert summary["convert_error"] == counts["convert_error"] == 0
    assert summary["unparseable"] == 2
    assert summary["closure_ok"] is True, summary

    # 真实聚合路径：逐文件 rows / lanes 与 closure 基线对账，不手造空 lanes。
    rows_total = sum(len(f["rows"]) for f in files)
    lane_total = sum(sum(f["lanes"].values()) for f in files)
    baseline = (
        summary["func_entries"]
        + summary["lambda_entries"]
        + summary["parse_error"]
        + summary["read_error"]
        + summary["convert_error"]
    )
    assert rows_total == baseline, (rows_total, baseline)
    assert lane_total == baseline, (lane_total, baseline)
    assert summary["cc_unmeasured"] == 2, summary


def test_parity_cli_reports_closure_ok_for_mixed_tree(tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    report_path = tmp_path / "parity.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure", "parity",
         str(tree), "--project-root", str(tree), "--report", str(report_path)],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    doc = json.loads(proc.stdout)
    summary = doc["summary"]
    assert summary["closure_ok"] is True, summary
    assert summary["parse_error"] == 1
    assert summary["convert_error"] == 0
    assert summary["read_error"] == 1
