"""在线动态 ETA（SEE-1754 §SPEC-020～022，Owner D-005 裁决）：正式 run
从首个有效完成位点起，只用当时已发生的真实完成速率持续重估。

- 少于 12 个有效样本 = ``status=learning``（不冒充收敛值；初始先验只作
  参考起点，写进 reasons，不进收敛字段）；
- 满 12 个后用**有界近期窗口**（最多 32 个完成点）估算剩余吞吐，
  ``total_estimate_s = 已耗墙钟 + 剩余时间``；已完成固定阶段（基线/导入/
  地图）已在已耗墙钟内，用实耗替代先验，不再重复加回。
- 计算 O(1)、内存有界（deque(maxlen=32)）；``record`` 由位点完成点调用，
  ``snapshot`` 纯读——零线程、零后台轮询、零新增 I/O。
- 判据快照（checkpoint）：第 12 个样本、50%、75% 进展各捕获一次当时
  快照，随 ``eta_actual`` 出报告（§SPEC-021 逐 checkpoint 精度证据）。
"""

from __future__ import annotations

import heapq
import time
from collections import deque

SCHEMA = "gqt-online-eta/1"
SCOPE = "command_wall"

# 收敛样本数（Owner：跑十几个变异体应出比较准的数字）与有界窗口。
LEARNING_SAMPLES = 12
WINDOW = 32


