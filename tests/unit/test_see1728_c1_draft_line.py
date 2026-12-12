"""SEE-1728 CR-L1（§SPEC-005）——草稿落盘失败走不带路径的精简行。

落盘失败 stderr 不含 "written to None"，含「草稿未写出」的如实说明；
落盘成功路径 stderr 与基点同形（declaration draft written to <path>）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

class TestSpec005DraftWriteFailure:
    def test_unwritable_draft_honest_line_no_written_to_none(
            self, tmp_path, capsys, monkeypatch):
        from godot_qa_toolkit.measurement.arms import (
            _classify_suspected_intolerance)

        blocked = tmp_path / "drafts"
        blocked.mkdir()
        monkeypatch.setattr(Path, "mkdir", _blocked_mkdir)
        try:
            _classify_suspected_intolerance(
                {("res://tests/test_a.gd", "test_x")}, blocked / "d.json")
        finally:
            monkeypatch.undo()
        err = capsys.readouterr().err
        assert "written to None" not in err
        assert "declaration draft not written" in err

    def test_writable_draft_line_unchanged(self, tmp_path, capsys):
        from godot_qa_toolkit.measurement.arms import (
            _classify_suspected_intolerance)

        _classify_suspected_intolerance(
            {("res://tests/test_a.gd", "test_x")},
            tmp_path / "drafts" / "d.json")
        err = capsys.readouterr().err
        assert "declaration draft written to" in err
        assert "None" not in err


def _blocked_mkdir(self, *a, **k):
    raise OSError("read-only filesystem (test injection)")


