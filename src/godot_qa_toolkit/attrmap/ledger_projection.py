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

from . import ledger_store as ls

_EMPTY_ARM = {
    "tests": 0, "scripts": 0, "files": 0, "pairs": 0, "script_pairs": 0,
    "function_pairs": 0, "line_pairs": 0, "script_line_pairs": 0,
    "test_to_files": {}, "test_to_functions": {}, "script_to_files": {},
    "script_to_functions": {}, "file_to_tests": {}, "file_to_scripts": {},
    "test_to_lines": {}, "script_to_lines": {}, "line_to_tests": {},
}


def _collect(root: str) -> "dict | None":
    """单遍聚合当前指针记录（仅 probe、非显式 invalid 臂）→ {arm: 行事实
    + 函数视图} ∪ red 记录清单；无 heads → None。``meta.arms_state``
    缺席（裸 ``put_records`` 种子）＝无 invalid 声明 → 臂入投影；显式
    ``state != "valid"`` 才剔（§SPEC-015 invalid 臂边不出场）。"""
    heads = ls.read_heads(root)
    if heads is None:
        return None
    states = (heads.get("meta") or {}).get("arms_state") or {}
    tables: dict = {}
    reds: "list[dict]" = []
    for rec in ls.current_records(root):
        if rec.get("source") != ls.PROBE_SOURCE:
            continue
        arm = str(rec.get("arm") or "")
        if arm not in (ls.ARM_GUT, ls.ARM_GHERKIN):
            continue
        state = states.get(arm)
        if state and state.get("state") != "valid":
            continue
        if rec.get("verdict") == "red" and rec.get("lane") == ls.LANE_TEST:
            # LOW-4：判定表宇宙是方法身份——夹具窗口记录不携带判定
            reds.append(rec)
        slot = tables.setdefault(arm, {
            "test_to_lines": {}, "script_to_lines": {},
            "test_to_functions": {}, "script_to_functions": {}})
        is_test = rec.get("lane") == ls.LANE_TEST
        lane = "test_to_lines" if is_test else "script_to_lines"
        fns = "test_to_functions" if is_test else "script_to_functions"
        ident = str(rec.get("identity"))
        for rel, values in sorted((rec.get("lines") or {}).items()):
            if not values:
                continue
            cur = slot[lane].setdefault(ident, {}).setdefault(rel, [])
            slot[lane][ident][rel] = sorted(set(cur) | set(values))
        if rec.get("functions"):
            slot[fns][ident] = sorted(
                set(slot[fns].get(ident) or ()) | set(rec["functions"]))
    return {"tables": tables, "reds": reds, "states": states}


def _derive_arm_views(t2l: dict, s2l: dict, t2f: dict, s2f: dict) -> dict:
    """现行派生单源口径（与全量/增量 ``_merge_arm`` 同语义）：file 视图
    = 行事实键的文件清单；函数视图由记录承载；``line_to_tests`` 只由
    ``test_to_lines`` 反查（行键 str 形态）。"""
    test_to_files = {i: sorted(d) for i, d in t2l.items()}
    script_to_files = {i: sorted(d) for i, d in s2l.items()}
    file_to_tests: dict = {}
    file_to_scripts: dict = {}
    for ident, rels in test_to_files.items():
        for rel in rels:
            file_to_tests.setdefault(rel, []).append(ident)
    for ident, rels in script_to_files.items():
        for rel in rels:
            file_to_scripts.setdefault(rel, []).append(ident)
    line_to_tests: dict = {}
    for ident, by_rel in t2l.items():
        for rel, values in by_rel.items():
            slot = line_to_tests.setdefault(rel, {})
            for ln in values:
                bucket = slot.setdefault(str(ln), [])
                if ident not in bucket:
                    bucket.append(ident)
    return {
        "tests": len(test_to_files),
        "scripts": len(script_to_files),
        "files": len(file_to_tests),
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in t2f.values()),
        "line_pairs": sum(len(v) for d in t2l.values()
                          for v in d.values()),
        "script_line_pairs": sum(len(v) for d in s2l.values()
                                 for v in d.values()),
        "test_to_files": test_to_files,
        "test_to_functions": dict(t2f),
        "script_to_files": script_to_files,
        "script_to_functions": dict(s2f),
        "file_to_tests": {k: sorted(v)
                          for k, v in sorted(file_to_tests.items())},
        "file_to_scripts": {k: sorted(v)
                            for k, v in sorted(file_to_scripts.items())},
        "test_to_lines": {k: {r: sorted(v) for r, v in sorted(d.items())}
                          for k, d in sorted(t2l.items())},
        "script_to_lines": {k: {r: sorted(v) for r, v in sorted(d.items())}
                            for k, d in sorted(s2l.items())},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in sorted(by_line.items())}
                          for rel, by_line in sorted(line_to_tests.items())},
    }


def _gherkin_views(t2l: dict) -> dict:
    """feature/scenario 两级反查视图（现行 ``_gherkin_views`` 同语义）。"""
    from ..map_facts import gherkin_feature_of

    feature_to_lines: dict = {}
    for ident, by_rel in t2l.items():
        key = gherkin_feature_of(ident)
        if key is None:
            continue
        slot = feature_to_lines.setdefault(key, {})
        for rel, values in by_rel.items():
            slot.setdefault(rel, set()).update(values)
    line_to_features: dict = {}
    for key, by_rel in feature_to_lines.items():
        for rel, values in by_rel.items():
            lslot = line_to_features.setdefault(rel, {})
            for ln in values:
                lslot.setdefault(str(ln), set()).add(key)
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
        universe.update(arm_tables.get("test_to_lines") or {})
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