class OnlineEta:
    """单进程在线 ETA 跟踪器。非线程安全——调用方（进度写者）单线程。"""

    def __init__(self, *, total: int, jobs: int, channel: str,
                 started_monotonic: "float | None" = None,
                 prior_total_estimate_s: "float | None" = None,
                 tail_s: "float | None" = None,
                 tail_lo: "float | None" = None,
                 tail_hi: "float | None" = None,
                 tail_source: "str | None" = None,
                 now: "float | None" = None):
        self.total = max(int(total), 0)
        self.jobs = max(int(jobs or 1), 1)
        self.channel = channel
        # §SPEC-026 提交 B：尾段（末次完成 → wall_s 终点的收尾段）只在
        # 并行通道入账（§SPEC-023/D3：串行估计器本轮不动）。
        self.tail_s = (float(tail_s) if channel == "parallel"
                       and tail_s is not None and float(tail_s) > 0 else None)
        self.tail_lo = float(tail_lo) if tail_lo is not None else None
        self.tail_hi = float(tail_hi) if tail_hi is not None else None
        self.tail_source = tail_source
        self.t0 = started_monotonic if started_monotonic is not None \
            else (now if now is not None else time.monotonic())
        self.prior_total_estimate_s = prior_total_estimate_s
        self.completed = 0
        # (完成时刻 monotonic, 完成累计值)——O(1) 追加，窗口有界。
        self._window: "deque[tuple[float, int]]" = deque(maxlen=WINDOW)
        self._checkpoints: "dict[str, dict]" = {}
        self._checkpoint_keys_done: set[str] = set()
        # §SPEC-023：逐完成点快照历史（单调 elapsed、高精度）——run 级
        # 首跨 checkpoint 由父层从各分片历史重建；线性于本分片位面，与
        # mutants 列表同量级（内存有界）。
        self._history: "list[dict]" = []

    # -- 写侧（位点完成点调用；时间可注入便于测试） ----------------------

    def record(self, now: "float | None" = None) -> dict:
        """一个有效位点完成：O(1) 更新滚动窗口并返回当前快照。"""
        now = now if now is not None else time.monotonic()
        self.completed += 1
        self._window.append((now, self.completed))
        snap = self.snapshot(now)
        self._history.append({
            "elapsed_s": snap["elapsed_s"], "completed": self.completed,
            "total": self.total,
            "remaining_s": snap["remaining_s"],
            "total_estimate_s": snap["total_estimate_s"],
            "rate_sites_per_s": snap.get("rate_sites_per_s"),
            "status": snap["status"]})
        for key, hit in (
                ("n12", self.completed >= LEARNING_SAMPLES),
                ("p50", self.total > 0
                 and self.completed / self.total >= 0.5),
                ("p75", self.total > 0
                 and self.completed / self.total >= 0.75)):
            if hit and key not in self._checkpoint_keys_done:
                self._checkpoint_keys_done.add(key)
                snap = self.snapshot(now)
                snap["checkpoint"] = key
                snap["completed_at_s"] = round(now - self.t0, 3)
                self._checkpoints[key] = snap
        return snap

    def checkpoints(self) -> "dict[str, dict]":
        return dict(self._checkpoints)

    def history(self) -> "list[dict]":
        return list(self._history)

    # -- 读侧（纯函数式快照；任意时刻可调用） ----------------------------

    def snapshot(self, now: "float | None" = None) -> dict:
        now = now if now is not None else time.monotonic()
        elapsed = max(now - self.t0, 0.0)
        rate_lo, rate_hi = self._window_rate_bounds()
        # §SPEC-026（修正页 B）：rate_sites_per_s 换成剔除 canary 腿的
        # 步频（同键，learning 期照常填充）——读侧折叠 F 直接把它当
        # 分片步频用。
        times = [t for t, _ in self._window]
        intervals = [b - a for a, b in zip(times, times[1:])]
        step = _credible_step_time(intervals, None)
        rate = (1.0 / step) if step and step > 0 else None
        eta: dict = {
            "model": SCHEMA,
            "scope": SCOPE,
            "status": "learning",
            "elapsed_s": round(elapsed, 3),
            "remaining_s": None,
            "total_estimate_s": None,
            "range_s": None,
            # 分片自身可信步频（位点/秒）——learning 期也可读：run 级
            # 读侧聚合用它把各分片的剩余位点外推成剩余时间（§SPEC-026）。
            "rate_sites_per_s": round(rate, 3) if rate else None,
            "sample_count": self.completed,
            "completed": self.completed,
            "total": self.total,
            "channel": self.channel,
            "jobs": self.jobs,
            "reasons": [],
            "updated_at": round(now, 3),
        }
        remaining = self.total - self.completed
        # 收敛样本门 = min(12, total)：12 是大位面的上限；小位面（如并行
        # 分片 total≤12）在全部位点观察完即收敛——run 级聚合（读侧求和）
        # 仍按 12 判（§SPEC-021 的 n12 checkpoint 以 run 级聚合评）。
        if self.completed < min(LEARNING_SAMPLES, max(self.total, 1)):
            eta["reasons"].append(
                f"learning: {self.completed}/{LEARNING_SAMPLES} valid "
                "samples — not a converged estimate")
            if self.prior_total_estimate_s:
                eta["reasons"].append(
                    f"initial prior {self.prior_total_estimate_s:.1f}s as "
                    "reference only (dry-run static eta)")
            return eta
        tail_s = self.tail_s or 0.0
        tail_lo = self.tail_lo if self.tail_lo is not None else tail_s
        tail_hi = self.tail_hi if self.tail_hi is not None else tail_s
        if tail_s:
            eta["reasons"].append(
                f"tail={tail_s}s source={self.tail_source}")
        eta["status"] = "estimated"
        if remaining <= 0:
            done_s = round(elapsed + tail_s, 3)
            eta["remaining_s"] = round(tail_s, 3)
            eta["total_estimate_s"] = done_s
            eta["range_s"] = [round(elapsed + tail_lo, 3),
                              round(elapsed + tail_hi, 3)]
            return eta
        if step is None:
            eta["status"] = "learning"
            eta["reasons"].append(
                "window has fewer than 2 completions yet — not enough to "
                "estimate throughput")
            if self.prior_total_estimate_s:
                eta["reasons"].append(
                    f"initial prior {self.prior_total_estimate_s:.1f}s as "
                    "reference only")
            return eta
        # 本队列在飞折抵剩余（修正页 B）：当前这条腿已跑掉 in_flight，
        # 只补差值；其余 left−1 条按整步计。区间按窗口步频波动 + 尾段。
        last_t = times[-1] if times else now
        in_flight = max(now - last_t, 0.0)
        work_s = max(0.0, step - in_flight) + (remaining - 1) * step
        remaining_s = work_s + tail_s
        eta["remaining_s"] = round(remaining_s, 3)
        eta["total_estimate_s"] = round(elapsed + remaining_s, 3)
        if rate_lo and rate_hi:
            step_lo = 1.0 / rate_hi
            step_hi = 1.0 / max(rate_lo, 1e-9)
            work_lo = max(0.0, step_lo - in_flight) \
                + (remaining - 1) * step_lo
            work_hi = max(0.0, step_hi - in_flight) \
                + (remaining - 1) * step_hi
            eta["range_s"] = [
                round(elapsed + work_lo + tail_lo, 3),
                round(elapsed + work_hi + tail_hi, 3)]
        else:
            eta["range_s"] = [
                round(elapsed + work_s + tail_lo, 3),
                round(elapsed + work_s + tail_hi, 3)]
        return eta

    def _window_rate_bounds(self) -> "tuple[float | None, float | None]":
        """窗口吞吐的保守上/下界（完成/秒）：窗口首尾整体速率与后半窗
        速率取小/大——O(1)（窗口定长），不逐区间扫描。"""
        if len(self._window) < 2:
            return None, None
        t_first, c_first = self._window[0]
        t_last, c_last = self._window[-1]
        span = t_last - t_first
        if span <= 0 or c_last <= c_first:
            return None, None
        overall = (c_last - c_first) / span
        mid = len(self._window) // 2
        t_mid, c_mid = self._window[mid]
        span2 = t_last - t_mid
        if span2 > 0 and c_last > c_mid:
            recent = (c_last - c_mid) / span2
            return min(overall, recent), max(overall, recent)
        return overall, overall


