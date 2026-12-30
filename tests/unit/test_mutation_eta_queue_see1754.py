"""SEE-1754 §SPEC-026（M 方案）：稳态队列感知、读侧折叠 F 与读侧出口。

- 精确时间线 fixture（Archi 探针 P1/P2/P3/P4/warmup 真实 run 逐完成点，
  已按 run 起点 t0 对齐）上重建的 run 级 checkpoint 与设计 M 列一致，
  且每 run 三个 checkpoint 的符号误差幅度 ≤3 个百分点。
- 读侧折叠 F 只吃分片 ``eta`` 的既有键（键集 spy 断言），零新增 I/O、
  零线程；稳态下与父层重建同式同值。
- run 级样本数口径：Σcompleted < 12 → learning，不冒充收敛。
- 逐完成事件状态更新 O(1)、与 jobs 无关；run 级折叠每次取值 O(J)。
- ``read_progress`` 返回值新增 ``eta`` 键（同 eta 键集），其余不变；
  plan_id 与 replay 指纹不受影响（钉在既有 TestNeutrality，这里补
  read 侧键集面）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json
import threading
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import progress as progress_mod
from godot_qa_toolkit.mutation.eta_online import (
    CANARY_UPPER_FACTOR,
    SLOW_LEG_FACTOR,
    _credible_step_time,
    fit_total_estimate,
    fold_run_eta,
    queue_aware_remaining,
    run_level_checkpoints_from_histories,
)

FIXTURE = Path(__file__).parent / "fixtures" / "eta_timelines_see1754.json"

# 设计 §3 表：M 候选二在真实精确时间线上的重放（%，四舍五入到 0.1）。
DESIGN_M_ERRORS = {
    "P1": {"n12": 0.3, "p50": 0.3, "p75": 0.4},
    "P2": {"n12": -2.1, "p50": -2.1, "p75": -2.1},
    "P3": {"n12": 1.8, "p50": 1.8, "p75": 1.8},
    "P4": {"n12": -0.4, "p50": -0.7, "p75": -0.4},
    "warmup": {"n12": 1.5, "p50": 1.8, "p75": 1.9},
}


def _load_fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _candidates(run: dict) -> list:
    shards: dict = {}
    for e in run["events"]:
        shards.setdefault(e["worker"], []).append(e)
    return [{"worker": w, "history": evs, "final": {"jobs": run["jobs"]}}
            for w, evs in sorted(shards.items())]


# ---------------------------------------------------------------------------
# 精确时间线 fixture：父层重建与设计 M 列一致
# ---------------------------------------------------------------------------

class TestPreciseTimelineFixture:
    @pytest.mark.parametrize("run_name", sorted(DESIGN_M_ERRORS))
    def test_checkpoints_match_design_m_column(self, run_name):
        run = _load_fixture()["runs"][run_name]
        cps = run_level_checkpoints_from_histories(
            _candidates(run), tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        wall = run["wall_s"]
        errs = {}
        for key in ("n12", "p50", "p75"):
            assert key in cps, f"{run_name}/{key} 未捕获 checkpoint"
            est = cps[key]["total_estimate_s"]
            errs[key] = (est - wall) / wall * 100
            assert abs(errs[key] - DESIGN_M_ERRORS[run_name][key]) <= 0.2, (
                f"{run_name}/{key} 误差 {errs[key]:+.2f}% 偏离设计 M 列 "
                f"{DESIGN_M_ERRORS[run_name][key]:+.1f}% > 0.2pp")
        # 触发交账口径：每 run 三个 checkpoint 符号误差幅度 ≤3 个百分点。
        assert max(errs.values()) - min(errs.values()) <= 3.0

    @pytest.mark.parametrize("run_name", sorted(DESIGN_M_ERRORS))
    def test_checkpoints_steady_queue_aware_with_tail_disclosed(
            self, run_name):
        run = _load_fixture()["runs"][run_name]
        cps = run_level_checkpoints_from_histories(
            _candidates(run), tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        for key in ("n12", "p50", "p75"):
            reasons = cps[key]["reasons"]
            assert reasons[0] == "steady: queue-aware"
            assert "tail=0.4s source=default_priors" in reasons
            assert cps[key]["range_s"][0] <= cps[key]["total_estimate_s"] \
                <= cps[key]["range_s"][1]


# ---------------------------------------------------------------------------
# 步频与队列感知纯函数（设计 §4.3 / 修正页 A、C、D）
# ---------------------------------------------------------------------------

class TestCredibleStepTime:
    def test_canary_interval_excluded_from_mean(self):
        # 最近 4 个间隔里 1 条 canary（8.0s），其余 ~0.56s：步频取保留的
        # 最近 2 个均值，不被 canary 拖走。
        iv = [0.56, 0.55, 8.0, 0.57, 0.56]
        step = _credible_step_time(iv, pooled=None)
        assert step == pytest.approx((0.57 + 0.56) / 2, abs=1e-6)

    def test_single_slow_interval_uses_pooled(self):
        step = _credible_step_time([8.0], pooled=0.56)
        assert step == pytest.approx(0.56)
        # 单间隔不偏慢 → 保持自身。
        assert _credible_step_time([0.60], pooled=0.56) \
            == pytest.approx(0.60)

    def test_no_intervals_no_credible_value(self):
        assert _credible_step_time([], pooled=0.56) is None


class TestQueueAwareRemaining:
    def _state(self, worker, total, completed, times):
        return {"worker": worker, "total": total, "completed": completed,
                "last_t": times[-1], "first_t": times[0],
                "intervals": [b - a for a, b in zip(times, times[1:])]}

    def test_drain_is_max_over_active_workers(self):
        states = [
            self._state("w0", 5, 5, [2.0, 2.6, 3.2, 3.8, 4.4]),   # 完成
            self._state("w1", 5, 3, [2.1, 2.7, 3.3]),             # 剩 2
            self._state("w2", 5, 4, [2.2, 2.8, 3.4, 4.0]),        # 剩 1
        ]
        q = queue_aware_remaining(states, now_elapsed=4.4, tail_s=0.40)
        assert q is not None and q["steady"]
        # w1：步频 0.6、在飞 (4.4-3.3)=1.1 → max(0,0.6-1.1)+1×0.6=0.6；
        # w2：max(0, 0.6-1.0)+0=0；最大 = 0.6。
        assert q["remaining_work_s"] == pytest.approx(0.6, abs=0.02)
        assert q["tail_s"] == 0.40

    def test_unsettled_worker_falls_back_and_marks_not_steady(self):
        states = [
            self._state("w0", 5, 3, [2.0, 2.6, 3.2]),
            self._state("w1", 5, 1, [4.0]),   # 单条偏慢 → 判 canary，无池化
        ]
        q = queue_aware_remaining(states, now_elapsed=4.0, tail_s=0.40)
        assert q is not None and not q["steady"]
        assert "w1" in q["ramp_shards"]

    def test_worker_without_first_completion_is_unsettled_with_drain(self):
        # 尚无首完成点的 worker：非稳态，排空 = max(0, 最晚已观察首完成
        # 时刻 − now) + (剩余−1)×池化步频（设计 §4.3）。
        states = [
            self._state("w0", 5, 3, [2.0, 2.6, 3.2]),
            {"worker": "w1", "total": 5, "completed": 0, "last_t": None,
             "first_t": None, "intervals": []},
        ]
        q = queue_aware_remaining(states, now_elapsed=3.2, tail_s=0.40)
        assert q is not None and not q["steady"]
        assert "w1" in q["ramp_shards"]
        # w1 排空 = max(0, 2.0 − 3.2) + 4×0.6 = 2.4（最大）
        assert q["remaining_work_s"] == pytest.approx(2.4, abs=0.03)

    def test_all_workers_without_completions_yield_none(self):
        states = [{"worker": "w0", "total": 5, "completed": 0,
                   "last_t": None, "first_t": None, "intervals": []}]
        assert queue_aware_remaining(states, now_elapsed=1.0,
                                     tail_s=0.40) is None

    def test_pooled_falls_back_to_any_interval_median(self):
        # 只有 w0 有间隔（≥2），w1 单条偏慢 → w1 用 w0 的池化步频。
        states = [
            self._state("w0", 5, 4, [2.0, 2.6, 3.2, 3.8]),
            self._state("w1", 5, 2, [2.1, 4.4]),  # 间隔 2.3 > 1.8×0.6
        ]
        q = queue_aware_remaining(states, now_elapsed=4.4, tail_s=0.40)
        assert q is not None
        assert q["step_pooled"] == pytest.approx(0.6, abs=0.02)
        assert q["steady"]  # w1 拿到池化步频 → 可信
        # w1 排空 = max(0, 0.6 - 0) + (3-1)×0.6 = 1.8；w0 已完成不参与
        assert q["remaining_work_s"] == pytest.approx(1.8, abs=0.03)


# ---------------------------------------------------------------------------
# 非稳态回退（M 的保守较大者）与 learning 不冒充收敛
# ---------------------------------------------------------------------------

class TestNonSteadyFallback:
    def test_non_steady_takes_max_of_queue_and_fit(self):
        # 3 个稳态 worker + 1 个只有首个完成点的 worker（无间隔 → 缺可信
        # 步频，队列非稳态）→ 父层取 max(queue, fit)，reasons 披露分支。
        events = []
        for i in range(3):            # w0..w2 各完成 6 个（0.5s 步频）
            for c in range(1, 7):
                t_i = 0.3 + i * 0.1 + (c - 1) * 0.5
                events.append((round(t_i, 3), f"w{i}", c, 8))
        events.append((9.0, "w3", 1, 8))   # w3 首个完成点很晚、无间隔
        events.sort()
        shards = {}
        for e_t, w, c, n in events:
            shards.setdefault(w, []).append(
                {"elapsed_s": e_t, "completed": c, "total": n,
                 "worker": w})
        cands = [{"worker": w, "history": h, "final": {"jobs": 4}}
                 for w, h in sorted(shards.items())]
        cps = run_level_checkpoints_from_histories(
            cands, tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        # n12 = w0..w2 各 4 个完成点（elapsed 1.8s 处），w3 只有间隔缺失
        assert "n12" in cps
        assert cps["n12"]["reasons"][0] == \
            "ramp-up: conservative max(queue, fit)"
        est = cps["n12"]["total_estimate_s"]
        # 用事件流重建 run 级曲线（前 12 个完成点）
        pts_all = []
        cnt = 0
        for e_t, w, c, n in events:
            cnt += 1
            pts_all.append((e_t, cnt))
            if cnt == 12:
                break
        fit = fit_total_estimate(pts_all, 32)
        assert fit is not None
        # 保守较大者：不小于最小二乘分支值
        assert est >= fit["total_estimate_s"] - 0.01

    def test_zero_completion_worker_counts_in_total_and_forces_fallback(
            self):
        # 晚启动 worker（尚无完成点）：身份在 candidate 级——量计入
        # run_total，checkpoint 时队列不可算 → 仅最小二乘分支。
        events = []
        for c in range(1, 13):
            events.append((round(1.0 + c * 0.5, 3), "w0", c, 12))
        events.sort()
        cands = [{"worker": "w0", "history": [
            {"elapsed_s": e[0], "completed": e[2], "total": 12,
             "worker": "w0"} for e in events],
            "final": {"jobs": 2, "total": 12},
            }, {"worker": "w1", "history": [],
                "final": {"jobs": 2, "total": 8}}]
        cps = run_level_checkpoints_from_histories(
            cands, tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        assert "n12" in cps
        assert cps["n12"]["total"] == 20      # w1 的 8 个位点计入总量
        assert cps["n12"]["reasons"][0] == \
            "ramp-up: conservative max(queue, fit)"

    def test_learning_run_captures_no_checkpoint_not_fake(self):
        # 全程只有 6 个完成点（< 12）→ n12 不捕获（不冒充收敛）。
        events = [(round(1.0 + i * 0.5, 3), i + 1) for i in range(6)]
        cands = [{"worker": "w0", "history": [
            {"elapsed_s": e[0], "completed": e[1], "total": 6,
             "worker": "w0"} for e in events], "final": {"jobs": 1}}]
        cps = run_level_checkpoints_from_histories(
            cands, tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        assert "n12" not in cps


# ---------------------------------------------------------------------------
# 读侧折叠 F（修正页 B）：既有键、稳态同值、样本数、开销
# ---------------------------------------------------------------------------

class TestFoldRunEta:
    ETA_KEYS = {"model", "scope", "status", "elapsed_s", "remaining_s",
                "total_estimate_s", "range_s", "rate_sites_per_s",
                "sample_count", "completed", "total", "channel", "jobs",
                "reasons", "updated_at", "updated_at_ts", "worker"}

    class _KeySpy(dict):
        """记录 F 实际读过的键——断言只吃既有键，不扩面。"""

        def __init__(self, data):
            super().__init__(data)
            self.read_keys = set()

        def get(self, key, default=None):
            self.read_keys.add(key)
            return super().get(key, default)

        def __getitem__(self, key):
            self.read_keys.add(key)
            return super().__getitem__(key)

    @staticmethod
    def _shard(worker, total, completed, rate, updated_at, elapsed):
        return {"model": "gqt-online-eta/1", "scope": "command_wall",
                "status": "estimated", "elapsed_s": elapsed,
                "remaining_s": None, "total_estimate_s": None,
                "range_s": None, "rate_sites_per_s": rate,
                "sample_count": completed, "completed": completed,
                "total": total, "channel": "parallel", "jobs": 4,
                "reasons": [], "updated_at": updated_at,
                "updated_at_ts": updated_at,
                "worker": worker}

    def test_fold_reads_only_existing_keys(self):
        shards = [self._KeySpy(self._shard("w0", 5, 5, 2.0, 100.0, 8.0)),
                  self._KeySpy(self._shard("w1", 5, 4, 1.8, 100.2, 8.2))]
        out = fold_run_eta(shards, now_ts=101.0, tail_s=0.40)
        assert out is not None
        for spy in shards:
            assert spy.read_keys <= self.ETA_KEYS, (
                f"F 读到非既有键 {spy.read_keys - self.ETA_KEYS}")

    def test_fold_output_is_standard_eta_key_set(self):
        shards = [self._shard("w0", 5, 5, 2.0, 100.0, 8.0),
                  self._shard("w1", 5, 4, 1.8, 100.2, 8.2)]
        out = fold_run_eta(shards, now_ts=101.0, tail_s=0.40)
        assert out is not None
        assert set(out) == {
            "model", "scope", "status", "elapsed_s", "remaining_s",
            "total_estimate_s", "range_s", "rate_sites_per_s",
            "sample_count", "completed", "total", "channel", "jobs",
            "reasons", "updated_at"}
        assert out["completed"] == 9 and out["total"] == 10
        assert out["sample_count"] == 9

    def test_run_level_sample_count_under_twelve_is_learning(self):
        shards = [self._shard("w0", 3, 2, 2.0, 100.0, 5.0),
                  self._shard("w1", 3, 2, 2.0, 100.2, 5.2)]  # Σ=4 < 12
        out = fold_run_eta(shards, now_ts=101.0, tail_s=0.40)
        assert out is not None
        assert out["status"] == "learning"
        assert any("learning" in r for r in out["reasons"])

    def test_steady_matches_parent_rebuild_on_fixture(self):
        """父层（run_level_checkpoints_from_histories）与读侧 F 在稳态下
        同式同值：P1 时间线 n12 首跨时刻，用父层同一事件序（tie 按升序
        归并）下各分片的当时状态折叠 F，与父层 checkpoint 值一致（容差
        = history 里 rate 三位小数的舍入噪声）。"""
        run = _load_fixture()["runs"]["P1"]
        cps = run_level_checkpoints_from_histories(
            _candidates(run), tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
            tail_source="default_priors")
        n12 = cps["n12"]
        # 与父层重建同一事件序回放，取 n12 首跨瞬间各分片状态
        events = sorted(((e["elapsed_s"], e["worker"], e)
                         for e in run["events"]),
                        key=lambda x: (x[0], x[1]))
        by_w = _shards_by_worker(run)
        totals = {w: evs[0]["total"] for w, evs in by_w.items()}
        state = {w: {"completed": 0, "times": [], "last_t": None,
                     "first_t": None} for w in by_w}
        run_completed = 0
        at_exact = None
        for elapsed, w, e in events:
            st = state[w]
            prev = st["completed"]
            st["completed"] = e["completed"]
            run_completed += st["completed"] - prev
            st["times"].append(elapsed)
            st["last_t"] = elapsed
            if st["first_t"] is None:
                st["first_t"] = elapsed
            if run_completed >= 12:
                at_exact = elapsed
                break
        assert at_exact is not None
        shards = []
        for w, st in state.items():
            iv = [b - a for a, b in zip(st["times"], st["times"][1:])]
            step = _credible_step_time(iv, None)
            rate = round(1.0 / step, 3) if step else None
            # updated_at_ts 与 elapsed_s 同钟（分片完成即写）：起点 0，
            # updated_at_ts = last_t，in_flight = at_exact − last_t。
            shards.append(self._shard(w, totals[w], st["completed"],
                                      rate, st["last_t"], st["last_t"]))
        f = fold_run_eta(shards, now_ts=at_exact, tail_s=0.40)
        assert f is not None
        assert f["total_estimate_s"] == pytest.approx(
            n12["total_estimate_s"], rel=0.005)

    def test_fold_range_covers_point_estimate_and_widens_when_unsettled(
            self):
        settled = [self._shard("w0", 6, 4, 2.0, 100.0, 6.0),
                   self._shard("w1", 6, 5, 2.0, 100.1, 6.1)]
        out = fold_run_eta(settled, now_ts=101.0, tail_s=0.40)
        assert out is not None
        lo, hi = out["range_s"]
        assert lo <= out["total_estimate_s"] <= hi
        unsettled = [self._shard("w0", 6, 4, 2.0, 100.0, 6.0),
                     self._shard("w1", 6, 1, None, 100.1, 6.1)]
        out2 = fold_run_eta(unsettled, now_ts=101.0, tail_s=0.40)
        assert out2 is not None
        lo2, hi2 = out2["range_s"]
        assert hi2 - lo2 > hi - lo  # 非稳态区间更宽（canary 上界 3× 步频）
        assert CANARY_UPPER_FACTOR == 3.0 and SLOW_LEG_FACTOR == 1.8

    def test_fold_no_io_no_threads(self):
        """读侧折叠纯内存——fold 调用窗口内零 I/O 入口（builtins.open 与
        os 全部落盘/目录入口全封，Harden 34c430f 同面）、零新线程。
        替身在 **fold 调用窗口结束的 finally 中主动恢复**（不依赖
        monkeypatch teardown 顺序）——窗口外的无关清理照常执行，
        §034 修复前的 teardown 误触发不再发生且覆盖不削弱。"""
        import builtins
        import os as _os
        threads_before = threading.active_count()

        def _boom(name):  # 读侧折叠纯内存——任何 I/O 入口即失败
            def _f(*a, **k):
                raise AssertionError(f"fold_run_eta 不允许 I/O（{name}）")
            return _f

        attrs = ("open", "write", "replace", "rename", "link",
                 "unlink", "mkdir", "makedirs", "truncate", "fsync")
        saved = [("builtins.open", builtins.open)]
        saved += [(f"os.{a}", getattr(_os, a)) for a in attrs
                  if hasattr(_os, a)]
        try:
            builtins.open = _boom("open")
            for a in attrs:
                if hasattr(_os, a):
                    setattr(_os, a, _boom(f"os.{a}"))
            # 替身武装判别：任一替身被调用必须立即引爆（覆盖有效性证明）
            with pytest.raises(AssertionError):
                builtins.open("x")
            with pytest.raises(AssertionError):
                _os.unlink("x")
            shards = [self._shard("w0", 6, 4, 2.0, 100.0, 6.0),
                      self._shard("w1", 6, 5, 2.0, 100.1, 6.1)]
            out = fold_run_eta(shards, now_ts=101.0, tail_s=0.40)
            assert out is not None
        finally:
            # 窗口结束即恢复替身——teardown 的无关清理（hang-registry
            # 锁等）不再踩爆探针
            for name, fn in reversed(saved):
                if name == "builtins.open":
                    builtins.open = fn
                else:
                    setattr(_os, name.split(".", 1)[1], fn)
        assert threading.active_count() == threads_before

    def test_per_event_cost_constant_across_jobs(self):
        """逐完成事件状态更新 O(1)、与 jobs 无关（修正页 A）：固定总事件
        数，改变分片数（jobs），重建耗时不得随 jobs 增长（放宽到 3×，
        只为抓 O(N·J) 这类退化，不抓常数差）。"""
        def _build(jobs, per_shard):
            cands = []
            for j in range(jobs):
                base = 0.3 + j * 0.05
                evs = [{"elapsed_s": round(base + i * 0.5, 3),
                        "completed": i + 1, "total": per_shard,
                        "worker": f"w{j}"} for i in range(per_shard)]
                cands.append({"worker": f"w{j}", "history": evs,
                              "final": {"jobs": jobs}})
            return cands

        def _timeit(cands):
            t0 = time.perf_counter()
            run_level_checkpoints_from_histories(
                cands, tail_s=0.40, tail_lo=0.15, tail_hi=0.65,
                tail_source="default_priors")
            return time.perf_counter() - t0

        few = _timeit(_build(4, 250))       # 1000 事件
        many = _timeit(_build(50, 20))      # 同样 1000 事件，J=50
        assert many < max(few * 3.0, 1e-4), (
            f"jobs 4→50（事件数不变）耗时 {few:.4f}s → {many:.4f}s，"
            "逐事件开销疑似 O(J)")


# ---------------------------------------------------------------------------
# read_progress 读侧出口：新增 eta 键（修正页 B 选项 a）
# ---------------------------------------------------------------------------

class TestReadProgressEtaKey:
    def _write_shard(self, run_dir: Path, worker: str, doc: dict) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / f"{worker}.json").write_text(
            json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def test_read_progress_returns_run_level_eta(self, tmp_path):
        root = tmp_path
        run_dir = root / ".qa-cache" / "gqt-mutation-progress" / "r1"
        now = time.time()
        base = {"model": "gqt-online-eta/1", "scope": "command_wall",
                "status": "estimated", "elapsed_s": 6.0,
                "remaining_s": None, "total_estimate_s": None,
                "range_s": None, "rate_sites_per_s": 2.0,
                "sample_count": 6, "completed": 6, "total": 8,
                "channel": "parallel", "jobs": 2, "reasons": [],
                "updated_at": 100.0, "worker": "w0"}
        shard1 = {"file": "a.gd", "worker": "w0", "done": 6, "total": 8,
                  "updated_at_ts": now - 0.1,
                  "eta": dict(base)}
        shard2 = {"file": "a.gd", "worker": "w1", "done": 6, "total": 8,
                  "updated_at_ts": now - 0.05,
                  "eta": dict(base, worker="w1", elapsed_s=6.1)}
        self._write_shard(run_dir, "w0", shard1)
        self._write_shard(run_dir, "w1", shard2)
        out = progress_mod.read_progress(str(root))
        assert out is not None
        assert "eta" in out, "读侧返回缺 run 级 eta 键（修正页 B 选项 a）"
        eta = out["eta"]
        assert eta["completed"] == 12 and eta["total"] == 16
        # run 起点 = min(updated_at_ts − elapsed_s) ≈ now − 6.1
        assert eta["elapsed_s"] == pytest.approx(6.1, abs=0.2)
        assert eta["channel"] == "parallel"
        assert eta["jobs"] == 2
        # 既有键面不变：shards/shards_missing 等原键保持
        assert "shards" in out or "files" in out or "done" in out

    def test_read_progress_eta_absent_without_parallel_shards(
            self, tmp_path):
        root = tmp_path
        run_dir = root / ".qa-cache" / "gqt-mutation-progress" / "r2"
        doc = {"file": "a.gd", "worker": "main", "done": 3, "total": 5,
               "eta": {"channel": "serial", "completed": 3}}
        self._write_shard(run_dir, "main", doc)
        out = progress_mod.read_progress(str(root))
        assert out is not None
        assert out.get("eta") is None

    def test_progress_writer_shard_eta_remaining_is_queue_aware(
            self, tmp_path):
        """分片级 eta（estimated 时）= 本队列在飞折抵剩余 + 尾段（修正页
        B）：人读行 eta= 即该队列在统一起点下的结束时刻。"""
        rep = progress_mod.ProgressReporter(
            str(tmp_path), str(tmp_path / "x.gd"), total=20,
            eta_ctx={"channel": "parallel", "jobs": 4, "total": 20,
                     "run_started_monotonic": 100.0,
                     "tail_s": 0.40, "tail_lo": 0.15, "tail_hi": 0.65,
                     "tail_source": "default_priors"})
        m = type("M", (), {"line": 3, "stable_id": "x#f#1"})()
        for i in range(13):
            rep.record(m, {"verdict": "killed"}, 0.5)
        eta = rep.payload()["eta"]
        assert eta["status"] == "estimated"
        assert "tail=0.4s source=default_priors" in eta["reasons"]
        lo, hi = eta["range_s"]
        assert lo <= eta["total_estimate_s"] <= hi


def _shards_by_worker(run: dict) -> dict:
    shards: dict = {}
    for e in run["events"]:
        shards.setdefault(e["worker"], []).append(e)
    return shards


# ---------------------------------------------------------------------------
# 提交 B 尾段回填接线（r6 实证修复）：合并覆盖前取候选，post_run_s 落盘
# ---------------------------------------------------------------------------

class TestTailBackfillWiring:
    def test_project_single_file_backfills_post_run_s(self, tmp_path):
        """单文件投影收尾必须把 post_run_s = wall_s − max(末次完成) 写进
        file-timing 历史（提交 B 的尾段校准数据通道）——候选须在合并
        覆盖 results[0].summary.eta_dynamic 之前读取。"""
        from godot_qa_toolkit.mutation import executor
        from godot_qa_toolkit.mutation.eta import load_file_leg, \
            record_file_leg

        root = tmp_path
        rel = "src/target.gd"
        target_abs = root / "src" / "target.gd"
        target_abs.parent.mkdir(parents=True)
        target_abs.write_text("extends Node\n", encoding="utf-8")
        res = "res://" + rel
        # 预置一条腿样本（避免 compute_eta 噪音；也验证不清空历史）
        record_file_leg(str(root), res, {"leg_s": 0.5, "channel": "parallel",
                                         "at": 1.0})
        history = [
            {"elapsed_s": 7.5, "completed": 4, "total": 4,
             "worker": "w0", "channel": "parallel"},
            {"elapsed_s": 8.6, "completed": 4, "total": 4,
             "worker": "w1", "channel": "parallel"},
        ]
        shard_dyn = {"checkpoints": {}, "final": {"jobs": 4},
                     "worker": "w0", "history": history}
        envelope = {
            "results": [{"summary": {"eta_dynamic": dict(shard_dyn),
                                     "executed": 8}}],
            "stage_timings": {}, "jobs": 4, "disk_delta_bytes": 0,
            "stage_reconciliation": {"wall_s": 9.2},
        }
        executor._project_single_file(envelope, [str(target_abs)], str(root))
        entries = load_file_leg(str(root), res)
        tails = [float(e["post_run_s"]) for e in entries
                 if e.get("post_run_s") is not None]
        assert tails, f"post_run_s 未落盘：{entries}"
        # wall 9.2 − 末次完成 8.6 = 0.6（±舍入）
        assert tails[-1] == pytest.approx(0.6, abs=0.01)
        # 合并后的 eta_dynamic 不含 history（契约面不变）
        merged = envelope["results"][0]["summary"]["eta_dynamic"]
        assert "history" not in merged
        assert merged.get("checkpoints") is not None or \
            merged.get("final") is not None


# ---------------------------------------------------------------------------
# §SPEC-032 M5（二轮）：真实复杂度——无全量排序/无 O(N²) 区间复制
# ---------------------------------------------------------------------------

def test_rebuild_scales_linear_large_event_stream():
    """M5 复杂度回归：50 分片 × 500 事件 = 25000 事件（乱序交织跨分片）
    重建必须线性完成（<2s）——旧实现每跨线复制全量 intervals（O(N²)
    累计）并全量 sort，在此规模下退化。"""
    import time as _t
    cands = []
    for j in range(50):
        base = 0.2 + j * 0.03
        evs = [{"elapsed_s": round(base + i * 0.021 * (50 - j) / 50
                                   + i * 0.001, 4),
                "completed": i + 1, "total": 500, "worker": f"w{j}"}
               for i in range(500)]
        cands.append({"worker": f"w{j}", "history": evs,
                      "final": {"jobs": 50}})
    # 交织：分片间事件时间重叠（每分片跨度 10.5s+，同一时刻多分片在场）
    t0 = _t.perf_counter()
    cps = run_level_checkpoints_from_histories(
        cands, tail_s=0.4, tail_lo=0.15, tail_hi=0.65,
        tail_source="default_priors")
    elapsed = _t.perf_counter() - t0
    assert set(cps) == {"n12", "p50", "p75"}
    assert elapsed < 2.0, f"25000 事件重建耗时 {elapsed:.2f}s ≥ 2s"
