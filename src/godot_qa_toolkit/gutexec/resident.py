"""per-slot 常驻 GUT worker 会话（原 ``mutation/worker_session.py`` 整体
搬移，SEE-1679 M3 零行为抽取——类与函数体逐字节一致）：spawn 一次、
逐腿 run、致命即死（req/resp 文件会合协议）。自 worker_channel.py 原行段
物理迁移（SEE-1594 BTIDY 先例）。

**patch seam 纪律（r2 修订——叶包零运行时反向依赖）**：``time`` /
``subprocess`` / ``GlobalGodotGate`` 被测试钉在 ``worker_channel.*``——
本模块经 ``_wc.<name>`` 动态解析，但解析源是**业务侧主动注册**的接缝
命名空间（``mutation.worker_channel`` 导入本包时经
``bind_channel_namespace`` 注册自身模块对象），叶包不 import 任何业务包：
- 注册在场 → 属性访问即时读取该命名空间（补丁落点即时生效）；
- 未注册（纯叶包消费者）→ 回落叶包自身权威对象（``engine.GlobalGodotGate``
  与 stdlib ``time`` / ``subprocess``——stdlib 补丁是全局属性变更，语义
  与经 worker_channel 解析逐位一致）。
SEE-1705 M7：worker 的 ``Popen`` 拉起并入 ``engine.spawn_resident_worker``
（``_wc.subprocess`` 仍供 ``_stop_engine`` 的 ``TimeoutExpired`` 解析）。
不做顶层直接绑定短路。另提供定案的标准常驻会话形态
``ResidentSession``（``open_session`` 工厂 → ``run(request)`` / ``close()``）：
包装权威 ``WorkerSession``，投影 ``RunResult``，带插桩钩子的腿 fail-loud
拒绝常驻（定案硬性路由规则）。定义体在私有 ``_resident_std``（<800 行
纪律拆分），本层底部再导出，公开面零变化。"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import perf  # noqa: F401 — SEE-1802 2B G4 引擎门（run_leg 内使用）
from .engine import (GateWaitTimeoutError, _kill_process_group,
                     gate_accepts_wait,
                     resolve_gate_wait_s)
from .host_gd import (  # marker/宿主 GD/顺序执行旋钮的唯一定义点
    SCRIPTS_FAIL_MARKER,
    SEQUENTIAL_RUNNER_GD,
    WORKER_HOST_GD,
)
from .workspace import sha1_file
from .env_config import env_snapshot


# 接缝命名空间（业务侧注册；叶包不 import 任何业务包）
_channel_ns = None


def bind_channel_namespace(namespace) -> None:
    """注册接缝命名空间（由 ``mutation.worker_channel`` 在导入时调用）。

    传入的是业务包自己的模块对象——``_wc.<name>`` 在属性访问时即时读取
    该对象的属性，``worker_channel.time`` / ``.subprocess`` /
    ``.GlobalGodotGate`` 的补丁落点保持权威且补丁即时生效。幂等。"""
    global _channel_ns
    _channel_ns = namespace


class _LazyWorkerChannel:
    """``_wc`` 接缝命名空间代理（worker_channel 语义）。

    worker_channel 顶层导入本模块（HOST_SCRIPT_NAME 等），本模块**不**反向
    导入 worker_channel（叶包零业务依赖）：命名空间对象由业务侧经
    ``bind_channel_namespace`` 注册；未注册时回落叶包自身权威对象。模块级
    ``_wc`` 名保持可用（类体按全局名解析），补丁点语义不变。"""

    def __getattr__(self, name):
        ns = _channel_ns
        if ns is not None:
            return getattr(ns, name)
        if name == "time":
            import time as _time
            return _time
        if name == "subprocess":
            import subprocess as _subprocess
            return _subprocess
        if name == "GlobalGodotGate":
            from .engine import GlobalGodotGate as _Gate
            return _Gate
        raise AttributeError(
            f"worker channel namespace has no attribute {name!r} "
            f"(and no fallback binding exists in the leaf package)")


_wc = _LazyWorkerChannel()

WORKER_DIRNAME = ".gqt-worker"
HOST_SCRIPT_NAME = ".gqt_worker_host.gd"
# 引擎侧常驻宿主：R-C 硬序逐腿执行 + 文件会合协议（原 worker_channel 常量，
# 常量本体随会话实现迁移；worker_channel 再导入保持引用面不变）。


def _dict_or_none(resp: dict, key: str) -> dict | None:
    """披露 dict 透传原语（§SPEC-P3-T1 拆分先例的泛化）：缺席/空归一 None。"""
    return resp.get(key) or None


def _int_or_none(v) -> int | None:
    """SEE-1623 H1：可选整数字段原语（tests_ran 缺席 = 旧 worker 协议
    → None；在值 → int）——与 _dict_or_none 同族拆分先例。"""
    return int(v) if v is not None else None


def _bail_info_of(resp: dict) -> dict | None:
    """SEE-1606 P3（§SPEC-P3-T1 零行为拆分）：早停披露原样透传，缺席
    （None/空）归一为 None——取值语义与拆分前逐位一致。"""
    return _dict_or_none(resp, "bail")


def _str_list(resp: dict, key: str) -> list[str]:
    """可选字符串列表原语（``_dict_or_none`` 同族拆分，SEE-1728）：缺席/
    空归一空表；解析分支移出 ``_interpret``（radon 棘轮面）。"""
    return [str(s) for s in (resp.get(key) or [])]


def _str_keyed_map(resp: dict, key: str, conv) -> dict:
    """``str`` 键映射字段原语（``_leg_result_from_resp`` 拆分，radon
    棘轮面；SEE-1738 tidy）：缺席/空归一空表，键 str 化、值按 conv。"""
    return {str(k): conv(v) for k, v in (resp.get(key) or {}).items()}


def _leg_result_from_resp(leg: int, resp: dict) -> "WorkerLegResult":
    """腿响应 → ``WorkerLegResult``（``_interpret`` 的构造面拆分，
    radon 棘轮面；SEE-1738 tidy）。取值语义与拆分前逐位一致：``or``
    归一与可选整数字段走同族原语。"""
    return WorkerLegResult(
        leg=leg,
        hash_ok=bool(resp.get("hash_ok")),
        reload=_str_keyed_map(resp, "reload", int),
        source_sha=_str_keyed_map(resp, "source_sha", str),
        autoload_in_closure=list(resp.get("autoload_in_closure") or []),
        gut_ran=bool(resp.get("gut_ran")),
        dir_capped=bool(resp.get("dir_capped")),
        dir_wait_ms=(_int_or_none(resp.get("dir_wait_ms"))),
        pass_count=int(resp.get("pass", 0)),
        fail_count=int(resp.get("fail", 0)),
        tests_ran=_int_or_none(resp.get("tests_ran")),
        test_ran_count=_int_or_none(resp.get("test_ran_count")),
        test_pass_count=_int_or_none(resp.get("test_pass_count")),
        test_fail_count=_int_or_none(resp.get("test_fail_count")),
        test_pending_count=_int_or_none(resp.get("test_pending_count")),
        user_files=list(resp.get("user_files") or []),
        connections=list(resp.get("connections") or []),
        timings=dict(resp.get("timings") or {}),
        bail_info=_bail_info_of(resp),
        skip_red_info=_dict_or_none(resp, "skip_red"),
        allow_info=_dict_or_none(resp, "allow"),
        scripts_dropped=_str_list(resp, "scripts_dropped"),
    )


def _project_include_subdirs(project_root: str) -> bool:
    """项目 `.gutconfig.json#include_subdirs`（GUT 缺省配置面
    `res://.gutconfig.json`，见 gut_config.gd:20/36）。

    SEE-1627 §SPEC-007：冷通道经 `gut_cmdln` 读该项目配置——显式 `--tests
    <dir>` 面 recursion 由此决定；worker 直驱不读配置，须在 Python 侧复刻，
    使显式目录面的子目录递归与冷通道对齐。缺失/不可读/非法一律回落 false
    （GUT 缺省），零副作用。"""
    try:
        raw = (Path(project_root) / ".gutconfig.json").read_text(
            encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return False
    return bool(data.get("include_subdirs", False)) if isinstance(data, dict) \
        else False


@dataclass
class WorkerLegResult:
    """单腿结果（引擎回报 + Python 侧解析）。"""

    leg: int
    ok: bool = False
    target_compile_invalid: bool = False
    state_drift: bool = False
    fatal: bool = False
    fatal_reason: str = ""
    # 腿级响应超时（会话等不到 resp → 会话致命，SEE-1706 §SPEC-004 ①）：
    # 与其它致命（哈希门失配 / 编译拒绝 / 状态漂移）区分——超时报
    # ``timeout``，其余仍报 ``run_error``。
    timeout: bool = False
    hash_ok: bool = False
    reload: dict[str, int] = field(default_factory=dict)
    source_sha: dict[str, str] = field(default_factory=dict)
    autoload_in_closure: list[str] = field(default_factory=list)
    gut_ran: bool = False
    dir_capped: bool = False
    dir_wait_ms: int | None = None
    pass_count: int = 0
    fail_count: int = 0
    tests_ran: int | None = None
    # 测试级计数（SEE-1706 §SPEC-003）：宿主新增字段——与 GUT Run Summary
    # 的 Tests / Passing Tests / Failing Tests 同源（pass_count /
    # fail_count / tests_ran 三个既有字段仍是断言级，语义逐位不变，
    # mutation 照旧消费它们）。缺席（宿主未回传）时为 None。
    test_ran_count: int | None = None
    test_pass_count: int | None = None
    test_fail_count: int | None = None
    test_pending_count: int | None = None
    failing_tests: set[str] = field(default_factory=set)
    failing_scripts: set[tuple[str, str]] = field(default_factory=set)
    user_files: list[str] = field(default_factory=list)
    connections: list[list] = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    bail_info: dict | None = None
    skip_red_info: dict | None = None
    allow_info: dict | None = None
    # SEE-1728 工作项 A：宿主预检剔除的脚本清单（gut run 常驻请求；
    # mutation 腿恒空）——片记录与执行账对账源。
    scripts_dropped: list[str] = field(default_factory=list)
    # SEE-1728 工作项 B：无 resp 的腿（宿主未回写响应就退出 / 真等满上限）
    # 的实际等待秒数——投影面 elapsed_s 如实取它（不再恒 0）。
    wait_s: float | None = None
    # §SPEC-010（工作项 G）：本腿合流日志的 error 级诊断（公用入口单源）；
    # 消费方各自决定落点，判定不消费。gut run 走 ResidentSession._project
    # 自己的取面，本字段零影响。
    gut_diagnostics: "list[dict]" = field(default_factory=list)


@dataclass
class _SessionState:
    proc: _wc.subprocess.Popen | None = None
    log_fh: object | None = None
    legs_run: int = 0
    last_canary_leg: int = -1
    gate_ctx: object | None = None
    ref_connections: list | None = None
    ref_user_files: list | None = None


class WorkerSession:
    """per-slot 常驻 worker 会话：spawn 一次、逐腿 run、致命即死。

    传输以文件会合实现（req/resp JSON in `.gqt-worker/`）——避免 stdin
    缓冲在 WSL/win64 interop 下的不确定性；stdout 逐腿以 marker 分段解析
    失败测试名（与 M0 同一 GUT 输出判据）。
    """

    def __init__(self, slot_root: str, project_root: str, kind: str,
                 godot_bin: str | None = None, leg_timeout_s: int = 600,
                 env_extra: dict | None = None,
                 host_wait_resolver: "object | None" = None):
        self.slot_root = str(slot_root)
        self.project_root = project_root
        self.kind = kind
        self.godot_bin = godot_bin
        self.leg_timeout_s = leg_timeout_s
        self.env_extra = dict(env_extra or {})
        # §SPEC-019（K-1/K-R11）：脚本清单面的等待上限推导器，由上层
        # （mutation.worker_channel）组装注入——gutexec 不反向导入
        # mutation（导入红线）；未注入（gut run 等非 mutation 会话）=
        # 沿用 `resolve_host_wait_ms()` 缺省通道。签名 `(tests_glob) -> ms`。
        self._host_wait_resolver = host_wait_resolver
        self.state = _SessionState()
        self.dead = False
        self.dead_reason = ""
        # §SPEC-202：累计 boot 耗时（秒）——respawn 会话由调用方收割后清零
        self.boot_s = 0.0
        # SEE-1802 2B 返修（高 4，设计 §777）：常驻引擎跨腿 credit 句柄
        # ——首腿前取一次、跨腿持有，`_stop_engine` 确认引擎退出后归还。
        self._credit_handle: "dict | None" = None

    # -- 生命周期 -------------------------------------------------------

    def __enter__(self) -> "WorkerSession":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        if self.state.proc is not None and self.state.proc.poll() is None:
            return
        t_boot = _wc.time.monotonic()
        work = Path(self.slot_root) / WORKER_DIRNAME
        work.mkdir(parents=True, exist_ok=True)
        # 上一会话的会合文件（尤其 stop）必须清掉，否则宿主秒退/误读陈旧
        # resp——spawn 前清场是协议正确性前提。
        for stale in ("boot", "stop", "resp.json", "resp.tmp", "req.json"):
            (work / stale).unlink(missing_ok=True)
        for stray in work.glob("req-*.json"):
            stray.unlink(missing_ok=True)
        (Path(self.slot_root) / HOST_SCRIPT_NAME).write_text(
            WORKER_HOST_GD, encoding="utf-8")
        env = env_snapshot()
        # SEE-1836-s3 §SPEC-010：会话槽并入子进程 env（godot worker 解析链）
        from . import godot_bin_slot  # noqa: PLC0415
        godot_bin_slot.merge_into_env(env)
        # per-process user:// 隔离（与 M0 同款）；win64/WSLENV 语义复用
        # inject.mutant_env 的通道判定
        from .engine import (detect_binary_kind, make_user_dir, mutant_env,
                             spawn_resident_worker)
        user_dir = make_user_dir()
        env_extra, _ = mutant_env(str(work / "placeholder.json"), user_dir)
        env.update(env_extra or {})
        env.update(self.env_extra)
        # §SPEC-018：会话级占槽取消——持槽窗口收窄到腿执行期（每腿持槽见
        # run_leg；spawn 与 boot 落在腿窗口内）。state.gate_ctx 保留给
        # close() 的兼容出口（每腿形态下恒为 None）。
        # 每个会话一次性 spawn（定案：进程每 run 启动一次）
        argv = [self.godot_bin or self._godot_command(), "--headless",
                "--path", self._project_path(), "-s",
                "res://" + HOST_SCRIPT_NAME]
        # stdout 落盘（诊断面）：崩溃时 boot 失败错误带回尾段。
        # SEE-1705 M7：Popen 本体并入 engine.spawn_resident_worker——
        # src/ 内 Godot 进程创建只在 engine.py（lint S8 豁免随之摘除）；
        # argv/cwd/env/stdout/stderr/text 与拉起时机逐字节不变。
        self._log_path = work / "worker-log.txt"
        log_fh = open(self._log_path, "w", encoding="utf-8")
        self.state.proc = spawn_resident_worker(
            argv, cwd=self.slot_root, env=env, stdout_fh=log_fh)
        self.state.log_fh = log_fh
        self._await_boot()
        self.boot_s += _wc.time.monotonic() - t_boot

    def _godot_command(self) -> str:
        from .engine import godot_command
        return godot_command()

    def _project_path(self) -> str:
        from . import paths as winpath  # noqa: PLC0415
        return winpath.godot_project_path(self.slot_root, self.kind)

    def _await_boot(self, timeout_s: int = 120) -> None:
        boot = Path(self.slot_root) / WORKER_DIRNAME / "boot"
        deadline = _wc.time.monotonic() + timeout_s
        while _wc.time.monotonic() < deadline:
            if boot.exists():
                return
            if self.state.proc.poll() is not None:
                tail = ""
                log_path = Path(self.slot_root) / WORKER_DIRNAME / "worker-log.txt"
                try:
                    tail = log_path.read_text(encoding="utf-8",
                                              errors="replace")[-800:]
                except OSError:
                    pass
                raise RuntimeError(
                    f"worker exited before boot "
                    f"(rc={self.state.proc.returncode}) — log tail:\n{tail}")
            _wc.time.sleep(0.01)
        raise RuntimeError(f"worker boot timeout after {timeout_s}s")

    def _stop_engine(self) -> None:
        """引擎停止序列（stop → wait(10s) → 整组 kill）：close 与腿超时
        路径共用同一顺序（§SPEC-018：放槽前引擎必须已停）。SEE-1720
        §SPEC-003：kill 走进程组——worker 自拉的子进程一并回收。
        SEE-1802 2B（先验采样点 2，设计 §310）：停引擎前对已存活
        `proc.pid` 读 `VmHWM` 记入 perf 先验桶（/proc 读取经 perf 公开名；
        已退出读不到则如实跳过该次样本）。"""
        work = Path(self.slot_root) / WORKER_DIRNAME
        if work.is_dir():
            (work / "stop").write_text("1", encoding="utf-8")
        if self.state.proc is not None:
            perf.record_engine_sample(self.state.proc.pid, self.project_root)
            try:
                self.state.proc.wait(timeout=10)
            except _wc.subprocess.TimeoutExpired:
                _kill_process_group(self.state.proc)
                self.state.proc.wait(timeout=5)
        # SEE-1802 2B 返修（高 4）：引擎确认退出后归还跨腿槽位句柄
        # （按身份幂等：无句柄/已归还直接跳过）。
        perf.session_resident_slot_release(self._credit_handle)
        self._credit_handle = None

    def close(self) -> None:
        try:
            self._stop_engine()
        finally:
            try:
                if getattr(self.state, "log_fh", None) is not None:
                    self.state.log_fh.close()
                    self.state.log_fh = None
            except Exception:
                pass
            if self.state.gate_ctx is not None:
                try:
                    self.state.gate_ctx.__exit__(None, None, None)
                except Exception:
                    pass
                self.state.gate_ctx = None
            self.state.proc = None

    # -- 单腿执行 -------------------------------------------------------

    def _tests_recurse(self, tests_glob: str | None) -> bool:
        """SEE-1627：worker 腿目录收集递归决策（与冷通道逐面对齐）。

        - full 审计面（tests_glob=None）恒递归——冷通道恒附加
          `-ginclude_subdirs`，CLI 旗标覆盖项目配置。
        - `.gd` 形态恒单脚本精确（宿主走 add_script，无需目录扫描）。
        - 显式目录面复刻冷通道 gut_cmdln 读取的项目
          `.gutconfig.json#include_subdirs`（含空串＝显式根目录面）；
          会话内缓存（项目根固定），缺失/false 即非递归。"""
        if tests_glob is None:
            return True
        if tests_glob.endswith(".gd"):
            return False
        cached = getattr(self, "_dir_recurse_cache", None)
        if cached is None:
            cached = _project_include_subdirs(self.project_root)
            self._dir_recurse_cache = cached
        return cached

    def _dir_face_cap_ms(self) -> int:
        """§SPEC-021：目录面上限（ms）与会话超时同源——宿主上限严格小于
        Python 等腿截止（leg_timeout_s，即 --timeout 与自适应派生的下发
        值），留 max(5s, 10%) 余量，保证超线由宿主具名报告（dir_capped
        证据）而不是被 response timeout 的会话致命抢走。"""
        grace = max(5, int(self.leg_timeout_s) // 10)
        return max(1, int(self.leg_timeout_s) - grace) * 1000

    def run_leg(self, leg: int, target_res: str, mutant_sha256: str,
                closure: list[str], tests_glob: str | None,
                tests_scripts: list[str] | None = None,
                baseline_failures: list[str] | None = None,
                skip_red_tests: list[tuple[str, str]] | None = None,
                allow_tests: list | None = None,
                tests_recurse: bool | None = None,
                drop_unloadable: bool = False,
                mark_current_test: bool = False) -> WorkerLegResult:
        """执行一条 R-C 腿；任何致命形态标记 self.dead 并如实返回。

        tests_scripts 在场（SEE-1606 §SPEC-P3 路线 A）= 脚本顺序执行 +
        新增失败早停；缺席 = 既有单次 add_directory/test_scripts 形态。

        drop_unloadable（SEE-1728 工作项 A，gut run 常驻请求专用）：宿主
        预检命中装载不了的脚本时剔出执行清单继续跑其余脚本（resp 带回
        scripts_dropped）；缺省 False = mutation 腿的具名 fail-fast 拒片
        语义不变。

        §SPEC-018：本条腿执行期间持真实仓根槽（含惰性 spawn 与 boot），
        空闲让出；释放前确保这条腿的引擎已停——超时路径与任何异常路径
        都先 stop/kill 再放槽，引擎不得在闸外继续跑。同一执行上下文
        （会话）任一时刻至多一条腿在跑，即至多占 1 槽。
        """
        # SEE-1802 2B 返修（高 4，设计 §777）：常驻引擎跨腿驻留——会话
        # 层在引擎实际拉起前取一位 `Hold.engine("resident")` 槽并跨腿
        # 持有（后续腿复用不重复 acquire），`_stop_engine` 确认引擎退出
        # 后按身份幂等归还；per-leg 闸保留既有 GlobalGodotGate 槽闸语义
        # （签名与 monkeypatch 缝不变，额度已由会话句柄承载）。
        gate_cls = _wc.GlobalGodotGate
        gate_kwargs = ({"wait_timeout_s": resolve_gate_wait_s(
            self.leg_timeout_s)[0]}
            if gate_accepts_wait(gate_cls) else {})
        gate = gate_cls(self.project_root, **gate_kwargs)
        try:
            if self._credit_handle is None:
                self._credit_handle = perf.session_resident_slot_acquire(
                    self.project_root)
            gate.__enter__()
        except GateWaitTimeoutError as e:
            # SEE-1720 M-6（缩减版）：等槽超限 → 具名 fatal（不裸穿透，
            # 会话按既有 fatal 语义收口，剩余腿 run_error）
            self._mark_dead(f"gate_wait_timeout: {e}")
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        except perf.EngineSlotDenied as e:
            # SEE-1802 2B 返修（高 2/D-002）：credit 耗尽且 extra 补额
            # 短等让路 → 具名 fatal（不裸穿透、不裸抛 Budget 超时）。
            self._mark_dead(f"engine_slot_denied: {e}")
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        except perf.BudgetWaitTimeoutError as e:
            # SEE-1802 2B 返修（高 2）：会话槽位排队超限 → 同型具名
            # fatal（不裸穿透；R1 等待语义保留，出口具名化）。
            self._mark_dead(f"budget_wait_timeout: {e}")
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        try:
            return self._run_leg_gated(
                leg, target_res, mutant_sha256, closure, tests_glob,
                tests_scripts=tests_scripts,
                baseline_failures=baseline_failures,
                skip_red_tests=skip_red_tests, allow_tests=allow_tests,
                tests_recurse=tests_recurse,
                drop_unloadable=drop_unloadable,
                mark_current_test=mark_current_test)
        except BaseException:
            # 放槽前先停引擎（启动失败/腿中异常等非常规路径——常规超时
            # 路径在 _run_leg_gated 内自停）。拆异常不得掩盖原始异常。
            try:
                self._stop_engine()
            except Exception:
                pass
            raise
        finally:
            gate.__exit__(None, None, None)

    def _leg_request(self, leg: int, target_res: str, mutant_sha256: str,
                     closure: list[str], tests_glob: str | None, *,
                     tests_scripts: list[str] | None,
                     baseline_failures: list[str] | None,
                     skip_red_tests: list[tuple[str, str]] | None,
                     allow_tests: list | None,
                     tests_recurse: bool | None,
                     drop_unloadable: bool = False,
                     mark_current_test: bool = False) -> Path:
        """组装并落盘单腿请求，返回会合响应路径（引擎侧只认固定名
        ``req.json``；单腿串行，无并发面）。"""
        work = Path(self.slot_root) / WORKER_DIRNAME
        req = {
            "leg": leg,
            "target_res": target_res,
            "mutant_sha256": mutant_sha256,
            "closure": list(closure),
            "tests_glob": tests_glob or "res://tests/",
            # SEE-1627 §SPEC-002/§SPEC-007：递归决策对齐冷通道——full 面
            # 恒递归（`-ginclude_subdirs`）；`.gd` 单脚本精确；显式目录面
            # 复刻项目 `.gutconfig.json#include_subdirs`（见 `_tests_recurse`）。
            # M3 接口增量：显式 tests_recurse 覆盖（Selection.recurse 投影
            # 面；缺省 None = 既有单源解析，既有调用方零行为）。
            "tests_recurse": (self._tests_recurse(tests_glob)
                              if tests_recurse is None else tests_recurse),
        }
        if tests_scripts:
            req["tests_scripts"] = [str(s) for s in tests_scripts]
            req["baseline_failures"] = sorted(baseline_failures or [])
            # SEE-1606 §SPEC-PERF1：顺序执行 chunk 大小（env/默认单点解析）。
            from .host_gd import resolve_bail_chunk, resolve_host_wait_ms
            req["bail_chunk"] = resolve_bail_chunk()
            # SEE-1615 §SPEC-HANG：宿主 chunk 等待上限（有界，默认 120s）
            # §SPEC-019（K-1/K-R11）：按选面推导等待上限（显式 > env > 推导
            # > 缺省；样本不足沿用 120 秒缺省）。推导器由上层注入（K-R11：
            # 原实现在本层引用未导入的名字，NameError 被宽泛 except 吞掉
            # 后回落缺省且无报错——推导永远到不了）。
            req["host_wait_ms"] = (self._host_wait_resolver(tests_glob)
                                   if self._host_wait_resolver is not None
                                   else resolve_host_wait_ms())
        # §SPEC-021：目录面上限与会话超时同源（--timeout / 自适应派生经
        # leg_timeout_s 下发，不新增旗标）；脚本清单面的 host_wait_ms 通道
        # 不动（宿主脚本面分支忽略本键）。
        req["dir_wait_ms"] = self._dir_face_cap_ms()
        # §SPEC-P2-R1/D2：红测试物理跳过（脚本+名定位）与 bail/清单无关。
        req["skip_red_tests"] = [list(p) for p in (skip_red_tests or [])]
        # SEE-1610 §SPEC-IMPL：test 级 allowlist（[script, name]/[script, "*"]）。
        req["allow_tests"] = [list(p) for p in (allow_tests or [])]
        # SEE-1728 工作项 A：gut run 常驻请求的预检剔片键（宿主按键分流；
        # mutation 腿不带键 → 具名 fail-fast 拒片语义不变）。
        if drop_unloadable:
            req["drop_unloadable"] = True
        # SEE-1806 批 6：当前测试标记（宿主按键连五信号；mutation 腿
        # 不带键 → req 字节形态不变）。
        if mark_current_test:
            req["mark_current_test"] = True
        req_name = f"req-{leg}-{uuid.uuid4().hex[:8]}.json"
        (work / req_name).write_text(json.dumps(req), encoding="utf-8")
        resp_path = work / "resp.json"
        if resp_path.exists():
            resp_path.unlink()
        # 引擎侧只认固定名 req.json（单腿串行，无并发面）
        os.replace(work / req_name, work / "req.json")
        return resp_path

    def _run_leg_gated(self, leg: int, target_res: str, mutant_sha256: str,
                       closure: list[str], tests_glob: str | None, *,
                       tests_scripts: list[str] | None,
                       baseline_failures: list[str] | None,
                       skip_red_tests: list[tuple[str, str]] | None,
                       allow_tests: list | None,
                       tests_recurse: bool | None = None,
                       drop_unloadable: bool = False,
                       mark_current_test: bool = False) -> WorkerLegResult:
        if not self.dead:
            self.start()  # 惰性启动（同一 run 进程只 spawn 一次）
        if self.dead:
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        self._target_res = target_res  # D-DVP：目标自身 reload 失败 = 位点级 invalid
        resp_path = self._leg_request(
            leg, target_res, mutant_sha256, closure, tests_glob,
            tests_scripts=tests_scripts, baseline_failures=baseline_failures,
            skip_red_tests=skip_red_tests, allow_tests=allow_tests,
            tests_recurse=tests_recurse,
            drop_unloadable=drop_unloadable,
            mark_current_test=mark_current_test)
        t_wait = _wc.time.monotonic()
        resp = self._await_resp(resp_path, leg)
        wait_s = round(_wc.time.monotonic() - t_wait, 6)
        if resp is None:
            if self._host_exit_without_resp(resp_path):
                # SEE-1728 工作项 B（GQT-021）：宿主未回写响应就退出（预检
                # quit(5)、会话致命等）——具名 run_error，不得投影成
                # timeout；只有真等满上限的腿级超时才走下面的 timeout 分支。
                rc = (self.state.proc.returncode
                      if self.state.proc is not None else None)
                self._mark_dead(f"leg {leg} host exited without response "
                                f"(rc={rc}) — host_exit_no_response")
                # §SPEC-018：引擎已不在但保险起见同序停一次再放槽。
                self._stop_engine()
                return WorkerLegResult(leg=leg, fatal=True,
                                       fatal_reason=self.dead_reason,
                                       wait_s=wait_s)
            self._mark_dead(f"leg {leg} response timeout after "
                            f"{self.leg_timeout_s}s (worker hang unrecoverable)")
            # §SPEC-018：超时腿的引擎仍挂着本腿——必须先停再放槽（与
            # close 同序），否则引擎在闸外继续跑。
            self._stop_engine()
            return WorkerLegResult(leg=leg, fatal=True, timeout=True,
                                   fatal_reason=self.dead_reason,
                                   wait_s=wait_s)
        result = self._interpret(leg, resp)
        # §SPEC-010（工作项 G）：合流腿日志经公用入口取诊断（与 gut run
        # 常驻片同源同形）；空日志零条目。
        from . import diagnostics as _diag
        segment = self._leg_log_segment(leg)
        result.gut_diagnostics = _diag.gut_diagnostics(
            "\n".join(segment[1:]) if segment else "", "",
            merged_output=True)
        self.state.legs_run += 1
        if result.fatal:
            self._mark_dead(result.fatal_reason)
        return result

    def _host_exit_without_resp(self, resp_path: Path) -> bool:
        """SEE-1728 工作项 B：None 响应的形态分类——宿主进程已退出且会合
        盘上仍无本腿响应 = 宿主未回写响应就退出（具名 run_error）；
        否则 = 真等满 leg_timeout_s（腿级 timeout 语义不变）。``_await_resp``
        是既有测试接缝（返回契约 dict | None 不得改动），故分类独立于此。"""
        return (self.state.proc is not None
                and self.state.proc.poll() is not None
                and not resp_path.exists())

    def _await_resp(self, resp_path: Path, leg: int) -> dict | None:
        deadline = _wc.time.monotonic() + self.leg_timeout_s
        while _wc.time.monotonic() < deadline:
            if resp_path.exists():
                try:
                    doc = json.loads(resp_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    doc = None
                if isinstance(doc, dict) and int(doc.get("leg", -1)) == leg:
                    resp_path.unlink(missing_ok=True)
                    return doc
            if self.state.proc is not None and self.state.proc.poll() is not None:
                return None
            _wc.time.sleep(0.01)
        return None

    # -- 结果解释与门消费 ------------------------------------------------

    def _target_compile_invalid(self, leg: int, reload_rcs: dict) -> bool:
        """D-DVP：目标成员自身 reload 失败（43 硬解析 / 44 软编译拒绝）= 该
        变异体不可编译 → 位点级 invalid（parity 腿除外——其重载的是原码，
        原件编译状态非变异体责任）。"""
        return leg >= 0 and reload_rcs.get(self._target_res, 0) != 0

    def _interpret(self, leg: int, resp: dict) -> WorkerLegResult:
        r = _leg_result_from_resp(leg, resp)
        r.target_compile_invalid = self._target_compile_invalid(leg, r.reload)
        r.failing_tests = self._leg_failing_names(leg)
        r.failing_scripts = self._leg_failing_scripts(leg)
        reason = self._fatal_reason(r)
        if not reason:
            drift = self._state_drift(r)
            if drift:
                reason = drift
                r.state_drift = True
        if reason:
            r.fatal = True
            r.fatal_reason = reason
        r.ok = (not r.fatal and not r.target_compile_invalid and r.hash_ok
                and r.gut_ran)
        return r

    def _fatal_reason(self, r: WorkerLegResult) -> str:
        """会话致命判定（定案硬规则）：reload 失败 / autoload 交叠 /
        loaded-source 哈希门失配——任一命中即 fatal。目标成员自身的
        reload 失败（43/44）是按位点 invalid，不算会话致命（D-DVP）。"""
        bad_reloads = {m: rc for m, rc in r.reload.items()
                       if rc != 0 and m != self._target_res}
        if bad_reloads:
            return (f"closure reload failed (rc≠0) on "
                    f"{sorted(bad_reloads)} — session fatal, batch "
                    f"invalidation required")
        if r.autoload_in_closure:
            return (f"autoload in reload closure {r.autoload_in_closure} "
                    f"— router exclusion violated at runtime")
        for member, sha in r.source_sha.items():
            disk = sha1_file(
                Path(self.slot_root) / member.removeprefix("res://"))
            if disk is None or disk != sha:
                return (f"loaded-source hash gate fired on {member} "
                        f"(disk={disk} loaded={sha}) — cache/disk divergence")
        return ""

    def _state_drift(self, r: WorkerLegResult) -> str:
        """腿间状态漂移门（D-W2 canary 拦截面扩大）：冷通道每 mutant 一个
        全新进程，连接指纹与 user:// 树逐腿天然全等；worker 常驻进程必须
        达到同一不变量，否则判定不可信（污染 → 假 kill / 假 survived）。
        参考基线锚定在**首个真实 mutant 腿**（leg>=0；parity 腿 -1 只比对
        判定不锚定指纹——D-DVP 实测：首次 GUT 运行的一次性 user:// 生成
        会使 parity 态与稳态腿不同，锚在 parity 会造成逐腿 0 风暴式误致命）。"""
        st = self.state
        if r.leg < 0:
            return ""  # parity 腿（-1）不参与漂移门：既不比对也不锚定参考
        if not r.gut_ran:
            # 非 GUT 执行腿（位点级 compile-invalid 等跳过 GUT 的腿）指纹无
            # 意义（wipe 后空树）——不参与比对也不得锚定参考（D-DVP 实测：
            # 空锚定会造成 ref=0 vs 35 的风暴式误致命）。
            return ""
        if st.ref_connections is None:
            st.ref_connections = list(r.connections)
            st.ref_user_files = list(r.user_files)
            return ""
        if r.connections != st.ref_connections:
            return (f"connection fingerprint drift at leg {r.leg} "
                    f"(ref={len(st.ref_connections)} entries, "
                    f"now={len(r.connections)}) — inter-leg state pollution, "
                    f"session fatal")
        if r.user_files != st.ref_user_files:
            return (f"user:// tree drift at leg {r.leg} "
                    f"(ref={len(st.ref_user_files)} files, "
                    f"now={len(r.user_files)}) — inter-leg state pollution, "
                    f"session fatal")
        return ""

    def _leg_log_segment(self, leg: int) -> list[str]:
        """按腿 marker 抽取该腿日志分段（失败名/脚本头/执行账共用判据）。

        会话未启动（无日志面）→ 空分段：投影面在 start 前调用也安全。"""
        log = getattr(self, "_log_path", None)
        if log is None:
            return []
        seg: list[str] = []
        begin = f"GQT_WORKER_LEG_BEGIN {leg}"
        end = f"GQT_WORKER_LEG_END {leg} "
        try:
            for line in log.read_text(encoding="utf-8",
                                      errors="replace").splitlines():
                if end in line:
                    if seg:
                        break
                    continue
                if begin in line:
                    seg = [line]
                    continue
                if seg:
                    seg.append(line)
        except OSError:
            return []
        return seg

    def _leg_failing_names(self, leg: int) -> set[str]:
        """从 worker 日志文件抽取该腿分段并解析失败测试名（M0 同判据）。"""
        from .parse import _parse_failing_tests

        return _parse_failing_tests("\n".join(self._leg_log_segment(leg)))

    def _leg_failing_scripts(self, leg: int) -> set[tuple[str, str]]:
        """同分段的脚本限定失败集 {(script_res_path, test_name)}（D2）。

        GUT 9.6 每脚本先打印完整 res:// 路径标题；无标题（截断/Summary
        段）的失败归属通配 "*"。"""
        from .parse import parse_failures_with_scripts

        return parse_failures_with_scripts("\n".join(self._leg_log_segment(leg)))

    def _leg_executed_scripts(self, leg: int) -> set[str]:
        """同分段内实际执行脚本的 res:// 头集（C3-R23 V1 判据单源）。

        与失败集同一段落解析——失败脚本只是其子集，执行账必须来自
        「谁真的跑了」的脚本头，不得以失败集冒充执行集。"""
        from .parse import executed_script_headers

        return executed_script_headers("\n".join(self._leg_log_segment(leg)))

    def _mark_dead(self, reason: str) -> None:
        self.dead = True
        self.dead_reason = reason
        print(f"mutation worker: SESSION FATAL — {reason} "
              f"(respawn + batch invalidation + cold rerun)", file=sys.stderr)

    def invalidate_window(self) -> int:
        """自上次 canary 以来的腿数（整批作废窗口，runner 侧冷重跑）。"""
        since = self.state.last_canary_leg
        return self.state.legs_run - (since + 1) if since >= 0 else self.state.legs_run

    def note_canary(self) -> None:
        self.state.last_canary_leg = self.state.legs_run



# ======================================================================
# 标准常驻会话形态（定案三入口之二）：<800 行纪律私有拆分——定义体在
# 私有 ``_resident_std``，本层再导出保持公开模块面与 ``open_session``
# 工厂零变化（同 ``workspace``/``_prewarm`` 拆分先例；权威 WorkerSession
# 与其既有补丁接缝仍居本模块）。
# ======================================================================

from ._resident_std import ResidentSession  # noqa: E402,F401
