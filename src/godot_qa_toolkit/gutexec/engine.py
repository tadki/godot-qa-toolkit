"""gutexec 启动层（SEE-1679 M3 零行为抽取的物理落点）。

Godot 引擎「找到并拉起」的全部通用原语，一个文件一个出处：

- 二进制解析链：``godot_command()`` / ``detect_binary_kind()`` /
  ``godot_project_path()`` / ``apply_godot_bin_override()`` /
  ``godot_launch_issue()``——GQT_GODOT_BIN 全局默认、命令级覆盖同语义
  （原 ``mutation/inject.py``，逐字节搬移）；
- 真实拉起点 ``spawn_godot()``（内核级启动失败 → BinaryConfigError）；
- 查版本与导入用的同步拉起原语 ``run_godot()``（SEE-1704 M6：只统一「创建
  Godot 进程」这一动作与 capture/text 形态，超时、cwd、env 与异常语义由调用方
  给定）；
- 常驻 worker 的拉起原语 ``spawn_resident_worker()``（SEE-1705 M7：从
  ``gutexec/resident.py`` 的 ``WorkerSession.start`` 并入；薄 Popen，argv、
  cwd、env、stdout、stderr、text 与并入前一致，Popen 抛出的异常原样上抛）；
- 统一层拉起账接缝（SEE-1705 M7，运行态门 G6）：上面三个拉起原语每次拉起
  各留一条带发起模块的记录，实现与开关在私有模块 ``_launch_ledger.py``
  （``GQT_G6_LEDGER`` 不在时零写入、零行为差异）；
- per-process ``user://`` 隔离与临时文件登记表（原 inject）；
- 跨进程并发闸 ``GlobalGodotGate``（原 ``mutation/godot_gate.py``）；
- 一次性 HOME/XDG/TMPDIR 隔离环境 ``isolated_godot_env()``（原
  ``gherkin/isolation.py``）。

``src/`` 内直接创建 Godot 进程的代码只允许出现在本文件，由静态 lint S8 守住；
豁免清单为空集，清单见 ``tests/unit/lint_rules_see1658_s8.py``。

叶包纪律：本包不 import mutation / measurement / gherkin / coverage。
"""

from __future__ import annotations


import atexit
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from ._launch_ledger import begin as _g6_begin  # noqa: F401 — 测试补丁位
from ._launch_ledger import end as _g6_end

try:
    import fcntl
except ImportError:  # pragma: no cover - 原生 Windows 等：降级放行
    fcntl = None

# SEE-1720 M-5：PDEATHSIG 句柄在**模块导入期**预备——preexec 里禁止
# import（Python 文档明令：多线程父进程下 fork+import 可能死锁，表现为
# 引擎拉不起来等到超时）；非 glibc（musl 等）取不到句柄时降级放行并
# 一次性披露（M-4 的孤儿兜底在该平台不可用，如实可见）。
try:
    import ctypes as _ctypes
    _LIBC = _ctypes.CDLL("libc.so.6", use_errno=True)
    _PDEATHSIG_READY = True
except Exception:  # noqa: BLE001 — 非 glibc / 无 ctypes：降级放行
    _LIBC = None
    _PDEATHSIG_READY = False
_PDEATHSIG_DISCLOSED = False

# ======================================================================
# §1 二进制解析链 + spawn + user:// 隔离（原 mutation/inject.py 整体搬移，
# 函数体逐字节一致）
# ======================================================================


ENV_MUTATION_CFG = "GQT_MUTATION_CFG"

# SEE-1720 §SPEC-003（Owner 2026-12-09 09:05 裁决：内存上限撤销）：
# 等槽等待上限动态推导（4×腿超时，地板 60s），env 显式值优先
# （口径与 resolve_arm_timeout 一致）。内存上限整线撤除
# （engine/parse/cold/arms/gutrun/types/tests/docs），gate_wait_timeout
# 线与进程组回收、PDEATHSIG 保留。
ENV_GATE_WAIT_TIMEOUT_S = "GQT_GATE_WAIT_TIMEOUT_S"
_GATE_WAIT_FLOOR_S = 60
_GATE_WAIT_SCALE = 4

