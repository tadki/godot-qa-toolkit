"""SEE-1805 §SPEC-005：旧图投影与「fresh 才导出」自守。

``project_tables``/``project_legacy_doc``：账本当前指针记录（仅
``source=probe`` 且有效臂）→ 现行派生结果逐表相等的兼容图；
``export_legacy_map``：账本记录不新鲜时返回 None 且绝不写盘（R3 第 3
点自守），新鲜时同目录 tmp+fsync+``os.replace`` 原子导出。

依赖：ledger_store / ledger_key / map_facts / map_source（单向链：
ledger_store → ledger_key → ledger_projection；不回指 map_status /
map_read / map_contract，模块级依赖严格单向无环）。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_store as ls

_EMPTY_ARM = {
    "tests": 0, "scripts": 0, "files": 0, "pairs": 0, "script_pairs": 0,
    "function_pairs": 0, "line_pairs": 0, "script_line_pairs": 0,
    "test_to_files": {}, "test_to_functions": {}, "script_to_files": {},
    "script_to_functions": {}, "file_to_tests": {}, "file_to_scripts": {},
    "test_to_lines": {}, "script_to_lines": {}, "line_to_tests": {},
}


def _get(doc, key):
    """缺安全读取（不设默认）：``(doc or {}).get(key)``。"""
    return (doc or {}).get(key)


def _of(doc, key) -> dict:
    """缺安全字典读取：``(doc or {}).get(key) or {}``。"""
    return _get(doc, key) or {}


def _seq(doc, key) -> tuple:
    """缺安全序列读取：``(doc or {}).get(key) or ()``。"""
    return _get(doc, key) or ()


def _arm_of_record(rec, states) -> "str | None":
    """probe、臂归属合法、所在臂显式 valid → 臂名；否则 None。"""
    if rec.get("source") != ls.PROBE_SOURCE:
        return None
    arm = str(rec.get("arm") or "")
    if arm not in (ls.ARM_GUT, ls.ARM_GHERKIN):
        return None
    state = states.get(arm)
    if state and state.get("state") != "valid":
        return None
    return arm


def _red_record(rec) -> bool:
    """LOW-4：判定表宇宙是方法身份——test 车道红记录进判定清单。"""
    return rec.get("verdict") == "red" and rec.get("lane") == ls.LANE_TEST


def _record_lines(rec, slot, lane, ident):
    """行事实并集入槽（空 values 跳过）。"""
    for rel, values in sorted(_of(rec, "lines").items()):
        if not values:
            continue
        cur = slot[lane].setdefault(ident, {}).setdefault(rel, [])
        slot[lane][ident][rel] = sorted(set(cur) | set(values))


def _record_functions(rec, slot, fns, ident):
    """函数视图并集入槽。"""
    if rec.get("functions"):
        slot[fns][ident] = sorted(
            set(slot[fns].get(ident) or ()) | set(rec["functions"]))


def _record_facts(rec, slot):
    """单记录行事实/函数视图按车道入槽。"""
    is_test = rec.get("lane") == ls.LANE_TEST
    ident = str(rec.get("identity"))
    lane = "test_to_lines" if is_test else "script_to_lines"
    fns = "test_to_functions" if is_test else "script_to_functions"
    _record_lines(rec, slot, lane, ident)
    _record_functions(rec, slot, fns, ident)


def _collect(root: str, *, heads=None, records=None) -> "dict | None":
    """单遍聚合当前指针记录（仅 probe、非显式 invalid 臂）→ {arm: 行事实
    + 函数视图} ∪ red 记录清单；无 heads → None。``meta.arms_state``
    缺席（裸 ``put_records`` 种子）＝无 invalid 声明 → 臂入投影；显式
    ``state != "valid"`` 才剔（§SPEC-015 invalid 臂边不出场）。
    当前停用的 Gherkin 臂按 disabled 同形（无边、判定不出场）。
    ``heads``/``records`` 可传入同一次装载结果（不重复 read_object）。"""
    if heads is None:
        heads = ls.read_heads(root)
    if heads is None:
        return None
    states = _of(_of(heads, "meta"), "arms_state")
    tables: dict = {}
    reds: "list[dict]" = []
    recs = ls.current_records(root) if records is None else records
    from godot_qa_toolkit.attrmap.ledger_evidence import gherkin_paused

    if gherkin_paused() and (
            ls.ARM_GHERKIN in states
            or any(str(r.get("arm")) == ls.ARM_GHERKIN for r in recs)):
        states = dict(states)
        states[ls.ARM_GHERKIN] = {
            "state": "disabled", "invalid_reason": None,
            "invalid_evidence": None, "partial": False,
            "excluded_tests": [], "bundles": 0, "pairs": 0,
            "probes_fired": 0, "vacuous": False}
    for rec in recs:
        arm = _arm_of_record(rec, states)
        if arm is None:
            continue
        if _red_record(rec):
            # LOW-4：判定表宇宙是方法身份——夹具窗口记录不携带判定
            reds.append(rec)
        slot = tables.setdefault(arm, {
            "test_to_lines": {}, "script_to_lines": {},
            "test_to_functions": {}, "script_to_functions": {}})
        _record_facts(rec, slot)
    return {"tables": tables, "reds": reds, "states": states}


def _file_views(test_to_files, script_to_files):
    """file 反查视图（行事实键的文件清单）。"""
    file_to_tests: dict = {}
    file_to_scripts: dict = {}
    for ident, rels in test_to_files.items():
        for rel in rels:
            file_to_tests.setdefault(rel, []).append(ident)
    for ident, rels in script_to_files.items():
        for rel in rels:
            file_to_scripts.setdefault(rel, []).append(ident)
    return file_to_tests, file_to_scripts


def _line_to_tests(t2l):
    """``line_to_tests`` 只由 ``test_to_lines`` 反查（行键 str 形态）。"""
    line_to_tests: dict = {}
    for ident, by_rel in t2l.items():
        for rel, values in by_rel.items():
            slot = line_to_tests.setdefault(rel, {})
            for ln in values:
                bucket = slot.setdefault(str(ln), [])
                if ident not in bucket:
                    bucket.append(ident)
    return line_to_tests


def _sorted_line_tables(t2l, s2l):
    """行表排序化（与现行派生逐键同形）。"""
    return {k: {r: sorted(v) for r, v in sorted(d.items())}
            for k, d in sorted(t2l.items())}, \
        {k: {r: sorted(v) for r, v in sorted(d.items())}
         for k, d in sorted(s2l.items())}


def _pairs_counts(test_to_files, script_to_files, t2f, t2l, s2l) -> dict:
    """计数五键（键序与现行派生一致）。"""
    return {
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in t2f.values()),
        "line_pairs": sum(len(v) for d in t2l.values()
                          for v in d.values()),
        "script_line_pairs": sum(len(v) for d in s2l.values()
                                 for v in d.values()),
    }


def _derive_arm_views(t2l: dict, s2l: dict, t2f: dict, s2f: dict) -> dict:
    """现行派生单源口径（与全量/增量 ``_merge_arm`` 同语义）：file 视图
    = 行事实键的文件清单；函数视图由记录承载；``line_to_tests`` 只由
    ``test_to_lines`` 反查（行键 str 形态）。"""
    test_to_files = {i: sorted(d) for i, d in t2l.items()}
    script_to_files = {i: sorted(d) for i, d in s2l.items()}
    file_to_tests, file_to_scripts = _file_views(test_to_files,
                                                 script_to_files)
    line_to_tests = _line_to_tests(t2l)
    test_to_lines, script_to_lines = _sorted_line_tables(t2l, s2l)
    return {
        "tests": len(test_to_files),
        "scripts": len(script_to_files),
        "files": len(file_to_tests),
        **_pairs_counts(test_to_files, script_to_files, t2f, t2l, s2l),
        "test_to_files": test_to_files,
        "test_to_functions": dict(t2f),
        "script_to_files": script_to_files,
        "script_to_functions": dict(s2f),
        "file_to_tests": {k: sorted(v)
                          for k, v in sorted(file_to_tests.items())},
        "file_to_scripts": {k: sorted(v)
                            for k, v in sorted(file_to_scripts.items())},
        "test_to_lines": test_to_lines,
        "script_to_lines": script_to_lines,
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in sorted(by_line.items())}
                          for rel, by_line in sorted(line_to_tests.items())},
    }


def _feature_to_lines(t2l):
    """feature → rel → 行值集合。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    feature_to_lines: dict = {}
    for ident, by_rel in t2l.items():
        key = gherkin_feature_of(ident)
        if key is None:
            continue
        slot = feature_to_lines.setdefault(key, {})
        for rel, values in by_rel.items():
            slot.setdefault(rel, set()).update(values)
    return feature_to_lines


