"""真机测试单源（SEE-1658 期A，§SPEC-004/017）。

引擎可用性探测、GUT addon 来源、真机子进程 env 的唯一构造点
（lint S2 / S6 / S7 的白名单模块）。真机组用例一律经本模块取
真引擎与 GUT 来源；快车道未标记用例由 conftest 钉死 stub，
不经过本模块。

约束（原子化 A1）：本模块不提供「引擎可用性 skip」——真机组
（`-m real_godot`）在无引擎机器上直接具名失败，不做静默跳过。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

STUB_VERSION_LINE = "4.6.2-stable.official.stub"


def real_godot_bin() -> "str | None":
    """真 Godot 二进制解析：GQT_GODOT_BIN 优先、其次 PATH。

    `--version` 输出含 "stub" 的假二进制（conftest 注入的快车道
    stub）不算真引擎——真机组探测唯一入口。"""
    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot")
    if not cand or not Path(cand).is_file():
        return None
    try:
        r = subprocess.run([str(cand), "--version"], capture_output=True,
                           text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if "stub" in (r.stdout or ""):
        return None
    return str(cand)


def require_real_godot() -> str:
    """真机组的显式前置：无真引擎时具名失败（不 skip，A1）。"""
    bin_ = real_godot_bin()
    if bin_ is None:
        raise RuntimeError(
            "real godot binary unavailable — 真机组需显式选择"
            "（pytest -m real_godot）且机器装有 Godot"
            "（GQT_GODOT_BIN 或 PATH）")
    return bin_


def gut_addon_src() -> "Path | None":
    """GUT addon 来源单源：GQT_FORMS_GUT_DIR 优先，其次
    ~/tools/KingOfLikes-Godot/addons/gut。不允许任何写死的
    本机盘符路径（S6）。"""
    for cand in (os.environ.get("GQT_FORMS_GUT_DIR", ""),
                 str(Path.home() / "tools" / "KingOfLikes-Godot"
                     / "addons" / "gut")):
        p = Path(cand) if cand else None
        if p is not None and (p / "gut_cmdln.gd").is_file():
            return p
    return None


def require_gut_addon_src() -> Path:
    src = gut_addon_src()
    if src is None:
        raise RuntimeError(
            "real GUT addon unavailable — 设 GQT_FORMS_GUT_DIR 指向"
            "含 gut_cmdln.gd 的 GUT addon 目录")
    return src


def engine_subprocess_env(extra: "dict[str, str] | None" = None,
                          home_root: "str | Path | None" = None,
                          keep_gqt_switches: bool = False,
                          godot_bin: "str | None" = None) -> dict:
    """真机子进程 env 工厂（S7 单源）。

    - 剔除 GQT_* 进程内开关（防测试/产品泄漏进真引擎子进程），
      `keep_gqt_switches=True` 时保留；
    - HOME / XDG_* / TMPDIR 指向 `home_root`（缺省新建于系统临时
      目录，调用方负责清理或声明保留）；
    - `godot_bin` 非空时注入 GQT_GODOT_BIN；
    - `extra` 最后合并（调用方专用键）。
    """
    env = {k: v for k, v in os.environ.items()
           if keep_gqt_switches or not k.startswith("GQT_")}
    root = Path(home_root) if home_root else Path(
        os.environ.get("GQT_REALMACHINE_TMP", tempfile.gettempdir())
    ) / "gqt-real-godot-home"
    (root / "home").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "data").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "config").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "cache").mkdir(parents=True, exist_ok=True)
    (root / "tmp").mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(root / "home")
    env["XDG_DATA_HOME"] = str(root / "xdg" / "data")
    env["XDG_CONFIG_HOME"] = str(root / "xdg" / "config")
    env["XDG_CACHE_HOME"] = str(root / "xdg" / "cache")
    env["TMPDIR"] = str(root / "tmp")
    if godot_bin:
        env["GQT_GODOT_BIN"] = str(godot_bin)
    if extra:
        env.update(extra)
    return env
