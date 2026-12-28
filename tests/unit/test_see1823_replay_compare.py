"""SEE-1823 D-002：回放比对收敛与未录制输入具名的快车道回归钉。

覆盖：纯内部读重排（探针 B 机制）与纯计时字段（探针 A 机制）不判红且
留非空披露；未录制的新引擎输入具名 ReplayUnrecordedInput 且绝不借用
相邻录制条目字节（反向负控）；契约版本不一致具名提示需正式重录；
判定数字/语义漂移必判红（「判定差异」中文锚点）。
"""

from __future__ import annotations

import pytest

from tests.support import replay_seam as rs


def _cold_gut_entry(sig: dict, rc: int = 1, out: str = "{ROOT}/tail\n") -> dict:
    return {"site": "mutation_cold_gut", "sig": sig, "rc": rc, "out": out}


def test_player_reordered_internal_reads_pass():
    """D-002 探针 B 机制：纯内部读调用顺序对调（无数据依赖）仍按条目
    命中回放——运行时序列与录制序差异进披露（order_changed 可核查）。"""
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
    assert summary["runtime_entries"] == 2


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


def test_player_unrecorded_input_not_borrowed_while_other_unconsumed():
    """D-002 反向负控（Harden 补钉）：仍有未消费条目在场时，未录制输入
    也不得借用相邻（同 site 异签名）entry 的字节——选择只按 (site,
    sig) 精确命中，未命中一律具名 ReplayUnrecordedInput。"""
    e1 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    e2 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://b"})
    with rs.replay_seams({"entries": [e1, e2]}, "/proj", "/home") as h:
        wrapped = h._impl.wrap("mutation_cold_gut", None)
        rc, _out = wrapped("/proj", None, "res://a")
        assert rc == 1
        with pytest.raises(rs.ReplayUnrecordedInput) as ei:
            wrapped("/proj", None, "res://unrecorded-new-input")
        msg = str(ei.value)
        assert "未录制输入/未命中 site" in msg, msg
        assert "signature mismatch" in msg, msg
        # 具名失败不得吞掉或预消费未命中条目：e2 仍可被其真实输入消费
        rc2, _out2 = wrapped("/proj", None, "res://b")
        assert rc2 == 1


def test_player_added_timing_field_does_not_change_verdict_projection():
    """探针 A 机制：向回放 result 叠加新增纯计时字段后判定投影不变。"""
    e = {"site": "worker_leg",
         "sig": {"leg": 1, "target_res": "res://x", "mutant_sha": "ab",
                 "closure": []},
         "result": {"ok": True, "rc": 0, "leg": 1,
                    "timings": {"gut_ms": 5}}}
    base = rs.verdict_projection(rs._digest_normalized_entries(
        {"entries": [e]}))
    e2 = {"site": "worker_leg", "sig": dict(e["sig"]),
          "result": {**e["result"],
                     "timings": {"gut_ms": 9999, "reload_ms": 8888},
                     "new_timer_field": 1}}
    assert rs.verdict_projection(rs._digest_normalized_entries(
        {"entries": [e2]})) == base
    assert rs.sequence_diverged({"entries": [e]}, {"entries": [e2]}) is True


