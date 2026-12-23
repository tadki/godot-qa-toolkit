"""SEE-1796 Code 2A：mutation 族 perf 接线胶水（薄层，无状态）。

职责边界（§SPEC-008/011/009/020 mutation 部分）：
- `jobs_cap`/`default_jobs`/`effective_jobs` 的动态单源换算在此实现，
  executor 保留同名薄委托（函数名、env 名、monkeypatch 缝不变）；
- 文件池 / 卡尺池 / 串行与显式 `--jobs 1` 三类执行面经 `perf.ask` +
  `perf.hold`（+ `h.pool`/`h.dispatch`）取得额度再执行；
- dry-run 走 `ask(..., preview=True)`（零排队、零租约、零文件写入）；
- 预算失败（`budget_wait_timeout` / `budget_unavailable`）转具名信封
  数据（命令出口负责 emit，exit 1、stdout 单 JSON，绝不无账降级串行）；
- `summary.perf` 披露块（`h.disclosure()` 形状，`_` 键不外泄）与
  `jobs_limit_reason` 的 `jobs_cap → memory_budget/load_budget` 细化
  （设计 v1 §5.3 优先级：串行/单元原因优先，env 最紧 → `jobs_cap`）。

业务模块只消费 perf 计划数字，不读机器指标（§SPEC-022 单源）。
"""

from __future__ import annotations

import copy
import os
import sys

from ..gutexec import perf
from ..gutexec.perf import (BudgetUnavailableError,  # noqa: F401 再导出
                            BudgetWaitTimeoutError)

ENV_JOBS_CAP = "GQT_MUTATION_JOBS_CAP"

# 批准词表内保留的既有原因码（细化不改写）；新增 memory_budget/load_budget
# 只经本模块细化写入（jobs_cap → 二选一）。
_PRIOR_REASON_CODES = ("serial_fallback", "cost_prior", "caliper_serial",
                       "selection_groups", "mutation_sites")


