"""SEE-1805 §SPEC-009：执行隔离槽——固定槽目录复用、manifest 增量实拷
同步（不硬链、不逐文件重算 sha）、单槽 flock 租约（有界等待）、独立
HOME/TMPDIR/XDG、gate_root 解析回真实项目根（GlobalGodotGate 锚真实根
沿用既有跨进程闸，D12）。

锁顺序纪律：单槽租约 → GlobalGodotGate（闸在租约内）；账本
``heads.lock`` 绝不与槽租约嵌套（账本短锁只在无租约上下文里取）。

同步契约（M-1 定稿）：``sync_slot_tree(source_root, slot_root,
manifest_path=None)``——manifest 落 ``<slot 父目录>/.manifests/<slot
名>.json`` 记录源 ``(size, mtime_ns)``；未变且槽内 size 相符 → 跳过
（``skipped``，不重算 sha）；变更/新增经 tmp+``os.replace`` 写槽
（``copied``）；manifest 有而源已删 → 删槽内文件（``removed``，槽内
引擎自生文件不在 manifest 故永不清除）。默认排除 ``.git``/``.qa-cache``
/``__pycache__``/``tests/reports/junit_report.xml``/``SLOT_MARK``。

D1 边界：本模块只 import 标准库、``digest`` 与 gutexec 包内子模块。"""

from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - 原生 Windows 降级
    fcntl = None

from . import engine

SLOT_MARK = ".gqt-exec-slot.json"
ENV_EXEC_SLOT_GROUP = "GQT_EXEC_SLOT_GROUP"
_ENV_ROOT = ".qa-exec-env"
_DEFAULT_GROUP = "arms"
_DEFAULT_WAIT_TIMEOUT_S = 600.0
_EXCLUDED_PARTS = (".git", ".qa-cache", "__pycache__")
_EXCLUDED_RELS = ("tests/reports/junit_report.xml",)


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


def leg_env_for_xdg(xdg, base_env: "dict | None" = None,
                    isolate_home: bool = False) -> dict:
    """腿环境（计划契约形）：``XDG_DATA_HOME`` 锚隔离目录；``isolate_
    home=True`` 时另设独立 ``HOME``/``TMPDIR``（锚 xdg 同级隔离目录）。
    其余继承 base_env（缺省宿主 env）。"""
    xdg = Path(xdg)
    xdg.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ if base_env is None else base_env)
    env["XDG_DATA_HOME"] = str(xdg)
    if isolate_home:
        home = xdg.parent / "home"
        tmp = xdg.parent / "tmp"
        home.mkdir(parents=True, exist_ok=True)
        tmp.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home)
        env["TMPDIR"] = str(tmp)
    return env


def slot_env(slot: Path) -> dict:
    """槽腿环境便捷式：xdg/home/tmp 全部锚槽内 ``.qa-exec-env/``。"""
    return leg_env_for_xdg(slot_xdg(slot), isolate_home=True)


def rep_env_for(run_root, run_uuid: str, idx: int, rep: int) -> tuple:
    """腿 rep 环境单源：``run_root`` 带 ``SLOT_MARK``（隔离槽）→ 槽内
    env（独立 HOME/TMPDIR；XDG 落**本轮专属子目录** ``runs/<run_uuid>``
    ——SEE-1813 DEF-12：租约释放后同一槽会被其它进程拿到，槽内共享
    固定目录会让前一轮的 XDG 清理误删后者正在写的数据）；否则既有
    per-rep mkdtemp XDG 行为（env 只设 XDG_DATA_HOME，HOME/TMPDIR
    继承宿主）。返回 ``(env, xdg_dir)``。"""
    rr = Path(run_root)
    if (rr / SLOT_MARK).is_file():
        env = slot_env(rr)
        xdg = Path(env["XDG_DATA_HOME"]).parent / "runs" / run_uuid
        xdg.mkdir(parents=True, exist_ok=True)
        env["XDG_DATA_HOME"] = str(xdg)
        return env, str(xdg)
    xdg = tempfile.mkdtemp(
        prefix=f"gqt-shard-{run_uuid[:8]}-{idx}-r{rep}-")
    env = dict(os.environ)
    env["XDG_DATA_HOME"] = xdg
    return env, xdg


