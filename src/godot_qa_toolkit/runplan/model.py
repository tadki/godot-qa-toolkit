"""runplan 公共数据模型与具名异常（只依赖标准库，零业务包 import）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class RunPlanError(Exception):
    """runplan 具名策略/执行错误：``reason_code`` 稳定可机读，不裸抛通用 ValueError。"""

    def __init__(self, reason_code: str, detail: str = "") -> None:
        self.reason_code = str(reason_code)
        self.detail = str(detail)
        msg = f"{self.reason_code}: {self.detail}" if self.detail else self.reason_code
        super().__init__(msg)


class RunKind(str, Enum):
    GUT_ASSERT = "gut_assert"
    GUT_PROBE = "gut_probe"
    GUT_FLAGS_PROBE = "gut_flags_probe"
    GHERKIN_ASSERT = "gherkin_assert"
    GHERKIN_PROBE = "gherkin_probe"
    GHERKIN_DIAG_TIMING = "gherkin_diag_timing"
    CODE_MUTATION = "code_mutation"
    GHERKIN_IR_MUTATION = "gherkin_ir_mutation"
    ENGINE_PREFLIGHT = "engine_preflight"


GUT_KINDS = frozenset({
    RunKind.GUT_ASSERT, RunKind.GUT_PROBE, RunKind.GUT_FLAGS_PROBE,
})
MUTATION_KINDS = frozenset({RunKind.CODE_MUTATION})
GHERKIN_KINDS = frozenset({
    RunKind.GHERKIN_ASSERT, RunKind.GHERKIN_PROBE,
    RunKind.GHERKIN_DIAG_TIMING, RunKind.GHERKIN_IR_MUTATION,
})
PROBE_KINDS = frozenset({
    RunKind.GUT_PROBE, RunKind.GUT_FLAGS_PROBE, RunKind.GHERKIN_PROBE,
})

VALID_CHANNELS = frozenset({"auto", "cold", "resident", "worker"})
VALID_ISOLATIONS = frozenset({
    "auto", "per_batch_user", "per_unit_user", "slot_env", "fresh", "hardlink_cow",
})


@dataclass
class DataNeeds:
    need_assertions: bool = True
    need_csv_reads: bool = False
    probe_mode: str = "none"
    causal: bool = False
    need_r1_reconcile: bool = False
    need_killer_evidence: bool = False


@dataclass
class RunSpec:
    """调用方声明「跑什么、要什么数据」与硬约束上下文（不含怎么跑）。"""

    kind: RunKind | str
    units: tuple[str, ...] | list[str] = ()
    data_needs: DataNeeds = field(default_factory=DataNeeds)
    project_root: str = ""
    gut_dirs: tuple[str, ...] | list[str] = ()
    recurse: bool | None = None
    leg_role: str = "test"
    autoload_target: bool = False
    gut_domain_target: bool = False
    closure_scene_cached: bool = False
    closure_autoload: bool = False
    hook_intents: tuple[str, ...] | list[str] = ()
    mutates_workspace_inplace: bool = False
    context: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        try:
            self.kind = RunKind(self.kind)
        except ValueError as exc:
            raise RunPlanError("invalid_kind", f"unsupported RunKind {self.kind!r}") from exc
        if self.data_needs.probe_mode not in ("none", "flags", "attr"):
            raise RunPlanError(
                "invalid_probe_mode",
                f"probe_mode must be none/flags/attr, got {self.data_needs.probe_mode!r}")
        self.units = tuple(str(u) for u in self.units)
        self.gut_dirs = tuple(str(d) for d in self.gut_dirs)
        self.hook_intents = tuple(str(h) for h in self.hook_intents)


@dataclass
class RunOptions:
    """显式覆盖项：全部字段默认 ``None``（``None`` = 自动，显式参数优先于 env 与默认）。"""

    channel: str | None = None
    parallelism: int | None = None
    num_batches: int | None = None
    batch_size: int | None = None
    gherkin_num_batches: int | None = None
    isolation: str | None = None
    bail: bool | None = None
    reps: int | None = None
    adaptive_reps: bool | None = None
    timeout_s: int | None = None
    timeout_factor: float | None = None
    renew_budget_s: int | None = None
    arms_parallel: bool | None = None
    mutation_scheme: str | None = None
    env_cap: int | None = None
    selector: str | None = None
    perf_entry: str | None = None
    mutants_per_process: int | None = None
    measured_perf_cap: int | None = None
    explicit_batch_sizes: tuple | None = None
    measured_params: dict | None = None


@dataclass
class PlannedLeg:
    leg_id: str
    group_id: str
    channel: str
    kind: str
    units: list[str]
    entry_script: str
    argv_face: dict
    hooks: str
    env_spec: dict
    timeout_s: int
    bail: bool
    reps: int
    pre_steps: list[str] = field(default_factory=list)
    exec_scheme: str = ""


@dataclass
class ExecutionPlan:
    kind: str
    requested: dict = field(default_factory=dict)
    effective: dict = field(default_factory=dict)
    reasons: list[dict] = field(default_factory=list)
    legs: list[PlannedLeg] = field(default_factory=list)
    budget: dict = field(default_factory=dict)
    timing_shape: dict = field(default_factory=dict)
    perf_request: dict = field(default_factory=dict)
    plan_schema: str = "gqt-runplan/1"

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class RunObservation:
    """执行后统一观测包。

    - ``verdicts`` 是 ``failed_pairs`` 与适配器判定合并的映射（键
      ``<script_res>::<test_name>``）；内建 GUT 腿不枚举绿项，绿项从
      ``leg_reports[].stdout`` 或适配器判定获取。
    - ``verdict_summary.passed/failed`` 为**单元（脚本）级**计数；测试级
      计数以 ``test_counts``（与 ``leg_reports`` 计数）为准。
    - ``leg_reports``：逐腿完整执行证据（含未截断 ``stdout``，JSON 可序列化）。
    - ``harvest_dir``：CSV 收割保留目录（返回后日志仍在磁盘；调用方经
      ``runplan.cleanup_harvest_dir`` 清理）。
    """

    execution_state: str = "completed"
    verdict_summary: dict = field(default_factory=dict)
    probe_state: str = "not_requested"
    executed_scripts: list[str] = field(default_factory=list)
    not_run: list[dict] = field(default_factory=list)
    dropped_unloadable: list[str] = field(default_factory=list)
    verdicts: dict[str, dict] = field(default_factory=dict)
    failed_pairs: list[tuple[str, str]] = field(default_factory=list)
    failing_tests: list[str] = field(default_factory=list)
    test_counts: dict = field(default_factory=dict)
    probe_facts: dict | None = None
    csv_log_paths: list[str] = field(default_factory=list)
    csv_completed_scripts: list[str] = field(default_factory=list)
    domain_evidence: dict = field(default_factory=dict)
    diagnostics: list = field(default_factory=list)
    perf: dict = field(default_factory=dict)
    plan_echo: dict = field(default_factory=dict)
    timing_meta: list[dict] = field(default_factory=list)
    leg_reports: list[dict] = field(default_factory=list)
    harvest_dir: str = ""
    resident_session_reopens: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


__all__ = [
    "DataNeeds", "ExecutionPlan", "GHERKIN_KINDS", "GUT_KINDS",
    "MUTATION_KINDS", "PlannedLeg", "PROBE_KINDS", "RunKind", "RunObservation",
    "RunOptions", "RunPlanError", "RunSpec", "VALID_CHANNELS", "VALID_ISOLATIONS",
]
