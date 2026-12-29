"""SEE-1807 B06d-2：跨调用文件摘要缓存与选测只读上下文（显式持有，无模块级全局缓存）。

- ``ShaCache``：经既有公开 ``sha_cache=`` 参数传入的缓存对象（duck-type dict）。
  按 ``mtime_ns`` 与大小判有效：文件未变时复用摘要；大小或 ``mtime_ns`` 变化
  （含同一秒内仅纳秒不同）即失效并重算。已知边界：大小与 ``mtime_ns`` 均不变的
  内容变化不在检测范围（契约文档如实写）。无缓存时同批内 ``sha_cache={}`` 的
  一次求值单次查盘语义不变（S1）。
- ``build_select_context``/``select_context_valid``：选测只读上下文——装载一次
  静态索引、记录集、生产全集、声明依赖与环境子键，由调用方显式持有并传入
  ``select_tests_for_changes(context=...)``。失效判定便宜：只比对账本 heads
  版本摘要与被索引源文件（生产全集）的 ``mtime_ns``/大小。失效后**自动重建**
  （契约：不具名拒绝）。上下文不做成模块级全局缓存。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from godot_qa_toolkit import digest

__all__ = ["MISSING", "ShaCache", "build_select_context", "select_context_valid",
           "ensure_select_context", "file_digest"]

MISSING = "missing"


class ShaCache:
    """跨调用文件摘要缓存（duck-type 满足既有 ``sha_cache: dict`` 读写协议）。

    ``rel in cache``：已存摘要且文件的 ``mtime_ns``/大小仍与登记一致（或两侧
    均为缺失）→ ``True``（复用）；否则 ``False``（调用方重算并 ``cache[rel]=sha``）。
    ``cache[rel]``：返回已存摘要（缺失文件返回 ``MISSING`` 哨兵）。
    ``cache[rel] = sha``：登记摘要并快照当前 ``mtime_ns``/大小。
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
        self._digests[rel] = sha
        self._stats[rel] = self._current_stat(rel)

    def get(self, rel: str, default=None):
        if rel in self:
            return self._digests[rel]
        return default


def _heads_digest(root: str) -> str:
    p = Path(root) / ".qa-cache" / "ledger-v1" / "heads.json"
    if not p.is_file():
        return "absent"
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _source_stat_table(root: str, prod_rels: list) -> dict:
    table: dict = {}
    for rel in prod_rels:
        p = Path(root) / rel
        if p.is_file():
            st = p.stat()
            table[rel] = (st.st_mtime_ns, st.st_size)
    return table


def build_select_context(project_root) -> dict:
    """装载选测只读上下文：静态索引、记录集、生产全集、声明依赖、环境子键
    缓存与失效判定表。由调用方显式持有；不做成模块级全局缓存。"""
    from godot_qa_toolkit import gdself, toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = str(Path(project_root).resolve())
    return {
        "schema": "gqt-select-context/1",
        "root": root,
        "heads": ls.read_heads(root),
        "records": list(ls.current_records(root)),
        "deps": ls.load_decl_deps(root),
        "index": gdself.build_index(root),
        "prod_universe": list(toolchain_face.production_gd_universe(root)),
        "source_table": _source_stat_table(
            root, list(toolchain_face.production_gd_universe(root))),
        "heads_digest": _heads_digest(root),
        "provider_cache": {},
        "sha_cache": {},
    }


def select_context_valid(ctx: dict) -> bool:
    """便宜失效判定：heads 版本摘要一致且被索引源文件（生产全集）的
    ``mtime_ns``/大小逐一未变。任何一条不满足即失效（调用方自动重建）。"""
    if not isinstance(ctx, dict) or ctx.get("schema") != "gqt-select-context/1":
        return False
    if _heads_digest(ctx["root"]) != ctx.get("heads_digest"):
        return False
    return _source_table_unchanged(ctx["root"], ctx.get("source_table") or {})


def _source_table_unchanged(root: str, table: dict) -> bool:
    for rel, (mt, sz) in table.items():
        p = Path(root) / rel
        if not p.is_file():
            return False
        st = p.stat()
        if st.st_mtime_ns != mt or st.st_size != sz:
            return False
    return True


def ensure_select_context(project_root, context) -> dict:
    """失效即自动重建（契约选择：不具名拒绝）；``context=None`` 时新建。"""
    if context is not None and select_context_valid(context):
        return context
    return build_select_context(project_root)


def file_digest(root: str, rel: str) -> str:
    p = Path(root) / rel
    return digest.sha256_file(p) if p.is_file() else MISSING
