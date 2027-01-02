"""gutexec 接口类型（SEE-1679 M3 定案接口面）。

``Workspace`` / ``Selection`` / ``RunRequest`` / ``RunResult`` / ``LegSpec`` /
``RoutePolicy`` / ``EquivalenceGate`` / ``LegsResult`` 是执行层的标准输入
输出形态（计划 §二 定案字段集）：

- 输入 ``RunRequest``（工作区、选面、超时、环境、插桩钩子、隔离）；
- 输出 ``RunResult``（状态、退出码、通过失败数、失败用例名、输出、耗时、
  通道、执行账）；
- 三个入口：``run_once``（冷通道）、``open_session``（常驻会话）、
  ``run_legs``（带路由与等价门）；
- 硬性路由规则（接口断言）：带插桩钩子（``pre_run_scripts`` /
  ``extra_argv`` 非空）的腿**拒绝常驻 backend，fail-loud**——flusher 的
  排空挂在 NOTIFICATION_PREDELETE，常驻进程腿间不析构，插桩腿只能走冷通道。

错误族沿用搬移前的具名异常（同一类对象，非新层级）＋六个接口级具名错误：
- ``BinaryConfigError``（engine）——二进制配置/不可启动；
- ``IsolationProvisionError``（engine）——一次性 user:// 目录建不出；
- ``SlotProvisionError``（workspace）——影子槽制备/导入缓存缺失；
- ``InstrumentedLegColdOnlyError``——插桩腿拒绝常驻（fail-loud）；
- ``ResidentUnsupportedRequestError``——常驻进程不可承载的请求字段；
- ``WorkspaceMismatchError``——注入会话与目标工作区不一致；
- ``UnknownIsolationModeError``——isolation 取值不在契约内；
- ``ColdSelectionUnsupportedError``——冷通道不可表达的选面（多脚本精确面
  / full 审计面降递归）。
- ``ResidentSlotRequiredError``——常驻会话只允许在槽工作区上开。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .engine import BinaryConfigError, IsolationProvisionError  # noqa: F401
from .parse import GUT_SCRIPT_RES_PATH
from .workspace import SlotProvisionError, Workspace  # noqa: F401


class InstrumentedLegColdOnlyError(RuntimeError):
    """带插桩钩子（pre_run_scripts / extra_argv）的腿拒绝常驻 backend。

    定案硬规则（§二 硬性路由规则）：插桩 sink 依赖进程退出时排空
    （NOTIFICATION_PREDELETE），常驻进程腿间不析构——插桩腿只允许冷通道，
    拒绝必须响亮，不得静默改道。"""


class ResidentSlotRequiredError(RuntimeError):
    """常驻会话只允许在槽工作区上开（宿主脚本与会合目录必须写进项目树）。"""


class UnknownIsolationModeError(RuntimeError):
    """isolation 取值不在已定契约内（None=继承宿主 env；"fresh"=一次性
    HOME/XDG/TMPDIR、退出即毁、禁止用于需要事后读盘的腿）。"""


class ResidentUnsupportedRequestError(RuntimeError):
    """常驻进程不支持的请求字段（fail-loud，不静默降级）。

    常驻会话 spawn 一次：引擎 env / 隔离形态 / 宿主脚本在 spawn 时定死，
    不能逐腿改写。消息具名指认字段与出路（open_session 会话级注入或
    改走冷通道）。"""


class WorkspaceMismatchError(RuntimeError):
    """注入的常驻会话与目标工作区不一致（禁止在错误槽上执行腿）。"""


class ColdSelectionUnsupportedError(RuntimeError):
    """冷通道（GUT gut_cmdln）无法表达的选面，必须 fail-loud。

    冷 argv 只有目录面 / ``-gselect`` 词干 / full 审计面三种词汇：
    ``-gtest`` 会在装满收集后仍全量跑（GUT 9.6 实测 251 scripts/2718
    tests），不能作文件级子集——多脚本精确面只能在常驻直驱（``add_script``）
    上表达；full 审计面的递归是单源契约，降为非递归会静默收集 0 脚本
    （SEE-1623 H1）。静默跑整个 ``res://tests/`` 属禁止的降级。"""