_PDEATHSIG_DISCLOSED = False


def resolve_gate_wait_s(timeout_s: "int | float") -> "tuple[int, str]":
    """等槽等待上限 (秒, 来源)：显式 env 优先，否则按规模推导——决策
    单源 perf（§4.6 薄委托，SEE-1803 第 3 轮；env 名与语义保留）。"""
    from . import perf
    return perf.gate_wait_decision(int(timeout_s),
                                   os.environ.get(ENV_GATE_WAIT_TIMEOUT_S,
                                                  ""))


def gate_accepts_wait(gate_cls) -> bool:
    """闸类是否声明 ``wait_timeout_s`` 形参（或缺省吞 ``**kwargs``）。

    接缝补丁与缺省闸常是同一模块属性（恒等检查区分不了），签名探测
    能收窄到「类声明接受该形参」——旧测试假闸不受影响，真闸必得上限。
    """
    import inspect
    try:
        params = inspect.signature(gate_cls.__init__).parameters
    except (TypeError, ValueError):
        return False
    if any(pp.kind is inspect.Parameter.VAR_KEYWORD
           for pp in params.values()):
        return True
    return "wait_timeout_s" in params


class GateWaitTimeoutError(RuntimeError):
    """跨进程槽位闸等待超限（SEE-1720 §SPEC-003：等槽有上限）。

    具名失败：不放宽为放行（闸缺资源时的告警放行仅限 flock 不可用等
    环境坏档）；``cap_s``/``source`` 随异常携带，供冷通道转具名状态。"""

    def __init__(self, message: str, cap_s: "float | None" = None,
                 source: str = ""):
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


def _disclose_pdeathsig_once() -> None:
    global _PDEATHSIG_DISCLOSED
    if _PDEATHSIG_DISCLOSED or _PDEATHSIG_READY or os.name != "posix":
        return
    _PDEATHSIG_DISCLOSED = True
    print("gqt engine pdeathsig: libc handle unavailable — engines will "
          "outlive the gqt process on this platform", file=sys.stderr)


def _engine_spawn_preexec() -> "tuple | None":
    """构造引擎 preexec：(fn, pid_reader)。

    preexec 在 fork 后 exec 前的**单线程**子进程内运行，只做无锁
    系统调用（write 自身 pid 回父进程 / prctl PDEATHSIG）——不 import、不
    取分配器之外的锁（fork 安全；Arms 扇出从线程池拉起）。pid 侧管道
    让父进程在 run() 抛 TimeoutExpired 后仍能按**进程组**补杀（run()
    只杀直接子进程，孙进程会残留）。无 POSIX 平台返回 None
    （无进程组语义平台按原行为）。"""
    if os.name != "posix":
        return None
    r, w = os.pipe()
    try:
        def _apply() -> None:
            # 子进程侧：先报 pid 再设死亡信号（两步都不可抛——preexec
            # 异常会让拉起整体失败，兜底不得反噬正常路径）。
            try:
                os.write(w, str(os.getpid()).encode())
            except OSError:
                pass
            # SEE-1720 M-4/M-5：PR_SET_PDEATHSIG(SIGKILL)——引擎随 gqt
            # 进程消亡（独立 session 之后，调用方按进程组杀不再连带引擎；
            # gqt 自身被 SIGKILL 时引擎曾残留为孤儿）。句柄已在模块导入期
            # 预备（preexec 不 import）；fork 与 prctl 之间父进程先死的
            # 竞态用 getppid 复查兜底（已被过继即自尽）。
            if _LIBC is not None:
                try:
                    _LIBC.prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG = 1
                    if os.getppid() == 1:
                        os._exit(0)
                except Exception:  # noqa: BLE001 — 兜底失败不阻断拉起
                    pass

        def _read_pid() -> "int | None":
            try:
                os.close(w)
            except OSError:
                pass
            try:
                data = b""
                while True:
                    chunk = os.read(r, 16)
                    if not chunk:
                        break
                    data += chunk
                return int(data) if data else None
            except (OSError, ValueError):
                return None
            finally:
                try:
                    os.close(r)
                except OSError:
                    pass

        return _apply, _read_pid
    except BaseException:
        try:
            os.close(r)
            os.close(w)
        except OSError:
            pass
        raise


