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
豁免只剩 ``gherkin/mutate_runner.py`` 的 ``_spawn_worker``（Gherkin 不迁），
清单见 ``tests/unit/lint_rules_see1658_s8.py``。

叶包纪律：本包不 import mutation / measurement / gherkin / coverage。
旧命名空间 ``mutation.inject`` / ``mutation.godot_gate`` 经 sys.modules
指向本模块（同一模块对象）——旧命名空间上的模块全局补丁（fcntl、
subprocess、_BINARY_KIND_CACHE、wslpath_win 等）落在同一字典上，逐条
继续命中权威对象。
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

try:
    import resource as _resource
except ImportError:  # pragma: no cover - 原生 Windows 等：上限不可用
    _resource = None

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
# 函数体逐字节一致；旧模块名经 sys.modules 别名继续可用）
# ======================================================================

def wslpath_win(p: str) -> str | None:
    """WSL 绝对路径转 win64 形式（wslpath -w）；不可转换返回 None（调用方兜底）。

    runner._godot_project_path 与本模块 _win_path 共用此原语（转换子进程
    行为逐字段一致，勿分叉）。
    """
    try:
        r = subprocess.run(["wslpath", "-w", p], capture_output=True,
                           text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _win_path(p: str) -> str:
    """WSL 绝对路径转 win64 godot 可读形式；不可转换时原样返回。"""
    if not p.startswith("/"):
        return p
    return wslpath_win(p) or p


ENV_GODOT_BIN = "GQT_GODOT_BIN"
ENV_MUTATION_CFG = "GQT_MUTATION_CFG"

# SEE-1720 §SPEC-003 引擎资源硬上限（D-001/D-002 裁决）：
# 单引擎内存上限缺省 4096 MiB（12-09 受控实测单引擎峰值 2.48 GB），
# env 可调、0 为显式关闭；等槽等待上限动态推导（4×腿超时，地板 60s），
# env 显式值优先（口径与 resolve_arm_timeout 一致）。
ENV_ENGINE_MEM_CAP_MIB = "GQT_ENGINE_MEM_CAP_MIB"
ENV_GATE_WAIT_TIMEOUT_S = "GQT_GATE_WAIT_TIMEOUT_S"
DEFAULT_ENGINE_MEM_CAP_MIB = 4096
_GATE_WAIT_FLOOR_S = 60
_GATE_WAIT_SCALE = 4

_MEM_CAP_DISCLOSED = False
_MEM_CAP_UNENFORCEABLE = False


def mem_cap_mib() -> "tuple[int, str]":
    """单引擎内存上限 (MiB, 来源)：显式 env > 缺省 4096；0 = 显式关闭；
    非法 env 回落缺省（上限是兜底，回落方向必须保守——不可静默解除）。"""
    raw = os.environ.get(ENV_ENGINE_MEM_CAP_MIB, "").strip()
    if raw:
        try:
            v = int(raw)
            return v, f"explicit env {ENV_ENGINE_MEM_CAP_MIB}={raw}"
        except ValueError:
            pass
    return DEFAULT_ENGINE_MEM_CAP_MIB, (
        f"default {DEFAULT_ENGINE_MEM_CAP_MIB} MiB "
        f"(SEE-1720 D-001; override via {ENV_ENGINE_MEM_CAP_MIB}, 0=off)")


def resolve_gate_wait_s(timeout_s: "int | float") -> "tuple[int, str]":
    """等槽等待上限 (秒, 来源)：显式 env 优先，否则按规模推导
    max(60, 4×腿超时)——腿自身有 T 秒预算时，为槽等超过量级不成立。"""
    raw = os.environ.get(ENV_GATE_WAIT_TIMEOUT_S, "").strip()
    if raw:
        try:
            v = int(raw)
            return max(1, v), f"explicit env {ENV_GATE_WAIT_TIMEOUT_S}={raw}"
        except ValueError:
            pass
    derived = max(_GATE_WAIT_FLOOR_S, _GATE_WAIT_SCALE * int(timeout_s))
    return derived, (f"derived: max({_GATE_WAIT_FLOOR_S}, "
                     f"{_GATE_WAIT_SCALE}×timeout_s={int(timeout_s)})")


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


def _rlimit_data_preexec(cap_bytes: int):
    def _apply() -> None:
        import resource

        # 软硬同限：引擎分配超限即在分配点失败（内核级兜底——12-09 受控
        # 探测实证该形态 RSS 钉在上限后 SIGABRT，不进内核 OOM）。
        resource.setrlimit(resource.RLIMIT_DATA, (cap_bytes, cap_bytes))
    return _apply


def _mem_cap_bytes() -> "int | None":
    mib, _source = mem_cap_mib()
    return mib * 1024 * 1024 if mib > 0 else None


def _disclose_pdeathsig_once() -> None:
    global _PDEATHSIG_DISCLOSED
    if _PDEATHSIG_DISCLOSED or _PDEATHSIG_READY or os.name != "posix":
        return
    _PDEATHSIG_DISCLOSED = True
    print("gqt engine pdeathsig: libc handle unavailable — engines will "
          "outlive the gqt process on this platform", file=sys.stderr)


def _disclose_mem_cap_once() -> None:
    """每进程一次 stderr 披露：上限值与来源（win64 interop 不受
    Linux rlimit 约束，同处披露该限制）。"""
    global _MEM_CAP_DISCLOSED
    if _MEM_CAP_DISCLOSED:
        return
    _MEM_CAP_DISCLOSED = True
    mib, source = mem_cap_mib()
    if mib <= 0:
        print(f"gqt engine mem cap: disabled (0; source={source})",
              file=sys.stderr)
        return
    note = ""
    try:
        if detect_binary_kind() == "win64":
            note = " — NOT enforced on the win64 interop channel"
    except Exception:  # noqa: BLE001 — 披露是尽力而为：解析失败不得反噬拉起
        pass
    print(f"gqt engine mem cap: {mib} MiB (RLIMIT_DATA; source={source})"
          f"{note}", file=sys.stderr)


def _effective_mem_cap_bytes() -> "int | None":
    """上限生效值：min(配置上限, 内核硬限)——soft>hard 的 setrlimit 必败，
    父进程侧先钳到合法值（hard=无界时用配置值），preexec 不会因上限
    非法而让引擎拉不起来。resource 缺失（原生 Windows）返回 None。"""
    cap = _mem_cap_bytes()
    if cap is None or _resource is None or os.name != "posix":
        return None
    try:
        _soft, hard = _resource.getrlimit(_resource.RLIMIT_DATA)
    except (OSError, ValueError):
        return None
    if hard not in (_resource.RLIM_INFINITY, -1):
        cap = min(cap, hard)
    return cap


def _engine_spawn_preexec(cap_bytes: "int | None") -> "tuple | None":
    """构造引擎 preexec：(fn, pid_reader)。

    preexec 在 fork 后 exec 前的**单线程**子进程内运行，只做无锁
    系统调用（write 自身 pid 回父进程 / setrlimit / prctl PDEATHSIG）——不 import、不
    取分配器之外的锁（fork 安全； Arms 扇出从线程池拉起）。pid 侧管道
    让父进程在 run() 抛 TimeoutExpired 后仍能按**进程组**补杀（run()
    只杀直接子进程，孙进程会残留）。无 POSIX / 上限关闭时返回 None
    （无进程组语义平台按原行为）。"""
    if os.name != "posix":
        return None
    r, w = os.pipe()
    try:
        cap = cap_bytes

        def _apply() -> None:
            # 子进程侧：先报 pid 再设限（两步都不可抛——preexec 异常会让
            # 拉起整体失败，上限兜底不得反噬正常路径）。
            try:
                os.write(w, str(os.getpid()).encode())
            except OSError:
                pass
            if cap is not None:
                try:
                    import resource
                    resource.setrlimit(resource.RLIMIT_DATA, (cap, cap))
                except Exception:  # noqa: BLE001 — 上限失败不阻断拉起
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
    独立进程组 + 可选内存上限 + 超时按组补杀。正常完成的返回值与
    异常语义逐位同 subprocess.run。"""
    popen_kwargs = dict(kwargs)
    kw_timeout = popen_kwargs.pop("timeout", None)
    timeout = timeout if timeout is not None else kw_timeout
    pre = None
    pid_reader = None
    if os.name == "posix":
        popen_kwargs.setdefault("start_new_session", True)
        pre = _engine_spawn_preexec(_effective_mem_cap_bytes())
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


class BinaryConfigError(Exception):
    """`GQT_GODOT_BIN` 显式路径不可用（不存在/不可读/不可执行）——统一错误
    契约出口（§SPEC-006 JSON 契约 ok:false + error；cli 层转译）。消息含
    探测操作与输入路径上下文。"""


def _is_path_form(cmd: str) -> bool:
    """§SPEC-077：路径形态判定——POSIX 上 os.altsep=None，`(os.altsep
    or "") in cmd` 恒 True 会把裸名误判为路径；仅含 os.sep（或 altsep
    非 None 且含 altsep）才算路径形态，裸名一律走 PATH 语义。"""
    return (os.sep in cmd
            or (os.altsep is not None and os.altsep in cmd))


def _require_usable_binary(path: str, source_label: str,
                           base_dir: str | None = None) -> str:
    """显式二进制路径校验（env 与 --godot-bin 两通道同款契约）：不存在/
    不可读/不可执行 → BinaryConfigError，消息含来源标签与输入路径——
    静默回退会把配置错误藏进 verdict（LOW-1 契约）。

    §SPEC-078 M2：路径形态的相对值按 base_dir（= 子进程 cwd，即
    project_root）解析校验并返回绝对路径——入口层不得按 CLI cwd 误拒
    project-only 有效配置；裸名保持既有契约（显式配置必须是路径，不
    隐式转 PATH 语义）。base_dir 为 None 时维持原行为（按进程 cwd）。"""
    if base_dir is not None and not os.path.isabs(path) \
            and _is_path_form(path):
        path = os.path.abspath(os.path.join(base_dir, path))
    if not os.path.isfile(path):
        raise BinaryConfigError(f"{source_label} path does not exist: {path}")
    if not os.access(path, os.R_OK):
        raise BinaryConfigError(f"{source_label} path is not readable: {path}")
    if not os.access(path, os.X_OK):
        raise BinaryConfigError(f"{source_label} path is not executable: {path}")
    return path


def resolve_env_godot_bin_relative(base_dir: str) -> None:
    """§SPEC-078 M2 env 通道：显式 GQT_GODOT_BIN 相对路径（路径形态）
    在入口层按子进程 cwd（project_root）解析为绝对路径写回 env——后续
    解析链与子进程继承面均见同一绝对路径，消除 CLI cwd 漂移窗口。绝
    对路径与裸名零动作（§SPEC-1525-006 冻结红线）。"""
    explicit = os.environ.get(ENV_GODOT_BIN, "").strip()
    if explicit and not os.path.isabs(explicit) and _is_path_form(explicit):
        os.environ[ENV_GODOT_BIN] = _require_usable_binary(
            explicit, ENV_GODOT_BIN, base_dir)


def _resolved_godot_path() -> str | None:
    """目标二进制的解析路径：GQT_GODOT_BIN 显式优先，否则 PATH 首匹配。

    显式 env 指向不存在/不可读路径 → BinaryConfigError（LOW-1：显式配置
    错误必须响亮且带契约形态，静默回退 win64 会把配置错误藏进 verdict）。
    """
    explicit = os.environ.get(ENV_GODOT_BIN, "").strip()
    if explicit:
        return _require_usable_binary(explicit, ENV_GODOT_BIN)
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d:
            continue
        cand = os.path.join(d, "godot")
        if os.access(cand, os.X_OK) and os.path.isfile(cand):
            return cand
    return None


def apply_godot_bin_override(explicit_path: str | None,
                             base_dir: str | None = None) -> None:
    """§SPEC-1525-002 per-component 覆盖：--godot-bin > GQT_GODOT_BIN > PATH。

    命令级覆盖经 os.environ 写回同源解析链——detect_binary_kind() /
    godot_command() / _godot_project_path 单一出处，各子命令不得另写一套
    解析；校验复用 _require_usable_binary（标签 --godot-bin）。flag 未传
    时零动作（§SPEC-1525-006 冻结红线：不触碰解析面任何字节）。
    §SPEC-078 M2：base_dir = 子进程 cwd（project_root）——相对路径在此
    解析为绝对后写回 env，入口层即按子进程 cwd 校验。
    """
    if explicit_path is None:
        return
    stripped = explicit_path.strip()
    if not stripped:
        raise BinaryConfigError(
            "--godot-bin requires a non-empty path to a godot binary")
    os.environ[ENV_GODOT_BIN] = _require_usable_binary(stripped, "--godot-bin",
                                                       base_dir)


def godot_project_path(project_root: str, kind: str | None = None) -> str:
    """--path 形态与二进制类型同源（§SPEC-1525-002 HIGH 风险面统一原语）。

    win64 通道保留既有语义：/mnt/ 绝对路径经 wslpath -w 转 Windows 形式
    （不可转换原样）——行为与 af728f5 逐字节一致；linux 通道不转换（Linux
    godot 直接读 /mnt/... 原生路径，翻转成 D:\\... 反而不可读）。kind 缺省
    经 detect_binary_kind() 实时解析（同一解析源，不得各写一套）。
    """
    if kind is None:
        kind = detect_binary_kind()
    if kind != "win64":
        return project_root
    if os.path.isabs(project_root) and project_root.startswith("/mnt/"):
        return wslpath_win(project_root) or project_root
    return project_root


def _kind_of_executable(path: str) -> str:
    """二进制类型：.exe 后缀 / wrapper exec 目标 / ELF 魔数。无法判定视为
    win64（现网缺省二进制为 win64 wrapper——P1 探针 binary_resolution 实证，
    缺省通道必须保持现网行为）。"""
    low = path.casefold()
    if low.endswith(".exe"):
        return "win64"
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return "win64"
    if head.startswith(b"\x7fELF"):
        return "linux"
    # wrapper（bash/python 脚本）：P1 实证 ~/.local/bin/godot 是 exec
    # win64 exe 的 bash wrapper——扫描文本段找 exec 目标。
    for line in head.decode("utf-8", errors="replace").splitlines():
        m = re.search(r'exec\s+"?([^"\s]+)"?', line)
        if m:
            return _kind_of_executable(m.group(1))
    return "win64"


def detect_binary_kind(*, refresh: bool = False) -> str:
    """目标 godot 二进制类型 ∈ {"win64", "linux"}（§SPEC-012 平台分支判据）。

    cli 层（mutation 子命令）在 dispatch 前调用一次并注入 env 判定；
    mutant_env 内部经此取类型。无法解析 → win64（现网缺省，行为不变）。
    """
    global _BINARY_KIND_CACHE
    if _BINARY_KIND_CACHE is not None and not refresh:
        return _BINARY_KIND_CACHE
    resolved = _resolved_godot_path()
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
    return _resolved_godot_path() or "godot"


def reset_binary_kind_cache() -> None:
    """测试钩子：清空 per-process 判定缓存。"""
    global _BINARY_KIND_CACHE
    _BINARY_KIND_CACHE = None


def _file_usable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def _shebang_interpreter_issue(path: str, _depth: int = 0) -> str:
    """§SPEC-078 M1 + §SPEC-079 C：#! 头解释器可用性校验（与内核 execve
    语义一致：绝对路径文件 + exec-format 校验；env 两段各校验；裸名前置
    拒绝；相对形态不预判；深度有界防互指循环）。可用返回空串，不可用
    返回诊断串（含 "interpreter not usable"）。"""
    try:
        with open(path, "rb") as fh:
            first = fh.readline()
    except OSError:
        return "interpreter not usable: unreadable"
    line = first[2:].decode("utf-8", errors="replace").strip()
    if not line:
        return "interpreter not usable: empty shebang interpreter"
    parts = line.split()
    interp = parts[0]

    def _checked(target: str) -> str:
        if not _file_usable(target):
            return (f"interpreter not usable: {target}: "
                    "not found or not executable")
        if _depth < 1:
            fmt = _exec_format_issue(target, _depth + 1)
            if fmt:
                return f"interpreter not usable: {target}: {fmt}"
        return ""

    if os.path.basename(interp) == "env":
        issue = _checked(interp)
        if issue:
            return issue
        program = next((p for p in parts[1:] if not p.startswith("-")), None)
        if program is None:
            return ""
        if _is_path_form(program):
            return _checked(program) if os.path.isabs(program) else ""
        resolved = shutil.which(program)
        if resolved is None:
            return (f"interpreter not usable: env lookup failed for "
                    f"{program}: not found in PATH")
        return _checked(resolved)
    if _is_path_form(interp):
        return _checked(interp) if os.path.isabs(interp) else ""
    return (f"interpreter not usable: {interp}: bare name is not "
            "resolvable by kernel shebang")


# ELF ident 完整长度（e_ident[EI_NIDENT]=16）：§SPEC-079 C 伪 ELF 判别
_ELF_IDENT_MIN = 16


def _exec_format_issue(path: str, _depth: int = 0) -> str:
    """§SPEC-076 形态 2 + §SPEC-078 M1 + §SPEC-079 C：有执行位但内核
    不可启动的具体原因——非 ELF/MZ/#!​头；伪 ELF（仅 4 字节魔数，
    ident 截断或 class/data/version 非法——截断/损坏下载的常见形态，
    内核 exec 必抛 Errno 8）；#! 头解释器不可用或自身非可执行格式。
    可用返回空串。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
    except OSError:
        return "file has the executable bit but is not an executable format"
    if head.startswith(b"\x7fELF"):
        if (len(head) < _ELF_IDENT_MIN
                or head[4] not in (1, 2)      # EI_CLASS: 32/64-bit
                or head[5] not in (1, 2)      # EI_DATA: LE/BE
                or head[6] != 1):             # EI_VERSION
            return ("file has the executable bit but is not an executable "
                    "format (malformed ELF ident)")
        return ""
    if head.startswith(b"MZ"):
        return ""
    if not head.startswith(b"#!"):
        return "file has the executable bit but is not an executable format"
    interp_issue = _shebang_interpreter_issue(path, _depth)
    if interp_issue:
        return f"file has the executable bit but {interp_issue}"
    return ""


def godot_launch_issue(project_root: str,
                       cmd: str | None = None) -> tuple[str, str]:
    """§SPEC-078 M3 同源启动校验核心：存在性 + 执行位 + exec-format +
    shebang 解释器（M1/C）。measurement 前置校验（cli._godot_bin_ready）
    使用本实现；mutation/gherkin/measure coverage 的同等兜底在真实拉起点
    （spawn_godot，§SPEC-079 B 延迟策略），两条防线共用同一诊断语汇。

    路径形态判定沿用 §SPEC-077（仅分隔符语义）；相对路径形态按
    project_root（= 子进程 cwd）解析；裸名走继承 PATH 查找。
    返回 (cmd, reason)：reason 为空串即可启动，非空为诊断串。"""
    if cmd is None:
        cmd = godot_command()
    cand = cmd
    if not os.path.isabs(cand) and _is_path_form(cand):
        cand = os.path.join(project_root, cand)
    if os.path.isabs(cand):
        if not _file_usable(cand):
            return cmd, "not found or not executable"
        reason = _exec_format_issue(cand)
        if reason:
            return cmd, reason
    elif shutil.which(cmd) is None:
        return cmd, "not found in PATH"
    return cmd, ""


def spawn_godot(argv: list, **kwargs):
    """§SPEC-079 B/C：真实拉起点兜底（双防线之二）——内核级启动失败
    （ENOENT/ENOEXEC/…）统一转 BinaryConfigError 领域错误，杜绝裸
    traceback。静态前置校验只做轻量预判，最终语义以实际 exec 为准；
    测试 mock（subprocess.run 替换）不触及本层，因此无 godot CI 形态
    的既有 mocked 用例不再被入口预检拦截（B：延迟到实际拉起点）。
    超时等其余异常原样上抛（与 subprocess 语义一致）。

    SEE-1720 §SPEC-003：引擎子进程一律独立进程组（POSIX）并在内存
    上限激活时挂 RLIMIT_DATA preexec（匿名内存口径，SEE-1720 H-1 裁定：
    正常最大引擎 VA 峰值 3814–3952 MiB，AS 口径只剩 3.5–7% 余量会误杀
    正常建图；DATA 口径下 RSS 峰值 2478–2614 MiB，余量 ≥1 GiB）；超时先整组回收（SIGKILL 打组）再
    按原契约抛 TimeoutExpired——载荷与 subprocess.run 逐位一致，正常
    完成返回 CompletedProcess 形态不变。接缝面仍是 subprocess.run。"""
    token = _g6_begin(argv)
    launched = False
    try:
        try:
            timeout = kwargs.get("timeout")
            _disclose_mem_cap_once()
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

    SEE-1720 §SPEC-003：同样独立进程组 + 内存上限 + 超时整组回收；
    OSError 保持原样上抛（本原语不转 BinaryConfigError——调用方按
    OSError/TimeoutExpired 接住，契约不因上限机制改变）。接缝面仍是
    subprocess.run。"""
    token = _g6_begin(argv)
    launched = False
    try:
        _disclose_mem_cap_once()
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
    S8 豁免清单随之只剩 Gherkin 一条）。argv/cwd/env/stdout/stderr/text
    形态与并入前逐字节一致；``Popen`` 抛出的异常原样上抛（不转
    ``BinaryConfigError``）。stdout 由调用方持有（worker-log.txt 诊断落
    盘），stderr 合流 STDOUT。

    SEE-1720 §SPEC-003：独立进程组 + 内存上限（worker 的整组回收由
    ``resident.py`` 持 proc 句柄经 ``_kill_process_group`` 执行）。"""
    token = _g6_begin(argv)
    worker_kwargs: dict = {}
    pid_reader = None
    if os.name == "posix":
        worker_kwargs["start_new_session"] = True
        pre = _engine_spawn_preexec(_effective_mem_cap_bytes())
        if pre is not None:
            worker_kwargs["preexec_fn"], pid_reader = pre
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stdout_fh,
                                stderr=subprocess.STDOUT, text=True,
                                **worker_kwargs)
        _disclose_mem_cap_once()
        _disclose_pdeathsig_once()
    except BaseException:
        _g6_end(token, False)
        raise
    finally:
        if pid_reader is not None:
            pid_reader()  # 读尽并双关 pid 侧管道（worker 持 proc 句柄回收）
    _g6_end(token, True)
    return proc


