"""标准常驻会话形态 ``ResidentSession``（私有承载，<800 行纪律拆分）。

定案公开模块面不变：``gutexec.resident`` 底部再导出本模块的
``ResidentSession``（``open_session`` 工厂与 ``run(request)`` / ``close()``
语义零变化）。本模块只承载 179e765 之后的接口增量面（标准会话投影与
fail-loud 校验链）；权威 ``WorkerSession`` / ``WorkerLegResult`` 及其既有
补丁接缝仍居 ``resident`` 本体，零搬移。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .cold import _frame_tail
from .parse import GUT_SCRIPT_RES_PATH, has_run_evidence
from .types import (InstrumentedLegColdOnlyError,
                    ResidentSlotRequiredError,
                    ResidentUnsupportedRequestError, RunRequest, RunResult,
                    WorkspaceMismatchError)
from .workspace import Workspace

if TYPE_CHECKING:  # LOW-3：注解引用面（运行时零导入，权威类居 resident 本体）
    from .resident import WorkerLegResult


class ResidentSession:
    """标准常驻会话形态（定案三入口之二：``open_session`` → ``run(request)``
    / ``close()``）：包装权威 ``WorkerSession``，逐腿投影 ``RunResult``。

    - 槽工作区强制：``open_session`` 只接受 ``Workspace.slot``（宿主脚本
      与会合目录必须写进项目树）；
    - 带插桩钩子（``pre_run_scripts`` / ``extra_argv``）的请求 **fail-loud
      拒绝常驻**（``InstrumentedLegColdOnlyError``）——sink 排空依赖进程
      退出（NOTIFICATION_PREDELETE），常驻进程腿间不析构，插桩腿只能走
      冷通道（定案硬性路由规则，不给常驻补钩子通道）；
    - ``RunResult`` 的 ``pass_count`` / ``fail_count`` / ``tests_ran`` /
      ``failing_tests`` / ``failing_pairs`` 来自腿的结构化回报（权威计数
      源）；``source="structured"``，``evidence`` 带腿级执行账。
    """

    def __init__(self, workspace: Workspace, leg_timeout_s: int = 600,
                 env_extra: dict | None = None,
                 godot_bin: str | None = None,
                 allow_bail: bool = True,
                 worker_factory=None):
        # 惰性 import：权威 WorkerSession 居 resident 本体（其补丁接缝
        # 不受本私有承载影响），避免模块级环。
        from .resident import WorkerSession
        if workspace.slot_root is None:
            raise ResidentSlotRequiredError(
                "resident session requires a slot workspace "
                "(Workspace.slot) — host script and rendezvous dir must "
                "live inside the project tree")
        self.workspace = workspace
        self._allow_bail = allow_bail
        factory = worker_factory if worker_factory is not None else WorkerSession
        self._session = factory(
            workspace.slot_root, workspace.project_root, workspace.kind,
            godot_bin=godot_bin, leg_timeout_s=leg_timeout_s,
            env_extra=env_extra)

    # -- 标准会话形态 ----------------------------------------------------

    def _reject_instrumented(self, request: RunRequest) -> None:
        """插桩腿拒绝常驻（定案硬性路由规则）：sink 排空依赖进程退出
        （NOTIFICATION_PREDELETE），常驻进程腿间不析构——插桩腿只能走
        冷通道，拒绝必须响亮，不得静默改道。"""
        if request.pre_run_scripts or request.extra_argv:
            raise InstrumentedLegColdOnlyError(
                "instrumented legs (pre_run_scripts/extra_argv) cannot use "
                "the resident backend — hook sinks drain at process exit "
                "(NOTIFICATION_PREDELETE); route this leg to the cold "
                "channel")

    def _reject_workspace_mismatch(self, request: RunRequest) -> None:
        """请求工作区必须就是会话工作区（腿不得在别的槽上执行）。"""
        if request.workspace is not None and request.workspace != self.workspace:
            raise WorkspaceMismatchError(
                "request workspace does not match the session workspace — "
                "legs must not run against a different slot")

    def _reject_unspawnable(self, request: RunRequest) -> None:
        """spawn 一次定死、不能逐腿改写的字段：隔离形态与逐腿 env。
        fail-loud 具名指认字段与出路，不静默降级。"""
        if request.isolation is not None:
            raise ResidentUnsupportedRequestError(
                f"isolation={request.isolation!r} cannot apply to a resident "
                "process (spawn-once; one-shot isolation is exit-destroyed) "
                "— route this leg to the cold channel")
        if request.env_extra:
            raise ResidentUnsupportedRequestError(
                "env_extra cannot apply per-leg to a resident process "
                "(engine env is fixed at spawn) — open_session with the "
                "session-level env_extra or route this leg to the cold "
                "channel")
        if request.raw_gut_args is not None:
            # SEE-1705 §SPEC-001④（Code Review MEDIUM）：原样 GUT 参数是
            # 建图冷通道形态，常驻腿的 GUT 参数由 Selection 投影——静默
            # 丢弃会按缺省选面跑成全量审计面。
            raise ResidentUnsupportedRequestError(
                "raw_gut_args cannot apply to a resident leg (its GUT args "
                "are projected from Selection; verbatim args are the "
                "cold-channel map-leg form) — route this leg to the cold "
                "channel")
        if request.script_batch:
            # N5：B06c 新字段在常驻腿无投影语义——静默忽略会按缺省选面跑成
            # 全量审计面；精确多脚本批走冷通道 run_script_batch。
            raise ResidentUnsupportedRequestError(
                "script_batch cannot apply to a resident leg (the host selects "
                "via Selection/add_script; the exact multi-script batch is the "
                "cold-channel form) — use gutexec cold.run_script_batch")
        if request.pre_run_hook_res is not None:
            raise ResidentUnsupportedRequestError(
                "pre_run_hook_res cannot apply to a resident leg (per-leg "
                "-gpre_run_script is a cold-channel form; resident hook wiring "
                "is mark_current_test at request level) — route this leg to "
                "the cold channel")

    def _reject_timeout_mismatch(self, request: RunRequest) -> None:
        """腿超时必须与会话 ``leg_timeout_s`` 一致（宿主目录面上限与之
        同源）；请求级改写出路是 ``open_session`` 或冷通道。"""
        if request.timeout_s != self._session.leg_timeout_s:
            raise ResidentUnsupportedRequestError(
                f"timeout_s={request.timeout_s} differs from the session "
                f"leg_timeout_s={self._session.leg_timeout_s} — open_session "
                "with the requested timeout or route this leg to the cold "
                "channel")

    def _reject_mismatched_anchors(self, request: RunRequest) -> None:
        """闸锚与项目根必须就是会话工作区的真实仓根（会话闸 spawn 时
        定死，不能逐腿重锚）。"""
        if (request.gate_root is not None
                and request.gate_root != self.workspace.project_root):
            raise ResidentUnsupportedRequestError(
                f"gate_root={request.gate_root!r} cannot re-anchor a "
                "resident leg (session gate anchors the workspace real "
                f"root {self.workspace.project_root!r}) — route this leg "
                "to the cold channel")
        if (request.project_root
                and request.project_root != self.workspace.project_root):
            raise ResidentUnsupportedRequestError(
                f"project_root={request.project_root!r} does not match the "
                f"session workspace real root "
                f"{self.workspace.project_root!r} — route this leg to the "
                "cold channel")

    def _reject_foreign_script(self, request: RunRequest) -> None:
        """宿主脚本面固定为 ``WORKER_HOST_GD``；替换入口脚本的请求走
        冷通道。"""
        if request.script != GUT_SCRIPT_RES_PATH:
            raise ResidentUnsupportedRequestError(
                "resident host script is fixed (WORKER_HOST_GD); request "
                f"script {request.script!r} cannot apply — route this leg "
                "to the cold channel")

    def run(self, request: RunRequest) -> RunResult:
        """逐腿执行并投影 ``RunResult``（定案标准会话形态）。

        常驻进程 spawn 一次：引擎 env / 隔离形态 / 宿主脚本在 spawn 时
        定死。请求里携带会话不可承载的字段时 **fail-loud 具名拒绝**
        （``ResidentUnsupportedRequestError``），不静默丢弃——出路是
        ``open_session`` 会话级注入或改走冷通道。"""
        self._reject_instrumented(request)
        self._reject_workspace_mismatch(request)
        self._reject_unspawnable(request)
        self._reject_timeout_mismatch(request)
        self._reject_mismatched_anchors(request)
        self._reject_foreign_script(request)
        sel = request.selection
        leg = self._session.run_leg(
            leg=self._session.state.legs_run,
            target_res="", mutant_sha256="", closure=[],
            tests_glob=sel.tests_glob,
            tests_scripts=list(sel.scripts) or None,
            tests_recurse=sel.recurse,
            # SEE-1728 工作项 A：gut run 常驻请求预检剔片（宿主把装载不了
            # 的脚本剔出执行清单，与冷通道同口径；mutation 腿不带此键）。
            # 的脚本剔出执行清单，与冷通道同口径；mutation 腿不带此键）。
            drop_unloadable=True,
            # SEE-1806 批 6：当前测试标记（宿主按键连五信号；mutation 腿
            # 缺省 False → req 不带键、字节形态不变）。
            mark_current_test=request.mark_current_test,
            **({"allow_bail": False} if not getattr(self, "_allow_bail", True) else {}))
        return self._project(leg, request)

    def close(self) -> None:
        """收尾（停引擎 → 关日志 → 兼容出口）；与 ``__exit__`` 同义。"""
        self._session.close()

    def __enter__(self) -> "ResidentSession":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- 投影与披露面 ----------------------------------------------------

    @property
    def dead(self) -> bool:
        return self._session.dead

    @property
    def boot_s(self) -> float:
        return self._session.boot_s

    def invalidate_window(self) -> int:
        return self._session.invalidate_window()

    def note_canary(self) -> None:
        self._session.note_canary()

    def _rejection_status(self, leg: WorkerLegResult) -> tuple | None:
        """拒绝面状态（定案失败语义表前两级）：腿级响应超时 → ``timeout``
        （``rc=None``：超时无权威退出码，与冷通道同义）；其余会话致命 /
        哈希门失配 / 位点级编译拒绝 → ``run_error``；目录面上限证据
        （``dir_capped``，宿主具名超线）→ ``timeout``。"""
        if leg.timeout:
            return "timeout", None
        if leg.fatal:
            return "run_error", 1
        if leg.target_compile_invalid or not leg.hash_ok:
            return "run_error", 1
        if leg.dir_capped:
            return "timeout", None
        return None

    def _zero_test_leg(self, leg: WorkerLegResult, leg_out: str) -> bool:
        """零测试片判定（§SPEC-004 ③，与冷通道同义）。

        冷通道用 GUT 运行证据正则判「没跑到测试」（``cold._status_for``）；
        常驻侧此前只看 ``leg.gut_ran``（宿主「GUT 跑过」布尔）——零测试
        脚本的腿 ``gut_ran=True`` 于是落成 ``passed``（假绿）。此处按
        冷通道同源判据：**腿输出里没有测试流证据**且**执行账为空**、且
        计数全为缺席/0 → 零测试 → ``not_run``。

        有执行账但计数缺席的形态**不误伤**（执行账非空即不是零测试）。
        """
        if self._session._leg_executed_scripts(leg.leg):
            return False
        if has_run_evidence(leg_out):
            return False
        counts = (leg.test_ran_count, leg.tests_ran,
                  leg.pass_count, leg.fail_count)
        return all(c in (None, 0) for c in counts)

    def _terminal_status(self, leg: WorkerLegResult, leg_out: str) -> tuple:
        """跑完面状态：未跑 GUT → ``not_run``；零测试片（同冷通道语义）
        → ``not_run``；跑且有失败 → ``failed``；否则 ``passed``。"""
        if not leg.gut_ran:
            return "not_run", 0
        if self._zero_test_leg(leg, leg_out):
            return "not_run", 0
        if leg.fail_count > 0:
            return "failed", 1
        return "passed", 0

    def _project_status(self, leg: WorkerLegResult, leg_out: str) -> tuple:
        """状态映射优先级（定案失败语义表）：fatal > 哈希/编译拒绝 >
        timeout > not_run > failed > passed。"""
        rejected = self._rejection_status(leg)
        if rejected is not None:
            return rejected
        return self._terminal_status(leg, leg_out)

    def _is_timeout_projection(self, leg: WorkerLegResult) -> bool:
        return leg.timeout or (not getattr(self, "_allow_bail", True) and leg.dir_capped)

    def _counts_of(self, leg: WorkerLegResult) -> tuple:
        """``RunResult`` 的三项计数（SEE-1706 §SPEC-003/§SPEC-004 ①）。

        - 腿级超时：计数**如实缺席**（None，不填 0——超时腿的计数无权威
          源，填 0 会被读成「跑了 0 个测试且通过」）；
        - 其余：取**测试级**字段（宿主新增，与 GUT Run Summary 的 Tests /
          Passing Tests / Failing Tests 同源）；宿主未回传新字段时回落既有
          断言级字段（语义不变）。tests_ran 可能比 pass+fail 大一个
          pending/risky 档（GUT 汇总口径），差额在 evidence.test_counts 披露。
        """
        if self._is_timeout_projection(leg):
            return None, None, None
        tests_ran = (leg.test_ran_count if leg.test_ran_count is not None
                     else leg.tests_ran)
        pass_count = (leg.test_pass_count if leg.test_pass_count is not None
                      else leg.pass_count)
        fail_count = (leg.test_fail_count if leg.test_fail_count is not None
                      else leg.fail_count)
        return tests_ran, pass_count, fail_count

    def _evidence_of(self, leg: WorkerLegResult) -> dict:
        """腿级证据面（含超时语义：``timeout`` 布尔 + ``timeout_kind``）。"""
        return {
            "hash_ok": leg.hash_ok,
            "target_compile_invalid": leg.target_compile_invalid,
            "state_drift": leg.state_drift,
            "fatal": leg.fatal, "fatal_reason": leg.fatal_reason,
            "timeout": bool(leg.timeout),
            "timeout_kind": ("leg_response_timeout" if leg.timeout
                             else ("dir_capped" if leg.dir_capped else None)),
            "reload": dict(leg.reload),
            "source_sha": dict(leg.source_sha),
            "autoload_in_closure": list(leg.autoload_in_closure),
            "user_files": list(leg.user_files),
            "connections": [list(c) for c in leg.connections],
            "timings": dict(leg.timings),
            "bail": leg.bail_info, "skip_red": leg.skip_red_info,
            "allow": leg.allow_info,
            "scripts_dropped": list(leg.scripts_dropped),
            "dir_capped": leg.dir_capped,
            "dir_wait_ms": leg.dir_wait_ms,
            "test_counts": {
                "ran": leg.test_ran_count,
                "pass": leg.test_pass_count,
                "fail": leg.test_fail_count,
                "pending": leg.test_pending_count,
            },
        }

    def _project(self, leg: WorkerLegResult,
                 request: RunRequest) -> RunResult:
        """``WorkerLegResult`` → ``RunResult``（M7 统一入口的投影契约面）。

        状态映射（定案失败语义表）见 ``_project_status``；计数口径见
        ``_counts_of``、证据面见 ``_evidence_of``；
        ``executed_scripts`` 来自腿日志分段的 res:// 头集（执行账权威），
        失败脚本只是其子集；``stdout`` / ``tail`` 回填**同分段的引擎输出**
        （腿日志 = 引擎 stdout+stderr 合流面——worker-log 经 STDOUT 重定向，
        不可拆分，``stderr`` 固定空串是如实形态），定案要求完整输出不得
        固定空串。"""
        segment = self._session._leg_log_segment(leg.leg)
        leg_out = "\n".join(segment[1:]) if segment else ""
        status, rc = self._project_status(leg, leg_out)
        tests_ran, pass_count, fail_count = self._counts_of(leg)
        return RunResult(
            status=status, rc=rc,
            tail=_frame_tail(leg_out, ""),
            stdout=leg_out,
            stderr="",
            # SEE-1728 工作项 B：无 resp 的腿（宿主退出 / 腿级超时）如实取
            # 等待时长；正常腿仍取宿主回报的 GUT 执行耗时（语义不变）。
            elapsed_s=(float(leg.timings["gut_ms"]) / 1000.0
                       if leg.timings and "gut_ms" in leg.timings
                       else (leg.wait_s if leg.wait_s is not None else 0.0)),
            transport="resident", source="structured",
            tests_ran=tests_ran,
            pass_count=pass_count, fail_count=fail_count,
            failing_tests=sorted(leg.failing_tests),
            failing_pairs=sorted(leg.failing_scripts),
            executed_scripts=sorted(self._session._leg_executed_scripts(leg.leg)),
            evidence=self._evidence_of(leg),
            label=request.label,
        )
