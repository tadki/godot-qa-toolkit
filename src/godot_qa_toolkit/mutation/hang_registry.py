"""§SPEC-023(c)：卡住登记表——冷热两条通道共用的唯一模块。

设计（Owner 2026-12-12 裁决）：冷、热两条路径自己**不留计数**，只调用本
模块；表落在项目 `.qa-cache/hang-registry.json`，带文件锁，热的进程、冷
的进程、并行分片读写同一张，**跨次运行保留**。一行一次卡住，记：位点、
这是它的第几次、时间与运行号、通道（热/冷）与选法（脚本清单/目录）、
当时跑到的测试脚本或用例（没报就写 None）、当时的等待上限与来源、实际
等待时长、结局（瞬时/确认/悬着）。

判击杀规则也在本模块：**同一位点两次未被判成瞬时的卡住即确认**——不限
通道组合、不限是否同一轮（跨次运行保留，故跨轮也累计）；测试选法
（face 键）或被测代码（scope hash / 目标）变了，对应旧记录不参与计数
（作废语义）。落盘缺失或损坏按空表处理（不崩、不猜）。
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_REGISTRY_NAME = "hang-registry.json"
_LOCK_NAME = "hang-registry.lock"
_STORE_ROOT: "Path | None" = None
_RUN_ID = ""
_RUN_START = 0.0
_STORE_WARNED = False
# 纯内存兜底（单元测试 / 未绑定项目根时）：结构同落盘表。
_MEMORY: "list[dict]" = []


def configure(project_root: "str | Path | None",
              run_id: "str | None" = None) -> None:
    """绑定本次运行的存储根与运行号（两个入口在建 run 时调用）。"""
    global _STORE_ROOT, _RUN_ID, _RUN_START
    _STORE_ROOT = Path(project_root).resolve() if project_root else None
    _RUN_ID = run_id or uuid.uuid4().hex
    _RUN_START = time.time() - 0.001


def rows_this_run() -> "list[dict]":
    """本轮登记表（报告面）：本运行号的行，或（分片子进程未配运行号时）
    运行开始时间之后写入的行。"""
    with _locked():
        rows = _load()
    out = []
    for r in rows:
        if _RUN_ID and r.get("run") == _RUN_ID:
            out.append(dict(r))
        elif not r.get("run") and float(r.get("at") or 0) >= _RUN_START:
            out.append(dict(r))
    return out


def reset_local() -> None:
    """清空进程内存兜底表并解除存储根绑定（单元测试隔离用；落盘表不动
    ——跨次运行保留）。"""
    global _STORE_ROOT, _RUN_ID, _RUN_START
    _MEMORY.clear()
    _STORE_ROOT = None
    _RUN_ID = ""
    _RUN_START = 0.0


def run_id() -> str:
    return _RUN_ID


def _table_path() -> "Path | None":
    if _STORE_ROOT is None:
        return None
    return _STORE_ROOT / ".qa-cache" / _REGISTRY_NAME


@contextmanager
def _locked():
    """落盘表的排他锁（POSIX flock；不可用时退化进程内串行，不崩）。"""
    path = _table_path()
    if path is None:
        yield
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.parent / _LOCK_NAME
        fh = open(lock_path, "a+")
    except OSError:
        yield  # 项目根不可写：表退化为进程内（调用方各自处理）
        return
    try:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        yield
    finally:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        fh.close()


def _load() -> "list[dict]":
    path = _table_path()
    if path is None:
        return _MEMORY
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        # 项目根不可写/不可读：退化为进程内表（本轮判定照常）。
        return list(_MEMORY)
    except ValueError:
        return []  # 损坏 → 空表（不崩、不猜）
    rows = doc.get("rows") if isinstance(doc, dict) else doc
    return [r for r in rows if isinstance(r, dict)] if rows else []


def _store(rows: "list[dict]") -> None:
    path = _table_path()
    if path is None:
        _MEMORY[:] = rows
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
        tmp.write_text(json.dumps({"rows": rows}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        # 落盘失败（只读项目根 / 磁盘不可写）→ 表留在进程内（本轮判定照常，
        # 跨进程共享失效）；具名披露一次，不静默。
        _MEMORY[:] = rows
        global _STORE_WARNED
        if not _STORE_WARNED:
            _STORE_WARNED = True
            print(f"mutation: hang registry persist failed ({e}) — "
                  "table stays in-process (cross-process sharing off)",
                  file=sys.stderr)


def record(m, *, channel: str, selection: str, face: str,
           scope_hash: "str | None", target: str, run: "str | None" = None,
           wait_cap_ms: "int | None" = None,
           wait_source: "str | None" = None,
           waited_ms: "int | None" = None,
           progress: "str | None" = None) -> str:
    """记一次卡住（结局 pending）→ 返回行 id。

    channel ∈ {"worker_hot", "cold"}；selection ∈ {"scripts", "dir"}；
    progress = 宿主报的进度（脚本/用例）；没报写 None。"""
    sid = getattr(m, "stable_id", "") or ""
    rid = uuid.uuid4().hex
    with _locked():
        rows = _load()
        ordinal = 1 + sum(1 for r in rows
                          if r.get("site") == sid
                          and r.get("face") == face
                          and r.get("scope_hash") == scope_hash
                          and r.get("target") == target
                          and not _invalidated(r))
        rows.append({
            "row_id": rid, "site": sid, "ordinal": ordinal,
            "at": round(time.time(), 3), "run": run or _RUN_ID,
            "channel": channel, "selection": selection,
            "face": face, "scope_hash": scope_hash, "target": target,
            "progress": progress, "wait_cap_ms": wait_cap_ms,
            "wait_source": wait_source, "waited_ms": waited_ms,
            "outcome": "pending",
        })
        _store(rows)
    return rid


def resolve_transient(row_id: str) -> None:
    """后续重跑正常 → 该次卡住记为瞬时（不参与击杀计数）。"""
    with _locked():
        rows = _load()
        for r in rows:
            if r.get("row_id") == row_id:
                r["outcome"] = "transient"
        _store(rows)


def _invalidated(row: dict) -> bool:
    """作废语义：行绑定的选法/代码域被显式标记作废时不再参与计数。"""
    return bool(row.get("invalidated"))


def non_transient_count(m_or_site, *, face: str,
                        scope_hash: "str | None", target: str) -> int:
    """同一位点、同一选法/代码域下「未被判成瞬时」的卡住次数。

    结局 pending（悬着）与 confirmed 都算——「未被判成瞬时」按文本执行。"""
    sid = (m_or_site if isinstance(m_or_site, str)
           else getattr(m_or_site, "stable_id", "") or "")
    with _locked():
        rows = _load()
    return sum(1 for r in rows
               if r.get("site") == sid and r.get("face") == face
               and r.get("scope_hash") == scope_hash
               and r.get("target") == target
               and not _invalidated(r)
               and r.get("outcome") != "transient")


def is_confirmed(m_or_site, *, face: str, scope_hash: "str | None",
                 target: str) -> bool:
    """§SPEC-023(c) 的判击杀规则：两次未被判成瞬时的卡住即确认。"""
    return non_transient_count(m_or_site, face=face,
                               scope_hash=scope_hash,
                               target=target) >= 2


def confirm(site: str, *, face: str, scope_hash: "str | None",
            target: str) -> None:
    """把该位点本域的非瞬时行标为 confirmed（报告结局用）。"""
    with _locked():
        rows = _load()
        for r in rows:
            if r.get("site") == site and r.get("face") == face \
                    and r.get("scope_hash") == scope_hash \
                    and r.get("target") == target \
                    and r.get("outcome") != "transient":
                r["outcome"] = "confirmed"
        _store(rows)


def rows() -> "list[dict]":
    """整表（测试与诊断用；不区分运行号）。"""
    with _locked():
        return [dict(r) for r in _load()]


def rows_for_run(run: "str | None" = None) -> "list[dict]":
    """本轮登记表（报告面）：只取本运行号的行。"""
    rid = run or _RUN_ID
    with _locked():
        rows = _load()
    return [dict(r) for r in rows if r.get("run") == rid]
