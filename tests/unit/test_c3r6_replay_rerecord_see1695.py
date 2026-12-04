"""SEE-1695 §SPEC-007/008：c3r6 录制回放的重录比对与录制件判红规则。

真机重录比对组（marker）：每个被改写用例在真机重走模板流程 + 场景步，
按 semantic_digest 与仓内录制件逐项对照——引擎栈版本漂移（过期）与语义
漂移（篡改/行为变化）都在此具名失败。

快车道判红组：篡改录制件被加载自检具名拒绝；过期 provenance 被
compare_recordings 具名点出（两个判红规则各注入一次违规）。
"""

from __future__ import annotations

import copy

import pytest

from tests.support import r6_replay_flow as flow
from tests.support.real_godot import engine_subprocess_env, require_real_godot


# ────────────────────────── 快车道判红组 ──────────────────────────

def test_replay_tampered_recording_rejected_by_load_check():
    """判红规则①（篡改）：录制件内容被改而摘要未同步 → 自检必须具名
    拒绝（不进入回放）。注入：改动一条 entry 的输出字节。"""
    from tests.support import replay_seam as rs

    tampered = copy.deepcopy(flow.load_recording_checked("case_b"))
    tampered["entries"][0]["out"] = \
        tampered["entries"][0]["out"] + "\n-- injected line --"
    with pytest.raises(RuntimeError, match="semantic_digest mismatch"):
        rs.verify_manifest(tampered, "case_tampered")


def test_replay_expired_provenance_named_by_comparison():
    """判红规则②（过期）：录制件 provenance 的引擎栈版本与重录不一致 →
    compare_recordings 必须具名点出漂移字段。注入：把存储侧 godot 版本
    改成旧版本并同步摘要（内部自洽但已过期）。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    stored["provenance"]["godot_version"] = "0.0.0-stable.expired"
    stored["semantic_digest"] = flow.rs.semantic_digest(stored)
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "godot_version" in msg, msg
    assert "0.0.0-stable.expired" in msg, msg


# ────────────────────────── 真机重录比对组 ──────────────────────────

@pytest.mark.real_godot
@pytest.mark.parametrize("case", ["case_b", "case_d", "case_e"])
def test_c3r6_replay_rerecord_matches_stored(case, tmp_path):
    """§SPEC-008 重录比对：真机重走同一场景，语义摘要与仓内录制件逐项
    对照——引擎栈版本漂移、行为漂移、条目漂移都具名失败。"""
    godot = require_real_godot()
    env = engine_subprocess_env(
        extra={"PYTHONPATH": str(flow.TESTS_DIR.parent / "src"),
               "GQT_GODOT_BIN": godot},
        home_root=tmp_path / "tpl-home")
    manifest = flow.build_case_recording(
        case, tmp_path, godot, env,
        generated_by=(f"pytest {__name__}::"
                      "test_c3r6_replay_rerecord_matches_stored"))
    manifest = flow.finalize_manifest(manifest)
    stored = flow.load_recording_checked(case)
    flow.compare_recordings(stored, manifest)
