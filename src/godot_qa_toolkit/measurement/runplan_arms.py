"""measure run 双臂与分片扇出经 runplan 原生并发调度的域适配器。"""

from __future__ import annotations

import threading

from godot_qa_toolkit.gutexec import RunResult


class ArmsParallelAdapter:
    """`arms_parallel=True` 两臂由 runplan 并发调度的 ProbeSinkAdapter。"""

    def __init__(self, run_gut, run_gherkin, **kw):
        self.run_gut = run_gut
        self.run_gherkin = run_gherkin
        self.kw = dict(kw)
        self.lock = threading.Lock()
        self.results: dict[str, dict] = {}

    def prepare_wave(self, request, plan) -> dict:
        return {"arm_results": self.results}

    def run_leg(self, request, leg, wave, timeout_s: int) -> RunResult:
        unit = str(leg.units[0])
        if unit == "gut_full_arm":
            out = self.run_gut("gut_full", root=self.kw["root"],
                               recipe=self.kw["recipe"], **self.kw["arm_kw"])
        elif unit == "gherkin_arm":
            out = self.run_gherkin(
                root=self.kw["root"], recipe=self.kw["recipe"],
                gherkin_keys=self.kw["gherkin_keys"],
                gherkin_shards=self.kw["gherkin_shards"],
                arms_parallel=True,
                gherkin_adaptive=self.kw["gherkin_adaptive"],
                shadow_instrument=self.kw["gh_shadow"],
                arm_kwargs=self.kw["arm_kwargs"])
        else:
            raise ValueError(f"unknown arm unit: {unit}")
        with self.lock:
            wave.setdefault("arm_results", {})[unit] = out
        return RunResult(status="passed", rc=0, stdout="", stderr="", tail="")

    def collect_wave(self, request, wave, results) -> dict:
        return {"domain_evidence": {"arms": dict(wave.get("arm_results") or {})}}


class ArmShardMap:
    """`_arm_fanout` 各分片经 runplan 并发调度时的线程安全结果收集。"""

    def __init__(self, runner):
        self.runner = runner
        self.lock = threading.Lock()
        self.results: dict[tuple, dict] = {}

    def cold_batch_runner(self, request, scripts, pre_run_hook_res=None):
        key = tuple(scripts)
        found = self.runner(key, int(request.timeout_s))
        with self.lock:
            self.results[key] = found
        return RunResult(status="passed", rc=0, stdout="", stderr="", tail="")


__all__ = ["ArmShardMap", "ArmsParallelAdapter"]
