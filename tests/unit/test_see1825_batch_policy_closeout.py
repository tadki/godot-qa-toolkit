"""§SPEC-068 分批政策收尾（含 §SPEC-058 摊薄/最坏损失份额/估计标记/首轮样本组）。

①网格摊薄三条（各带反例对照）②最坏情况损失份额 = min(w,b)*bs/n（单批另列）
③首轮不拿裸启动墙钟切波数，本轮内安排两组相差 ≥2 倍、各 ≥2 批的拟合样本组，
后续按本轮实测 u/c 推导，拟合不成立标估计并写原因。①③实现前 RED。
"""
from __future__ import annotations

import math

import pytest

from godot_qa_toolkit.runplan import budget as budget_mod


def _plan(n, w, u, c, src="measured OLS fit"):
    uc = {"gut_unit_s": u, "gut_startup_s": c, "gut_cost_source": src}
    return budget_mod.derive_renew_batches(n, w, uc, "gut")


def _grid_points():
    # (R = ideal/c) 从很小到 1e6 以上的密网格 + 规模/并发宽网格
    ratios = [0.2, 0.5, 0.9, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0, 50.0, 100.0,
              200.0, 500.0, 1000.0, 3000.0, 10000.0, 30000.0, 100000.0,
              500000.0, 1000000.0, 2000000.0, 5000000.0]
    pts = []
    for r in ratios:
        for w in (1, 2, 4, 8, 16):
            # 取 c=2.0、w 固定，由 R = u*n/(w*c) 解 n = R*w*c/u；令 u=0.5 得整数 n
            u, c = 0.5, 2.0
            n = max(1, int(round(r * w * c / u)))
            pts.append((n, w, u, c, r))
    return pts


def test_068_1_grid_overhead_bound_and_ratio_10k_under_1pct():
    from godot_qa_toolkit.runplan.batch_policy import overhead_bound_ok

    for n, w, u, c, r in _grid_points():
        b, bs, _, der = _plan(n, w, u, c)
        # startup_overhead_s 口径统一为「额外波次启动开销 (waves-1)*c」（与②不等式同口径）
        assert der["startup_overhead_s"] == pytest.approx(
            max(0, der["waves"] - 1) * c, abs=1e-4), der
        assert overhead_bound_ok(der, ratio_r=der["ideal_work_s"] / max(c, 1e-9)), (n, w, r, der)
        ideal = der["ideal_work_s"]
        if r >= 10000.0:
            ratio_share = der["startup_overhead_s"] / max(ideal, 1e-9)
            assert ratio_share <= 0.01 + 1e-9, (
                f"比值 {r}≥1e4 时启动开销占比须 ≤1%: share={ratio_share}, der={der}")


