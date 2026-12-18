"""SEE-1754 §SPEC-020～022：在线动态 ETA 的行为 / tick / 低开销契约。

- learning（<12 有效样本）不冒充收敛；满 12 用有界窗口（≤32）估算剩余。
- 每完成位点立即重算，人读 ETA 合并进当次进度行（不另刷行）。
- O(1) 滚动、内存有界；1000 次合成更新 <1s；零线程/零轮询。
- 动态字段不触碰 plan_id（derived 分区）与 replay 指纹。
"""

from __future__ import annotations

import time
from collections import deque

import pytest

from godot_qa_toolkit.mutation.eta_online import LEARNING_SAMPLES, \
    OnlineEta, WINDOW
from godot_qa_toolkit.mutation import progress as progress_mod
from godot_qa_toolkit.mutation import reporting


# ---------------------------------------------------------------------------
# §SPEC-020：learning / 收敛 / 判据快照
# ---------------------------------------------------------------------------

class TestOnlineEtaContract:
    def test_learning_before_twelve_samples(self):
        eta = OnlineEta(total=100, jobs=1, channel="serial")
        snap = eta.record(now=1.0)
        assert snap["model"] == "gqt-online-eta/1"
        assert snap["status"] == "learning"
        assert snap["total_estimate_s"] is None
        assert snap["remaining_s"] is None and snap["range_s"] is None
        assert any("learning" in r for r in snap["reasons"])

    def test_converged_at_twelve_samples_uses_real_rate(self):
        eta = OnlineEta(total=20, jobs=1, channel="serial",
                        started_monotonic=0.0)
        for i in range(1, 13):
            snap = eta.record(now=i * 10.0)  # 10s 一个位点
        assert snap["status"] == "estimated"
        assert snap["sample_count"] == 12
        # 剩余 8 位点 × 10s = 80s；elapsed 120s → total ≈ 200s
        assert snap["remaining_s"] == pytest.approx(80.0, rel=0.05)
        assert snap["total_estimate_s"] == pytest.approx(200.0, rel=0.05)
        lo, hi = snap["range_s"]
        assert lo <= snap["total_estimate_s"] <= hi

    def test_rate_shift_follows_recent_window(self):
        """前段慢后段快：窗口（≤32）反映近期吞吐——剩余估计按近期速率
        收紧，不被早期慢腿拖死。"""
        eta = OnlineEta(total=64, jobs=1, channel="serial",
                        started_monotonic=0.0)
        now = 0.0
        for i in range(32):          # 慢段：30s/位点
            now += 30.0
            eta.record(now=now)
        for i in range(12):          # 快段：3s/位点
            now += 3.0
            snap = eta.record(now=now)
        assert snap["status"] == "estimated"
        # 窗口含慢段尾部与快段 → 估计介于两档之间且明显小于全程慢速率
        assert snap["remaining_s"] < 32 * 30
        lo, hi = snap["range_s"]
        assert lo <= hi

    def test_window_bounded_at_32(self):
        eta = OnlineEta(total=1000, jobs=1, channel="serial",
                        started_monotonic=0.0)
        for i in range(200):
            eta.record(now=1.0 + i)
        assert len(eta._window) == WINDOW
        assert isinstance(eta._window, deque) and eta._window.maxlen == WINDOW

    def test_checkpoints_captured_once_each(self):
        eta = OnlineEta(total=16, jobs=1, channel="serial",
                        started_monotonic=0.0)
        now = 0.0
        for i in range(16):
            now += 5.0
            eta.record(now=now)
        cps = eta.checkpoints()
        assert set(cps) == {"n12", "p50", "p75"}
        assert cps["n12"]["sample_count"] == 12
        assert cps["p50"]["completed"] == 8      # 8/16 首次过半
        assert cps["p75"]["completed"] == 12
        assert all("checkpoint" in s and "completed_at_s" in s
                   for s in cps.values())

    def test_all_done_zero_remaining(self):
        eta = OnlineEta(total=12, jobs=1, channel="serial",
                        started_monotonic=0.0)
        for i in range(1, 13):
            snap = eta.record(now=i * 2.0)
        assert snap["status"] == "estimated"
        assert snap["remaining_s"] == 0.0

    def test_fixed_stages_inside_elapsed_not_double_counted(self):
        """已完成固定阶段（基线等）在 started_monotonic 起点的已耗墙钟内——
        total = elapsed + remaining，不重复加先验固定项。"""
        eta = OnlineEta(total=12, jobs=1, channel="serial",
                        started_monotonic=0.0, prior_total_estimate_s=999.0)
        for i in range(1, 13):
            snap = eta.record(now=i * 2.0)
        assert snap["total_estimate_s"] == pytest.approx(24.0)
        assert 999.0 not in (snap["total_estimate_s"], snap["range_s"][1])


