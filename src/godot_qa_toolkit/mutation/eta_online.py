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
                 now: "float | None" = None):
        self.total = max(int(total), 0)
        self.jobs = max(int(jobs or 1), 1)
        self.channel = channel
        self.t0 = started_monotonic if started_monotonic is not None \
            else (now if now is not None else time.monotonic())
        self.prior_total_estimate_s = prior_total_estimate_s
        self.completed = 0
        # (完成时刻 monotonic, 完成累计值)——O(1) 追加，窗口有界。
        self._window: "deque[tuple[float, int]]" = deque(maxlen=WINDOW)
        self._checkpoints: "dict[str, dict]" = {}
        self._checkpoint_keys_done: set[str] = set()

    # -- 写侧（位点完成点调用；时间可注入便于测试） ----------------------

    def record(self, now: "float | None" = None) -> dict:
        """一个有效位点完成：O(1) 更新滚动窗口并返回当前快照。"""
        now = now if now is not None else time.monotonic()
        self.completed += 1
        self._window.append((now, self.completed))
        snap = self.snapshot(now)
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
        eta["status"] = "estimated"
        if remaining <= 0:
            eta["remaining_s"] = 0.0
            eta["total_estimate_s"] = round(elapsed, 3)
            eta["range_s"] = [round(elapsed, 3), round(elapsed, 3)]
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
        # 剩余时间 = 剩余位点 / 吞吐；区间由窗口内吞吐波动给出。
        remaining_s = remaining / ((rate_lo + rate_hi) / 2.0)
        eta["remaining_s"] = round(remaining_s, 3)
        eta["total_estimate_s"] = round(elapsed + remaining_s, 3)
        eta["range_s"] = [
            round(elapsed + remaining / rate_hi, 3),
            round(elapsed + remaining / max(rate_lo, 1e-9), 3)]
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
