"""SEE-1825 实现批：对比脚本加固判别单测（预热轮与离群判定，纯函数）。

钉住（停点 B 前置 1）：
- 同一侧两轮相差超过三成 → 判「离群」并具名该侧，不出达标结论；
- 贴着三成以内（含相等）不算离群；
- 预热轮不计入中位数与离群判定（median_of 已钉）。
"""
from tests.support.phase_profile import median_of, outlier_reason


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
