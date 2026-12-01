"""gutexec —— GUT 执行层叶包（SEE-1658 总计划核心点 A / SEE-1679 M3）。

通用启动与 GUT 执行能力的唯一物理落点：不 import 任何业务包
（mutation / measurement / gherkin / coverage），也无任何运行时回指——
依赖方向摆正（业务包消费本包，本包零反向依赖）。

模块面（定案）：
- ``engine``    启动层：二进制解析、spawn、并发闸、一次性隔离环境；
- ``workspace`` 影子槽克隆原语、导入缓存判据、导入预热证明、``Workspace``；
- ``types``     Selection / RunRequest / RunResult / LegSpec / RoutePolicy /
                EquivalenceGate / LegsResult / 错误族；
- ``cold``      冷通道：选面→argv、``run_once``、tail 组帧；
- ``resident``  常驻会话（权威 ``WorkerSession`` + 标准形态
                ``ResidentSession``）；
- ``host_gd``   宿主 GDScript 常量与执行协议（marker / chunk / wait）；
- ``parse``     GUT 输出判定原语（原 mutation/gutrun）。

三个入口（定案，全部落地）：
- ``run_once(request)``：冷通道，一次进程，权威；``TimeoutExpired`` 原样
  上抛（超时映射权在调用方，与既有失败语义逐位一致）；
- ``open_session(workspace, ...)``：常驻会话（标准 ``ResidentSession``，
  ``run(request)`` / ``close()``）；只接受槽工作区；带插桩钩子的腿
  fail-loud 拒绝常驻；
- ``run_legs(workspace, selection, legs, policy, equivalence)``：统一入口，
  逐腿按能力路由 + 等价门 + 冷回退。路由权威与等价门语义经回调注入
  （``RoutePolicy`` / ``EquivalenceGate``），叶包不 import 业务包：
  变异的判定/等价对拍/窗口处置语义留在 mutation（定案边界），本入口只
  消费回调并如实回传门事件。

旧命名空间的兼容面（零行为抽取的同义词转发）：``mutation.inject`` /
``mutation.godot_gate`` / ``mutation.prewarm_proof`` 经 sys.modules 指向
本包定义模块（同一模块对象，模块全局补丁链逐条命中权威对象）；
``mutation.gutrun`` / ``mutation.shadow`` / ``mutation.killbail``（协议面）/
``mutation.directdrive``（GD 常量）/ ``mutation.worker_session`` /
``gherkin.isolation`` 经再导出转发。常驻接缝命名空间由
``mutation.worker_channel`` 导入时经 ``bind_channel_namespace`` 主动注册。
"""

from .engine import (  # noqa: F401 — 启动层公共面
    BinaryConfigError,
    ENV_GODOT_BIN,
    ENV_MUTATION_CFG,
    GlobalGodotGate,
    ENV_GLOBAL_SLOTS,
    IsolationProvisionError,
    apply_godot_bin_override,
    cleanup_temp_files,
    detect_binary_kind,
    forget_temp,
    godot_command,
    godot_launch_issue,
    godot_project_path,
    isolated_godot_env,
    IR_OVERRIDE_ENV,
    make_user_dir,
    mutant_env,
    register_temp,
    spawn_godot,
)
from .parse import (  # noqa: F401 — GUT 输出判定
    GUT_SCRIPT_RES_PATH,
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
    executed_script_headers,
    parse_failures_with_scripts,
    script_evidence,
)
from .types import (  # noqa: F401 — 接口类型与错误族
    EquivalenceGate,
    InstrumentedLegColdOnlyError,
    LegResult,
    LegsResult,
    LegSpec,
    ResidentSlotRequiredError,
    ResidentUnsupportedRequestError,
    RoutePolicy,
    UnknownIsolationModeError,
    WorkspaceMismatchError,
    RunRequest,
    RunResult,
    Selection,
    UnknownIsolationModeError,
)
from .workspace import (  # noqa: F401 — 工作区层
    SlotProvisionError,
    Workspace,
    create_slot,
    guard_baseline_root,
    prewarm_with_proof,
    reissue_after_drift,
    require_import_cache,
)
from .cold import _gut_extra_args, run_once  # noqa: F401
from .resident import ResidentSession, WorkerLegResult, WorkerSession  # noqa: F401


