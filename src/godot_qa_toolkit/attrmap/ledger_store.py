"""SEE-1805 §SPEC-001/004：账本存储底座——不可变对象目录、当前生效
指针表、独立依赖声明文件；写入原子、同 key 首写为准（D8/S2）；多进程
各写各的记录、短锁内重读合并指针（含 R4 整臂全量剔除）。

目录布局（``.qa-cache/ledger-v1/``）：
- ``objects/<key>.json``：不可变记录对象（create-if-absent，同 key 内容
  首写为准；剔除身份只删指针，旧对象留作孤儿不自动删——S2 披露口径）；
- ``heads.json``：两类车道指针 + file_identities/target_files/
  calibration/instrumentable_lines/meta 快照；
- ``decl_deps.json``：独立依赖声明文件。

依赖：只 import 标准库、digest、map_errors（不 import 其他 ledger 模块
——单向链头，map_status/ledger_key 消费方单向入）。"""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.map_error_types import MapContractError, MapLockWaitTimeoutError

LEDGER_DIR_REL = ".qa-cache/ledger-v1"
LEDGER_HEADS_SCHEMA = "gqt-ledger-heads/1"
LEDGER_RECORD_SCHEMA = "gqt-ledger-record/1"
LEDGER_KEY_VERSION = "gqt-ledger-key/1"
DECL_DEPS_SCHEMA = "gqt-ledger-decl-deps/1"
PROBE_SOURCE = "probe"
LANE_TEST = "test"
LANE_SCRIPT = "script"
ARM_GUT = "gut_full"
ARM_GHERKIN = "gherkin"
SOURCE_RECORD = "record"
SOURCE_DECLARED = "declared"
SOURCE_STATIC = "static"
LEDGER_FALLBACK_REASON = "ledger_records_unfilled_full_fallback"

DECL_RESERVED_KEY = "\u0000decl_deps"
_HEADS_NAME = "heads.json"
_DECL_DEPS_NAME = "decl_deps.json"
_PRUNE_ARMS_KEY = "prune_arms"
_PRUNE_KEEP_METHODS = "prune_keep_methods"
_PRUNE_KEEP_SCRIPTS = "prune_keep_scripts"
_POINTER_KEYS = ("method_heads", "script_heads", "file_identities",
                 "target_files", "calibration", "instrumentable_lines")
_LOCK_CONTENTION_ERRNOS = frozenset(
    {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK})


def ledger_dir(project_root: str) -> Path:
    return Path(project_root) / LEDGER_DIR_REL


def objects_dir(project_root: str) -> Path:
    return ledger_dir(project_root) / "objects"


def heads_path(project_root: str) -> Path:
    return ledger_dir(project_root) / _HEADS_NAME


def decl_deps_path(project_root: str) -> Path:
    return ledger_dir(project_root) / _DECL_DEPS_NAME


def arm_of_identity(identity: str) -> str:
    """身份归属臂判定（纯字符串零 IO）：gherkin 规范身份 → gherkin，
    其余（GUT 方法/夹具/合成裸 basename）→ gut_full。"""
    return ARM_GHERKIN if str(identity).startswith("gherkin://") else ARM_GUT


# ───────────────── 记录组装与边界校验 ─────────────────


_RECORD_FIELDS = ("schema_version", "lane", "arm", "identity", "script",
                  "feature_key", "feature_path", "lines", "functions",
                  "verdict", "classification", "verdict_script",
                  "in_universe", "duration_s", "input_files", "env_subkey",
                  "command_shape", "key", "source")


def _validate_record_meta(record: dict) -> None:
    """记录元面校验：schema/车道/臂（值域 fail-loud）。"""
    if record.get("schema_version") != LEDGER_RECORD_SCHEMA:
        raise ValueError(
            f"ledger record schema {record.get('schema_version')!r} != "
            f"{LEDGER_RECORD_SCHEMA!r}")
    if record.get("lane") not in (LANE_TEST, LANE_SCRIPT):
        raise ValueError(f"ledger record lane {record.get('lane')!r} "
                         f"invalid")
    if record.get("arm") not in (ARM_GUT, ARM_GHERKIN):
        raise ValueError(f"ledger record arm {record.get('arm')!r} invalid")


