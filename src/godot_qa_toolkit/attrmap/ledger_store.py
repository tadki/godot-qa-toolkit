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
import time
from contextlib import contextmanager
from pathlib import Path

from ..digest import canonical_sha256
from ..map_errors import MapContractError, MapLockWaitTimeoutError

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


def validate_record(record: dict) -> None:
    """记录边界校验：schema/车道/身份/来源/摘要形状 fail-loud。"""
    if record.get("schema_version") != LEDGER_RECORD_SCHEMA:
        raise ValueError(
            f"ledger record schema {record.get('schema_version')!r} != "
            f"{LEDGER_RECORD_SCHEMA!r}")
    if record.get("lane") not in (LANE_TEST, LANE_SCRIPT):
        raise ValueError(f"ledger record lane {record.get('lane')!r} "
                         f"invalid")
    if record.get("arm") not in (ARM_GUT, ARM_GHERKIN):
        raise ValueError(f"ledger record arm {record.get('arm')!r} invalid")
    ident = str(record.get("identity") or "")
    if not ident:
        raise ValueError("ledger record identity required")
    if record.get("source") != PROBE_SOURCE:
        raise ValueError(
            f"ledger record source {record.get('source')!r} != "
            f"{PROBE_SOURCE!r} — ledger only records probe-measured runs")
    if not isinstance(record.get("lines"), dict):
        raise ValueError("ledger record lines must be {rel: [lines]}")
    if not isinstance(record.get("input_files"), dict) or \
            not record["input_files"]:
        raise ValueError("ledger record input_files required")


def make_record(project_root: str, *, lane: str, arm: str, identity: str,
                script: str, lines: dict, functions=(), verdict="green",
                classification=None, verdict_script=None,
                in_universe=True, duration_s=None, feature_key=None,
                feature_path=None, production_rels=(),
                env_subkey=None, env_subkey_provider=None,
                command_shape=None, decl_deps=None,
                gd_index=None, sha_cache=None,
                source: str = PROBE_SOURCE) -> dict:
    """组装一条记录：输入超集摘要 + 两面子键 + key 单源计算（计算细节
    单源在 ledger_key；本函数只做装配与边界校验，避免存储层重复实现）。
    ``gd_index``/``sha_cache`` 透传给输入超集收集（批量写回必须共享同
    一索引与摘要缓存——绝不逐记录重建索引，H-1）。"""
    from .ledger_key import collect_record_inputs, compute_record_key

    root = str(Path(project_root).resolve())
    if env_subkey is None:
        if env_subkey_provider is None:
            from .ledger_key import env_subkey_provider as _default_provider
            env_subkey_provider = _default_provider
        env_subkey = env_subkey_provider(root, arm, lane)
    inputs = collect_record_inputs(
        root, identity, lane, lines, feature_path=feature_path,
        production_rels=production_rels, decl_deps=decl_deps,
        gd_index=gd_index, sha_cache=sha_cache)
    if command_shape is None:
        command_shape = {"lane": lane, "arm": arm,
                         "runner": ("gherkin" if arm == ARM_GHERKIN
                                    else "gut")}
    key = compute_record_key(identity, command_shape, inputs,
                             env_subkey=env_subkey)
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
        "env_subkey": env_subkey,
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


