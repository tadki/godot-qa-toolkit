"""SEE-1807 B08-3a：回放多重集匹配器负控与完整性断言（仅公开测试支持缝）。"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.ledger_legs import LedgerLegRunner
from tests.support import replay_seam as rs
from tests.support.r6_replay_flow import CaseEnv


def _fake_uninst_leg(self, project_root, script_rels, timeout_s, **kwargs):
    return {"marker": list(script_rels), "timeout_s": timeout_s, "rc": 0}


def _record_two(root: str, home: str, monkeypatch) -> list:
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _fake_uninst_leg)
    runner = LedgerLegRunner()
    entries: list = []
    with CaseEnv(Path(home), None):
        with rs.record_seams(entries, root, home):
            runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)
            runner.measure_gut_uninstrumented(root, ["res://tests/b.gd"], 30)
    assert len(entries) == 2
    assert all(e["site"] == "ledger_gut_uninst" for e in entries)
    return entries


def test_01_same_site_out_of_order_calls_replay_green_and_results_match(tmp_path, monkeypatch):
    root = str(tmp_path / "proj")
    home = str(tmp_path / "home")
    entries = _record_two(root, home, monkeypatch)
    before = copy.deepcopy(entries)
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _fake_uninst_leg)
    runner = LedgerLegRunner()
    with CaseEnv(Path(home), None):
        with rs.replay_seams({"entries": entries}, root, home):
            out_b = runner.measure_gut_uninstrumented(root, ["res://tests/b.gd"], 30)
            out_a = runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)
    assert out_a == {"marker": ["res://tests/a.gd"], "timeout_s": 30, "rc": 0}
    assert out_b == {"marker": ["res://tests/b.gd"], "timeout_s": 30, "rc": 0}
    assert entries == before


def test_02_same_site_different_signature_raises_replay_mismatch(tmp_path, monkeypatch):
    root = str(tmp_path / "proj")
    home = str(tmp_path / "home")
    entries = _record_two(root, home, monkeypatch)[:1]
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _fake_uninst_leg)
    runner = LedgerLegRunner()
    with pytest.raises(rs.ReplayMismatch):
        with CaseEnv(Path(home), None):
            with rs.replay_seams({"entries": entries}, root, home):
                runner.measure_gut_uninstrumented(root, ["res://tests/unrelated.gd"], 30)


def test_03_extra_unrecorded_call_raises_replay_mismatch(tmp_path, monkeypatch):
    root = str(tmp_path / "proj")
    home = str(tmp_path / "home")
    entries = _record_two(root, home, monkeypatch)[:1]
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _fake_uninst_leg)
    runner = LedgerLegRunner()
    with pytest.raises(rs.ReplayMismatch):
        with CaseEnv(Path(home), None):
            with rs.replay_seams({"entries": entries}, root, home):
                runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)
                runner.measure_gut_uninstrumented(root, ["res://tests/extra.gd"], 30)
    with pytest.raises(rs.ReplayMismatch):
        with CaseEnv(Path(home), None):
            with rs.replay_seams({"entries": entries}, root, home):
                runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)
                runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)


def test_04_unconsumed_entries_at_window_exit_raises_integrity_error(tmp_path, monkeypatch):
    root = str(tmp_path / "proj")
    home = str(tmp_path / "home")
    entries = _record_two(root, home, monkeypatch)
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _fake_uninst_leg)
    runner = LedgerLegRunner()
    with pytest.raises(rs.ReplayMismatch, match="not fully consumed"):
        with CaseEnv(Path(home), None):
            with rs.replay_seams({"entries": entries}, root, home):
                runner.measure_gut_uninstrumented(root, ["res://tests/a.gd"], 30)