@contextmanager
def acquire_synced_exec_slot(project_root, *, group: str = _DEFAULT_GROUP,
                             pool_size_override: "int | None" = None,
                             wait_timeout_s: "float | None" = None):
    """租约＋增量同步一体（SEE-1813 §SPEC-018/DEF-13）：取得槽租约并
    完成一次 ``sync_slot_tree``，yield ``(slot, 同步披露)``。
    ``SlotSyncError`` / ``GateWaitTimeoutError`` 原样上抛——调用方按
    各自路径转领域错误或具名状态（DEF-14）。"""
    with acquire_exec_slot(project_root, group=group,
                           pool_size_override=pool_size_override,
                           wait_timeout_s=wait_timeout_s) as slot:
        disclosure = sync_slot_tree(project_root, slot.root)
        yield slot, disclosure


def default_manifest_path(slot: Path) -> Path:
    """manifest 缺省落点：``<slot 父目录>/.manifests/<slot 名>.json``。"""
    slot = Path(slot)
    return slot.parent / ".manifests" / f"{slot.name}.json"


def _excluded(rel: str) -> bool:
    parts = rel.split("/")
    if any(p in _EXCLUDED_PARTS for p in parts):
        return True
    # D-013 返工第②步（槽生命周期）：一次性私有套件目录 .gqt-run-* 是各轮
    # 独立临时产物，绝不能随主根同步进持久槽（并发腿同步时把别人在建的
    # 套件目录拷进槽内，主根清理后槽内残留堆积）。增量同步不跟踪也不清理
    # 非本槽自生的它们（下方 _clean_transient_suite_dirs 只清槽内已存的）。
    if any(p.startswith(".gqt-run-") for p in parts):
        return True
    return rel in _EXCLUDED_RELS or rel == SLOT_MARK


def _clean_transient_suite_dirs(slot: Path) -> None:
    """清理槽内 `gherkin/generated/` 下残留的 `.gqt-run-*` 目录（槽由调用方
    独占租约持有期间调用；一次性私有套件目录的生命周期归槽管，不归引擎
    自生缓存）。"""
    import shutil

    gen = slot / "gherkin" / "generated"
    if not gen.is_dir():
        return
    for entry in sorted(gen.iterdir()):
        if entry.name.startswith(".gqt-run-") and entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)


