"""§SPEC-070 剖析聚合纯函数判别测试（16 条 ≤18，零 skip，零子进程，零仓库文件读取）。

合成 dict 进 dict 出：串行/并发段聚合覆盖率正反例、§SPEC-070⑥ 负控（重复计时判红）、
两个合计口径、报告终检、§SPEC-071 降幅与对调负控、逐段变慢上限、中位数。
"""

from __future__ import annotations

from tests.support.phase_profile import (
    aggregate_concurrent_substeps,
    aggregate_substeps,
    compare_rounds,
    median_of,
    stage_regression_ok,
    sums_for_report,
    threshold_met,
    validate_profile_report,
)


def _sub(name, dur, workload=None):
    return {"name": name, "duration_s": dur, "workload": workload or {}}


def test_aggregate_serial_ok_with_workload_and_coverage():
    subs = [_sub("ingest", 0.8, {"records": 429}), _sub("csv_plan", 0.15, {"files": 2})]
    agg = aggregate_substeps(subs, 1.0)
    assert agg["ok"] is True
    assert abs(agg["substep_total_s"] - 0.95) < 1e-6
    assert agg["items"][0]["workload"] == {"records": 429}


def test_aggregate_serial_red_when_undercovered():
    agg = aggregate_substeps([_sub("ingest", 0.5)], 1.0)
    assert agg["ok"] is False
    assert "attribution incomplete" in agg["reason"]


def test_aggregate_serial_red_on_double_counting_negctl():
    subs = [_sub("ingest", 0.8), _sub("ingest", 0.8), _sub("csv_plan", 0.2)]
    agg = aggregate_substeps(subs, 1.0)
    assert agg["ok"] is False
    assert "possible double counting" in agg["reason"]


def test_aggregate_serial_red_on_negative_duration():
    agg = aggregate_substeps([_sub("bad", -0.2), _sub("ok", 0.95)], 1.0)
    assert agg["ok"] is False
    assert "negative duration" in agg["reason"]


def test_aggregate_serial_zero_stage_total_is_red():
    assert aggregate_substeps([_sub("x", 0.0)], 0.0)["ok"] is False


def test_aggregate_concurrent_peak_coverage_ok_and_red():
    subs = [_sub("gut_prep", 0.6, {"files": 12}), _sub("gh_prep", 0.35, {"features": 4})]
    ok = aggregate_concurrent_substeps(subs, 0.6)
    assert ok["ok"] is True and ok["coverage"] == 1.0
    red = aggregate_concurrent_substeps([_sub("gut_prep", 0.3)], 0.6)
    assert red["ok"] is False


def test_sums_three_stage_and_nonexec_totals():
    st = {"selection": 10.0, "templates": 3.0, "instrument_and_slot_prep": 4.0,
          "gut_arm": 100.0, "gherkin_arm": 60.0, "harvest_writeback": 20.0,
          "freshness_recheck": 2.0}
    sums = sums_for_report(st)
    assert sums["three_stage_total_s"] == 27.0
    assert sums["nonexec_total_s"] == 39.0
    assert sums["stage_totals"]["gut_arm"] == 100.0


def test_validate_report_passes_when_clean():
    rep = {"loads": {"fresh": True, "missing_count": 0},
           "substeps": {"templates": {"ok": True}},
           "sums": {"three_stage_total_s": 7.0,
                    "stage_totals": {"templates": 3.0, "instrument_and_slot_prep": 4.0,
                                     "harvest_writeback": 0.0}},
           "negative_control": {"ran": True, "flagged": True},
           "commit": "abc", "machine_load": {"load1": 1.0}}
    assert validate_profile_report(rep) == []


def test_validate_report_red_on_not_fresh_and_missing_negctl():
    rep = {"loads": {"fresh": False, "missing_count": 2},
           "substeps": {}, "sums": {}, "negative_control": {"ran": True, "flagged": True},
           "commit": "abc", "machine_load": {"load1": 1.0}}
    fails = validate_profile_report(rep)
    assert any("not fresh" in f for f in fails)
    assert any("unexecuted" in f for f in fails)


def test_validate_report_red_on_unflagged_negctl_and_bad_coverage():
    rep = {"loads": {"fresh": True, "missing_count": 0},
           "substeps": {"harvest_writeback": {"ok": False, "reason": "possible double counting"}},
           "sums": {}, "negative_control": {"ran": True, "flagged": False},
           "commit": "abc", "machine_load": {"load1": 1.0}}
    fails = validate_profile_report(rep)
    assert any("double counting" in f for f in fails)
    assert any("NOT flagged" in f for f in fails)


def test_validate_report_red_on_missing_commit_and_load():
    rep = {"loads": {"fresh": True, "missing_count": 0}, "substeps": {}, "sums": {},
           "negative_control": {"ran": True, "flagged": True}}
    fails = validate_profile_report(rep)
    assert any("commit" in f for f in fails)
    assert any("machine load" in f for f in fails)


def test_validate_report_red_on_three_stage_sum_mismatch():
    rep = {"loads": {"fresh": True, "missing_count": 0}, "substeps": {},
           "sums": {"three_stage_total_s": 9.0,
                    "stage_totals": {"templates": 3.0, "instrument_and_slot_prep": 4.0,
                                     "harvest_writeback": 0.0}},
           "negative_control": {"ran": True, "flagged": True},
           "commit": "abc", "machine_load": {"load1": 1.0}}
    assert any("three_stage_total_s" in f for f in validate_profile_report(rep))


def test_compare_rounds_drop_and_met():
    r = compare_rounds(100.0, 55.0)
    assert r["drop"] == 0.45 and r["met"] is True
    assert threshold_met(r["drop"], 0.4)


def test_compare_rounds_swapped_timing_negctl_judges_negative():
    swapped = compare_rounds(55.0, 100.0)
    assert swapped["drop"] < 0 and swapped["met"] is False
    assert threshold_met(swapped["drop"], 0.4) is False


def test_compare_rounds_zero_baseline_is_not_met():
    assert compare_rounds(0.0, 5.0)["met"] is False


def test_stage_regression_flags_over_ten_percent_slowdown():
    base = {"templates": 10.0, "harvest_writeback": 20.0}
    treated = {"templates": 10.5, "harvest_writeback": 23.0}
    reg = stage_regression_ok(base, treated, 0.1)
    assert reg["items"]["templates"]["over"] is False
    assert reg["items"]["harvest_writeback"]["over"] is True
    assert reg["ok"] is False


def test_median_of_even_and_odd_and_empty():
    assert median_of([3.0, 1.0, 2.0]) == 2.0
    assert median_of([4.0, 1.0]) == 2.5
    assert median_of([]) == 0.0
