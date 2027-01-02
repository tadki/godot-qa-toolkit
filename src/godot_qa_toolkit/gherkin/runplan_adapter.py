"""Gherkin 公开执行腿适配器：把现有 headless GUT 拉起原语注入 runplan。

业务入口只负责组装 RunSpec/RunOptions 与投影 RunObservation；跑法决策、
预算持有与波次收集由 runplan 承担。领域拉起 callable 由调用方按模块内
公开/本地绑定注入，避免 runplan 或适配器反向 import 业务私有名。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class GherkinHeadlessAdapter:
    """符合 GherkinSuiteAdapter 协议的单波次 GUT 套件适配器。"""

    root: Any
    spawn: Callable
    raw_spawn: Callable
    iso: Callable
    gate: Any
    cmd: Callable
    gate_wait: Callable
    argv: list[str]

    def prepare_wave(self, request, plan) -> dict:
        return {"argv": list(request.context.get("argv") or self.argv)}

    def run_leg(self, request, leg, wave, timeout_s: int) -> dict:
        r = self.spawn(
            self.root, timeout_s, list(wave["argv"]),
            iso=self.iso, gate=self.gate, spawn=self.raw_spawn,
            cmd=self.cmd, gate_wait=self.gate_wait)
        ev = {"stdout": getattr(r, "stdout", "") or "",
              "stderr": getattr(r, "stderr", "") or "",
              "rc": getattr(r, "returncode", 1)}
        wave["gherkin_headless"] = ev
        return {"status": "passed" if ev["rc"] == 0 else "failed_tests",
                "rc": ev["rc"], "tail": ev["stdout"][-2000:],
                "stdout": ev["stdout"], "stderr": ev["stderr"]}

    def collect_wave(self, request, wave, results: list) -> dict:
        return {"domain_evidence": dict(wave.get("gherkin_headless") or {})}


def run_gherkin_headless(request, options, *, spawn, raw_spawn, iso, gate, cmd,
                         gate_wait, argv, timeout_s=None, project_root=None,
                         perf_plan=None) -> dict:
    """经 `runplan.execute_run` 真跑一次 Gherkin headless 腿并投影 stdout/rc。"""
    from godot_qa_toolkit import runplan

    adapter = GherkinHeadlessAdapter(
        request.project_root or project_root, spawn, raw_spawn, iso, gate, cmd,
        gate_wait, list(argv))
    obs = runplan.execute_run(
        request, options, timeout_s=timeout_s,
        project_root=str(request.project_root or project_root),
        adapters=runplan.RunAdapters(gherkin_suite=adapter),
        perf_plan=perf_plan)
    ev = obs.domain_evidence or {}
    return {"stdout": ev.get("stdout", ""), "stderr": ev.get("stderr", ""),
            "rc": ev.get("rc", 1), "observation": obs}


def nested_perf_plan() -> dict:
    """外层 gherkin_perf_entry 已持真实租约时给 runplan 的嵌套窗口计划。"""
    return {"decision": "run", "run": {"engine_slots": 1},
            "effective": {"now": 1, "granted": 1},
            "telemetry": {"mem_total_mib": 131072, "mem_available_mib": 120000,
                          "cores": 64},
            "_perf_lease": {"id": "gherkin_nested_window"}}


def roomy_machine_snapshot() -> dict:
    """嵌套窗口下的确定性机器快照（外层 perf 已钳住 1 路引擎）。"""
    return {"sampled_at": 0.0, "mem_total_mib": 131072,
            "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 64}


__all__ = ["GherkinHeadlessAdapter", "nested_perf_plan",
           "roomy_machine_snapshot", "run_gherkin_headless"]