def _line_to_features(feature_to_lines):
    """rel → 行 → feature 键集合。"""
    line_to_features: dict = {}
    for key, by_rel in feature_to_lines.items():
        for rel, values in by_rel.items():
            lslot = line_to_features.setdefault(rel, {})
            for ln in values:
                lslot.setdefault(str(ln), set()).add(key)
    return line_to_features


def _gherkin_views(t2l: dict) -> dict:
    """feature/scenario 两级反查视图（现行 ``_gherkin_views`` 同语义）。"""
    feature_to_lines = _feature_to_lines(t2l)
    line_to_features = _line_to_features(feature_to_lines)
    return {
        "feature_to_lines": {k: {r: sorted(v) for r, v in sorted(d.items())}
                             for k, d in sorted(feature_to_lines.items())},
        "line_to_features": {rel: {str(ln): sorted(keys)
                                   for ln, keys in sorted(by_line.items())}
                             for rel, by_line in
                             sorted(line_to_features.items())},
    }


def project_tables(root: str) -> "dict | None":
    """行事实聚合视图（兼容消费面）：{arm: {各表}}；空账本返回 None。"""
    collected = _collect(root)
    if collected is None or not collected["tables"]:
        return None
    return collected["tables"]


def _verdict_table(collected: dict) -> dict:
    """判定表：universe = 有效臂 ``test_to_lines`` 键并集（0 行绿不在
    内）；red 形状 ``{verdict, classification, script}``；red raw 键
    （不在行事实宇宙）如实记红。"""
    out: dict = {}
    universe: set = set()
    for arm_tables in collected["tables"].values():
        universe.update(_of(arm_tables, "test_to_lines"))
    for ident in sorted(universe):
        out[ident] = {"verdict": "green"}
    for rec in collected["reds"]:
        ident = str(rec.get("identity"))
        entry = {"verdict": "red",
                 "classification": rec.get("classification") or "new"}
        if rec.get("verdict_script"):
            entry["script"] = rec.get("verdict_script")
        out[ident] = entry
    return out


