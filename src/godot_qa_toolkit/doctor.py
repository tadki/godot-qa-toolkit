"""gqt doctor：editable 安装位置与当前工作树（或独立检出）的一致性自检。

缺陷背景（SEE-1319 缺陷2）：多工作树机器上 `pip install -e` 指向某个历史
任务工作树的 qa-toolkit 拷贝，gqt 实际执行旧代码，coverage/mutation 判据
不可跨任务复现。doctor 把这类错配在跑判据之前显式暴露（exit 2）。

独立安装模式（SEE-1396）：gqt 已从 KOL 拆出为独立 CLI，规范检出位于
任务工作树之外的可持久路径。可用 `GQT_TOOLKIT_ROOT` 环境变量显式指定
工具库根（路径不存在时降级 skipped，不误报）；未设置时退回从 cwd 向上
探测工具检出根（兼容既有工作树布局）。cwd 不在任何工具树内且未设置
环境变量时为 standalone skipped——独立全局使用是合法形态，绝不误报 exit 2。

判据链（任一环节失败均降级为 skipped，绝不误报错）：
1. editable location：`pip show` 的 Editable project location；
2. 工具库根：`GQT_TOOLKIT_ROOT` 环境变量，或从 cwd 向上找 gqt 检出根；
   环境变量被显式设置时的两类误用先具名再比对（SEE-1668 A-BUG-10）：
   指向不存在的路径 → skipped + 具名环境变量与路径；指向存在但非 gqt
   检出的目录 → 具名 `toolkit_root_not_gqt_checkout`（exit 2，不取该目录
   gitlink_head、不指引重装）；两者都不静默回退 cwd 向上探测；
3. 比对：editable 路径 == 工具库根。HEAD 级比对由 install.sh 重装流程
   兜底（editable + 同根 ⇒ import 已指向当前树）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from godot_qa_toolkit.gutexec.env_config import env_get
import os

_TOOLKIT_ROOT_ENV = "GQT_TOOLKIT_ROOT"

_FIX_HINT = (
    "gqt 安装与当前检出错配。修复：在你要使用的 gqt 检出根运行 "
    "scripts/install.sh（把 editable 安装指到该树；发版或依赖 / 入口点变化后"
    "也须重跑一次以刷新安装元数据）；独立安装场景先设置 "
    "GQT_TOOLKIT_ROOT=<gqt检出根> 再次自检。详见 scripts/install.sh 注释。"
)


def _pip_show() -> str | None:
    """pip show 原始输出；pip 不可用/未安装返回 None（不抛异常）。"""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "show", "godot-qa-toolkit"],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"gqt doctor: pip show failed: {e}", file=sys.stderr)
        return None
    if r.returncode != 0:
        return None
    return r.stdout


def resolve_editable_location() -> str | None:
    """从 pip show 解析 Editable project location；非 editable/未安装 → None。"""
    out = _pip_show()
    if not out:
        return None
    for line in out.splitlines():
        if line.startswith("Editable project location:"):
            value = line.split(":", 1)[1].strip()
            return value or None
    return None


def _is_gqt_checkout(path: Path) -> bool:
    """gqt 检出判据（source 树形态）：pyproject + src/godot_qa_toolkit。"""
    return (path / "pyproject.toml").is_file() \
        and (path / "src" / "godot_qa_toolkit").is_dir()


def locate_toolkit_root(start: Path) -> Path | None:
    """从 start 向上找工具库根；环境变量优先，退回 .dev/qa-toolkit 旧约定。

    SEE-1396：独立安装时由 `GQT_TOOLKIT_ROOT` 显式指定工具库根（路径缺失
    返回 None，仅降级 skipped，不误报）；历史 KOL 工作树布局仍可识别。
    """
    env_root = env_get(_TOOLKIT_ROOT_ENV)
    if env_root:
        cand = Path(env_root)
        return cand if cand.is_dir() else None
    checkouts: list[Path] = []
    for p in (start, *start.parents):
        cand = p / ".dev" / "qa-toolkit"
        if cand.is_dir():
            return cand
        if _is_gqt_checkout(p):
            checkouts.append(p)
    # L3：直接在 gqt 检出内运行（worktree/独立检出）也是合法自检场景，
    # 不能因缺少历史 `.dev/qa-toolkit` 布局而误报 skipped。
    return checkouts[0] if checkouts else None


def _gitlink_head(root: Path) -> str | None:
    try:
        r = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root),
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"gqt doctor: git rev-parse failed in {root}: {e}", file=sys.stderr)
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _same_head_multi_checkout(editable: str, toolkit_root: Path,
                              installed_head: str | None,
                              root_head: str | None) -> dict | None:
    """多检出同 HEAD 是合法形态（L3）；仅在 HEAD 真不同时报错。"""
    if not (installed_head and root_head and installed_head == root_head
            and _is_gqt_checkout(Path(editable))
            and _is_gqt_checkout(toolkit_root)):
        return None
    return {
        "status": "ok_multi_checkout",
        "editable_location": editable,
        "toolkit_root": str(toolkit_root),
        "gitlink_head": root_head,
        "note": "editable install points at a different checkout "
                "of the same HEAD; no action required",
    }


def _toolkit_root_env_misuse(env_root: str | None) -> tuple[bool, dict] | None:
    """A-BUG-10（SEE-1668 §SPEC-002）：`GQT_TOOLKIT_ROOT` 显式设置时的两
    类误用在比对之前先具名——真实原因是环境变量指错目录/路径失效，不是
    安装错配；两种情况都不静默回退到 cwd 向上探测。指向合法 gqt 检出
    返回 None，保持既有比对形态（与 locate_toolkit_root 的 env 优先一致）。"""
    if not env_root:
        return None
    cand = Path(env_root)
    if not cand.is_dir():
        # 形态②（A-193 / CR-5）：指向不存在的路径或已存在的普通文件
        # → exit 0 与 skipped 不变，reason 具名环境变量与它指向的
        # 路径（文案覆盖两种形态，不得把存在的文件说成不存在）。
        return True, {
            "status": "skipped",
            "reason": f"{_TOOLKIT_ROOT_ENV} points to a non-existent "
                      f"path or a non-directory: {env_root}",
            "fix_hint": f"set {_TOOLKIT_ROOT_ENV} to an existing gqt "
                        "checkout root, or unset it to fall back to "
                        "cwd discovery",
        }
    if not _is_gqt_checkout(cand):
        # 形态①（A-196）：指向存在但非 gqt 检出的目录 → 具名新
        # status、exit 2 不变；不从该目录取 gitlink_head、不指引重装。
        return False, {
            "status": "toolkit_root_not_gqt_checkout",
            "toolkit_root": env_root,
            "reason": f"{_TOOLKIT_ROOT_ENV} points to a directory that "
                      "is not a gqt checkout (missing pyproject.toml + "
                      f"src/godot_qa_toolkit): {env_root}",
            "fix_hint": f"set {_TOOLKIT_ROOT_ENV} to the gqt checkout "
                        "root (pyproject.toml + src/godot_qa_toolkit) "
                        "and rerun",
        }
    return None


def check_install(cwd: Path | None = None) -> tuple[bool, dict]:
    """执行一致性检查；返回 (ok, detail)。ok=False 时 detail 带修复指引。"""
    cwd = Path(cwd) if cwd else Path.cwd()
    editable = resolve_editable_location()
    # A-BUG-10（SEE-1668 §SPEC-002）：环境变量误用先具名再比对，必须
    # 先于 locate_toolkit_root——否则会静默回退 cwd 向上探测。
    misuse = _toolkit_root_env_misuse(env_get(_TOOLKIT_ROOT_ENV))
    if misuse is not None:
        return misuse
    toolkit_root = locate_toolkit_root(cwd)

    if editable is None and toolkit_root is None:
        # 两边都缺失：无从比对，也无从误报（例如在主仓外裸跑）。
        return True, {"status": "skipped", "reason": "no editable install and no toolkit root resolved"}

    if toolkit_root is None:
        # 有安装但目标树未解析（独立全局使用是合法形态）：跳过根比对，不误报。
        return True, {
            "status": "skipped",
            "reason": "cwd is not inside a toolkit tree (standalone usage)",
            "fix_hint": "in a gqt checkout run from its root, or set "
                        "GQT_TOOLKIT_ROOT=<gqt checkout root> and rerun",
        }

    if editable is None:
        return False, {
            "status": "not_installed",
            "toolkit_root": str(toolkit_root),
            "fix_hint": _FIX_HINT,
        }

    if Path(editable).resolve() != toolkit_root.resolve():
        head_installed = _gitlink_head(Path(editable))
        head_root = _gitlink_head(toolkit_root)
        multi = _same_head_multi_checkout(
            editable, toolkit_root, head_installed, head_root)
        if multi is not None:
            return True, multi
        return False, {
            "status": "mismatch",
            "editable_location": editable,
            "toolkit_root": str(toolkit_root),
            "installed_head": head_installed,
            "gitlink_head": head_root,
            "fix_hint": _FIX_HINT,
        }

    return True, {
        "status": "ok",
        "toolkit_root": str(toolkit_root),
        "gitlink_head": _gitlink_head(toolkit_root),
    }


def cmd_doctor(_args) -> int:
    """gqt doctor 入口：stderr 打印诊断，错配时 exit 2（不污染 stdout JSON）。

    收尾行按状态说出真实原因（LP-2，Leader 复核）：install 类形态
    （mismatch / not_installed）维持既有「install mismatch」文案；环境
    变量误用的具名形态（SEE-1668 A-BUG-10）不得自称 install mismatch。"""
    ok, detail = check_install()
    print(json.dumps(detail, ensure_ascii=False, indent=2), file=sys.stderr)
    if ok:
        return 0
    status = str(detail.get("status", ""))
    footers = {
        "toolkit_root_not_gqt_checkout":
            "GQT_TOOLKIT_ROOT points to a directory that is not a gqt "
            "checkout (toolkit_root_not_gqt_checkout)",
    }
    footer = footers.get(status, f"install mismatch ({status})")
    print(f"gqt doctor: {footer}", file=sys.stderr)
    return 2
