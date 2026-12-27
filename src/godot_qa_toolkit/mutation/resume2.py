"""SEE-1420 Phase 1 — resume v2 store（per-file manifest 索引层 + per-mutant
条目保留，一次 schema bump 定案 §三）。

形态：
- ``<project>/.qa-cache/gqt-mutation-resume-v2/<file-key>/manifest.json``——
  per-file 索引层：schema/ops 版本/header hash/含位点 scope hash 表。由
  run 收尾方（串行 run 自身 / 并发父层）单点写入，规避并发 worker 竞态。
- ``<file-key>/<stable-id>.json``——per-mutant 条目（verdict + 全签名
  五元组），tmp+os.replace 原子写；同文件多 worker 各写各
  id，天然无跨 worker 竞态（v1 per-seq 同款结论）。
- file-key = sha1(rel|OPS_VERSION|binary|identity)（SEE-1756 A1：不含测试面）——**无 budget**（D6：
  budget 是每 run 差分后 retry 面的执行上限，不是 verdict 身份成分；进 key
  会让调预算的用户新建全空 manifest，差分收益归零）、**无 --mutation-warning
  / --timeout-factor**（D6 负面清单 + D5 黑名单条款）。
- v1 目录（gqt-mutation-resume）**不读不写不删**、静默忽略（不产生
  任何 stderr 输出）。
- 诚实降级：manifest/条目读失败、schema 不符、毒条目 = 无该数据（重跑），
  绝不抛出、绝不静默合并脏数据。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

from godot_qa_toolkit.timing import binary_kind_tag, project_relative
from godot_qa_toolkit.mutation.identity import identity_sha1
from godot_qa_toolkit.mutation.ops import OPS_VERSION

SCHEMA_V2 = "see1420-resume/2"

RESUME_V1_DIRNAME = "gqt-mutation-resume"
RESUME_V2_DIRNAME = "gqt-mutation-resume-v2"

# 信封核对失败（key 不符）与毒条目同样按无数据处理——身份漂移的条目
# 绝不复用（v1 hardener 同款红线）。
_LAUNCH_FAILURE_MARKERS = (
    "disk injection failed for",
    "beacon failed",
    "godot launch failed (tests did not run):",
)


def file_key(project_root: str, file_path: str, tests_glob: str | None,
             binary_kind: str | None = None,
             identity_sha: str | None = None) -> str:
    """file_key（SEE-1756 A1）：**不含测试面**——键只由「生产文件相对路径
    + OPS_VERSION + 引擎二进制 + 身份包」算出。测试面（新增/删除测试脚本、
    换选面目录）不再作废账本；位点级沿用由差分逐位点判定承接（证书选面
    门 + 测试面摘要比较）。tests_glob 形参保留仅为 manifest 披露，不进键。

    SEE-1550：身份包成分——inject_scheme/godot 版本/wiring/GUT 哈希任一
    漂移 = 旧 key 永不再命中（旧条目不读不写不删）。"""
    kind = binary_kind if binary_kind is not None else binary_kind_tag(None)
    rel = project_relative(project_root, file_path)
    payload = f"{rel}|{OPS_VERSION}|{kind}|{identity_sha or ''}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


class ResumeStoreV2:
    """v2 断点续跑持久化：manifest.json 索引层 + per-id 条目文件。"""

    def __init__(self, project_root: str, file_path: str,
                 tests_glob: str | None, binary_kind: str | None = None,
                 now: float | None = None, identity: dict | None = None,
                 face_digest: "str | None" = None,
                 scene_hash: "str | None" = None):
        self.project_root = str(Path(project_root).resolve())
        self.file_path = file_path
        self.tests_glob = tests_glob
        self.binary_kind = binary_kind_tag(binary_kind)
        self.identity = identity
        # SEE-1756 A3：本文件选面的测试面摘要（host_wait.face_key 同源），
        # 随条目落盘供下轮差分逐位点比较；None = 选面未知（条目不带摘要，
        # 下轮保守重跑）。
        self.face_digest = face_digest
        # SEE-1756 C3：挂载场景内容哈希——manifest 索引层随写随记，差分
        # 逐位点判 scene_changed。
        self.scene_hash = scene_hash
        self.identity_sha = (identity_sha1(identity)
                             if identity is not None else "")
        self.key = file_key(project_root, file_path, tests_glob,
                            binary_kind=self.binary_kind,
                            identity_sha=self.identity_sha)
        self._now = time.time() if now is None else now
        self._warned_write = False
        self._warned_manifest = False
        self._warned_stale_key = False
        # SEE-1756 A6：本轮经本实例写入的条目 id——中止路径据此撤除，
        # 保证「中止 run 零位点判定落库」，历史条目不受影响。
        self._written_ids: set[str] = set()

    # -- 路径面 ----------------------------------------------------------

    @property
    def store_dir(self) -> Path:
        return (Path(self.project_root) / ".qa-cache" / RESUME_V2_DIRNAME
                / self.key)

    @property
    def manifest_path(self) -> Path:
        return self.store_dir / "manifest.json"

    def entry_path(self, stable_id: str) -> Path:
        # stable_id 含 '/' 形态的 file 成分时压平（GDScript 标识符本无 '/',
        # 防御外部构造的 id 破坏目录结构；'\' 同压——Windows 路径分隔符
        # 的目录逃逸面，合法 id 经 project_relative 归一后不含反斜杠）。
        safe = stable_id.replace("/", "__").replace("\\", "__")
        name = f"{safe}.json"
        # SEE-1819：stable_id 含绝对 file 标签时压平后可能超过文件名单段
        # 上限（255 字节，Errno 36 "File name too long"）——超长时改用内容
        # 哈希寻址（id 本身在条目 JSON 里，文件名只做寻址）。
        if len(name.encode("utf-8")) > 240:
            digest = hashlib.sha1(safe.encode("utf-8")).hexdigest()[:24]
            name = f"id-{digest}.json"
        return self.store_dir / name

    def ensure_store_dir(self) -> None:
        self.store_dir.mkdir(parents=True, exist_ok=True)
        gitignore = self.store_dir / ".gitignore"
        if not gitignore.exists():
            # 自含 ignore：缓存目录对目标项目 git 不可见（TimingStore 同款）。
            gitignore.write_text("*\n", encoding="utf-8")

    # -- v1 超越披露 ------------------------------------------------------

    @staticmethod
    def _sha1_text(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    # -- manifest 索引层 --------------------------------------------------

    def write_manifest(self, header_hash: str, scopes: dict[str, str],
                       source_sha1: str, rel: str) -> bool:
        """单点写入 manifest 索引层（收尾方调用）；写失败告警一次（best-effort）。"""
        try:
            self.ensure_store_dir()
            doc = {
                "schema": SCHEMA_V2,
                "file_key": self.key,
                "rel": rel,
                "tests_glob": self.tests_glob,
                "ops_version": OPS_VERSION,
                "inject_scheme": (self.identity or {}).get(
                    "inject_scheme", "unknown"),
                "exec_scheme": (self.identity or {}).get(
                    "exec_scheme", "cold-shadow/1"),
                "binary_kind": self.binary_kind,
                "identity_sha": self.identity_sha,
                "source_sha1": source_sha1,
                "header_hash": header_hash,
                "scene_hash": self.scene_hash,
                "scopes": dict(scopes),
                "updated_at": self._now,
            }
            return self._atomic_write(self.manifest_path, doc)
        except OSError as e:
            self._warn_write_failure(e)
            return False

    def load_manifest(self) -> dict | None:
        """读合法 manifest；schema/key 不符或读失败 = None（诚实降级→全量跑）。

        §SPEC-1420-05：信封校验失败必须告警（拒复用 ≠ 静默吞）。
        """
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except OSError as e:
            # 读失败（缺失=正常首跑；权限/IO 异常=存疑）——缺失时查同 rel
            # 的其它键旧账本（升版/身份变更 = 键变 → manifest 根本不存在
            # 于新键目录），披露一次性全量重跑（steer-3：不静默）。
            if not self.manifest_path.exists():
                self._warn_stale_key_ledger_once()
            else:
                self._warn_manifest_once(
                    f"manifest unreadable ({self.manifest_path.name}: {e})")
            return None
        except ValueError as e:
            # O1：损坏 JSON 静默降级 = 坏条目同款纪律违反——按无历史处理
            # 但必须告警（拒复用 ≠ 静默吞；每实例一次，不重刷）。
            self._warn_manifest_once(
                f"manifest corrupted ({self.manifest_path.name}: {e})")
            return None
        if not isinstance(raw, dict):
            print(f"resume v2 store: manifest is not an object "
                  f"({self.manifest_path.name}) — treating as no history",
                  file=sys.stderr)
            return None
        if raw.get("schema") != SCHEMA_V2 or raw.get("file_key") != self.key:
            print(f"resume v2 store: manifest envelope mismatch "
                  f"(schema={raw.get('schema')!r}, file_key_match="
                  f"{raw.get('file_key') == self.key}) — treating as no "
                  f"history (full rerun)", file=sys.stderr)
            return None
        return raw

    # -- per-mutant 条目 ---------------------------------------------------

    def record_entry(self, entry: dict) -> bool:
        """单 mutant 条目原子落盘；毒条目（启动失败类 run_error）拒收。"""
        if _is_poison_entry(entry):
            return False
        try:
            self.ensure_store_dir()
            doc = {
                "schema": SCHEMA_V2,
                "file_key": self.key,
                "recorded_at": self._now,
                **entry,
            }
            ok = self._atomic_write(self.entry_path(entry["id"]), doc)
            if ok:
                self._written_ids.add(entry["id"])
            return ok
        except (OSError, KeyError) as e:
            self._warn_write_failure(e)
            return False

    def discard_written(self) -> int:
        """撤除本实例写入过的条目 id（含覆盖过旧文件的同 id——旧判定已
        被本轮改写，保留等于沿用本轮数据）。历史上未触碰的条目与 manifest
        索引层不动。返回撤除数。"""
        removed = 0
        for sid in sorted(self._written_ids):
            try:
                self.entry_path(sid).unlink()
                removed += 1
            except OSError:
                continue
        self._written_ids.clear()
        return removed

    def purge_file_entries(self) -> int:
        """撤除该文件账本目录下的**全部**位点条目（run 中止时调用——
        M11：并行分片中止只撤本分片不够，同文件其它分片本轮判定也要撤；
        方向安全：只缩小复用，不扩大）。manifest 索引层不动。返回撤除数。
        """
        removed = 0
        try:
            paths = sorted(self.store_dir.glob("*.json"))
        except OSError:
            return 0
        for p in paths:
            if p.name == "manifest.json":
                continue
            try:
                p.unlink()
                removed += 1
            except OSError:
                continue
        self._written_ids.clear()
        return removed

    def load_entries(self) -> dict[str, dict]:
        """{stable_id: entry}；损坏/毒/信封漂移条目告警一次并按无数据处理。

        §SPEC-1420-05：信封（schema/file_key）校验失败与毒条目拒用的同批
        汇总告警一次——拒复用，但绝不静默吞掉身份漂移的证据。
        """
        entries: dict[str, dict] = {}
        try:
            paths = sorted(self.store_dir.glob("*.json"))
        except OSError:
            return entries
        warned = False
        drifted = 0
        poisoned = 0
        for p in paths:
            if p.name == "manifest.json":
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                if not warned:
                    warned = True
                    print(f"resume v2 store: unreadable entry {p.name} "
                          f"— treating as no history", file=sys.stderr)
                continue
            if not isinstance(raw, dict) or raw.get("schema") != SCHEMA_V2 \
                    or raw.get("file_key") != self.key:
                drifted += 1
                continue
            if _is_poison_entry(raw):
                poisoned += 1
                continue
            sid = raw.get("id")
            if not isinstance(sid, str) or not sid:
                drifted += 1
                continue
            entries[sid] = raw
        if drifted or poisoned:
            print(f"resume v2 store: {drifted} envelope-drift and "
                  f"{poisoned} poison entries rejected — treating as "
                  f"no history", file=sys.stderr)
        return entries

    # -- 内部 ---------------------------------------------------------------

    def _atomic_write(self, path: Path, doc: dict) -> bool:
        try:
            tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
            os.replace(tmp, path)
            return True
        except OSError as e:
            self._warn_write_failure(e)
            return False

    def _warn_write_failure(self, err: OSError) -> None:
        if not self._warned_write:
            self._warned_write = True
            print(f"resume v2 store write failed ({self.store_dir}): {err} "
                  f"— continuing without resumable history", file=sys.stderr)

    def _warn_manifest_once(self, detail: str) -> None:
        """O1：每实例告警一次——与坏条目 load 告警同口径。"""
        if not self._warned_manifest:
            self._warned_manifest = True
            print(f"resume v2 store: {detail} — treating as no history "
                  f"(full rerun)", file=sys.stderr)

    def _rel_of_file(self) -> str:
        return project_relative(self.project_root, self.file_path)

    def _warn_stale_key_ledger_once(self) -> None:
        """steer-3：本键 manifest 不存在时，查同 rel 的其它键旧账本——
        升版/身份变更 = 键变 = 静默整面重跑；stderr 点名一次（不静默）。"""
        if self._warned_stale_key:
            return
        self._warned_stale_key = True
        try:
            root = (Path(self.project_root) / ".qa-cache"
                    / RESUME_V2_DIRNAME)
            if not root.is_dir():
                return
            for other in sorted(root.glob("*/manifest.json")):
                if other.parent == self.store_dir:
                    continue
                try:
                    doc = json.loads(
                        other.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(doc, dict) and \
                        doc.get("rel") == self._rel_of_file():
                    print(f"resume v2 store: ledger for "
                          f"{self._rel_of_file()} exists "
                          f"under a previous key ({other.parent.name}) — "
                          f"identity or key changed, this run reruns the "
                          f"whole file (one-time invalidation)",
                          file=sys.stderr)
                    return
        except OSError:
            return


def _is_poison_entry(entry: dict) -> bool:
    """启动失败类 run_error 对 mutant 零信息量——落盘侧拒收、载入侧拒用。"""
    return (entry.get("verdict") == "run_error" and any(
        m in entry.get("reason", "") for m in _LAUNCH_FAILURE_MARKERS))