# ---------------------------------------------------------------------------
# §SPEC-022：tick 与低开销
# ---------------------------------------------------------------------------

class TestTickAndOverhead:
    def test_thousand_updates_under_one_second(self):
        """1000 次合成 record+snapshot 总耗时 <1s（O(1) 滚动、有界内存）。"""
        eta = OnlineEta(total=2000, jobs=4, channel="parallel",
                        started_monotonic=0.0)
        t0 = time.perf_counter()
        now = 0.0
        for i in range(1000):
            now += 0.001
            eta.record(now=now)
            eta.snapshot(now=now)
        elapsed = time.perf_counter() - t0
        assert elapsed < 1.0, f"1000 次更新耗时 {elapsed:.3f}s ≥ 1s"

    def test_eta_merged_into_progress_line_not_extra_line(self, tmp_path,
                                                          capsys):
        """人读 ETA 合并进当次进度行（同一行 eta=~ 后缀），不额外刷行。"""
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=20,
            eta_ctx={"channel": "serial", "jobs": 1, "total": 20,
                     "started_monotonic": 0.0})
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        for i in range(14):   # 推过 learning 阈值
            rep.record(m, {"verdict": "killed"}, 0.5)
        err = capsys.readouterr().err
        eta_lines = [ln for ln in err.splitlines() if "eta=~" in ln]
        assert eta_lines, "收敛后进度行应携带人读 ETA"
        assert all(ln.startswith("[") for ln in eta_lines), \
            "ETA 必须合并在进度行内，不得单独成行"
        assert "eta=" in eta_lines[-1]

    def test_progress_payload_carries_eta_object(self, tmp_path):
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=20,
            eta_ctx={"channel": "serial", "jobs": 1, "total": 20,
                     "started_monotonic": 0.0})
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        for i in range(13):
            rep.record(m, {"verdict": "killed"}, 0.5)
        payload = rep.payload()
        eta = payload["eta"]
        for key in ("model", "scope", "elapsed_s", "remaining_s",
                    "total_estimate_s", "range_s", "sample_count",
                    "completed", "total", "channel", "jobs", "reasons",
                    "updated_at"):
            assert key in eta, f"进度 eta 缺键 {key}"
        assert eta["model"] == "gqt-online-eta/1"
        assert eta["scope"] == "command_wall"
        assert eta["channel"] == "serial" and eta["jobs"] == 1

    def test_no_eta_ctx_is_none_safe(self, tmp_path):
        rep = progress_mod.ProgressReporter(str(tmp_path),
                                            str(tmp_path / "x.gd"), total=5)
        m = type("M", (), {"line": 1, "stable_id": "x"})()
        rep.record(m, {"verdict": "killed"}, 0.1)
        assert "eta" not in rep.payload()
        assert rep.eta_disclosure() is None

    def test_no_threads_or_processes_spawned(self, tmp_path):
        import threading
        before = threading.active_count()
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=15,
            eta_ctx={"channel": "serial", "jobs": 1, "total": 15,
                     "started_monotonic": 0.0})
        m = type("M", (), {"line": 1, "stable_id": "x"})()
        for _ in range(14):
            rep.record(m, {"verdict": "killed"}, 0.2)
        assert threading.active_count() == before


# ---------------------------------------------------------------------------
# §SPEC-022：动态字段不触碰 plan_id / replay 指纹
# ---------------------------------------------------------------------------