def test_contract_mismatch_named():
    """§SPEC-015：录制件契约版本与当前单源契约不一致 → 具名提示契约
    版本不同、需正式重录；一致返回 None。"""
    from tests.support.replay_contract import contract_mismatch_message

    ok = {"replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT}
    assert contract_mismatch_message(ok, "x") is None
    bad = {"replay_contract": "replay-fingerprint/old"}
    msg = contract_mismatch_message(bad, "x")
    assert msg and "契约版本不同、需正式重录" in msg, msg


def test_compare_recordings_order_swap_positive_control():
    """D-002 正面对照①：纯条目顺序对调（判定面不变）→
    compare_recordings 不抛异常，compare_or_disclose 返回非空披露且
    sequence_diff 非空（真实记录到顺序差异）。"""
    from tests.support import r6_replay_flow as flow

    e1 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    e2 = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://b"})
    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "entries": [e1, e2], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = {**stored, "entries": [e2, e1]}
    fresh["semantic_digest"] = rs.semantic_digest(fresh)
    disclosure = flow.compare_or_disclose(stored, fresh)
    assert disclosure is not None, disclosure
    diff = disclosure["sequence_diff"]
    assert diff["first_difference"] is not None, diff
    assert diff["stored_count"] == diff["fresh_count"] == 2


def test_compare_recordings_timing_noise_positive_control():
    """D-002 正面对照②：fresh 新增纯计时/非语义字段（判定投影不变）→
    compare_recordings 不抛异常，披露块 sequence_diff 非空
    （only_in_fresh 指到注入条目）。"""
    from tests.support import r6_replay_flow as flow

    e = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "entries": [e], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    noisy = dict(e, probe_a_timing_ms=42)
    fresh = {**stored, "entries": [noisy]}
    fresh["semantic_digest"] = rs.semantic_digest(fresh)
    disclosure = flow.compare_or_disclose(stored, fresh)
    assert disclosure is not None, disclosure
    diff = disclosure["sequence_diff"]
    assert diff["first_difference"] is not None, diff
    assert diff["only_in_fresh"], diff


def test_compare_recordings_sig_drift_and_base_counts_named():
    """历史 9 条判红断言兼容：sig 语义漂移消息含 semantic_digest drift
    与 first differing entry；base_counts 漂移消息含 semantic_digest
    drift 与 base_counts drift（判定差异锚点）。"""
    from tests.support import r6_replay_flow as flow

    e = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "entries": [e], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    drifted = {**stored, "entries": [_cold_gut_entry(
        {"root": "{ROOT}", "tests_glob": "drifted"})]}
    drifted["semantic_digest"] = rs.semantic_digest(drifted)
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, drifted)
    msg = str(ei.value)
    assert "semantic_digest drift" in msg, msg
    assert "first differing entry" in msg, msg
    counts = {**stored, "base_counts": {"killed": 9, "survived": 0}}
    counts["semantic_digest"] = rs.semantic_digest(counts)
    with pytest.raises(AssertionError) as ei2:
        flow.compare_recordings(stored, counts)
    msg2 = str(ei2.value)
    assert "semantic_digest drift" in msg2, msg2
    assert "base_counts drift" in msg2, msg2


def test_compare_recordings_case_data_drift_named():
    """判定不变量 case_data 漂移具名判红（判定差异锚点）——比对器删除
    case_data 分支时此钉必红（Harden 补钉）。"""
    from tests.support import r6_replay_flow as flow

    e = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT,
        "entries": [e], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {"verdict": "red"}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    drifted = {**stored, "case_data": {"verdict": "green"}}
    drifted["semantic_digest"] = rs.semantic_digest(drifted)
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, drifted)
    msg = str(ei.value)
    assert "case_data drift" in msg, msg
    assert "判定差异" in msg, msg


def test_compare_recordings_stored_contract_mismatch_named():
    """stored 侧回放指纹契约版本与当前单源不一致 → compare_recordings
    必具名判红（契约版本不同、需正式重录）——比对器去掉 stored 契约
    聚合位时此钉必红（Harden 补钉）。"""
    from tests.support import r6_replay_flow as flow

    e = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://a"})
    stored = {"case": "case_x", "provenance": {
        "godot_version": "4.6.2", "gut_version": "9.6.0"},
        "replay_contract": "replay-fingerprint/1",
        "entries": [e], "base_counts": {"killed": 1, "survived": 2},
        "case_data": {}, "template_fingerprint": {}}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = {**stored, "replay_contract": rs.REPLAY_FINGERPRINT_CONTRACT}
    fresh["semantic_digest"] = rs.semantic_digest(fresh)
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "契约版本" in msg, msg
    assert "replay-fingerprint/1" in msg, msg