def project_legacy_doc(project_root: str) -> "dict | None":
    """账本 → 兼容旧图（schema/臂/判定/快照面/视图全部重建）；空账本
    （无 heads）返回 None。``arms_state.pairs`` 更新为投影值，
    ``increment`` 回填 ``increments_since_full`` 与
    ``gherkin_dropped_features``。"""
    collected = _collect(project_root)
    if collected is None:
        return None
    heads = ls.read_heads(project_root)
    meta = (heads.get("meta") or {}).copy()
    states = dict(collected["states"])
    arms: dict = {}
    for arm in (ls.ARM_GUT, ls.ARM_GHERKIN):
        state = states.get(arm) or {}
        if arm == ls.ARM_GHERKIN:
            # SEE-1813 §SPEC-020：与引擎 `_arms_attr_raw` 同形——disabled
            # 占位臂出空字典 {}；invalid 与无 state（无臂）缺席。
            if not state:
                continue
            if state.get("state") == "disabled":
                arms[arm] = {}
                continue
        if state and state.get("state") != "valid":
            continue
        arm_tables = collected["tables"].get(arm) or {}
        arm_dict = dict(_EMPTY_ARM)
        arm_dict.update(_derive_arm_views(
            arm_tables.get("test_to_lines") or {},
            arm_tables.get("script_to_lines") or {},
            arm_tables.get("test_to_functions") or {},
            arm_tables.get("script_to_functions") or {}))
        if arm == ls.ARM_GUT:
            # SEE-1813 §SPEC-020：未归属名单从 heads meta 补齐（入库时带
            # 自引擎臂；meta 缺席时按引擎形态出空表 []）。
            arm_dict["unattributed_files"] = list(
                meta.get("unattributed_files") or [])
        if arm == ls.ARM_GHERKIN:
            arm_dict.update(_gherkin_views(
                arm_tables.get("test_to_lines") or {}))
        arms[arm] = arm_dict
        states[arm] = dict(state) if state else {
            "state": "valid", "bundles": 0, "probes_fired": 0,
            "vacuous": False}
        states[arm]["pairs"] = arm_dict["pairs"]
    if not arms:
        return None
    doc = {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": meta.get("report_recipe_hash"),
        "recipe_hash_pristine": meta.get("recipe_hash_pristine"),
        "recipe_buildable": meta.get("recipe_buildable"),
        "project_root": str(Path(project_root).resolve()),
        "identity": "res://script::test_name",
        "causal": meta.get("causal") or {"enabled": False},
        "file_sha256": dict(meta.get("file_sha256") or {}),
        "target_files": sorted(heads.get("target_files")
                               or meta.get("target_files") or []),
        "tests_face": dict(meta.get("tests_face") or {}),
        "instrumentable_lines": dict(
            heads.get("instrumentable_lines")
            or meta.get("instrumentable_lines") or {}),
        "production_content_sha256": dict(
            meta.get("production_content_sha256") or {}),
        "feature_sha256": dict(meta.get("feature_sha256") or {}),
        "arms": arms,
        "arms_state": states,
        "test_verdicts": _verdict_table(collected),
        "identity_collisions": list(meta.get("identity_collisions") or []),
        "notes": list(meta.get("notes") or []),
    }
    if meta.get("baseline_failures_meta") is not None:
        # SEE-1813 §SPEC-020：顶层基线失败元数据从 heads meta 补齐。
        doc["baseline_failures_meta"] = meta["baseline_failures_meta"]
    inc_meta = meta.get("increment")
    if isinstance(inc_meta, dict):
        # LOW-6：仅迁移/增量写回（meta.increment 在场）输出增量块——
        # 全量产物无 increment 键，投影不再伪造过期增量块
        increment = dict(inc_meta)
        increment["increments_since_full"] = int(
            (heads.get("calibration") or {}).get("increments_since_full")
            or inc_meta.get("increments_since_full") or 0)
        increment["gherkin_dropped_features"] = sorted(
            inc_meta.get("gherkin_dropped_features") or [])
        doc["increment"] = increment
    if meta.get("gherkin_scenarios") is not None:
        doc["gherkin_scenarios"] = meta.get("gherkin_scenarios")
    if meta.get("gherkin_unmapped_identities") is not None:
        doc["gherkin_unmapped_identities"] = \
            meta.get("gherkin_unmapped_identities")
    return doc


def export_legacy_map(project_root: str) -> "str | None":
    """组合 fresh 才导出（R3 第 3 点自守）：先自守判账本记录层新鲜——
    不新鲜返回 None 且绝不写/改 ``attribution-map.json``；新鲜且投影含
    ``arms.gut_full`` 时原子导出，返回导出路径。"""
    from .ledger_key import collect_ledger_record_mismatches
    from .map_source import _ensure_map_dir_self_ignored, default_map_path

    root = str(Path(project_root).resolve())
    if not collect_ledger_record_mismatches(root)["fresh"]:
        return None
    doc = project_legacy_doc(root)
    if not isinstance(doc, dict) or \
            not isinstance((doc.get("arms") or {}).get(ls.ARM_GUT), dict):
        return None
    target = Path(default_map_path(root))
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
