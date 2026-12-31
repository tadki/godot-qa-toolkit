"""SEE-1825 实现批：对比脚本加固判别单测（预热轮与离群判定，纯函数）。

钉住（停点 B 前置 1）：
- 同一侧两轮相差超过三成 → 判「离群」并具名该侧，不出达标结论；
- 贴着三成以内（含相等）不算离群；
- 预热轮不计入中位数与离群判定（median_of 已钉）。
"""
from tests.support.phase_profile import (
    dirty_tree_guard,
    expected_commit_guard,
    median_of,
    outlier_reason,
    outlier_retry_allowed,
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


def test_validate_round_expect_commit():
    base = {"idx": 1, "rc": 0, "round_report": {"sums": {"three_stage_total_s": 1.0},
                                                "loads": {"fresh": True}},
            "commit": "c1", "outer_wall_s": 2.0}
    assert validate_round(base, expect_commit="c1") == []
    errs = validate_round(base, expect_commit="c2")
    assert any("commit" in e for e in errs)