def static_jobs_cap() -> int:
    """旧纯 CPU 基准上限 `max(2, cpu//2)`（缺省/env 非法回退值）。"""
    return max(2, (os.cpu_count() or 2) // 2)


def env_jobs_cap() -> "int | None":
    """`GQT_MUTATION_JOBS_CAP` 解析（D-006 推荐 A）：未设/空 → None；
    正整数（含 1，不再放大到 2）→ 原值；`"0"`/负数/非数字 → stderr
    告警（保留 `invalid` 与变量名关键字）后按未设处理（最终仍受 D 封顶）。"""
    raw = os.environ.get(ENV_JOBS_CAP, "")
    if raw.strip() == "":
        return None
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value <= 0:
        print(f"mutation: invalid {ENV_JOBS_CAP}={raw!r} — falling back to "
              f"the default cap", file=sys.stderr)
        return None
    return max(1, value)


def jobs_cap() -> int:
    """基准 cap（knobs_disclosure 兼容语义）：env 合法正值优先，否则旧
    纯 CPU 公式；动态 D 封顶发生在 dynamic_default_jobs 的 min 里。"""
    env_cap = env_jobs_cap()
    return env_cap if env_cap is not None else static_jobs_cap()


def _fits(snapshot=None) -> "tuple[int, int]":
    if snapshot is not None:
        return perf.mutation_cap_fits(snapshot)
    return perf.mutation_cap_fits(perf.snapshot_cached())


def dynamic_default_jobs(jobs, snapshot=None) -> int:
    """默认/显式 jobs 的动态生效值（§SPEC-008 单源，纯快照零账本）。"""
    mem_fit, cpu_fit = _fits(snapshot)
    return perf.plan_job_width(jobs, min(mem_fit, cpu_fit), env_jobs_cap())


def dynamic_effective_jobs(jobs, snapshot=None) -> int:
    """真跑编排生效值（与 dynamic_default_jobs 同源；--jobs 1 恒 1）。"""
    return dynamic_default_jobs(jobs, snapshot)


def refine_reason(reason: "str | None", mem_fit: int, cpu_fit: int,
                  env_cap: "int | None") -> "str | None":
    """设计 v1 §5.3 原因码优先级（互斥、确定）：串行/单元原因优先不动；
    `jobs_cap`（显式请求被基准上限钳）按 env/mem/cpu 三者最紧细化——
    env 最紧（含平局）保持 `jobs_cap`，否则 CPU 维紧 → `load_budget`，
    内存维紧 → `memory_budget`。"""
    if reason in _PRIOR_REASON_CODES:
        return reason
    if reason != "jobs_cap":
        return reason
    if env_cap is not None and env_cap <= min(mem_fit, cpu_fit):
        return "jobs_cap"
    if cpu_fit < mem_fit:
        return "load_budget"
    return "memory_budget"


def disclosure_block(plan: dict) -> dict:
    """`h.disclosure()` 同形披露块（`_` 内部键不外泄）。dry-run 预览的
    fail 计划（如 granted=0）无租约，actual 以零持有/零等待如实填。"""
    if plan.get("decision") == "run":
        with perf.hold(plan) as h:
            return h.disclosure()
    clean = {k: v for k, v in plan.items() if not k.startswith("_")}
    return {"schema": perf.PERF_SCHEMA, "plan": copy.deepcopy(clean),
            "actual": {"granted": int((plan.get("effective") or {})
                                      .get("granted", 0)),
                       "peak_inflight": 0, "waited_ms": 0,
                       "replans": 0, "downgrades": 0, "upgrades": 0,
                       "engine_peak": 0}}


def pool_plan(units: int, *, timeout_s: int, project_root: str,
              dry_run: bool = False) -> dict:
    """mutation 池档计划（文件池与卡尺池共用口径）。"""
    request = {"entry": "mutation",
               "units": {"pool_worker": max(1, int(units))},
               "timeout_s": int(timeout_s),
               "project_root": str(project_root)}
    if dry_run:
        request["preview"] = True
    return perf.ask(request)


def serial_plan(*, timeout_s: int, project_root: str,
                dry_run: bool = False) -> dict:
    """mutation_serial 档计划（串行/显式 `--jobs 1`：1 份引擎包络，
    强制 k=1，一次完整命令只持一份外层租约）。"""
    request = {"entry": "mutation_serial", "units": {"engine": 1},
               "timeout_s": int(timeout_s), "project_root": str(project_root)}
    if dry_run:
        request["preview"] = True
    return perf.ask(request)


def preview_block(project_root: str, timeout_s: int, jobs) -> dict:
    """dry-run 预览披露块：与实跑同快照口径（`ask(preview=True)`）。"""
    from .executor import effective_jobs
    plan = pool_plan(effective_jobs(jobs), timeout_s=timeout_s,
                     project_root=project_root, dry_run=True)
    return disclosure_block(plan)


def budget_failure_payload(tool: str, exc: BaseException) -> dict:
    """预算失败具名信封数据（exit 1 / stdout 单 JSON / failures[0].reason
    = 对应短码；由各命令出口 emit）。"""
    code = "budget_unavailable" if isinstance(exc, BudgetUnavailableError) \
        else "budget_wait_timeout"
    return {"tool": tool, "ok": False,
            "summary": {"error": str(exc), code: True},
            "failures": [{"reason": code}]}


def _summary_targets(envelope: dict) -> "list[dict]":
    """披露落点：results[].summary（恒在）+ 多文件顶层 summary（在场才挂）。"""
    targets = []
    for r in envelope.get("results") or []:
        if isinstance(r, dict):
            targets.append(r.setdefault("summary", {}))
    top = envelope.get("summary")
    if isinstance(top, dict):
        targets.append(top)
    return targets


def attach_disclosure(summary: dict, block: dict) -> None:
    """summary["perf"] 只加不改（平铺既有键含义不变）。"""
    if block:
        summary.setdefault("perf", block)


def refine_summary_reasons(summary: dict, env_cap: "int | None",
                           fits: "tuple[int, int]") -> None:
    """summary 内 `jobs_cap` 原因细化（memory_budget/load_budget/jobs_cap，
    §5.3 优先级；串行/单元原因优先不动）。"""
    reason = summary.get("jobs_limit_reason")
    refined = refine_reason(reason, fits[0], fits[1], env_cap)
    if refined != reason:
        summary["jobs_limit_reason"] = refined


def attach_gate_disclosure(envelope: dict, block: dict, *,
                           env_cap: "int | None" = None,
                           fits: "tuple[int, int] | None" = None,
                           dynamic_bound: bool = False) -> None:
    """实跑信封装饰：results[].summary（+多文件顶层 summary）挂
    `summary.perf`，并按 §5.3 细化既有 `jobs_cap` 原因码（只加不改）；
    默认模式（`--jobs` 未显式）动态钳制原因落块内 `effective.reason`
    （T02：旧键零增量契约，`jobs_limit_reason` 不落）。"""
    if not block:
        return
    for summary in _summary_targets(envelope):
        attach_disclosure(summary, block)
        if fits is not None:
            refine_summary_reasons(summary, env_cap, fits)
    if dynamic_bound and fits is not None:
        eff = (block.get("plan") or {}).get("effective") or {}
        if eff.get("reason") is None:
            eff["reason"] = refine_reason("jobs_cap", fits[0], fits[1],
                                          env_cap)


def decorate_dry_run(envelope: dict, *, project_root: str, timeout_s: int,
                     jobs) -> dict:
    """dry-run 信封装饰（§SPEC-011）：`ask(preview=True)` 零租约零文件；
    `summary.perf` + `execution_plan["perf"]` + `execution_plan_meta["perf"]`
    （meta 顶层，不进 partitions/extra，不污染 plan_id 与
    unclassified_fields——两个字典在 `_plan_meta` 之后追加）。"""
    block = preview_block(project_root, timeout_s, jobs)
    for summary in _summary_targets(envelope):
        attach_disclosure(summary, block)
        plan_view = summary.get("execution_plan")
        if isinstance(plan_view, dict):
            plan_view.setdefault("perf", block)
        meta = summary.get("execution_plan_meta")
        if isinstance(meta, dict):
            meta.setdefault("perf", block)
        fits_default = fits_or_none()
        if fits_default is not None:
            refine_summary_reasons(summary, env_jobs_cap(), fits_default)
    return envelope


def fits_or_none() -> "tuple[int, int] | None":
    try:
        return _fits()
    except Exception:  # noqa: BLE001 — 披露细化失败不阻断主流程
        return None


class _NullGate:
    """卡尺并行面（自持卡尺池租约）的空 gate——不重复扣账。"""

    def disclosure(self) -> dict:
        return {}


def serial_run_gate(project_root: str, timeout_s: int, dry_run: bool,
                    is_caliper: bool):
    """串行面租约 gate：真串行（`--mutation`/`--lines` 显式 1/显式
    `--jobs 1`）持 `mutation_serial` 档租约（预算 fail 计划在 hold 进入
    时抛具名错误，绝不无账降级串行）；卡尺并行面由卡尺池租约覆盖
    （一次完整命令只持一份外层租约）；dry-run 走 preview（零账本）。"""
    if is_caliper:
        return _NullGate()
    plan = serial_plan(timeout_s=timeout_s, project_root=project_root,
                       dry_run=dry_run)
    if dry_run:
        return _PreviewGate(plan)
    return perf.hold(plan)


class _PreviewGate:
    """preview fail 计划的只读 gate（hold 不进场，actual 零持有）。"""

    def __init__(self, plan: dict):
        self._block = disclosure_block(plan)

    def disclosure(self) -> dict:
        return self._block

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def caliper_dispatch(payloads, factory, fn, jobs_eff: int, n_slices: int,
                     timeout_s: int, project_root: str) -> list:
    """卡尺池：mutation 池档 ask + hold + `h.pool`/`h.dispatch`（池容量
    与在飞上限消费计划；真池注入 worker initializer，替身工厂只传
    `max_workers`；预算 fail 在 hold 进入时抛具名错误）。"""
    plan = pool_plan(min(int(jobs_eff), int(n_slices)),
                     timeout_s=timeout_s, project_root=str(project_root))
    with perf.hold(plan) as h:
        with h.pool(factory) as pool:
            return h.dispatch(pool, fn, payloads)


def refine_jobs_reason(reason: "str | None") -> "str | None":
    """jobs_cap 原因细化入口（fits 经快照现读；串行/单元原因原样）。"""
    if reason != "jobs_cap":
        return reason
    mem_fit, cpu_fit = fits_or_none() or (0, 0)
    return refine_reason(reason, mem_fit, cpu_fit, env_jobs_cap())