def _collect_shard_histories(
        candidates: "list[dict]") -> "tuple[dict[str, list[dict]], dict[str, int]]":
    """分片位面收集：history 逐完成点归属 worker 分片；尚无完成点的
    分片身份只存在于 candidate 级（worker + final total）——量计入
    run_total，状态留空，checkpoint 时按非稳态回退处理（设计 §4.3
    「晚启动 worker」保险）。"""
    per_shard: "dict[str, list[dict]]" = {}
    shard_totals: "dict[str, int]" = {}
    for c in candidates or []:
        if not isinstance(c, dict):
            continue
        default_worker = str(c.get("worker") or "?")
        for entry in c.get("history") or []:
            if not isinstance(entry, dict):
                continue
            shard = str(entry.get("worker") or default_worker)
            per_shard.setdefault(shard, []).append(entry)
            shard_totals.setdefault(shard, int(entry.get("total") or 0))
        # 尚无完成点的分片：身份只存在于 candidate 级（worker + final
        # total）——量计入 run_total，状态留空，checkpoint 时按非稳态
        # 回退处理（设计 §4.3「晚启动 worker」保险）。
        if not (c.get("history") or []):
            _register_empty_shard(c, per_shard, shard_totals)
    return per_shard, shard_totals


def _register_empty_shard(c: dict, per_shard: "dict[str, list[dict]]",
                          shard_totals: "dict[str, int]") -> None:
    """尚无完成点的分片：身份取 candidate 级（worker + final total），
    量计入 run_total，状态留空（设计 §4.3「晚启动 worker」保险）。"""
    final = c.get("final") or {}
    ident = str(c.get("worker") or final.get("worker") or "")
    if ident and ident != "?":
        shard_totals.setdefault(ident, int(final.get("total") or 0))
        per_shard.setdefault(ident, [])


def _cross_records(state: "dict[str, dict]",
                   curve: "deque[tuple[float, int]]", elapsed: float,
                   run_completed: int, run_total: int,
                   crossed: "list[str]", tail_s_v: float,
                   tail_lo_v: float, tail_hi_v: float,
                   tail_source_v: str, last_jobs: int) -> "dict[str, dict]":
    """首跨 checkpoint 折叠（仅首跨 ≤3 次调用，O(J) 取值）：稳态队列
    感知 / 非稳态保守 max / 区间离散（§4.4 + 修正页 D）。两侧皆不可用
    → 空表（learning，不冒充收敛）。"""
    states = [{"worker": s, "total": sst["total"],
               "completed": sst["completed"],
               "last_t": sst["last_t"], "first_t": sst["first_t"],
               "intervals": list(sst["intervals"])}
              for s, sst in state.items()]
    q = queue_aware_remaining(states, now_elapsed=elapsed,
                              tail_s=tail_s_v)
    fit = fit_total_estimate(list(curve), run_total)
    q_work = (float(q["remaining_work_s"]) if q is not None else None)
    fit_work = (float(fit["total_estimate_s"]) - elapsed
                if fit is not None else None)
    picked = _pick_work_branch(q, q_work, fit_work)
    if picked is None:
        return {}
    work, branch = picked
    remaining_s = round(work + tail_s_v, 3)
    est = elapsed + remaining_s
    if q is not None:
        step = q.get("step_pooled") or q.get("max_step") or 0.0
        n_extra = (len(q.get("ramp_shards") or [])
                   + int(q.get("inflight_slow") or 0))
        work_hi = work * WORK_HI_FACTOR
        if step > 0 and n_extra:
            work_hi += CANARY_UPPER_FACTOR * step * n_extra
        lo = round(elapsed + work * WORK_LO_FACTOR + tail_lo_v, 3)
        hi = round(elapsed + work_hi + tail_hi_v, 3)
    else:
        lo, hi = fit["range_s"]
    return {key: {
        "_run_level": True,  # 内部条纹：投影前剥离
        "model": SCHEMA, "scope": SCOPE, "status": "estimated",
        "checkpoint": key,
        "elapsed_s": round(elapsed, 3),
        "completed": run_completed, "total": run_total,
        "remaining_s": remaining_s,
        "total_estimate_s": round(est, 3),
        "range_s": [lo, hi],
        "sample_count": run_completed,
        "channel": "parallel", "jobs": last_jobs,
        "reasons": [branch,
                    f"tail={tail_s_v}s source={tail_source_v}"],
    } for key in crossed}