def _win_env(cfg_fs: str, user_dir: str | None) -> tuple[dict, str]:
    """win64 通道（既有语义逐字节保留）：UNC/wslpath + APPDATA + WSLENV。"""
    env: dict[str, str] = {}
    if user_dir:
        # 双通道隔离：win64 godot 无视 XDG_DATA_HOME、user:// 跟随
        # %APPDATA%（OS 探针实测 USER_DIR 收敛到自定义 APPDATA）——
        # XDG 同设只为 Linux godot 通道，win64-only 下保留既有双设形态。
        env["XDG_DATA_HOME"] = _win_path(user_dir)
        env["APPDATA"] = _win_path(user_dir)
    env[ENV_MUTATION_CFG] = _win_path(cfg_fs)
    # win64 godot（WSL interop 启动）不继承 WSL 自定义 env——必须经
    # WSLENV 显式放行（/w = 仅 Windows 侧可见）。调用方已有 WSLENV 时
    # 追加不覆写（LOW-4）。
    existing_wslenv = os.environ.get("WSLENV", "").rstrip(":")
    ours = f"{ENV_MUTATION_CFG}/w:XDG_DATA_HOME/w:APPDATA/w"
    env["WSLENV"] = f"{existing_wslenv}:{ours}" if existing_wslenv else ours
    return env, cfg_fs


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
    kind = detect_binary_kind()
    if kind == "linux":
        return _linux_env(cfg_fs, user_dir)
    return _win_env(cfg_fs, user_dir)


