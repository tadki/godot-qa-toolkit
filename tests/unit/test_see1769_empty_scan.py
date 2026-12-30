"""SEE-1769 §SPEC-004：complexity 与 arch 对「存在但零候选」路径 fail-loud。

判据（J-004）：
- 空目录 → exit 1、`ok=false`、`failures[0].reason` 以 `no_candidate_files`
  开头、`summary.scanned_files == 0`（complexity 与 arch）。
- 已扫描且干净 → `ok=true`、`summary.files == 0`、`summary.scanned_files`
  等于真实候选文件数（arch 夹具 3 个 .gd）。
- 多路径中个别路径零候选 → `summary.empty_paths` 点名，`ok` 不翻。
- 路径不存在 → 两者具名失败。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

GOOD_SRC = (
    "extends RefCounted\n"
    "var hp: int = 10\n"
    "func damage(n: int) -> int:\n"
    "\treturn hp - n\n"
)


def _run_cli(*argv: str) -> tuple[int, dict, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *argv],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    return proc.returncode, json.loads(proc.stdout), proc.stderr


def _clean_arch_dir(tmp_path: Path) -> Path:
    d = tmp_path / "clean"
    d.mkdir()
    for i in range(3):
        (d / f"clean_{i}.gd").write_text(GOOD_SRC, encoding="utf-8")
    return d


def test_empty_directory_is_no_candidate_files(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    for tool in ("complexity", "arch"):
        rc, doc, err = _run_cli("measure", tool, str(empty))
        assert rc == 1, (tool, rc, doc, err)
        assert "Traceback" not in err
        assert doc["ok"] is False
        assert doc["failures"], doc
        assert doc["failures"][0]["reason"].startswith("no_candidate_files"), \
            (tool, doc["failures"][0])
        assert doc["summary"]["scanned_files"] == 0, (tool, doc["summary"])


def test_clean_arch_directory_reports_scanned_files(tmp_path: Path) -> None:
    d = _clean_arch_dir(tmp_path)
    rc, doc, err = _run_cli("measure", "arch", str(d))
    assert rc == 0, (rc, doc, err)
    assert doc["ok"] is True
    assert doc["failures"] == []
    assert doc["summary"]["files"] == 0, doc["summary"]
    assert doc["summary"]["scanned_files"] == 3, doc["summary"]


def test_clean_complexity_directory_reports_scanned_files(
        tmp_path: Path) -> None:
    d = tmp_path / "clean_c"
    d.mkdir()
    (d / "one.gd").write_text(GOOD_SRC, encoding="utf-8")
    rc, doc, err = _run_cli("measure", "complexity", str(d))
    assert rc == 0, (rc, doc, err)
    assert doc["ok"] is True
    assert doc["summary"]["scanned_files"] == 1, doc["summary"]
    assert doc["summary"]["functions"] >= 1


def test_multi_path_empty_path_is_named_without_flipping_ok(
        tmp_path: Path) -> None:
    clean = _clean_arch_dir(tmp_path)
    empty = tmp_path / "empty_side"
    empty.mkdir()
    for tool in ("arch", "complexity"):
        rc, doc, err = _run_cli("measure", tool, str(clean), str(empty))
        assert rc == 0, (tool, rc, doc, err)
        assert doc["ok"] is True, (tool, doc)
        summary = doc["summary"]
        assert summary["scanned_files"] == 3, (tool, summary)
        assert str(empty) in summary["empty_paths"], (tool, summary)


def test_arch_violation_and_scanned_files_are_distinguished(
        tmp_path: Path) -> None:
    d = tmp_path / "mixed"
    d.mkdir()
    (d / "a.gd").write_text(GOOD_SRC, encoding="utf-8")
    (d / "b.gd").write_text(GOOD_SRC, encoding="utf-8")
    (d / "bad.gd").write_text("extends Node\n", encoding="utf-8")
    rc, doc, err = _run_cli("measure", "arch", str(d))
    assert rc == 1, (rc, doc, err)
    assert doc["ok"] is False
    assert doc["summary"]["files"] == 1, doc["summary"]
    assert doc["summary"]["scanned_files"] == 3, doc["summary"]
    assert len(doc["failures"]) == 1


def test_missing_path_is_named_failure(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist"
    for tool in ("complexity", "arch"):
        rc, doc, err = _run_cli("measure", tool, str(missing))
        assert rc == 1, (tool, rc, doc, err)
        assert doc["ok"] is False
        assert doc["failures"], (tool, doc)
