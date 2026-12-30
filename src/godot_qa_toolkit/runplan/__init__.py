"""runplan — 统一跑法决策与调度顶层包（U1 内核；仅依赖标准库与 gutexec）。"""

from __future__ import annotations

import shutil

from godot_qa_toolkit.runplan.model import (
    DataNeeds, ExecutionPlan, PlannedLeg, RunKind, RunObservation, RunOptions,
    RunPlanError, RunSpec,
)
from godot_qa_toolkit.runplan.policy import auto_num_batches, build_plan, split_balanced
from godot_qa_toolkit.runplan.executor import execute_run as _execute_impl
from godot_qa_toolkit.runplan.ports import (
    GherkinSuiteAdapter, MutationProtocolAdapter, ProbeSinkAdapter, RunAdapters,
)


def plan_run(request, options=None, *, timeout_s: int = 600,
             renew_budget_s: int | None = None,
             machine_snapshot: dict | None = None,
             perf_plan: dict | None = None, adapters=None,
             env: dict | None = None, clock=None) -> ExecutionPlan:
    """纯跑法决策：不拉引擎、不写文件、不持租约；``env=None`` 只读当前进程 env 快照。"""
    return build_plan(
        request, options, timeout_s=timeout_s, renew_budget_s=renew_budget_s,
        machine_snapshot=machine_snapshot, perf_plan=perf_plan,
        adapters=adapters, env=env, clock=clock)


def execute_run(request, options=None, *, timeout_s: int | None = 600,
                renew_budget_s: int | None = None, project_root: str | None = None,
                adapters=None, godot_bin: str | None = None,
                machine_snapshot: dict | None = None,
                perf_plan: dict | None = None, env: dict | None = None,
                on_unit_complete=None, leg_checkpoint=None) -> RunObservation:
    """一站式执行入口：预算申请持有 → plan_run → 按 effective 调度与补跑 → 观测归一。"""
    return _execute_impl(
        request, options, timeout_s=timeout_s, renew_budget_s=renew_budget_s,
        project_root=project_root, adapters=adapters, godot_bin=godot_bin,
        machine_snapshot=machine_snapshot, perf_plan=perf_plan, env=env,
        on_unit_complete=on_unit_complete, leg_checkpoint=leg_checkpoint)


def cleanup_harvest_dir(harvest_dir: str) -> None:
    """N1：清理 ``execute_run`` 返回的 ``RunObservation.harvest_dir``。

    收割 CSV 日志在返回后仍保留在磁盘上（供调用方收割/对账）；调用完毕
    后经本函数显式清理，目录（含全部腿日志）随之移除。
    """
    shutil.rmtree(harvest_dir, ignore_errors=True)


__all__ = [
    "DataNeeds", "ExecutionPlan", "GherkinSuiteAdapter",
    "MutationProtocolAdapter", "PlannedLeg", "ProbeSinkAdapter", "RunAdapters",
    "RunKind", "RunObservation", "RunOptions", "RunPlanError", "RunSpec",
    "auto_num_batches", "cleanup_harvest_dir", "execute_run", "plan_run",
    "split_balanced",
]
