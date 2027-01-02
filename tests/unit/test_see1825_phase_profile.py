"""§SPEC-070/071 剖析与对比纯函数判别测试（17 条 ≤18，零 skip，零子进程，零仓库文件读取）。"""

from __future__ import annotations

from tests.support.phase_profile import (
    aggregate_concurrent_substeps,
    aggregate_substeps,
    build_round_args,
    compare_rounds,
    decompose_leg,
    guard_root_pure,
    load_symmetry,
    median_of,
    overlap_concurrency,
    parallel_templates_active,
    retry_allowed,
    select_feature_target,
    select_gut_target,
    stage_regression_ok,
    sums_for_report,
    templates_decomposition,
    threshold_met,
    validate_profile_report,
    validate_round,
)


def _sub(name, dur, workload=None):
    return {"name": name, "duration_s": dur, "workload": workload or {}}


def _clean_report():
    st = {"selection": 1.0, "templates": 3.0, "instrument_and_slot_prep": 4.0,
          "gut_arm": 10.0, "gherkin_arm": 8.0, "harvest_writeback": 2.0,
          "freshness_recheck": 1.0}
    sub = {k: {"ok": True, "reason": "", "items": [_sub("a", 1.0)]} for k in
           ("selection", "templates", "instrument_and_slot_prep",
            "harvest_writeback", "freshness_recheck")}
    return {"loads": {"fresh": True, "missing_count": 0},
            "checks": {"c1": True}, "substeps": sub,
            "sums": {"three_stage_total_s": 9.0, "stage_totals": st},
            "negative_control": {"ran": True, "flagged": True},
            "commit": "abc", "machine_load": {"load1": 1.0}}


def test_aggregate_serial_ok_under_and_double_counting():
    agg = aggregate_substeps([_sub("ingest", 0.8, {"records": 3}), _sub("csv", 0.15)], 1.0)
    assert agg["ok"] is True and agg["items"][0]["workload"] == {"records": 3}
    under = aggregate_substeps([_sub("ingest", 0.5)], 1.0)
    assert under["ok"] is False and "attribution incomplete" in under["reason"]
    dbl = aggregate_substeps([_sub("ingest", 0.8), _sub("ingest", 0.8), _sub("csv", 0.2)], 1.0)
    assert dbl["ok"] is False and "double counting" in dbl["reason"]
    neg = aggregate_substeps([_sub("bad", -0.2), _sub("ok", 0.95)], 1.0)
    assert neg["ok"] is False and "negative duration" in neg["reason"]
    assert aggregate_substeps([_sub("x", 0.0)], 0.0)["ok"] is False


def test_aggregate_concurrent_and_overlap_concurrency():
    ok = aggregate_concurrent_substeps([_sub("gut", 0.6), _sub("gh", 0.35)], 0.6)
    assert ok["ok"] is True
    assert aggregate_concurrent_substeps([_sub("gut", 0.3)], 0.6)["ok"] is False
    oc = overlap_concurrency([(0.0, 4.0), (1.0, 3.0)], (0.0, 4.0))
    assert oc["peak_concurrency"] == 2 and oc["effective_concurrency"] == 1.5
    serial = overlap_concurrency([(0.0, 1.0), (1.0, 2.0)], (0.0, 2.0))
    assert serial["peak_concurrency"] == 1 and serial["effective_concurrency"] == 1.0


def test_decompose_leg_residual_and_overcount():
    d = decompose_leg([_sub("a", 0.4, {"n": 2}), _sub("b", 0.5)], 1.0)
    assert d["ok"] is True and d["coverage"] == 0.9
    assert d["substep_total_s"] == 0.9
    assert d["residual_s"] == 0.1 and d["residual_ratio"] == 0.1
    assert all(i["name"] != "_residual_uncovered" for i in d["items"])
    over = decompose_leg([_sub("a", 0.8), _sub("a2", 0.6)], 1.0)
    assert over["over"] is True and over["ok"] is False
    poor = decompose_leg([_sub("a", 0.5)], 1.0)
    assert poor["ok"] is False and poor["residual_ratio"] == 0.5


