"""SEE-1831② 零行为拆分：行级归属产物构建——gherkin 身份改写、行事实/派生视图、lane 计数、臂级 payload、`build_attribution_map` 映射构建与 `_collect_attribution` 收集入口。自 attribution.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.map_facts import GHERKIN_IDENTITY_PREFIX


from pathlib import Path

def _hit_rate(value: int, total: int) -> float | None:
    """命中事件占比（total=0 时 None，不臆造 0）。"""
    return round(value / total, 6) if total else None


def _gherkin_identity_rewrite(root: Path, groups: list,
                              identities: dict) -> "dict | None":
    """SEE-1631：gherkin 臂身份改写表（编译期 manifest → 稳定身份）。

    groups：run_gherkin_flow 编译分组（suite_dir + keys）；identities：
    {feature_key: [{test_name, scenario, scenario_line}, ...]}（编译期
    捕获——suite 目录在归属读回前已被清理，manifest 不能届时再读）。
    GUT 注册表身份的脚本段实测为裸 basename（`test_<key>.gd`，KOL 真机
    锚定）——改写表同时收录 basename 与 res:// 全路径两种原始形态。
    返回 {"test": {原始身份: 规范身份}, "script": {...}, "scenarios":
    {规范身份: 明细}}；空 groups/identities 返回 None（零改写）。"""
    if not groups or not identities:
        return None
    root = Path(root)
    test_map: dict[str, str] = {}
    script_map: dict[str, str] = {}
    scenarios: dict[str, dict] = {}
    for group in groups:
        suite = Path(group["suite_dir"])
        gen_res = None
        try:
            gen_res = f"res://{suite.joinpath('generated').relative_to(root).as_posix()}/test_{{key}}.gd"
        except ValueError:
            gen_res = None
        for key in group.get("keys") or []:
            entries = identities.get(key) or []
            canon_script = f"{GHERKIN_IDENTITY_PREFIX}{key}"
            # basename 形态（GUT 注册表实测口径）
            script_map[f"test_{key}.gd"] = canon_script
            if gen_res is not None:
                script_map[gen_res.format(key=key)] = canon_script
            for e in entries:
                canon = f"{canon_script}::{e['test_name']}"
                test_map[f"test_{key}.gd::{e['test_name']}"] = canon
                if gen_res is not None:
                    test_map[f"{gen_res.format(key=key)}::"
                             f"{e['test_name']}"] = canon
                scenarios[canon] = {
                    "feature_key": key,
                    "scenario": e["scenario"],
                    "scenario_line": e["scenario_line"],
                    "test_name": e["test_name"],
                }
    if not test_map and not script_map:
        return None
    return {"test": test_map, "script": script_map, "scenarios": scenarios}


def _rewrite_ident(rw: "dict | None", ident: str) -> str:
    """身份改写：命中改写表用规范形态；未命中保持原样（不猜不丢）。
    未映射的 gherkin 生成脚本身份由调用方计数披露。"""
    if rw is None:
        return ident
    return rw["test"].get(ident, rw["script"].get(ident, ident))


def _is_unmapped_gherkin(rw: "dict | None", ident: str) -> bool:
    """未映射 gherkin 生成身份（manifest 缺口的防御性披露——不猜测归属）。

    识别口径：gherkin 臂的测试面全部是编译 suite 的 `test_*.gd`（GUT
    注册表实测为裸 basename）——脚本段形如 `test_*.gd` 且不在改写表。
    仅在改写表在场的臂（gherkin）启用；res:// 全路径含生成锚的同样计。"""
    if rw is None:
        return False
    if rw["test"].get(ident) is not None or rw["script"].get(ident) is not None:
        return False
    script_part = str(ident).split("::", 1)[0]
    name = script_part.rsplit("/", 1)[-1]
    return name.startswith("test_") and name.endswith(".gd")


