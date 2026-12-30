"""SEE-1754 §SPEC-020～022：在线动态 ETA 的行为 / tick / 低开销契约。

- learning（<12 有效样本）不冒充收敛；满 12 用有界窗口（≤32）估算剩余。
- 每完成位点立即重算，人读 ETA 合并进当次进度行（不另刷行）。
- O(1) 滚动、内存有界；1000 次合成更新 <1s；零线程/零轮询。
- 动态字段不触碰 plan_id（derived 分区）与 replay 指纹。
"""


from __future__ import annotations

import concurrent.futures
import time
from collections import deque

import pytest

from godot_qa_toolkit.mutation.eta_online import LEARNING_SAMPLES, \
    OnlineEta, WINDOW
from godot_qa_toolkit.mutation import progress as progress_mod
from godot_qa_toolkit.mutation import reporting


class _IdentityPool:
    """pool_factory 替身（SEE-1809 按新契约更新）：perf 限流派发经
    `pool.submit` + future（`_perf_run.limited_dispatch`）——提交线程
    内联执行并回已完成 future，不建进程。"""

    def __init__(self, max_workers=1):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, item, *args, **kwargs):
        future: concurrent.futures.Future = concurrent.futures.Future()
        try:
            future.set_result(fn(item, *args, **kwargs))
        except BaseException as e:  # noqa: BLE001 — 异步语义：经 future 透传
            future.set_exception(e)
        return future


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
        """前段慢后段快：窗口（≤32）反映**近期**吞吐——先 32 慢腿（30s）
        再 20 快腿（3s）后，窗口含 20 慢 + 12 快，可信步频取最近间隔
        （3s），剩余 12 位点 ≈ 36s 收紧；不得取窗口最旧间隔（≈360s）
        或全程均值（≈245s）。"""
        eta = OnlineEta(total=64, jobs=1, channel="serial",
                        started_monotonic=0.0)
        now = 0.0
        for i in range(32):          # 慢段：30s/位点
            now += 30.0
            eta.record(now=now)
        for i in range(20):          # 快段：3s/位点
            now += 3.0
            snap = eta.record(now=now)
        assert snap["status"] == "estimated"
        # 剩余 12 位点 × 近期步频 3s = 36s（可信步频 = 最近间隔均值）
        assert snap["remaining_s"] == pytest.approx(36.0, abs=0.5), snap
        assert snap["remaining_s"] < 32 * 30
        lo, hi = snap["range_s"]
        assert lo <= hi and hi > lo  # 慢快混合窗 → 区间非退化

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
        """plan_id 只 hash derived 分区——eta_dynamic/进度 eta 属运行期
        观测面，不得进 derived 分区。行为证明走真实构造器 `_plan_meta`：
        同一静态计划在 runtime 组带上 eta 动态键后 plan_id 逐字节不变；
        正对照（derived 的 budget 变化）证明 plan_id 并非对一切输入恒等
        （否则断言恒真无判别力）。"""
        derived = {"selection_mode": "full", "scoped": True, "budget": 50,
                   "jobs": 4}
        observed = {"executed_estimate": 27}
        out_base = reporting._plan_meta(
            {"derived": dict(derived), "observed": dict(observed),
             "runtime": {}}, {})
        out_eta = reporting._plan_meta(
            {"derived": dict(derived), "observed": dict(observed),
             "runtime": {"eta_dynamic": {"checkpoints": {}, "final": {},
                                         "history": []},
                         "eta_actual": {"wall_s": 1.0},
                         # 已知 runtime 分区键一并验证（plan_id 对整个
                         # runtime/observed 面不敏感）
                         "freshness": "stale", "slot_mode": "farm"}}, {})
        assert out_base["plan_id"] == out_eta["plan_id"], (
            "eta 动态键不得改变 plan_id")
        out_other = reporting._plan_meta(
            {"derived": dict(derived, budget=51), "observed": dict(observed),
             "runtime": {}}, {})
        assert out_base["plan_id"] != out_other["plan_id"], (
            "正对照：derived 键变化必须改变 plan_id")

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
        checkpoints = {"n12": 12, "p50": 8, "p75": 12}  # pin: implementation-behavior: checkpoints 爬坡拟合检查点 n12 样本数 12 p50 为 8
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
        """斜坡期（窗口内点少且仅斜坡段）→ 拟合按当前实测斜率外推，数值
        精确钉死（斜率 0.4 位点/s、总估计 8 + 13/0.4 = 40.5s）——不虚构
        稳态加速，也不给「仅 >0」级别的弱断言。"""
        from godot_qa_toolkit.mutation.eta_online import fit_total_estimate
        pts = [(3.0, 1), (5.5, 2), (8.0, 3)]
        fit = fit_total_estimate(pts, 16)
        assert fit is not None
        assert fit["slope_sites_per_s"] == pytest.approx(0.4, abs=0.01)
        assert fit["total_estimate_s"] == pytest.approx(40.5, abs=0.3)
        lo, hi = fit["range_s"]
        assert lo <= fit["total_estimate_s"] <= hi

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

    def test_orchestrated_chunks_carry_run_started_monotonic(self,
                                                             monkeypatch):
        """编排路径（_impl_parallel_envelope）同样注入 run 级起点——行为
        证明：chunk 在进入 worker 前已带注入的 run_t0（非 envelope 自身
        impl 起点），签名契约同时钉住。"""
        import inspect
        from godot_qa_toolkit.mutation import executor
        assert "run_t0" in inspect.signature(
            executor._impl_parallel_envelope).parameters
        fake_chunk = {"file": "x.gd", "ids": [1, 2], "path": "/p/x.gd",
                      "progress": {}}
        monkeypatch.setattr(
            executor, "_build_chunks",
            lambda *a, **k: ([fake_chunk], [], None))

        def fake_worker(chunk):
            return {"ok": True, "summary": {"file": "x.gd", "mutants": 0,
                                            "jobs": 1, "killed": 0,
                                            "survived": 0, "timeout": 0,
                                            "run_errors": 0, "suspect": 0,
                                            "invalid_mutants": 0,
                                            "kill_rate": 0.0,
                                            "scoped": True,
                                            "total_sites": 2,
                                            "uncovered": 0,
                                            "executed": 0},
                    "failures": []}

        monkeypatch.setattr(executor, "_chunk_worker", fake_worker)
        executor._impl_parallel_envelope(
            ["/p/x.gd"], "/p", budget=1, timeout_s=60, tests_glob=None,
            jobs=1, binary_kind=None, mutation_warning=None,
            timeout_factor=2.0, mutate_all=False, reuse_coverage=False,
            identity=None, worker_channel=None, clock=None, knob_state=None,
            selection_meta=None, select_mode="full", prewarm_info=None,
            pool_factory=lambda max_workers: _IdentityPool(),
            run_t0=1234.5, command_started_monotonic=None)
        assert fake_chunk["progress"]["run_started_monotonic"] == 1234.5

    def test_shard_eta_started_uses_injected_run_start(self, tmp_path):
        """分片 OnlineEta 以注入的 run 起点为 elapsed 基准（非分片自身
        起点斜坡）——走生产接线（make_reporter 的分片 progress ctx，与
        卡尺并行下发同形）。行为断言：注入「7 秒前」的 run 起点，
        elapsed_s 必须 ≈ 7.0（不是仅 >0——从 0 起的本地基线变异在小
        elapsed 下同样满足 >0）。"""
        import time as _t
        rep = progress_mod.make_reporter(
            str(tmp_path), str(tmp_path / "x.gd"),
            progress={"channel": "parallel", "jobs": 4, "slice_total": 20,
                      "run_started_monotonic": _t.monotonic() - 7.0},
            jobs=4)
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        rep.record(m, {"verdict": "killed"}, 0.5)
        eta = rep.payload()["eta"]
        assert eta["elapsed_s"] == pytest.approx(7.0, abs=2.0), eta

    def test_shard_eta_prefers_command_started_base(self, tmp_path):
        """§SPEC-029：分片动态 ETA 基点提前到命令入口（command_started_
        monotonic 优先于 run_started_monotonic）——动态 ETA 纳入已发生的
        CLI 相位，与初始估算统一 command_wall 参照。两段各钉一条真实
        接线：ProgressReporter 直构（eta_ctx 链）+ make_reporter（生产
        分片 progress ctx 链，卡尺并行下发同形）。"""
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
        # 生产接线段：make_reporter 的 ctx 优先级链（run 起点在场时
        # command 入口仍胜出）
        now0 = _t.monotonic()
        rep2 = progress_mod.make_reporter(
            str(tmp_path), str(tmp_path / "y.gd"),
            progress={"channel": "parallel", "jobs": 4, "slice_total": 20,
                      "run_started_monotonic": now0 - 500.0,
                      "command_started_monotonic": now0 - 100.0},
            jobs=4)
        rep2.record(m, {"verdict": "killed"}, 0.5)
        eta2 = rep2.payload()["eta"]
        assert eta2["elapsed_s"] == pytest.approx(
            _t.monotonic() - (now0 - 100.0), abs=2.0), eta2

    def test_envelope_chunks_carry_command_started(self, monkeypatch):
        """编排路径把命令入口起点随 chunk ctx 下发（§SPEC-029 统一参照）
        ——行为证明：仅当 command_started_monotonic 提供时 chunk ctx 带
        该键，且值逐字透传（不落到 run 起点）。"""
        from godot_qa_toolkit.mutation import executor
        fake_chunk = {"file": "x.gd", "ids": [1, 2], "path": "/p/x.gd",
                      "progress": {}}
        monkeypatch.setattr(
            executor, "_build_chunks",
            lambda *a, **k: ([fake_chunk], [], None))

        def fake_worker(chunk):
            return {"ok": True, "summary": {"file": "x.gd", "mutants": 0,
                                            "jobs": 1, "killed": 0,
                                            "survived": 0, "timeout": 0,
                                            "run_errors": 0, "suspect": 0,
                                            "invalid_mutants": 0,
                                            "kill_rate": 0.0,
                                            "scoped": True,
                                            "total_sites": 2,
                                            "uncovered": 0,
                                            "executed": 0},
                    "failures": []}

        monkeypatch.setattr(executor, "_chunk_worker", fake_worker)
        executor._impl_parallel_envelope(
            ["/p/x.gd"], "/p", budget=1, timeout_s=60, tests_glob=None,
            jobs=1, binary_kind=None, mutation_warning=None,
            timeout_factor=2.0, mutate_all=False, reuse_coverage=False,
            identity=None, worker_channel=None, clock=None, knob_state=None,
            selection_meta=None, select_mode="full", prewarm_info=None,
            pool_factory=lambda max_workers: _IdentityPool(),
            run_t0=None, command_started_monotonic=1100.0)
        assert fake_chunk["progress"]["command_started_monotonic"] == 1100.0
        assert fake_chunk["progress"]["run_started_monotonic"] is not None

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
