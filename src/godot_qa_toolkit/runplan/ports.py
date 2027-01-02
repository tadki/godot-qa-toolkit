"""runplan 领域适配器 Protocol 与依赖注入容器（编译期只依赖接口，零业务 import）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class ProbeSinkAdapter(Protocol):
    """插桩/行探针域适配器：模板与钩子准备 + 波次结束后一次性读回 sink。"""

    def prepare_wave(self, request: Any, plan: Any) -> dict: ...
    def run_leg(self, request: Any, leg: Any, wave: dict, timeout_s: int) -> Any: ...
    def collect_wave(self, request: Any, wave: dict, results: list) -> dict: ...


class GherkinSuiteAdapter(Protocol):
    """Gherkin suite 域适配器：组编译/合并预检/replay/R1–R5 对账与腿执行。"""

    def prepare_wave(self, request: Any, plan: Any) -> dict: ...
    def run_leg(self, request: Any, leg: Any, wave: dict, timeout_s: int) -> Any: ...
    def collect_wave(self, request: Any, wave: dict, results: list) -> dict: ...


class MutationProtocolAdapter(Protocol):
    """代码变异协议适配器：注入/beacon 或 worker 执行与原始证据归集。"""

    def prepare_wave(self, request: Any, plan: Any) -> dict: ...
    def run_leg(self, request: Any, leg: Any, wave: dict, timeout_s: int) -> Any: ...
    def collect_wave(self, request: Any, wave: dict, results: list) -> dict: ...


@dataclass
class RunAdapters:
    """依赖注入容器：领域适配器 + 可选执行/预算/时钟接缝（测试与真机共用）。

    内建 GUT 路径接缝（全部为普通可调用对象，测试零 monkeypatch）：
    - ``cold_batch_runner(request, scripts, pre_run_hook_res=...) -> RunResult``；
    - ``session_factory(project_root, slot_root, leg_timeout_s, env_extra, allow_bail, godot_bin) -> session``
      （``slot_root`` 为 runplan 建好的真实槽工作区；会话组内跨腿复用）；
    - ``spawn`` / ``command`` / ``project_path`` / ``gate``：透传 ``RunRequest`` 引擎接缝；
    - ``hold_factory(plan_dict)`` / ``perf_plan_provider(entry, req, snapshot)``：预算注入；
    - ``clock()``：单调时钟；``on_unit_complete(unit, meta)``：ETA 完成事件预留回调
      （``meta`` 含 ``leg_id``/``channel``/``elapsed_s``/``parallelism``/``batch_size``/``bail``）。

    领域适配器协议边界（N6）：
    - ``run_leg(request, leg, wave, timeout_s)`` 可能被并发调用；适配器写共享
      ``wave`` 时自行负责同步（建议只写自有键）。
    - ``leg.hooks`` / ``leg.pre_steps`` 在领域适配器腿上**不由内建执行器代**
      （内建执行器只在冷/常驻腿挂 test_mark/pre-hook；适配器经
      ``prepare_wave`` 返回的 ``pre_run_hook_res``/``leg_hooks`` 自理）。
    - ``collect_wave`` 调用前，``wave["leg_records"]`` 为结构化腿记录列表
      （每项含 ``leg``/``results``/``partial_results``/``not_run``/
      ``confirmed_partial``/``csv_*``/``adapter_extras``）。
    - ``run_leg`` 返回 dict 时的非 ``RunResult`` 键（``verdicts``/``durations``/
      证据等）不丢失：腿级 extras 先合并进领域证据，波级 ``collect_wave``
      返回值覆盖同名键。
    - ``leg.reps`` 随 ``PlannedLeg`` 透传给适配器腿；**由适配器负责按
      ``leg.reps`` 执行**（内建冷/常驻腿由 ``policy`` 固定 ``reps=1``）。
    """

    probe_sink: Any = None
    gherkin_suite: Any = None
    mutation_protocol: Any = None
    preflight: Any = None
    cold_batch_runner: Any = None
    session_factory: Any = None
    hold_factory: Any = None
    perf_plan_provider: Any = None
    clock: Any = None
    spawn: Any = None
    command: Any = None
    project_path: Any = None
    gate: Any = None
    on_unit_complete: Any = None


__all__ = [
    "GherkinSuiteAdapter", "MutationProtocolAdapter", "ProbeSinkAdapter",
    "RunAdapters",
]
