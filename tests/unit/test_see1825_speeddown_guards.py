"""SEE-1825 实现批：对比脚本加固判别单测（预热轮与离群判定，纯函数）。

钉住（停点 B 前置 1）：
- 同一侧两轮相差超过三成 → 判「离群」并具名该侧，不出达标结论；
- 贴着三成以内（含相等）不算离群；
- 预热轮不计入中位数与离群判定（median_of 已钉）。
"""
from tests.support.phase_profile import (
    build_round_args,
    capacity_gate_decision,
    dirty_tree_guard,
    expected_commit_guard,
    median_of,
    outlier_reason,
    outlier_retry_allowed,
    reject_side_outliers,
    round_eq_root,
    same_code_band_met,
    same_code_guard,
    validate_round,
)



def test_tight_rounds_not_outlier():
    assert outlier_reason([21.0, 22.0], [21.5, 22.5]) is None


def test_baseline_outlier_named():
    r = outlier_reason([20.0, 30.4], [22.0, 22.5])
    assert r and "baseline" in r and "离群" in r


def test_treated_outlier_named():
    r = outlier_reason([22.0, 22.4], [21.0, 33.0])
    assert r and "treated" in r


def test_exactly_thirty_percent_not_outlier():
    assert outlier_reason([20.0, 26.0], [22.0, 22.5]) is None


def test_median_excludes_warmup_by_caller_contract():
    vals = [30.4, 22.0, 22.5, 21.0]
    assert median_of(vals) == 22.25


def test_same_code_guard():
    assert same_code_guard("aaa", "aaa") == ""
    r = same_code_guard("5901c81c", "b18b0f1e")
    assert r and "same-code" in r and "5901c81c" in r


def test_same_code_band_met_noise_gate():
    """§SPEC-075③：同码组判据是 ±10% 噪声带——带内（含贴边）为过，
    超带判红；降幅缺失（None）不得放行。"""
    assert same_code_band_met(0.0)
    assert same_code_band_met(0.08)
    assert same_code_band_met(-0.10)
    assert not same_code_band_met(0.11)
    assert not same_code_band_met(-0.25)
    assert not same_code_band_met(None)


def test_round_args_skip_coverage_kol_and_fixture():
    """§SPEC-075④/D-026 批次：KOL 模式与夹具模式下基线轮（非预热）都带
    --skip-coverage，受验轮不带；预热轮构造夹具参数不带 skip。"""
    kol_b = build_round_args("gut", "baseline", "/tmp/src_kol", fixture_scale="")
    kol_t = build_round_args("gut", "treated", "/tmp/src_kol", fixture_scale="")
    fix_b = build_round_args("gut", "baseline", "/tmp/fix", fixture_scale="mid", warmup=False)
    fix_t = build_round_args("gut", "treated", "/tmp/fix", fixture_scale="mid", warmup=False)
    warm = build_round_args("full", "treated", "/tmp/fix", fixture_scale="mid", warmup=True)
    for b in (kol_b, fix_b):
        assert "--skip-coverage" in b and "--scenario" in b and "--project-root" in b
    for t in (kol_t, fix_t, warm):
        assert "--skip-coverage" not in t
    assert "--fixture" in warm and "--small-root" in warm and "--scenario" in warm


def test_capacity_gate_decisions(tmp_path):
    """D-030：容量闸三态——>0 直接跑；为 0 未超时等待；为 0 达超时停。"""
    assert capacity_gate_decision(4, 0) == "run"
    assert capacity_gate_decision(0, 295, 600) == "wait"
    assert capacity_gate_decision(0, 600, 600) == "stop"
    # tmp_path 合成账本路径也走同一优先级读取（eq_snapshot 最优先）。
    snap = tmp_path / "snap1"
    (snap / ".qa-cache" / "ledger-v1").mkdir(parents=True)
    (snap / ".qa-cache" / "ledger-v1" / "heads.json").write_text("{}", encoding="utf-8")
    r = {"eq_snapshot": str(snap), "eq_root": "/gone/ws/eq", "root": "/gone/ws/copy"}
    assert round_eq_root(r) == str(snap)
    assert round_eq_root({"root": "/only/root"}) == "/only/root"
    assert round_eq_root({}) == ""


def test_reject_side_outliers_one_slow_round():
    """D-029：同侧一个慢轮偏离本侧中位数超三成被剔除，中位只看留下的轮。"""
    kept, rej, med, ins = reject_side_outliers([6.9, 7.0, 6.95, 14.7])
    assert ins is False and len(kept) == 3 and len(rej) == 1
    assert rej[0][0] == 3 and rej[0][1] == 14.7
    assert med == median_of([6.9, 7.0, 6.95])


def test_reject_side_outliers_two_slow_insufficient():
    """D-029：两个慢轮把留下的轮挤到不足 3 → 测量不足。"""
    kept, rej, med, ins = reject_side_outliers([6.9, 7.0, 14.7, 15.0])
    assert ins is True and len(kept) == 2 and len(rej) == 2


def test_reject_side_outliers_no_outlier_identical():
    """D-029：无离群时不剔除任何轮，中位与全量一致。"""
    vals = [7.0, 7.1, 6.95, 7.05]
    kept, rej, med, ins = reject_side_outliers(vals)
    assert ins is False and rej == [] and len(kept) == len(vals)
    assert med == median_of(vals)


def test_dirty_tree_guard():
    assert dirty_tree_guard(0) == ""
    r = dirty_tree_guard(3)
    assert r and "dirty" in r and "refusing" in r


def test_expected_commit_guard():
    assert expected_commit_guard("c1", "c1") == ""
    r = expected_commit_guard("c9", "c1")
    assert r and "c9" in r and "c1" in r


def test_outlier_blocks_retry():
    assert outlier_retry_allowed(True, 1, True) is False
    assert outlier_retry_allowed(False, 1, False) is False
    assert outlier_retry_allowed(True, 1, False) is True


def test_owner_ruling_feature_threshold_0_2():
    """Owner 裁决（卡 01a2ce48）：feature 外层门槛 0.2——降 15% 判不达标、
    25% 判达标；gut 门槛保持 0.4——降 35% 判不达标。"""
    from tests.support.phase_profile import threshold_met
    assert threshold_met(0.15, 0.2) is False
    assert threshold_met(0.25, 0.2) is True
    assert threshold_met(0.35, 0.4) is False


def test_validate_round_expect_commit():
    base = {"idx": 1, "rc": 0, "round_report": {"sums": {"three_stage_total_s": 1.0},
                                                "loads": {"fresh": True}},
            "commit": "c1", "outer_wall_s": 2.0}
    assert validate_round(base, expect_commit="c1") == []
    errs = validate_round(base, expect_commit="c2")
    assert any("commit" in e for e in errs)