@dataclass
class Selection:
    """执行选面（冷 argv 与常驻 req 的共同投影源，计划 §二 定案）。

    两侧逐组合要么跑同一集合，要么冷通道具名拒绝
    （``ColdSelectionUnsupportedError``）——不留静默分歧。

    - ``tests_glob=None``：full 审计面。冷通道恒递归（单源契约，SEE-1623
      H1）；常驻 ``tests_recurse=None`` 时经既有单源解析恒 ``True``。
    - ``tests_glob`` 以 ``.gd`` 结尾：单脚本精确面。冷通道走
      ``-gselect=<词干>``（GUT 按 basename 过滤收集结果，工程内同名词干
      唯一时与常驻 ``add_script`` 逐位一致）；常驻走 ``add_script`` 精确。
    - 其余：显式目录面。递归策略：``recurse=None`` 时两侧同源随项目根
      ``.gutconfig.json#include_subdirs``（缺失/非法回退 false，SEE-1627）；
      ``recurse=True`` 两侧强制递归（冷通道 ``-ginclude_subdirs`` 旗标 >
      项目配置）；``recurse=False`` 时常驻非递归（``tests_recurse=False``），
      **冷通道具名拒绝**——GUT 9.6 选项优先级为命令行 > ``.gutconfig`` >
      缺省且无强制关闭旗标，配置开 true 的项目（KOL）会跑出递归集合。
    - ``scripts``：精确脚本清单（常驻 ``add_script`` 逐脚本精确面，权威
      选面——非空时 ``tests_glob`` 两侧都不消费）。冷通道：单脚本按
      ``-gselect`` 词干投影；**多脚本精确面 GUT gut_cmdln 不可表达**
      （``-gtest`` 装满收集后仍全量跑，GUT 9.6 实测 251 scripts/2718
      tests）→ 具名拒绝，绝不静默跑整个 ``res://tests/``。
    - ``recurse``：显式递归策略覆盖（语义见上；``None`` = 两侧同源随
      项目配置 / 面缺省）。
    """

    tests_glob: str | None = None
    scripts: tuple[str, ...] = ()
    recurse: bool | None = None


@dataclass
class RunRequest:
    """一次 GUT 执行请求（计划 §二 定案字段集）。

    ``spawn`` / ``command`` / ``project_path`` / ``gate`` 是接缝注入口：
    缺省取 ``engine`` 的权威对象；M3 的唯一既有消费者（``runner._run_gut_on_project``
    的 3 参外壳）传入其模块命名空间在调用时读到的绑定，使旧命名空间动态
    补丁（``runner.spawn_godot`` 等）继续命中。
    """

    project_root: str
    timeout_s: int = 600
    selection: Selection = field(default_factory=Selection)
    env_extra: dict | None = None
    pre_run_scripts: tuple[Callable, ...] = ()
    extra_argv: tuple[str, ...] = ()
    # 原样 GUT 参数通道（SEE-1705 M7 建图腿）：非 None 时 selection 不消费，
    # 该参数列表按调用方给定的次序原样落在 `-gexit` 之前；同时跳过标准入口
    # 的导入缓存前置与 GUT 入口脚本存在性前置（原样语义——前置归调用方：
    # 建图原语 _run_one_gut 自带 GUT 缺失的领域错误，且不新增导入缓存前置）。
    # env 同样原样透传（None = 继承进程 env，与 spawn 的 env 形态逐字节一致）。
    raw_gut_args: tuple[str, ...] | None = None
    isolation: str | None = None
    gate_root: str | None = None
    label: str | None = None
    workspace: "Workspace | None" = None
    script: str = GUT_SCRIPT_RES_PATH
    # 超时语义开关（缺省 False = 标准入口：timeout 映射为 RunResult.status，
    # rc=None；True = TimeoutExpired 原样上抛——runner 旧外壳经此保持既有
    # 异常契约，行为逐位不变）。
    raise_on_timeout: bool = False
    # SEE-1806 批 6：非插桩运行的「当前测试」标记（缺省关闭；关闭时
    # argv 与工程树逐字节不变）。开启的调用点只有 gutrun 冷/常驻分片
    # 与 gherkin run/suite_dir；mutation、mutate、validator、measurement
    # 对照腿不开。
    mark_current_test: bool = False
    spawn: Callable | None = None
    command: Callable | None = None
    project_path: Callable | None = None
    gate: type | None = None
    # B06c U1 独立冷批精确面与结构化单 pre-hook：默认空值与 Selection 27 格
    # 投影零交集；非空时走 -gdir= -gtest=<完整 res:// 路径列表> 精确批通道。
    script_batch: tuple[str, ...] = ()
    pre_run_hook_res: str | None = None


