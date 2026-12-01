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
不做顶层直接绑定短路。另提供定案的标准常驻会话形态
``ResidentSession``（``open_session`` 工厂 → ``run(request)`` / ``close()``）：
包装权威 ``WorkerSession``，投影 ``RunResult``，带插桩钩子的腿 fail-loud
拒绝常驻（定案硬性路由规则）。"""

from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .host_gd import (  # marker/宿主 GD/顺序执行旋钮的唯一定义点
    SCRIPTS_FAIL_MARKER,
    SEQUENTIAL_RUNNER_GD,
    WORKER_HOST_GD,
)
from .parse import GUT_SCRIPT_RES_PATH
from .types import (InstrumentedLegColdOnlyError,
                    ResidentSlotRequiredError,
                    ResidentUnsupportedRequestError, RunRequest,
                    RunResult, WorkspaceMismatchError)
from .workspace import Workspace, sha1_file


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
    failing_tests: set[str] = field(default_factory=set)
    failing_scripts: set[tuple[str, str]] = field(default_factory=set)
    user_files: list[str] = field(default_factory=list)
    connections: list[list] = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    bail_info: dict | None = None
    skip_red_info: dict | None = None
    allow_info: dict | None = None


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
                 env_extra: dict | None = None):
        self.slot_root = str(slot_root)
        self.project_root = project_root
        self.kind = kind
        self.godot_bin = godot_bin
        self.leg_timeout_s = leg_timeout_s
        self.env_extra = dict(env_extra or {})
        self.state = _SessionState()
        self.dead = False
        self.dead_reason = ""
        # §SPEC-202：累计 boot 耗时（秒）——respawn 会话由调用方收割后清零
        self.boot_s = 0.0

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
        env = dict(os.environ)
        # per-process user:// 隔离（与 M0 同款）；win64/WSLENV 语义复用
        # inject.mutant_env 的通道判定
        from .engine import detect_binary_kind, make_user_dir, mutant_env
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
        # stdout 落盘（诊断面）：崩溃时 boot 失败错误带回尾段
        self._log_path = work / "worker-log.txt"
        log_fh = open(self._log_path, "w", encoding="utf-8")
        self.state.proc = _wc.subprocess.Popen(
            argv, cwd=self.slot_root, env=env,
            stdout=log_fh, stderr=_wc.subprocess.STDOUT, text=True)
        self.state.log_fh = log_fh
        self._await_boot()
        self.boot_s += _wc.time.monotonic() - t_boot

    def _godot_command(self) -> str:
        from .engine import godot_command
        return godot_command()

    def _project_path(self) -> str:
        from .engine import godot_project_path
        return godot_project_path(self.slot_root, self.kind)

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
        """引擎停止序列（stop → wait(10s) → kill）：close 与腿超时路径
        共用同一顺序（§SPEC-018：放槽前引擎必须已停）。"""
        work = Path(self.slot_root) / WORKER_DIRNAME
        if work.is_dir():
            (work / "stop").write_text("1", encoding="utf-8")
        if self.state.proc is not None:
            try:
                self.state.proc.wait(timeout=10)
            except _wc.subprocess.TimeoutExpired:
                self.state.proc.kill()
                self.state.proc.wait(timeout=5)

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
                ) -> WorkerLegResult:
        """执行一条 R-C 腿；任何致命形态标记 self.dead 并如实返回。

        tests_scripts 在场（SEE-1606 §SPEC-P3 路线 A）= 脚本顺序执行 +
        新增失败早停；缺席 = 既有单次 add_directory/test_scripts 形态。

        §SPEC-018：本条腿执行期间持真实仓根槽（含惰性 spawn 与 boot），
        空闲让出；释放前确保这条腿的引擎已停——超时路径与任何异常路径
        都先 stop/kill 再放槽，引擎不得在闸外继续跑。同一执行上下文
        （会话）任一时刻至多一条腿在跑，即至多占 1 槽。
        """
        gate = _wc.GlobalGodotGate(self.project_root)
        gate.__enter__()
        try:
            return self._run_leg_gated(
                leg, target_res, mutant_sha256, closure, tests_glob,
                tests_scripts=tests_scripts,
                baseline_failures=baseline_failures,
                skip_red_tests=skip_red_tests, allow_tests=allow_tests,
                tests_recurse=tests_recurse)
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

    def _run_leg_gated(self, leg: int, target_res: str, mutant_sha256: str,
                       closure: list[str], tests_glob: str | None, *,
                       tests_scripts: list[str] | None,
                       baseline_failures: list[str] | None,
                       skip_red_tests: list[tuple[str, str]] | None,
                       allow_tests: list | None,
                       tests_recurse: bool | None = None) -> WorkerLegResult:
        if not self.dead:
            self.start()  # 惰性启动（同一 run 进程只 spawn 一次）
        if self.dead:
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        work = Path(self.slot_root) / WORKER_DIRNAME
        self._target_res = target_res  # D-DVP：目标自身 reload 失败 = 位点级 invalid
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
            req["host_wait_ms"] = resolve_host_wait_ms()
        # §SPEC-021：目录面上限与会话超时同源（--timeout / 自适应派生经
        # leg_timeout_s 下发，不新增旗标）；脚本清单面的 host_wait_ms 通道
        # 不动（宿主脚本面分支忽略本键）。
        req["dir_wait_ms"] = self._dir_face_cap_ms()
        # §SPEC-P2-R1/D2：红测试物理跳过（脚本+名定位）与 bail/清单无关。
        req["skip_red_tests"] = [list(p) for p in (skip_red_tests or [])]
        # SEE-1610 §SPEC-IMPL：test 级 allowlist（[script, name]/[script, "*"]）。
        req["allow_tests"] = [list(p) for p in (allow_tests or [])]
        req_name = f"req-{leg}-{uuid.uuid4().hex[:8]}.json"
        (work / req_name).write_text(json.dumps(req), encoding="utf-8")
        resp_path = work / "resp.json"
        if resp_path.exists():
            resp_path.unlink()
        # 引擎侧只认固定名 req.json（单腿串行，无并发面）
        os.replace(work / req_name, work / "req.json")
        resp = self._await_resp(resp_path, leg)
        if resp is None:
            self._mark_dead(f"leg {leg} response timeout after "
                            f"{self.leg_timeout_s}s (worker hang unrecoverable)")
            # §SPEC-018：超时腿的引擎仍挂着本腿——必须先停再放槽（与
            # close 同序），否则引擎在闸外继续跑。
            self._stop_engine()
            return WorkerLegResult(leg=leg, fatal=True,
                                   fatal_reason=self.dead_reason)
        result = self._interpret(leg, resp)
        self.state.legs_run += 1
        if result.fatal:
            self._mark_dead(result.fatal_reason)
        return result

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
        r = WorkerLegResult(
            leg=leg,
            hash_ok=bool(resp.get("hash_ok")),
            reload={str(k): int(v) for k, v in
                    (resp.get("reload") or {}).items()},
            source_sha={str(k): str(v) for k, v in
                        (resp.get("source_sha") or {}).items()},
            autoload_in_closure=list(resp.get("autoload_in_closure") or []),
            gut_ran=bool(resp.get("gut_ran")),
            dir_capped=bool(resp.get("dir_capped")),
            dir_wait_ms=(_int_or_none(resp.get("dir_wait_ms"))),
            pass_count=int(resp.get("pass", 0)),
            fail_count=int(resp.get("fail", 0)),
            tests_ran=_int_or_none(resp.get("tests_ran")),
            user_files=list(resp.get("user_files") or []),
            connections=list(resp.get("connections") or []),
            timings=dict(resp.get("timings") or {}),
            bail_info=_bail_info_of(resp),
            skip_red_info=_dict_or_none(resp, "skip_red"),
            allow_info=_dict_or_none(resp, "allow"),
        )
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
                 godot_bin: str | None = None):
        if workspace.slot_root is None:
            raise ResidentSlotRequiredError(
                "resident session requires a slot workspace "
                "(Workspace.slot) — host script and rendezvous dir must "
                "live inside the project tree")
        self.workspace = workspace
        self._session = WorkerSession(
            workspace.slot_root, workspace.project_root, workspace.kind,
            godot_bin=godot_bin, leg_timeout_s=leg_timeout_s,
            env_extra=env_extra)

    # -- 标准会话形态 ----------------------------------------------------

    def run(self, request: RunRequest) -> RunResult:
        """逐腿执行并投影 ``RunResult``（定案标准会话形态）。

        常驻进程 spawn 一次：引擎 env / 隔离形态 / 宿主脚本在 spawn 时
        定死。请求里携带会话不可承载的字段时 **fail-loud 具名拒绝**
        （``ResidentUnsupportedRequestError``），不静默丢弃——出路是
        ``open_session`` 会话级注入或改走冷通道。"""
        if request.pre_run_scripts or request.extra_argv:
            raise InstrumentedLegColdOnlyError(
                "instrumented legs (pre_run_scripts/extra_argv) cannot use "
                "the resident backend — hook sinks drain at process exit "
                "(NOTIFICATION_PREDELETE); route this leg to the cold "
                "channel")
        if request.workspace is not None and request.workspace != self.workspace:
            raise WorkspaceMismatchError(
                "request workspace does not match the session workspace — "
                "legs must not run against a different slot")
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
        if request.timeout_s != self._session.leg_timeout_s:
            raise ResidentUnsupportedRequestError(
                f"timeout_s={request.timeout_s} differs from the session "
                f"leg_timeout_s={self._session.leg_timeout_s} — open_session "
                "with the requested timeout or route this leg to the cold "
                "channel")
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
        if request.script != GUT_SCRIPT_RES_PATH:
            raise ResidentUnsupportedRequestError(
                "resident host script is fixed (WORKER_HOST_GD); request "
                f"script {request.script!r} cannot apply — route this leg "
                "to the cold channel")
        sel = request.selection
        leg = self._session.run_leg(
            leg=self._session.state.legs_run,
            target_res="", mutant_sha256="", closure=[],
            tests_glob=sel.tests_glob,
            tests_scripts=list(sel.scripts) or None,
            tests_recurse=sel.recurse)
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

    def _project(self, leg: WorkerLegResult,
                 request: RunRequest) -> RunResult:
        """``WorkerLegResult`` → ``RunResult``（M7 统一入口的投影契约面）。

        状态映射（定案失败语义表）：会话致命 / 哈希门失配 / 位点级编译
        拒绝 → ``run_error``；目录面上限证据（``dir_capped``，宿主具名
        超线）→ ``timeout``（``rc=None``：超时无权威退出码）；未跑 GUT →
        ``not_run``；跑且有失败 → ``failed``；否则 ``passed``。优先级：
        fatal > 哈希/编译拒绝 > timeout > not_run > failed > passed。
        ``executed_scripts`` 来自腿日志分段的 res:// 头集（执行账权威），
        失败脚本只是其子集。"""
        if leg.fatal:
            status, rc = "run_error", 1
        elif leg.target_compile_invalid or not leg.hash_ok:
            status, rc = "run_error", 1
        elif leg.dir_capped:
            status, rc = "timeout", None
        elif not leg.gut_ran:
            status, rc = "not_run", 0
        elif leg.fail_count > 0:
            status, rc = "failed", 1
        else:
            status, rc = "passed", 0
        return RunResult(
            status=status, rc=rc,
            tail="",
            elapsed_s=float(leg.timings.get("gut_ms", 0)) / 1000.0,
            transport="resident", source="structured",
            tests_ran=leg.tests_ran,
            pass_count=leg.pass_count, fail_count=leg.fail_count,
            failing_tests=sorted(leg.failing_tests),
            failing_pairs=sorted(leg.failing_scripts),
            executed_scripts=sorted(self._session._leg_executed_scripts(leg.leg)),
            evidence={
                "hash_ok": leg.hash_ok,
                "target_compile_invalid": leg.target_compile_invalid,
                "state_drift": leg.state_drift,
                "fatal": leg.fatal, "fatal_reason": leg.fatal_reason,
                "reload": dict(leg.reload),
                "source_sha": dict(leg.source_sha),
                "autoload_in_closure": list(leg.autoload_in_closure),
                "user_files": list(leg.user_files),
                "connections": [list(c) for c in leg.connections],
                "timings": dict(leg.timings),
                "bail": leg.bail_info, "skip_red": leg.skip_red_info,
                "allow": leg.allow_info,
                "dir_capped": leg.dir_capped,
                "dir_wait_ms": leg.dir_wait_ms,
            },
            label=request.label,
        )