def _copy_regular(src: Path, dst: Path) -> None:
    """实拷贝（不硬链——硬链会在槽内写穿源树）：同目录 tmp + 字节
    ``os.replace`` 原子落槽（不原地覆写已有 inode）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dst.parent),
                               prefix=".slot-sync.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f, open(src, "rb") as g:
            while True:
                chunk = g.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(dst))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def st_dev_ino(p: Path) -> tuple:
    st = p.stat()
    return (st.st_dev, st.st_ino)


def _stat_of(path):
    """``os.stat`` 或 None（悬空/不可达）。"""
    try:
        return os.stat(path)
    except OSError:
        return None


def _dangling_policy(entry_path: Path, disclosure: dict) -> None:
    """悬空链接处置（shadow 契约同形）：所在目录可写 → 跳过并计入
    ``dangling_links_removed``（等价旧「移除」语义，源树不动）；只读
    目录 → 具名失败（旧路径「无法移除」同名文案锚点保留）。"""
    parent = entry_path.parent
    if os.access(parent, os.W_OK):
        disclosure["dangling_links_removed"] += 1
        return
    raise SlotSyncError(
        f"dangling symlink cannot be removed: {entry_path}: "
        f"parent directory is read-only")


def _dangling_disclose(entry, disclosure) -> None:
    """悬空时按 ``_dangling_policy`` 处置（disclosure 可为 None）。"""
    if disclosure is not None:
        _dangling_policy(Path(entry.path), disclosure)


def _symlink_dir_iter(entry, st, seen_dirs, prefix, disclosure):
    """symlink 目录解引用实拷下钻（visited 环守卫）。"""
    real = Path(os.path.realpath(entry.path))
    marker = (st.st_dev, st.st_ino)
    if marker in seen_dirs:
        return
    seen_dirs.add(marker)
    yield from _iter_source_files(
        real, seen_dirs, prefix + entry.name + "/", disclosure)


def _iter_symlink_entry(entry, seen_dirs, prefix, disclosure):
    """symlink 条目解引用（yield (rel, src, True)）：悬空按
    ``_dangling_policy`` 处置；目录解引用实拷下钻（visited 环守卫）。"""
    st = _stat_of(entry.path)
    if st is None:
        _dangling_disclose(entry, disclosure)
        return
    if os.path.isdir(entry.path):
        yield from _symlink_dir_iter(entry, st, seen_dirs, prefix,
                                     disclosure)
        return
    yield (prefix + entry.name, Path(entry.path), True)


def _iter_source_files(source: Path, seen_dirs: set, prefix: str = "",
                       disclosure: "dict | None" = None):
    """源树受控遍历（yield (rel_posix, src_path, is_symlink)）：symlink
    目录解引用实拷（visited 环守卫），symlink 文件按普通文件解引用；
    悬空链接按 ``_dangling_policy`` 处置。"""
    for entry in sorted(os.scandir(source), key=lambda e: e.name):
        if entry.is_symlink():
            yield from _iter_symlink_entry(entry, seen_dirs, prefix,
                                           disclosure)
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


def sync_slot_tree(source_root, slot_root, manifest_path=None) -> dict:
    """manifest 增量实拷同步（M-1 契约）：源 → 槽，只同步变更。

    - manifest（缺省 ``default_manifest_path(slot)``）记录源
      ``(size, mtime_ns)``；未变且槽内文件存在且 size 相符 → ``skipped``
      （零 sha 重算）；变更/新增 → tmp+``os.replace`` 实拷 ``copied``；
      manifest 有而源已删 → 删槽内文件 ``removed``（``deleted`` 为同值
      别名）——槽内引擎自生文件不在 manifest，永不清除；
    - 默认排除 ``.git``/``.qa-cache``/``__pycache__``/
      ``tests/reports/junit_report.xml``/``SLOT_MARK``；``.godot`` 按
      manifest 同口径增量覆盖、槽内自生缓存不清除；
    - symlink 一律解引用为普通文件/实拷目录；悬空按 ``_dangling_policy``。

    返回披露 ``{"copied", "skipped", "removed", "deleted",
    "symlinks_dereferenced", "dangling_links_removed"}``。"""
    slot = Path(slot_root)
    source = Path(source_root)
    d = {"copied": 0, "skipped": 0, "removed": 0, "deleted": 0,
         "symlinks_dereferenced": 0, "dangling_links_removed": 0}
    mpath = Path(manifest_path) if manifest_path is not None \
        else default_manifest_path(slot)
    manifest: dict = _load_manifest(mpath)
    _clean_transient_suite_dirs(slot)
    if not source.is_dir():
        _write_manifest(mpath, manifest)
        return d
    seen_dirs: set = set()

    def _scan_prefix(walk_root, prefix, source_files) -> None:
        for rel, p, is_link in _iter_source_files(walk_root, seen_dirs,
                                                  prefix, d):
            if _excluded(rel):
                continue
            source_files[rel] = p
            if is_link:
                d["symlinks_dereferenced"] += 1

    def _mark_seen(path) -> bool:
        marker = st_dev_ino(path)
        if marker in seen_dirs:
            return False
        seen_dirs.add(marker)
        return True

    def _scan_single(base, source_files) -> bool:
        """True → 本条已消费（调用方 continue）。"""
        if base.is_symlink():
            if _stat_of(base) is None:
                _dangling_policy(base, d)
                return True
        if not _excluded(base.name):
            source_files[base.name] = base
        if base.is_symlink():
            d["symlinks_dereferenced"] += 1
        return False

    def _scan_base(base, source_files) -> bool:
        if base.name in _EXCLUDED_PARTS:
            return True
        is_link_dir = base.is_symlink() and os.path.isdir(base)
        if is_link_dir or base.is_dir():
            if not _mark_seen(base):
                return True
            walk_root = Path(os.path.realpath(base)) if is_link_dir \
                else base
            _scan_prefix(walk_root, base.name + "/", source_files)
            return True
        return _scan_single(base, source_files)

    def _scan() -> dict:
        source_files: dict = {}
        for base in sorted(source.iterdir(), key=lambda p: p.name):
            _scan_base(base, source_files)
        return source_files

    def _sync_entry(rel, src_path, manifest, new_manifest) -> None:
        try:
            st = src_path.stat()
            stat_key = [st.st_size, st.st_mtime_ns]
        except OSError:
            return
        new_manifest[rel] = stat_key
        dst = slot / rel
        old = manifest.get(rel)
        if dst.is_file() and isinstance(old, list) \
                and old[0] == stat_key[0] and old[1] == stat_key[1] \
                and dst.stat().st_size == stat_key[0]:
            d["skipped"] += 1
            return
        _copy_regular(src_path, dst)
        d["copied"] += 1

    def _prune_removed(manifest, new_manifest) -> None:
        # 槽内引擎自生文件不在 manifest，永不清除
        for rel in sorted(manifest):
            if rel in new_manifest:
                continue
            dst = slot / rel
            if dst.is_file():
                try:
                    dst.unlink()
                    d["removed"] += 1
                except OSError:
                    new_manifest[rel] = manifest[rel]

    source_files = _scan()
    new_manifest: dict = {}
    for rel, src_path in sorted(source_files.items()):
        _sync_entry(rel, src_path, manifest, new_manifest)
    _prune_removed(manifest, new_manifest)
    d["deleted"] = d["removed"]
    _write_manifest(mpath, new_manifest)
    return d


def _load_manifest(mpath: Path) -> dict:
    """manifest 装载：缺文件/坏 JSON/形状不符 → 空表（全量重扫）。"""
    if not mpath.is_file():
        return {}
    try:
        loaded = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return _valid_manifest(loaded)


def _valid_manifest(loaded) -> dict:
    """形状过滤：``{str: [size, mtime_ns]}`` 以外的条目剔除。"""
    if isinstance(loaded, dict):
        return {str(k): v for k, v in loaded.items()
                if isinstance(v, list) and len(v) == 2}
    return {}


def _write_manifest(mpath: Path, manifest: dict) -> None:
    try:
        write_text_atomic(mpath, json.dumps(
            manifest, ensure_ascii=False, sort_keys=True))
    except OSError:
        pass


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


def _slot_env_guard(base) -> None:
    """槽基目录 ``.gitignore`` 守卫（失败吞掉——不影响租约语义）。"""
    ignore = base.parent / ".gitignore"
    if not ignore.exists():
        try:
            ignore.write_text("*\n", encoding="utf-8")
        except OSError:
            pass


def _wait_cap(wait_timeout_s) -> float:
    """等待上限：显式值优先，缺省 600s。"""
    return wait_timeout_s if wait_timeout_s is not None \
        else _DEFAULT_WAIT_TIMEOUT_S


def _fallback_slot(base, group, root) -> IsolationSlot:
    """fcntl 缺失/槽位全建不出时的降级槽（与闸同档降级，限流绝不变成
    无限阻塞点）。"""
    return IsolationSlot(base / "slot-0", group, 0, root, None)


def _try_open_lease(lease) -> "tuple[int | None, bool]":
    """打开租约文件并尝试非阻塞独占 flock → ``(fd, opened)``：占用时
    ``fd=None`` 但 ``opened=True``（文件可开＝环境未坏，应重试等待）。"""
    try:
        fd = open(lease, "a+")
    except OSError:
        return None, False
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return None, True
    return fd, True


def _release_lease(fd) -> None:
    try:
        fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        fd.close()
    except OSError:
        pass


@contextmanager
def acquire_exec_slot(project_root: str, *, group: str = _DEFAULT_GROUP,
                      pool_size_override: "int | None" = None,
                      wait_timeout_s: "float | None" = None):
    """单槽 flock 租约：``<project>/.qa-cache/gqt-exec-slots/<group>/
    slot-<i>``；租约文件 ``slot-<i>.lease``。创建槽时落
    ``SLOT_MARK`` manifest（{"real_root", "group", "index"}）。等待有界：
    缺省上限 600s，超限抛具名 ``engine.GateWaitTimeoutError``（不无限
    等）。"""
    root = str(Path(project_root).resolve())
    base = slot_root(root, group)
    base.mkdir(parents=True, exist_ok=True)
    _slot_env_guard(base)
    pool = int(pool_size_override) if pool_size_override is not None \
        else pool_size(root)
    deadline = time.monotonic() + _wait_cap(wait_timeout_s)
    if fcntl is None:
        yield _fallback_slot(base, group, root)
        return

    def _try_slots():
        opened_any = False
        for i in range(pool):
            fd, opened = _try_open_lease(base / f"slot-{i}.lease")
            opened_any = opened_any or opened
            if fd is None:
                continue
            slot_dir = base / f"slot-{i}"
            slot_dir.mkdir(parents=True, exist_ok=True)
            write_text_atomic(slot_dir / SLOT_MARK, json.dumps(
                {"real_root": root, "group": group, "index": i},
                ensure_ascii=False, sort_keys=True))
            try:
                yield IsolationSlot(slot_dir, group, i, root, fd)
            finally:
                _release_lease(fd)
            return "resumed"
        return opened_any

    while True:
        resumed = yield from _try_slots()
        if resumed == "resumed":
            return
        if time.monotonic() >= deadline:
            cap = _wait_cap(wait_timeout_s)
            raise engine.GateWaitTimeoutError(
                f"exec slot wait exceeded {cap}s "
                f"(pool={pool}, slots_dir={base})",
                cap_s=cap,
                source=f"parameter wait_timeout_s={cap}")
        if not resumed:
            # 槽位文件全部建不出 = 环境坏：与闸同档降级（限流绝不变成
            # 无限阻塞点）
            yield _fallback_slot(base, group, root)
            return
        time.sleep(0.05)
