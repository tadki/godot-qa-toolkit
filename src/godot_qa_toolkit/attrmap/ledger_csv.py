"""SEE-1807 B04（D17）：CSV 纯原语——解析、快照 diff、双命名与边界搜索、读表记录存取。

纯函数/短锁存储原语模块：不 import `ledger_select`（单向无环），不写对外选测集合器；
选测集合聚合唯一在 `ledger_select`。引号转义逐字符语义对齐 KOL `CsvParser.parse_line`
（双引号 `"` 包字段、`""` 转义字面 `"`、非引号内 `,` 分隔、每格 `strip_edges`）。

`csv_reads.json`（`.qa-cache/ledger-v1/csv_reads.json`）schema `gqt-ledger-csv-reads/1`，
含 `by_script`（按测试脚本 rel 记录读过的 CSV 行号/行标识/CSV sha/header）与 `tables`
（按 CSV rel 存供下次 diff 的表快照）。只供选测与 CSV 输入，绝不进探针 `lines`（守 D7）。
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from godot_qa_toolkit import gdscan
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapContractError, MapLockWaitTimeoutError

CSV_READS_SCHEMA = "gqt-ledger-csv-reads/1"
CSV_READS_NAME = "csv_reads.json"

__all__ = [
    "CSV_READS_SCHEMA",
    "code_files_matching_terms",
    "code_matches_terms",
    "column_name_variants",
    "csv_reads_path",
    "csv_snapshot_of",
    "diff_csv",
    "diff_snapshot",
    "diff_tables",
    "load_csv_reads",
    "merge_csv_reads",
    "parse_csv_text",
    "parse_line",
    "pascal_to_snake",
    "search_terms_for_diff",
    "snake_to_pascal",
    "tests_reading_csv",
]

_LOCK_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK})
_SNAKE_RE_1 = re.compile(r"(.)([A-Z][a-z]+)")
_SNAKE_RE_2 = re.compile(r"([a-z0-9])([A-Z])")
_NAME_WORD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{1,63}$")


# ───────────────── 1. 解析与快照（纯函数） ─────────────────


def _is_escaped_quote(text: str, i: int, in_quotes: bool) -> bool:
    return in_quotes and i + 1 < len(text) and text[i + 1] == '"'


def _is_comma_sep(ch: str, in_quotes: bool) -> bool:
    return ch == "," and not in_quotes


def parse_line(line: str) -> list:
    """KOL `CsvParser.parse_line` 等价单行解析（`""`→`"`，每格 strip）。"""
    out: list = []
    field: list = []
    in_quotes = False
    text = str(line)
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            if _is_escaped_quote(text, i, in_quotes):
                field.append('"')
                i += 2
                continue
            in_quotes = not in_quotes
        elif _is_comma_sep(ch, in_quotes):
            out.append("".join(field).strip())
            field = []
        else:
            field.append(ch)
        i += 1
    out.append("".join(field).strip())
    return out


def parse_csv_text(text: str) -> dict:
    """CSV 文本 → `{"headers": [...], "rows": [[...]], "row_count": N}`（空行跳过）。"""
    raw = str(text).replace("\r\n", "\n")
    lines = [ln for ln in raw.split("\n") if ln.strip()]
    rows = [parse_line(ln) for ln in lines]
    headers = rows[0] if rows else []
    data = rows[1:] if rows else []
    return {"headers": headers, "rows": data, "row_count": len(data)}


def _cell_sha(s) -> str:
    return hashlib.sha256(str(s).encode("utf-8")).hexdigest()


def _row_key(row) -> str:
    return str(row[0]) if row else ""


def csv_snapshot_of(table: dict) -> dict:
    """表 → JSON 可序列化快照（兼容计划 `header`/`row_keys`/`row_sigs`/`row_count` 键并附 `rows` 格值）。"""
    headers = _headers_of(table)
    rows = [list(r) for r in _rows_of(table)]
    row_keys = [_row_key(r) for r in rows]
    sigs = {rk: [_cell_sha(c) for c in r] for rk, r in zip(row_keys, rows)}
    payload = {"header": headers, "row_keys": row_keys, "row_count": len(rows),
               "row_sigs": sigs, "rows": rows}
    payload["sha256"] = _cell_sha(json.dumps(
        {"header": headers, "rows": rows}, sort_keys=True, ensure_ascii=False))
    return payload


# ───────────────── 2. diff 与合法数值模式判定 ─────────────────


def _headers_of(table: dict) -> list:
    d = table or {}
    return list(d.get("headers") or d.get("header") or ())


def _rows_of(table: dict) -> list:
    return list((table or {}).get("rows") or ())


def _has_dup_keys(row_keys: list) -> bool:
    return len(set(row_keys)) != len(row_keys)


def _structure_broken(table: dict) -> bool:
    h = _headers_of(table)
    if not h:
        return True
    rows = _rows_of(table)
    keys = [_row_key(r) for r in rows]
    if _has_dup_keys(keys):
        return True
    return any(len(r) != len(h) for r in rows)


def _float_text_ok(s: str) -> bool:
    return bool(s) and "_" not in s


def _is_legal_number(raw) -> bool:
    """纯原语层合法数值：非空可 float、有限、非负（负数保守全表搜，见契约）。

    排除 `_`（Python float 独有字面下划线）、空串、`nan`/`inf`/`1e999` 溢出与负数
    （负数业务域合法性各表不同，拿不准时按全表搜确保扰动不漏召回）。
    """
    s = str(raw).strip()
    if not _float_text_ok(s):
        return False
    try:
        v = float(s)
    except ValueError:
        return False
    return math.isfinite(v) and v >= 0.0


def _is_numeric_text(raw) -> bool:
    s = str(raw).strip()
    if not _float_text_ok(s):
        return False
    try:
        float(s)
        return True
    except ValueError:
        return False


def _row_name_cells(row) -> list:
    out = []
    for cell in row[1:]:
        s = str(cell).strip()
        if _NAME_WORD_RE.match(s) and not _is_numeric_text(s):
            out.append(s)
    return out


def _row_key_flags(old_rows: list, new_rows: list) -> dict:
    ok = [_row_key(r) for r in old_rows]
    nk = [_row_key(r) for r in new_rows]
    oset, nset = set(ok), set(nk)
    return {
        "old_row_keys": ok, "new_row_keys": nk,
        "row_count_changed": len(old_rows) != len(new_rows),
        "row_keys_changed": sorted(ok) != sorted(nk),
        "added_keys": sorted(nset - oset), "removed_keys": sorted(oset - nset),
    }


def _changed_row_entry(row: list, old_row: list, headers: list, idx: int):
    span = min(len(row), len(old_row), len(headers))
    cells = {headers[j]: str(row[j]) for j in range(span) if row[j] != old_row[j]}
    if not cells:
        return None
    return {"row_key": _row_key(row), "index": idx,
            "changed_cols": list(cells), "new_cells": cells}


def _changed_rows_list(old_rows: list, new_rows: list, headers: list) -> list:
    old_map = {_row_key(r): r for r in old_rows}
    out = []
    for idx, row in enumerate(new_rows):
        rk = _row_key(row)
        if rk not in old_map:
            continue
        entry = _changed_row_entry(row, old_map[rk], headers, idx)
        if entry is not None:
            out.append(entry)
    return out


def _all_changed_cells_legal(changed_rows: list) -> bool:
    for cr in changed_rows:
        for val in cr["new_cells"].values():
            if not _is_legal_number(val):
                return False
    return True


def _value_mode_ok(old_table, flags: dict, changed_rows: list) -> bool:
    checks = [
        old_table is not None,
        not flags["structure_broken"],
        not flags["header_changed"],
        not flags["row_count_changed"],
        not flags["row_keys_changed"],
        not flags["added_keys"],
        not flags["removed_keys"],
    ]
    return all(checks) and bool(changed_rows) and _all_changed_cells_legal(changed_rows)


def _both_broken(old_table, new_table) -> bool:
    if old_table is None:
        return True
    return _structure_broken(old_table) or _structure_broken(new_table)


def _name_terms_of_rows(rows: list) -> set:
    out: set = set()
    for r in rows:
        out.update(_row_name_cells(r))
    return out


def _row_by_key(rows: list, key: str) -> list:
    for r in rows:
        if _row_key(r) == key:
            return r
    return []


def _value_name_terms(new_rows: list, changed_rows: list) -> list:
    out: set = set()
    for cr in changed_rows:
        out.update(_row_name_cells(_row_by_key(new_rows, cr["row_key"])))
    return sorted(out)


def _diff_flags(old_table, new_table, old_rows: list, new_rows: list) -> dict:
    flags = _row_key_flags(old_rows, new_rows)
    return {**flags, "header_changed": _headers_of(old_table) != _headers_of(new_table),
            "structure_broken": _both_broken(old_table, new_table)}


def _diff_result(flags: dict, changed: list, value_mode: bool,
                 old_table, old_rows: list, new_rows: list,
                 old_h: list, new_h: list) -> dict:
    old_names = _name_terms_of_rows(old_rows)
    new_names = _name_terms_of_rows(new_rows)
    return {
        "mode": "value" if value_mode else "full",
        "is_legal_value_change": value_mode,
        "no_old": old_table is None, **flags, "changed_rows": changed,
        "old_headers": old_h, "new_headers": new_h,
        "value_row_names": _value_name_terms(new_rows, changed),
        "all_name_terms": sorted(old_names | new_names),
    }


def diff_tables(old_table, new_table: dict) -> dict:
    """旧表（表 dict 或快照 dict，None 表无旧快照）与新表 → D17 diff 字典。"""
    old_t = old_table if old_table is not None else {}
    old_h, new_h = _headers_of(old_t), _headers_of(new_table)
    old_rows, new_rows = _rows_of(old_t), _rows_of(new_table)
    flags = _diff_flags(old_table, new_table, old_rows, new_rows)
    changed = _changed_rows_list(old_rows, new_rows, new_h or old_h)
    value_mode = _value_mode_ok(old_table, flags, changed)
    return _diff_result(flags, changed, value_mode, old_table,
                        old_rows, new_rows, old_h, new_h)


def diff_csv(old_text: str, new_text: str) -> dict:
    """旧 CSV 文本 vs 新 CSV 文本 → `diff_tables`（单源复用）。"""
    return diff_tables(parse_csv_text(old_text), parse_csv_text(new_text))


def diff_snapshot(snapshot, new_text: str) -> dict:
    """`csv_reads` 的 `tables` 快照 vs 当前 CSV 文本 → diff（快照 None 走全表搜）。"""
    return diff_tables(snapshot, parse_csv_text(new_text))


# ───────────────── 3. 双命名、搜索词与剥注释 token 边界匹配 ─────────────────


def pascal_to_snake(name: str) -> str:
    """PascalCase → snake_case（连续大写 `URLValue`→`url_value`）。"""
    s1 = _SNAKE_RE_1.sub(r"\1_\2", str(name).strip())
    return _SNAKE_RE_2.sub(r"\1_\2", s1).lower()


def snake_to_pascal(name: str) -> str:
    """snake_case → PascalCase（`unlock_cost`→`UnlockCost`）。"""
    parts = [p for p in str(name).strip().split("_") if p]
    return "".join(p[:1].upper() + p[1:] for p in parts)


def column_name_variants(name: str) -> list:
    """列名双写法：`原名`、`pascal_to_snake`（snake 输入再补 PascalCase 属性名）。"""
    raw = str(name).strip()
    if not raw:
        return []
    out = {raw, pascal_to_snake(raw)}
    if "_" in raw:
        out.add(snake_to_pascal(raw))
    return sorted(out)


def _column_terms(cols) -> set:
    out: set = set()
    for c in cols:
        out.update(column_name_variants(c))
    return out


def _changed_col_names(diff: dict) -> set:
    return {col for cr in diff.get("changed_rows") or ()
            for col in (cr.get("changed_cols") or ())}


def _value_row_terms(diff: dict) -> set:
    return {str(cr["row_key"]) for cr in diff.get("changed_rows") or ()} | set(
        diff.get("value_row_names") or ())


def _full_row_terms(diff: dict) -> set:
    return (set(diff.get("old_row_keys") or ()) | set(diff.get("new_row_keys") or ())
            | set(diff.get("all_name_terms") or ()))


def _clean_terms(terms: set) -> list:
    return sorted(t for t in terms if str(t).strip())


def search_terms_for_diff(diff: dict) -> dict:
    """按 `mode` 生成搜索词：`value` 搜变更行名字，`full` 搜新旧全表名字与全列双写法。"""
    mode = diff.get("mode") if diff.get("mode") in ("value", "full") else "full"
    cols = _changed_col_names(diff) if mode == "value" else set(
        diff.get("old_headers") or ()) | set(diff.get("new_headers") or ())
    rterms = _value_row_terms(diff) if mode == "value" else _full_row_terms(diff)
    cterms = _column_terms(cols)
    all_terms = _clean_terms(rterms | cterms)
    return {"mode": mode, "row_keys": _clean_terms(rterms),
            "columns": _clean_terms(cterms), "terms": all_terms}


_IDENT_TERM_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _is_ident_term(t: str) -> bool:
    return bool(_IDENT_TERM_RE.match(t))


def _clean_term_list(terms) -> list:
    out: set = set()
    for t in (terms or ()):
        s = str(t).strip()
        if s:
            out.add(s)
    return sorted(out, key=lambda s: (-len(s), s))


def _compile_group(terms: list, with_dot_excl: bool):
    if not terms:
        return None
    body = "|".join(re.escape(t) for t in terms)
    ch = "A-Za-z0-9_." if with_dot_excl else "A-Za-z0-9_"
    return re.compile(rf"(?<![{ch}])(?:{body})(?![{ch}])")


def _term_patterns(terms) -> tuple:
    ids, others = [], []
    for t in _clean_term_list(terms):
        if _is_ident_term(t):
            ids.append(t)
        else:
            others.append(t)
    return (_compile_group(ids, False), _compile_group(others, True))


def _nc_matches(nc: str, pats: tuple) -> bool:
    return any(p is not None and p.search(nc) is not None for p in pats)


def code_matches_terms(code_text: str, terms) -> bool:
    """剥注释后按标识符/字符串 token 边界匹配任一搜索词（防 `1` 误配 `10`）。"""
    pats = _term_patterns(terms)
    nc, _spans = gdscan.strip_comments(str(code_text))
    return _nc_matches(nc, pats)


def _skip_code_file(rel: str) -> bool:
    return (not rel.casefold().endswith(".gd")
            or gdscan.has_dot_dir(rel) or rel.startswith("addons/gut/"))


def _file_text_matches(path: Path, pats: tuple) -> bool:
    nc, _spans = gdscan.strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    return _nc_matches(nc, pats)


def code_files_matching_terms(project_root, terms) -> list:
    """代码 `.gd` 中含任一搜索词的文件 rel 排序表（跳过点目录、`addons/gut/`、非 `.gd`）。"""
    pats = _term_patterns(terms)
    root = Path(project_root).resolve()
    out = []
    for path, rel in gdscan.iter_project_sources(root):
        if _skip_code_file(rel):
            continue
        if _file_text_matches(path, pats):
            out.append(rel)
    return sorted(out)


# ───────────────── 4. `csv_reads.json` 短锁原子存取与读表查询 ─────────────────


def csv_reads_path(project_root) -> Path:
    root = str(Path(project_root).resolve())
    return ls.ledger_dir(root) / CSV_READS_NAME


def _empty_doc() -> dict:
    return {"schema_version": CSV_READS_SCHEMA, "by_script": {}, "tables": {}}


def _schema_label(doc) -> str:
    if isinstance(doc, dict):
        return str(doc.get("schema_version"))
    return type(doc).__name__


def _validate_doc(doc) -> None:
    if not isinstance(doc, dict) or doc.get("schema_version") != CSV_READS_SCHEMA:
        raise MapContractError(f"csv_reads schema invalid: {_schema_label(doc)}")
    if not isinstance(doc.get("by_script"), dict) or not isinstance(doc.get("tables"), dict):
        raise MapContractError("csv_reads by_script/tables must be dicts")


def load_csv_reads(project_root) -> dict:
    """读 `csv_reads.json`（缺文件返回空默认；坏 JSON/schema 抛 `MapContractError`）。"""
    p = csv_reads_path(project_root)
    if not p.is_file():
        return _empty_doc()
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise MapContractError(f"csv_reads unreadable: {e}") from e
    _validate_doc(doc)
    return doc


def _release_lock(lf) -> None:
    try:
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    lf.close()


def _acquire_lock(lf, lock_path: Path, deadline: float, timeout_s: float) -> None:
    while True:
        try:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as e:
            if e.errno not in _LOCK_ERRNOS:
                raise
            if time.monotonic() >= deadline:
                raise MapLockWaitTimeoutError(
                    f"csv_reads lock wait exceeded {timeout_s}s on "
                    f"{lock_path} — another writer holds the lock",
                    cap_s=timeout_s,
                    source=f"parameter timeout_s={timeout_s}") from None
            time.sleep(0.01)


@contextmanager
def _csv_lock(lock_path: Path, timeout_s: float):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lf = open(lock_path, "a+", encoding="utf-8")
    deadline = time.monotonic() + float(timeout_s)
    try:
        _acquire_lock(lf, lock_path, deadline, timeout_s)
        yield lf
    finally:
        _release_lock(lf)


def _atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _norm_rel(s) -> str:
    return str(s).removeprefix("res://")


def _add_read_item(bucket: dict, csv_rel: str, item: dict) -> None:
    slot = bucket.setdefault(csv_rel, {"rows": set(), "row_keys": set()})
    if item.get("line") is not None:
        slot["rows"].add(int(item["line"]))
    rk = item.get("row_key")
    if rk is not None and str(rk) != "":
        slot["row_keys"].add(str(rk))


def _absorb_entry_item(agg: dict, item) -> None:
    if not isinstance(item, dict):
        return
    s_rel = _norm_rel(item.get("script") or item.get("identity", "").partition("::")[0])
    csv_rel = _norm_rel(item.get("table") or "")
    if not s_rel or not csv_rel:
        return
    _add_read_item(agg.setdefault(s_rel, {}), csv_rel, item)


def _aggregate_entries(entries) -> dict:
    agg: dict = {}
    for item in (entries or ()):
        _absorb_entry_item(agg, item)
    return agg


def _file_meta(root: str, csv_rel: str, cache: dict) -> dict:
    if csv_rel not in cache:
        p = Path(root) / csv_rel
        if p.is_file():
            raw = p.read_bytes()
            snap = csv_snapshot_of(parse_csv_text(raw.decode("utf-8")))
            cache[csv_rel] = {"sha256": hashlib.sha256(raw).hexdigest(),
                              "snapshot": snap, "header": snap["header"]}
        else:
            cache[csv_rel] = {"sha256": "", "snapshot": None, "header": []}
    return cache[csv_rel]


def _build_script_entry(root: str, csv_map: dict, meta_cache: dict) -> dict:
    out = {}
    for csv_rel, slot in csv_map.items():
        meta = _file_meta(root, csv_rel, meta_cache)
        out[csv_rel] = {"rows": sorted(slot["rows"]),
                        "row_keys": sorted(slot["row_keys"]),
                        "csv_sha256": meta["sha256"],
                        "header": list(meta["header"])}
    return out


def _merge_script_entries(by_script: dict, agg: dict, root: str,
                          meta_cache: dict, replace_scripts) -> None:
    for s in (replace_scripts or ()):
        by_script.pop(_norm_rel(s), None)
    for s_rel, csv_map in agg.items():
        by_script[s_rel] = _build_script_entry(root, csv_map, meta_cache)


def _merge_tables(doc: dict, meta_cache: dict, tables) -> None:
    for csv_rel, meta in meta_cache.items():
        if meta["snapshot"] is not None:
            t = dict(meta["snapshot"])
            t["sha256"] = meta["sha256"]
            doc["tables"][csv_rel] = t
    for csv_rel, snap in (tables or {}).items():
        doc["tables"][_norm_rel(csv_rel)] = snap


def _without_csv_keys(mapping: dict, rem: set) -> dict:
    return {k: v for k, v in (mapping or {}).items() if k not in rem}


def _remove_from_by_script(by_script: dict, rem: set) -> None:
    for s in list(by_script or {}):
        by_script[s] = _without_csv_keys(by_script[s], rem)


def _remove_csv_rels_inplace(doc: dict, remove_csv_rels) -> None:
    rem = {_norm_rel(r) for r in (remove_csv_rels or ()) if str(r).strip()}
    if not rem:
        return
    doc["tables"] = _without_csv_keys(doc.get("tables"), rem)
    _remove_from_by_script(doc.get("by_script"), rem)


def _merge_doc_inplace(doc: dict, agg: dict, root: str, meta_cache: dict,
                       replace_scripts, tables, remove_csv_rels=None) -> dict:
    _merge_script_entries(doc["by_script"], agg, root, meta_cache, replace_scripts)
    _merge_tables(doc, meta_cache, tables)
    _remove_csv_rels_inplace(doc, remove_csv_rels)
    doc["schema_version"] = CSV_READS_SCHEMA
    return doc


def merge_csv_reads(project_root, entries, sha_cache=None, *,
                    tables=None, replace_scripts=None, timeout_s=30.0,
                    remove_csv_rels=None) -> dict:
    """短锁 + 原子写合并读表记录到 `csv_reads.json`。

    - 本批 `entries`（JSONL 形 `{identity, script, test, table, line, row_key}`）按脚本
      聚合后替换该 script 的 `by_script` 项（同一 CSV 行号/行标识集合去重排序）；
      其它未点名 script 项保留。
    - `replace_scripts` 列出的脚本若本批无记录 → 从 `by_script` 移除该键。
    - `remove_csv_rels` 列出的 CSV（剥 `res://`）从所有 `by_script[s]` 子表与 `tables`
      快照中摘除（CSV 删除清理）；缺省 None 不动。
    - `tables`：缺省按本批涉及的 CSV 从当前盘读快照更新（供下次 diff）；显式传入
      `tables={csv_rel: snapshot}` 时在自动更新后再覆盖（便于预置指定旧快照）。
    返回落盘后的完整字典；锁超时抛 `MapLockWaitTimeoutError`，非竞争 IO 错误原样上抛。
    """
    root = str(Path(project_root).resolve())
    agg = _aggregate_entries(entries)
    meta_cache: dict = {}
    touched_csvs = sorted({csv_rel for csv_map in agg.values() for csv_rel in csv_map})
    for csv_rel in touched_csvs:
        _file_meta(root, csv_rel, meta_cache)
    lock_path = csv_reads_path(root).with_name(CSV_READS_NAME + ".lock")
    with _csv_lock(lock_path, timeout_s):
        doc = load_csv_reads(root)
        merged = _merge_doc_inplace(doc, agg, root, meta_cache,
                                    replace_scripts, tables, remove_csv_rels)
        _atomic_write_json(csv_reads_path(root), merged)
        return merged


def _row_keys_match(entry: dict, row_keys) -> bool:
    want = {str(k) for k in row_keys}
    have = {str(k) for k in (entry.get("row_keys") or ())}
    return bool(want & have)


def _maybe_row_keys_match(entry: dict, row_keys) -> bool:
    return True if row_keys is None else _row_keys_match(entry, row_keys)


def _resolve_csv_reads_doc(project_root, csv_reads) -> dict:
    return load_csv_reads(project_root) if csv_reads is None else csv_reads


def _readers_from_doc(doc: dict, csv_rel, row_keys) -> set:
    by_script = doc.get("by_script") or {}
    target = _norm_rel(csv_rel)
    out: set = set()
    for s_rel, tables in by_script.items():
        entry = (tables or {}).get(target)
        if entry is None:
            continue
        if _maybe_row_keys_match(entry, row_keys):
            out.add(_as_res_script(s_rel))
    return out


def tests_reading_csv(project_root, csv_rel, row_keys=None, *, csv_reads=None) -> set:
    """返回读过 `csv_rel` 的测试脚本 `res://` 路径集合；`row_keys` 非 None 时按行标识交集过滤。

    `csv_reads` 缺省（None）读磁盘 `csv_reads.json`（向后兼容）；显式传入内存文档时
    在该文档上过滤、不读盘，供 `ledger_select` 与快照 diff 共用同一 `csv_reads` 视图。
    """
    doc = _resolve_csv_reads_doc(project_root, csv_reads)
    return _readers_from_doc(doc, csv_rel, row_keys)


def _as_res_script(s) -> str:
    text = str(s)
    return text if text.startswith("res://") else "res://" + text
