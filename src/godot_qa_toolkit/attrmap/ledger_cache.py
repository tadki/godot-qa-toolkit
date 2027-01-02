"""SEE-1807 B06d-2：跨调用文件摘要缓存与选测只读上下文（显式持有，无模块级全局缓存）。

- ``ShaCache``：经既有公开 ``sha_cache=`` 参数传入的缓存对象（duck-type dict）。
  按 ``mtime_ns`` 与大小判有效：文件未变时复用摘要；大小或 ``mtime_ns`` 变化
  （含同一秒内仅纳秒不同）即失效并重算。已知边界：大小与 ``mtime_ns`` 均不变的
  内容变化不在检测范围（契约文档如实写）；只接受文件路径（str）键，不接受
  ``ledger_key.production_content_rels`` 的元组伪键（误传写路径时
  ``__setitem__`` 直接 TypeError，fail-loud 不静默）。无缓存时同批内
  ``sha_cache={}`` 的一次求值单次查盘语义不变（S1）。读摘要收进 ``digest()``：
  读前、读后各取一次状态，不一致不登记——「读内容后被改写仍把旧摘要记在新
  状态上」的窗口关闭（K5/L2）；直写 ``cache[rel]=sha`` 保留前后双取的
  best-effort 路径。
- ``build_select_context``/``select_context_valid``：选测只读上下文——装载一次
  静态索引、记录集、生产全集、声明依赖与环境子键，由调用方显式持有并传入
  ``select_tests_for_changes(context=...)``。失效判定覆盖**静态索引读取的全部
  来源**（K1）：全部 ``.gd``/``.tscn``/``.tres``（含测试脚本与场景资源；扫描
  口径与 ``gdscan.iter_project_sources``/``gdself`` 索引一致——后缀 casefold、
  点开头目录不扫、文件符号链接照读）、``project.godot``、GUT 可执行判定配置
  （``.gutconfig.json``）、范围规则 ``.gqt-scope.json``（N3：新增/删除/内容
  变化都失效）——新增与删除经逐文件表发现，目录 ``mtime_ns`` 表只是额外的
  保守信号；``decl_deps.json`` 单独成通道（N1/N2）：独立记「是否存在、
  ``mtime_ns``、大小」，**不混进与扫描结果比较的那张表**，从无到有、从有到无、
  内容变化都判失效。heads 与记录读取窗口前后各取一次摘要，窗口内被写即重读
  （L5）。失效后**自动重建**（契约：不具名拒绝）。上下文不做成模块级全局缓存。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from godot_qa_toolkit import digest

__all__ = ["MISSING", "ShaCache", "build_select_context", "select_context_valid",
           "ensure_select_context"]

MISSING = "missing"

# 静态索引来源：点开头目录整段不扫（与 gdself 索引的 has_dot_dir 口径一致，
# .git/.godot/.qa-cache/.gqt-run-* 等全部覆盖；heads 与 decl_deps 另有专门的
# 失效通道，不靠本表）。
_INDEX_SOURCE_SUFFIXES = (".gd", ".tscn", ".tres")
_INDEX_ROOT_FILES = ("project.godot", ".gutconfig.json", ".gqt-scope.json")
_DECL_DEPS_REL = os.path.join(".qa-cache", "ledger-v1", "decl_deps.json")


class ShaCache:
    """跨调用文件摘要缓存（duck-type 满足既有 ``sha_cache: dict`` 读写协议）。

    ``rel in cache``：已存摘要且文件的 ``mtime_ns``/大小仍与登记一致（或两侧
    均为缺失）→ ``True``（复用）；否则 ``False``（调用方重算并 ``cache[rel]=sha``）。
    ``cache[rel]``：返回已存摘要（缺失文件返回 ``MISSING`` 哨兵）。
    ``cache[rel] = sha``：登记摘要并快照 ``mtime_ns``/大小——登记前后各取一次
    状态，不一致（写窗口内被改）则不登记（直写 best-effort）。
    ``digest(rel)``：读文件并登记摘要（读收进缓存）——读前、读后各取一次状态，
    不一致不登记；这是 K5/L2 的强保证：旧摘要不会被钉在新状态上被后续复用。
    只接受文件路径（str）键。
    """

    def __init__(self, project_root: str):
        self._root = str(Path(project_root).resolve())
        self._digests: dict = {}
        self._stats: dict = {}

    def _current_stat(self, rel: str):
        p = Path(self._root) / rel
        if not p.is_file():
            return None
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)

    def __contains__(self, rel: str) -> bool:
        if rel not in self._digests:
            return False
        return self._stats.get(rel) == self._current_stat(rel)

    def __getitem__(self, rel: str) -> str:
        return self._digests[rel]

    def __setitem__(self, rel: str, sha: str) -> None:
        before = self._current_stat(rel)
        after = self._current_stat(rel)
        if before != after:
            return  # 直写 best-effort：前后不一致不登记（强保证见 digest()）
        self._digests[rel] = sha
        self._stats[rel] = after

    def digest(self, rel: str) -> str:
        """读文件并登记摘要（K5/L2：读收进缓存）：读前、读后各取一次状态，
        窗口内被改写即不登记——旧摘要不会被钉在新状态上，下一次读取重算。
        返回本次读到的摘要（缺失文件返回 ``MISSING`` 哨兵）。"""
        before = self._current_stat(rel)
        p = Path(self._root) / rel
        val = digest.sha256_file(p) if p.is_file() else MISSING
        after = self._current_stat(rel)
        if before == after:
            self._digests[rel] = val
            self._stats[rel] = after
        return val

    def get(self, rel: str, default=None):
        if rel in self:
            return self._digests[rel]
        return default


def _heads_digest(root: str) -> str:
    p = Path(root) / ".qa-cache" / "ledger-v1" / "heads.json"
    if not p.is_file():
        return "absent"
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _is_excluded_dir(name: str) -> bool:
    return name.startswith(".")


def _index_source_scan(root: str) -> tuple:
    """一次 ``os.walk`` 收集静态索引来源：文件表 ``rel -> (mtime_ns, size)`` 与
    目录表 ``dir_rel -> mtime_ns``（新增/删除由逐文件表发现；目录表只是额外的
    保守信号）。"""
    root_p = Path(root)
    files: dict = {}
    dirs: dict = {}
    for dirpath, dirnames, filenames in os.walk(root_p):
        dirnames[:] = sorted(d for d in dirnames if not _is_excluded_dir(d))
        cur = Path(dirpath)
        _absorb_dir(dirs, root_p, cur)
        _absorb_files(files, root_p, cur, sorted(filenames))
    return files, dirs


def _absorb_dir(dirs: dict, root_p: Path, cur: Path) -> None:
    dir_rel = str(cur.relative_to(root_p))
    if not dir_rel:
        return
    try:
        dirs[dir_rel] = cur.stat().st_mtime_ns
    except OSError:
        pass


def _absorb_files(files: dict, root_p: Path, cur: Path, names: list) -> None:
    for name in names:
        f = cur / name
        # 文件符号链接照读照跟踪（is_file 跟随链接；断链 is_file 为假跳过）
        # ——与 gdself 索引经 gdscan.iter_project_sources 的读入口同口径。
        if not f.is_file():
            continue
        rel = str(f.relative_to(root_p))
        if _is_index_source(rel):
            try:
                st = f.stat()
            except OSError:
                continue
            files[rel] = (st.st_mtime_ns, st.st_size)


def _is_index_source(rel: str) -> bool:
    if rel in _INDEX_ROOT_FILES:
        return True
    return rel.casefold().endswith(_INDEX_SOURCE_SUFFIXES)


def build_select_context(project_root) -> dict:
    """装载选测只读上下文：静态索引、记录集、生产全集、声明依赖、环境子键
    缓存与失效判定表（K1：来源=静态索引读取的全部文件 + 目录表；N1/N2：
    ``decl_deps.json`` 单独成通道，不混进与扫描结果比较的那张表）。由调用方
    显式持有；不做成模块级全局缓存。heads 与记录读取窗口前后各取一次摘要，
    窗口内被写即重读（L5），避免旧记录配上新摘要后一直判有效。"""
    from godot_qa_toolkit import gdself, toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = str(Path(project_root).resolve())
    files, dirs = _index_source_scan(root)
    heads_digest = _heads_digest(root)
    heads = ls.read_heads(root)
    records = list(ls.current_records(root))
    if _heads_digest(root) != heads_digest:
        heads_digest = _heads_digest(root)
        heads = ls.read_heads(root)
        records = list(ls.current_records(root))
    return {
        "schema": "gqt-select-context/2",
        "root": root,
        "heads": heads,
        "records": records,
        "deps": ls.load_decl_deps(root),
        "index": gdself.build_index(root),
        "prod_universe": list(toolchain_face.production_gd_universe(root)),
        "source_table": files,
        "dir_table": dirs,
        "decl_stat": _decl_stat(root),
        "heads_digest": heads_digest,
        "provider_cache": {},
        "sha_cache": ShaCache(root),
    }


def select_context_valid(ctx: dict) -> bool:
    """便宜失效判定（N1/N2/N3）：heads 版本摘要一致、``decl_deps.json`` 独立
    状态一致（存在性与 ``mtime_ns``/大小——从无到有、从有到无、内容变化都算）、
    静态索引来源文件逐一未变（``mtime_ns``/大小）、目录表未变。任何一条不满足
    即失效（调用方自动重建）。判定本身是一次全树 ``os.walk``（不重算任何哈希），
    成本随树大小线性、远低于重建。"""
    if not isinstance(ctx, dict) or ctx.get("schema") != "gqt-select-context/2":
        return False
    root = ctx["root"]
    if _heads_digest(root) != ctx.get("heads_digest"):
        return False
    if _decl_stat(root) != ctx.get("decl_stat"):
        return False
    files_now, dirs_now = _index_source_scan(root)
    return _tables_unchanged(ctx, files_now, dirs_now)


def _tables_unchanged(ctx: dict, files_now: dict, dirs_now: dict) -> bool:
    return (files_now == (ctx.get("source_table") or {})
            and dirs_now == (ctx.get("dir_table") or {}))


def _decl_stat(root: str):
    """``decl_deps.json`` 的独立状态（N1/N2）：存在记 ``(mtime_ns, size)``，
    不存在记 ``None``——存在性本身进失效判定。"""
    p = Path(root) / _DECL_DEPS_REL
    if not p.is_file():
        return None
    st = p.stat()
    return (st.st_mtime_ns, st.st_size)


def ensure_select_context(project_root, context) -> dict:
    """失效即自动重建（契约选择：不具名拒绝）；``context=None`` 时新建。"""
    if context is not None and select_context_valid(context):
        return context
    return build_select_context(project_root)


def file_digest(root: str, rel: str) -> str:
    p = Path(root) / rel
    return digest.sha256_file(p) if p.is_file() else MISSING