def _pick_work_branch(q: "dict | None", q_work: "float | None",
                      fit_work: "float | None") -> "tuple[float, str] | None":
    """稳态取队列感知排空；非稳态取队列感知与最小二乘的较大者（保守不
    估短）；两侧皆不可用 → None（learning，不冒充收敛）。"""
    if q_work is not None and q.get("steady"):
        return q_work, "steady: queue-aware"
    if q_work is not None and fit_work is not None:
        return max(q_work, fit_work), "ramp-up: conservative max(queue, fit)"
    if q_work is not None:
        return q_work, "ramp-up: queue-only (fit unavailable)"
    if fit_work is not None:
        return fit_work, "ramp-up: least-squares only"
    return None


def run_level_checkpoints_from_histories(
        candidates: "list[dict]", *, tail_s: "float | None" = None,
        tail_lo: "float | None" = None, tail_hi: "float | None" = None,
        tail_source: "str | None" = None) -> "dict[str, dict]":
    """§SPEC-026（M 方案）：run 级首跨 checkpoint（n12/p50/p75）统一重建
    （executor 与 merging 两条 run 级路径共用本函数，消除两套实现不一致）。

    - 分片位面互斥 → run 级已完成 = Σ分片已完成（每事件 O(1) 增量维护，
      修正页 A；各分片 elapsed 单调、同一 run 起点，跨分片可比）；
    - 稳态：队列感知——剩余 = max(各在跑分片排空时间) + 尾段；
    - 非稳态（有在跑分片缺可信步频）：取队列感知与全局曲线最小二乘的
      较大者（保守不估短）；队列完全没有步频 → 仅最小二乘；两者都不可
      用 → 不捕获（learning，不冒充收敛）。
    - 区间按 §4.4 + 修正页 D：稳态按步频离散（−10%/+25%），每个非稳态/
      在飞超 1.8× 步频的 worker 上界再加 3× 步频；尾段 ±0.25。

    §SPEC-032 M5 复杂度契约：事件流 = 各分片（构造即单调）经 k 路归并
    （heapq.merge，O(N log J) 一次、无全量 sort）；逐事件 O(1)（每
    worker 定长 deque(≤4) 区间 + 3 标量）；checkpoint 取值 O(J)（仅
    首跨 3 次折叠，无历史复制）；无未来数据（事件流升序消费）。"""
    per_shard, shard_totals = _collect_shard_histories(candidates)
    if not per_shard or not any(per_shard.values()):
        return {}
    run_total = sum(shard_totals.values())
    last_jobs = 0
    for c in candidates or []:
        if isinstance(c, dict):
            last_jobs = int((c.get("final") or {}).get("jobs")
                            or last_jobs or 0)

    # k 路归并：各分片构造即按 elapsed 单调（逐完成点追加），零全量
    # 排序；同刻事件按 shard 名稳定序（tie 永不比较 dict）。
    # 每分片元组列表 eager 构造——避免生成器闭包对 shard 的晚绑定。
    streams = [
        [(float(e.get("elapsed_s") or 0.0), shard, e) for e in entries]
        for shard, entries in per_shard.items()]
    merged = heapq.merge(*streams, key=lambda x: x[0])

    # 总量是计划值（可预知，非未来信息）；状态只随事件流 O(1) 前进。
    state: "dict[str, dict]" = {
        s: {"total": t, "completed": 0, "first_t": None, "last_t": None,
            "intervals": deque(maxlen=4)}
        for s, t in shard_totals.items()}
    run_completed = 0
    curve: "deque[tuple[float, int]]" = deque(maxlen=WINDOW)
    out: "dict[str, dict]" = {}
    thresholds = (("n12", 12), ("p50", run_total / 2.0),
                  ("p75", run_total * 0.75))
    tail_s_v = float(tail_s) if tail_s is not None else TAIL_DEFAULT_S_M
    tail_lo_v = float(tail_lo) if tail_lo is not None else \
        max(tail_s_v - 0.25, 0.05)
    tail_hi_v = float(tail_hi) if tail_hi is not None else tail_s_v + 0.25
    tail_source_v = tail_source or "default_priors"
    for elapsed, shard, entry in merged:
        st = state[shard]
        prev = st["completed"]
        st["completed"] = int(entry.get("completed") or prev)
        run_completed += st["completed"] - prev
        if st["last_t"] is not None:
            st["intervals"].append(elapsed - st["last_t"])
        if st["first_t"] is None:
            st["first_t"] = elapsed
        st["last_t"] = elapsed
        curve.append((elapsed, run_completed))
        crossed = [key for key, threshold in thresholds
                   if key not in out and run_completed >= threshold]
        if not crossed:
            continue
        out.update(_cross_records(state, curve, elapsed, run_completed,
                                  run_total, crossed, tail_s_v, tail_lo_v,
                                  tail_hi_v, tail_source_v, last_jobs))
    return out