def open_session(workspace: Workspace, leg_timeout_s: int = 600,
                 env_extra: dict | None = None,
                 godot_bin: str | None = None) -> ResidentSession:
    """常驻会话入口（定案三入口之二）：槽工作区上的标准会话形态。

    返回 ``ResidentSession``（``run(request)`` / ``close()``，支持 with）；
    只接受 ``Workspace.slot``（``ResidentSlotRequiredError`` fail-loud）。
    既有消费者面（``mutation.worker_session.WorkerSession`` 的原构造与
    ``run_leg``）不变。
    """
    return ResidentSession(workspace, leg_timeout_s=leg_timeout_s,
                           env_extra=env_extra, godot_bin=godot_bin)


def run_legs(workspace: Workspace, selection: Selection, legs,
             policy: RoutePolicy | None = None,
             equivalence: EquivalenceGate | None = None,
             timeout_s: int = 600, env_extra: dict | None = None,
             session: ResidentSession | None = None) -> LegsResult:
    """统一入口（定案三入口之三）：逐腿按能力路由 + 等价门 + 冷回退。

    路由与等价语义（定案硬性规则 + 调用方注入，叶包不 import 业务包）：
    - 带 ``pre_run_scripts`` / ``extra_argv`` / 腿级 ``env_extra`` /
      ``isolation`` 的腿 → 恒冷（插桩 sink 依赖进程退出排空；引擎 env 与
      隔离形态在常驻 spawn 时定死、不能逐腿改写——不给常驻补通道，也不
      静默丢弃字段）；
    - ``policy.allow_resident(spec)`` 未注入或未放行 → 冷（fail-closed
      缺省；``route_target`` 等路由权威居调用方）；
    - ``equivalence.before_resident`` 拒绝 → 本腿回退冷，原因进
      ``gate_events``；
    - ``equivalence.after_leg`` 的否证事件如实回传（窗口作废等处置权在
      调用方）。

    ``legs`` 是 ``LegSpec`` 序列（腿级差异面；mutant 载荷与判定回调经
    ``payload`` 携带——变异语义不进叶包）。``session`` 传入时复用该常驻
    会话（调用方持有生命周期；与 ``workspace`` 不一致 →
    ``WorkspaceMismatchError`` 具名拒绝，禁止在错误槽上执行）；缺省在首条
    常驻腿上惰性 ``open_session``（会话级 env = 公共 ``env_extra``），且
    **任何退出路径**（含腿异常）都保证 close——引擎不泄漏到调用方之外。
    公共 ``selection`` 的 ``scripts`` 为空时逐腿冷通道走目录面 argv、常驻
    走 ``tests_glob`` 面——两路由由同一 ``Selection`` 投影（消掉两处手工
    对齐）。冷腿闸锚 = ``workspace.gate_anchor``（真实仓根，M2 §SPEC-018
    契约）。
    """
    policy = policy if policy is not None else RoutePolicy()
    equivalence = (equivalence if equivalence is not None
                   else EquivalenceGate())
    if session is not None and session.workspace != workspace:
        # 一致性前置校验：注入会话的槽必须就是目标工作区（禁止在错误槽
        # 上执行腿；fail-loud，不静默改道）。
        raise WorkspaceMismatchError(
            "injected session workspace does not match the run_legs "
            f"workspace ({session.workspace!r} != {workspace!r}) — open a "
            "session on the same Workspace or pass session=None")
    own_session = session is None
    resident_session = session
    results: list[RunResult] = []
    events: list[str] = []
    try:
        for spec in legs:
            leg_sel = Selection(
                tests_glob=(spec.tests_glob if spec.tests_glob is not None
                            else selection.tests_glob),
                scripts=(spec.scripts if spec.scripts is not None
                         else selection.scripts),
                recurse=selection.recurse)
            leg_env: dict | None = None
            if env_extra or spec.env_extra:
                leg_env = {**(env_extra or {}), **(spec.env_extra or {})}
            # 硬路由冷：插桩（sink 排空依赖进程退出）与进程形态面字段
            # （腿级 env / isolation——常驻 spawn 一次定死，不能逐腿改写）。
            # 字段在冷腿上原样生效（透传），不在常驻腿上静默丢弃。
            cold_required = bool(spec.pre_run_scripts or spec.extra_argv
                                 or spec.env_extra or spec.isolation)
            use_resident = (not cold_required
                            and policy.allow_resident is not None
                            and policy.allow_resident(spec))
            if use_resident and equivalence.before_resident is not None:
                reason = equivalence.before_resident(workspace, spec)
                if reason is not None:
                    events.append(reason)
                    use_resident = False
            if use_resident:
                if resident_session is None:
                    resident_session = open_session(
                        workspace, leg_timeout_s=timeout_s,
                        env_extra=env_extra)
                result = resident_session.run(RunRequest(
                    project_root=workspace.project_root,
                    workspace=workspace,
                    selection=leg_sel,
                    timeout_s=timeout_s,
                    label=spec.label,
                ))
            else:
                result = run_once(RunRequest(
                    project_root=workspace.exec_root,
                    workspace=workspace,
                    selection=leg_sel,
                    timeout_s=timeout_s,
                    env_extra=leg_env,
                    pre_run_scripts=spec.pre_run_scripts,
                    extra_argv=spec.extra_argv,
                    isolation=spec.isolation,
                    gate_root=workspace.gate_anchor,
                    label=spec.label,
                ))
            if equivalence.after_leg is not None:
                verdict_event = equivalence.after_leg(spec, result)
                if verdict_event is not None:
                    events.append(verdict_event)
            results.append(result)
    finally:
        # 任何退出路径（含超时/钩子异常/门异常）都停引擎、关日志——
        # 自建会话的生命周期完全由本入口持有，不泄漏给调用方。
        if own_session and resident_session is not None:
            resident_session.close()
    return LegsResult(legs=results,
                      transports=[r.transport for r in results],
                      gate_events=events)