@dataclass
class RunResult:
    """一次 GUT 执行的结果（计划 §二 定案字段集）。

    ``rc`` / ``tail`` 与旧 ``_run_gut_on_project`` 的 ``(rc, tail)`` 逐位
    一致；``status`` ∈ {passed, failed, launch_error, not_run, timeout,
    run_error, gate_wait_timeout}——``not_run`` = rc=0 且无 GUT 测试流证据（判定面 fail-close
    同一证据判据）；``timeout`` = 腿超时（``rc=None``：超时无权威退出码；
    旧外壳经 ``raise_on_timeout=True`` 保持 ``TimeoutExpired`` 上抛语义）；
    ``run_error`` = 常驻腿致命/哈希门/位点级编译拒绝。
    ``pass_count`` / ``fail_count`` / ``tests_ran`` 只有权威计数源才填充：
    常驻腿来自结构化回报；冷通道来自 GUT Run Summary 的 ``Totals`` 块
    （``parse.parse_gut_totals`` 单源）——汇总块缺席（拉起失败/截断/没跑）
    时三键 ``None``（无权威源，如实缺席，不得以文本猜测冒充计数，evidence
    带 ``summary_present`` 供机器对账）。
    """

    status: str
    rc: int | None
    tail: str
    stdout: str = ""
    stderr: str = ""
    elapsed_s: float = 0.0
    transport: str = "cold"
    source: str = "text"
    tests_ran: int | None = None
    pass_count: int | None = None
    fail_count: int | None = None
    failing_tests: list[str] = field(default_factory=list)
    failing_pairs: list[tuple[str, str]] = field(default_factory=list)
    executed_scripts: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    label: str | None = None


@dataclass
class LegSpec:
    """``run_legs`` 的单腿差异面（公共选面之外的腿级参数）。

    mutant 载荷与判定回调居调用方（经 ``payload`` 携带）——变异语义不进
    叶包（定案边界）。``pre_run_scripts`` / ``extra_argv`` 非空的腿由
    ``run_legs`` 硬路由到冷通道。
    """

    label: str | None = None
    tests_glob: str | None = None
    scripts: tuple[str, ...] | None = None
    env_extra: dict | None = None
    pre_run_scripts: tuple[Callable, ...] = ()
    extra_argv: tuple[str, ...] = ()
    isolation: str | None = None
    # SEE-1806 批 6：同 ``RunRequest.mark_current_test``（缺省关闭）。
    mark_current_test: bool = False
    payload: dict = field(default_factory=dict)


@dataclass
class RoutePolicy:
    """路由权威注入面：叶包无路由语义（``route_target`` / 护栏居调用方）。

    ``allow_resident(spec)`` 返回 True 才评估常驻 backend；未注入 → 恒冷
    （fail-closed 缺省，与定案「常驻是否适用仍由路由决定」一致）。
    """

    allow_resident: Callable[[LegSpec], bool] | None = None


@dataclass
class EquivalenceGate:
    """等价门回调面（parity / canary 语义与窗口处置权居调用方）。

    - ``before_resident(workspace, spec) -> str | None``：None 放行常驻；
      str = 拒绝原因 → 本腿回退冷通道，原因如实进 ``gate_events``；
    - ``after_leg(spec, result) -> str | None``：None 认可本腿判定；str =
      否证事件 → 如实回传（窗口作废等处置由调用方执行）。
    """

    before_resident: Callable | None = None
    after_leg: Callable | None = None


@dataclass
class LegsResult:
    """``run_legs`` 的逐腿结果与门事件账。"""

    legs: list[RunResult] = field(default_factory=list)
    transports: list[str] = field(default_factory=list)
    gate_events: list[str] = field(default_factory=list)


@dataclass
class LegResult:
    """常驻会话单腿结果的结构化投影（M3 仅类型落位）。

    权威字段集见 ``gutexec.resident.WorkerLegResult``（常驻会话本体物理迁
    至叶包，其 leg 结果类型即权威）；本投影类型供统一入口消费，M7 启用。
    """

    leg: int
    ok: bool = False
    fatal: bool = False
    fatal_reason: str = ""
    pass_count: int = 0
    fail_count: int = 0
    tests_ran: int | None = None
