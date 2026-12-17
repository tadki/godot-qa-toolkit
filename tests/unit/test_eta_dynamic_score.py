"""SEE-1754 §SPEC-021：动态 ETA 评分逻辑的单元契约。

评分是纯函数面（score_evidence / run_level_timeline /
checkpoint_estimates）：真机 run 由 eta_dynamic_acceptance 采集证据，
本文件用合成证据行钉评分判据——逐 run / 逐 checkpoint 单点误差、
样本量、位点量、自然负载窗口，不达标即 failed（不做均值掩盖）。"""

from __future__ import annotations

import pytest

from tests.integration.eta_dynamic_acceptance import checkpoint_estimates, \
    run_level_timeline, score_evidence


def _record(name: str, set_name: str, *, executed=20, wall=60.0,
            initial=55.0, completed_series=None, load=0.5,
            channel="serial", jobs=1) -> dict:
    """合成 run：completed_series = [(observed_wall, shard 形态 eta 列表)]
    简化形态——每 tick 一个分片（completed/total/remaining 全 given）。"""
    samples = []
    leg = (completed_series[1][0] - completed_series[0][0]
           if len(completed_series or []) > 1 else 1.0)
    for wall_s, completed in (completed_series or []):
        remaining = (executed - completed) * leg
        samples.append({"observed_wall_s": round(wall_s, 3),
                        "eta": {"status": "estimated",
                                "completed": completed, "total": executed,
                                "remaining_s": round(remaining, 3),
                                "rate_sites_per_s": round(1.0 / leg, 3)}})
    return {"name": name, "set": set_name, "channel": channel,
            "jobs": jobs, "executed": executed,
            "wall_external_s": wall, "initial_estimate_s": initial,
            "progress_samples": samples, "loadavg_start": load,
            "loadavg_end": load}


def _stable_series(executed=20, step=1.0, leg=2.5, start=15.0):
    """稳定吞吐序列：start 后每 leg 秒完成一个位点（wall 与 leg 自洽）；
    外部墙钟真值 = start + executed × leg。"""
    return [(round(start + i * leg, 3), i) for i in range(0, executed + 1)]


class TestScoreHappyPath:
    def test_passing_set(self):
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration",
                              completed_series=_stable_series()))
        for i in range(6):
            ev.append(_record(f"hold-{i}", "holdout", wall=65.0,
                              initial=60.0,
                              completed_series=_stable_series(),
                              load=0.5 if i < 3 else 2.5))
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "passed", result["failures"]
        assert result["load_windows"] == ["idle", "loaded"]
        assert result["holdout_runs"] == 6


class TestScoreFailures:
    def test_insufficient_holdout_runs(self):
        ev = [_record(f"hold-{i}", "holdout",
                      completed_series=_stable_series()) for i in range(5)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("hold-out runs 5" in f for f in result["failures"])

    def test_insufficient_valid_sites(self):
        ev = [_record(f"hold-{i}", "holdout", executed=10, wall=40.0,
                      initial=36.0,
                      completed_series=_stable_series(executed=10))
              for i in range(6)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("valid sites 10" in f for f in result["failures"])

    def test_initial_error_over_30_percent_fails_single_run(self):
        ev = [_record("hold-0", "holdout", wall=65.0, initial=100.0,
                      completed_series=_stable_series(), load=0.5)]
        ev += [_record(f"hold-{i}", "holdout", wall=65.0, initial=60.0,
                       completed_series=_stable_series(), load=0.5)
               for i in range(1, 6)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("initial error" in f for f in result["failures"])

    def test_single_checkpoint_overrun_fails_without_mean_masking(self):
        """5/6 run 全绿，第 6 个只有 p75 单点超差 → failed（单点不达标即
        不通过；不被其余 run 的均值掩盖）。"""
        ev = []
        for i in range(5):
            ev.append(_record(f"hold-{i}", "holdout", wall=65.0,
                              initial=60.0,
                              completed_series=_stable_series(), load=0.5))
        # p75 后吞吐骤降一倍（腿时间翻倍）——p75 估计按降前速率外推 →
        # 单点超差而其余 checkpoint 达标（不被均值掩盖）。
        series = [(15.0 + i * 2.5, i) for i in range(13)]
        t = 15.0 + 12 * 2.5
        for i in range(13, 21):
            t += 5.0
            series.append((round(t, 3), i))
        ev.append(_record("hold-5", "holdout", wall=65.0 + 20.0,
                          initial=60.0, completed_series=series, load=0.5))
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("checkpoint p75" in f for f in result["failures"])

    def test_single_natural_load_window_reported_unmet(self):
        ev = [_record(f"hold-{i}", "holdout", wall=65.0, initial=60.0,
                      completed_series=_stable_series(), load=0.5)
              for i in range(6)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("natural load windows 1" in f for f in result["failures"])


class TestRunLevelTimeline:
    def test_parallel_shards_aggregate_completed_and_estimate(self):
        shard_a = lambda c, r: {"status": "estimated", "completed": c,
                                "total": 8, "remaining_s": r,
                                "rate_sites_per_s": 0.2667}
        record = {
            "executed": 16, "wall_external_s": 60.0,
            "progress_samples": [
                {"observed_wall_s": 30.0, "eta": shard_a(2, 12.0)},
                {"observed_wall_s": 30.0, "eta": shard_a(2, 12.0)},
                {"observed_wall_s": 45.0, "eta": shard_a(4, 6.0)},
                {"observed_wall_s": 45.0, "eta": shard_a(4, 6.0)},
            ],
        }
        tl = run_level_timeline(record)
        assert [p["completed"] for p in tl] == [4, 8]
        # 稳定吞吐：两 tick 的 wall+Σ(剩余/速率) 均收敛到同一真值 75。
        assert tl[0]["total_estimate_s"] == pytest.approx(75.0, rel=0.02)
        assert tl[1]["total_estimate_s"] == pytest.approx(75.0, rel=0.02)
        cps = checkpoint_estimates(record)
        # total=16：p50 于 completed>=8 命中（第二个采样）
        assert cps["p50"]["total_estimate_s"] == pytest.approx(75.0, rel=0.02)
        assert cps["n12"] is None  # 16 位点 4 分片，无 12 样本点 → 缺如实