# 本进程创建的临时文件登记表（SPEC-015）：SIGTERM handler 内 os._exit 跳过
# finally 与 atexit——需要硬杀路径清理的调用方自行挂 handler 调
# cleanup_temp_files；atexit 兜底覆盖 SIGINT/未知退出路径。registry 是
# per-process 的，不跨进程共享。
_TEMP_FILES: set[str] = set()
_atexit_registered = False


def register_temp(path: str | os.PathLike) -> None:
    """登记临时文件；首次登记挂 atexit 兜底（SIGINT/finally 未覆盖的路径）。"""
    _TEMP_FILES.add(str(path))
    global _atexit_registered
    if not _atexit_registered:
        atexit.register(cleanup_temp_files)
        _atexit_registered = True


def forget_temp(path: str | os.PathLike) -> None:
    """正常路径 finally unlink 后从登记表摘除（避免 atexit 空重复）。"""
    _TEMP_FILES.discard(str(path))


def cleanup_temp_files() -> None:
    """清理本进程登记的全部临时文件；单文件失败不中断其余清理（显式暴露）。"""
    for p in list(_TEMP_FILES):
        try:
            Path(p).unlink(missing_ok=True)
        except OSError as e:
            print(f"mutation temp cleanup failed for {p}: {e}", file=sys.stderr)
        finally:
            _TEMP_FILES.discard(p)