def _kill_process_group(proc: subprocess.Popen) -> None:
    """整组回收：SIGKILL 打到进程组（孙进程一并）；组不可得（假进程/
    已死/无组）退回单进程 kill（幂等，进程已死时静默）。"""
    _kill_pid_group(getattr(proc, "pid", None), proc)


def _kill_pid_group(pid: "int | None", fallback_proc=None) -> None:
    if pid:
        pgid = None
        try:
            pgid = os.getpgid(pid)  # 进程活着 → 精确 pgid（无复用风险）
        except OSError:
            # 组长已被收割（run() 超时路径先杀后抛）：start_new_session
            # 下 pid 即 pgid，组内孙进程仍使组存活——直接按 pid 补杀。
            pgid = pid
        try:
            os.killpg(pgid, signal.SIGKILL)
            return
        except OSError:
            pass
    if fallback_proc is not None:
        try:
            fallback_proc.kill()
        except (OSError, AttributeError):
            pass


def _run_godot_process(argv: list, kwargs: dict,
                       timeout: "float | None") -> subprocess.CompletedProcess:
    """引擎执行统一体：**保持 subprocess.run 为接缝面**（全仓测试以
    gengine.subprocess.run 补丁观察 argv/env——不得改接缝），叠加
    独立进程组 + 引擎随 gqt 进程消亡（PDEATHSIG）+ 超时按组补杀。
    正常完成的返回值与异常语义逐位同 subprocess.run。"""
    popen_kwargs = dict(kwargs)
    kw_timeout = popen_kwargs.pop("timeout", None)
    timeout = timeout if timeout is not None else kw_timeout
    pre = None
    pid_reader = None
    if os.name == "posix":
        popen_kwargs.setdefault("start_new_session", True)
        pre = _engine_spawn_preexec()
        if pre is not None:
            popen_kwargs["preexec_fn"], pid_reader = pre
    try:
        return subprocess.run(argv, timeout=timeout, **popen_kwargs)
    except subprocess.TimeoutExpired:
        if pid_reader is not None:
            # run() 只杀直接子进程：按组补杀残留孙进程后原样上抛。
            _kill_pid_group(pid_reader())
        raise
    finally:
        if pid_reader is not None:
            pid_reader()  # 读尽并双关（timeout 路径重入为幂等 no-op）

# 二进制类型判定结果缓存（per-process）：mutant 循环内每 mutant 调
# mutant_env，PATH 扫描/子进程探测不该重复付；显式 env 变更经 detect
# 强制参数绕过缓存。
_BINARY_KIND_CACHE: str | None = None


def detect_binary_kind(*, refresh: bool = False) -> str:
    """目标 godot 二进制类型 ∈ {"win64", "linux"}（§SPEC-012 平台分支判据）。

    cli 层（mutation 子命令）在 dispatch 前调用一次并注入 env 判定；
    mutant_env 内部经此取类型。无法解析 → win64（现网缺省，行为不变）。
    """
    _iso_mod = __import__('godot_qa_toolkit.gutexec.paths', fromlist=["x"])  # noqa: PLC0415
    _kind_of_executable = _iso_mod._kind_of_executable
    global _BINARY_KIND_CACHE
    if _BINARY_KIND_CACHE is not None and not refresh:
        return _BINARY_KIND_CACHE
    resolved = resolved_godot_path()
    kind = _kind_of_executable(resolved) if resolved else "win64"
    _BINARY_KIND_CACHE = kind
    return kind


def godot_command() -> str:
    """启动 argv 首元：与 detect_binary_kind() 同一解析源（发现三修复）。

    断连根因：判定吃 GQT_GODOT_BIN/PATH 解析、启动 argv 硬编码 "godot"
    （PATH 首匹配）——显式 env 指向 Linux ELF 时实际拉起的仍是 win64
    wrapper，env 通道与引擎类型错配。同源化后：显式 env → 该路径；PATH
    → PATH 首匹配绝对路径；均无 → 字面量 "godot"（现网缺省不变）。
    """
    return resolved_godot_path() or "godot"