def test_sums_and_validate_report_clean():
    assert sums_for_report({"templates": 3.0, "instrument_and_slot_prep": 4.0,
                            "harvest_writeback": 2.0, "selection": 1.0})["three_stage_total_s"] == 9.0
    assert sums_for_report({"selection": 1.0, "templates": 3.0, "instrument_and_slot_prep": 4.0,
                            "harvest_writeback": 2.0, "freshness_recheck": 1.0})["nonexec_total_s"] == 11.0
    assert validate_profile_report(_clean_report()) == []


def test_validate_report_red_on_missing_stage_items_and_false_check():
    r = _clean_report()
    del r["substeps"]["harvest_writeback"]
    assert any("missing for stage harvest_writeback" in f for f in validate_profile_report(r))
    r2 = _clean_report()
    r2["checks"]["c2"] = False
    assert any("check c2 is false" in f for f in validate_profile_report(r2))
    r3 = _clean_report()
    r3["substeps"]["templates"] = {"ok": True, "items": [], "wall_s": 5.0}
    assert any("substeps empty for stage templates" in f for f in validate_profile_report(r3))
    r4 = _clean_report()
    r4["substeps"]["templates"] = {"ok": True, "items": [], "wall_s": 0.0}
    assert not any("substeps empty" in f for f in validate_profile_report(r4))


def test_validate_report_red_on_not_fresh_negctl_and_sum():
    r = _clean_report()
    r["loads"]["fresh"] = False
    r["loads"]["missing_count"] = 2
    r["negative_control"]["flagged"] = False
    r["sums"]["three_stage_total_s"] = 99.0
    fails = validate_profile_report(r)
    for key in ("not fresh", "unexecuted", "NOT flagged", "three_stage_total_s"):
        assert any(key in f for f in fails)


def test_select_gut_target_counts_distinct_scripts_not_identities():
    recs = []
    for s in range(25):
        for fn in ("test_a", "test_b"):
            recs.append({"identity": f"res://tests/test_{s}.gd::{fn}", "arm": "gut_full",
                         "input_files": {"systems/a/hot.gd": "h1", "res://systems/b/also.gd": "h2"}})
    recs.append({"identity": "res://tests/test_0.gd::test_a", "arm": "gut_full",
                 "input_files": {"systems/a/hot.gd": "h1"}})
    sel = select_gut_target(recs, ["systems/a/hot.gd", "systems/b/also.gd"], 20, 40)
    ch = sel["chosen"]
    assert ch["file"] == "systems/a/hot.gd"
    assert ch["distinct_gut_scripts"] == 25  # 27 条身份只对应 25 个不同脚本（复测脚本不重复计）
    assert ch["in_range"] is True


def test_select_gut_target_range_fallback_and_gherkin_exclusion():
    recs = [{"identity": "gherkin://feature/x::t1", "arm": "gherkin", "feature_path": "features/x.feature",
             "input_files": {"systems/a/hot.gd": "h"}} for _ in range(30)]
    recs += [{"identity": f"res://tests/t{s}.gd::fn", "arm": "gut_full",
              "input_files": {"systems/c/only3.gd": "h"}} for s in range(3)]
    sel = select_gut_target(recs, ["systems/a/hot.gd", "systems/c/only3.gd"], 20, 40)
    assert sel["chosen"]["file"] == "systems/c/only3.gd"
    assert sel["chosen"]["in_range"] is False  # gherkin 记录不混进 GUT 入选数
    assert sel["chosen"]["distinct_gut_scripts"] == 3


def test_select_feature_target():
    recs = [{"identity": "gherkin://feature/b::t", "arm": "gherkin", "feature_path": "gherkin/b.feature"}]
    sel = select_feature_target(recs, ["gherkin/a.feature", "gherkin/b.feature"])
    assert sel["file"] == "gherkin/b.feature" and sel["has_ledger_records"] is True
    assert select_feature_target(recs, [])["file"] == ""


def test_guard_root_pure_rejects_all_bad_shapes():
    prot = ["/tmp/see1807-seed", "/tmp/see1807-base"]
    ok = guard_root_pure("/tmp/copy", True, True, False, True, prot)
    assert ok == ""
    for label, args in (
        ("nonexistent", ("/tmp/missing", False, True, False, True)),
        ("no_godot", ("/tmp/copy", True, True, False, False)),
        ("git", ("/tmp/copy", True, True, True, True)),
        ("equals_seed", ("/tmp/see1807-seed", True, True, False, True)),
        ("inside_seed", ("/tmp/see1807-seed/sub", True, True, False, True)),
        ("contains_seed_tmp", ("/tmp", True, True, False, True)),
    ):
        reason = guard_root_pure(*args, prot)
        assert reason, f"{label} should be rejected"
    assert "protected" in guard_root_pure("/tmp", True, True, False, True, prot)


