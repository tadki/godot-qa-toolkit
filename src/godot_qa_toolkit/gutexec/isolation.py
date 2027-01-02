"""SEE-1831② 隔离供给层（temp 登记与 user:// 目录、pid-tagged 清扫）
——自 engine.py 整簇搬移；非补丁缝的模块级状态随用它的函数同迁。"""
from __future__ import annotations

import atexit
import subprocess
import os
import re
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from .env_config import env_get



# 模块级状态与常量（随用它的函数自 engine.py 同迁；均非补丁缝）
_TEMP_FILES: set[str] = set()
_atexit_registered = False
ENV_GLOBAL_SLOTS = "GQT_GLOBAL_GODOT_SLOTS"
_WIN_SHARED_VARS = ("APPDATA", "LOCALAPPDATA", "TMP", "TEMP")
_LINUX_SIDE_VARS = ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME",
                    "XDG_CACHE_HOME", "TMPDIR")
_PID_TAGGED_SUFFIX_RE = r"-(\d+)-[A-Za-z0-9_.-]+$"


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


def _wsl_distro() -> str | None:
    """WSL 发行版名（WSL 总是设置 WSL_DISTRO_NAME）；非 WSL 返回 None。"""
    distro = env_get("WSL_DISTRO_NAME", "").strip()
    return distro or None


def _unc_path(path: str, distro: str) -> str:
    """Linux 绝对路径的 Windows 侧 UNC 形态（纯函数，零子进程）。

    Windows Godot 经 `\\\\wsl.localhost\\<distro>\\...` 写入 WSL 文件系统——
    与宿主 %APPDATA% 完全隔离。"""
    if not path.startswith("/"):
        return path
    return "\\\\wsl.localhost\\" + distro + path.replace("/", "\\")