def _arm_addons(arm, arm_dict, meta, arm_tables) -> None:
    """臂级附加键：GUT ``unattributed_files``（§SPEC-020：从 heads meta
    补齐，缺席按引擎形态出空表）、Gherkin 两级反查视图。"""
    if arm == ls.ARM_GUT:
        arm_dict["unattributed_files"] = list(_seq(meta,
                                                   "unattributed_files"))
    if arm == ls.ARM_GHERKIN:
        arm_dict.update(_gherkin_views(_of(arm_tables, "test_to_lines")))


def _project_arm(arm, state, collected, meta, states) -> "dict | None":
    """单臂投影：Gherkin disabled 占位出 ``{}``、无 state 缺席、非 valid
    剔；GUT 补 ``unattributed_files``、Gherkin 补两级反查视图；
    ``arms_state.pairs`` 更新为投影值。"""
    if arm == ls.ARM_GHERKIN:
        # SEE-1813 §SPEC-020：与引擎 `_arms_attr_raw` 同形——disabled
        # 占位臂出空字典 {}；invalid 与无 state（无臂）缺席。
        if not state:
            return None
        if state.get("state") == "disabled":
            return {}
    if state and state.get("state") != "valid":
        return None
    arm_tables = _of(collected["tables"], arm)
    arm_dict = dict(_EMPTY_ARM)
    arm_dict.update(_derive_arm_views(
        _of(arm_tables, "test_to_lines"),
        _of(arm_tables, "script_to_lines"),
        _of(arm_tables, "test_to_functions"),
        _of(arm_tables, "script_to_functions")))
    _arm_addons(arm, arm_dict, meta, arm_tables)
    arms_state = dict(state) if state else {
        "state": "valid", "bundles": 0, "probes_fired": 0, "vacuous": False}
    arms_state["pairs"] = arm_dict["pairs"]
    states[arm] = arms_state
    return arm_dict


