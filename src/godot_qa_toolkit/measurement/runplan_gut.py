"""measure run / 懒基线的 GUT 执行经 runplan 编排的公共薄适配。

业务调用方注入自身已有的 `_run_one_gut` 拉起 callable 与参数，本模块
构造 RunSpec/RunOptions 并调用 `runplan.execute_run`（经 `RunAdapters`
的 `cold_batch_runner` 缝执行），把原始 CompletedProcess 与窗口元信息
原样投影回调用方，保持探针、XDG、leg_cap 与报告语义零变化。
"""

from __future__ import annotations

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import RunResult


def nested_perf_plan() -> dict:
    return {"decision": "run", "run": {"engine_slots": 1},
            "effective": {"now": 1, "granted": 1},
            "telemetry": {"mem_total_mib": 131072,
                          "mem_available_mib": 120000, "cores": 64},
            "_perf_lease": {"id": "measure_nested_window"}}


def roomy_machine_snapshot() -> dict:
    return {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}


def run_gut_via_runplan(project_root, args: list[str], timeout_s: int,
                        runner, *, env=None, gate_root=None) -> tuple:
    """经 `runplan.execute_run` 执行一次非插桩/探针 GUT 腿，返回 `(r, w)`。"""
    holder: dict = {}

    def _cold_batch_runner(request, scripts, pre_run_hook_res=None, **kw):
        kw = {}
        if env is not None:
            kw["env"] = env
        if gate_root is not None:
            kw["gate_root"] = gate_root
        r, w = runner(project_root, list(args), timeout_s, **kw)
        holder["r"], holder["w"] = r, w
        rc = getattr(r, "returncode", 1)
        return RunResult(
            status="passed" if rc == 0 else "failed_tests", rc=rc,
            tail=(getattr(r, "stdout", "") or "")[-2000:],
            stderr=(getattr(r, "stderr", "") or "")[-2000:])

    spec = runplan.RunSpec(
        kind=runplan.RunKind.GUT_ASSERT, units=tuple(args or ("gut",)),
        project_root=str(project_root))
    opts = runplan.RunOptions(channel="cold", parallelism=1, bail=False)
    runplan.execute_run(
        spec, opts, timeout_s=timeout_s, project_root=str(project_root),
        adapters=runplan.RunAdapters(cold_batch_runner=_cold_batch_runner),
        machine_snapshot=roomy_machine_snapshot(),
        perf_plan=nested_perf_plan())
    return holder.get("r"), holder.get("w")


__all__ = ["nested_perf_plan", "roomy_machine_snapshot", "run_gut_via_runplan"]
