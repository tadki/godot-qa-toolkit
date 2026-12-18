"""SEE-1754 §SPEC-021/023：动态 ETA 评分逻辑的单元契约。

评分是纯函数面（score_evidence / checkpoint_estimates）：真机 run 由
eta_dynamic_acceptance 采集证据，本文件用合成证据行钉评分判据——
- checkpoint 误差 = 产品内单调首跨快照 total_estimate_s vs
  eta_actual.wall_s（§SPEC-023②，不受外部 1s 采样粒度影响）；
- 初始数值覆盖每通道 ≥2、数值全部 ≤30%（§SPEC-023①）；
- unavailable 初始是合规形态（不入数值覆盖、不罚）；
- run 级 timeline 从分片历史外推（学习分片用其窗口实测速率）。"""

from __future__ import annotations

import pytest

from tests.integration.eta_dynamic_acceptance import run_level_timeline, \
    score_evidence


def _internal_checkpoints(total_estimate: "dict[str, float]") -> dict:
    return {k: {"total_estimate_s": v, "checkpoint": k}
            for k, v in total_estimate.items()}


def _record(name: str, set_name: str, *, executed=20, wall=60.0,
            initial=55.0, cps: "dict[str, float] | None" = None,
            load=0.5, channel="serial", jobs=1) -> dict:
    cps = cps if cps is not None else {
        "n12": wall * 0.95, "p50": wall * 0.97, "p75": wall * 0.99}
    return {"name": name, "set": set_name, "channel": channel,
            "jobs": jobs, "executed": executed,
            "wall_external_s": wall,
            "initial_estimate_s": initial,
            "checkpoints_internal": _internal_checkpoints(cps),
            "eta_actual": {"wall_s": wall,
                           "dynamic": {"checkpoints":
                                       _internal_checkpoints(cps)}},
            "loadavg_start": load, "loadavg_end": load}


class TestScoreHappyPath:
    def test_passing_set_both_channels_numeric(self):
        ev = []
        for i in range(3):
            ev.append(_record(f"cal-s-{i}", "calibration", channel="serial"))
            ev.append(_record(f"cal-p-{i}", "calibration",
                              channel="parallel", jobs=4))
        for i in range(3):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout",
                              channel="parallel", jobs=4))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "passed", result["failures"]
        assert result["numeric_initial_by_channel"] == {"serial": 3,
                                                        "parallel": 3}

    def test_one_unavailable_row_per_channel_is_compliant(self):
        """每通道 2 个数值 + 1 个 unavailable 初始 → 合规（§SPEC-023①）；
        unavailable 行的 checkpoints 照常评分（动态模型不受初始先验影响）。"""
        ev = [_record(f"cal-{i}", "calibration") for i in range(6)]
        for i in range(2):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout",
                              channel="parallel", jobs=4))
        unav_s = _record("hold-s-unav", "holdout", channel="serial",
                         initial=None)
        unav_p = _record("hold-p-unav", "holdout", channel="parallel",
                         jobs=4, initial=None)
        ev += [unav_s, unav_p]
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "passed", result["failures"]
        assert result["numeric_initial_by_channel"] == {"serial": 2,
                                                        "parallel": 2}


class TestScoreFailures:
    def test_numeric_coverage_below_two_per_channel(self):
        ev = []
        for i in range(3):
            unav = _record(f"hold-p-{i}", "holdout", channel="parallel",
                           jobs=4)
            unav["initial_estimate_s"] = None
            unav["checkpoints_internal"] = {}
            ev.append(unav)
        for i in range(3):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("numeric initial estimates for parallel: 0 < 2" in f
                   for f in result["failures"])

    def test_single_checkpoint_overrun_fails_without_mean_masking(self):
        """5/6 run 全绿，第 6 个只有 p75 单点超差 → failed（单点不达标即
        不通过；不被其余 run 的均值掩盖）。"""
        ev = [_record(f"hold-{i}", "holdout") for i in range(5)]
        bad_cps = {"n12": 60.0, "p50": 60.0, "p75": 90.0}  # p75: 50% 超差
        ev.append(_record("hold-5", "holdout", wall=60.0, initial=58.0,
                          cps=bad_cps))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("checkpoint p75" in f for f in result["failures"])
        assert not any("checkpoint n12" in f for f in result["failures"])

    def test_missing_checkpoint_fails(self):
        ev = [_record(f"hold-{i}", "holdout") for i in range(5)]
        ev.append(_record("hold-5", "holdout", wall=60.0, initial=58.0,
                          cps={"n12": 58.0, "p50": 59.0, "p75": None}))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("checkpoint p75 missing" in f
                   for f in result["failures"])

    def test_single_natural_load_window_reported_unmet(self):
        ev = [_record(f"hold-{i}", "holdout", load=0.5) for i in range(6)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("natural load windows 1" in f for f in result["failures"])


class TestRunLevelTimeline:
    def test_parallel_shards_aggregate_completed_and_estimate(self):
        """分片历史外推：run 级 completed = Σ分片；learning 分片用其窗口
        实测速率外推剩余。"""
        shard = lambda w, e, c, r: {
            "elapsed_s": e, "completed": c, "total": 5,
            "remaining_s": r, "rate_sites_per_s": round(1.0 / 2.0, 3),
            "worker": w}
        record = {
            "executed": 16, "wall_external_s": 60.0,
            "progress_samples": [
                {"observed_wall_s": 10.0, "eta": shard("w0", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w1", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w2", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w3", 10, 1, 8)},
                {"observed_wall_s": 30.0, "eta": shard("w0", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w1", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w2", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w3", 30, 2, 6)},
                {"observed_wall_s": 45.0, "eta": shard("w0", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w1", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w2", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w3", 45, 4, 2)},
            ],
        }
        tl = run_level_timeline(record)
        assert [p["completed"] for p in tl] == [4, 8, 16]
        # §SPEC-024：全局完成曲线最小二乘外推（近半窗口，截距吸收斜坡）。
        # 早期 tick 曲线点 <3 → 无拟合（None，如实）；末 tick 拟合在场。
        assert tl[0]["total_estimate_s"] is None
        assert tl[2]["total_estimate_s"] is not None
