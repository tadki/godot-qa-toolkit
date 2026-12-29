"""SEE-1807 B03（D2/D4/D5/D6/D7/D15/D16/P8/C1）：非 CSV 选测集合与插桩差集唯一实体实现。

唯一实体源在本模块（`select_tests_for_changes` 选测集合、`compute_instrument_targets`
插桩差集）；`ledger_entry`/`ledger_query`/`map_read`/`map_contract` 的公开 `select_tests`
只做薄委托到本模块 `select_tests`。CSV 精确规则归 B04（本批 `.csv` 暂按输入超集
记录保底，声明轨照常并集），全链续新写回闭环归 B05。

依赖边界：模块级只 import 标准库与同域 `ledger_key`/`ledger_store`（不 import
`ledger_query`、旧门面、`map_fresh`、`map_decision`、`ledger_projection`）；`gdself`/
`toolchain_face`/`map_facts` 在函数内延迟取公开入口，共享单次索引与局部缓存，无模块级可变状态。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls

__all__ = [
    "classify_change",
    "compute_instrument_targets",
    "select_tests",
    "select_tests_for_changes",
]

_GLOBAL_CONFIG_NAMES = ("project.godot", ".gutconfig.json", ".gqt-scope.json")
_CHAIN_MAX_DEPTH = 32
_HUB_FANOUT_OFF = 10**9


# ───────────────── 输入归一与上下文（单次调用局部缓存） ─────────────────


def _normalize_one(root: str, raw) -> str:
    s = str(raw)
    if s.startswith("res://"):
        return s[len("res://"):]
    p = Path(s)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(Path(root)).as_posix()
        except ValueError:
            raise ValueError(
                f"changed file {raw!r} is outside project root {root}") from None
    return s.removeprefix("./")


def _normalize_changed(root: str, changed_files) -> list:
    return sorted({_normalize_one(root, r) for r in (changed_files or ())})


def _as_res(s) -> str:
    text = str(s)
    return text if text.startswith("res://") else "res://" + text


def _script_res_of(ident: str, feature_path=None) -> str:
    if str(ident).startswith("gherkin://"):
        return _as_res(feature_path) if feature_path else str(ident)
    return _as_res(str(ident).partition("::")[0])


def _script_of_rec(rec: dict) -> str:
    ident = str(rec.get("identity") or rec.get("script") or "")
    return _script_res_of(ident, rec.get("feature_path"))


def _make_ctx(project_root, changed_files, *, include_declared=True,
              include_static=True, env_subkey_provider=None,
              index=None, heads=None, records=None, old_text_provider=None,
              csv_reads=None) -> dict:
    root = str(Path(project_root).resolve())
    return {
        "root": root,
        "changed_rels": (None if changed_files is None
                         else _normalize_changed(root, changed_files)),
        "include_declared": bool(include_declared),
        "include_static": bool(include_static),
        "env_provider": env_subkey_provider,
        "heads": ls.read_heads(root) if heads is None else heads,
        "records": list(ls.current_records(root) if records is None else records),
        "deps": ls.load_decl_deps(root),
        "sha_cache": {},
        "provider_cache": {},
        "index": index,
        "prod_set": None,
        "target_files": None,
        "file_identities": None,
        "input_keys": None,
        "rec_mm": None,
        "gut_scripts": None,
        "gh_items": None,
        "csv_reads": csv_reads,
        "old_text_provider": old_text_provider,
        "old_texts": {},
    }


def _index(ctx: dict) -> dict:
    if ctx["index"] is None:
        from godot_qa_toolkit import gdself

        ctx["index"] = gdself.build_index(ctx["root"])
    return ctx["index"]


def _prod_set(ctx: dict) -> set:
    if ctx["prod_set"] is None:
        from godot_qa_toolkit import toolchain_face

        ctx["prod_set"] = set(
            toolchain_face.production_gd_universe(ctx["root"]))
    return ctx["prod_set"]


def _target_files_set(ctx: dict) -> set:
    if ctx["target_files"] is None:
        raw = (ctx["heads"] or {}).get("target_files") or ()
        ctx["target_files"] = {str(r).removeprefix("res://") for r in raw}
    return ctx["target_files"]


def _file_identities_set(ctx: dict) -> set:
    if ctx["file_identities"] is None:
        raw = (ctx["heads"] or {}).get("file_identities") or {}
        ctx["file_identities"] = {str(r).removeprefix("res://") for r in raw}
    return ctx["file_identities"]


def _input_keys(ctx: dict) -> set:
    if ctx["input_keys"] is None:
        keys: set = set()
        for rec in ctx["records"]:
            keys.update(k for k in (rec.get("input_files") or {})
                        if k != ls.DECL_RESERVED_KEY)
        ctx["input_keys"] = keys
    return ctx["input_keys"]


def _rec_lines_for(rec: dict, rel: str):
    return (rec.get("lines") or {}).get(rel) or ()


def _rel_in_lines(ctx: dict, rel: str) -> bool:
    return any(_rec_lines_for(r, rel) for r in ctx["records"])


def _was_known(ctx: dict, rel: str) -> bool:
    return rel in _file_identities_set(ctx) or rel in _target_files_set(ctx) or rel in _input_keys(ctx)


# ───────────────── 变更分类（非 CSV 单点分类） ─────────────────


def _is_gut_info(ctx: dict, res) -> bool:
    info = _index(ctx)["files"].get(str(res).casefold())
    return bool(info and info.get("gut_test"))


def _is_test_script(ctx: dict, rel: str) -> bool:
    info = _index(ctx)["files"].get(("res://" + rel).casefold())
    if info is not None:
        return bool(info.get("gut_test"))
    return rel.startswith("tests/") and Path(rel).name.startswith("test_")


def _classify_non_gd(rel: str) -> str:
    if rel in _GLOBAL_CONFIG_NAMES:
        return "global_config"
    if rel.endswith(".tscn"):
        return "scene"
    if rel.endswith(".csv"):
        return "csv"
    return "other"


def _deleted_non_test_kind(ctx: dict, rel: str) -> str:
    known = rel in _target_files_set(ctx) or _rel_in_lines(ctx, rel)
    return "prod_removed" if known else "helper_changed"


def _existing_non_test_gd_kind(ctx: dict, rel: str) -> str:
    if rel in _prod_set(ctx):
        return "prod_changed" if _was_known(ctx, rel) else "prod_new"
    return "prod_changed" if rel in _target_files_set(ctx) else "helper_changed"


def _classify_gd(ctx: dict, rel: str) -> str:
    exists = (Path(ctx["root"]) / rel).is_file()
    if _is_test_script(ctx, rel):
        return "test_changed" if exists else "test_removed"
    if not exists:
        return _deleted_non_test_kind(ctx, rel)
    return _existing_non_test_gd_kind(ctx, rel)


def _classify_rel(ctx: dict, rel: str) -> str:
    rel_n = _normalize_one(ctx["root"], rel)
    if rel_n.endswith(".feature"):
        return "feature"
    if rel_n.startswith("addons/gqt_gherkin/"):
        return "gherkin_harness"
    if rel_n.endswith(".gd"):
        return _classify_gd(ctx, rel_n)
    return _classify_non_gd(rel_n)


def classify_change(project_root, rel, *, index=None, heads=None, records=None) -> str:
    """公开变更类型判定（非 CSV 口径；B04 CSV 细分在本分类上扩展）。"""
    ctx = _make_ctx(project_root, None, index=index, heads=heads, records=records)
    return _classify_rel(ctx, rel)


# ───────────────── 消费者/记录/全量原语查询（共享单次 index） ─────────────────


def _consumers(ctx: dict, rel: str, max_depth: int) -> list:
    from godot_qa_toolkit import gdself

    out = gdself.query_consumers(
        ctx["root"], _as_res(rel), Path(ctx["root"]) / "tests",
        max_depth=max_depth, hub_fanout=_HUB_FANOUT_OFF, index=_index(ctx))
    return list(out.get("consumers") or ())


def _gut_consumer_set(ctx: dict, rel: str, max_depth: int) -> set:
    return {str(c["res"]) for c in _consumers(ctx, rel, max_depth)
            if _is_gut_info(ctx, c.get("res"))}


def _code_consumers_depth1(ctx: dict, rel: str) -> set:
    out: set = set()
    for c in _consumers(ctx, rel, 1):
        res = str(c.get("res") or "")
        if res.endswith(".gd") and not _is_gut_info(ctx, res):
            out.add(res)
    return out


def _add(acc: dict, script: str, source: str) -> None:
    if not script:
        return
    acc["scripts"].add(script)
    acc["sources"].setdefault(script, set()).add(source)


def _add_gut_consumers(ctx: dict, acc: dict, rel: str, max_depth: int,
                       source: str) -> None:
    for s in _gut_consumer_set(ctx, rel, max_depth):
        _add(acc, s, source)


def _add_line_cover_records(ctx: dict, acc: dict, rel: str, source: str) -> None:
    for rec in ctx["records"]:
        if _rec_lines_for(rec, rel):
            _add(acc, _script_of_rec(rec), source)


def _add_input_cover_records(ctx: dict, acc: dict, rel: str, source: str) -> None:
    for rec in ctx["records"]:
        inputs = rec.get("input_files") or {}
        if rel in inputs and rel != ls.DECL_RESERVED_KEY:
            _add(acc, _script_of_rec(rec), source)


def _all_gut_scripts(ctx: dict) -> set:
    if ctx["gut_scripts"] is None:
        from godot_qa_toolkit import toolchain_face

        ctx["gut_scripts"] = set(toolchain_face.gut_test_scripts(ctx["root"]))
    return ctx["gut_scripts"]


def _all_gherkin_items(ctx: dict) -> set:
    if ctx["gh_items"] is None:
        from godot_qa_toolkit import map_facts

        items = {"res://" + rel for _k, (rel, _s)
                 in map_facts.features_disk_sha256(Path(ctx["root"])).items()}
        for rec in ctx["records"]:
            if rec.get("arm") == ls.ARM_GHERKIN:
                fp = rec.get("feature_path")
                if fp:
                    items.add(_as_res(fp))
        ctx["gh_items"] = items
    return ctx["gh_items"]


def _add_all_tests(ctx: dict, acc: dict) -> None:
    for s in _all_gut_scripts(ctx):
        _add(acc, s, ls.SOURCE_STATIC)
    for f in _all_gherkin_items(ctx):
        _add(acc, f, ls.SOURCE_STATIC)


# ───────────────── 各变更轨选择（并入同一 scripts/sources 累加器） ─────────────────


def _track_test_changed(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _add(acc, _as_res(rel), ls.SOURCE_RECORD)


def _track_test_removed(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        acc["excluded"].add(_as_res(rel))


def _track_prod_changed(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _add_line_cover_records(ctx, acc, rel, ls.SOURCE_RECORD)
        if ctx["include_static"]:
            _add_gut_consumers(ctx, acc, rel, 1, ls.SOURCE_STATIC)


def _track_prod_new(ctx: dict, rels: list, acc: dict) -> None:
    if rels:
        _add_all_tests(ctx, acc)


def _select_one_removed_prod(ctx: dict, rel: str, acc: dict) -> None:
    _add_line_cover_records(ctx, acc, rel, ls.SOURCE_RECORD)
    for c in _code_consumers_depth1(ctx, rel):
        _add_line_cover_records(ctx, acc, c.removeprefix("res://"), ls.SOURCE_RECORD)
        if ctx["include_static"]:
            _add_gut_consumers(ctx, acc, c, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)
    if ctx["include_static"]:
        _add_gut_consumers(ctx, acc, rel, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)


def _track_prod_removed(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _select_one_removed_prod(ctx, rel, acc)


def _track_helper_changed(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _add_input_cover_records(ctx, acc, rel, ls.SOURCE_RECORD)
        if ctx["include_static"]:
            _add_gut_consumers(ctx, acc, rel, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)


def _mounted_gd_rels(ctx: dict, rel: str) -> list:
    from godot_qa_toolkit import gdself

    out = gdself.query_targets(ctx["root"], _as_res(rel), index=_index(ctx))
    return sorted({str(t["res"]).removeprefix("res://")
                   for t in (out.get("targets") or ())
                   if t.get("kind") == "gd"})


def _scene_is_new(ctx: dict, rel: str) -> bool:
    return rel not in _file_identities_set(ctx) and rel not in _input_keys(ctx)


def _scene_new_unreferenced(ctx: dict, rel: str, exists: bool, c1: list) -> bool:
    return bool(exists and _scene_is_new(ctx, rel) and not c1)


def _add_direct_gut_in_consumers(ctx: dict, acc: dict, consumers: list) -> None:
    for c in consumers:
        res = str(c.get("res") or "")
        if _is_gut_info(ctx, res):
            _add(acc, res, ls.SOURCE_STATIC)


def _scene_old_fallback(ctx: dict, rel: str, mounted: list, exists: bool,
                        acc: dict) -> None:
    if not exists and not mounted:
        _add_line_cover_records(ctx, acc, rel, ls.SOURCE_RECORD)


def _scene_old_script_tracks(ctx: dict, rel: str, mounted: list, c1: list,
                             exists: bool, acc: dict) -> None:
    if ctx["include_static"]:
        _add_direct_gut_in_consumers(ctx, acc, c1)
    for s_rel in mounted:
        _add_line_cover_records(ctx, acc, s_rel, ls.SOURCE_RECORD)
    _scene_old_fallback(ctx, rel, mounted, exists, acc)


def _has_new_mounted_script(ctx: dict, mounted: list) -> bool:
    for s_rel in mounted:
        if _classify_gd(ctx, s_rel) == "prod_new":
            return True
    return False


def _select_one_scene(ctx: dict, rel: str, acc: dict) -> None:
    mounted = _mounted_gd_rels(ctx, rel)
    if _has_new_mounted_script(ctx, mounted):
        # D15 挂新脚本按新增代码处理（优先于挂老脚本「新增无人引用不跑」分支）
        _add_all_tests(ctx, acc)
        return
    c1 = _consumers(ctx, rel, 1)
    exists = (Path(ctx["root"]) / rel).is_file()
    if _scene_new_unreferenced(ctx, rel, exists, c1):
        return
    _scene_old_script_tracks(ctx, rel, mounted, c1, exists, acc)


def _track_scene(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _select_one_scene(ctx, rel, acc)


def _track_feature(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        if (Path(ctx["root"]) / rel).is_file():
            _add(acc, _as_res(rel), ls.SOURCE_RECORD)


def _track_gherkin_harness(ctx: dict, rels: list, acc: dict) -> None:
    for rec in ctx["records"]:
        if rec.get("arm") == ls.ARM_GHERKIN:
            _add(acc, _script_of_rec(rec), ls.SOURCE_RECORD)


def _rec_mm(ctx: dict) -> list:
    if ctx["rec_mm"] is None:
        out = []
        for rec in ctx["records"]:
            mm = lk.record_mismatches(
                ctx["root"], rec, decl_deps=ctx["deps"],
                env_subkey_provider=ctx["env_provider"],
                sha_cache=ctx["sha_cache"], provider_cache=ctx["provider_cache"])
            out.append((rec, mm))
        ctx["rec_mm"] = out
    return ctx["rec_mm"]


def _track_global_config(ctx: dict, rels: list, acc: dict) -> None:
    if rels:
        for rec, mm in _rec_mm(ctx):
            if mm:
                _add(acc, _script_of_rec(rec), ls.SOURCE_RECORD)


def _csv_reads_doc(ctx: dict) -> dict:
    if ctx["csv_reads"] is None:
        ctx["csv_reads"] = lcsv.load_csv_reads(ctx["root"])
    return ctx["csv_reads"]


def _old_text_for(ctx: dict, rel: str):
    if ctx["old_text_provider"] is None:
        return None
    cache = ctx["old_texts"]
    if rel not in cache:
        cache[rel] = ctx["old_text_provider"](rel)
    return cache[rel]


def _csv_is_new(ctx: dict, rel: str) -> bool:
    tables = _csv_reads_doc(ctx).get("tables") or {}
    known = (rel in tables or rel in _input_keys(ctx)
             or rel in _target_files_set(ctx)
             or _old_text_for(ctx, rel) is not None)
    return not known


def _csv_new_text(ctx: dict, rel: str) -> str:
    p = Path(ctx["root"]) / rel
    return p.read_text(encoding="utf-8") if p.is_file() else ""


def _csv_diff_for(ctx: dict, rel: str, new_text: str) -> dict:
    ot = _old_text_for(ctx, rel)
    if ot is not None:
        return lcsv.diff_csv(ot, new_text)
    snap = (_csv_reads_doc(ctx).get("tables") or {}).get(rel)
    return lcsv.diff_snapshot(snap, new_text)


def _add_code_hit_file(ctx: dict, acc: dict, rel_gd: str) -> None:
    _add_line_cover_records(ctx, acc, rel_gd, ls.SOURCE_RECORD)
    if ctx["include_static"]:
        _add_gut_consumers(ctx, acc, rel_gd, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)
        if _is_gut_info(ctx, _as_res(rel_gd)):
            _add(acc, _as_res(rel_gd), ls.SOURCE_STATIC)


def _add_name_matched_code(ctx: dict, acc: dict, diff: dict) -> None:
    terms = lcsv.search_terms_for_diff(diff)["terms"]
    for g in lcsv.code_files_matching_terms(ctx["root"], terms):
        _add_code_hit_file(ctx, acc, g)


def _select_existing_csv(ctx: dict, rel: str, acc: dict) -> None:
    diff = _csv_diff_for(ctx, rel, _csv_new_text(ctx, rel))
    for s in lcsv.tests_reading_csv(ctx["root"], rel,
                                    csv_reads=_csv_reads_doc(ctx)):
        _add(acc, s, ls.SOURCE_RECORD)
    _add_name_matched_code(ctx, acc, diff)
    if ctx["include_static"]:
        _add_gut_consumers(ctx, acc, rel, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)


def _has_new_code_consumer(ctx: dict, code_rels: set) -> bool:
    for rc in sorted(code_rels):
        if (Path(ctx["root"]) / rc).is_file() and _classify_gd(ctx, rc) == "prod_new":
            return True
    return False


def _select_new_csv_by_old_code(ctx: dict, rel: str, code_rels: set, acc: dict) -> None:
    for d_rel in sorted(code_rels):
        _add_line_cover_records(ctx, acc, d_rel, ls.SOURCE_RECORD)
        if ctx["include_static"]:
            _add_gut_consumers(ctx, acc, d_rel, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)
    if ctx["include_static"]:
        _add_gut_consumers(ctx, acc, rel, 1, ls.SOURCE_STATIC)


def _csv_code_rels_depth1(ctx: dict, rel: str) -> set:
    return {str(c).removeprefix("res://")
            for c in _code_consumers_depth1(ctx, rel)}


def _select_new_csv(ctx: dict, rel: str, acc: dict) -> None:
    if not _consumers(ctx, rel, 1):
        return
    code_rels = _csv_code_rels_depth1(ctx, rel)
    if _has_new_code_consumer(ctx, code_rels):
        _add_all_tests(ctx, acc)
        return
    _select_new_csv_by_old_code(ctx, rel, code_rels, acc)


def _select_one_csv(ctx: dict, rel: str, acc: dict) -> None:
    if _csv_is_new(ctx, rel) and (Path(ctx["root"]) / rel).is_file():
        _select_new_csv(ctx, rel, acc)
    else:
        _select_existing_csv(ctx, rel, acc)


def _track_csv(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _select_one_csv(ctx, rel, acc)


def _track_other_resource(ctx: dict, rels: list, acc: dict) -> None:
    for rel in rels:
        _add_input_cover_records(ctx, acc, rel, ls.SOURCE_RECORD)
        if ctx["include_static"]:
            _add_gut_consumers(ctx, acc, rel, _CHAIN_MAX_DEPTH, ls.SOURCE_STATIC)


_TRACK_HANDLERS = {
    "test_changed": _track_test_changed,
    "test_removed": _track_test_removed,
    "prod_changed": _track_prod_changed,
    "prod_new": _track_prod_new,
    "prod_removed": _track_prod_removed,
    "helper_changed": _track_helper_changed,
    "scene": _track_scene,
    "feature": _track_feature,
    "gherkin_harness": _track_gherkin_harness,
    "global_config": _track_global_config,
    "csv": _track_csv,
    "other": _track_other_resource,
}


# ───────────────── 声明轨、过期未补与组装（薄逻辑） ─────────────────


def _run_handlers(ctx: dict, grouped: dict, acc: dict) -> None:
    for kind, rels in grouped.items():
        handler = _TRACK_HANDLERS.get(kind)
        if handler is not None:
            handler(ctx, rels, acc)


def _group_kinds(ctx: dict) -> dict:
    grouped: dict = {}
    for rel in (ctx["changed_rels"] or ()):
        kind = _classify_rel(ctx, rel)
        grouped.setdefault(kind, []).append(rel)
    return grouped


def _deps_intersect(rels, changed_set: set) -> bool:
    return any(str(r) in changed_set for r in (rels or ()))


def _declared_matched_scripts(deps_map: dict, changed_set: set) -> set:
    out: set = set()
    for key, rels in (deps_map or {}).items():
        if _deps_intersect(rels, changed_set):
            out.add(_script_res_of(str(key)))
    return out


def _apply_declared(ctx: dict, acc: dict) -> None:
    if not ctx["include_declared"] or not ctx["changed_rels"]:
        return
    deps_map = (ctx["deps"] or {}).get("deps") or {}
    matched = _declared_matched_scripts(deps_map, set(ctx["changed_rels"]))
    for s in matched:
        _add(acc, s, ls.SOURCE_DECLARED)


def _track_stale_records(ctx: dict, acc: dict) -> None:
    for rec, mm in _rec_mm(ctx):
        if mm:
            _add(acc, _script_of_rec(rec), ls.SOURCE_RECORD)


def _is_rel_mm(mm: list, changed_rels) -> bool:
    if changed_rels is None:
        return bool(mm)
    changed = set(changed_rels)
    for m in mm:
        if m.get("file") in changed or m.get("reason") == "declared_changed":
            return True
    return False


def _expired_unfilled(ctx: dict, scripts_set: set) -> list:
    return sorted({str(rec["identity"]) for rec, mm in _rec_mm(ctx)
                   if _is_rel_mm(mm, ctx["changed_rels"])
                   and _script_of_rec(rec) in scripts_set})


def _instrument_targets(ctx: dict, grouped: dict) -> list:
    prod_kinds = {"prod_changed", "prod_new"}
    rels = [rel for kind, items in grouped.items() if kind in prod_kinds
            for rel in items]
    return sorted({rel for rel in rels if (Path(ctx["root"]) / rel).is_file()})


def _apply_context(ctx: dict, context) -> None:
    """把复用上下文的预装载面写进选测 ctx（Q6：主函数 cc 降到 ≤7）。"""
    if context is None:
        return
    ctx["deps"] = context.get("deps") or ctx["deps"]
    ctx["prod_set"] = set(context.get("prod_universe") or ())
    ctx["provider_cache"] = context.get("provider_cache") or {}
    ctx["sha_cache"] = context.get("sha_cache") or {}


def _renewed_context(project_root: str, context):
    """失效即自动重建（契约：不具名拒绝）；``context=None`` 原样返回。"""
    if context is None:
        return None
    from godot_qa_toolkit.attrmap import ledger_cache as lc

    return lc.ensure_select_context(project_root, context)


def _run_selection_handlers(ctx: dict) -> tuple:
    acc = {"scripts": set(), "sources": {}, "excluded": set()}
    grouped: dict = {}
    if ctx["changed_rels"] is None:
        _track_stale_records(ctx, acc)
        return acc, grouped
    grouped = _group_kinds(ctx)
    _run_handlers(ctx, grouped, acc)
    _apply_declared(ctx, acc)
    return acc, grouped


def select_tests_for_changes(project_root, changed_files=None, *,
                             include_declared=True, include_static=True,
                             env_subkey_provider=None, old_text_provider=None,
                             csv_reads=None, context=None,
                             include_expired_unfilled=True) -> dict:
    """选测集合唯一实体实现（含 D17 CSV 各轨与声明并集，只增不减不截断）。

    公开三键 `scripts`/`expired_unfilled`/`sources` 与 `instrument_targets`（插桩生产
    `.gd` 仓相对路径差集）同源一次算出。`old_text_provider`/`csv_reads` 供续新与
    回放脚本注入旧文本或读表快照；缺省从 `csv_reads.json` 与 `ledger_store` 读取。
    B06d-2：`context` 传 `ledger_cache.build_select_context` 产物时复用其静态索引/
    记录集/生产全集/声明依赖（失效即自动重建，契约见 ledger-selection.md）；
    `include_expired_unfilled=False` 跳过全库 `expired_unfilled` 计算（批量回放
    用，`scripts`/`sources` 不变）；两者缺省时行为与改前逐项一致。"""
    context = _renewed_context(project_root, context)
    ctx = _preloaded_ctx(project_root, changed_files, context,
                         include_declared=include_declared,
                         include_static=include_static,
                         env_subkey_provider=env_subkey_provider,
                         old_text_provider=old_text_provider,
                         csv_reads=csv_reads)
    _apply_context(ctx, context)
    acc, grouped = _run_selection_handlers(ctx)
    return _select_result(ctx, grouped, acc, include_expired_unfilled)


def _preloaded_ctx(project_root, changed_files, context, *, include_declared,
                   include_static, env_subkey_provider, old_text_provider,
                   csv_reads) -> dict:
    return _make_ctx(project_root, changed_files,
                     include_declared=include_declared,
                     include_static=include_static,
                     env_subkey_provider=env_subkey_provider,
                     index=(context or {}).get("index"),
                     heads=(context or {}).get("heads"),
                     records=(context or {}).get("records"),
                     old_text_provider=old_text_provider,
                     csv_reads=csv_reads)


def _select_result(ctx: dict, grouped: dict, acc: dict,
                   include_expired_unfilled: bool) -> dict:
    scripts = sorted(s for s in acc["scripts"] if s not in acc["excluded"])
    sources = {s: sorted(acc["sources"][s]) for s in scripts}
    expired = (_expired_unfilled(ctx, set(scripts))
               if include_expired_unfilled else [])
    return {"scripts": scripts,
            "expired_unfilled": expired,
            "sources": sources,
            "instrument_targets": _instrument_targets(ctx, grouped)}


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """公开三键 `select_tests`（薄投影 `select_tests_for_changes` 的公开三键）。"""
    full = select_tests_for_changes(
        project_root, changed_files, include_declared=include_declared,
        include_static=include_static, env_subkey_provider=env_subkey_provider)
    return {"scripts": full["scripts"],
            "expired_unfilled": full["expired_unfilled"],
            "sources": full["sources"]}


def compute_instrument_targets(project_root, changed_files=None, *,
                               selection=None) -> list:
    """本轮插桩生产 `.gd` 差集唯一公开入口（仓相对 rel 排序去重）。

    复用 `select_tests_for_changes` 同一分类算出的 `instrument_targets`：
    只含本次变更中的新增/改动生产 `.gd` 且盘上仍存在者（测试脚本、helper、
    已删文件、纯场景/CSV/声明变更均不新增插桩目标）；传入 `selection` 直接取结果不重算。
    """
    if selection is not None and selection.get("instrument_targets") is not None:
        return sorted({str(r) for r in selection["instrument_targets"]})
    full = select_tests_for_changes(project_root, changed_files)
    return sorted({str(r) for r in full["instrument_targets"]})