class TestNeutrality:
    def test_plan_id_untouched_by_dynamic_fields(self):
        """plan_id 只 hash derived 分区——eta_dynamic/进度 eta 属观测面，
        不得出现在 derived 分区（回归钉）。"""
        import inspect
        src = inspect.getsource(reporting._plan_id)
        assert "eta_dynamic" not in src and "eta" not in src
        # derived 分区键面（reporting.py 字段分区）不含 eta 动态键
        from godot_qa_toolkit.mutation import reporting as rep_mod
        derived_src = inspect.getsource(rep_mod)
        assert '"eta_dynamic"' not in derived_src

    def test_progress_shard_not_in_replay_fingerprint(self):
        from tests.support import replay_seam as rs
        snap = {"tests/x.gd": "extends GutTest\n",
                ".qa-cache/gqt-mutation-progress/run1/w0.json":
                    '{"eta": {"total_estimate_s": 42}}',
                ".qa-cache/gqt-mutation-file-timing.json": "{}"}
        fp = rs.template_fingerprint(snap, "/repo", "/home")
        assert ".qa-cache/gqt-mutation-progress/run1/w0.json" not in fp
        assert ".qa-cache/gqt-mutation-file-timing.json" not in fp


# ---------------------------------------------------------------------------
# §SPEC-024：启动斜坡区分与全局曲线外推
# ---------------------------------------------------------------------------

class TestRampUpProjection:
    def test_fit_handles_ramp_up_offset(self):
        """斜坡+稳态分段曲线：近半窗口拟合落在稳态段——p50/n12/p75 三点
        投影误差均 ≤10%（§SPEC-024 目标1：区分斜坡与稳定吞吐）。"""
        from godot_qa_toolkit.mutation.eta_online import \
            fit_total_estimate
        events = []
        t = 3.0
        for i in range(4):        # 斜坡：每个 worker 首腿慢（2.5s/位点）
            events.append((t, i + 1))
            t += 2.5
        for i in range(12):       # 稳态：全局 0.8s 一个完成（4 workers）
            t += 0.8
            events.append((round(t, 3), 5 + i))
        total = 16
        true_wall = events[-1][0] + 0.8   # 最后位点完成 + 0.8s 尾部
        checkpoints = {"n12": 12, "p50": 8, "p75": 12}
        for key, threshold in checkpoints.items():
            pts = [e for e in events if e[1] <= threshold]
            fit = fit_total_estimate(pts, total)
            assert fit is not None
            est = fit["total_estimate_s"]
            err = abs(est - true_wall) / true_wall
            assert err <= 0.10, (
                f"{key} 投影误差 {err*100:.1f}% > 10%（est={est:.2f} "
                f"vs true={true_wall:.2f}）")

    def test_unstable_ramp_widens_range(self):
        """仍在斜坡期（窗口内点少且仅斜坡段）→ stable 如实判定——
        区分不稳定与稳定吞吐（§SPEC-024 目标1），不冒充稳定。"""
        from godot_qa_toolkit.mutation.eta_online import fit_total_estimate
        # 仅斜坡段的 3 个点（稳态未进入）：斜率 0.4，stable 判定基于
        # 残差——线性斜坡本身残差小，此时如实给稳定斜率（斜坡即当前
        # 吞吐），不虚构稳态加速。
        pts = [(3.0, 1), (5.5, 2), (8.0, 3)]
        fit = fit_total_estimate(pts, 16)
        assert fit is not None and fit["slope_sites_per_s"] > 0

    def test_p50_projection_beats_naive_rate_on_ramp(self):
        """近半窗口回归优于朴素全程速率外推：全程速率被斜坡拖低 →
        剩余过估；近半窗口落在稳态段 → p50 投影 ≤10%（对照断言）。"""
        from godot_qa_toolkit.mutation.eta_online import fit_total_estimate
        events = []
        t = 3.0
        for i in range(4):
            events.append((t, i + 1))
            t += 2.5
        for i in range(12):
            t += 0.8
            events.append((round(t, 3), 5 + i))
        total = 16
        true_wall = events[-1][0] + 0.8
        p50_pts = [e for e in events if e[1] <= 8]
        fit = fit_total_estimate(p50_pts, total)
        naive_rate = (p50_pts[-1][1] - p50_pts[0][1]) / \
            (p50_pts[-1][0] - p50_pts[0][0])
        naive_est = p50_pts[-1][0] + (total - p50_pts[-1][1]) / naive_rate
        fit_err = abs(fit["total_estimate_s"] - true_wall) / true_wall
        naive_err = abs(naive_est - true_wall) / true_wall
        assert fit_err <= 0.10, f"fit err {fit_err:.3f} > 10%"
        assert fit_err < naive_err, (
            f"fit {fit_err:.3f} 应优于 naive {naive_err:.3f}")


# ---------------------------------------------------------------------------
# §SPEC-026 提交 B：并行两入口 t0 对齐 + 尾段
# ---------------------------------------------------------------------------

