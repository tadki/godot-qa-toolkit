"""SEE-1802 Code 2B：入口门复用 / 引擎门 / 可选引擎缝 / 采样私有实现。

perf 公开名的实现体（`gutexec/perf.py` 薄再导出，公开面不变）：
- 活动计划栈：hold 进入/最终退出维护，引擎门据此找当前命令租约；
- CLI 入口门登记计划：`resolve_entry_plan` 复用——一次 CLI 命令恰一份
  租约，库直调/测试直调绕过 CLI 门时资源获取点自身仍生效（§SPEC-020）；
- 组合引擎门（G4 §2.5）：先过 `Hold.engine(kind)` 额度再进原
  GlobalGodotGate；无活动租约直通内闸（池 worker 等无 perf 上下文进程
  行为不变）；`Hold` 6 方法面不动。
模块级不 import perf（仅函数内晚绑定）避免循环；/proc 读取单源。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

from . import _perf_model as _model
from ._perf_model import (BudgetUnavailableError, BudgetWaitTimeoutError,
                          EngineSlotDenied)

# 本进程活动计划栈（perf.hold 进出维护）。
PLAN_STACK: list = []
_PLAN_STACK_LOCK = threading.Lock()

# CLI 入口门登记栈（SEE-1803 第 2 次退回）：每项 (plan, hold_obj)——
# gate 在 ask 成功后即持外层 Hold 窗口（入 _TL/_HOLDS、注入 credit），
# 业务层经 `resolve_entry_plan` 复用同一计划与 Hold（_depth 计数）；
# `release_entry_plan` 按栈配对退出。hold_obj=None 表示复用标记（嵌套
# cli.main 命中已有窗口时不叠加）。
_ENTRY_PLAN: list = []

# SEE-1811 §SPEC-023（性能模块入口收敛）：命令级 perf 披露登记单点——
# 核心运行模块（地图续新 / 测量 / gut run 分片执行）把本命令顶层租约的
# disclosure 登记于此，统一出口 `cli_envelope._emit` 单点投影（读后清）；
# 入口门已登记的命令走 `entry_plan()` 兜底投影，两条路内容同源。
_COMMAND_PERF_BLOCK: list = []


def note_command_perf_block(block: dict) -> None:
    """登记本命令的 perf 披露块（核心运行模块调用；重复登记以最后
    一次为准；非 dict 忽略）。§SPEC-023 R2（M2）：仅在命令作用域开启
    （CLI 命令进行中）时进入全局槽——库直调（无作用域）核心登记只走
    各自 outcome 通道，不进入统一出口投影，防串块。"""
    if not command_scope_open():
        return
    if isinstance(block, dict):
        _COMMAND_PERF_BLOCK[:] = [block]


def command_perf_block() -> "dict | None":
    """已登记的命令级披露块（无则 None）。"""
    return _COMMAND_PERF_BLOCK[-1] if _COMMAND_PERF_BLOCK else None


def clear_command_perf_block() -> None:
    """清空命令级披露登记（统一出口读后清；`release_entry_plan` 亦清，
    防跨命令残留）。"""
    _COMMAND_PERF_BLOCK.clear()


# SEE-1811 §SPEC-023 R2（M2）：命令作用域开关——CLI 命令开始（入口门）
# 时开 scope 并清遗留登记；命令结束（release_entry_plan / _emit 读后）
# 关 scope 并清。库直调核心登记只在 scope 开启时进入全局槽——直调路径
# 的遗留登记（库直调未消费、异常中断、上一个处理器）因此不会串进下一个
# 处理器调用的 summary.perf。
_COMMAND_SCOPE_OPEN: list = []


def open_command_scope() -> None:
    """开启命令作用域并清遗留登记（CLI 统一入口门在命令开始时调用）。"""
    _COMMAND_SCOPE_OPEN[:] = [True]
    _COMMAND_PERF_BLOCK.clear()


def close_command_scope() -> None:
    """关闭命令作用域并清登记（release_entry_plan / 测试隔离复位）。"""
    _COMMAND_SCOPE_OPEN.clear()
    _COMMAND_PERF_BLOCK.clear()


def command_scope_open() -> bool:
    """命令作用域是否开启（CLI 命令进行中；库直调核心登记据此判定是否
    进入全局槽）。"""
    return bool(_COMMAND_SCOPE_OPEN)


def plan_stack_push(plan: dict) -> None:
    with _PLAN_STACK_LOCK:
        PLAN_STACK.append(plan)


def plan_stack_pop(plan: dict) -> None:
    with _PLAN_STACK_LOCK:
        for i in range(len(PLAN_STACK) - 1, -1, -1):
            if PLAN_STACK[i] is plan:
                PLAN_STACK.pop(i)
                return


def top_plan() -> "dict | None":
    """当前活动计划（栈顶；无活动 hold 时 None）。"""
    with _PLAN_STACK_LOCK:
        return PLAN_STACK[-1] if PLAN_STACK else None


# SEE-1802 2B 返修（中 3，设计 §193「线程局部可重入」）：嵌套复用窗口
# 按线程局部管理——同线程外层 hold 内的地图续新复用外层计划（不重复
# 扣账本）；跨线程并发 refresh 各自 ask（进程级 PLAN_STACK 只服务引擎
# 门/credit 的跨线程共享，不用于嵌套判定）。
_TL = threading.local()


def _tl_push(plan: dict) -> None:
    stack = getattr(_TL, "stack", None)
    if stack is None:
        stack = _TL.stack = []
    stack.append(plan)


def _tl_pop(plan: dict) -> None:
    stack = getattr(_TL, "stack", None) or []
    for i in range(len(stack) - 1, -1, -1):
        if stack[i] is plan:
            stack.pop(i)
            return


def thread_window_plan() -> "dict | None":
    """本线程当前外层租约窗口计划（无则 None）。地图续新等嵌套资源点
    据此可重入复用，不重复扣账本。"""
    stack = getattr(_TL, "stack", None) or []
    return stack[-1] if stack else None


def set_entry_plan(plan: dict, hold_obj=None) -> None:
    """CLI 统一入口门（`cli_entry_gate`）登记本进程计划；业务层经
    `resolve_entry_plan` / `lease_scope` 复用同一计划与 Hold——一次
    CLI 命令恰一份租约。`hold_obj` 为 gate 持有的外层 Hold（第 2 次
    退回：入口租约全程在窗口内，`release_entry_plan` 按栈配对退出）。"""
    _ENTRY_PLAN.append((plan, hold_obj))


def entry_plan() -> "dict | None":
    """CLI 入口门登记的计划（栈顶；未走 CLI 门 = None）。"""
    return _ENTRY_PLAN[-1][0] if _ENTRY_PLAN else None


def resolve_entry_plan(entry: str, request: dict) -> dict:
    """同线程已有活动 Hold 窗口时**优先复用窗口计划**（SEE-1803 QA 退回
    缺陷 1：嵌套 gated 入口——如 map_update 窗口内的 measure_run——复用
    外层计划与同一 Hold（_depth 计数），不二次 ask、不新租约、不重复
    注入 credit；不同线程仍各自独立 ask，不跨线程串窗）。其次同入口已
    登记计划且其租约**仍在本进程活跃**时复用（CLI 门先问过 → 一次命令
    恰一份租约，不重复扣）；否则自己 ask（库直调 / 测试直调 / 跨命令
    残留登记——§SPEC-020 资源点仍生效，进程内多命令序列不串计划）。
    preview 计划不登记也不入窗口（见 `cli_entry_gate`），故不会经此复
    用。"""
    window = thread_window_plan()
    if window is not None:
        return window
    token = _ENTRY_PLAN[-1] if _ENTRY_PLAN else None
    registered = token[0] if token else None
    if registered is not None and registered.get("entry") == entry:
        hold_obj = token[1] if token else None
        if hold_obj is not None:
            if hold_obj._depth > 0:
                return registered
        else:
            lease_id = (registered.get("_perf_lease") or {}).get("id")
            if lease_id is None:
                from .perf import ask
                return ask(request)
            from . import _perf_ledger as _ledger
            if _ledger.get_active(lease_id) is not None:
                return registered
    from .perf import ask
    return ask(request)


def _independent_extra_slot():
    """无外层窗口的补额（SEE-1802 返修高 A）：恰 acquire **1 份**
    `extra_engine` 短租约，等待上限无条件取 extra 短等口径
    （`POLICY["extra_engine_wait_s"]`，不走 ask 分钟级长排队）；拿不到
    （额度不足排队超时/预算目录不可用）统一转 `EngineSlotDenied` 软让路
    （D-002，账本不可用的补额让路依据随异常披露）；**不触碰进程本地
    credit 池**（补额与窗口注入彻底解耦）。"""
    wait_s = max(1, int(_model.POLICY["extra_engine_wait_s"]))
    try:
        from .perf import ask
        # B06e-1（ADR-0034）：补额与本线程外层租约同一把实测尺——外层计划原始
        # 请求里的实测参数显式带进补额请求（补额自身不读 env/文件）。
        token = _ENTRY_PLAN[-1] if _ENTRY_PLAN else None
        outer_req = (token[0].get("_perf_request") or {}) if token else {}
        outer_params = outer_req.get("measured_budget_params")
        extra_req = {"entry": "extra_engine", "units": {"extra_engine": 1},
                     "requested_jobs": 1, "timeout_s": 600,
                     "wait_cap_s": wait_s}
        if outer_params:
            extra_req["measured_budget_params"] = outer_params
        plan = ask(extra_req)
    except (BudgetUnavailableError, BudgetWaitTimeoutError) as e:
        raise EngineSlotDenied(f"extra top-up unavailable (short-wait "
                               f"denied, D-002): {e}") from e
    if plan.get("decision") != "run":
        reason = (plan.get("effective") or {}).get("reason") or "denied"
        raise EngineSlotDenied(f"extra top-up denied (short-wait, D-002): "
                               f"{reason}")
    lease_id = (plan.get("_perf_lease") or {}).get("id")

    class _LeaseSlot:
        """单租约槽位：enter 已完成，exit 释放恰这一份租约。"""

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            from .perf import release
            release(lease_id)
            return False

    return _LeaseSlot()


def _extra_slot_for(plan):
    """额度外引擎（本地 credit 耗尽，典型第 2 并发引擎）的唯一补额路径
    （设计 §87/D-002）：有外层计划 → `Hold.engine("extra")`（复用活跃
    Hold，恰 1 份租约、不触碰 credit 池）；无外层计划 → 独立短租约
    （恰 1 份、短等、统一 `EngineSlotDenied`）。"""
    from .perf import hold
    if plan is not None:
        return hold(plan).engine("extra"), None
    return _independent_extra_slot(), None


def engine_gate(kind: str, inner_gate_cls):
    """组合引擎门工厂（G4 漏斗，设计 §87/§777 统一 credit 语义）：返回
    与既有闸类同签名 `(root, **kwargs)` 的门类。resident 与 cold/import
    同源——进入先取**进程本地引擎 credit**（唯一计数器；resident 借出
    后跨腿持有至引擎停机归还，其余 kind 门退出即归还）；credit 耗尽才
    走唯一一条 extra 补额短等路径（`EngineSlotDenied` 软让路，绝不裸抛
    BudgetWaitTimeoutError）。acquire/inner 全部在受保护 try 内，任何
    一步失败对称释放零孤儿。"""
    class _EngineGate:
        def __init__(self, project_root, **kwargs):
            self._root = project_root
            self._kw = kwargs
            self._inner = None
            self._slot = None
            self._hold = None
            self._credit = False
            self._resident_handle = None

        def _make_inner(self):
            # 等槽上限 kwarg 是否可下发由**内闸**签名决定（与改前业务侧
            # 逐字同语义）：旧测试假闸不声明 wait_timeout_s → 不转发。
            from .engine import gate_accepts_wait
            kw = (self._kw if gate_accepts_wait(inner_gate_cls)
                  else {k: v for k, v in self._kw.items()
                        if k != "wait_timeout_s"})
            return inner_gate_cls(self._root, **kw)

        def _release_perf(self):
            from . import _perf_ledger as _ledger
            if self._credit:
                _ledger.give_engine_credit()
                self._credit = False
            if self._slot is not None:
                self._slot.__exit__(None, None, None)
                self._slot = None
            if self._hold is not None:
                self._hold.__exit__(None, None, None)
                self._hold = None

        def __enter__(self):
            from . import _perf_ledger as _ledger
            try:
                if kind == "resident":
                    # §777：resident 借出跨腿持有（门退出不归还；归还走
                    # 会话 _stop_engine → resident_slot_release）。
                    self._resident_handle = resident_slot_acquire(
                        self._root)
                elif _ledger.take_engine_credit():
                    self._credit = True
                else:
                    self._slot, self._hold = _extra_slot_for(top_plan())
                    self._slot.__enter__()
                self._inner = self._make_inner()
                return self._inner.__enter__()
            except BaseException:
                if self._resident_handle is not None:
                    resident_slot_release(self._resident_handle)
                    self._resident_handle = None
                self._release_perf()
                raise

        def __exit__(self, exc_type, exc, tb):
            try:
                if self._inner is not None:
                    return self._inner.__exit__(exc_type, exc, tb)
                return False
            finally:
                self._release_perf()

    _EngineGate.__name__ = f"PerfEngineGate({kind})"
    return _EngineGate


def resident_slot_acquire(project_root=None):
    """常驻引擎跨腿额度（统一 credit 内核，设计 §87/§777）：与
    cold/import 同池——先取进程本地 credit（借出跨腿持有，零账本
    IO）；credit 耗尽走唯一补额短等路径（`EngineSlotDenied` 软让路）。
    有外层租约窗口时同步 `Hold._engine_inflight` 视图（驻留引擎数
    可观测）。归还经 `resident_slot_release`（幂等）。"""
    from . import _perf_ledger as _ledger
    from .perf import hold
    plan = top_plan()
    hold_obj = hold(plan) if plan is not None else None
    if not _ledger.take_engine_credit():
        slot, hold_h = _extra_slot_for(plan)
        slot.__enter__()
        return {"extra": True, "slot": slot, "hold": hold_h}
    if hold_obj is not None:
        with hold_obj._lock:
            hold_obj._engine_inflight += 1
        return {"local": True, "hold": hold_obj}
    return {"local": True}


def resident_slot_release(handle) -> None:
    """常驻额度句柄按内容幂等归还（credit 对冲 + in-flight 视图回退 +
    补额租约释放；未知/已清句柄无操作）。"""
    from . import _perf_ledger as _ledger
    if not handle:
        return
    hold_obj = handle.pop("hold", None)
    if handle.pop("extra", False):
        slot = handle.pop("slot", None)
        if slot is not None:
            slot.__exit__(None, None, None)
    if handle.pop("local", False):
        _ledger.give_engine_credit()
        if hold_obj is not None:
            with hold_obj._lock:
                hold_obj._engine_inflight = max(
                    0, hold_obj._engine_inflight - 1)


@contextmanager
def optional_engine_slot():
    """可选引擎活动缝（gherkin 成本探针等主引擎之外的可选引擎活动；
    注意与 D-002 mutation canary 概念区分——那是 worker 内抽样对照
    冷腿，经 cold.py 冷腿缝让路）：先取进程本地 credit；耗尽走 extra
    补额短等，`EngineSlotDenied`/预算排队超时具名上抛——调用方跳过该
    可选活动并披露，不影响测试判定。"""
    from . import _perf_ledger as _ledger
    from .perf import hold
    plan = top_plan()
    credit = _ledger.take_engine_credit()
    slot = hold_h = None
    try:
        if not credit:
            slot, hold_h = _extra_slot_for(plan)
            slot.__enter__()
        yield hold(plan) if plan is not None else None
    finally:
        if slot is not None:
            slot.__exit__(None, None, None)
        if hold_h is not None:
            hold_h.__exit__(None, None, None)
        if credit:
            _ledger.give_engine_credit()


@contextmanager
def import_engine_slot():
    """`--import` 预热导入引擎额度（§2.5 预热导入行，"有会话额度复用、
    无额度补额"语义）：先取进程本地 credit；耗尽走 extra 补额短等
    （`EngineSlotDenied` 让路）；无外层租约（独立导入引导）走独立 1 份
    短租约兜底——预算门不缺席（§SPEC-020）。"""
    from . import _perf_ledger as _ledger
    from .perf import hold
    plan = top_plan()
    credit = _ledger.take_engine_credit()
    slot = hold_h = None
    try:
        if not credit:
            slot, hold_h = _extra_slot_for(plan)
            slot.__enter__()
        yield hold(plan) if plan is not None else None
    finally:
        if slot is not None:
            slot.__exit__(None, None, None)
        if hold_h is not None:
            hold_h.__exit__(None, None, None)
        if credit:
            _ledger.give_engine_credit()


def session_resident_slot_acquire(project_root=None):
    """常驻 session 跨腿额度句柄（设计 §777，统一 credit 内核）：与
    cold/import 同池——产品 `WorkerSession` 唯一入口，首腿前取一次
    （本地 credit 借出跨腿持有；耗尽走唯一补额短等路径），跨腿复用不
    重复 acquire；`_stop_engine` 确认引擎退出后经
    `session_resident_slot_release` 幂等归还。"""
    return resident_slot_acquire(project_root)


def session_resident_slot_release(handle) -> None:
    """会话跨腿额度句柄幂等归还（引擎已确认退出后调用）。"""
    resident_slot_release(handle)


def release_entry_plan() -> None:
    """CLI 入口门租约生命周期兜底（`cli.main` finally 调用，SEE-1802
    返修高 1；SEE-1803 第 2 次退回改按登记栈配对退出）：pop 本轮登记
    token——gate 持有的外层 Hold 若深度恰为 1（业务层未消费或已全部
    退出）→ 走 `Hold.__exit__` 正常窗口退出（弹栈/扣 credit/释放租约
    全对称）；深度 0 → 业务层已消费并释放，仅清登记；深度 >1 → 异常
    时序保守退一层（业务层 with 必再 unwind 归零）。嵌套 `cli.main`
    命中已有窗口时 gate 只 push `(plan, None)` 复用标记，pop 到标记仅
    清栈、不动外层 Hold；幂等（空栈直接返回）。"""
    token = _ENTRY_PLAN.pop() if _ENTRY_PLAN else None
    # SEE-1811 §SPEC-023：命令级披露登记随命令生命周期清空并关 scope
    # （防同进程下一命令读到残留块）。
    close_command_scope()
    if token is None:
        return
    hold_obj = token[1]
    if hold_obj is None:
        # (plan, None) 复用标记（嵌套 cli.main 命中已有窗口）：仅清栈，
        # 外层窗口、租约与登记由外层自己退出（SEE-1803 H6）。
        return
    depth = hold_obj._depth
    if depth != 0:
        hold_obj.__exit__(None, None, None)


def cleanup_worker_session_state() -> None:
    """池 worker 会话状态清理（经 `_perf_ledger.worker_init` 钩子执行，
    SEE-1802 返修高 3）：fork 继承的活动计划栈/入口门登记/Hold 复用表/
    线程局部窗口在 worker 内清空——worker 不引用父 Hold、不按继承计数
    误判。"""
    PLAN_STACK.clear()
    _ENTRY_PLAN.clear()
    _TL.stack = []
    from .perf import _HOLDS
    _HOLDS.clear()


def read_engine_vmhwm_mib(pid: int) -> "int | None":
    """引擎子进程 VmHWM 峰值（MiB 向下取整）；/proc 读取只在 perf。
    进程已退出 / 不可读 → None（采样点如实跳过）。"""
    try:
        with open(f"/proc/{int(pid)}/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmHWM:"):
                    return max(0, int(line.split()[1]) // 1024)
    except (OSError, ValueError, IndexError):
        return None
    return None


def measure_run_request(project_root, shard_width: int, gherkin_shards: int,
                        timeout_s: int, arms_parallel: bool) -> dict:
    """measure run 入口请求（CLI 门与业务层共用同一构造，§2.5）。"""
    sw, gs = max(1, int(shard_width)), max(1, int(gherkin_shards))
    req = {"entry": "measure_run", "units": {"gut_shard": sw,
                                             "gherkin_shard": gs},
           "requested_jobs": max(sw, gs), "timeout_s": int(timeout_s),
           "project_root": str(project_root)}
    if arms_parallel:
        req["arms_parallel"] = True
    return req


def _plan_supply_cap(plan: dict, entry: str) -> int:
    """复用外层窗口计划缺少本入口分片键时的生效分片宽上限（SEE-1803 W）：
    min(外层计划可同时供给的引擎数 `run.engine_slots`，同水位独立入口
    动态上限)——独立上限按计划自带遥测快照复算（零新采样、零新 ask，
    与外层计划同一水位）；下限 1（串行兜底）。"""
    slots = int((plan.get("run") or {}).get("engine_slots") or 0)
    tel = plan.get("telemetry") or {}
    snapshot = {"sampled_at": tel.get("sampled_at", 0.0),
                "mem_total_mib": tel["mem_total_mib"],
                "mem_available_mib": tel["mem_available_mib"],
                "cgroup_mem_max_mib": tel.get("cgroup_mem_max_mib"),
                "cgroup_headroom_mib": tel.get("cgroup_headroom_mib"),
                "load1": tel.get("load1", 0.0),
                "load5": tel.get("load5", 0.0),
                "cores": tel["cores"]}
    mem_fit, cpu_fit = _model.entry_cap_fits(snapshot, entry)
    return max(1, min(slots, mem_fit, cpu_fit))


def clamp_shards(plan: dict, unit_name: str, requested: int,
                 entry: str = "") -> int:
    """生效分片宽 = min(解析宽, 计划钳)（下限 1；计划零授予时按 1 串行
    兜底——解析来源字符串不变，钳制只改生效值）。`entry` 为本入口名：
    复用外层窗口计划缺少本入口分片键时（SEE-1803 W），按外层计划可
    同时供给的引擎数与同水位独立入口动态上限钳宽，不回退原始请求宽。"""
    shards = (plan.get("run", {}) or {}).get("shards") or {}
    if unit_name in shards:
        return max(1, min(int(requested),
                          int(shards.get(unit_name, requested) or 1)))
    if entry:
        return max(1, min(int(requested), _plan_supply_cap(plan, entry)))
    return max(1, int(requested))


def measure_entry_gate(project_root, kwargs: dict) -> dict:
    """measure run 入口门（§2.5）：问 perf（CLI 门登记计划复用）、钳生效
    两臂宽、就地更新 kwargs。必带项 1：生效 arms_parallel = 请求 ∧ 计划
    （计划自动退串行 → False，执行与披露一致，不虚报）。返回计划。"""
    from .perf import resolve_entry_plan
    shard_width = int(kwargs.get("shard_width") or 6)
    gherkin_shards = int(kwargs.get("gherkin_shards") or 4)
    arms_parallel = bool(kwargs.get("arms_parallel") or False)
    plan = resolve_entry_plan("measure_run", measure_run_request(
        project_root, shard_width, gherkin_shards,
        int(kwargs.get("timeout_s") or 180), arms_parallel))
    kwargs.update({
        "shard_width": clamp_shards(plan, "gut_shard", shard_width,
                                    entry="measure_run"),
        "gherkin_shards": clamp_shards(plan, "gherkin_shard",
                                       gherkin_shards,
                                       entry="measure_run"),
        "arms_parallel": arms_parallel and bool(
            (plan.get("run") or {}).get("arms_parallel"))})
    return plan


def record_engine_sample(pid: int, project_root=None) -> None:
    """引擎 VmHWM 采样落桶（先验采样点 2/3 共用，设计 §310/311）：
    component 取活动计划入口的首个引擎单位名（如 pool_worker/shard/
    engine），无活动计划回退 "engine"；binary_kind/channel 与读侧
    `_with_prior_prices` 缺省对齐（"unknown"）；读不到/失败仅告警。"""
    import sys
    hwm = read_engine_vmhwm_mib(pid)
    if not hwm:
        return
    plan = top_plan()
    component = "engine"
    profile = (_model.PROFILES.get(str((plan or {}).get("entry") or ""))
               or {}).get("units") or {}
    for name, spec in profile.items():
        if int(spec.get("engine", 0)):
            component = name
            break
    from .perf import record_prior_sample
    try:
        record_prior_sample(component, int(hwm), binary_kind="unknown",
                            channel="unknown", project_root=project_root)
    except Exception as e:  # noqa: BLE001 — 先验记录失败绝不阻断主任务
        print(f"perf: engine prior sample failed (ignored): {e}",
              file=sys.stderr)


def _cli_entry_request(args) -> "dict | None":
    """已接入命令 → perf 请求 dict（与各业务层入口同口径近似：原始
    请求进 `requested_jobs`，默认宽度按动态上限）；未接入 → None
    （doctor / 地图族——地图族 acquire 点在业务层新鲜度预检之后，
    入口门不得预扣）。"""
    cmd = getattr(args, "command", None)
    root = getattr(args, "project_root", None)
    timeout = int(getattr(args, "timeout", 0) or 600)
    jobs = getattr(args, "jobs", None)
    if cmd == "mutation":
        return _mutation_entry_request(args, root, timeout, jobs)
    if cmd == "gut":
        return _gut_entry_request(root, timeout, jobs)
    if cmd == "gherkin":
        return _gherkin_entry_request(args, root, timeout)
    if cmd == "measure":
        return _measure_entry_request(args, root, timeout)
    return None


def _mutation_entry_request(args, root, timeout: int, jobs) -> dict:
    preview = bool(getattr(args, "dry_run", False))
    if int(jobs or 0) == 1 and not preview:
        return {"entry": "mutation_serial", "units": {"engine": 1},
                "requested_jobs": 1, "timeout_s": timeout,
                "project_root": root}
    width = int(jobs) if jobs else _dynamic_cap("mutation")
    return {"entry": "mutation", "units": {"pool_worker": width},
            "requested_jobs": int(jobs) if jobs else width,
            "timeout_s": timeout, "project_root": root,
            "preview": preview}


def _gut_entry_request(root, timeout: int, jobs) -> dict:
    width = int(jobs) if jobs else _dynamic_cap("gut_run")
    return {"entry": "gut_run", "units": {"shard": width},
            "requested_jobs": int(jobs) if jobs else width,
            "timeout_s": timeout, "project_root": root}


def _gherkin_entry_request(args, root, timeout: int) -> "dict | None":
    gcmd = getattr(args, "gherkin_command", None)
    if gcmd in ("run", "mutate"):
        return {"entry": f"gherkin_{gcmd}", "units": {"engine": 1},
                "requested_jobs": 1, "timeout_s": timeout,
                "project_root": root}
    if gcmd == "compile":
        return _static_entry_request(root, timeout)
    return None


def _measure_entry_request(args, root, timeout: int) -> "dict | None":
    mcmd = getattr(args, "measure_command", None)
    if mcmd == "run":
        return measure_run_request(
            root, int(getattr(args, "shard_width", 0) or 6),
            int(getattr(args, "gherkin_shards", 0) or 4), timeout,
            bool(getattr(args, "arms_parallel", False)))
    if mcmd == "diagnose":
        return {"entry": "measure_diagnose", "units": {"engine": 1},
                "requested_jobs": 1, "timeout_s": timeout,
                "project_root": root}
    if mcmd == "parity":
        # §2.5 B 行（SEE-1803 第 3 轮）：parity 池计划——门先问登记、
        # 业务层 resolve 复用同形请求（一次命令恰一份租约）；宽=既有上限 8。
        return {"entry": "parity", "units": {"ast_worker": 8},
                "requested_jobs": 8, "timeout_s": timeout,
                "project_root": root}
    if mcmd in ("suite", "scope", "complexity", "arch", "registry-diff"):
        return _static_entry_request(root, timeout)
    return None


def _static_entry_request(root, timeout: int) -> dict:
    """静态单进程命令（§2.5 C 行，SEE-1803 第 3 轮；SEE-1811 CR1
    MEDIUM-1 按 §SPEC-020「登记权重 1 且不等待」批准契约收紧）：权重 1
    登记、零等待——`no_wait` 单次立即尝试，满载不排队不拒绝（直接跑，
    计划 granted=0 预算原因具名）；账本目录坏仍 budget_unavailable
    fail-closed（D-004，ask 层不变）。"""
    return {"entry": "static", "units": {"task": 1}, "requested_jobs": 1,
            "timeout_s": int(timeout) or 600, "project_root": root,
            "no_wait": True}


def _dynamic_cap(entry: str) -> int:
    """默认宽度 = 动态上限 D（与 mutation default_jobs 同源口径）。"""
    from .perf import snapshot_cached
    return max(1, min(_model.entry_cap_fits(snapshot_cached(), entry)))


def cli_entry_gate(args) -> "dict | None":
    """CLI 统一入口门（§SPEC-020 入口阶段，实施计划 §4.5）：已接入命令
    在调用处理函数前问一次 perf——计划经 `set_entry_plan` 登记本进程，
    **并立即持外层 Hold 窗口**（SEE-1803 第 2 次退回：入口租约全程在
    窗口内——入 `_TL`/`_HOLDS`、注入 `engine_slots` 本地 credit，业务
    层嵌套获取经线程窗口复用同一计划与 Hold，全程账本活跃租约 ≤1）；
    `decision=fail` 返回具名失败信封 dict（exit 1、stdout 单 JSON，短
    码 reason，不设窗口不留租约）；未接入命令返回 None（cli.py 直派处
    理函数）。同线程已有活动窗口（嵌套 `cli.main`）→ 复用不新 ask，只
    压 `(window_plan, None)` 复用标记（SEE-1803 H6：不叠加租约登记，
    内层退出仅清标记）。preview（--dry-run）零 hold 零排队零账本。
    SEE-1811 §SPEC-023 R2（M2）：命令开始时开启命令作用域并清空命令级
    披露登记——防同进程先前的库直调核心登记串进本命令信封。"""
    from .perf import ask, hold as _hold
    open_command_scope()
    window = thread_window_plan()
    if window is not None:
        # SEE-1803 H6：嵌套 cli.main 命中已有窗口——压入 (window_plan,
        # None) 复用标记，内层 finally 的 release_entry_plan 只清标记，
        # 外层窗口/租约/登记保持到外层自己退出。
        set_entry_plan(window, None)
        return None
    request = _cli_entry_request(args)
    if request is None:
        return None
    try:
        plan = ask(request)
    except (BudgetUnavailableError, BudgetWaitTimeoutError) as e:
        reason = ("budget_unavailable"
                  if isinstance(e, BudgetUnavailableError)
                  else "budget_wait_timeout")
        return {"tool": _cli_tool_name(args), "ok": False,
                "summary": {"error": str(e)},
                "failures": [{"reason": reason}]}
    if plan.get("decision") != "run":
        reason = (plan.get("effective") or {}).get("reason") \
            or "budget_unavailable"
        detail = str(plan.get("_perf_fail_detail") or reason)
        return {"tool": _cli_tool_name(args), "ok": False,
                "summary": {"error": detail},
                "failures": [{"reason": reason}]}
    if not request.get("preview"):
        hold_obj = _hold(plan)
        hold_obj.__enter__()
        set_entry_plan(plan, hold_obj)
    return None


def _cli_tool_name(args) -> str:
    parts = [str(v) for v in (getattr(args, "command", None),
                              getattr(args, "measure_command", None),
                              getattr(args, "gherkin_command", None)) if v]
    return ".".join(parts) or "gqt"
