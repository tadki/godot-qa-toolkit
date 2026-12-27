"""SEE-1615 §SPEC-PLANFIRST 证据补强 —— 臂 invalid 细分原因与证据。

五类细分（launch_failure / shard_timeout / unattributed_failures /
new_failures / reconciliation_failed）+ 证据块（超时分片与超时值来源、
不可归因分片 rc+输出尾部、新增失败对清单 + 基线吸收数）；gate 消息
带细分原因与证据摘要，map 构建拒绝一并带出。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.attrmap import map_source as ams

import json

import pytest

from godot_qa_toolkit.measurement.arms import _classify_invalid


def _results(reps):
    return [{"plan": {"keys": "res://tests/unit/", "suite_dir": None},
             "reps": reps}]


def _rep(rc=0, out="", timed_out=False):
    return {"rc": rc, "out": out, "timed_out": timed_out}


def test_new_failures_reason_with_baseline_absorbed():
    gut_out = ("res://tests/a.gd\n* test_x\n[Failed] test_x\n"
               "Run Summary\n")
    reason, ev = _classify_invalid(
        "gut_full", results=_results([_rep(1, gut_out)]),
        timed_out=False, run_error=True,
        new_pairs={("res://tests/a.gd", "test_new1"),
                   ("res://tests/b.gd", "test_new2")},
        effective_baseline={("res://tests/a.gd", "t1"),
                            ("res://tests/a.gd", "t2"),
                            ("res://tests/a.gd", "t3")},
        timeout_s=180, timeout_source="parameter timeout_s=180s",
        reconciliation_failed=False)
    assert reason == "new_failures"
    assert ev["new_pairs"] == ["res://tests/a.gd::test_new1",
                               "res://tests/b.gd::test_new2"]
    assert ev["baseline_absorbed"] == 3


def test_shard_timeout_carries_value_and_source():
    reason, ev = _classify_invalid(
        "gut_full", results=_results([_rep(timed_out=True)]),
        timed_out=True, run_error=True, new_pairs=set(),
        effective_baseline=set(), timeout_s=240,
        timeout_source="preflight_calibrated x4 (wall 61.2s)",
        reconciliation_failed=False)
    assert reason == "shard_timeout"
    st = ev["shard_timeouts"][0]
    assert st["timeout_s"] == 240
    assert st["timeout_source"] == "preflight_calibrated x4 (wall 61.2s)"


def test_unattributed_shard_carries_rc_and_tail():
    # 真实形态：有 GUT 流证据（跑过）但 rc!=0 且无可解析失败名
    gut_out = ("res://tests/unit/test_a.gd\n* test_ok\n"
               "[Passed] test_ok\nRun Summary\nSCRIPT ERROR: boom\n")
    reason, ev = _classify_invalid(
        "gut_full", results=_results([_rep(rc=7, out=gut_out)]),
        timed_out=False, run_error=True, new_pairs=set(),
        effective_baseline=set(), timeout_s=180,
        timeout_source="parameter timeout_s=180s",
        reconciliation_failed=False)
    assert reason == "unattributed_failures"
    u = ev["unattributed_shards"][0]
    assert u["rc"] == 7
    assert any("SCRIPT ERROR: boom" in ln for ln in u["tail"])


def test_launch_failure_takes_priority():
    reason, ev = _classify_invalid(
        "gut_full", results=_results([
            _rep(rc=2, out="Godot Engine v4.6.2 — could not open project")]),
        timed_out=False, run_error=True, new_pairs=set(),
        effective_baseline=set(), timeout_s=180,
        timeout_source="parameter timeout_s=180s",
        reconciliation_failed=False)
    assert reason == "launch_failure"
    assert ev["launch_failures"][0]["rc"] == 2


def test_reconciliation_failed_reason():
    reason, ev = _classify_invalid(
        "gut_full", results=_results([_rep(0, "[Passed] t\n")]),
        timed_out=False, run_error=False, new_pairs=set(),
        effective_baseline=set(), timeout_s=180,
        timeout_source="parameter timeout_s=180s",
        reconciliation_failed=True)
    assert reason == "reconciliation_failed"


def test_gate_message_points_to_draft_channel():
    """map 构建拒绝时细分原因 + 证据摘要一并带出（truth_select 侧）。

    SEE-1667 §SPEC-016(4)（复核第五批目标2）：钉改驱动**生产调用点**——
    增量刷新路径经 `validate_refresh(before, after)` 断言抛
    `refresh_arms_invalid` 且完整消息恰一份文档形态草稿与处置选项；
    全量建图路径经 `_ensure_generate`（替身 run_measurement 返回带
    new_pairs 的报告）断言抛错且恰一份。手工拼 base+annex 的旧钉不钉
    生产接线（刷新腿改回 annex=False 或建图腿两份草稿时照样绿）。"""
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError, validate_refresh

    before = {"schema_version": "test-attribution/7",
              "arms_state": {"gut_full": {"state": "valid",
                                          "bundles": 2, "pairs": 6,
                                          "probes_fired": 9}},
              "arms": {"gut_full": {}},
              "increment": {}}
    after = {
        "schema_version": "test-attribution/7",
        "arms_state": {"gut_full": {"state": "invalid",
                                    "invalid_reason": "new_failures",
                                    "invalid_evidence": {
                                        "new_pairs": ["a.gd::t1"],
                                        "baseline_absorbed": 3},
                                    "bundles": 2, "pairs": 6,
                                    "probes_fired": 9}},
        "arms": {"gut_full": {"test_failures": {"new_pairs": ["a.gd::t1"]}}},
        "increment": {},
    }
    with pytest.raises(MutationSelectionError) as ei:
        validate_refresh(before, after)
    msg = str(ei.value)
    assert "refresh_arms_invalid" in msg
    # SEE-1615：细分原因与证据摘要断言（MEDIUM-1 迁回——撤掉
    # `_gate_evidence_summary(gut)` 的渲染时本用例变红）
    assert "new_failures" in msg
    assert "new_pairs=['a.gd::t1']" in msg
    assert "baseline_absorbed=3" in msg
    assert "--intolerant-tests" in msg  # 处置选项仍在
    # SEE-1717 M-1/R-2 改钉：草稿不再内联消息——走证据文件
    # （`.qa-cache/gqt-intolerance-draft.json`，由续新包装层落盘），
    # 消息精简为「不在内联 + 构造入口」指引。
    assert '"name": "t1"' not in msg
    assert "declaration draft: not inlined" in msg
    assert "intolerance_declaration_draft" in msg


def test_generate_path_persists_draft_file(tmp_path,
                                                       monkeypatch):
    """全量建图路径：替身 run_measurement 返回带 new_pairs 的 invalid
    报告 → `_ensure_generate` 抛错且中断消息恰一份文档形态草稿。"""
    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    from godot_qa_toolkit.mutation import truth_select as ts

    root = tmp_path / "proj"
    (root / "tests").mkdir(parents=True)
    (root / "calc.gd").write_text("extends RefCounted\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}), encoding="utf-8")
    (root / "tests" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
        encoding="utf-8")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n", encoding="utf-8")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)

    report = {
        "arms_state": {"gut_full": {"state": "invalid",
                                    "invalid_reason": "new_failures",
                                    "invalid_evidence": {
                                        "new_pairs": ["a.gd::t1"]},
                                    "bundles": 2, "pairs": 6,
                                    "probes_fired": 9}},
        # measurement report 的 arms 是 list 形（orchestrator 报告），
        # 供 `_intolerance_annex` 按 arms[0] 取原始 test_failures。
        "arms": [{"arm": "gut_full",
                  "test_failures": {"new_pairs": ["a.gd::t1"]}}],
    }
    monkeypatch.setattr(orch_mod, "run_measurement",
                        lambda *a, **k: report)
    monkeypatch.setattr(orch_mod, "fail_on_red_baseline",
                        lambda: False)
    import godot_qa_toolkit.mutation.truth_select as ts_mod
    # 映射 doc（load_map 产物）的 arms 是 dict 投影，供
    # `_build_gate_fail_reason(annex=False)` 按 arms.gut_full 取。
    map_doc = {
        "schema_version": "test-attribution/7",
        "arms_state": report["arms_state"],
        "arms": {"gut_full": {"test_failures":
                                  {"new_pairs": ["a.gd::t1"]}}},
    }
    monkeypatch.setattr(ams, "load_map", lambda p: map_doc)

    out = str(tmp_path / "map.json")
    with pytest.raises(ams.MutationSelectionError) as ei:
        amb._ensure_generate(str(root), out, [str(root / "calc.gd")],
                            timeout_s=None, action="create",
                            rebuild_reason=None, t0=0.0)
    msg = str(ei.value)
    assert "generated mapping has invalid arms" in msg
    # SEE-1717 M-1/R-2 改钉：全量建图路径的可保存草稿 = 证据文件
    # （`.qa-cache/gqt-intolerance-draft.json`，arms 报告的 list 形也
    # 归一提取），消息不再内联 JSON。
    assert '"name": "t1"' not in msg
    draft_file = root / ".qa-cache" / "gqt-intolerance-draft.json"
    assert draft_file.is_file(), "可保存草稿落盘"
    draft = json.loads(draft_file.read_text(encoding="utf-8"))
    assert [t["name"] for t in draft["tests"]] == ["t1"]
    assert draft["coverage_limitations"] == []
    assert "declaration draft" in msg


def test_stage_keys_carry_prepare_phases():
    """§SPEC-PLANFIRST B：prepare 盲区消灭——映射构建路径的分段键
    （instrument_prepare/baseline_preflight/gut_full_arm/gherkin_arm）
    在 STAGE_KEYS 契约内（run_measurement 落 report.stage_timings）。"""
    from godot_qa_toolkit.stagetiming import STAGE_KEYS
    for k in ("instrument_prepare", "baseline_preflight", "gut_full_arm",
              "gherkin_arm", "total"):
        assert k in STAGE_KEYS
    clock = __import__("godot_qa_toolkit.stagetiming",
                       fromlist=["StageClock"]).StageClock()
    d = clock.disclosure()
    assert set(d.keys()) == set(STAGE_KEYS)
    assert all(v == 0.0 for v in d.values())
