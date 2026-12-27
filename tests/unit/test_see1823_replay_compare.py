"""SEE-1823 D-002：回放比对收敛与未录制输入具名的快车道回归钉。

覆盖：纯内部读重排（探针 B 机制）不判错序；未录制的新引擎输入具名
ReplayUnrecordedInput 且绝不借用相邻录制条目字节（反向负控）；纯计时
字段（探针 A 机制）不改判定投影；契约版本不一致具名提示需正式重录。
"""

from __future__ import annotations

import pytest

from tests.support import replay_seam as rs


def _cold_gut_entry(sig: dict, rc: int = 1, out: str = "{ROOT}/tail\n") -> dict:
    return {"site": "mutation_cold_gut", "sig": sig, "rc": rc, "out": out}


def test_player_reordered_internal_reads_pass():
    """D-002 探针 B 机制：纯内部读调用顺序对调（无数据依赖）仍按条目
    命中回放——顺序差异由披露记录，不判红。"""
    e1 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    e2 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://b"})
    with rs.replay_seams({"entries": [e1, e2]}, "/proj", "/home") as h:
        wrapped = h._impl.wrap("mutation_cold_gut", None)
        rc2, _ = wrapped("/proj", None, "res://b")
        rc1, _ = wrapped("/proj", None, "res://a")
        assert rc1 == 1 and rc2 == 1
    summary = h.disclosure.summary()
    assert summary["order_changed"] is True
    assert summary["consumed_entries"] == 2


def test_player_unrecorded_input_named_and_no_borrowed_bytes():
    """D-002 反向负控：未录制的新引擎输入具名报未录制输入（未命中
    site），绝不返回相邻录制 entry 的字节。"""
    e1 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    with rs.replay_seams({"entries": [e1]}, "/proj", "/home") as h:
        wrapped = h._impl.wrap("mutation_cold_gut", None)
        rc, out = wrapped("/proj", None, "res://a")
        assert rc == 1 and "tail" in out
        with pytest.raises(rs.ReplayUnrecordedInput) as ei:
            wrapped("/proj", None, "res://unrecorded-new-input")
        msg = str(ei.value)
        assert "未录制输入/未命中 site" in msg, msg
        assert "exhausted" in msg or "unconsumed" in msg, msg


def test_player_added_timing_field_does_not_change_verdict_projection():
    """探针 A 机制：向回放 result 叠加新增纯计时字段后判定投影不变。"""
    e = {"site": "worker_leg",
         "sig": {"leg": 1, "target_res": "res://x", "mutant_sha": "ab",
                 "closure": []},
         "result": {"ok": True, "rc": 0, "leg": 1,
                    "timings": {"gut_ms": 5}}}
    m = {"entries": [e]}
    base = rs.verdict_projection(rs._digest_normalized_entries(m))
    e2 = {"site": "worker_leg", "sig": dict(e["sig"]),
          "result": {**e["result"],
                     "timings": {"gut_ms": 9999, "reload_ms": 8888},
                     "new_timer_field": 1}}
    m2 = {"entries": [e2]}
    assert rs.verdict_projection(rs._digest_normalized_entries(m2)) == base
    assert rs.sequence_diverged(m, m2) is True


def test_contract_mismatch_named():
    """§SPEC-015：录制件契约版本与当前单源契约不一致 → 具名提示契约
    版本不同、需正式重录；一致返回 None。"""
    from tests.support.replay_contract import contract_mismatch_message

    ok = {"replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT}
    assert contract_mismatch_message(ok, "x") is None
    bad = {"replay_contract": "replay-fingerprint/old"}
    msg = contract_mismatch_message(bad, "x")
    assert msg and "契约版本不同、需正式重录" in msg, msg


def test_compare_recordings_verdict_drift_vs_timing_noise():
    """比对口径：判定数字漂移具名判红；仅纯计时字段差异不判红且留
    披露块（sequence_diff / replay_differential）。"""
    from tests.support import r6_replay_flow as flow

    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "entries": [], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    noise = {**stored, "entries": [{"site": "mutation_cold_gut",
                                    "sig": {"root": "{ROOT}"},
                                    "rc": 1, "out": "x"}]}
    noise["semantic_digest"] = rs.semantic_digest(noise)
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, noise)
    assert "verdict_drift" in str(ei.value), str(ei.value)
    drift = {**stored, "base_counts": {"killed": 9, "survived": 0}}
    drift["semantic_digest"] = rs.semantic_digest(drift)
    with pytest.raises(AssertionError) as ei2:
        flow.compare_recordings(stored, drift)
    assert "base_counts drift" in str(ei2.value)