def fit_total_estimate(points: "list[tuple[float, int]]",
                       total: int,
                       max_points: int = 32) -> "dict | None":
    """§SPEC-024：run 级完成曲线（elapsed, 累计已完成）最小二乘外推。

    区分不稳定与稳定吞吐（目标1）：拟合窗口取**近半完成点**（≥3 点，
    ≤32）——斜坡/预热段的慢完成点会拖偏全曲线斜率，近半窗口落在稳态
    段，斜率 = 当时稳定并行吞吐；截距吸收该段内的小偏移。剩余 =
    真实剩余队列 ÷ 斜率。只用已发生的事件（无未来信息）。range 由拟合
    最大残差换算成时间不确定性；残差/斜率 ≤10% 记 stable。返回
    {total_estimate_s, range_s, slope, stable} 或 None。"""
    pts_all = points[-max_points:]
    n_all = len(pts_all)
    if n_all < 3:
        return None
    # 近半窗口：区分不稳定（斜坡段）与稳定吞吐——斜坡点的低速率会拖偏
    # 全曲线斜率（分段曲线实证），稳态段的局部斜率才是当时的吞吐。
    half = max(3, n_all // 2)
    pts = pts_all[-half:]
    n = len(pts)
    sx = sum(e for e, _ in pts)
    sy = sum(c for _, c in pts)
    sxx = sum(e * e for e, _ in pts)
    sxy = sum(e * c for e, c in pts)
    denom = n * sxx - sx * sx
    if denom <= 0:
        return None
    slope = (n * sxy - sx * sy) / denom
    intercept = (sy - slope * sx) / n
    if slope <= 0:
        return None
    t_now, c_now = pts[-1]
    remaining = max(total - c_now, 0)
    est = t_now + remaining / slope
    max_resid = max(abs(c - (intercept + slope * e)) for e, c in pts)
    time_unc = max_resid / slope
    stable = time_unc <= 0.10 * max(remaining / slope, 1.0)
    lo = max(t_now, est - time_unc)
    hi = est + time_unc
    return {"total_estimate_s": round(est, 3),
            "range_s": [round(lo, 3), round(hi, 3)],
            "slope_sites_per_s": round(slope, 3),
            "stable": bool(stable)}


# ---------------------------------------------------------------------------
# §SPEC-026 提交 M：稳态队列感知（Archi 设计 §4.3 + 修正 A/C/D）
# ---------------------------------------------------------------------------

# 预登记常数（实现前写死，看到 hold-out 后不再调）。
SLOW_LEG_FACTOR = 1.8
INTERVAL_WINDOW = 4
TAIL_DEFAULT_S_M = 0.40
CANARY_UPPER_FACTOR = 3.0
WORK_LO_FACTOR = 0.90
WORK_HI_FACTOR = 1.25


def _credible_step_time(intervals: "list[float]",
                        pooled: "float | None") -> "float | None":
    """单个 worker 的步频（秒/位点，设计 §4.3）：窗口内以最快为基，剔除
    超过 1.8× 的 canary 间隔，对保留的最近 2 个取均值；只有一个间隔且
    明显偏慢（> 池化中位数 1.8×）判为 canary 改用池化值。无可信值 →
    None。"""
    if not intervals:
        return None
    win = intervals[-INTERVAL_WINDOW:]
    if (len(win) == 1 and pooled is not None and pooled > 0
            and win[0] > SLOW_LEG_FACTOR * pooled):
        return pooled
    fastest = min(win)
    kept = [g for g in win if g <= fastest * SLOW_LEG_FACTOR]
    return sum(kept[-2:]) / len(kept[-2:])


def queue_aware_remaining(shard_states: "list[dict]",
                          now_elapsed: "float | None" = None,
                          tail_s: float = TAIL_DEFAULT_S_M,
                          ) -> "dict | None":
    """稳态队列感知：run 级剩余 = max(各在跑 worker 排空时间) + 尾段。

    shard_states：每个 worker 一项 {total, completed, last_t, intervals,
    first_t}（elapsed 单调、同一 run 起点；intervals 为相邻完成间隔，
    首完成点是启动段、不成间隔）。返回
    {remaining_work_s, steady, ramp_shards, tail_s, step_pooled,
     max_step, inflight_slow} 或 None（无任何步频可用）。在飞超时的
    worker 按「现在完成」计（修正页 C，不做在飞 canary 折抵）；非稳态
    时调用方取本值与全局最小二乘的较大者（保守不估短）。"""
    if not shard_states:
        return None
    active = [s for s in shard_states
              if int(s.get("total") or 0) > int(s.get("completed") or 0)]
    # 池化步频：有 ≥2 个间隔的 worker 的步频中位数；无 → 全部有间隔者。
    multi = []
    any_iv = []
    for s in shard_states:
        iv = [float(x) for x in (s.get("intervals") or [])]
        if len(iv) >= 2:
            multi.append(_credible_step_time(iv, None))
        if iv:
            any_iv.append(_credible_step_time(iv, None))
    multi = [m for m in multi if m]
    any_iv = [m for m in any_iv if m]
    if multi:
        srt = sorted(multi)
        pooled = srt[len(srt) // 2]
    elif any_iv:
        srt = sorted(any_iv)
        pooled = srt[len(srt) // 2]
    else:
        pooled = None
    drain_times = []
    unsettled = []
    inflight_slow = 0
    max_step = 0.0
    for s in active:
        n = int(s.get("total") or 0)
        c = int(s.get("completed") or 0)
        left = max(n - c, 0)
        if left <= 0:
            continue
        intervals = [float(x) for x in (s.get("intervals") or [])]
        step = _credible_step_time(intervals, pooled)
        last_t = s.get("last_t")
        if step is not None:
            max_step = max(max_step, step)
            in_flight = (float(now_elapsed) - float(last_t)
                         if last_t is not None and now_elapsed is not None
                         else 0.0)
            if in_flight > SLOW_LEG_FACTOR * step:
                inflight_slow += 1
            drain = max(0.0, step - max(in_flight, 0.0)) + (left - 1) * step
            drain_times.append(drain)
            continue
        if s.get("first_t") is not None or any(
                x.get("first_t") is not None for x in shard_states):
            # 非稳态 worker：首完成点未出（或只有无间隔的早期完成）——
            # 按「最晚已观察首完成时刻」+ (剩余−1)×池化步频 计排空
            # （设计 §4.3），不参与稳态判定。
            unsettled.append(s.get("worker") or "?")
            firsts = [float(x.get("first_t")) for x in shard_states
                      if x.get("first_t") is not None]
            latest_first = max(firsts) if firsts else 0.0
            now_v = float(now_elapsed) if now_elapsed is not None else 0.0
            drain = (max(0.0, latest_first - now_v)
                     + (left - 1) * (pooled or 0.0))
            drain_times.append(drain)
            continue
        return None  # 全场连首完成点都没有 → 交回调用方回退
    if not drain_times:
        return None
    return {"remaining_work_s": round(max(drain_times), 3),
            "steady": not unsettled, "ramp_shards": unsettled,
            "tail_s": tail_s, "step_pooled": pooled, "max_step": max_step,
            "inflight_slow": inflight_slow}


def fold_run_eta(shard_etas: "list[dict]", now_ts: "float | None" = None,
                 tail_s: "float | None" = None) -> "dict | None":
    """§SPEC-026（M，修正页 B）：run 级 ETA 读侧折叠 F——输入只有各分片
    ``eta`` 的既有键（completed/total/updated_at(_ts)/elapsed_s/
    rate_sites_per_s/sample_count/worker/channel/reasons），零新增 I/O、
    零线程。步频 = 分片自身 ``rate_sites_per_s``（写侧已是剔除 canary 的
    步频）；只经历过单条偏慢间隔（判 canary）或尚无完成点的分片改用
    池化步频（有 ≥2 个间隔分片的 1/rate 中位数）。区间按 §4.4 + 修正页
    D（上界 3× 步频/非稳态 worker，尾段 ±0.25）。"""

    now_ts = now_ts if now_ts is not None else time.time()
    shards = [s for s in shard_etas if isinstance(s, dict)
              and str(s.get("channel") or "parallel") == "parallel"]
    if not shards:
        return None
    run_start = min(float(s.get("updated_at_ts") or now_ts)
                    - float(s.get("elapsed_s") or 0.0) for s in shards)
    elapsed = max(now_ts - run_start, 0.0)
    completed = sum(int(s.get("completed") or 0) for s in shards)
    total = sum(int(s.get("total") or 0) for s in shards)
    reasons: "list[str]" = []
    # 尾段数值与来源由父层经分片 ctx 下发、写进各分片 reasons（修正页
    # B）：读侧解析该令牌，不额外读校准史；无令牌 → 版本化缺省 0.40。
    tail_v = float(tail_s) if tail_s is not None else None
    tail_seen = False
    if tail_v is None:
        for s in shards:
            for tok in s.get("reasons") or []:
                if isinstance(tok, str) and tok.startswith("tail="):
                    try:
                        tail_v = float(tok[5:].split("s")[0])
                        tail_seen = True
                        break
                    except ValueError:
                        continue
            if tail_seen:
                break
    if tail_v is None:
        tail_v = TAIL_DEFAULT_S_M
    tail_lo = max(tail_v - 0.25, 0.05)
    tail_hi = tail_v + 0.25
    # 池化步频：有 ≥2 个间隔（completed ≥3）分片的可信步频中位数。
    pool_steps = []
    for s in shards:
        if int(s.get("completed") or 0) >= 3:
            rate = s.get("rate_sites_per_s")
            if rate and float(rate) > 0:
                pool_steps.append(1.0 / float(rate))
    pool_steps.sort()
    pooled = pool_steps[len(pool_steps) // 2] if pool_steps else None
    drains = []
    unsettled = []
    max_step = 0.0
    for s in shards:
        left = (int(s.get("total") or 0) - int(s.get("completed") or 0))
        if left <= 0:
            continue
        rate = s.get("rate_sites_per_s")
        intervals_n = int(s.get("completed") or 0) - 1
        step = (1.0 / float(rate)
                if rate and float(rate) > 0 else None)
        if step is not None and intervals_n <= 1 and pooled is not None \
                and step > SLOW_LEG_FACTOR * pooled:
            step = pooled  # 单间隔偏慢 → 判 canary 腿，改用池化步频
        if step is None:
            step = pooled
        if step is None:
            unsettled.append(str(s.get("worker") or "?"))
            continue
        max_step = max(max_step, step)
        in_flight = max(now_ts - float(s.get("updated_at_ts") or now_ts),
                        0.0)
        drains.append(max(0.0, step - in_flight) + (left - 1) * step)
    if not drains and total > completed:
        return None
    work = max(drains) if drains else 0.0
    remaining = work + tail_v
    total_est = elapsed + remaining
    status = "estimated" if completed >= 12 else "learning"
    if status == "learning":
        reasons.append(
            f"learning: {completed}/12 valid samples — not a converged "
            "estimate")
    else:
        reasons.append("steady: queue-aware (read-side fold)")
    if unsettled:
        reasons.append("ramp-up: unsettled workers " + ",".join(unsettled))
    tail_src = ("parent_ctx" if tail_s is not None
                else ("shard_ctx" if tail_seen else "default_priors"))
    reasons.append(f"tail={tail_v}s source={tail_src}")
    work_hi = work * WORK_HI_FACTOR
    if pooled and unsettled:
        work_hi += CANARY_UPPER_FACTOR * pooled * len(unsettled)
    range_lo = round(elapsed + work * WORK_LO_FACTOR + tail_lo, 3)
    range_hi = round(elapsed + work_hi + tail_hi, 3)
    return {"model": SCHEMA, "scope": SCOPE, "status": status,
            "elapsed_s": round(elapsed, 3),
            "remaining_s": round(remaining, 3),
            "total_estimate_s": round(total_est, 3),
            "range_s": [range_lo, range_hi],
            "rate_sites_per_s": None,
            "sample_count": completed, "completed": completed,
            "total": total, "channel": "parallel", "jobs": len(shards),
            "reasons": reasons, "updated_at": round(now_ts, 3)}


def strip_run_level_markers(cps: "dict[str, dict] | None") -> "dict[str, dict]":
    """投影前剥离内部条纹键 `_run_level`（不进任何公共报告面）。"""
    return {k: {kk: vv for kk, vv in v.items() if kk != "_run_level"}
            for k, v in (cps or {}).items()}


def checkpoints_already_run_level(cps: "dict[str, dict] | None") -> bool:
    """候选 checkpoints 是否已为上游 run 级重建结果（避免同批候选重复
    全量重建——§SPEC-032 M5）。"""
    snaps = [v for v in (cps or {}).values() if isinstance(v, dict)]
    return bool(snaps) and all(s.get("_run_level") for s in snaps)


# ---- 单文件/信封级 ETA 聚合（SEE-1754 Tidy 自 executor 零行为搬入）----


def _pick_latest_checkpoints(candidates: list) -> dict:
    """checkpoints 按 key 取 sample_count 最大者。"""
    checkpoints: dict = {}
    for c in candidates:
        for key, snap in (c.get("checkpoints") or {}).items():
            cur = checkpoints.get(key)
            if cur is None or (snap.get("sample_count") or 0) > \
                    (cur.get("sample_count") or 0):
                checkpoints[key] = snap
    return checkpoints

def _pick_latest_final(candidates: list) -> "dict | None":
    """final 取 updated_at 最新。"""
    final = None
    for c in candidates:
        cand_final = c.get("final") or {}
        if final is None or (cand_final.get("updated_at") or 0) > \
                (final.get("updated_at") or 0):
            final = cand_final
    return final

def _merge_eta_dynamic(candidates: list, project_root: str,
                       target_res: str) -> "dict | None":
    """各 shard 的 eta_dynamic 合并：checkpoints 按 key 取 sample_count
    最大者，final 取 updated_at 最新；全空 → None。
    SEE-1754 §SPEC-023：run 级首跨 checkpoint（n12/p50/p75）从各分片
    逐完成点历史重建——按分片内单调 elapsed 归并事件流，累计已完成
    （分片位面互斥、求和），首次跨线时以「跨线时刻已耗 + Σ各分片当时
    剩余」取精确快照（不受外部 1s 采样粒度影响）。"""
    picked = [c for c in candidates if isinstance(c, dict)]
    if not picked:
        return None
    checkpoints = _pick_latest_checkpoints(picked)
    final = _pick_latest_final(picked)
    # §SPEC-032 M5：候选 checkpoints 已是上游 run 级重建（merging
    # 单文件汇总路径）→ 不再同批候选重复全量重建。
    from godot_qa_toolkit.mutation.eta_online import strip_run_level_markers, \
        checkpoints_already_run_level
    if not any(checkpoints_already_run_level(c.get("checkpoints"))
               for c in picked):
        run_checkpoints = _run_level_checkpoints(picked, project_root,
                                                 target_res)
        if run_checkpoints:
            checkpoints = run_checkpoints
    return {"checkpoints": strip_run_level_markers(checkpoints),
            "final": final}

def _run_level_checkpoints(candidates: list, project_root: str,
                           target_res: str) -> "dict[str, dict]":
    """§SPEC-026：run 级首跨 checkpoint 统一重建（M 方案）。尾段先验
    （同通道近 ≤8 样本中位数 → 缺省 0.40s）在此并入；稳态队列感知，
    非稳态取队列感知与全局曲线最小二乘的较大者。"""
    from godot_qa_toolkit.mutation.eta import tail_prior
    from godot_qa_toolkit.mutation.eta_online import run_level_checkpoints_from_histories, \
        strip_run_level_markers, checkpoints_already_run_level
    tail_s, tail_lo, tail_hi, tail_source = tail_prior(
        project_root, target_res, "parallel")
    return run_level_checkpoints_from_histories(
        candidates, tail_s=tail_s, tail_lo=tail_lo, tail_hi=tail_hi,
        tail_source=tail_source)

def _tail_ctx(project_root: str, chunk: dict) -> dict:
    """§SPEC-026 提交 M（修正页 B）：尾段先验经分片 progress ctx 下发
    （数值 + 来源），worker 写进自己 eta reasons，读侧不额外读校准史。
    尾段按本分片文件的同通道历史取（近 ≤8 中位数 → 缺省 0.40s）。"""
    from godot_qa_toolkit.timing import project_relative as _pr
    from godot_qa_toolkit.mutation.eta import tail_prior
    f = chunk.get("file")
    if not f:
        return {}
    try:
        tail_s, tail_lo, tail_hi, tail_source = tail_prior(
            project_root, "res://" + _pr(project_root, f), "parallel")
    except (OSError, ValueError):
        return {}
    return {"tail_s": tail_s, "tail_lo": tail_lo, "tail_hi": tail_hi,
            "tail_source": tail_source}