def _project_increment(meta, heads) -> "dict | None":
    """LOW-6：仅迁移/增量写回（meta.increment 在场）输出增量块——全量
    产物无 increment 键，投影不再伪造过期增量块。"""
    inc_meta = meta.get("increment")
    if not isinstance(inc_meta, dict):
        return None
    increment = dict(inc_meta)
    increment["increments_since_full"] = int(
        _of(heads, "calibration").get("increments_since_full")
        or inc_meta.get("increments_since_full") or 0)
    increment["gherkin_dropped_features"] = sorted(
        _seq(inc_meta, "gherkin_dropped_features"))
    return increment


def _causal(meta) -> dict:
    """causal 缺省形态（引擎图同款 ``{"enabled": False}``）。"""
    return _get(meta, "causal") or {"enabled": False}


def _first_seq(heads, meta, key) -> tuple:
    """heads 优先、meta 兜底的序列读取。"""
    return heads.get(key) or meta.get(key) or ()


def _first_of(heads, meta, key) -> dict:
    """heads 优先、meta 兜底的字典读取。"""
    return heads.get(key) or meta.get(key) or {}


def _set_meta_if_present(doc, meta, key) -> None:
    """meta 键在场才入 doc（缺席键不伪造）。"""
    val = _get(meta, key)
    if val is not None:
        doc[key] = val


def _current_self_check(project_root: str) -> dict:
    """导出快照的自检字段现值（只描述导出文件，不触碰账本记录）。"""
    from pathlib import Path

    from godot_qa_toolkit import digest
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.map_facts import current_tests_face, features_disk_sha256

    root = Path(project_root).resolve()
    root_s = str(root)
    pristine = toolchain_face.fresh_recipe_hash(root_s)
    report = toolchain_face.current_report_recipe_hash(root_s)
    production: dict = {}
    for rel in toolchain_face.production_content_files(root_s):
        path = root / rel
        if path.is_file():
            production[str(rel)] = digest.sha256_file(path)
    return {
        "report_recipe_hash": report,
        "recipe_hash_pristine": pristine,
        "recipe_buildable": pristine is not None,
        "file_sha256": {rel: sha for rel, sha in production.items()
                        if rel.endswith(".gd")},
        "production_content_sha256": production,
        "tests_face": current_tests_face(root_s),
        "feature_sha256": {k: sha for k, (_rel, sha)
                           in features_disk_sha256(root).items()},
    }


