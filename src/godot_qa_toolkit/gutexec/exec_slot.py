"""SEE-1805 §SPEC-009：执行隔离槽——固定槽目录复用、增量实拷同步（不
硬链）、单槽 flock 租约、独立 HOME/TMPDIR/XDG、gate_root 解析回真实
项目根（GlobalGodotGate 锚真实根沿用既有跨进程闸，D12）。

锁顺序纪律：单槽租约 → GlobalGodotGate（闸在租约内）；账本
``heads.lock`` 绝不与槽租约嵌套（账本短锁只在无租约上下文里取）。

D1 边界：本模块只 import 标准库、``digest`` 与 gutexec 包内子模块。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - 原生 Windows 降级
    fcntl = None

from ..digest import sha256_file
from . import engine

SLOT_MARK = ".gqt-exec-slot.json"
ENV_EXEC_SLOT_GROUP = "GQT_EXEC_SLOT_GROUP"
_ENV_ROOT = ".qa-exec-env"
_DEFAULT_GROUP = "arms"


class SlotSyncError(Exception):
    """槽同步具名失败（只读目录内的悬空链接——shadow 契约同形：调用方
    转领域错误，CLI 出具名信封）。"""


def slot_root(project_root: str, group: str = _DEFAULT_GROUP) -> Path:
    return (Path(project_root) / ".qa-cache" / "gqt-exec-slots" / group)


def pool_size(project_root: str = ".") -> int:
    """槽池容量：``max(1, engine.slot_capacity())``——与跨进程闸同 env
    同值，租约数即并发引擎腿上限。"""
    return max(1, engine.slot_capacity())


def write_text_atomic(path: Path, text: str) -> None:
    """同目录唯一 tmp + ``os.replace`` 原子写（槽内文件自有 inode）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=".exec-slot.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_slot_files(slot: Path, files: dict) -> None:
    """批量写槽内文件（{abs path in slot: text}），逐文件原子。"""
    for path, text in files.items():
        write_text_atomic(Path(path), text)


def slot_xdg(slot: Path) -> Path:
    return Path(slot) / _ENV_ROOT / "xdg"


def slot_home(slot: Path) -> Path:
    return Path(slot) / _ENV_ROOT / "home"


def slot_tmp(slot: Path) -> Path:
    return Path(slot) / _ENV_ROOT / "tmp"


def leg_env_for_xdg(xdg: Path, home: Path, tmp: Path,
                    base_env: "dict | None" = None) -> dict:
    """腿环境：独立 HOME/TMPDIR/XDG_DATA_HOME（全部锚隔离目录内、非宿主
    值）；其余继承 base_env（缺省宿主 env）。"""
    for d in (xdg, home, tmp):
        Path(d).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ if base_env is None else base_env)
    env["XDG_DATA_HOME"] = str(xdg)
    env["HOME"] = str(home)
    env["TMPDIR"] = str(tmp)
    return env


def slot_env(slot: Path) -> dict:
    """槽腿环境便捷式：xdg/home/tmp 全部锚槽内 ``.qa-exec-env/``。"""
    return leg_env_for_xdg(slot_xdg(slot), slot_home(slot), slot_tmp(slot))


def rep_env_for(run_root, run_uuid: str, idx: int, rep: int) -> tuple:
    """腿 rep 环境单源：``run_root`` 带 ``SLOT_MARK``（隔离槽）→ 槽内
    env（独立 HOME/TMPDIR/XDG 锚槽内、复用固定目录）；否则既有 per-rep
    mkdtemp XDG 行为（env 只设 XDG_DATA_HOME，HOME/TMPDIR 继承宿主）。
    返回 ``(env, xdg_dir)``。"""
    rr = Path(run_root)
    if (rr / SLOT_MARK).is_file():
        env = slot_env(rr)
        return env, env["XDG_DATA_HOME"]
    xdg = tempfile.mkdtemp(
        prefix=f"gqt-shard-{run_uuid[:8]}-{idx}-r{rep}-")
    env = dict(os.environ)
    env["XDG_DATA_HOME"] = xdg
    return env, xdg