# ELF ident 完整长度（e_ident[EI_NIDENT]=16）：§SPEC-079 C 伪 ELF 判别


def spawn_godot(argv: list, **kwargs):
    """§SPEC-079 B/C：真实拉起点兜底（双防线之二）——内核级启动失败
    （ENOENT/ENOEXEC/…）统一转 BinaryConfigError 领域错误，杜绝裸
    traceback。静态前置校验只做轻量预判，最终语义以实际 exec 为准；
    测试 mock（subprocess.run 替换）不触及本层，因此无 godot CI 形态
    的既有 mocked 用例不再被入口预检拦截（B：延迟到实际拉起点）。
    超时等其余异常原样上抛（与 subprocess 语义一致）。

    SEE-1720 §SPEC-003（Owner 2026-12-09 09:05 裁决：内存上限撤销）：
    引擎子进程一律独立进程组（POSIX）；超时先整组回收（SIGKILL 打组）
    再按原契约抛 TimeoutExpired——载荷与 subprocess.run 逐位一致，正常
    完成返回 CompletedProcess 形态不变。接缝面仍是 subprocess.run。"""
    _iso_mod = __import__('godot_qa_toolkit.gutexec.paths', fromlist=["x"])  # noqa: PLC0415
    BinaryConfigError = _iso_mod.BinaryConfigError
    _is_path_form = _iso_mod._is_path_form
    token = _g6_begin(argv)
    launched = False
    try:
        try:
            timeout = kwargs.get("timeout")
            _disclose_pdeathsig_once()
            r = _run_godot_process(argv, kwargs, timeout)
            launched = True
            return r
        except subprocess.TimeoutExpired:
            launched = True  # 进程已起、超时被杀——引擎账会有对应条目
            raise
        except FileNotFoundError as e:
            cmd = str(argv[0]) if argv else ""
            if not os.path.isabs(cmd) and not _is_path_form(cmd):
                raise BinaryConfigError(
                    f"godot binary not found in PATH: {cmd} "
                    f"(set GQT_GODOT_BIN or --godot-bin)") from e
            raise BinaryConfigError(
                f"godot binary not found or not executable: {cmd} "
                f"(set GQT_GODOT_BIN or --godot-bin)") from e
        except OSError as e:
            cmd = str(argv[0]) if argv else ""
            raise BinaryConfigError(
                f"godot binary not executable (exec format error): {cmd}: "
                f"{e} (set GQT_GODOT_BIN or --godot-bin)") from e
    finally:
        _g6_end(token, launched)


def run_godot(argv: list, *, timeout: float, cwd: str | None = None,
              env: dict | None = None) -> subprocess.CompletedProcess:
    """SEE-1704 M6 启动层归一：查版本 / 导入这类轻量 Godot 子进程的统一
    执行原语。argv 首元由调用方按既有解析链给出（godot_command() 或各
    站点自己的探测路径——探测失败语义各异，不在此收口），本原语只统一
    「创建 Godot 进程」这一动作与 capture/text 形态；超时、cwd、env 按
    调用方既有契约原样透传，异常语义与 subprocess.run 一致（各站点按
    自己的 except 集接住）。src/ 内直接创建 Godot 进程的代码只允许出现
    在本文件（lint S8，豁免清单见 tests/unit/lint_rules_see1658_s8.py）。

    SEE-1720 §SPEC-003：同样独立进程组 + 超时整组回收；
    OSError 保持原样上抛（本原语不转 BinaryConfigError——调用方按
    OSError/TimeoutExpired 接住，契约不因进程组回收改变）。接缝面仍是
    subprocess.run。"""
    token = _g6_begin(argv)
    launched = False
    try:
        r = _run_godot_process(
            argv, {"capture_output": True, "text": True,
                   "cwd": cwd, "env": env}, timeout)
        launched = True
        return r
    except subprocess.TimeoutExpired:
        launched = True
        raise
    except OSError:
        launched = False
        raise
    finally:
        _g6_end(token, launched)


