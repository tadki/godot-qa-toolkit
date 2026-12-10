"""§SPEC-019（工作项 K-1）：直驱宿主等待上限按选面推导。

- timing history：按选面键记录「正常跑完」的 GUT 耗时（毫秒，与宿主等待
  同一计时器、不含引擎启动）；进程内单源，不进 resume key。
- 推导：样本 ≥ 5 时 上限 = min(120s, max(30s, 4 × P90))；样本不足、毒
  run、拿不到样本一律沿用缺省 120 秒（没有证据不比现在更激进）。
- 优先级：显式参数 > 环境变量 > 推导 > 缺省（KOL 校准：pricing_resolver
  正常腿 10.0–18.7s（SEE-1721 实测 116 位点），P90≈18s × 4 = 72s，落在
  120s cap 内——校准结论见 runbook）。
"""

from __future__ import annotations

import math
from collections import deque

# 缺省等待（毫秒）——与 host_gd.DEFAULT_HOST_WAIT_MS 同值（单源在
# host_gd，此处经函数引用避免环 import）。
DEFAULT_HOST_WAIT_MS = 120000
MIN_WAIT_MS = 30000
MAX_WAIT_MS = 120000
COEFFICIENT = 4
MIN_SAMPLES = 5
WINDOW = 8

_HISTORY: "dict[str, deque]" = {}
_LAST_RESOLUTION: "dict | None" = None


def face_key(tests_glob: "str | None", scripts: "list[str] | None" = None
             ) -> str:
    """选面键：显式脚本集优先（排序后拼接），否则目录 glob。"""
    if scripts:
        return "scripts:" + "|".join(sorted(scripts))
    return "glob:" + (tests_glob or "res://tests/")


def record_normal_run(key: str, elapsed_ms: int) -> None:
    """正常跑完的耗时入窗（毒 run 由调用方守卫不落库）。"""
    if elapsed_ms is None or elapsed_ms <= 0:
        return
    dq = _HISTORY.setdefault(key, deque(maxlen=WINDOW))
    dq.append(int(elapsed_ms))


def derive_wait_ms(key: str) -> "tuple[int, int] | None":
    """(推导上限, 样本数)；样本不足 → None（调用方沿用缺省）。"""
    dq = _HISTORY.get(key)
    if not dq or len(dq) < MIN_SAMPLES:
        return None
    sample = sorted(dq)
    p90 = sample[min(len(sample) - 1,
                     math.ceil(0.9 * len(sample)) - 1)]
    wait = min(MAX_WAIT_MS, max(MIN_WAIT_MS, COEFFICIENT * p90))
    return wait, len(sample)


def resolve_for_face(key: str, explicit_ms: "int | None" = None,
                     env_ms: "int | None" = None) -> "tuple[int, str, int]":
    """优先级：显式 > 环境变量 > 推导 > 缺省。返回 (ms, 来源, 样本数)。"""
    global _LAST_RESOLUTION
    if explicit_ms is not None and int(explicit_ms) > 0:
        _LAST_RESOLUTION = {"ms": int(explicit_ms), "source": "explicit",
                            "samples": 0}
        return int(explicit_ms), "explicit", 0
    if env_ms is not None and int(env_ms) > 0:
        _LAST_RESOLUTION = {"ms": int(env_ms), "source": "env",
                            "samples": 0}
        return int(env_ms), "env", 0
    derived = derive_wait_ms(key)
    if derived is not None:
        ms, samples = derived
        _LAST_RESOLUTION = {"ms": ms, "source": "derived",
                            "samples": samples}
        return ms, "derived", samples
    _LAST_RESOLUTION = {"ms": DEFAULT_HOST_WAIT_MS, "source": "default",
                        "samples": 0}
    return DEFAULT_HOST_WAIT_MS, "default", 0


def last_resolution() -> "dict | None":
    """最近一次解析结果（summary 披露面：来源与样本数）。"""
    return _LAST_RESOLUTION


def reset_history() -> None:
    """每次 run 入口清零（J-R3 同款纪律：跨 run 不沿用）。"""
    _HISTORY.clear()
    global _LAST_RESOLUTION
    _LAST_RESOLUTION = None