class IsolationProvisionError(Exception):
    """per-process user:// 一次性隔离目录建不出（SEE-1674 §SPEC-019）。

    具名失败：拒绝回退共享 user://（静默互相污染）。两个调用点（冷腿
    runhelp._sm_inject / 常驻 WorkerSession.start）都在引擎拉起之前失败；
    worker 侧在 §SPEC-018 每腿持槽之后是在**本腿的持槽窗口内**失败，
    `run_leg` 的 `finally` 放槽——结果不变：零引擎拉起、放槽后不持槽。
    由 runner 的中止契约转具名 JSON（语义独立于 slot provisioning
    failed）。"""


def make_user_dir() -> str:
    """per-process user:// 根（XDG_DATA_HOME 需绝对路径）。

    §SPEC-019：建不出 → IsolationProvisionError（不再打印告警后返回
    None 继续用共享 user://——那会让并发的引擎互相污染用户目录）。"""
    try:
        return tempfile.mkdtemp(prefix="gqt-user-")
    except OSError as e:
        raise IsolationProvisionError(
            f"user:// isolation provisioning failed — refusing to fall "
            f"back to the shared user:// (mkdtemp gqt-user-*: {e})") from e


# ======================================================================
# §2 跨进程 godot 并发闸（原 mutation/godot_gate.py 整体搬移）
# ======================================================================

