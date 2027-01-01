"""SEE-1807 B05a：账本原生探针 facts 写回单源与 CSV JSONL 读表收割。

直接吃探针 facts（非 `test-attribution/7` 整图 doc），不读写 `attribution-map.json`、
不调用任何旧图导出/投影函数。核心不变量：
- `lines` 按插桩文件粒度合并（`instrumented_rels` 用本轮实测替换、未插桩 rel 原样保留）；
  无插桩腿 `lines` 原样继承；`removed_rels` 从所有保留记录 `lines`/`functions`/`input_files` 剔除；
- `input_files`/`key`/`env_subkey` 只给本轮有执行证据跑成的身份经 `ls.make_record` 重算，
  未跑记录保持原对象指针（仅 `removed_rels` 触及的死键清理除外——保留其余输入摘要原值不洗白）；
- `csv_reads` 按脚本替换本轮重跑脚本读表项、清理已删脚本与已删 CSV，并刷新涉及 CSV 的表快照；
  CSV 读表信息绝不写入探针 `lines`（守 D7）。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit import gdself, map_facts, toolchain_face
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap.ledger_identity_refresh import (
    prune_stale_gut_identities)

__all__ = [
    "cleanse_record_for_removed",
    "harvest_csv_read_log",
    "ingest_probe_facts",
    "merge_lines_for_record",
]


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _first(*vals):
    for v in vals:
        if v is not None:
            return v
    return None


def _norm(v) -> str:
    return _s(v).removeprefix("res://")


def _as_res(v) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


def _fn_rel(fn) -> str:
    return _norm(_s(fn).split("::", 1)[0])


# ───────────────── 1. 纯行合并与删除清理 ─────────────────


def _int_sorted(vals) -> list:
    return sorted({int(x) for x in _l(vals)})


def _copy_old_lines(old_lines: dict, inst: set, rem: set) -> dict:
    out = {}
    for k, v in _d(old_lines).items():
        if _keep_old_rel(k, inst, rem):
            out[_norm(k)] = _int_sorted(v)
    return out


def merge_lines_for_record(old_lines, measured_by_rel, instrumented_rels, removed_rels) -> dict:
    """防洗白行合并：只替换 `instrumented_rels` 键，保留未插桩旧行，剔除 `removed_rels`。"""
    inst = {_norm(r) for r in _l(instrumented_rels)}
    rem = {_norm(r) for r in _l(removed_rels)}
    measured = _d(measured_by_rel)
    out = _copy_old_lines(old_lines, inst, rem)
    for rel in sorted(inst - rem):
        out[rel] = _int_sorted(measured.get(rel))
    return dict(sorted(out.items()))


def _keep_old_rel(k, inst: set, rem: set) -> bool:
    nk = _norm(k)
    return nk not in inst and nk not in rem


def _dict_minus_keys(d: dict, rem: set) -> dict:
    return {k: v for k, v in _d(d).items() if k not in rem}


def _fns_minus_rels(fns, rem: set) -> list:
    return [f for f in _l(fns) if _fn_rel(f) not in rem]


def _strip_record_fields(rec: dict, rem: set) -> dict:
    lines = _dict_minus_keys(rec.get("lines"), rem)
    inputs = _dict_minus_keys(rec.get("input_files"), rem)
    if ls.DECL_RESERVED_KEY not in inputs:
        inputs[ls.DECL_RESERVED_KEY] = ls.decl_deps_digest(())
    return {"lines": lines, "input_files": inputs,
            "functions": _fns_minus_rels(rec.get("functions"), rem)}


def cleanse_record_for_removed(rec: dict, removed_rels):
    """纯函数：摘除 `removed_rels` 的 `lines`/`input_files`/`functions` 并重算 `key`。

    其余输入摘要原值保留（不拿当前盘 sha 洗白未跑记录）；无任何摘除返回 `None`。
    """
    rec = _d(rec)
    rem = {_norm(r) for r in _l(removed_rels)}
    if not rem:
        return None
    fields = _strip_record_fields(rec, rem)
    if _fields_equal(fields, rec):
        return None
    new = dict(rec)
    new.update(fields)
    new["key"] = lk.compute_record_key(
        _s(new.get("identity")), new.get("command_shape"),
        new["input_files"], env_subkey=new.get("env_subkey"))
    return new


def _fields_equal(fields: dict, rec: dict) -> bool:
    return (fields["lines"] == _d(rec.get("lines"))
            and fields["input_files"] == _d(rec.get("input_files"))
            and fields["functions"] == _l(rec.get("functions")))


# ───────────────── 2. CSV JSONL 收割入 `csv_reads.json` ─────────────────


def _parse_jsonl_line(raw: str, lineno: int, path_label: str):
    s = raw.strip()
    if not s:
        return None
    try:
        obj = json.loads(s)
    except ValueError as e:
        raise MapContractError(
            f"csv read log invalid JSON at line {lineno} ({path_label}): {e}") from e
    if not isinstance(obj, dict):
        raise MapContractError(
            f"csv read log non-object at line {lineno} ({path_label})")
    return obj


def _csv_log_files(csv_log_path) -> list:
    if not csv_log_path:
        return []
    if isinstance(csv_log_path, (str, Path)):
        return [Path(csv_log_path)]
    return [Path(x) for x in csv_log_path if x]


def _read_one_jsonl(p: Path) -> list:
    out: list = []
    for i, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
        obj = _parse_jsonl_line(raw, i, str(p))
        if obj is not None:
            out.append(obj)
    return out


def _file_has_heartbeat(p: Path) -> bool:
    """R8/§SPEC-061：心跳证据 = 文件内至少一行合法 JSON 对象且含
    "heartbeat" 键；扫描容错（坏行不算心跳也不在此报错——坏行语义随后续
    严格解析保持不变）。"""
    try:
        with open(p, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and "heartbeat" in obj:
                    return True
    except OSError:
        return False
    return False


def _read_jsonl_entries(csv_log_path) -> list:
    """读取单路径（str/Path）或路径序列（并发批各自独立 JSONL）合并为 entries；
    任一文件坏行 fail-loud（R6 语义不因心跳改变）；文件在但零心跳行 →
    该文件零行参与合并（§SPEC-061/R8：无心跳证据的日志不得洗白读表边）。"""
    out: list = []
    for p in _csv_log_files(csv_log_path):
        if not p.is_file():
            continue
        entries = _read_one_jsonl(p)
        if _file_has_heartbeat(p):
            out.extend(entries)
    return out


def _changed_csv_snapshots(root: str, changed_csv_rels) -> dict:
    out = {}
    for raw in sorted({_norm(r) for r in _l(changed_csv_rels)}):
        p = Path(root) / raw
        if raw.lower().endswith(".csv") and p.is_file():
            snap = lcsv.csv_snapshot_of(lcsv.parse_csv_text(p.read_text(encoding="utf-8")))
            snap["sha256"] = sha256_file(p)
            out[raw] = snap
    return out


def _clean_script_list(items) -> list:
    return sorted({_norm(s) for s in _l(items) if _s(s).strip()})


def _all_csv_entries(entries, csv_log_path, *, feature_key_map=None) -> list:
    """§SPEC-060①：心跳行（含 "heartbeat" key 的 JSON dict）跳过不进读表
    合并；Gherkin 生成脚本键归一为源 .feature 仓相对路径。"""
    raw = [dict(_d(x)) for x in _l(entries)] + _read_jsonl_entries(csv_log_path)
    out = []
    for x in raw:
        if isinstance(x, dict) and "heartbeat" in x:
            continue
        if "script" in x:
            # R9：只要路径带 gherkin 生成前缀就走归一（与映射是否为空无关），
            # 无法溯源具名报错；identity 只在键确实变更（gherkin→feature）时改写，
            # 不动 GUT 条目的原 identity。
            new_key = normalize_gherkin_script_key(str(x["script"]), feature_key_map or {})
            if new_key != x["script"]:
                x["script"] = new_key
                x["identity"] = new_key + "::" + str(x.get("test", ""))
        out.append(x)
    return out


def _stem_single_segment(parts: list):
    """主目录形态：`test_<stem>.gd` 单段 → stem；否则 None。"""
    if len(parts) == 1 and parts[0].startswith("test_") and parts[0].endswith(".gd"):
        return parts[0][5:-3]
    return None


def _stem_private_suite(parts: list):
    """私套形态：`.gqt-run-*/generated/test_<stem>.gd` 三段 → stem；否则 None。"""
    if (len(parts) == 3 and parts[0].startswith(".gqt-run-")
            and parts[1] == "generated" and parts[2].startswith("test_")
            and parts[2].endswith(".gd")):
        return parts[2][5:-3]
    return None


def _gherkin_generated_stem(script: str):
    """`res://gherkin/generated/` 下两形态（主目录单段 / `.gqt-run-*` 三段）
    的 `test_<stem>.gd` → stem；不认识返回 None。"""
    gen_prefix = "res://gherkin/generated/"
    parts = script[len(gen_prefix):].split("/")
    return _stem_single_segment(parts) or _stem_private_suite(parts)


def normalize_gherkin_script_key(script: str, feature_key_map: dict) -> str:
    """§SPEC-060① 公开纯函数：Gherkin 生成脚本路径归一为源 .feature 仓相对
    路径。非 Gherkin 生成脚本原样返回。无法溯源的 gherkin/generated/ 路径
    具名报错（不落进 GUT 桶也不静默丢弃）。"""
    from godot_qa_toolkit.map_errors import MapContractError
    gen_prefix = "res://gherkin/generated/"
    if not script.startswith(gen_prefix):
        return script.removeprefix("res://")
    stem = _gherkin_generated_stem(script)
    if stem is None:
        raise MapContractError(f"gherkin generated path not recognised: {script}")
    feature_rel = feature_key_map.get(stem)
    if feature_rel is None:
        raise MapContractError(f"gherkin source .feature not on disk: {script}")
    return feature_rel


def harvest_csv_read_log(project_root, csv_log_path=None, *, entries=None,
                         replace_scripts=(), tables=None, remove_csv_rels=None,
                         timeout_s=30.0) -> dict:
    """把 JSONL 读表日志（单路径或路径序列，或给定 `entries`）合并进 `csv_reads.json` 并返回文档。

    `csv_log_path` 接受单个 `str | Path` 或路径序列（各并行执行批各自独立日志文件，
    无多进程并发追加同一文件）：缺失文件按 0 行处理；任一文件出现坏 JSON 或非对象行
    立即抛 `MapContractError`（消息含文件名与物理行号），绝不跳过坏行。"""
    root = _s(Path(project_root).resolve())
    from godot_qa_toolkit.map_facts import features_disk_sha256
    fk_map = {}
    for fk, (frel, _sha) in features_disk_sha256(Path(root)).items():
        if (Path(root) / frel).is_file():
            fk_map[fk] = frel
    all_entries = _all_csv_entries(entries, csv_log_path, feature_key_map=fk_map)
    reps = _clean_script_list(replace_scripts)
    rem_csv = _clean_script_list(remove_csv_rels)
    return lcsv.merge_csv_reads(root, all_entries, replace_scripts=reps,
                                tables=tables, remove_csv_rels=rem_csv, timeout_s=timeout_s)


# ───────────────── 3. 记录指针基底与单条记录构建 ─────────────────


def _shared_env_memo(provider):
    base = provider if provider is not None else lk.env_subkey_provider
    memo: dict = {}

    def _prov(root, arm, lane):
        key = (str(arm), str(lane))
        if key not in memo:
            memo[key] = base(root, arm, lane)
        return memo[key]

    return _prov


def _pointer_table_of(rec: dict) -> str:
    return "script_heads" if rec.get("lane") == ls.LANE_SCRIPT else "method_heads"


def _rec_script_rel(rec: dict) -> str:
    return _norm(_s(rec.get("identity") or rec.get("script")).partition("::")[0])


def _should_drop_record(rec: dict, drop_scripts: set, root: str) -> bool:
    ident = _s(rec.get("identity"))
    if ident.startswith("gherkin://"):
        fpath = rec.get("feature_path")
        return bool(fpath) and not (Path(root) / _s(fpath)).is_file()
    rel = _rec_script_rel(rec)
    return rel in drop_scripts or (bool(rel) and not (Path(root) / rel).is_file())


def _remove_ptr(rec_or_ident, lane: str, ptr: dict, rm_m: list, rm_s: list) -> None:
    if isinstance(rec_or_ident, dict):
        ident = _s(rec_or_ident.get("identity"))
        table = _pointer_table_of(rec_or_ident)
    else:
        ident = _s(rec_or_ident)
        table = "method_heads" if lane == ls.LANE_TEST else "script_heads"
    ptr[table].pop(ident, None)
    bucket = rm_s if table == "script_heads" else rm_m
    if ident not in bucket:
        bucket.append(ident)


def _prepare_base_records(root: str, rem: set, drop_scripts: set, base: dict, ptr: dict,
                          rm_m: list, rm_s: list, records=None) -> None:
    # SEE-1825 实现批 D：records 由调用方传入同状态的已装载列表时不再
    # 全量重读（heads 一致性由 ingest_probe_facts 守卫）。
    for rec in (records if records is not None else ls.current_records(root)):
        ident = _s(rec.get("identity"))
        if _should_drop_record(rec, drop_scripts, root):
            _remove_ptr(rec, rec.get("lane"), ptr, rm_m, rm_s)
            base.pop(ident, None)
            continue
        clean = cleanse_record_for_removed(rec, rem)
        if clean is not None:
            ls.write_object(root, clean)
            base[ident] = clean
            ptr[_pointer_table_of(clean)][ident] = clean["key"]
        else:
            base[ident] = rec


def _store_built(root: str, ident: str, table: str, new_rec: dict, base: dict, ptr: dict) -> None:
    ls.write_object(root, new_rec)
    base[ident] = new_rec
    ptr[table][ident] = new_rec["key"]


def _make_new_record(root: str, lane: str, arm: str, ident: str, opt: dict, extra: dict) -> dict:
    return ls.make_record(
        root, lane=lane, arm=arm, identity=ident,
        script=opt["script"], lines=opt["lines"], functions=opt["functions"],
        verdict=opt["verdict"], classification=opt.get("classification"),
        verdict_script=opt.get("verdict_script"), in_universe=True,
        duration_s=opt.get("duration_s"), feature_key=opt.get("feature_key"),
        feature_path=opt.get("feature_path"),
        production_rels=extra["target_files"], env_subkey_provider=extra["env_provider"],
        decl_deps=extra["decl_deps"], gd_index=extra["gd_index"], sha_cache=extra["sha_cache"],
        csv_read_rels=opt["csv_read_rels"],
        batch_cache=extra.get("batch_cache"))


# ───────────────── 4. GUT 两车道 facts 写回 ─────────────────


def _merge_functions_for(old_fns, new_fns, instrumented_set: set) -> list:
    keep = [f for f in _l(old_fns) if _fn_rel(f) not in instrumented_set]
    return sorted(set(keep) | {_s(f) for f in _l(new_fns)})


def _script_skipped(script_rel: str, drop_scripts: set, root: str) -> bool:
    return script_rel in drop_scripts or not (Path(root) / script_rel).is_file()


def _has_sep(i: str, suffix_req: bool) -> bool:
    return ("::" in i) if suffix_req else True


def _candidates_with_ran(t2l: dict, ran_idents, verdicts: dict, suffix_req: bool) -> list:
    base = set(t2l) | {_s(x) for x in _l(ran_idents)}
    if not base:
        base = set(t2l) | set(_d(verdicts))
    out = [i for i in base if _has_sep(i, suffix_req)]
    return sorted(out)


def _gut_opt(ident: str, old: dict, lines: dict, fns: list, v_entry: dict,
             script_rel: str, extra: dict) -> dict:
    v_sel = v_entry if v_entry else {"verdict": None, "classification": old.get("classification")}
    csv_rels = sorted(_d(_d(extra["csv_by_script"]).get(script_rel)).keys())
    return {
        "script": _as_res(ident.partition("::")[0]), "lines": lines, "functions": fns,
        "verdict": _s(_first(v_sel.get("verdict"), old.get("verdict"), "green")),
        "classification": v_sel.get("classification"), "verdict_script": v_entry.get("script"),
        "duration_s": _d(extra["durations"]).get(ident), "csv_read_rels": csv_rels,
    }


def _apply_gut_method_facts(root: str, payload: dict, base: dict, ptr: dict, extra: dict) -> None:
    t2l = {_s(k): _d(v) for k, v in _d(payload.get("test_to_lines")).items()}
    t2f = _d(payload.get("test_to_functions"))
    verdicts = _d(payload.get("verdicts"))
    inst, rem = extra["inst"], extra["rem"]
    cands = _candidates_with_ran(t2l, payload.get("ran_idents"), verdicts, True)
    for ident in cands:
        sc_rel = _norm(ident.partition("::")[0])
        if _script_skipped(sc_rel, extra["drop_scripts"], root):
            continue
        old = _d(base.get(ident))
        lines = merge_lines_for_record(old.get("lines"), t2l.get(ident), inst, rem)
        fns = _merge_functions_for(old.get("functions"), t2f.get(ident), inst)
        opt = _gut_opt(ident, old, lines, fns, _d(verdicts.get(ident)), sc_rel, extra)
        new_rec = _make_new_record(root, ls.LANE_TEST, ls.ARM_GUT, ident, opt, extra)
        _store_built(root, ident, "method_heads", new_rec, base, ptr)


def _script_lane_cands(s2l: dict, payload: dict) -> list:
    cands = set(s2l)
    for s in _l(payload.get("executed_scripts")):
        sc = _as_res(s)
        if "::" not in sc and not sc.startswith("res://addons/gqt_gherkin/"):
            cands.add(sc)
    return sorted(cands)


def _build_script_lane_index(base: dict) -> dict:
    """§SPEC-074②：同一批写回里对账本现有记录的脚本车道索引只建一次
    （对现有记录的全表扫描次数=1，查找 O(1)，不再随写回记录数放大）。"""
    out: dict = {}
    for rec in base.values():
        if rec.get("lane") == ls.LANE_SCRIPT:
            out.setdefault(_as_res(rec.get("script")), rec)
    return out


def _old_script_lane_rec(base: dict, sc_res: str) -> dict:
    return _old_script_lane_rec_impl(base, sc_res)


def _old_script_lane_rec_impl(base: dict, sc_res: str) -> dict:
    for rec in base.values():
        if rec.get("lane") == ls.LANE_SCRIPT and _as_res(rec.get("script")) == sc_res:
            return rec
    return {}


def _apply_script_lane_facts(root: str, payload: dict, s2l: dict, base: dict, ptr: dict, extra: dict) -> None:
    inst, rem = extra["inst"], extra["rem"]
    s_fns = _d(payload.get("script_to_functions"))
    script_idx = None
    if not extra.get("disable_writeback_dedupe"):
        script_idx = _build_script_lane_index(base)
    for ident in _script_lane_cands(s2l, payload):
        sc_rel = _norm(ident.partition("::")[0])
        if _script_skipped(sc_rel, extra["drop_scripts"], root):
            continue
        if script_idx is not None:
            old = script_idx.get(_as_res(sc_rel), {})
        else:
            old = _old_script_lane_rec(base, _as_res(sc_rel))
        lines = merge_lines_for_record(old.get("lines"), s2l.get(ident), inst, rem)
        fns = _merge_functions_for(old.get("functions"), s_fns.get(ident), inst)
        csv_rels = sorted(_d(_d(extra["csv_by_script"]).get(sc_rel)).keys())
        opt = {"script": _as_res(sc_rel), "lines": lines, "functions": fns,
               "verdict": _s(_first(old.get("verdict"), "green")),
               "classification": old.get("classification"), "csv_read_rels": csv_rels}
        new_rec = _make_new_record(root, ls.LANE_SCRIPT, ls.ARM_GUT, _as_res(sc_rel), opt, extra)
        _store_built(root, _as_res(sc_rel), "script_heads", new_rec, base, ptr)


def _apply_gut_facts(root: str, payload: dict, base: dict, ptr: dict, extra: dict) -> None:
    s2l = {_s(k): _d(v) for k, v in _d(payload.get("script_to_lines")).items()}
    _apply_gut_method_facts(root, payload, base, ptr, extra)
    _apply_script_lane_facts(root, payload, s2l, base, ptr, extra)


# ───────────────── 5. Gherkin facts 写回 ─────────────────


def _build_feature_rel_index(root: str) -> dict:
    """§SPEC-074②：同一批写回里 features 磁盘摘要只算一次，返回
    ``{feature_key: rel}``；不再随特性记录数逐键重算读盘。"""
    return {k: rel for k, (rel, _sha) in
            map_facts.features_disk_sha256(Path(root)).items()}


def gherkin_csv_rels(extra, feature_rel):
    """§SPEC-060④：Gherkin 记录 csv_read_rels 取合并 by_script 中该 feature
    rel 的键集（不再硬编码空）。"""
    csv_bs = extra.get("csv_by_script", {})
    return sorted(csv_bs.get(feature_rel, {}).keys())


def _gherkin_opt(ident: str, old: dict, lines: dict, fns: list, v_entry: dict,
                 fpath: str, fk: str, extra: dict) -> dict:
    v_sel = v_entry if v_entry else {"verdict": None, "classification": old.get("classification")}
    script = ("res://" + fpath) if fpath else ident
    return {
        "script": script, "lines": lines, "functions": fns,
        "verdict": _s(_first(v_sel.get("verdict"), old.get("verdict"), "green")),
        "classification": v_sel.get("classification"), "verdict_script": v_entry.get("script"),
        "duration_s": _d(extra["durations"]).get(ident),
        "feature_key": fk, "feature_path": fpath, "csv_read_rels": sorted(gherkin_csv_rels(extra, fpath)),
    }


def _gherkin_cands(t2l: dict, verdicts: dict) -> list:
    return sorted({k for k in t2l if k.startswith("gherkin://")} |
                  {_s(k) for k in verdicts if _s(k).startswith("gherkin://")})


def _drop_gherkin_for_rerun_keys(rerun_keys: set, keep_idents: set, base: dict, ptr: dict,
                                rm_m: list, rm_s: list) -> None:
    if not rerun_keys:
        return
    for ident in list(base):
        key = map_facts.gherkin_feature_of(ident)
        if key in rerun_keys and ident not in keep_idents:
            _remove_ptr(ident, _d(base.get(ident)).get("lane"), ptr, rm_m, rm_s)
            base.pop(ident, None)


def _build_one_gherkin(root: str, ident: str, t2l: dict, verdicts: dict, fns_map: dict,
                       fmap: dict, old_base: dict, extra: dict) -> dict:
    fk = _s(map_facts.gherkin_feature_of(ident))
    fpath = _s(_first(fmap.get(fk), _d(extra.get("feature_rel_by_key")).get(fk)))
    old = _d(old_base.get(ident))
    lines = merge_lines_for_record(old.get("lines"), t2l.get(ident), extra["inst"], extra["rem"])
    fns = _merge_functions_for(old.get("functions"), fns_map.get(ident), extra["inst"])
    opt = _gherkin_opt(ident, old, lines, fns, _d(verdicts.get(ident)), fpath, fk, extra)
    return _make_new_record(root, ls.LANE_TEST, ls.ARM_GHERKIN, ident, opt, extra)


def _apply_gherkin_facts(root: str, payload: dict, base: dict, ptr: dict, extra: dict,
                         rm_m: list, rm_s: list) -> None:
    t2l = {_s(k): _d(v) for k, v in _d(payload.get("test_to_lines")).items()}
    verdicts = _d(payload.get("verdicts"))
    fmap = {_s(k): _s(v) for k, v in _d(payload.get("feature_rels")).items()}
    fns_map = _d(payload.get("test_to_functions"))
    if "feature_rel_by_key" not in extra:
        extra["feature_rel_by_key"] = _build_feature_rel_index(root)
    for ident in _gherkin_cands(t2l, verdicts):
        new_rec = _build_one_gherkin(root, ident, t2l, verdicts, fns_map, fmap, base, extra)
        _store_built(root, ident, "method_heads", new_rec, base, ptr)
    rerun_keys = {_s(k) for k in _l(payload.get("feature_keys"))}
    keep = set(ptr["method_heads"])
    _drop_gherkin_for_rerun_keys(rerun_keys, keep, base, ptr, rm_m, rm_s)


# ───────────────── 6. heads 簿记组装与一次短锁提交 ─────────────────


def _file_identities_map(gd_index: dict) -> dict:
    out = {}
    for _k, info in _d(_d(gd_index).get("files")).items():
        inf = _d(info)
        rel = _norm(inf.get("res"))
        if rel:
            out[rel] = {"path": inf.get("res"), "class_name": inf.get("class_name"),
                        "stem": inf.get("stem"), "autoload": inf.get("autoload")}
    return out


def _measured_union_by_rel(t2l: dict) -> dict:
    out: dict = {}
    for by_rel in _d(t2l).values():
        for r, vals in _d(by_rel).items():
            out.setdefault(_s(r), []).extend(_l(vals))
    return out


def _nonempty_list(v) -> bool:
    return isinstance(v, list) and bool(v)


def _instrumentable_for(root: str, rel: str, union_measured: list, fallback_old) -> list:
    surf = toolchain_face.surface_lines_for_rel(root, rel)
    if isinstance(surf, list):
        return _int_sorted(surf)
    if _nonempty_list(fallback_old):
        return _int_sorted(fallback_old)
    return _int_sorted(union_measured) or [2]


def _merged_instrumentable(root: str, old_inst: dict, target_files: list, inst_set: set, rem: set, t2l: dict) -> dict:
    union = _measured_union_by_rel(t2l)
    out = {k: v for k, v in _d(old_inst).items() if k not in rem}
    for rel in sorted(set(target_files)):
        if rel in out and rel not in inst_set:
            continue
        out[rel] = _instrumentable_for(root, rel, _l(union.get(rel)), out.get(rel))
    return out


def _keep_tf_rel(rel: str, gut_exec_rels: set, recorded: set, old_tf: dict, cur_sha: str) -> bool:
    # GUT 无记录脚本：仅保留上轮 tests_face 已与盘同 sha 的既有豁免（不新增豁免 → 不洗白新缺记录）；
    # 有记录脚本与非 GUT helper/mock 行刷新现 sha（记录本身由 record_mismatches 独立校验）。
    if rel not in gut_exec_rels or rel in recorded:
        return True
    return old_tf.get(rel) == cur_sha


def _non_whitewash_tests_face(root: str, final_mh: dict, final_sh: dict,
                              gut_exec_rels: set, old_tf: dict) -> dict:
    recorded = {_s(k).partition("::")[0].removeprefix("res://") for k in final_mh}
    recorded |= {_s(k).removeprefix("res://") for k in final_sh}
    cur = map_facts.current_tests_face(root)
    return {rel: sha for rel, sha in cur.items()
            if _keep_tf_rel(rel, gut_exec_rels, recorded, old_tf, sha)}


def _pairs_count(t2l: dict) -> int:
    return sum(len(v) for v in _d(t2l).values() if isinstance(v, dict))


def _arm_state_entry(bundles: int, pairs: int, le_ev: dict) -> dict:
    ev = _d(le_ev)
    return {
        "state": "valid", "invalid_reason": None, "invalid_evidence": None,
        "partial": False, "excluded_tests": [], "bundles": int(bundles),
        "pairs": int(pairs), "probes_fired": int(ev.get("probes_fired") or 0),
        "vacuous": bool(ev.get("vacuous")),
    }


def _update_feature_shas(fshas: dict, root: str, facts_gh: dict, t2l: dict) -> None:
    fkeys = {_s(k) for k in _l(facts_gh.get("feature_keys"))}
    disk = map_facts.features_disk_sha256(Path(root))
    for k in sorted(fkeys):
        if k in disk:
            fshas[k] = disk[k][1]


def _arms_and_feature_meta(root: str, old_meta: dict, facts_gut, facts_gh, ptr: dict) -> tuple:
    states = dict(_d(old_meta.get("arms_state")))
    fshas = dict(_d(old_meta.get("feature_sha256")))
    if isinstance(facts_gut, dict) and facts_gut.get("probe_measured"):
        le_ev = _d(facts_gut.get("leg_evidence"))
        states[ls.ARM_GUT] = _arm_state_entry(
            int(le_ev.get("bundles") or 0), _pairs_count(facts_gut.get("test_to_lines")), le_ev)
    if isinstance(facts_gh, dict):
        le_ev = _d(facts_gh.get("leg_evidence"))
        f_t2l = _d(facts_gh.get("test_to_lines"))
        states[ls.ARM_GHERKIN] = _arm_state_entry(
            int(le_ev.get("bundles") or 1), _pairs_count(f_t2l), le_ev)
        _update_feature_shas(fshas, root, facts_gh, f_t2l)
    return states, fshas


def _final_pointer_sets(heads_before: dict, ptr: dict, rm_m: list, rm_s: list) -> tuple:
    mh = dict(_d(heads_before.get("method_heads")))
    mh.update(ptr["method_heads"])
    for i in rm_m:
        mh.pop(i, None)
    sh = dict(_d(heads_before.get("script_heads")))
    sh.update(ptr["script_heads"])
    for i in rm_s:
        sh.pop(i, None)
    return mh, sh


def _build_meta_updates(tf_map: dict, fshas: dict,
                        states: dict, facts_gut, old_inc: dict) -> dict:
    out = {
        "file_sha256": tf_map, "tests_face": {}, "arms_state": states,
        "feature_sha256": fshas,
    }
    inc_meta = dict(old_inc)
    if isinstance(facts_gut, dict) and facts_gut.get("arm_exec_s"):
        inc_meta["arm_exec_s"] = facts_gut.get("arm_exec_s")
    if inc_meta:
        out["increment"] = inc_meta
    return out


def _has_csv_work(csv_log_path, csv_entries, csv_reps, tables, rem_csv) -> bool:
    return any((csv_log_path, csv_entries, csv_reps, tables, rem_csv))


def _csv_doc_for_ingest(root: str, csv_log_path, csv_entries, csv_reps, tables, rem_csv) -> dict:
    if not _has_csv_work(csv_log_path, csv_entries, csv_reps, tables, rem_csv):
        return lcsv.load_csv_reads(root)
    return harvest_csv_read_log(root, csv_log_path, entries=csv_entries,
                                replace_scripts=sorted(csv_reps),
                                tables=tables, remove_csv_rels=sorted(rem_csv))


def _writeback_extra(root: str, inst: set, rem: set, drop_scripts: set, target_files: list,
                     gd_index: dict, env_subkey_provider, csv_doc: dict, facts_gut, facts_gh) -> dict:
    durs = dict(_d(_d(facts_gut).get("durations")))
    durs.update(_d(_d(facts_gh).get("durations")))
    return {
        "inst": inst, "rem": rem, "drop_scripts": drop_scripts,
        "target_files": target_files, "decl_deps": ls.load_decl_deps(root),
        "env_provider": _shared_env_memo(env_subkey_provider),
        "gd_index": gd_index, "sha_cache": {},
        "csv_by_script": _d(csv_doc.get("by_script")), "durations": durs,
    }


def _norm_rel_set(items) -> set:
    return {_norm(r) for r in _l(items)}


def _removed_csv_set(rem: set) -> set:
    return {r for r in rem if r.lower().endswith(".csv")}


def ingest_probe_facts(project_root, facts, *, instrumented_rels=(), removed_rels=(),
                       dropped_scripts=(), csv_log_path=None, csv_entries=None,
                       changed_csv_rels=(), csv_replace_scripts=None,
                       env_subkey_provider=None, t_start=None,
                       timeout_s=600, removed_out=None,
                       loaded_records=None, disable_dedupe=False) -> dict:
    """探针 facts 写回账本并一次短锁提交 heads/meta/表项，返回合并后的 `heads`。"""
    root = _s(Path(project_root).resolve())
    inst = _norm_rel_set(instrumented_rels)
    rem = _norm_rel_set(removed_rels)
    drop_scripts = _norm_rel_set(dropped_scripts)
    csv_reps = _norm_rel_set(csv_replace_scripts) | drop_scripts
    rem_csv = _removed_csv_set(rem)
    tables = _changed_csv_snapshots(root, changed_csv_rels)
    csv_doc = _csv_doc_for_ingest(root, csv_log_path, csv_entries, csv_reps, tables, rem_csv)
    heads_before = ls.read_heads(root) or {}
    shared_records = None
    if loaded_records is not None:
        load_heads, load_list = loaded_records
        if load_heads == heads_before:
            shared_records = load_list
    base, ptr, rm_m, rm_s = {}, {"method_heads": {}, "script_heads": {}}, [], []
    # SEE-1825 实现批 A：批量发布——所有对象 tmp 先落盘，一次同步屏障后
    # 在本 with 退出时原子发布；heads 替换（_commit_heads）在发布完成后。
    with ls.deferred_publish(root):
        _prepare_base_records(root, rem, drop_scripts, base, ptr, rm_m, rm_s,
                              records=shared_records)
        target_files = sorted(toolchain_face.production_gd_universe(root))
        gd_index = gdself.build_index(root)
        f = _d(facts)
        facts_gut, facts_gh = f.get("gut"), f.get("gherkin")
        extra = _writeback_extra(root, inst, rem, drop_scripts, target_files, gd_index,
                                 env_subkey_provider, csv_doc, facts_gut, facts_gh)
        extra["disable_writeback_dedupe"] = disable_dedupe
        extra["batch_cache"] = None if disable_dedupe else {}
        if isinstance(facts_gut, dict):
            _apply_gut_facts(root, facts_gut, base, ptr, extra)
        if isinstance(facts_gh, dict):
            _apply_gherkin_facts(root, facts_gh, base, ptr, extra, rm_m, rm_s)
        # §SPEC-064：确认跑完脚本的已不存在旧身份随事实剔除（未重跑/未确认不连坐）
        removed_ids = prune_stale_gut_identities(facts_gut, base, ptr, rm_m, rm_s)
    if removed_out is not None:
        removed_out.extend(removed_ids)
    return _commit_heads(root, heads_before, ptr, rm_m, rm_s, target_files, inst, rem,
                         t2l_all(facts_gut), facts_gut, facts_gh, gd_index)


def t2l_all(facts_gut) -> dict:
    return _d(_d(facts_gut).get("test_to_lines")) if isinstance(facts_gut, dict) else {}


def _commit_heads(root: str, heads_before: dict, ptr: dict, rm_m: list, rm_s: list,
                  target_files: list, inst: set, rem: set, t2l_g: dict,
                  facts_gut, facts_gh, gd_index: dict) -> dict:
    merged_inst = _merged_instrumentable(root, _d(heads_before.get("instrumentable_lines")),
                                         target_files, inst, rem, t2l_g)
    fi_new = _file_identities_map(gd_index)
    rm_files = sorted(rem | (set(_d(heads_before.get("file_identities"))) - set(fi_new)))
    final_mh, final_sh = _final_pointer_sets(heads_before, ptr, rm_m, rm_s)
    gut_exec_rels = {_norm(r) for r in toolchain_face.gut_test_scripts(root)}
    states, fshas = _arms_and_feature_meta(root, _d(heads_before.get("meta")), facts_gut, facts_gh, ptr)
    tf_shas = {rel: sha256_file(Path(root) / rel) for rel in target_files if (Path(root) / rel).is_file()}
    meta_updates = _build_meta_updates(tf_shas, fshas, states, facts_gut,
                                       _d(_d(heads_before.get("meta")).get("increment")))
    meta_updates["tests_face"] = _non_whitewash_tests_face(
        root, final_mh, final_sh, gut_exec_rels, _d(_d(heads_before.get("meta")).get("tests_face")))
    return ls.merge_heads(root, {
        "method_heads": ptr["method_heads"], "script_heads": ptr["script_heads"],
        "remove_methods": sorted(set(rm_m)), "remove_scripts": sorted(set(rm_s)),
        "file_identities": fi_new, "target_files": target_files,
        "instrumentable_lines": merged_inst, "meta": meta_updates,
        "remove_files": rm_files,
    })
