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
- ``run_once(request)``：冷通道，一次进程，权威；标准入口把超时映射为
  ``RunResult(status="timeout", rc=None)``、rc=0 无测试流证据映射为
  ``not_run``；``raise_on_timeout=True``（旧外壳）保持 ``TimeoutExpired``
  原样上抛；选面由 ``Selection`` 同源投影——多脚本精确面 GUT 不可
  表达 → ``ColdSelectionUnsupportedError`` 具名拒绝；
- ``open_session(workspace, ...)``：常驻会话（标准 ``ResidentSession``，
  ``run(request)`` / ``close()``）；只接受槽工作区；带插桩钩子的腿
  fail-loud 拒绝常驻；
- ``run_legs(workspace, selection, legs, policy, equivalence)``：统一入口，
  逐腿按能力路由 + 等价门 + 冷回退。路由权威与等价门语义经回调注入
  （``RoutePolicy`` / ``EquivalenceGate``），叶包不 import 业务包：
  变异的判定/等价对拍/窗口处置语义留在 mutation（定案边界），本入口只
  消费回调并如实回传门事件。

仍保留的迁移面再导出：``mutation.shadow``（槽克隆段定义体在
``gutexec.workspace``）/ ``mutation.killbail``（协议面）/
``mutation.directdrive``（GD 常量）按名再导出本包定义。已退役的
``mutation.inject`` / ``mutation.godot_gate`` / ``mutation.prewarm_proof`` /
``mutation.gutrun`` / ``mutation.worker_session`` / ``gherkin.isolation``
不再可导入（反向钉 ``tests/unit/test_see1706_facade_removed.py``）。
常驻接缝命名空间由 ``mutation.worker_channel`` 导入时经
``bind_channel_namespace`` 主动注册。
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
    ColdSelectionUnsupportedError,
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
from .cold import (  # noqa: F401
    _gut_extra_args, run_once, run_script_batch, script_batch_argv)
from .resident import ResidentSession, WorkerLegResult, WorkerSession  # noqa: F401


def open_session(workspace: Workspace, leg_timeout_s: int = 600,
                 env_extra: dict | None = None,
                 godot_bin: str | None = None,
                 allow_bail: bool = True) -> ResidentSession:
    """常驻会话入口（定案三入口之二）：槽工作区上的标准会话形态。

    返回 ``ResidentSession``（``run(request)`` / ``close()``，支持 with）；
    只接受 ``Workspace.slot``（``ResidentSlotRequiredError`` fail-loud）。
    既有消费者面（原 ``mutation.worker_session.WorkerSession`` 的构造与
    ``run_leg`` 形态）不变。
    """
    return ResidentSession(workspace, leg_timeout_s=leg_timeout_s,
                           env_extra=env_extra, godot_bin=godot_bin,
                           allow_bail=allow_bail)


def _project_leg_selection(selection: Selection,
                           spec: LegSpec) -> Selection:
    """公共选面与腿级差异面的投影：腿级显式值覆盖公共缺省，两路由共用
    同一 ``Selection`` 投影（消掉两处手工对齐）。"""
    return Selection(
        tests_glob=(spec.tests_glob if spec.tests_glob is not None
                    else selection.tests_glob),
        scripts=(spec.scripts if spec.scripts is not None
                 else selection.scripts),
        recurse=selection.recurse)


def _merged_leg_env(env_extra: dict | None,
                    spec_env: dict | None) -> dict | None:
    """公共 env 与腿级 env 的合并投影：腿级键覆盖公共键；两者皆空 →
    ``None``（与缺省形态一致）。"""
    if env_extra or spec_env:
        return {**(env_extra or {}), **(spec_env or {})}
    return None


def _is_cold_required(spec: LegSpec) -> bool:
    """硬路由冷判据（定案硬性规则）：插桩腿（sink 排空依赖进程退出）与
    进程形态面字段（腿级 env / isolation——常驻 spawn 一次定死，不能逐腿
    改写）。字段在冷腿上原样生效（透传），不在常驻腿上静默丢弃。"""
    return any((spec.pre_run_scripts, spec.extra_argv,
                spec.env_extra, spec.isolation))


def _policy_allows_resident(spec: LegSpec, policy: RoutePolicy) -> bool:
    """路由权威注入面：``allow_resident`` 未注入或未放行 → 冷
    （fail-closed 缺省；``route_target`` 等路由权威居调用方）。"""
    return (policy.allow_resident is not None
            and policy.allow_resident(spec))


def _gate_reason(workspace: Workspace, spec: LegSpec,
                 equivalence: EquivalenceGate) -> str | None:
    """等价门前置问询；拒绝原因如实交 ``gate_events``（处置权居调用方）。"""
    if equivalence.before_resident is None:
        return None
    return equivalence.before_resident(workspace, spec)


def _route_leg(workspace: Workspace, spec: LegSpec, policy: RoutePolicy,
               equivalence: EquivalenceGate, events: list[str]) -> bool:
    """逐腿路由：硬路由冷判据 → 路由权威放行 → 等价门放行；任一拒绝即
    冷，拒绝原因落 ``gate_events``。"""
    if _is_cold_required(spec):
        return False
    if not _policy_allows_resident(spec, policy):
        return False
    reason = _gate_reason(workspace, spec, equivalence)
    if reason is not None:
        events.append(reason)
        return False
    return True


def _after_leg_event(equivalence: EquivalenceGate, spec: LegSpec,
                     result: RunResult) -> str | None:
    """等价门逐腿回执；否证事件如实回传（窗口作废等处置权在调用方）。"""
    if equivalence.after_leg is None:
        return None
    return equivalence.after_leg(spec, result)


