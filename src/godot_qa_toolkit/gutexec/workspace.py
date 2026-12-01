"""gutexec 工作区层（SEE-1679 M3 零行为抽取的物理落点）。

影子槽克隆原语与导入预热（原 ``mutation/shadow.py`` 的建槽段整体搬移，
函数体逐字节一致；目标重链 / 池新鲜度 / 池旋钮仍留在 ``mutation/shadow.py``）：

- hardlink COW 农场的槽制备：``create_slot()`` / ``_populate()`` /
  ``binary_domain_root()`` / ``ensure_qa_cache_ignored()``；
- 导入缓存判据：``require_import_cache()``（三产物俱在才放行）；
- ``.godot`` 新鲜度哨兵：``godot_sentinel()``；
- 内容指纹：``sha1_file()`` / ``stat_record()``；
- 导入预热证明：``prewarm_with_proof()`` / ``reissue_after_drift()`` /
  ``guard_baseline_root()``（定义体在私有 ``_prewarm``，本层再导出）。

叶包纪律：本包不 import mutation / measurement / gherkin / coverage。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

POOL_DIRNAME = "mutation-pool"
FARM_DIRNAME = "gqt-mutation-farm"

# 影子树排除域：git 内部、gqt 缓存（含池本身——池槽里再套池槽会递归建槽）
_EXCLUDED_DIRS = {".git", ".qa-cache"}

# .godot 每槽整树实拷贝——硬链接共享会让外部 --import 经槽 inode 反写/互踩
_GODOT_TREE = ".godot"


class SlotProvisionError(RuntimeError):
    """影子槽制备/归还失败（fail-loud 契约：.gitignore 写失败、磁盘不足、
    还原断言不符等）。消息含操作、关键输入与当前状态；调用方转 run_error。"""


@dataclass
class Workspace:
    """执行工作区（定案 ``Workspace.real`` / ``slot``）：真实根或影子槽。

    ``project_root`` 是真实项目根（闸锚 / 项目 `.gutconfig.json` 读取面）；
    ``slot_root`` 是影子槽根（引擎执行根；常驻宿主与会合目录必须写进它）。
    """

    project_root: str
    slot_root: str | None = None
    kind: str = "linux"
    gate_root: str | None = None

    @property
    def exec_root(self) -> str:
        """引擎执行根：槽根优先。"""
        return self.slot_root or self.project_root

    @property
    def gate_anchor(self) -> str:
        """并发闸锚：显式 ``gate_root`` 优先，否则**真实仓根**。

        M2 §SPEC-018 契约：闸必须跨 worker 全局计数，冷腿锚真实仓根而
        不是各槽根（槽根锚会让并发计数失真）。槽工作区 ``gate_root``
        缺省 None 即回落 ``project_root``。"""
        return self.gate_root or self.project_root

    @classmethod
    def real(cls, project_root: str, kind: str = "linux") -> "Workspace":
        """真实根工作区（冷通道形态；常驻会话拒绝在此形态上开）。"""
        return cls(project_root=project_root, kind=kind)

    @classmethod
    def slot(cls, project_root: str, slot_root: str,
             kind: str = "linux") -> "Workspace":
        """槽工作区（真实根 + 影子槽）。"""
        return cls(project_root=project_root, slot_root=slot_root, kind=kind)


def sha1_file(path: Path) -> str | None:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return None


def stat_record(path: Path) -> dict | None:
    """文件三方校验用的轻量 stat 指纹（size/mtime_ns/inode）。"""
    try:
        st = path.stat()
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "inode": st.st_ino}


def ensure_qa_cache_ignored(project_root: str) -> Path:
    """建槽前置：`.qa-cache/.gitignore` = ``*``；失败 fail-loud。"""
    cache = Path(project_root) / ".qa-cache"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        gitignore = cache / ".gitignore"
        if not gitignore.exists():
            gitignore.write_text("*\n", encoding="utf-8")
        elif gitignore.read_text(encoding="utf-8").strip() != "*":
            # 既有非自忽略内容会漏掉池文件 → git status 通道被摧毁；
            # 覆写为自忽略（与 coverlink/timing 先例同语义）。
            gitignore.write_text("*\n", encoding="utf-8")
        return cache
    except OSError as e:
        raise SlotProvisionError(
            f"cannot self-ignore .qa-cache under {project_root}: {e} — "
            f"mutation pool would pollute the target repo's git status "
            f"channel") from e


# 导入缓存判据：任一产物在场即视为已导入（godot 4.x `--import` 产物）。
_IMPORT_ARTIFACTS = ("uid_cache.bin", "imported",
                     "global_script_class_cache.cfg")


def require_import_cache(project_root: str) -> None:
    """§SPEC-015 前置守卫：真实 Godot 项目（project.godot 在场）缺 `.godot`
    或导入产物不全 → fail-fast（明确报错 + 修复指令），不得放行进逐位点
    600s timeout 级联（Revy O-1 实证：GUT 收集期挂起，每位点烧满超时）。
    G-1（QA 定向复验 FAIL 裁定）：判据为三产物**俱在才放行**——部分导入
    工程（如只跑过一次部分导入/中途取消）的 GUT 收集同样会挂起，`any()`
    语义放行了该形态，与「任一产物缺失即 fail-fast」判据相反。
    无 project.godot 的玩具/单测工程不设此门（保持既有替身测试形态）。
    """
    root = Path(project_root)
    if not (root / "project.godot").is_file():
        return
    godot_dir = root / ".godot"
    complete = godot_dir.is_dir() and all(
        (godot_dir / name).exists() for name in _IMPORT_ARTIFACTS)
    if complete:
        return
    state = "missing" if not godot_dir.is_dir() else "present but incompletely imported"
    raise SlotProvisionError(
        f"target project import cache {state}: {root}/.godot — engine test "
        f"collection would hang per site (Revy O-1). Run "
        f"`godot --headless --import --path {root}` first")


def binary_domain_root(project_root: str, kind: str) -> Path:
    """分域影子根（不创建目录）：linux→ext4 农场；win64→.qa-cache 同盘根。"""
    if kind == "win64":
        return (Path(project_root) / ".qa-cache" / POOL_DIRNAME / "slots")
    slug = hashlib.sha1(
        str(Path(project_root).resolve()).encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / FARM_DIRNAME / slug


def godot_sentinel(project_root: str) -> dict:
    """`.godot` 新鲜度哨兵（uid_cache/class_cache/imported 的 mtime+size）。

    外部 ``godot --import`` 会改动这些路径——哨兵漂移 = 影子内 `.godot` 落后，
    必须整树重建（gqt 自记账：自家 prewarm 在建槽前发生，建槽后哨兵即锚）。
    """
    g = Path(project_root) / _GODOT_TREE
    if not g.is_dir():
        return {"present": False}

    def _sig(p: Path) -> list | None:
        try:
            st = p.stat()
            return [st.st_mtime_ns, st.st_size]
        except OSError:
            return None

    return {"present": True,
            "uid_cache": _sig(g / "uid_cache.bin"),
            "class_cache": _sig(g / "global_script_class_cache.cfg"),
            "imported": _sig(g / "imported")}


def _link_or_copy(src: Path, dst: Path) -> None:
    """hardlink COW 原语：同设备硬链接；无硬链接 FS/跨设备退真拷贝。"""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _populate(dst_root: Path, src_root: Path) -> tuple[int, int]:
    """递归建影子树；返回 (hardlinked, copied)。`.godot` 命中即整树实拷贝。"""
    linked = copied = 0
    dst_root.mkdir(parents=True, exist_ok=True)
    for entry in os.scandir(src_root):
        name = entry.name
        if name in _EXCLUDED_DIRS:
            continue
        src = Path(entry.path)
        dst = dst_root / name
        if name == _GODOT_TREE and entry.is_dir(follow_symlinks=False):
            shutil.copytree(src, dst, dirs_exist_ok=True)
            copied += 1
            continue
        if entry.is_dir(follow_symlinks=False):
            linked_n, copied_n = _populate(dst, src)
            linked += linked_n
            copied += copied_n
        elif entry.is_file(follow_symlinks=False):
            _link_or_copy(src, dst)
            try:
                shared = (os.stat(src).st_ino == os.stat(dst).st_ino)
            except OSError:
                shared = False
            if shared:
                linked += 1
            else:
                copied += 1
    return linked, copied


def create_slot(project_root: str, kind: str,
                slot_dir: Path | None = None) -> tuple[Path, dict]:
    """建影子槽：返回 (影子根, 制备统计 {linked, copied, slot_id, root})。

    调用方（shadowpool）决定槽目录（fresh 农场临时目录 / warm 池固定名）；
    本函数只负责 .gitignore 前置 + 树填充 + 统计。磁盘不足等 OSError 转
    SlotProvisionError（fail-loud，清理半成品）。
    """
    project = Path(project_root)
    ensure_qa_cache_ignored(project_root)
    if slot_dir is None:
        base = binary_domain_root(project_root, kind)
        try:
            base.mkdir(parents=True, exist_ok=True)
            slot_dir = Path(tempfile.mkdtemp(prefix="gqt-slot-", dir=base))
        except OSError as e:
            raise SlotProvisionError(
                f"cannot create shadow slot dir under {base}: {e}") from e
    else:
        try:
            slot_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise SlotProvisionError(
                f"cannot create shadow slot dir {slot_dir}: {e}") from e
    try:
        linked, copied = _populate(slot_dir, project)
    except OSError as e:
        shutil.rmtree(slot_dir, ignore_errors=True)
        raise SlotProvisionError(
            f"shadow populate failed for {project} → {slot_dir} "
            f"(disk full?): {e}") from e
    return slot_dir, {"linked": linked, "copied": copied,
                      "slot_id": slot_dir.name, "root": str(slot_dir)}


# ======================================================================
# 导入预热证明（定义体在私有 _prewarm；workspace 层再导出——见计划
# workspace.py「导入预热」；旧命名空间 mutation.prewarm_proof 经
# sys.modules 指向 _prewarm 本体，其模块全局补丁面不受再导出影响）
# ======================================================================

from ._prewarm import (  # noqa: E402,F401 — 再导出（叶包内聚）
    ENV_TOGGLE,
    SCHEMA,
    TreeAmbiguity,
    guard_baseline_root,
    prewarm_with_proof,
    reissue_after_drift,
)
