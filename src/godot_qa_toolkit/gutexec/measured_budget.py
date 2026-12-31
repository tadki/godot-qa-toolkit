"""§SPEC-065/D-012（ADR-0034）：实测预算参数对象与租约侧纯函数。

职责单一：把「实测预算参数」表示为一个不可变参数对象，由规划侧显式构造、
经 ``perf_req["measured_budget_params"]`` 显式传进 ``build_plan``／
``_plan_grant``／``_fit_unit_set``（Owner 2026-12-31 裁决：严禁业务函数背签名
去环境变量或文件里捞参数，严禁模块级可变缓存；参数一律显式传参）。

文件读取只有一个显式入口：``read_calibration_file(path)``，路径由调用方给出
（§SPEC-066/067 采集脚本用；运行链不读 env、不自写快照、不缓存）。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

EXTRA_ENGINE_RESERVE_CORES = 2.0

_FIELDS = ("limit_cores", "baseline_busy_cores", "lease_baseline_busy_cores",
           "per_lane_cpu_cores", "per_lane_mem_mib", "reserve_mib", "base_mib",
           "per_lane_cpu_p95_cores")


@dataclass(frozen=True)
class MeasuredBudgetParams:
    """实测预算参数（全部带出处；缺项用 None 表示该维回退静态先验）。"""

    limit_cores: float | None = None
    baseline_busy_cores: float | None = None
    lease_baseline_busy_cores: float | None = None
    per_lane_cpu_cores: float | None = None
    per_lane_mem_mib: float | None = None
    reserve_mib: float | None = None
    base_mib: float | None = None
    per_lane_cpu_p95_cores: float | None = None
    lease_weight_per_lane: float | None = None
    source: str = "measured"

    @property
    def base_mem_mib(self) -> float | None:
        """基础额别名（与校准文件 `base_mem_mib` 键名一致，供参数读取器消费方读）。"""
        return self.base_mib

    def as_request_dict(self) -> dict:
        """放进 ``perf_req["measured_budget_params"]`` 的可 JSON 形态。"""
        return {k: getattr(self, k) for k in _FIELDS} | {"source": self.source}


def from_machine(machine: dict) -> MeasuredBudgetParams:
    """从规划侧 `machine` 快照（含实测回填键）构造参数对象（纯解析）。"""
    m = machine if isinstance(machine, dict) else {}
    cur = m.get("cpu_busy_cores")

    def _f(key):
        v = m.get(key)
        return float(v) if isinstance(v, (int, float)) else None

    return MeasuredBudgetParams(
        limit_cores=_f("limit_cores"),
        baseline_busy_cores=float(cur) if cur is not None else None,
        lease_baseline_busy_cores=(float(cur) - EXTRA_ENGINE_RESERVE_CORES
                                   if cur is not None else None),
        per_lane_cpu_cores=_f("lane_cpu_cores"),
        per_lane_cpu_p95_cores=_f("lane_cpu_p95_cores"),
        lease_weight_per_lane=_f("lease_weight_per_lane"),
        per_lane_mem_mib=_f("lane_mem_mib"),
        reserve_mib=(_f("lease_reserve_mem_mib")
                     if _f("lease_reserve_mem_mib") is not None else _f("reserve_mem_mib")),
        base_mib=_f("base_mem_mib"),
        source=str((m.get("measured_sources") or {}).get("lease_runtime_snapshot")
                   or "measured machine snapshot"),
    )


def read_calibration_file(path: str) -> MeasuredBudgetParams:
    """显式路径读 §SPEC-066 校准 JSON（唯一文件入口；无 env、无缓存）。

    与 §SPEC-066 产出统一键名：`lane_cpu_cores`/`per_lane_mem_mib`/`reserve_mem_mib`/
    `base_mem_mib`（T2 修复：原先读 `per_lane_cpu_cores`/`per_lane_mem_mib` 等错名）。"""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    inputs = doc.get("formula_inputs", doc) if isinstance(doc, dict) else {}

    def _num(k):
        v = inputs.get(k)
        return float(v) if isinstance(v, (int, float)) else None

    return MeasuredBudgetParams(
        limit_cores=_num("limit_cores"),
        per_lane_cpu_cores=_num("lane_cpu_cores"),
        per_lane_mem_mib=_num("per_lane_mem_mib"),
        reserve_mib=_num("reserve_mem_mib"),
        base_mib=_num("base_mem_mib"),
        source=f"calibration file {path}",
    )


def _coerce(params) -> MeasuredBudgetParams | None:
    """接受参数对象或其 JSON 形态 dict（跨层传输后统一回参数对象）。"""
    if params is None:
        return None
    if isinstance(params, MeasuredBudgetParams):
        return params
    if isinstance(params, dict):
        return MeasuredBudgetParams(
            **{k: params[k] for k in _FIELDS if params.get(k) is not None},
            source=str(params.get("source") or "measured"))
    return None


def cpu_total_weight_budget(params, committed: dict) -> int:
    """租约 CPU 总权重预算 = floor(极限 − 租约基线占用)。

    `_fit_unit_set` 内部会用 `committed.cpu_weight` 扣一次已承诺额度，这里
    绝不重复扣，也不混 load1（修旧 load1−committed 正反馈自锁）。"""
    params = _coerce(params)
    if params is None:
        return 1
    base = params.lease_baseline_busy_cores
    if base is None:
        base = params.baseline_busy_cores
    if base is None:
        base = 0.0
    if params.limit_cores is None:
        return 1
    return max(1, int(math.floor(float(params.limit_cores) - float(base))))


def _override_unit(u: dict, params: MeasuredBudgetParams) -> dict:
    nu = dict(u)
    if params.per_lane_mem_mib:
        nu["mib"] = max(1, int(math.ceil(float(params.per_lane_mem_mib))))
    w_fixed = params.lease_weight_per_lane
    w_cores = params.per_lane_cpu_p95_cores or params.per_lane_cpu_cores
    if w_fixed or w_cores:
        nu["weight"] = max(1, int(math.ceil(float(w_fixed if w_fixed else w_cores))))
    return nu


def apply_profile_overrides(profile: dict, prior_prices, params):
    """不可变返回带实测单价/每路核数/基础额的 (profile, prior_prices)。

    params 为 None（无实测）时原样返回——静态先验按 ADR-0034 仅作无实测回退。"""
    params = _coerce(params)
    if params is None:
        return profile, prior_prices
    units = {name: _override_unit(u, params) for name, u in (profile.get("units") or {}).items()}
    out_p = dict(profile)
    out_p["units"] = units
    if params.base_mib:
        out_p["base_mib"] = max(0, int(round(float(params.base_mib))))
    new_prior = ({name: max(1, int(math.ceil(float(params.per_lane_mem_mib))))
                  for name in units} if params.per_lane_mem_mib else prior_prices)
    return out_p, new_prior