ENV_GLOBAL_SLOTS = "GQT_GLOBAL_GODOT_SLOTS"

# 全忙时的轮询间隔（秒）：等待方 60-180s 量级的 run 面前，50ms 轮询开销可忽略，
# 换取「任一槽释放即进」而不 convoy 在单槽上。
_POLL_INTERVAL_S = 0.05

_warned_no_fcntl = False


def slot_capacity() -> int:
    """槽位容量：env 可调，缺省 = max(2, cpu//2)；非法 env 回落缺省。"""
    default = max(2, (os.cpu_count() or 2) // 2)
    raw = os.environ.get(ENV_GLOBAL_SLOTS, "")
    if not raw:
        return default
    try:
        v = int(raw)
    except ValueError:
        return default
    return v if v > 0 else default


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

_WIN_SHARED_VARS = ("APPDATA", "LOCALAPPDATA", "TMP", "TEMP")
_LINUX_SIDE_VARS = ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
                    "XDG_CACHE_HOME", "TMPDIR")


def _wsl_distro() -> str | None:
    """WSL 发行版名（WSL 总是设置 WSL_DISTRO_NAME）；非 WSL 返回 None。"""
    distro = os.environ.get("WSL_DISTRO_NAME", "").strip()
    return distro or None


def _unc_path(path: str, distro: str) -> str:
    """Linux 绝对路径的 Windows 侧 UNC 形态（纯函数，零子进程）。

    Windows Godot 经 `\\\\wsl.localhost\\<distro>\\...` 写入 WSL 文件系统——
    与宿主 %APPDATA% 完全隔离。"""
    if not path.startswith("/"):
        return path
    return "\\\\wsl.localhost\\" + distro + path.replace("/", "\\")


