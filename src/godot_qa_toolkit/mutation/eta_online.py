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
        rate = ((rate_lo + rate_hi) / 2.0) if rate_lo is not None else None
        eta: dict = {
            "model": SCHEMA,
            "scope": SCOPE,
            "status": "learning",
            "elapsed_s": round(elapsed, 3),
            "remaining_s": None,
            "total_estimate_s": None,
            "range_s": None,
            # 窗口实测吞吐（位点/秒）——learning 期也可读：run 级读侧
            # 聚合用它把各分片的剩余位点外推成剩余时间（§SPEC-022）。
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
        if rate_hi is None:
            eta["status"] = "learning"
            eta["reasons"].append(
                "window has fewer than 2 completions yet — not enough to "
                "estimate throughput")
            if self.prior_total_estimate_s:
                eta["reasons"].append(
                    f"initial prior {self.prior_total_estimate_s:.1f}s as "
                    "reference only")
            return eta
        # 剩余工作时间 = 剩余位点 / 吞吐；区间由窗口吞吐波动 + 尾段区间。
        work_s = remaining / ((rate_lo + rate_hi) / 2.0)
        remaining_s = work_s + tail_s
        eta["remaining_s"] = round(remaining_s, 3)
        eta["total_estimate_s"] = round(elapsed + remaining_s, 3)
        eta["range_s"] = [
            round(elapsed + remaining / rate_hi + tail_lo, 3),
            round(elapsed + remaining / max(rate_lo, 1e-9) + tail_hi, 3)]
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


def run_level_checkpoints_from_histories(candidates: "list[dict]") -> "dict[str, dict]":
    """§SPEC-023②：从各分片 eta_dynamic 的逐完成点历史重建 run 级首跨
    checkpoint（n12/p50/p75）。分片位面互斥 → run 级已完成 = Σ分片已完成；
    分片内 elapsed 单调（各 worker 近似同时启动，跨分片可比）。每个分片的
    剩余：estimated 用其 remaining_s；learning 分片用剩余位点 ÷ 窗口实测
    速率外推——全部实测，无先验。候选无历史 → {}（调用方回退分片级）。"""
    events: "list[tuple[float, str, dict]]" = []
    shard_totals: "dict[str, int]" = {}
    for c in candidates:
        if not isinstance(c, dict):
            continue
        default_worker = str(c.get("worker") or "?")
        for entry in c.get("history") or []:
            shard = str(entry.get("worker") or default_worker)
            events.append((float(entry.get("elapsed_s") or 0.0), shard,
                           entry))
            shard_totals.setdefault(shard, int(entry.get("total") or 0))
    if not events:
        return {}
    events.sort(key=lambda e: (e[0], e[1]))
    run_total = sum(shard_totals.values())
    latest: "dict[str, dict]" = {}
    out: "dict[str, dict]" = {}
    thresholds = (("n12", 12), ("p50", run_total / 2.0),
                  ("p75", run_total * 0.75))
    last_jobs = 0
    for c in candidates:
        if isinstance(c, dict):
            last_jobs = int((c.get("final") or {}).get("jobs")
                            or last_jobs or 0)
    for elapsed, shard, entry in events:
        latest[shard] = entry
        run_completed = sum(int((latest.get(s) or {}).get("completed")
                                or 0) for s in shard_totals)
        crossed = [key for key, threshold in thresholds
                   if key not in out and run_completed >= threshold]
        if not crossed:
            continue
        remaining_sum = 0.0
        for s in shard_totals:
            snap = latest.get(s) or {}
            rem = snap.get("remaining_s")
            if rem is None:
                rate = snap.get("rate_sites_per_s")
                left = (int(snap.get("total") or 0)
                        - int(snap.get("completed") or 0))
                rem = (left / rate) if rate and rate > 0 else 0.0
            remaining_sum += float(rem or 0.0)
        for key in crossed:
            out[key] = {
                "model": SCHEMA, "scope": SCOPE, "status": "estimated",
                "checkpoint": key,
                "elapsed_s": round(elapsed, 3),
                "completed": run_completed, "total": run_total,
                "remaining_s": round(remaining_sum, 3),
                "total_estimate_s": round(elapsed + remaining_sum, 3),
                "sample_count": run_completed,
                "channel": "parallel", "jobs": last_jobs, "reasons": [],
            }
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