def spawn_resident_worker(argv: list, *, cwd: str, env: dict,
                          stdout_fh) -> subprocess.Popen:
    """常驻 worker 引擎进程的唯一拉起原语（SEE-1705 M7 自
    ``gutexec/resident.py`` 并入：``src/`` 内 Godot 进程创建只在本文件，
    S8 豁免清单已无条目）。argv/cwd/env/stdout/stderr/text
    形态与并入前逐字节一致；``Popen`` 抛出的异常原样上抛（不转
    ``BinaryConfigError``）。stdout 由调用方持有（worker-log.txt 诊断落
    盘），stderr 合流 STDOUT。

    SEE-1720 §SPEC-003：独立进程组（worker 的整组回收由
    ``resident.py`` 持 proc 句柄经 ``_kill_process_group`` 执行）。"""
    token = _g6_begin(argv)
    worker_kwargs: dict = {}
    pid_reader = None
    if os.name == "posix":
        worker_kwargs["start_new_session"] = True
        pre = _engine_spawn_preexec()
        if pre is not None:
            worker_kwargs["preexec_fn"], pid_reader = pre
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stdout_fh,
                                stderr=subprocess.STDOUT, text=True,
                                **worker_kwargs)
        _disclose_pdeathsig_once()
    except BaseException:
        _g6_end(token, False)
        raise
    finally:
        if pid_reader is not None:
            pid_reader()  # 读尽并双关 pid 侧管道（worker 持 proc 句柄回收）
    _g6_end(token, True)
    return proc


def spawn_worker_engine(argv: list, *, cwd, env) -> subprocess.Popen:
    """Gherkin 常驻 worker 引擎的拉起原语（SEE-1720 H-5/H-6）。

    与 spawn_godot / spawn_resident_worker 同一套进程形态：独立进程组
    （shutdown 的 killpg 打到 worker 自己的组，不再误伤调用方 CLI）、
    PR_SET_PDEATHSIG（gqt 死则引擎随亡）。通道形态 = stdin/stdout 双
    PIPE + text（verdict 行往返），与迁出前的裸 Popen 逐字节一致；
    Popen 异常原样上抛。内存上限已按 Owner 2026-12-09 09:05 裁决撤销。"""
    # SEE-1728 §SPEC-010（G-R7）：stderr 也接 PIPE——引擎的 Parse Error
    # 走 stderr，先前继承父进程直打终端，诊断透传拿不到它（可见性变化
    # 已在契约写明）。
    worker_kwargs: dict = {"stdin": subprocess.PIPE,
                           "stdout": subprocess.PIPE,
                           "stderr": subprocess.PIPE, "text": True}
    pid_reader = None
    if os.name == "posix":
        worker_kwargs["start_new_session"] = True
        pre = _engine_spawn_preexec()
        if pre is not None:
            worker_kwargs["preexec_fn"], pid_reader = pre
    token = _g6_begin(argv)
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, **worker_kwargs)
        _disclose_pdeathsig_once()
    except BaseException:
        _g6_end(token, False)
        raise
    finally:
        if pid_reader is not None:
            pid_reader()
    _g6_end(token, True)
    return proc


def _linux_env(cfg_fs: str, user_dir: str | None) -> tuple[dict, str]:
    """linux 原生通道（§SPEC-012 发现一修复）：cfg/env 原生形态。

    P1 实证两形态缺口：UNC cfg → linux 引擎静默无效化注入（10/10 静默
    survived）；UNC user:// 与原生 impl 混合根 → SIGABRT。原生通道：
    XDG_DATA_HOME 原生 Linux 路径、不设 APPDATA（win64-only 语义）、
    不设 WSLENV（Linux godot 原生继承 env，WSLENV 无副作用也无需放行）。
    """
    env: dict[str, str] = {}
    if user_dir:
        env["XDG_DATA_HOME"] = user_dir
    env[ENV_MUTATION_CFG] = cfg_fs
    return env, cfg_fs


def mutant_env(cfg_fs: str, user_dir: str | None) -> tuple[dict | None, str]:
    """单 mutant 子进程 env（beacon cfg 经 env 注入宿主）。

    返回（env_extra, cfg_fs_path）；按目标 godot 二进制类型选通道
    （§SPEC-012 平台分支）。cfg 由调用方写入并负责清理。
    """
    _iso_mod = __import__('godot_qa_toolkit.gutexec.paths', fromlist=["x"])  # noqa: PLC0415
    _win_env = _iso_mod._win_env
    kind = detect_binary_kind()
    if kind == "linux":
        return _linux_env(cfg_fs, user_dir)
    return _win_env(cfg_fs, user_dir)