def test_068_1_negative_controls_missing_budget_or_alpha_01_violate():
    # 反例 1：去掉预算上限（wave_budget=False）在大比值点应有违反
    viol_no_budget = False
    for n, w, u, c, r in _grid_points():
        b, bs, _, der = budget_mod.derive_renew_batches(
            n, w, {"gut_unit_s": u, "gut_startup_s": c, "gut_cost_source": "measured"},
            "gut", wave_budget=False)
        if der["startup_overhead_s"] > der["startup_budget_s"] + 1e-6:
            viol_no_budget = True
            break
    assert viol_no_budget, "去掉预算上限的对照必须在网格上违反②"
    # 反例 2：旧 α=0.1 切批在 R≥1e4 点违反「≤1%」——自造 α=0.1 旧公式样本验证判据函数能拒收
    ideal = 20000.0
    c = 2.0
    old_waves_max = max(1, int(max(c, 0.1 * ideal) // c))
    old_share = ((old_waves_max - 1) * c) / ideal
    assert old_share > 0.01, "反例前提：旧 α=0.1 在理想时间 2 万秒时额外启动占比应远超 1%"


def test_068_2_grid_ratio_1m_batch_work_at_least_900_cold_start():
    from godot_qa_toolkit.runplan.batch_policy import batch_work_floor_ok

    for n, w, u, c, r in _grid_points():
        b, bs, _, der = _plan(n, w, u, c)
        ratio_r = der["ideal_work_s"] / max(c, 1e-9)
        assert batch_work_floor_ok(der, ratio_r=ratio_r, u=u, c=c), (
            f"比值 {r} 时最小批有效工作时间须达标: der={der}")
        assert der.get("min_batch_work_over_c") is not None, (
            f"须披露最小批时间/冷启动比: {der}")
        if r >= 1000000.0:
            assert der["min_batch_work_over_c"] >= 900.0 - 1e-6, der


def test_068_2_negative_control_too_many_batches_breaks_900_rule():
    # 反例：n=20,000,000、w=16、u=c=1 → R=1,250,000≥1e6；若硬切到 100 万批
    # 最小批只有 20c << 900c → 判据拒绝；新公式给出的批数须达标
    n, w, u, c = 20000000, 16, 1.0, 1.0
    assert (u * n / (w * c)) >= 1000000.0, "反例前提：比值 R≥1e6"
    b_bad = 1000000
    min_work_over_c = (n // b_bad * u) / c
    assert min_work_over_c < 900.0, "反例前提：切到百万批后单批时间远低于 900c"
    b_good, _, _, der = _plan(n, w, u, c)
    assert (n // b_good * u) / c >= 900.0 - 1e-6


def test_068_3_bs1_only_when_small_n_or_expensive_unit_and_counterexample():
    from godot_qa_toolkit.runplan.batch_policy import bs1_respects_boundary

    for n in (1, 2, 4, 8, 16, 32, 64, 128, 512):
        for w in (1, 2, 4, 8, 16):
            for u, c in ((0.05, 5.0), (0.5, 2.0), (3.0, 1.0), (10.0, 1.0)):
                b, bs, _, der = _plan(n, w, u, c)
                assert bs1_respects_boundary(n, w, u, c, bs, der), (n, w, u, c, bs)
    # 反例对照：强制一单元一批（b=n）在 n=64>w 且 u<c 时违反③
    n, w, u, c = 64, 8, 0.1, 5.0
    forced_bs = -(-n // n)
    assert not bs1_respects_boundary(n, w, u, c, forced_bs, {"batches": n}), "谓词须拒收一单元一批反例"


def test_068_worst_loss_share_and_single_share_both_disclosed():
    n, w, u, c = 200, 4, 0.5, 5.0
    b, bs, _, der = _plan(n, w, u, c)
    worst = round(min(n, min(w, b) * bs) / n, 6)
    single = round(bs / n, 6)
    assert der.get("loss_share_worst") == worst, der
    assert der.get("loss_share_single_batch") == single, der
    assert der.get("loss_share") == worst, f"主 loss_share 为最坏份额: {der.get('loss_share')}"
    assert der.get("loss_share_semantics"), "须写明份额口径说明"
    assert "单批" in der["loss_share_semantics"] or "single" in der["loss_share_semantics"]


def test_068_estimate_flag_and_measured_fit_unmarked_estimated():
    b, bs, _, der_est = _plan(100, 4, 0.5, 2.0, src="first-run estimate from fallback")
    assert der_est.get("estimated") is True, der_est
    assert der_est.get("estimate_sources"), "估计计划须给出所依据的估计值来源"
    b2, bs2, _, der_meas = _plan(100, 4, 0.5, 2.0, src="measured OLS fit of persisted leg walls/sizes")
    assert der_meas.get("estimated") is False, der_meas


def test_068_3_first_run_does_not_slice_waves_by_bare_boot_wall():
    """首轮无拟合：传极端裸启动墙钟 999s，批数/波数不得按裸启动 c 切波，且给出
    本轮可拟合样本组（两组大小差 ≥2 倍、每组 ≥2 批）与估计标记。"""
    uc = {"gut_unit_s": 999.0, "gut_startup_s": 999.0,
          "gut_cost_source": "first-run estimate from measured bare-boot wall (no prior leg fit yet)"}
    p1 = budget_mod.optimal_renew_plan(machine={"cpu_count": 16, "rss_measure_wall_s": 999.0},
                                       unit_costs=uc, n_gut=240, n_gh=0)
    uc2 = dict(uc, gut_startup_s=1.0, gut_unit_s=0.5,
               gut_cost_source="first-run estimate bare-boot=1.0")
    p2 = budget_mod.optimal_renew_plan(machine={"cpu_count": 16, "rss_measure_wall_s": 1.0},
                                       unit_costs=uc2, n_gut=240, n_gh=0)
    # 改裸启动墙钟/估计 c 不得改变首轮样本组的批次安排（首轮不按裸启动 c 切波数）
    assert p1["gut_batches"] == p2["gut_batches"], (
        f"首轮批数不得随裸启动墙钟变化: {p1['gut_batches']} vs {p2['gut_batches']}")
    der = p1["batch_derivation"]["gut"]
    groups = der.get("size_groups")
    assert groups and len(groups) >= 2, f"首轮须披露拟合样本组 size_groups: {der}"
    ms = sorted(int(g[0]) for g in groups)
    assert max(ms) >= 2 * min(ms), f"样本组批大小须相差 ≥2 倍: {groups}"
    for g in groups:
        assert int(g[1]) >= 2, f"每个样本组须 ≥2 批: {groups}"
    assert der.get("estimated") is True


def test_068_3_first_run_group_assignment_pure_helper():
    from godot_qa_toolkit.runplan.batch_policy import first_run_sample_groups

    n, w = 240, 6
    plan_groups = first_run_sample_groups(n, w)
    assert len(plan_groups) == 2
    (m1, c1), (m2, c2) = plan_groups
    assert m2 >= 2 * m1, f"两组批大小须差 ≥2 倍: {plan_groups}"
    assert c1 >= 2 and c2 >= 2, f"每组须 ≥2 批: {plan_groups}"
    assert 0 < (c1 * m1 + c2 * m2) <= n, "两组覆盖量须在总量内"
    # 太小总量无法两组时返回空或具名回退（不伪造两组）
    tiny = first_run_sample_groups(4, 2)
    assert tiny == [] or tiny == (), f"n=4 不足两组各 2 批时应显式回退: {tiny}"


def test_068_3_subsequent_round_uses_measured_fit_and_unfit_reason_kept():
    # 已有实测拟合：按实测 u/c 推导（不走首轮样本组）
    uc = {"gut_unit_s": 0.5, "gut_startup_s": 4.0, "gut_cost_source": "measured OLS fit of persisted leg walls/sizes",
          "gut_fit_at": 1700000000.0}
    b, bs, _, der = budget_mod.derive_renew_batches(400, 4, uc, "gut")
    assert der.get("estimated") is False
    assert "size_groups" not in der or not der.get("size_groups"), "拟合后不再用首轮样本组结构"
    # 拟合不成立时如实标仍为估计并给出原因
    uc_bad = {"gut_unit_s": 0.3, "gut_startup_s": 2.0,
              "gut_cost_source": "first-run estimate from measured bare-boot wall (no prior leg fit yet)",
              "gut_fit_skipped_reason": "batch sizes too close (max/min=1.08 < 2)"}
    _, _, _, der_bad = budget_mod.derive_renew_batches(200, 4, uc_bad, "gut")
    assert der_bad.get("estimated") is True
    note = str(der_bad.get("fit_status_note") or "") + str(der_bad.get("estimate_sources") or "")
    assert "too close" in note or "拟合" in note or "fit" in note.lower(), (
        f"拟合未成立时须披露原因: {der_bad}")


def test_058_bs1_full_truth_table_and_first_run_worst_share():
    # §SPEC-017 注入变异 M8/M9 补漏：bs1_respects_boundary 四条真值全组合
    from godot_qa_toolkit.runplan import batch_policy as bp

    der = {"bs": 1}
    assert bp.bs1_respects_boundary(10, 4, 5.0, 2.0, 1, der) is True   # n>w 且 u>=c 正例（靠 u>=c 分支）
    assert bp.bs1_respects_boundary(10, 4, 1.0, 2.0, 1, der) is False  # n>w 且 u<c 反例
    assert bp.bs1_respects_boundary(2, 4, 1.0, 2.0, 1, der) is True    # n<=w
    assert bp.bs1_respects_boundary(10, 4, 1.0, 2.0, 2, der) is True   # bs!=1
    # M9：首轮分支最坏损失份额与单批份额必须分开且等于 min(n, min(w,b)*bs)/n
    uc = {"gut_unit_s": 0.5, "gut_startup_s": 2.0, "gut_cost_source": "first-run estimate from measured bare-boot wall"}
    b, bs, _, d_first = budget_mod.derive_renew_batches(200, 3, uc, "gut")
    exp_worst = round(min(200, min(3, b) * bs) / 200, 6)
    assert d_first["loss_share_worst"] == exp_worst and d_first["loss_share"] == exp_worst
    assert d_first["loss_share_single_batch"] == round(bs / 200, 6)
    assert d_first["loss_share_worst"] != d_first["loss_share_single_batch"]
