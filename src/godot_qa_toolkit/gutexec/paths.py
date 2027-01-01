"""SEE-1831② 二进制定位与可执行性校验层——自 engine.py 整簇搬移
（路径形态校验、shebang/ELF 探测、override 应用、启动问题披露）。
被补丁符号的直接调用方均在本模块或留守 engine，查找处唯一。"""
from __future__ import annotations

import os
import re
import subprocess
import shutil
from pathlib import Path

class BinaryConfigError(Exception):
    """`GQT_GODOT_BIN` 显式路径不可用（不存在/不可读/不可执行）——统一错误
    契约出口（§SPEC-006 JSON 契约 ok:false + error；cli 层转译）。消息含
    探测操作与输入路径上下文。"""

ENV_GODOT_BIN = "GQT_GODOT_BIN"

_ELF_IDENT_MIN = 16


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


def resolve_env_godot_bin_relative(base_dir: str) -> str | None:
    """§SPEC-078 M2 env 通道（SEE-1836-s3 §SPEC-010 会话槽化）：显式
    GQT_GODOT_BIN 相对路径（路径形态）在入口层按子进程 cwd（project_root）
    解析为绝对路径并注入会话槽——下游解析链（会话槽优先）与子进程 env
    合并面（godot_bin_slot.merge_into_env）均见同一绝对路径，消除 CLI
    cwd 漂移窗口。绝对路径与裸名原样入槽。空值/未设置 → 会话槽清零
    （None = 无显式路径，不向子进程注入空串）。进程级 os.environ 零写点。"""
    explicit = os.environ.get(ENV_GODOT_BIN, "").strip()
    from .godot_bin_slot import set_godot_bin  # noqa: PLC0415
    if explicit and not os.path.isabs(explicit) and _is_path_form(explicit):
        set_godot_bin(_require_usable_binary(explicit, ENV_GODOT_BIN,
                                             base_dir))
    elif explicit:
        set_godot_bin(explicit)
    else:
        set_godot_bin(None)
    return explicit or None


def apply_godot_bin_override(explicit_path: str | None,
                             base_dir: str | None = None) -> None:
    """§SPEC-1525-002 per-component 覆盖：--godot-bin > GQT_GODOT_BIN > PATH。

    SEE-1836-s3 §SPEC-010 会话槽化：命令级覆盖解析校验后注入会话槽
    （godot_bin_slot.set_godot_bin）——同源解析链
    （detect_binary_kind() / godot_command() / resolved_godot_path）按
    「会话槽优先」读取，各子命令不得另写一套解析；子进程侧经
    godot_bin_slot.merge_into_env 并入子进程环境字典。校验复用
    _require_usable_binary（标签 --godot-bin）。flag 未传时零动作
    （§SPEC-1525-006 冻结红线：不触碰解析面任何字节）。
    §SPEC-078 M2：base_dir = 子进程 cwd（project_root）——相对路径在此
    解析为绝对后入槽，入口层即按子进程 cwd 校验。进程级 os.environ
    零写点。
    """
    if explicit_path is None:
        return
    stripped = explicit_path.strip()
    if not stripped:
        raise BinaryConfigError(
            "--godot-bin requires a non-empty path to a godot binary")
    from .godot_bin_slot import set_godot_bin  # noqa: PLC0415
    set_godot_bin(_require_usable_binary(stripped, "--godot-bin",
                                         base_dir))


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
    from .engine import godot_command  # noqa: PLC0415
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


# ---- 以下为原 winpath 簇（WSL 路径往返与项目路径定位） ----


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


def godot_project_path(project_root: str, kind: str | None = None) -> str:
    """--path 形态与二进制类型同源（§SPEC-1525-002 HIGH 风险面统一原语）。

    win64 通道保留既有语义：/mnt/ 绝对路径经 wslpath -w 转 Windows 形式
    （不可转换原样）——行为与 af728f5 逐字节一致；linux 通道不转换（Linux
    godot 直接读 /mnt/... 原生路径，翻转成 D:\\... 反而不可读）。kind 缺省
    经 detect_binary_kind() 实时解析（同一解析源，不得各写一套）。
    """
    from .engine import (  # noqa: PLC0415
        ENV_MUTATION_CFG, detect_binary_kind)
    if kind is None:
        kind = detect_binary_kind()
    if kind != "win64":
        return project_root
    if os.path.isabs(project_root) and project_root.startswith("/mnt/"):
        return wslpath_win(project_root) or project_root
    return project_root


def _win_env(cfg_fs: str, user_dir: str | None) -> tuple[dict, str]:
    from .engine import ENV_MUTATION_CFG  # noqa: PLC0415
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