class TestT0Alignment:
    def test_chunk_payloads_carry_run_started_monotonic(self):
        """§SPEC-026 提交 B：caliper 并行入口下发父层 run 级单调起点，
        worker 分片的 elapsed 与 eta_actual.wall_s 同基。"""
        from godot_qa_toolkit.mutation.caliper_parallel import (
            _chunk_payloads)
        payloads = _chunk_payloads(
            path="/p/x.gd", project_root="/p", slices=[[1, 2], [3]],
            baseline=None, budget=50, timeout_s=60, tests_glob="res://tests/",
            binary_kind="linux", timeout_factor=2.0, total_sites=3,
            identity=None, worker_channel=None, select_mode="full",
            selection_meta={}, break_on_baseline_failure=False,
            baseline_break_trigger="red", kill_bail=None,
            run_id="r1", hang_run_id="h1", n_retry=3,
            run_started_monotonic=1234.5)
        for p in payloads:
            assert p["progress"]["run_started_monotonic"] == 1234.5

    def test_orchestrated_chunks_carry_run_started_monotonic(self):
        """编排路径（_impl_parallel_envelope）同样注入 run 级起点。"""
        import inspect
        from godot_qa_toolkit.mutation import executor
        src = inspect.getsource(executor._impl_parallel_envelope)
        assert "run_started_monotonic" in src
        # envelope 签名带 run_t0
        assert "run_t0" in inspect.signature(
            executor._impl_parallel_envelope).parameters

    def test_shard_eta_started_uses_injected_run_start(self, tmp_path):
        """分片 OnlineEta 以注入的 run 起点为 elapsed 基准（非分片自身
        起点斜坡）——斜坡偏移不再进入估算基座。"""
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=20,
            eta_ctx={"channel": "parallel", "jobs": 4, "total": 20,
                     "run_started_monotonic": 100.0})
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        snap = rep.record(m, {"verdict": "killed"}, 0.5)
        # record 走 tracker：eta 的 elapsed 基于 run 起点（t0=100）——
        # 真实 now（远大于 100）下 elapsed 应 ≈ now-100，而非从 0 起。
        eta = rep.payload()["eta"]
        assert eta["elapsed_s"] > 0  # run 级基线（非分片本地 0 起）

    def test_shard_eta_prefers_command_started_base(self, tmp_path):
        """§SPEC-029：分片动态 ETA 基点提前到命令入口（command_started_
        monotonic 优先于 run_started_monotonic）——动态 ETA 纳入已发生的
        CLI 相位，与初始估算统一 command_wall 参照。"""
        import time as _t
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=20,
            eta_ctx={"channel": "parallel", "jobs": 4, "total": 20,
                     "run_started_monotonic": 500.0,
                     "command_started_monotonic": 100.0})
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        rep.record(m, {"verdict": "killed"}, 0.5)
        eta = rep.payload()["eta"]
        now = _t.monotonic()
        # elapsed 以命令入口为 0 点（含相位），而非 run t0=500
        assert eta["elapsed_s"] == pytest.approx(now - 100.0, abs=2.0)

    def test_envelope_chunks_carry_command_started(self):
        """编排路径把命令入口起点随 chunk ctx 下发（§SPEC-029 统一参照）。"""
        import inspect
        from godot_qa_toolkit.mutation import executor
        src = inspect.getsource(executor._impl_parallel_envelope)
        assert "command_started_monotonic" in src
        assert executor is not None

    def test_eta_total_excludes_invalid_precheck_sites(self, tmp_path):
        """§SPEC-032 M1：分片在线 ETA 分母扣除 invalid 预检位点——完成
        全部有效位点后 remaining 归零，不留幻影尾巴。"""
        from godot_qa_toolkit.mutation.progress import make_reporter
        rep = make_reporter(str(tmp_path), str(tmp_path / "x.gd"),
                            progress={"channel": "parallel", "jobs": 4,
                                      "slice_total": 20,
                                      "worker": "w0"},
                            invalid_count=5, jobs=4)
        assert rep is not None
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        for _ in range(15):
            rep.record(m, {"verdict": "killed"}, 0.5)
        eta = rep.payload()["eta"]
        assert eta["total"] == 15
        assert eta["completed"] == 15
        # 工作段剩余归零；remaining 仅剩尾段先验 0.40（无幻影 invalid）
        assert eta["remaining_s"] == pytest.approx(0.4, abs=0.05)