# ======================================================================
# §2 跨进程 godot 并发闸（原 mutation/godot_gate.py 整体搬移）
# ======================================================================


_warned_no_fcntl = False


def slot_capacity() -> int:
    """槽位容量：env 可调，缺省 = max(2, cpu//2)——决策单源 perf（§4.6
    薄委托，SEE-1803 第 3 轮；env 名与语义保留）。"""
    _iso_mod = __import__('godot_qa_toolkit.gutexec.isolation', fromlist=["x"])  # noqa: PLC0415
    ENV_GLOBAL_SLOTS = _iso_mod.ENV_GLOBAL_SLOTS
    from . import perf
    return perf.slot_capacity_decision(os.environ.get(ENV_GLOBAL_SLOTS, ""),
                                       os.cpu_count())


def slots_dir(project_root: str) -> Path:
    return Path(project_root) / ".qa-cache" / "gqt-godot-slots"


class GlobalGodotGate:
    """with 语义的跨进程槽位闸：进入占一槽，退出释放；flock 缺失则透明放行。

    SEE-1720 §SPEC-003：``wait_timeout_s`` 给定时等待有上限，超限抛
    具名 :class:`GateWaitTimeoutError`（fd 零残留，不放宽为放行）；
    ``None``（缺省）保持既有无限等待语义。"""

    def __init__(self, project_root: str, capacity: int | None = None,
                 wait_timeout_s: float | None = None):
        self.project_root = project_root
        self.capacity = slot_capacity() if capacity is None else int(capacity)
        self.wait_timeout_s = wait_timeout_s
        self._fd = None
        self._slot: int | None = None

    def __enter__(self) -> "GlobalGodotGate":
        global _warned_no_fcntl
        if fcntl is None:
            if not _warned_no_fcntl:
                _warned_no_fcntl = True
                print("godot gate: fcntl unavailable — running WITHOUT the "
                      "cross-process slot limit (GQT_GLOBAL_GODOT_SLOTS "
                      "inactive on this platform)", file=sys.stderr)
            return self
        if self.capacity <= 0:
            return self
        deadline = (time.monotonic() + self.wait_timeout_s
                    if self.wait_timeout_s is not None else None)
        # deadline 存实例不进 _acquire 签名：_acquire 的既有补丁面（测试
        # lambda self 形态）不因上限机制改签名。
        self._deadline = deadline
        try:
            self._fd, self._slot = self._acquire()
        except OSError as e:
            # 槽位目录建不出/锁失败是环境问题，不是被测对象的失败——
            # 告警一次放行（与 fcntl 缺失同档降级，不阻塞 run）。
            global_warn(f"godot gate acquire failed ({e}) — running without "
                        f"the cross-process slot limit")
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self._fd is not None and fcntl is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass  # fd.close() 兜底释放（进程内兜底；进程死亡由 OS 兜底）
            finally:
                self._fd.close()
                self._fd = None
                self._slot = None
        return False

    @property
    def held_slot(self) -> int | None:
        return self._slot

        _iso_mod = __import__('godot_qa_toolkit.gutexec.isolation', fromlist=["x"])  # noqa: PLC0415
        _m_isolation = __import__('godot_qa_toolkit.gutexec.isolation', fromlist=["x"])  # noqa: PLC0415
    def _acquire(self) -> tuple:
        deadline = getattr(self, "_deadline", None)
        d = slots_dir(self.project_root)
        try:
            d.mkdir(parents=True, exist_ok=True)
            gitignore = d / ".gitignore"
            if not gitignore.exists():
                gitignore.write_text("*\n", encoding="utf-8")
        except OSError:
            pass  # .gitignore 是卫生项；建不出锁文件时 _open_slot 的 OSError 上抛
        # 快速遍历：任一空槽非阻塞抢占。全部 open 失败 = 环境坏（如只读 fs），
        # 上抛给 __enter__ 降级放行——闸的职责是限流，绝不能变成无限阻塞点。
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                # 等槽超限：具名失败，不放宽放行（§SPEC-003）；此刻不持有
                # 任何 slot fd（快速遍历内失败即关），无泄漏。
                raise GateWaitTimeoutError(
                    f"godot gate wait exceeded {self.wait_timeout_s}s "
                    f"(capacity={self.capacity}, slots_dir={d})",
                    cap_s=self.wait_timeout_s,
                    source=f"parameter wait_timeout_s={self.wait_timeout_s}")
            opened_any = False
            for i in range(self.capacity):
                try:
                    fd = self._open_slot(d, i)
                except OSError:
                    continue
                opened_any = True
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return fd, i
                except OSError:
                    fd.close()
            if not opened_any:
                raise OSError(
                    f"cannot open any godot slot file under {d}")
            time.sleep(_POLL_INTERVAL_S)

    @staticmethod
    def _open_slot(d: Path, i: int):
        return open(d / f"slot_{i}.lock", "a+b")