def _validate_record_identity(record: dict) -> None:
    """记录身份与来源校验（fail-loud）。"""
    ident = str(record.get("identity") or "")
    if not ident:
        raise ValueError("ledger record identity required")
    if record.get("source") != PROBE_SOURCE:
        raise ValueError(
            f"ledger record source {record.get('source')!r} != "
            f"{PROBE_SOURCE!r} — ledger only records probe-measured runs")


def _validate_record_fields(record: dict) -> None:
    """记录行表与输入面校验（fail-loud）。"""
    if not isinstance(record.get("lines"), dict):
        raise ValueError("ledger record lines must be {rel: [lines]}")
    if not isinstance(record.get("input_files"), dict) or \
            not record["input_files"]:
        raise ValueError("ledger record input_files required")


def validate_record(record: dict) -> None:
    """记录边界校验：schema/车道/身份/来源/摘要形状 fail-loud。"""
    _validate_record_meta(record)
    _validate_record_identity(record)
    _validate_record_fields(record)


def _record_env_subkey(root: str, arm: str, lane: str, env_subkey, env_subkey_provider):
    if env_subkey is not None:
        return env_subkey
    provider = env_subkey_provider
    if provider is None:
        from godot_qa_toolkit.attrmap.ledger_key import env_subkey_provider as _default_provider
        provider = _default_provider
    return provider(root, arm, lane)


def make_record(project_root: str, *, lane: str, arm: str, identity: str,
                script: str, lines: dict, functions=(), verdict="green",
                classification=None, verdict_script=None,
                in_universe=True, duration_s=None, feature_key=None,
                feature_path=None, production_rels=(),
                env_subkey=None, env_subkey_provider=None,
                command_shape=None, decl_deps=None,
                gd_index=None, sha_cache=None,
                csv_read_rels=None, batch_cache=None,
                source: str = PROBE_SOURCE) -> dict:
    """组装一条记录：输入超集摘要 + 两面子键 + key 单源计算（计算细节
    单源在 ledger_key；本函数只做装配与边界校验，避免存储层重复实现）。
    ``gd_index``/``sha_cache`` 透传给输入超集收集（批量写回必须共享同
    一索引与摘要缓存——绝不逐记录重建索引，H-1）。
    ``batch_cache``（§SPEC-074②）：批内复用 prod_fold/BFS/声明摘要等
    重复计算；None（默认）行为与历史逐字一致。"""
    from godot_qa_toolkit.attrmap.ledger_key import collect_record_inputs, compute_record_key

    root = str(Path(project_root).resolve())
    env_sub = _record_env_subkey(root, arm, lane, env_subkey, env_subkey_provider)
    inputs = collect_record_inputs(
        root, identity, lane, lines, feature_path=feature_path,
        production_rels=production_rels, decl_deps=decl_deps,
        gd_index=gd_index, sha_cache=sha_cache, csv_read_rels=csv_read_rels,
        batch_cache=batch_cache)
    if command_shape is None:
        command_shape = {"lane": lane, "arm": arm,
                         "runner": ("gherkin" if arm == ARM_GHERKIN
                                    else "gut")}
    key = compute_record_key(identity, command_shape, inputs,
                             env_subkey=env_sub)
    record = {
        "schema_version": LEDGER_RECORD_SCHEMA,
        "lane": lane,
        "arm": arm,
        "identity": identity,
        "script": script,
        "feature_key": feature_key,
        "feature_path": feature_path,
        "lines": {rel: sorted(set(map(int, ls)))
                  for rel, ls in (lines or {}).items()},
        "functions": sorted(set(functions or ())),
        "verdict": verdict,
        "classification": classification,
        "verdict_script": verdict_script,
        "in_universe": bool(in_universe),
        "duration_s": duration_s,
        "input_files": inputs,
        "env_subkey": env_sub,
        "command_shape": command_shape,
        "key": key,
        "source": source,
    }
    validate_record(record)
    return record


