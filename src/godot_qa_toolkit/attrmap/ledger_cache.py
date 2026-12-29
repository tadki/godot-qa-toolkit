"""SEE-1807 B06d-2：跨调用文件摘要缓存与选测只读上下文（显式持有，无模块级全局缓存）。

- ``ShaCache``：经既有公开 ``sha_cache=`` 参数传入的缓存对象（duck-type dict）。
  按 ``mtime_ns`` 与大小判有效：文件未变时复用摘要；大小或 ``mtime_ns`` 变化
  （含同一秒内仅纳秒不同）即失效并重算。已知边界：大小与 ``mtime_ns`` 均不变的
  内容变化不在检测范围（契约文档如实写）。无缓存时同批内 ``sha_cache={}`` 的
  一次求值单次查盘语义不变（S1）。登记摘要前后各取一次状态，不一致不登记
  （K5 加固：堵住「读内容后取状态前被改写」的窗口）。
- ``build_select_context``/``select_context_valid``：选测只读上下文——装载一次
  静态索引、记录集、生产全集、声明依赖与环境子键，由调用方显式持有并传入
  ``select_tests_for_changes(context=...)``。失效判定覆盖**静态索引读取的全部
  来源**（K1）：全部 ``.gd``/``.tscn``/``.tres``（含测试脚本与场景资源）、
  ``project.godot``、GUT 可执行判定配置（``.gutconfig.json``）、
  ``decl_deps.json``——新增/删除经目录 ``mtime_ns`` 表发现，修改经逐文件
  ``mtime_ns``/大小表发现。失效后**自动重建**（契约：不具名拒绝）。上下文
  不做成模块级全局缓存；内部摘要缓存为 ``ShaCache``（不可能返回过期摘要）。
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from godot_qa_toolkit import digest

__all__ = ["MISSING", "ShaCache", "build_select_context", "select_context_valid",
           "ensure_select_context"]

MISSING = "missing"

# 静态索引来源的扫描排除项（易变缓存/版本库目录；heads 与 decl_deps 另有
# 专门的失效通道，不靠本表）。
_EXCLUDED_DIRS = {".git", ".godot", ".qa-cache"}
_INDEX_SOURCE_SUFFIXES = (".gd", ".tscn", ".tres")
_INDEX_ROOT_FILES = ("project.godot", ".gutconfig.json")
_DECL_DEPS_REL = os.path.join(".qa-cache", "ledger-v1", "decl_deps.json")


class ShaCache:
    """跨调用文件摘要缓存（duck-type 满足既有 ``sha_cache: dict`` 读写协议）。

    ``rel in cache``：已存摘要且文件的 ``mtime_ns``/大小仍与登记一致（或两侧
    均为缺失）→ ``True``（复用）；否则 ``False``（调用方重算并 ``cache[rel]=sha``）。
    ``cache[rel]``：返回已存摘要（缺失文件返回 ``MISSING`` 哨兵）。
    ``cache[rel] = sha``：登记摘要并快照 ``mtime_ns``/大小——登记前后各取一次
    状态，不一致（写窗口内被改）则不登记（K5 加固）。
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
            return  # K5：读/写窗口内文件被改——不登记，调用方下次重算
        self._digests[rel] = sha
        self._stats[rel] = after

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
    return name in _EXCLUDED_DIRS or name.startswith(".gqt-run-")


def _index_source_scan(root: str) -> tuple:
    """一次 ``os.walk`` 收集静态索引来源：文件表 ``rel -> (mtime_ns, size)`` 与
    目录表 ``dir_rel -> mtime_ns``（目录表用于便宜地发现新增/删除）。"""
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
        if f.is_symlink() or not f.is_file():
            continue
        rel = str(f.relative_to(root_p))
        if rel != _DECL_DEPS_REL and _is_index_source(rel):
            try:
                st = f.stat()
            except OSError:
                continue
            files[rel] = (st.st_mtime_ns, st.st_size)


def _is_index_source(rel: str) -> bool:
    return rel in _INDEX_ROOT_FILES or rel.endswith(_INDEX_SOURCE_SUFFIXES)


def build_select_context(project_root) -> dict:
    """装载选测只读上下文：静态索引、记录集、生产全集、声明依赖、环境子键
    缓存与失效判定表（K1：来源=静态索引读取的全部文件 + 目录表）。由调用方
    显式持有；不做成模块级全局缓存。"""
    from godot_qa_toolkit import gdself, toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = str(Path(project_root).resolve())
    files, dirs = _index_source_scan(root)
    decl_p = Path(root) / _DECL_DEPS_REL
    if decl_p.is_file():
        st = decl_p.stat()
        files[_DECL_DEPS_REL] = (st.st_mtime_ns, st.st_size)
    return {
        "schema": "gqt-select-context/2",
        "root": root,
        "heads": ls.read_heads(root),
        "records": list(ls.current_records(root)),
        "deps": ls.load_decl_deps(root),
        "index": gdself.build_index(root),
        "prod_universe": list(toolchain_face.production_gd_universe(root)),
        "source_table": files,
        "dir_table": dirs,
        "heads_digest": _heads_digest(root),
        "provider_cache": {},
        "sha_cache": ShaCache(root),
    }


def select_context_valid(ctx: dict) -> bool:
    """便宜失效判定：heads 版本摘要一致、``decl_deps.json`` 未变、静态索引
    来源文件逐一未变（``mtime_ns``/大小）、目录表未变（发现新增/删除）。
    任何一条不满足即失效（调用方自动重建）。"""
    if not isinstance(ctx, dict) or ctx.get("schema") != "gqt-select-context/2":
        return False
    root = ctx["root"]
    if _heads_digest(root) != ctx.get("heads_digest"):
        return False
    if not _decl_deps_unchanged(root, (ctx.get("source_table") or {})):
        return False
    files_now, dirs_now = _index_source_scan(root)
    return _tables_unchanged(ctx, files_now, dirs_now)


def _tables_unchanged(ctx: dict, files_now: dict, dirs_now: dict) -> bool:
    return (files_now == (ctx.get("source_table") or {})
            and dirs_now == (ctx.get("dir_table") or {}))


def _decl_deps_unchanged(root: str, table: dict) -> bool:
    decl = table.get(_DECL_DEPS_REL)
    if decl is None:
        return True
    p = Path(root) / _DECL_DEPS_REL
    return p.is_file() and (p.stat().st_mtime_ns, p.st_size) == decl


def ensure_select_context(project_root, context) -> dict:
    """失效即自动重建（契约选择：不具名拒绝）；``context=None`` 时新建。"""
    if context is not None and select_context_valid(context):
        return context
    return build_select_context(project_root)


def file_digest(root: str, rel: str) -> str:
    p = Path(root) / rel
    return digest.sha256_file(p) if p.is_file() else MISSING