def global_warn(message: str) -> None:
    """一次性（每进程）闸降级告警——run 级重复告警只会淹没 stderr。"""
    global _warned_no_fcntl
    if not _warned_no_fcntl:
        _warned_no_fcntl = True
        print(message, file=sys.stderr)


def reset_warn_state() -> None:
    """测试钩子：恢复首告警状态（仅单测使用）。"""
    global _warned_no_fcntl
    _warned_no_fcntl = False


# ======================================================================
# §3 一次性启动隔离环境（原 gherkin/isolation.py 整体搬移）
# ======================================================================


# mutate batch 通道专用的 IR 投喂变量（§SPEC-014①）：只允许经 `env_extra`
# 显式投喂——`isolated_godot_env()` 默认从父环境剥离，普通 `gherkin run` /
# 私有套件 / validator / measure gherkin 臂不受父环境影响（三件哈希绑定
# 不可被环境变量绕过）。
IR_OVERRIDE_ENV = "GQT_GHERKIN_IR_OVERRIDE"


@contextmanager
def isolated_godot_env():
    """产出一份一次性隔离环境变量；退出时整目录销毁。

    SEE-1665：根名带 pid 标记（`gqt-godot-iso-<pid>-<token>`），进入时
    先清扫 pid 已死的陈旧根（外部终止时 finally 不执行，不留滞留根）。
    §SPEC-014①：父环境继承时默认剥离 `GQT_GHERKIN_IR_OVERRIDE`——该变量
    只服务 mutate batch 通道（经 `env_extra` 显式投喂），普通 gherkin
    启动不得被父环境里的残留值改道。"""
    _iso_mod = __import__('godot_qa_toolkit.gutexec.isolation', fromlist=["x"])  # noqa: PLC0415
    _LINUX_SIDE_VARS = _iso_mod._LINUX_SIDE_VARS
    _WIN_SHARED_VARS = _iso_mod._WIN_SHARED_VARS
    _iso_mod = __import__('godot_qa_toolkit.gutexec.isolation', fromlist=["x"])  # noqa: PLC0415
    _sweep_stale_iso_roots = _iso_mod._sweep_stale_iso_roots
    _unc_path = _iso_mod._unc_path
    _wsl_distro = _iso_mod._wsl_distro
    _sweep_stale_iso_roots()
    root = tempfile.mkdtemp(prefix=f"gqt-godot-iso-{os.getpid()}-")
    try:
        native = {
            "HOME": os.path.join(root, "home"),
            "XDG_DATA_HOME": os.path.join(root, "xdg-data"),
            "XDG_CONFIG_HOME": os.path.join(root, "xdg-config"),
            "XDG_CACHE_HOME": os.path.join(root, "xdg-cache"),
            "TMPDIR": os.path.join(root, "tmp"),
        }
        for path in native.values():
            os.makedirs(path, exist_ok=True)
        env = dict(os.environ)
        env.pop(IR_OVERRIDE_ENV, None)
        # SEE-1836-s3 §SPEC-010：入口层会话槽（--godot-bin / env 解析出的
        # 绝对路径）不再经进程级 os.environ 传递，派生 env 在此显式并入。
        from .godot_bin_slot import merge_into_env  # noqa: PLC0415
        merge_into_env(env)
        env.update(native)
        env["TMP"] = native["TMPDIR"]
        env["TEMP"] = native["TMPDIR"]
        distro = _wsl_distro()
        if distro:
            # 按**变量目标侧**分工：仅 Windows 侧变量做 UNC + WSLENV
            # （Windows Godot 用隔离后的 APPDATA/TMP）；Linux 侧变量仍是
            # 绝对 Linux 路径（WSL 内 Linux 原生 Godot 用隔离后的 XDG/TMPDIR）。
            win_dirs = {
                "APPDATA": os.path.join(root, "appdata"),
                "LOCALAPPDATA": os.path.join(root, "localappdata"),
            }
            for path in win_dirs.values():
                os.makedirs(path, exist_ok=True)
            env.update(win_dirs)
            for name in _WIN_SHARED_VARS:
                env[name] = _unc_path(env[name], distro)
            existing = os.environ.get("WSLENV", "").rstrip(":")
            ours = ":".join(f"{name}/w" for name in _WIN_SHARED_VARS)
            env["WSLENV"] = f"{existing}:{ours}" if existing else ours
            for name in _LINUX_SIDE_VARS:
                if not env.get(name, "").startswith("/"):
                    env[name] = native[name]
        else:
            # Linux 原生通道：APPDATA 属 win64 语义（不设）；WSLENV 原样
            # 继承——Linux 引擎无副作用，既不放行也不清空。
            env.pop("APPDATA", None)
            env.pop("LOCALAPPDATA", None)
        yield env
    finally:
        shutil.rmtree(root, ignore_errors=True)