__all__ = [
    "BinaryConfigError", "ENV_GODOT_BIN", "ENV_MUTATION_CFG",
    "ENV_GLOBAL_SLOTS", "GlobalGodotGate", "IsolationProvisionError",
    "SlotProvisionError", "IR_OVERRIDE_ENV", "GUT_SCRIPT_RES_PATH",
    "InstrumentedLegColdOnlyError", "ResidentSlotRequiredError",
    "ResidentUnsupportedRequestError", "WorkspaceMismatchError",
    "UnknownIsolationModeError",
    "apply_godot_bin_override", "cleanup_temp_files", "create_slot",
    "detect_binary_kind", "forget_temp", "godot_command",
    "godot_launch_issue", "godot_project_path", "guard_baseline_root",
    "isolated_godot_env", "make_user_dir", "mutant_env",
    "open_session", "parse_failures_with_scripts",
    "prewarm_with_proof", "register_temp", "reissue_after_drift",
    "require_import_cache", "run_once", "run_legs", "script_evidence",
    "spawn_godot", "ResidentSession", "WorkerLegResult", "WorkerSession",
    "Workspace", "RunRequest", "RunResult", "Selection", "LegSpec",
    "RoutePolicy", "EquivalenceGate", "LegsResult", "LegResult",
    "_gut_extra_args", "_looks_like_godot_launch_failure",
    "_parse_failing_tests", "executed_script_headers",
]
