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


def arms_parallel_run_options():
    """`execute_arms` 双臂并发 `RunOptions` 单源（供执行与 `plan_run` 断言共用）。"""
    from godot_qa_toolkit import runplan
    # measured_perf_cap 固定 2，避免 measure_run 首计价单位 gut_shard 把双臂钳成串行。
    return runplan.RunOptions(
        channel="cold", parallelism=2, num_batches=2,
        explicit_batch_sizes=(1, 1), bail=False,
        perf_entry="measure_run", measured_perf_cap=2)


def arm_fanout_run_options(eff_width: int, n_units: int,
                           timeout_s: int, reps: int):
    """`_arm_fanout` 分片扇出 `RunOptions` 单源（供执行与 `plan_run` 断言共用）。"""
    from godot_qa_toolkit import runplan
    # 显式总预算覆盖「波数 × reps × 单 rep 超时 + 余量」，并发按目标 eff_width 不被 gut_shard 错钳。
    waves = -(-int(n_units) // max(1, int(eff_width)))
    budget = max(60, int(timeout_s) * max(1, int(reps)) * max(1, waves) + 60)
    return runplan.RunOptions(
        channel="cold", parallelism=int(eff_width), bail=False,
        perf_entry="measure_run", measured_perf_cap=int(eff_width),
        explicit_batch_sizes=tuple(1 for _ in range(int(n_units))),
        renew_budget_s=budget)


__all__ = ["ArmShardMap", "ArmsParallelAdapter",
           "arm_fanout_run_options", "arms_parallel_run_options"]