def project_legacy_doc(project_root: str, *, align: bool = True,
                       heads=None, records=None) -> "dict | None":
    """账本 → 兼容旧图（schema/臂/判定/快照面/视图全部重建）；空账本
    （无 heads）返回 None。``arms_state.pairs`` 更新为投影值，
    ``increment`` 回填 ``increments_since_full`` 与
    ``gherkin_dropped_features``；``align``（默认）把自检字段写成当前
    现值且不触碰记录。``heads``/``records`` 可复用同一次装载结果。"""
    collected = _collect(project_root, heads=heads, records=records)
    if collected is None:
        return None
    if heads is None:
        heads = ls.read_heads(project_root)
    meta = _of(heads, "meta").copy()
    states = dict(collected["states"])
    arms: dict = {}
    for arm in (ls.ARM_GUT, ls.ARM_GHERKIN):
        arm_dict = _project_arm(arm, states.get(arm), collected, meta,
                                states)
        if arm_dict is not None:
            arms[arm] = arm_dict
    if not arms:
        return None
    doc = {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": meta.get("report_recipe_hash"),
        "recipe_hash_pristine": meta.get("recipe_hash_pristine"),
        "recipe_buildable": meta.get("recipe_buildable"),
        "project_root": str(Path(project_root).resolve()),
        "identity": "res://script::test_name",
        "causal": _causal(meta),
        "file_sha256": dict(_of(meta, "file_sha256")),
        "target_files": sorted(_first_seq(heads, meta, "target_files")),
        "tests_face": dict(_of(meta, "tests_face")),
        "instrumentable_lines": dict(
            _first_of(heads, meta, "instrumentable_lines")),
        "production_content_sha256": dict(
            _of(meta, "production_content_sha256")),
        "feature_sha256": dict(_of(meta, "feature_sha256")),
        "arms": arms,
        "arms_state": states,
        "test_verdicts": _verdict_table(collected),
        "identity_collisions": list(_seq(meta, "identity_collisions")),
        "notes": list(_seq(meta, "notes")),
    }
    if align:
        doc.update(_current_self_check(project_root))
    if _get(meta, "baseline_failures_meta") is not None:
        # SEE-1813 §SPEC-020：顶层基线失败元数据从 heads meta 补齐。
        doc["baseline_failures_meta"] = meta["baseline_failures_meta"]
    increment = _project_increment(meta, heads)
    if increment is not None:
        doc["increment"] = increment
    _set_meta_if_present(doc, meta, "gherkin_scenarios")
    _set_meta_if_present(doc, meta, "gherkin_unmapped_identities")
    return doc


def _export_matches(target: Path, doc: dict) -> bool:
    if not target.is_file():
        return False
    try:
        return json.loads(target.read_text(encoding="utf-8")) == doc
    except (OSError, ValueError):
        return False


def _write_export_map(target: Path, doc: dict) -> str:
    from godot_qa_toolkit.attrmap.map_source import _ensure_map_dir_self_ignored

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent),
                               prefix=".ledger-export.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(target))
        _ensure_map_dir_self_ignored(str(target))
        return str(target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def export_legacy_map(project_root: str) -> "str | None":
    """逐记录 fresh + 视图契约通过才导出（快照自守）：先 ``records_state``
    自守，再投影当前对齐字段并过 ``check_view_contract``；已有导出与候选
    逐 JSON 相等时零写盘（已对齐不重写）。"""
    from godot_qa_toolkit.map_error_types import BaselineSourceError
    from godot_qa_toolkit.attrmap.ledger_gate import records_state
    from godot_qa_toolkit.attrmap.map_source import default_map_path
    from godot_qa_toolkit.attrmap.map_view import check_view_contract

    root = str(Path(project_root).resolve())
    if not records_state(root)["fresh"]:
        return None
    doc = project_legacy_doc(root)
    if not isinstance(doc, dict) or \
            not isinstance(_of(doc, "arms").get(ls.ARM_GUT), dict):
        return None
    try:
        check_view_contract(doc)
    except BaselineSourceError:
        return None
    target = Path(default_map_path(root))
    if _export_matches(target, doc):
        return str(target)
    return _write_export_map(target, doc)