def _run_resident_leg(workspace: Workspace, spec: LegSpec,
                      leg_sel: Selection, timeout_s: int,
                      env_extra: dict | None,
                      session_box: list) -> RunResult:
    """常驻腿：缺省在首条常驻腿上惰性 ``open_session``（会话级 env =
    公共 ``env_extra``）。会话引用写回 ``session_box[0]``——单元素盒子使
    已开会话的引用在腿异常路径下也存续（``_run_all_legs`` 的 finally 依
    它 close，引擎不泄漏）。"""
    if session_box[0] is None:
        session_box[0] = open_session(
            workspace, leg_timeout_s=timeout_s, env_extra=env_extra)
    return session_box[0].run(RunRequest(
        project_root=workspace.project_root,
        workspace=workspace,
        selection=leg_sel,
        timeout_s=timeout_s,
        label=spec.label,
        mark_current_test=spec.mark_current_test,
    ))


def _run_cold_leg(workspace: Workspace, spec: LegSpec, leg_sel: Selection,
                  leg_env: dict | None, timeout_s: int) -> RunResult:
    """冷腿：冷通道字段原样透传（插桩/腿级 env/隔离均生效）；闸锚 =
    ``workspace.gate_anchor``（真实仓根，M2 §SPEC-018 契约）。"""
    return run_once(RunRequest(
        project_root=workspace.exec_root,
        workspace=workspace,
        selection=leg_sel,
        timeout_s=timeout_s,
        env_extra=leg_env,
        pre_run_scripts=spec.pre_run_scripts,
        extra_argv=spec.extra_argv,
        isolation=spec.isolation,
        mark_current_test=spec.mark_current_test,
        gate_root=workspace.gate_anchor,
        label=spec.label,
    ))


def _run_one_leg(workspace: Workspace, selection: Selection, spec: LegSpec,
                 policy: RoutePolicy, equivalence: EquivalenceGate,
                 timeout_s: int, env_extra: dict | None,
                 session_box: list) -> tuple[RunResult, list[str]]:
    """单腿执行：选面投影 → 路由 → 执行 → 等价门回执。返回（结果,
    本腿门事件）。"""
    events: list[str] = []
    leg_sel = _project_leg_selection(selection, spec)
    if _route_leg(workspace, spec, policy, equivalence, events):
        result = _run_resident_leg(workspace, spec, leg_sel, timeout_s,
                                   env_extra, session_box)
    else:
        result = _run_cold_leg(workspace, spec, leg_sel,
                               _merged_leg_env(env_extra, spec.env_extra),
                               timeout_s)
    verdict_event = _after_leg_event(equivalence, spec, result)
    if verdict_event is not None:
        events.append(verdict_event)
    return result, events


def _run_all_legs(workspace: Workspace, selection: Selection, legs,
                  policy: RoutePolicy, equivalence: EquivalenceGate,
                  timeout_s: int, env_extra: dict | None,
                  session: ResidentSession | None
                  ) -> tuple[list[RunResult], list[str]]:
    """逐腿循环 + 自建会话生命周期：**任何退出路径**（含腿异常）都保证
    close——引擎不泄漏到调用方之外。"""
    own_session = session is None
    session_box = [session]
    results: list[RunResult] = []
    events: list[str] = []
    try:
        for spec in legs:
            result, leg_events = _run_one_leg(
                workspace, selection, spec, policy, equivalence,
                timeout_s, env_extra, session_box)
            events.extend(leg_events)
            results.append(result)
    finally:
        # 任何退出路径（含超时/钩子异常/门异常）都停引擎、关日志——
        # 自建会话的生命周期完全由本入口持有，不泄漏给调用方。
        if own_session and session_box[0] is not None:
            session_box[0].close()
    return results, events


def _assert_session_match(session: ResidentSession | None,
                          workspace: Workspace) -> None:
    """注入会话与目标工作区一致性前置校验（禁止在错误槽上执行腿；
    fail-loud，不静默改道）。"""
    if session is not None and session.workspace != workspace:
        raise WorkspaceMismatchError(
            "injected session workspace does not match the run_legs "
            f"workspace ({session.workspace!r} != {workspace!r}) — open a "
            "session on the same Workspace or pass session=None")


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
    契约）。注入 ``session`` 时公共 ``env_extra`` 仅对**冷腿**生效（常驻
    会话的引擎 env 在 ``open_session`` 时定死，会话级 env 需在那时传入）；
    ``LegSpec.scripts`` 的多脚本精确面被路由到冷通道时会具名拒绝
    （``ColdSelectionUnsupportedError``）——**多脚本**精确面属常驻直驱
    （``add_script``）；冷通道支持单脚本（``-gselect`` 词干精确）。
    """
    policy = policy if policy is not None else RoutePolicy()
    equivalence = (equivalence if equivalence is not None
                   else EquivalenceGate())
    _assert_session_match(session, workspace)
    results, events = _run_all_legs(workspace, selection, legs, policy,
                                    equivalence, timeout_s, env_extra,
                                    session)
    return LegsResult(legs=results,
                      transports=[r.transport for r in results],
                      gate_events=events)


__all__ = [
    "BinaryConfigError", "ENV_GODOT_BIN", "ENV_MUTATION_CFG",
    "ENV_GLOBAL_SLOTS", "GlobalGodotGate", "IsolationProvisionError",
    "SlotProvisionError", "IR_OVERRIDE_ENV", "GUT_SCRIPT_RES_PATH",
    "ColdSelectionUnsupportedError",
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
    "executed_script_headers", "run_script_batch", "script_batch_argv",
]