_PID_TAGGED_SUFFIX_RE = r"-(\d+)-[A-Za-z0-9_.-]+$"

# mutate batch 通道专用的 IR 投喂变量（§SPEC-014①）：只允许经 `env_extra`
# 显式投喂——`isolated_godot_env()` 默认从父环境剥离，普通 `gherkin run` /
# 私有套件 / validator / measure gherkin 臂不受父环境影响（三件哈希绑定
# 不可被环境变量绕过）。
IR_OVERRIDE_ENV = "GQT_GHERKIN_IR_OVERRIDE"


def _sweep_pid_tagged_dirs(base_dir: Path, prefix: str) -> None:
    """启动清扫共用实现（SEE-1665 §SPEC-012② 收敛）：回收
    `<prefix>-<pid>-<token>` 命名且 pid 已死的条目——pid 存活的条目属
    并发进程，不动；本进程条目不动；不匹配命名格式的旧条目不动；
    存活判定不了（权限等）不动。"""
    if not base_dir.is_dir():
        return
    pat = re.compile(r"^" + re.escape(prefix) + _PID_TAGGED_SUFFIX_RE)
    for entry in base_dir.iterdir():
        m = pat.match(entry.name)
        if not m or not entry.is_dir():
            continue
        pid = int(m.group(1))
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
            continue  # pid 存活 → 并发进程的条目
        except ProcessLookupError:
            pass
        except OSError:
            continue  # 无法判定（权限等）→ 不动
        shutil.rmtree(entry, ignore_errors=True)


def _sweep_stale_iso_roots() -> None:
    """启动清扫（SEE-1665 §SPEC-005，A-BUG-08）：回收 pid 已死的
    `gqt-godot-iso-<pid>-<token>` 一次性隔离根——进程被外部终止时
    finally 不执行，根会滞留；命名与不动语义见共用实现
    `_sweep_pid_tagged_dirs`。"""
    _sweep_pid_tagged_dirs(Path(tempfile.gettempdir()), "gqt-godot-iso")


@contextmanager
def isolated_godot_env():
    """产出一份一次性隔离环境变量；退出时整目录销毁。

    SEE-1665：根名带 pid 标记（`gqt-godot-iso-<pid>-<token>`），进入时
    先清扫 pid 已死的陈旧根（外部终止时 finally 不执行，不留滞留根）。
    §SPEC-014①：父环境继承时默认剥离 `GQT_GHERKIN_IR_OVERRIDE`——该变量
    只服务 mutate batch 通道（经 `env_extra` 显式投喂），普通 gherkin
    启动不得被父环境里的残留值改道。"""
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