def _file_lane_slots(rel: str, per_pid: dict, test_tables: dict,
                     script_tables: dict,
                     rw: "dict | None" = None) -> tuple:
    """单文件槽位归属：返回 (test 身份集, script 身份集, test 事件数,
    script 事件数, 未归属槽位披露)。test 车道优先（窗口内身份）。
    SEE-1631：身份经 rw 改写为规范形态（gherkin 臂）。"""
    file_tests: set[str] = set()
    file_scripts: set[str] = set()
    test_events = 0
    script_events = 0
    unmapped: list[dict] = []
    for pid, rec in sorted(per_pid.items()):
        ttable = test_tables.get(pid, {})
        stable = script_tables.get(pid, {})
        for slot_idx in sorted(rec["seen"]):
            tident = ttable.get(slot_idx)
            sident = stable.get(slot_idx)
            if tident is not None:
                file_tests.add(_rewrite_ident(rw, tident))
                test_events += rec["cnt"].get(slot_idx, 0)
            elif sident is not None:
                file_scripts.add(_rewrite_ident(rw, sident))
                script_events += rec["cnt"].get(slot_idx, 0)
            else:
                # 组合注册表缺失该槽位——单条披露，不按车道猜测
                unmapped.append({"file": rel, "pid": pid, "slot": slot_idx})
    return file_tests, file_scripts, test_events, script_events, unmapped


def _fns_from_lines(by_rel: dict,
                    fid_by_line_by_rel: "dict[str, dict[int, str]] | None"
                    ) -> set[str]:
    """行集 → 函数集（经源码 registry 的 fid 行区间映射）。"""
    fids: set[str] = set()
    for rel, lines in by_rel.items():
        fmap = (fid_by_line_by_rel or {}).get(rel) or {}
        for ln in lines:
            fid = fmap.get(ln)
            if fid is not None:
                fids.add(fid)
    return fids


def _fns_view_from_lines(by_ident: dict,
                         fid_by_line_by_rel: "dict[str, dict[int, str]] | None"
                         ) -> dict:
    """身份→函数集视图（空函数集的身份不入视图）。"""
    out: dict = {}
    for ident, by_rel in by_ident.items():
        fids = _fns_from_lines(by_rel, fid_by_line_by_rel)
        if fids:
            out[ident] = sorted(fids)
    return out


def _invert_files_view(by_ident_files: dict) -> dict:
    """身份→文件集 → 文件→身份集反查。"""
    out: dict = {}
    for ident, rels in by_ident_files.items():
        for rel in rels:
            out.setdefault(rel, set()).add(ident)
    return out


def _derive_views_from_line_facts(
        test_to_lines: dict, script_to_lines: dict,
        fid_by_line_by_rel: "dict[str, dict[int, str]] | None") -> dict:
    """file/function 视图派生（SEE-1587 唯一口径）：行事实 + 源码 registry
    → 全部 file/function 边与 line→tests 反查。全量与增量共用（视图永不
    独立测量，只从行事实投影）。"""
    test_to_files = {i: sorted(d) for i, d in test_to_lines.items()}
    script_to_files = {i: sorted(d) for i, d in script_to_lines.items()}
    test_to_functions = _fns_view_from_lines(test_to_lines,
                                             fid_by_line_by_rel)
    script_to_functions = _fns_view_from_lines(script_to_lines,
                                               fid_by_line_by_rel)
    file_to_tests = _invert_files_view(test_to_files)
    file_to_scripts = _invert_files_view(script_to_files)
    line_to_tests: dict[str, dict[int, set[str]]] = {}
    for ident, by_rel in test_to_lines.items():
        for rel, lines in by_rel.items():
            slot = line_to_tests.setdefault(rel, {})
            for ln in lines:
                slot.setdefault(ln, set()).add(ident)
    return {
        "test_to_files": test_to_files,
        "script_to_files": script_to_files,
        "test_to_functions": test_to_functions,
        "script_to_functions": script_to_functions,
        "file_to_tests": file_to_tests,
        "file_to_scripts": file_to_scripts,
        "line_to_tests": line_to_tests,
    }


