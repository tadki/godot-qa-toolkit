"""SEE-1550 M0 磁盘影子槽原语层（hardlink COW 农场）——SEE-1679 M3 起
建槽克隆段物理迁至叶包 ``gutexec.workspace``，本模块保留变异域语义。

影子 = 目标项目的 per-worker 隔离树：普通文件经硬链接共享原 inode（同设备
零拷贝；无硬链接文件系统/跨设备退真拷贝）；`.godot` 整树实拷贝（顶层拷贝
不够，`imported/` 等子树必须整树；禁止与真实仓或跨 worker 共享 inode）。
mutant 经「临时文件 + os.replace」断链写入影子内目标 `.gd`——每 mutant 一次
replace、无恢复步；槽归还时一次性还原目标并断言 ==原码。

二进制分域影子根（终案 §3.1）：
- Linux ELF → ext4 临时农场（XDG/tmp 下），KOL 规模约秒级；
- win64 wrapper → 项目 `.qa-cache` 内同盘根（保证 Windows 可见性与
  wslpath/UNC 语义；win64 godot 读不到 /tmp）。

建槽前置：先写 `.qa-cache/.gitignore` 为 ``*``——失败 fail-loud
（SlotProvisionError）。19k×8 槽的未跟踪文件会摧毁 git status 新鲜度通道
（沿用 coverlink/fsprobe 自忽略先例）。

目标仓零变异写入：真实仓只允许 `.qa-cache` 与 user:// 白名单——影子内的
mutant 写入不触碰源仓 inode（os.replace 断链语义）。

M3 拆分边界（零行为）：``create_slot`` / ``_populate`` / ``_link_or_copy`` /
``binary_domain_root`` / ``ensure_qa_cache_ignored`` / ``require_import_cache``
/ ``godot_sentinel`` / ``sha1_file`` / ``stat_record`` / ``SlotProvisionError``
/ ``POOL_DIRNAME`` / ``FARM_DIRNAME`` 定义体在 ``gutexec.workspace``，本模块
按名再导出（``shadow.create_slot`` 等旧命名空间补丁点经模块属性转发照常
生效；``SlotProvisionError`` 是同一类对象）。目标重链与 warm 池新鲜度留在
本模块（变异域，见计划定案）。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from godot_qa_toolkit.gutexec.workspace import (  # noqa: F401 — M3 迁移面同名转发
    FARM_DIRNAME,
    POOL_DIRNAME,
    SlotProvisionError,
    _EXCLUDED_DIRS,
    _GODOT_TREE,
    _IMPORT_ARTIFACTS,
    _link_or_copy,
    _populate,
    binary_domain_root,
    create_slot,
    ensure_qa_cache_ignored,
    godot_sentinel,
    require_import_cache,
    sha1_file,
    stat_record,
)
from godot_qa_toolkit.gutexec.env_config import env_get

ENV_POOL_BUDGET_MB = "GQT_MUTATION_POOL_BUDGET_MB"

ENV_POOL_MAX_SLOTS = "GQT_MUTATION_POOL_MAX_SLOTS"

ENV_FULL_CENSUS = "GQT_MUTATION_FULL_CENSUS"

DEFAULT_POOL_BUDGET_MB = 512

DEFAULT_POOL_MAX_SLOTS = 8

_GIT_DELTA_SLOW_S = 10.0

_FARM_MAX_AGE_S = 24 * 3600

# per-process git status 缓存（每 run 一次；refresh 强制重测）
_GIT_DELTA_CACHE: dict[str, list[str]] = {}


def repo_git_delta(project_root: str, refresh: bool = False) -> list[str]:
    """repo 侧新鲜度权威：``git status --porcelain`` 全量行（含 untracked）。

    每 run 一次（per-process 缓存）；KOL 实测 19.5–74.5s，超 10s stderr
    披露（最坏 ~75s 计入 warm 同步成本，终案 §3.4）。非 git 目录返回 []。
    """
    key = str(Path(project_root).resolve())
    if not refresh and key in _GIT_DELTA_CACHE:
        return _GIT_DELTA_CACHE[key]
    try:
        t0 = time.monotonic()
        r = subprocess.run(["git", "status", "--porcelain"], cwd=key,
                           capture_output=True, text=True, timeout=300)
        elapsed = time.monotonic() - t0
        if elapsed > _GIT_DELTA_SLOW_S:
            print(f"freshness: repo git status took {elapsed:.1f}s "
                  f"({key}) — counted into warm-sync cost", file=sys.stderr)
        lines = r.stdout.splitlines() if r.returncode == 0 else []
    except (OSError, subprocess.SubprocessError) as e:
        print(f"freshness: git status unavailable ({e}) — repo delta "
              f"treated as empty", file=sys.stderr)
        lines = []
    _GIT_DELTA_CACHE[key] = lines
    return lines

def delta_hash(lines: list[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode("utf-8")).hexdigest()

def inject_mutant(slot_root: str, target_rel: str, mutated_src: str) -> str:
    """影子内目标 .gd 的 mutant 注入：临时文件 + os.replace（每 mutant 一次，
    无恢复步——下一个 mutant 直接覆盖上一个）。返回 mutant sha256。

    写失败（磁盘不足等）直接上抛 OSError——调用方转 run_error，绝不静默
    把原码留给引擎（那会假 survived）。
    """
    target = Path(slot_root) / target_rel
    tmp = target.parent / f".gqt_mut_{uuid.uuid4().hex[:12]}.tmp"
    data = mutated_src.encode("utf-8")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return hashlib.sha256(data).hexdigest()

def relink_from_repo(project_root: str, slot_root: str, target_rel: str) -> None:
    """从真实仓重链目标到影子（freshness 定向同步 / 槽归还原子）。

    重链 = 先链到影子内临时名再 os.replace——原子替换，中断残留只有临时
    文件（下轮定向同步清不掉也不影响判定：目标路径内容恒为仓内容）。
    """
    src = Path(project_root) / target_rel
    dst = Path(slot_root) / target_rel
    if not src.is_file():
        raise SlotProvisionError(
            f"repo target vanished during relink: {src}")
    tmp = dst.parent / f".gqt_relink_{uuid.uuid4().hex[:12]}.tmp"
    try:
        _link_or_copy(src, tmp)
        os.replace(tmp, dst)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise SlotProvisionError(
            f"relink {target_rel} into slot failed ({e})") from e
    finally:
        # POSIX rename 在「新旧是同一 inode 的两个硬链接」时是 no-op：
        # os.replace 成功但不删除 tmp，临时文件永久残留并污染槽摘要
        # （SEE-1589 B 实测：systems/container/.gqt_relink_*.tmp 使 warm
        # 复用每轮判 proof 漂移并整槽重建）。成功路径恒清一次。
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass

def restore_target(project_root: str, slot_root: str, target_rel: str) -> None:
    """槽归还：重链仓原版 + 读回断言 ==原码（终案 §3.1 一次性还原断言）。"""
    relink_from_repo(project_root, slot_root, target_rel)
    slot_bytes = (Path(slot_root) / target_rel).read_bytes()
    orig_bytes = (Path(project_root) / target_rel).read_bytes()
    if slot_bytes != orig_bytes:
        raise SlotProvisionError(
            f"slot return assert failed: {target_rel} in slot {slot_root} "
            f"differs from repo original after restore")

def prune_farm(kind: str, project_root: str, max_age_s: int = _FARM_MAX_AGE_S
               ) -> int:
    """fresh 农场遗留槽清理（崩溃残留；ext4 tmp 无池账本可查——按年龄）。

    只删超过 max_age 的槽目录；返回删除数。失败逐个披露不中断。
    """
    base = binary_domain_root(project_root, kind)
    if not base.is_dir():
        return 0
    removed = 0
    now = time.time()
    for child in base.iterdir():
        if not child.is_dir():
            continue
        try:
            if now - child.stat().st_mtime > max_age_s:
                shutil.rmtree(child, ignore_errors=True)
                removed += 1
        except OSError as e:
            print(f"shadow farm prune skipped {child}: {e}", file=sys.stderr)
    return removed

def dir_size_bytes(path: Path) -> int:
    """目录体积（池 LRU 预算核算用）；统计中断返回已累计值。"""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for f in filenames:
            try:
                total += (Path(dirpath) / f).stat().st_size
            except OSError:
                continue
    return total

def pool_budget_bytes() -> int:
    raw = env_get(ENV_POOL_BUDGET_MB, "")
    try:
        v = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_POOL_BUDGET_MB * 1024 * 1024
    return max(1, v) * 1024 * 1024

def pool_max_slots() -> int:
    """warm 池槽上限（§SPEC-203 测量旋钮：env 覆写，缺省 = DEFAULT 常量）。

    缺省路径读模块常量（保持既有 monkeypatch seam）；无效值 stderr 告警后
    回退默认（不静默）；钳制下限 1（与 pool_budget_bytes 的 max(1, v) 先例
    同语义）。"""
    raw = env_get(ENV_POOL_MAX_SLOTS, "")
    if raw.strip() == "":
        return DEFAULT_POOL_MAX_SLOTS
    try:
        return max(1, int(raw))
    except ValueError:
        print(f"shadowpool: invalid {ENV_POOL_MAX_SLOTS}={raw!r} — "
              f"falling back to default {DEFAULT_POOL_MAX_SLOTS}",
              file=sys.stderr)
        return DEFAULT_POOL_MAX_SLOTS

def full_census_requested() -> bool:
    """全量 census 仅显式 env / 建槽验收触发（终案 §3.4 规则 6）。"""
    return env_get(ENV_FULL_CENSUS, "").strip() not in ("", "0", "false")

def qa_disk_bytes(project_root: str) -> int:
    """磁盘占用核算：目标项目 .qa-cache + ext4 影子农场树（字节）。

    农场根按 linux 域解析（win64 池根本就在 .qa-cache 内，不会重复计数）；
    任一路径缺失按 0 计——测量面不抛，不干扰主契约。（SEE-1771 r5：
    计时仪表中立化时留在 shadow 域——本函数度量对象是影子农场与
    .qa-cache，属 shadow 领地。）"""
    from pathlib import Path as _P
    total = dir_size_bytes(_P(project_root) / ".qa-cache")
    farm = binary_domain_root(project_root, "linux")
    if farm.is_dir():
        total += dir_size_bytes(farm)
    return total