# ───────────────── 对象存储（create-if-absent） ─────────────────


def _object_path(project_root: str, key: str) -> Path:
    safe = str(key)
    if not safe or "/" in safe or safe in (".", ".."):
        raise ValueError(f"invalid ledger object key {key!r}")
    return objects_dir(project_root) / f"{safe}.json"


def _write_json_file(path: Path, payload) -> None:
    """同目录唯一 tmp + fsync + os.replace 原子写。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _try_link_publish(tmp: str, dst: Path) -> "Path | None":
    """``os.link`` 原子发布：成功/目标已存在（FileExistsError 复用现有
    对象，不进锁）→ dst；可降级 OSError（EXDEV/EPERM/EOPNOTSUPP/
    ENOSYS）→ None 走短锁降级；其余 OSError 向上抛。"""
    try:
        os.link(tmp, dst)
        return dst
    except FileExistsError:
        return dst
    except OSError as e:
        if e.errno not in (errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP,
                           errno.ENOSYS):
            raise
        return None


def _publish_object_locked(root: str, dst: Path, tmp: str) -> Path:
    """非 POSIX/跨设备降级：短锁内「重读判存 → 原子替换」。``os.replace``
    后调用方对已搬移 tmp 路径的 ``unlink`` 为安静空操作（ENOENT 吞掉，
    与原实现置 ``tmp=None`` 跳过清理等价）。"""
    with _heads_lock(str(root), timeout_s=30.0):
        if dst.is_file():
            return dst
        os.replace(tmp, dst)
        return dst


def _publish_object(root: str, dst: Path, tmp: str) -> Path:
    """os.link 原子发布；不可用/可降级 OSError → 短锁降级；其余 OSError
    上抛（与原实现逐分支等价：成功/FE 静默复用且不进锁，EXDEV/EPERM/
    EOPNOTSUPP/ENOSYS 走锁内降级，其余上抛）。"""
    if hasattr(os, "link"):
        published = _try_link_publish(tmp, dst)
        if published is not None:
            return published
    return _publish_object_locked(str(root), dst, tmp)


_BATCH_STATE: "dict" = {}

_TMP_SWEEP_MAX_AGE_S = 3600


def _sweep_stale_object_tmps(root: str, now: "float | None" = None) -> int:
    """§SPEC-076⑤：清扫进程被硬杀后遗留在对象目录的 ``.ledger-obj.*.tmp``
    （零 tmp 残留判据保持）。只清 mtime 早于 1 小时的文件——进行中批次
    的 tmp 是新鲜的，绝不会误删；返回清扫数。"""
    import time as _time

    now = _time.time() if now is None else float(now)
    swept = 0
    od = objects_dir(str(root))
    try:
        entries = list(od.iterdir())
    except OSError:
        return 0
    for p in entries:
        if not p.name.startswith(".ledger-obj.") or not p.name.endswith(".tmp"):
            continue
        try:
            st = p.stat()
            if now - st.st_mtime > _TMP_SWEEP_MAX_AGE_S:
                p.unlink()
                swept += 1
        except OSError:
            continue
    return swept


def _sync_fs(path: str) -> None:
    """单文件系统同步屏障（实现批 A 修正；§SPEC-076③ 失败具名）：
    ``syncfs`` 只落该路径所在文件系统的脏页，替代全局 ``os.sync``——
    后者在 WSL2 数据盘上会造成秒级停顿且随系统脏页量放大（停点 B 前置
    对比实测 45.8s 离群轮）。内核无 syncfs 时回退 ``os.sync``；
    ``syncfs`` 返回失败时抛 ``MapContractError``（调用方整批不发布、
    不写 heads），绝不静默吞掉失败后照常发布。"""
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        libc.syncfs.restype = ctypes.c_int
        fd = os.open(path, os.O_RDONLY)
        try:
            rc = libc.syncfs(fd)
        finally:
            os.close(fd)
        if rc != 0:
            err = ctypes.get_errno()
            raise MapContractError(
                f"deferred batch syncfs failed on {path}: "
                f"errno={err} — whole batch not published, heads not written")
        return
    except AttributeError:
        os.sync()


class deferred_publish:
    """单轮写回批量发布（SEE-1825 实现批 A）：批内 ``write_object`` 只
    写同目录 tmp（不 fsync、不发布），退出时一次系统同步屏障后按序
    ``os.link`` 原子发布——对象可见性仍先于 heads 替换（调用方在
    ``merge_heads`` 之前退出本上下文），「先建后原子发布、提交前不写
    heads、未跑成即失败」不变量保持且批内失败比逐条发布更干净（零
    发布、零残留）。root 不匹配的写入不受影响。"""

    def __init__(self, root: str):
        self.root = str(root)
        self.pending: list = []

    @property
    def pending_count(self) -> int:
        return len(self.pending)

    def __enter__(self):
        _sweep_stale_object_tmps(self.root)
        ident = threading.get_ident()
        self._prev = _BATCH_STATE.get(ident)
        _BATCH_STATE[ident] = (self.root, self.pending)
        return self

    def __exit__(self, exc_type, exc, tb):
        ident = threading.get_ident()
        if self._prev is None:
            _BATCH_STATE.pop(ident, None)
        else:
            _BATCH_STATE[ident] = self._prev
        if exc_type is None:
            try:
                _sync_fs(self.root)
            except MapContractError:
                # §SPEC-076③：同步屏障失败 → 整批不发布、不写 heads，
                # 本批 tmp 全部丢弃后具名上抛。
                for _dst, tmp in self.pending:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                self.pending = []
                raise
            for dst, tmp in self.pending:
                try:
                    _publish_object(self.root, dst, tmp)
                finally:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        else:
            for _dst, tmp in self.pending:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        self.pending = []
        return False


def _write_tmp(dst: Path, payload: str, durable: bool) -> str:
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=str(dst.parent),
                               prefix=".ledger-obj.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            if durable:
                os.fsync(f.fileno())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return tmp


def write_object(project_root: str, record: dict) -> Path:
    """create-if-absent 原子发布：目标已存在直接返回不改写（D8/S2 同 key
    首写为准）；否则同目录 tmp 写 + fsync + ``os.link`` 原子发布，
    FileExistsError 复用现有对象；非 POSIX（无 os.link）降级短锁内原子
    替换。``finally`` 清自身 tmp——零 ``.tmp`` 残留。
    ``deferred_publish`` 语境且 root 匹配时改为只落 tmp 入批（退出时
    一次屏障后发布）。"""
    root_s = str(project_root)
    dst = _object_path(project_root, record.get("key"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        return dst
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
    defer = _BATCH_STATE.get(threading.get_ident())
    if defer is not None and defer[0] == root_s:
        defer[1].append((dst, _write_tmp(dst, payload, durable=False)))
        return dst
    tmp = _write_tmp(dst, payload, durable=True)
    try:
        return _publish_object(root_s, dst, tmp)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def read_object(project_root: str, key: str) -> "dict | None":
    """按键读对象；缺对象返回 None（不猜）。"""
    p = _object_path(project_root, key)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ───────────────── 短锁与指针合并 ─────────────────


@contextmanager
def _heads_lock(project_root: str, timeout_s: float = 30.0):
    """``heads.json.lock`` 上的 flock NB 轮询短锁：锁内只做读 JSON/合并/
    写文件（毫秒级），无 sha 计算与引擎腿；超时具名
    MapLockWaitTimeoutError（要么等，要么具名失败）。"""
    lock_path = heads_path(project_root).with_name(_HEADS_NAME + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lf = open(lock_path, "a+")
    deadline = time.monotonic() + timeout_s
    try:
        while True:
            try:
                _flock_nb(lf)
                break
            except OSError as e:
                if e.errno not in _LOCK_CONTENTION_ERRNOS:
                    raise
                if time.monotonic() >= deadline:
                    raise MapLockWaitTimeoutError(
                        f"ledger heads lock wait exceeded {timeout_s}s on "
                        f"{lock_path} — another writer holds the lock "
                        f"(named failure, never proceeding without the "
                        f"lock)", cap_s=timeout_s,
                        source=f"parameter timeout_s={timeout_s}") from None
                time.sleep(0.01)
        yield lf
    finally:
        try:
            _flock_unlock(lf)
        finally:
            lf.close()


def _flock_nb(lf) -> None:
    import fcntl

    fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _flock_unlock(lf) -> None:
    import fcntl

    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _default_heads() -> dict:
    return {"schema_version": LEDGER_HEADS_SCHEMA,
            "method_heads": {}, "script_heads": {}, "file_identities": {},
            "target_files": [], "calibration": {},
            "instrumentable_lines": {}, "meta": {}}


def read_heads(project_root: str) -> "dict | None":
    """当前生效指针表；无账本返回 None。"""
    p = heads_path(project_root)
    if not p.is_file():
        return None
    try:
        heads = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if heads.get("schema_version") != LEDGER_HEADS_SCHEMA:
        return None
    return heads


def _prune_slot(heads: dict, table: str, arm: str, keep: set) -> None:
    """单指针表单臂剔除：非 dict 槽位跳过；删除该臂下消失身份的指针。"""
    slot = heads.get(table)
    if not isinstance(slot, dict):
        return
    for ident in [k for k in slot
                  if arm_of_identity(k) == arm
                  and str(k) not in keep]:
        del slot[ident]


def _prune_keep_sets(updates: dict) -> "tuple[set, set]":
    """本轮新写该臂身份集（method/script 两表）。"""
    keep_methods = {str(k) for k in (updates.get(_PRUNE_KEEP_METHODS) or ())}
    keep_scripts = {str(k) for k in (updates.get(_PRUNE_KEEP_SCRIPTS) or ())}
    return keep_methods, keep_scripts


def _apply_prune(heads: dict, updates: dict) -> None:
    """R4 整臂剔除：仅当对应臂在 ``prune_arms`` 中时，按
    ``prune_keep_*``（本轮新写该臂身份集）在两类指针表里剔除该臂下消失
    身份的旧指针；身份归属臂判定纯字符串零 IO。``prune_arms`` 缺省/空
    → 零剔除（增量只走显式 remove_*）。"""
    prune_arms = list(updates.get(_PRUNE_ARMS_KEY) or [])
    if not prune_arms:
        return
    keep_methods, keep_scripts = _prune_keep_sets(updates)
    for arm in prune_arms:
        _prune_slot(heads, "method_heads", arm, keep_methods)
        _prune_slot(heads, "script_heads", arm, keep_scripts)


def _merge_slot_tables(heads: dict, updates: dict) -> None:
    """三类指针表按键并入（未点名键默认保留）。"""
    for table in ("method_heads", "script_heads", "file_identities"):
        incoming = updates.get(table)
        if isinstance(incoming, dict):
            slot = heads.setdefault(table, {})
            slot.update(incoming)


def _merge_scalar_overwrites(heads: dict, updates: dict) -> None:
    """整键覆盖类：点名即整体替换（None 不动）。"""
    for key in ("target_files", "instrumentable_lines"):
        incoming = updates.get(key)
        if incoming is not None:
            heads[key] = incoming


def _merge_calibration_meta(heads: dict, updates: dict) -> None:
    """calibration 浅合并；meta 键级合并（None＝显式清除披露键，LOW-1）。"""
    calibration = updates.get("calibration")
    if isinstance(calibration, dict):
        heads.setdefault("calibration", {}).update(calibration)
    meta = updates.get("meta")
    if isinstance(meta, dict):
        slot = heads.setdefault("meta", {})
        for k, v in meta.items():
            if v is None:
                slot.pop(k, None)  # None = 显式清除该披露键（LOW-1）
            else:
                slot[k] = v


def _merge_removals(heads: dict, updates: dict) -> None:
    """remove_methods/remove_scripts 显式剔除。"""
    for table, key in (("method_heads", "remove_methods"),
                       ("script_heads", "remove_scripts")):
        removals = updates.get(key)
        if isinstance(removals, (list, tuple, set)):
            slot = heads.setdefault(table, {})
            for ident in removals:
                slot.pop(str(ident), None)


def _pop_rels(mapping: dict, rem: set) -> None:
    for r in rem:
        mapping.pop(r, None)


def _remove_files_top(heads: dict, rem: set) -> None:
    tf = heads.get("target_files")
    if isinstance(tf, list):
        heads["target_files"] = [t for t in tf if str(t).removeprefix("res://") not in rem]


def _remove_files_slots(heads: dict, rem: set) -> None:
    for tbl in ("file_identities", "instrumentable_lines"):
        if isinstance(heads.get(tbl), dict):
            _pop_rels(heads[tbl], rem)


def _remove_files_meta(heads: dict, rem: set) -> None:
    meta = heads.get("meta")
    if not isinstance(meta, dict):
        return
    for mk in ("file_sha256", "production_content_sha256"):
        if isinstance(meta.get(mk), dict):
            _pop_rels(meta[mk], rem)


def _merge_remove_files(heads: dict, updates: dict) -> None:
    """``remove_files`` 显式删除 rel：从 ``target_files``/``file_identities``/
    ``instrumentable_lines``/``meta.file_sha256``/``production_content_sha256`` 摘除。"""
    raw = updates.get("remove_files")
    if not isinstance(raw, (list, tuple, set)) or not raw:
        return
    rem = {str(x).removeprefix("res://") for x in raw}
    _remove_files_top(heads, rem)
    _remove_files_slots(heads, rem)
    _remove_files_meta(heads, rem)


def merge_heads(project_root: str, updates: dict, *,
                timeout_s: float = 30.0) -> dict:
    """短锁内从磁盘重读 heads → 应用 updates → 原子写回。

    - ``method_heads``/``script_heads`` 按键并入（未点名键默认保留）；
    - ``prune_arms`` + ``prune_keep_methods``/``prune_keep_scripts``（R4
      整臂剔除，见 ``_apply_prune``）；
    - ``remove_methods``/``remove_scripts`` 显式剔除；
    - ``remove_files`` 从 target/file_identities/instrumentable_lines/file_sha256 摘除 rel；
    - ``file_identities``/``target_files``/``calibration``/
      ``instrumentable_lines``/``meta``（浅层键级合并）更新。

    返回合并后的新 heads。"""
    root = str(Path(project_root).resolve())
    with _heads_lock(root, timeout_s=timeout_s):
        heads = read_heads(root) or _default_heads()
        _merge_slot_tables(heads, updates)
        _merge_scalar_overwrites(heads, updates)
        _merge_calibration_meta(heads, updates)
        _merge_removals(heads, updates)
        _merge_remove_files(heads, updates)
        _apply_prune(heads, updates)
        heads["schema_version"] = LEDGER_HEADS_SCHEMA
        _write_json_file(heads_path(root), heads)
        return heads


def _put_records_pointer_updates(root: str, records) -> dict:
    """锁外写全部对象并汇两类指针更新（写入次序＝记录次序）。"""
    updates: dict = {}
    for rec in records:
        write_object(root, rec)
        table = ("script_heads" if rec["lane"] == LANE_SCRIPT
                 else "method_heads")
        updates.setdefault(table, {})[rec["identity"]] = rec["key"]
    return updates


def _put_records_prune_updates(updates: dict, prune_arms) -> None:
    """R4 整臂剔除参数写回（本轮新写身份集取自本批指针）。"""
    updates[_PRUNE_ARMS_KEY] = [str(a) for a in prune_arms]
    updates[_PRUNE_KEEP_METHODS] = sorted(
        str(k) for k in (updates.get("method_heads") or {}))
    updates[_PRUNE_KEEP_SCRIPTS] = sorted(
        str(k) for k in (updates.get("script_heads") or {}))


def put_records(project_root: str, records, *, meta_updates=None,
                prune_arms=None, timeout_s: float = 30.0) -> dict:
    """锁外先写全部对象，再一次短锁提交本批指针与可选 meta/prune。多进
    程写不同测试零丢更新；默认不删 objects 孤儿对象（S2 披露）。"""
    root = str(Path(project_root).resolve())
    updates = _put_records_pointer_updates(root, records)
    if prune_arms:
        _put_records_prune_updates(updates, prune_arms)
    if meta_updates:
        updates["meta"] = meta_updates
    return merge_heads(root, updates, timeout_s=timeout_s)


# ───────────────── 只读装载 ─────────────────


def _load_current_records(root: str, idents_map, arm) -> list:
    """身份指针装载：按臂过滤（arm=None 全收），缺/坏对象指针跳过。"""
    out: list = []
    for ident, key in sorted(idents_map.items()):
        if arm is not None and arm_of_identity(ident) != arm:
            continue
        obj = read_object(root, key)
        if isinstance(obj, dict):
            out.append(obj)
    return out


def current_records(project_root: str, *, lane=None, arm=None) -> list:
    """当前生效记录（指针 → 对象装载）；缺对象或坏对象的指针跳过
    （由 collect_ledger_record_mismatches 具名 object_missing，不在此
    静默判定新鲜）。"""
    heads = read_heads(project_root)
    if heads is None:
        return []
    out: list = []
    for table, lane_name in (("method_heads", LANE_TEST),
                             ("script_heads", LANE_SCRIPT)):
        if lane is not None and lane != lane_name:
            continue
        out.extend(_load_current_records(str(project_root),
                                         heads.get(table) or {}, arm))
    return out


def file_identities_map(project_root: str) -> dict:
    heads = read_heads(project_root)
    if heads is None:
        return {}
    return dict(heads.get("file_identities") or {})


# ───────────────── 依赖声明文件 ─────────────────


def load_decl_deps(project_root: str) -> dict:
    """依赖声明：缺文件返空 ``deps``；非法 JSON 具名失败（不静默当作
    空——声明面变化必须可觉察）。"""
    p = decl_deps_path(project_root)
    if not p.is_file():
        return {"schema_version": DECL_DEPS_SCHEMA, "deps": {}}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise MapContractError(
            f"ledger decl_deps unreadable: {e}") from e
    if not isinstance(doc, dict) or \
            doc.get("schema_version") != DECL_DEPS_SCHEMA or \
            not isinstance(doc.get("deps"), dict):
        raise MapContractError(
            "ledger decl_deps schema invalid — restore or delete "
            "decl_deps.json")
    return doc


def save_decl_deps(project_root: str, deps: dict) -> None:
    """声明原子写（短锁 + tmp + os.replace）。"""
    root = str(Path(project_root).resolve())
    payload = {"schema_version": DECL_DEPS_SCHEMA,
               "deps": {str(k): sorted(str(v) for v in list(vs))
                        for k, vs in (deps or {}).items()}}
    with _heads_lock(root, timeout_s=30.0):
        _write_json_file(decl_deps_path(root), payload)


def decl_deps_digest(declared_rels) -> str:
    """声明列表摘要（列表本身变化即变化——key 只影响该记录）。"""
    return canonical_sha256(sorted(str(r) for r in (declared_rels or ())))