def write_object(project_root: str, record: dict) -> Path:
    """create-if-absent 原子发布：目标已存在直接返回不改写（D8/S2 同 key
    首写为准）；否则同目录 tmp 写 + fsync + ``os.link`` 原子发布，
    FileExistsError 复用现有对象；非 POSIX（无 os.link）降级短锁内原子
    替换。``finally`` 清自身 tmp——零 ``.tmp`` 残留。"""
    dst = _object_path(project_root, record.get("key"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        return dst
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True)
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=str(dst.parent),
                               prefix=".ledger-obj.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        if hasattr(os, "link"):
            try:
                os.link(tmp, dst)
                return dst
            except FileExistsError:
                return dst
            except OSError as e:
                if e.errno not in (errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP,
                                   errno.ENOSYS):
                    raise
        # 非 POSIX/跨设备降级：短锁内「重读判存 → 原子替换」
        with _heads_lock(str(project_root), timeout_s=30.0):
            if dst.is_file():
                return dst
            os.replace(tmp, dst)
            tmp = None
            return dst
    finally:
        if tmp is not None:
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
            except OSError:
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


def _apply_prune(heads: dict, updates: dict) -> None:
    """R4 整臂剔除：仅当对应臂在 ``prune_arms`` 中时，按
    ``prune_keep_*``（本轮新写该臂身份集）在两类指针表里剔除该臂下消失
    身份的旧指针；身份归属臂判定纯字符串零 IO。``prune_arms`` 缺省/空
    → 零剔除（增量只走显式 remove_*）。"""
    prune_arms = list(updates.get(_PRUNE_ARMS_KEY) or [])
    if not prune_arms:
        return
    keep_methods = {str(k) for k in (updates.get(_PRUNE_KEEP_METHODS) or ())}
    keep_scripts = {str(k) for k in (updates.get(_PRUNE_KEEP_SCRIPTS) or ())}
    for arm in prune_arms:
        for table, keep in (("method_heads", keep_methods),
                            ("script_heads", keep_scripts)):
            slot = heads.get(table)
            if not isinstance(slot, dict):
                continue
            for ident in [k for k in slot
                          if arm_of_identity(k) == arm
                          and str(k) not in keep]:
                del slot[ident]


def merge_heads(project_root: str, updates: dict, *,
                timeout_s: float = 30.0) -> dict:
    """短锁内从磁盘重读 heads → 应用 updates → 原子写回。

    - ``method_heads``/``script_heads`` 按键并入（未点名键默认保留）；
    - ``prune_arms`` + ``prune_keep_methods``/``prune_keep_scripts``（R4
      整臂剔除，见 ``_apply_prune``）；
    - ``remove_methods``/``remove_scripts`` 显式剔除；
    - ``file_identities``/``target_files``/``calibration``/
      ``instrumentable_lines``/``meta``（浅层键级合并）更新。

    返回合并后的新 heads。"""
    root = str(Path(project_root).resolve())
    with _heads_lock(root, timeout_s=timeout_s):
        heads = read_heads(root) or _default_heads()
        for table in ("method_heads", "script_heads", "file_identities"):
            incoming = updates.get(table)
            if isinstance(incoming, dict):
                slot = heads.setdefault(table, {})
                slot.update(incoming)
        for key in ("target_files", "instrumentable_lines"):
            incoming = updates.get(key)
            if incoming is not None:
                heads[key] = incoming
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
        for table, key in (("method_heads", "remove_methods"),
                           ("script_heads", "remove_scripts")):
            removals = updates.get(key)
            if isinstance(removals, (list, tuple, set)):
                slot = heads.setdefault(table, {})
                for ident in removals:
                    slot.pop(str(ident), None)
        _apply_prune(heads, updates)
        heads["schema_version"] = LEDGER_HEADS_SCHEMA
        _write_json_file(heads_path(root), heads)
        return heads


def put_records(project_root: str, records, *, meta_updates=None,
                prune_arms=None, timeout_s: float = 30.0) -> dict:
    """锁外先写全部对象，再一次短锁提交本批指针与可选 meta/prune。多进
    程写不同测试零丢更新；默认不删 objects 孤儿对象（S2 披露）。"""
    root = str(Path(project_root).resolve())
    updates: dict = {}
    for rec in records:
        write_object(root, rec)
        table = ("script_heads" if rec["lane"] == LANE_SCRIPT
                 else "method_heads")
        updates.setdefault(table, {})[rec["identity"]] = rec["key"]
    if prune_arms:
        updates[_PRUNE_ARMS_KEY] = [str(a) for a in prune_arms]
        updates[_PRUNE_KEEP_METHODS] = sorted(
            str(k) for k in (updates.get("method_heads") or {}))
        updates[_PRUNE_KEEP_SCRIPTS] = sorted(
            str(k) for k in (updates.get("script_heads") or {}))
    if meta_updates:
        updates["meta"] = meta_updates
    return merge_heads(root, updates, timeout_s=timeout_s)


# ───────────────── 只读装载 ─────────────────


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
        for ident, key in sorted((heads.get(table) or {}).items()):
            if arm is not None and arm_of_identity(ident) != arm:
                continue
            obj = read_object(project_root, key)
            if isinstance(obj, dict):
                out.append(obj)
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