def resolved_godot_path() -> str | None:
    """目标二进制的解析路径：会话槽（--godot-bin / env 解析出的绝对路径）
    > GQT_GODOT_BIN env 显式 > PATH 首匹配。

    公共解析入口（SEE-1772 §SPEC-003 转正，原名 ``_resolved_godot_path``）：
    fsprobe 等包外消费方依赖解析结果时从本模块导入此名，不再触碰私有名。
    SEE-1836-s3 §SPEC-010：入口层的覆盖值改走会话槽（godot_bin_slot，
    不再写进程级 os.environ），读取按「会话槽优先、回退外部环境变量」。
    显式 env 指向不存在/不可读路径 → BinaryConfigError（LOW-1：显式配置
    错误必须响亮且带契约形态，静默回退 win64 会把配置错误藏进 verdict）。
    """
    _iso_mod = __import__('godot_qa_toolkit.gutexec.paths', fromlist=["x"])  # noqa: PLC0415
    _slot_mod = __import__('godot_qa_toolkit.gutexec.godot_bin_slot',
                           fromlist=["x"])  # noqa: PLC0415
    ENV_GODOT_BIN = _iso_mod.ENV_GODOT_BIN
    _require_usable_binary = _iso_mod._require_usable_binary
    explicit = _slot_mod.session_godot_bin(
        os.environ.get(ENV_GODOT_BIN, "").strip())
    if explicit:
        return _require_usable_binary(explicit, ENV_GODOT_BIN)
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        cand = os.path.join(d, "godot")
        if os.access(cand, os.X_OK) and os.path.isfile(cand):
            return cand
    return None


# SEE-1831② 拆分转发（PEP 562 模块级动态属性解析）：外部消费者经
# ``from engine import X`` / ``engine.X`` 的绑定与读取都现读新模块字典，
# 不预置静态绑定副本，保证补丁查找处唯一。
def __getattr__(name):
    from . import isolation as _i
    from . import paths as _p
    for _m in (_p, _i):
        _v = _m.__dict__.get(name, _SENTINEL)
        if _v is not _SENTINEL:
            return _v
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SENTINEL = object()


def reset_binary_kind_cache() -> None:
    """测试钩子：清空 per-process 判定缓存。"""
    global _BINARY_KIND_CACHE
    _BINARY_KIND_CACHE = None

_POLL_INTERVAL_S = 0.05