def test_validate_round_rc_gate():
    good = {"idx": 1, "rc": 0, "commit": "abc", "outer_wall_s": 10.0,
            "round_report": {"sums": {"three_stage_total_s": 5.0}, "loads": {"fresh": True}}}
    assert validate_round(good) == []
    bad_rc = dict(good, rc=1)
    assert any("rc=1" in r for r in validate_round(bad_rc))
    bad_commit = dict(good, commit="")
    assert any("commit missing" in r for r in validate_round(bad_commit))
    bad_rep = dict(good, round_report={"sums": {"three_stage_total_s": None}, "loads": {"fresh": True}})
    assert any("three_stage_total_s" in r for r in validate_round(bad_rep))


def test_load_symmetry_judgment():
    sym = load_symmetry([10.0, 11.0], [10.5, 11.5], 0.30)
    assert sym["symmetric"] is True and sym["label"] == "负载对称"
    asym = load_symmetry([5.0, 5.0], [30.0, 31.0], 0.30)
    assert asym["symmetric"] is False and asym["label"] == "负载不对称、结果不可信"


def test_retry_allowed_explicit_flag_only():
    assert retry_allowed(False, 1) is False
    assert retry_allowed(True, 1) is True
    assert retry_allowed(True, 2) is False
    assert retry_allowed(True, 0) is True  # 只有一组已跑时（sweeps_done 传 1）才允许复跑


def test_compare_rounds_swapped_negctl_and_threshold():
    r = compare_rounds(100.0, 55.0)
    assert r["drop"] == 0.45 and threshold_met(r["drop"], 0.4)
    sw = compare_rounds(55.0, 100.0)
    assert sw["drop"] < 0 and sw["met"] is False
    assert compare_rounds(0.0, 5.0)["met"] is False


def test_stage_regression_and_median():
    reg = stage_regression_ok({"a": 10.0, "b": 20.0}, {"a": 10.5, "b": 23.0}, 0.1)
    assert reg["ok"] is False and reg["items"]["a"]["over"] is False
    assert median_of([3.0, 1.0, 2.0]) == 2.0 and median_of([4.0, 1.0]) == 2.5 and median_of([]) == 0.0


def test_templates_parallel_pool_item_and_serial_unchanged():
    """D-026：并行池路径父进程无叶子时出一项「进程池整体准备」且覆盖 1；
    串行路径叶子已覆盖墙钟时不加该项、不过计、行为不变。"""
    par = templates_decomposition([], 4.0, n_templates_files=429, workers=4, parallel=True)
    assert len(par["items"]) == 1 and par["coverage"] == 1.0 and par["ok"] is True
    it = par["items"][0]
    assert "process_pool" in it["name"] and "glue" not in it["name"]
    assert it["workload"]["n_templates_files"] == 429 and it["workload"]["workers"] == 4
    assert it["workload"]["per_file_timing_recovered"] is False
    par2 = templates_decomposition([_sub("tpl:leaf", 1.5)], 4.0, n_templates_files=429,
                                   workers=4, parallel=True)
    assert [i["name"] for i in par2["items"]].count("process_pool_prepare") == 1
    ser = templates_decomposition([_sub("tpl:leaf", 4.0)], 4.0, parallel=False)
    assert [i["name"] for i in ser["items"]] == ["tpl:leaf"]
    assert ser["over"] is False and ser["ok"] is True
    assert parallel_templates_active(429, 4, 200) is True
    assert parallel_templates_active(429, 0, 200) is False
    assert parallel_templates_active(429, 1, None) is False


def test_templates_leaves_exceed_wall_red():
    """叶子之和超过段墙钟判红（防过计门不被并行池项绕过）。"""
    r = templates_decomposition([_sub("tpl:leaf", 0.8), _sub("tpl:leaf2", 0.8)],
                                1.0, n_templates_files=10, workers=4, parallel=True)
    assert r["over"] is True and r["ok"] is False