def _line_pair_counts(test_to_lines: dict,
                      script_to_lines: dict) -> "tuple[int, int]":
    """(line_pairs, script_line_pairs) 行事实计数——全量产物与增量合并
    共用口径（`_attribution_payload` / increment `_merge_arm` 单源）。"""
    return (sum(len(lines)
                for d in test_to_lines.values() for lines in d.values()),
            sum(len(lines)
                for d in script_to_lines.values() for lines in d.values()))


def gherkin_feature_of(ident: str) -> "str | None":
    """规范 gherkin 身份 → feature key（单一实现本体在
    map_facts.gherkin_feature_of；SEE-1771 r5 返修迁出断环）。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of as _gfo
    return _gfo(ident)


def _gherkin_views(test_to_lines: dict) -> dict:
    """SEE-1631：feature/scenario 两级反查视图（行事实单源派生）。

    - feature_to_lines：feature key → {rel: sorted union(scenario 行集)}
    - line_to_features：rel → 行 → 触达 feature key（行级反查）"""
    feature_to_lines: dict[str, dict[str, set]] = {}
    for ident, by_rel in test_to_lines.items():
        key = gherkin_feature_of(ident)
        if key is None:
            continue
        slot = feature_to_lines.setdefault(key, {})
        for rel, lines in by_rel.items():
            slot.setdefault(rel, set()).update(lines)
    line_to_features: dict[str, dict[int, set]] = {}
    for key, by_rel in feature_to_lines.items():
        for rel, lines in by_rel.items():
            lslot = line_to_features.setdefault(rel, {})
            for ln in lines:
                lslot.setdefault(ln, set()).add(key)
    return {
        "feature_to_lines": {k: {r: sorted(ls) for r, ls in sorted(v.items())}
                             for k, v in sorted(feature_to_lines.items())},
        "line_to_features": {rel: {str(ln): sorted(ks)
                                   for ln, ks in sorted(by_line.items())}
                             for rel, by_line in
                             sorted(line_to_features.items())},
    }


def _line_facts_views(test_to_lines: dict, script_to_lines: dict,
                      line_to_tests: dict) -> dict:
    """行事实产物的共用序列化：身份→{文件→sorted covered lines} 与
    行→测试反查——全量产物与增量合并单源（键序与排序口径一致）。"""
    return {
        "test_to_lines": {k: {r: sorted(ls) for r, ls in sorted(v.items())}
                          for k, v in sorted(test_to_lines.items())},
        "script_to_lines": {k: {r: sorted(ls) for r, ls in sorted(v.items())}
                            for k, v in sorted(script_to_lines.items())},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in sorted(by_line.items())}
                          for rel, by_line in sorted(line_to_tests.items())},
    }


def _probe_surface_lines(probe_lines, block_map) -> list:
    """块入口 probe_lines 经 block_map 展开为可插桩行全集（sorted）——
    探针面计算的唯一展开实现。"""
    lines: set = set()
    for start in probe_lines:
        lines.update(block_map.get(start) or [start])
    return sorted(lines)


def _file_unattributed(per_pid: dict) -> tuple[list[int], dict[int, int]]:
    """单文件无主阶段计数与热点（probe→命中事件）。"""
    phases = [0, 0, 0, 0]
    counts: dict[int, int] = {}
    for rec in per_pid.values():
        for i, v in enumerate(rec["phases"]):
            phases[i] += v
        for probe_id, n in rec["unattr_counts"].items():
            counts[probe_id] = counts.get(probe_id, 0) + n
    return phases, counts


def _phase_lane_report(phases_total: list[int], lane_total: int) -> dict:
    """方向③：无主命中的四阶段桶（速率 + 占无主总量份额）。"""
    unattributed = sum(phases_total)
    out: dict[str, dict] = {}
    for i, name in enumerate(_UNATTR_PHASES):
        events = phases_total[i]
        out[name] = {
            "hit_events": events,
            "rate": _hit_rate(events, lane_total),
            "share_of_unattributed": (round(events / unattributed, 6)
                                      if unattributed else None),
        }
    return out


def _hotspot_report(hotspot_counts: dict, probe_lines_by_rel,
                    fid_by_line_by_rel, limit: int) -> list[dict]:
    """无主热点：probe→行→函数，按命中事件降序（同数按 file/probe 稳定序）。"""
    merged: list[tuple[int, str, dict]] = []
    for rel, slot in hotspot_counts.items():
        probe_lines = (probe_lines_by_rel or {}).get(rel) or []
        fid_by_line = (fid_by_line_by_rel or {}).get(rel) or {}
        for probe_id, n in slot.items():
            line = (probe_lines[probe_id]
                    if 0 <= probe_id < len(probe_lines) else None)
            fid = fid_by_line.get(line) if line is not None else None
            merged.append((n, rel, {
                "file": rel, "probe_id": probe_id, "line": line,
                "function_id": fid, "hit_events": n}))
    merged.sort(key=lambda e: (-e[0], e[1], e[2]["probe_id"]))
    return [entry for _n, _rel, entry in merged[:max(0, limit)]]


def _attribution_counts_head(arm: str, derived: dict,
                             test_to_lines: dict, script_to_lines: dict,
                             events: tuple) -> dict:
    """臂级 payload 头段：规模计数 + 三车道原始事件数（键序保持）。"""
    test_events, script_events, unattributed_events = events
    test_to_files = derived["test_to_files"]
    script_to_files = derived["script_to_files"]
    line_pairs, script_line_pairs = _line_pair_counts(test_to_lines,
                                                      script_to_lines)
    return {
        "arm": arm,
        "tests": len(test_to_files),
        "scripts": len(script_to_files),
        "files": len(derived["file_to_tests"]),
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in
                              derived["test_to_functions"].values()),
        "line_pairs": line_pairs,
        "script_line_pairs": script_line_pairs,
        # 兼容上轮口径：attributed = 测试级车道
        "attributed_hit_events": test_events,
        "script_hit_events": script_events,
        "unattributed_hit_events": unattributed_events,
    }


def _attribution_lane_block(events: tuple, lane_total: int,
                            phase_lane: dict, hotspots: list,
                            unmapped: list,
                            files_with_unattributed: int,
                            unattributed_files: "list[str] | None" = None
                            ) -> dict:
    """臂级 payload 中段：车道/相位/热点/速率/未归属披露（键序保持）。"""
    test_events, script_events, unattributed_events = events
    return {
        "lanes": {
            "test": {"hit_events": test_events,
                     "rate": _hit_rate(test_events, lane_total)},
            "script": {"hit_events": script_events,
                       "rate": _hit_rate(script_events, lane_total)},
            "unattributed": {
                "hit_events": unattributed_events,
                "rate": _hit_rate(unattributed_events, lane_total),
                "phases": phase_lane},
        },
        "unattributed_phases": phase_lane,
        "unattributed_hotspots": hotspots,
        "attributed_rate": _hit_rate(test_events, lane_total),
        "script_rate": _hit_rate(script_events, lane_total),
        "unattributed_rate": _hit_rate(unattributed_events, lane_total),
        "files_with_unattributed": files_with_unattributed,
        # SEE-1610 D1：有未归属命中（窗口归因有损）的文件名单——行级地图
        # 对这些文件欠近似，消费侧（mutation test 筛选闭包）据此整文件面。
        "unattributed_files": list(unattributed_files or []),
        "unmapped_test_indices": unmapped[:200],
        "unmapped_count": len(unmapped),
        # 组合注册表下单一天窗：未知槽位只在 unmapped 单列一次（不按车道猜）
        "unmapped_script_indices": [],
        "unmapped_script_count": 0,
    }


def _attribution_view_block(derived: dict) -> dict:
    """臂级 payload 尾段：派生 file/function 视图（键序保持）。"""
    return {
        "test_to_files": {k: sorted(v)
                          for k, v in sorted(derived["test_to_files"].items())},
        "script_to_files": {k: sorted(v)
                            for k, v in
                            sorted(derived["script_to_files"].items())},
        "test_to_functions": {k: sorted(v) for k, v in
                              sorted(derived["test_to_functions"].items())},
        "script_to_functions": {k: sorted(v) for k, v in
                                sorted(derived["script_to_functions"].items())},
        "file_to_tests": {k: sorted(v) for k, v in
                          sorted(derived["file_to_tests"].items())},
        "file_to_scripts": {k: sorted(v) for k, v in
                            sorted(derived["file_to_scripts"].items())},
    }


def _attribution_payload(arm: str, test_to_lines: dict, script_to_lines: dict,
                         derived: dict, unmapped: list, events: tuple,
                         lane_total: int, phase_lane: dict, hotspots: list,
                         files_with_unattributed: int,
                         unattributed_files: "list[str] | None" = None
                         ) -> dict:
    """臂级映射产物（test-attribution/6 的 arms 条目）。

    行事实为主真值：`test_to_lines` / `script_to_lines` 保存 per 身份
    per 文件的 covered line sets；`line_to_tests` 为行→测试反查；
    file/function 视图由 `_derive_views_from_line_facts` 派生。"""
    return {
        **_attribution_counts_head(arm, derived, test_to_lines,
                                   script_to_lines, events),
        **_attribution_lane_block(events, lane_total, phase_lane, hotspots,
                                  unmapped, files_with_unattributed,
                                  unattributed_files),
        # 行级主真值（line-primary）：身份 → {文件 → sorted covered lines}
        # 与行→测试反查（消费面：变异位点所在行的测试集合）
        **_attribution_view_block(derived),
        **_line_facts_views(test_to_lines, script_to_lines,
                            derived["line_to_tests"]),
    }


def _fn_probe_line_facts(per_pid: dict, rel: str, probe_lines: list,
                         block_map: dict, test_tables: dict,
                         script_tables: dict, test_to_lines: dict,
                         script_to_lines: dict,
                         rw: "dict | None" = None) -> None:
    """单文件 `fn <probe> <slot>` 对 → 行事实（hit 级插桩下覆盖整个探针
    面）：probe → probe_lines → block_map 展开为 covered line set，slot
    按注册表解析身份与车道（test 车道优先）。原地写入两个行事实 dict。
    SEE-1631：身份经 rw 改写为规范形态（gherkin 臂）。"""
    for pid, rec in sorted(per_pid.items()):
        ttable = test_tables.get(pid, {})
        stable = script_tables.get(pid, {})
        for probe_id, slots in sorted(rec["fn"].items()):
            if not 0 <= probe_id < len(probe_lines):
                continue     # 探针 manifest 不认识的 probe：不猜，跳过
            start = probe_lines[probe_id]
            lines = block_map.get(start) or [start]
            for slot_idx in sorted(slots):
                tident = ttable.get(slot_idx)
                if tident is not None:
                    test_to_lines.setdefault(
                        _rewrite_ident(rw, tident), {}).setdefault(
                        rel, set()).update(lines)
                    continue
                sident = stable.get(slot_idx)
                if sident is not None:
                    script_to_lines.setdefault(
                        _rewrite_ident(rw, sident), {}).setdefault(
                        rel, set()).update(lines)


def build_attribution_map(arm: str, attr_by_rel: dict[str, dict[int, dict]],
                          registries: tuple[dict, dict],
                          probe_lines_by_rel: "dict[str, list[int]] | None" = None,
                          block_map_by_rel: "dict[str, dict] | None" = None,
                          fid_by_line_by_rel: "dict[str, dict[int, str]] | None" = None,
                          hotspot_limit: int = 20,
                          identity_rewrite: "dict | None" = None) -> dict:
    """SEE-1587（line-primary）：per-file 归属证据 → 行事实 + 三条车道
    （车道事件统计取自 per-slot cnt，量级口径披露见 notes）。
    SEE-1631：`identity_rewrite`（gherkin 臂）把生成脚本身份改写为稳定
    feature/scenario 身份；未映射的生成身份保持原样并具名计数披露。"""
    test_tables, script_tables = registries
    test_to_lines: dict[str, dict[str, set[int]]] = {}
    script_to_lines: dict[str, dict[str, set[int]]] = {}
    unmapped: list[dict] = []
    test_events = 0
    script_events = 0
    phases_total = [0, 0, 0, 0]
    files_with_unattributed = 0
    unattributed_files: list[str] = []
    hotspot_counts: dict[str, dict[int, int]] = {}
    gherkin_unmapped = 0
    for rel, per_pid in sorted(attr_by_rel.items()):
        _ft, _fs, te, se, um = _file_lane_slots(
            rel, per_pid, test_tables, script_tables, rw=identity_rewrite)
        test_events += te
        script_events += se
        unmapped.extend(um)
        probe_lines = (probe_lines_by_rel or {}).get(rel) or []
        block_map = (block_map_by_rel or {}).get(rel) or {}
        _fn_probe_line_facts(per_pid, rel, probe_lines, block_map,
                             test_tables, script_tables,
                             test_to_lines, script_to_lines,
                             rw=identity_rewrite)
        for lane in (test_to_lines, script_to_lines):
            gherkin_unmapped += sum(
                1 for ident in lane
                if _is_unmapped_gherkin(identity_rewrite, ident))
        phases, counts = _file_unattributed(per_pid)
        for i, v in enumerate(phases):
            phases_total[i] += v
        if sum(phases):
            files_with_unattributed += 1
            unattributed_files.append(rel)
        slot = hotspot_counts.setdefault(rel, {})
        for probe_id, n in counts.items():
            slot[probe_id] = slot.get(probe_id, 0) + n

    unattributed_events = sum(phases_total)
    lane_total = test_events + script_events + unattributed_events
    phase_lane = _phase_lane_report(phases_total, lane_total)
    hotspots = _hotspot_report(hotspot_counts, probe_lines_by_rel,
                               fid_by_line_by_rel, hotspot_limit)
    derived = _derive_views_from_line_facts(test_to_lines, script_to_lines,
                                            fid_by_line_by_rel)
    payload = _attribution_payload(
        arm, test_to_lines, script_to_lines, derived, unmapped,
        (test_events, script_events, unattributed_events), lane_total,
        phase_lane, hotspots, files_with_unattributed,
        sorted(unattributed_files))
    if identity_rewrite is not None:
        payload["gherkin_scenarios"] = dict(
            identity_rewrite.get("scenarios") or {})
        payload["gherkin_unmapped_identities"] = gherkin_unmapped
        payload.update(_gherkin_views(test_to_lines))
    return payload






def _tests_face_map(root: Path) -> dict[str, str]:
    """tests/ 树全部 .gd 的 rel→sha256（映射的测试面内容绑定）。

    A11（SEE-1594 S2）单一实现：本体在 coverlink.current_tests_face，
    此处只委派（消费侧 truth_select 同口径）。"""
    from godot_qa_toolkit.map_facts import current_tests_face
    return current_tests_face(str(root))


# 生成脚本识别锚（原始身份路径含此段才参与改写/未映射计数）
_GHERKIN_GENERATED_ANCHOR = "/gherkin/generated/"


_UNATTR_PHASES = ("bootstrap", "script_gap", "shutdown", "other")
