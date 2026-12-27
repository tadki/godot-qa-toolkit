"""SEE-1806 批 5：建图范围差集（T 类的纯逻辑）。

- 归一化生产范围规则与目标差集（``added``/``removed``/``recheck``）；
- 移出清理 ``apply_removals``：从各记录的 ``lines``/``input_files``/
  ``functions`` 摘除该文件、按保留摘要重算 key 写回指针；从 heads 的
  ``target_files``/``instrumentable_lines``/``meta.file_sha256``/
  ``meta.production_content_sha256`` 摘除；不删测试脚本自己的记录；
  Gherkin 臂停用时该臂记录照常摘除（臂无关簿记，重开后重算）；
- 新事实合并 ``merge_additions``：只对 E0 之外的新鲜记录，并入本次
  实测到的目标文件行/函数事实；只有并入了行事实的记录才新增
  ``input_files`` 键（其它摘要与 ``env_subkey`` 不动），重算 key 写指针。

依赖：ledger_store / ledger_key / toolchain_face / digest
（不入 map_contract / map_status / ledger_projection）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from . import ledger_store as ls
from .ledger_key import norm_rel, strip_rel_keep, compute_record_key


def _norm_rel_list(items) -> list:
    return sorted({norm_rel(x) for x in (items or ())})


def production_universe(root: str) -> list:
    """当前范围规则下的生产 ``.gd`` 宇宙（盘上 rel，sorted）。"""
    return _norm_rel_list(toolchain_face.production_gd_universe(root))


def _head_target_files(heads: dict) -> list:
    raw = (heads or {}).get("target_files")
    return _norm_rel_list(raw or ())


def _meta_shas(meta: dict, key: str) -> dict:
    raw = (meta or {}).get(key)
    if not isinstance(raw, dict):
        return {}
    return {norm_rel(k): str(v) for k, v in raw.items()}


def _expired_files(state: dict) -> set:
    return {norm_rel(m.get("file"))
            for m in state.get("mismatches") or ()
            if m.get("file") is not None}


def _file_drifted(root: str, rel: str, old, sha_cache: dict) -> bool:
    if old is None:
        return True
    p = Path(root) / rel
    if not p.is_file():
        return False
    from .ledger_key import collect_input_digests

    cur = collect_input_digests(root, [rel], sha_cache=sha_cache)[rel]
    return str(old) != cur


def _recheck_candidates(root: str, meta: dict, state: dict,
                        registered: list, universe: set,
                        sha_cache: dict) -> list:
    """已登记、仍在宇宙、内容与登记摘要不同且没有记录因它失配的文件。"""
    file_sha = _meta_shas(meta, "file_sha256")
    content = _meta_shas(meta, "production_content_sha256")
    expired_files = _expired_files(state)
    out: list = []
    for rel in sorted(set(registered) & universe):
        if rel in expired_files:
            continue
        old = file_sha.get(rel)
        if old is None:
            old = content.get(rel)
        if _file_drifted(root, rel, old, sha_cache):
            out.append(rel)
    return sorted(out)


def compute_targets(root: str, heads: dict, state: dict, *,
                    sha_cache: "dict | None" = None) -> dict:
    """T 类差集：added / removed / recheck（全部盘上 rel，sorted）。"""
    cache = {} if sha_cache is None else sha_cache
    universe = set(production_universe(root))
    registered = _head_target_files(heads)
    reg = set(registered)
    added = sorted(universe - reg)
    removed = sorted(rel for rel in (reg - universe)
                     if (Path(root) / rel).is_file())
    recheck = _recheck_candidates(
        root, (heads or {}).get("meta") or {}, state, registered, universe,
        cache)
    return {"added": added, "removed": removed, "recheck": recheck}


def target_items(targets: dict) -> list:
    """T 项 → mismatches 具名条目（kind=target_diff，文件可定位）。"""
    return [
        {"kind": "target_diff", "identity": f"target:{rel}",
         "file": rel, "reason": f"target_{kind}", "detail": kind}
        for kind in ("added", "removed", "recheck")
        for rel in targets.get(kind) or ()]


def _new_record_key(rec: dict) -> str:
    return compute_record_key(rec["identity"], rec.get("command_shape"),
                              rec.get("input_files") or {},
                              env_subkey=rec.get("env_subkey"))


def _function_rel(fn) -> str:
    return norm_rel(str(fn).split("::", 1)[0])


def _keep_rel_items(items, rel: str) -> list:
    return [f for f in (items or ()) if _function_rel(f) != rel]


def _record_has_rel(rec: dict, rel: str) -> bool:
    if rel in (rec.get("lines") or {}):
        return True
    if rel in (rec.get("input_files") or {}):
        return True
    return len(_keep_rel_items(rec.get("functions"), rel)) < len(
        rec.get("functions") or [])


def _strip_record_rel(rec: dict, rel: str) -> "dict | None":
    """单记录摘除 rel：lines/functions/input_files 同步摘；重算 key。"""
    if not _record_has_rel(rec, rel):
        return None
    new = dict(rec)
    new["lines"] = {k: v for k, v in (rec.get("lines") or {}).items()
                    if k != rel}
    new["input_files"] = strip_rel_keep(rec.get("input_files") or {}, rel)
    new["functions"] = _keep_rel_items(rec.get("functions"), rel)
    new["key"] = _new_record_key(new)
    return new


def _flush_updated(root: str, updated: list) -> None:
    if not updated:
        return
    method = {r["identity"]: r["key"] for r in updated
              if r["lane"] == ls.LANE_TEST}
    script = {r["identity"]: r["key"] for r in updated
              if r["lane"] == ls.LANE_SCRIPT}
    ls.merge_heads(root, {"method_heads": method,
                          "script_heads": script})


def _strip_all(root: str, rem: set) -> list:
    updated: list = []
    for rec in ls.current_records(root):
        new = rec
        for rel in sorted(rem):
            nxt = _strip_record_rel(new, rel)
            if nxt is not None:
                new = nxt
        if new is not rec:
            ls.write_object(root, new)
            updated.append(new)
    _flush_updated(root, updated)
    return updated


def _drop_keys(mapping: dict, rem: set) -> dict:
    return {k: v for k, v in (mapping or {}).items() if k not in rem}


def _heads_remove_updates(root: str, heads: dict, rem: set) -> dict:
    meta_old = (heads.get("meta") or {})
    updates: dict = {
        "target_files": [t for t in (heads.get("target_files") or [])
                         if norm_rel(t) not in rem],
        "instrumentable_lines": _drop_keys(
            heads.get("instrumentable_lines"), rem),
    }
    for key in ("file_sha256", "production_content_sha256"):
        if key in meta_old:
            updates.setdefault("meta", {})[key] = _drop_keys(
                meta_old[key], rem)
    return updates


def apply_removals(root: str, removed) -> dict:
    """① 零引擎移出：记录摘除、指针重写、heads 簿记清出。

    不删测试脚本自己的记录：仅从记录行/输入/函数面摘除移出文件。
    Gherkin 臂停用时该臂记录照常摘除（臂无关簿记，重开后重算）。
    """
    root = str(Path(root).resolve())
    rem = set(_norm_rel_list(removed))
    if not rem:
        return {"records": 0, "removed": []}
    heads = ls.read_heads(root) or {}
    updated = _strip_all(root, rem)
    ls.merge_heads(root, _heads_remove_updates(root, heads, rem))
    return {"records": len(updated), "removed": sorted(rem)}


def _measured_line_rels(measured: dict) -> list:
    """实测行事实中非空的目标文件 rel 列表。"""
    return [rel for rel, vals in (measured.get("lines") or {}).items()
            if isinstance(vals, list) and vals]


def _merge_lines(rec: dict, measured: dict) -> dict:
    lines = dict(rec.get("lines") or {})
    for rel, vals in (measured.get("lines") or {}).items():
        if not isinstance(vals, list) or not vals:
            continue
        cur = set(lines.get(rel) or ())
        lines[rel] = sorted(set(cur) | set(map(int, vals)))
    return lines


def _merge_inputs(root: str, rec: dict, measured: dict) -> dict:
    """只为量到行事实的文件新增 ``input_files`` 键（H2 修）。"""
    inputs = dict(rec.get("input_files") or {})
    for rel in _measured_line_rels(measured):
        p = Path(root) / rel
        if rel not in inputs and p.is_file():
            inputs[rel] = digest.sha256_file(p)
    return inputs


def _merge_one(root: str, rec: dict, measured: dict) -> "dict | None":
    """单记录并入实测目标文件行/函数事实；只有量到了行事实的记录
    才改写（H2 修：未触达记录 key/指针不变）。"""
    if not _measured_line_rels(measured):
        return None
    new = dict(rec)
    new["lines"] = _merge_lines(rec, measured)
    new["input_files"] = _merge_inputs(root, rec, measured)
    fns_new = set(measured.get("functions") or [])
    if fns_new:
        new["functions"] = sorted(
            set(rec.get("functions") or ()) | fns_new)
    if new == rec:
        return None
    new["key"] = _new_record_key(new)
    ls.write_object(root, new)
    return new


def _merge_additions_loop(root: str, measured_lines: dict,
                          skip: set) -> list:
    updated: list = []
    for rec in ls.current_records(root):
        ident = str(rec.get("identity") or "")
        if ident in skip:
            continue
        new = _merge_one(root, rec, measured_lines.get(ident) or {})
        if new is not None:
            updated.append(new)
    return updated


def merge_additions(root: str, measured_lines: dict,
                    e0_identities) -> list:
    """③ 对 E0 之外新鲜记录合并新事实并重算 key 写指针。

    ``measured_lines``: {identity: {lines: …, functions: …}}（本次仅
    目标文件实测）。只有量到行事实的记录才被改写（H2 修）。
    """
    root = str(Path(root).resolve())
    skip = {str(x) for x in (e0_identities or ())}
    if not measured_lines:
        return []
    updated = _merge_additions_loop(root, measured_lines, skip)
    _flush_updated(root, updated)
    return updated


def _changed_target_shas(root: str, added, recheck) -> "tuple[dict, dict]":
    """本次目标文件的当前摘要 → (file_sha256, production_content_sha256)。"""
    file_sha: dict = {}
    content: dict = {}
    for rel in sorted(set(_norm_rel_list(added or ()))
                      | set(_norm_rel_list(recheck or ()))):
        p = Path(root) / rel
        if not p.is_file():
            continue
        sha = digest.sha256_file(p)
        if rel.endswith(".gd"):
            file_sha[rel] = sha
        content[rel] = sha
    return file_sha, content


def _instr_update(root: str, product, added, recheck) -> dict:
    """本次目标文件的可插桩行全集（优先取产物 instrumentable_lines）。"""
    prod_il = (product or {}).get("instrumentable_lines") or {}
    out: dict = {}
    for rel in sorted(set(_norm_rel_list(added or ()))
                      | set(_norm_rel_list(recheck or ()))):
        if rel in prod_il:
            out[rel] = prod_il[rel]
            continue
        lines = toolchain_face.surface_lines_for_rel(root, rel)
        if lines is not None:
            out[rel] = lines
    return out


def update_after_scope_diff(root: str, *, added, recheck, new_targets,
                            scope_snapshot, product=None) -> dict:
    """③/④ 之后的簿记同步：target_files、file_sha256、
    production_content_sha256、instrumentable_lines 与 scope_rules。
    merge_heads 的 meta/instrumentable_lines 是浅层键级合并——整 dict
    值会整体替换，故先并入既有映射只前进一步进值（防未点名文件摘要
    被清出 → 假 recheck / 假 added）。"""
    root = str(Path(root).resolve())
    heads = ls.read_heads(root) or {}
    heads_updates: dict = {
        "target_files": sorted(set(_norm_rel_list(new_targets)))}
    _merge_meta_updates(root, heads, heads_updates, added, recheck,
                        scope_snapshot)
    _merge_instr_updates(root, heads, heads_updates, product, added,
                         recheck)
    ls.merge_heads(root, heads_updates)
    return {"target_files": heads_updates["target_files"]}


def _merge_meta_updates(root: str, heads: dict, heads_updates: dict,
                        added, recheck, scope_snapshot) -> None:
    file_sha, content = _changed_target_shas(root, added, recheck)
    meta_old = (heads.get("meta") or {})
    meta: dict = {}
    if file_sha:
        merged = dict(meta_old.get("file_sha256") or {})
        merged.update(file_sha)
        meta["file_sha256"] = merged
    if content:
        merged_c = dict(meta_old.get("production_content_sha256") or {})
        merged_c.update(content)
        meta["production_content_sha256"] = merged_c
    if scope_snapshot is not None:
        meta["scope_rules"] = scope_snapshot
    if meta:
        heads_updates["meta"] = meta


def _merge_instr_updates(root: str, heads: dict, heads_updates: dict,
                         product, added, recheck) -> None:
    instr = _instr_update(root, product, added, recheck)
    if not instr:
        return
    merged_i = dict(heads.get("instrumentable_lines") or {})
    merged_i.update(instr)
    heads_updates["instrumentable_lines"] = merged_i