def _copy_regular(src: Path, dst: Path) -> None:
    """实拷贝（不硬链——硬链会在槽内写穿源树）；先落 tmp 再替换保持
    已有 inode 稳定的读侧语义由「内容未变不拷」承担。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def st_dev_ino(p: Path) -> tuple:
    st = p.stat()
    return (st.st_dev, st.st_ino)


def _dangling_policy(entry_path: Path, disclosure: dict) -> None:
    """悬空链接处置（shadow 契约同形）：所在目录可写 → 跳过并计入
    ``dangling_links_removed``（等价旧「移除」语义，源树不动）；只读
    目录 → 具名失败（旧路径「无法移除」同名文案锚点保留）。"""
    try:
        os.stat(entry_path)
        return
    except OSError:
        pass
    parent = entry_path.parent
    if os.access(parent, os.W_OK):
        disclosure.setdefault("dangling_links_removed", 0)
        disclosure["dangling_links_removed"] += 1
        return
    raise SlotSyncError(
        f"shadow dangling symlink cannot be removed: {entry_path}: "
        f"parent directory is read-only")


def _iter_source_files(source: Path, seen_dirs: set, prefix: str = "",
                       disclosure: "dict | None" = None):
    """源树受控遍历（yield (rel_posix, src_path, is_symlink)）：symlink
    目录解引用实拷（visited 环守卫），symlink 文件按普通文件解引用；
    悬空链接按 ``_dangling_policy`` 处置。"""
    for entry in sorted(os.scandir(source), key=lambda e: e.name):
        if entry.is_symlink():
            try:
                st = os.stat(entry.path)
            except OSError:
                if disclosure is not None:
                    _dangling_policy(Path(entry.path), disclosure)
                continue
            if os.path.isdir(entry.path):
                real = Path(os.path.realpath(entry.path))
                marker = (st.st_dev, st.st_ino)
                if marker in seen_dirs:
                    continue
                seen_dirs.add(marker)
                yield from _iter_source_files(
                    real, seen_dirs, prefix + entry.name + "/",
                    disclosure)
            else:
                yield (prefix + entry.name, Path(entry.path), True)
            continue
        if entry.is_dir():
            marker = st_dev_ino(Path(entry.path))
            if marker in seen_dirs:
                continue
            seen_dirs.add(marker)
            yield from _iter_source_files(
                Path(entry.path), seen_dirs, prefix + entry.name + "/",
                disclosure)
        else:
            yield (prefix + entry.name, Path(entry.path), False)


def sync_slot_tree(slot: Path, source: Path,
                   disclosure: "dict | None" = None,
                   exclude: "tuple[str, ...]" = (".qa-cache",)) -> dict:
    """增量实拷同步（只同步变更）：源 → 槽。内容未变的文件不动（inode
    稳定）；变更/新增实拷；源已删的槽内文件删除；symlink 一律解引用为
    普通文件/实拷目录。返回披露 {"copied", "deleted",
    "symlinks_dereferenced"}。"""
    slot = Path(slot)
    source = Path(source)
    d = disclosure if disclosure is not None else {}
    d.setdefault("copied", 0)
    d.setdefault("deleted", 0)
    d.setdefault("symlinks_dereferenced", 0)
    if not source.is_dir():
        return d
    slot_files: dict = {}
    for dirpath, _dirnames, filenames in os.walk(slot):
        for name in filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(slot).as_posix()
            if not rel.startswith(exclude) and not rel.endswith(".tmp") \
                    and rel != SLOT_MARK:
                slot_files[rel] = p
    source_files: dict = {}
    seen_dirs: set = set()
    for base in sorted(source.iterdir(), key=lambda p: p.name):
        if base.name in exclude:
            continue
        walk_root = base
        prefix = base.name + "/" if base.is_dir() or base.is_symlink() \
            and os.path.isdir(base) else ""
        if base.is_symlink() and os.path.isdir(base):
            walk_root = Path(os.path.realpath(base))
            marker = st_dev_ino(base)
            if marker in seen_dirs:
                continue
            seen_dirs.add(marker)
        elif base.is_dir():
            marker = st_dev_ino(base)
            if marker in seen_dirs:
                continue
            seen_dirs.add(marker)
        if prefix:
            for rel, p, is_link in _iter_source_files(
                    walk_root, seen_dirs, prefix, d):
                source_files[rel] = p
                if is_link:
                    d["symlinks_dereferenced"] += 1
        else:
            if base.is_symlink():
                try:
                    os.stat(base)
                except OSError:
                    _dangling_policy(base, d)
                    continue
            source_files[base.name] = base
            if base.is_symlink():
                d["symlinks_dereferenced"] += 1
    for rel, src_path in source_files.items():
        dst = slot / rel
        if dst.is_file():
            try:
                if dst.stat().st_size == src_path.stat().st_size \
                        and sha256_file(dst) == sha256_file(src_path):
                    slot_files.pop(rel, None)
                    continue
            except OSError:
                pass
        _copy_regular(src_path, dst)
        d["copied"] += 1
        slot_files.pop(rel, None)
    for rel, p in slot_files.items():
        try:
            p.unlink()
            d["deleted"] += 1
        except OSError:
            pass
    return d


def real_root_of(path: "str | Path") -> "str | None":
    """槽内路径 → 真实项目根（沿 ``gqt-exec-slots`` 锚点解析）；非槽
    路径返回 None。"""
    p = Path(path).resolve()
    for parent in (p, *p.parents):
        if parent.name == "gqt-exec-slots" and parent.parent.name == \
                ".qa-cache":
            return str(parent.parent.parent)
    return None


def _real_gate_root(gate_root, slot: Path) -> str:
    """把槽路径 ``gate_root`` 解析回真实项目根（闸锚真实根——所有槽共享
    同一把跨进程闸）；非槽路径原样返回。"""
    real = real_root_of(gate_root if gate_root is not None else slot)
    return real if real is not None else str(gate_root)


class IsolationSlot:
    """单槽租约句柄：root（槽目录）、group、index、real_root。"""

    def __init__(self, root: Path, group: str, index: int,
                 real_root: str, fd):
        self.root = root
        self.group = group
        self.index = index
        self.real_root = real_root
        self._fd = fd

    def gate_root(self, gate_root=None) -> str:
        return _real_gate_root(gate_root, self.root)

    def env(self) -> dict:
        return slot_env(self.root)


@contextmanager
def acquire_exec_slot(project_root: str, *, group: str = _DEFAULT_GROUP,
                      pool_size_override: "int | None" = None,
                      wait_timeout_s: "float | None" = None):
    """单槽 flock 租约：``<project>/.qa-cache/gqt-exec-slots/<group>/
    slot-<i>``；租约文件 ``slot-<i>.lease``。创建槽时落
    ``SLOT_MARK`` manifest（{"real_root", "group", "index"}）。等待有界：
    超限抛具名 ``engine.GateWaitTimeoutError``。"""
    root = str(Path(project_root).resolve())
    base = slot_root(root, group)
    base.mkdir(parents=True, exist_ok=True)
    ignore = base.parent / ".gitignore"
    if not ignore.exists():
        try:
            ignore.write_text("*\n", encoding="utf-8")
        except OSError:
            pass
    pool = int(pool_size_override) if pool_size_override is not None \
        else pool_size(root)
    deadline = (time.monotonic() + wait_timeout_s
                if wait_timeout_s is not None else None)
    if fcntl is None:
        yield IsolationSlot(base / "slot-0", group, 0, root, None)
        return
    while True:
        opened_any = False
        for i in range(pool):
            lease = base / f"slot-{i}.lease"
            try:
                fd = open(lease, "a+")
            except OSError:
                continue
            opened_any = True
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fd.close()
                continue
            slot_dir = base / f"slot-{i}"
            slot_dir.mkdir(parents=True, exist_ok=True)
            write_text_atomic(slot_dir / SLOT_MARK, json.dumps(
                {"real_root": root, "group": group, "index": i},
                ensure_ascii=False, sort_keys=True))
            handle = IsolationSlot(slot_dir, group, i, root, fd)
            try:
                yield handle
            finally:
                try:
                    fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                fd.close()
            return
        if deadline is not None and time.monotonic() >= deadline:
            raise engine.GateWaitTimeoutError(
                f"exec slot wait exceeded {wait_timeout_s}s "
                f"(pool={pool}, slots_dir={base})",
                cap_s=wait_timeout_s,
                source=f"parameter wait_timeout_s={wait_timeout_s}")
        if not opened_any:
            # 槽位文件全部建不出 = 环境坏：与闸同档降级（限流绝不变成
            # 无限阻塞点）
            yield IsolationSlot(base / "slot-0", group, 0, root, None)
            return
        time.sleep(0.05)
