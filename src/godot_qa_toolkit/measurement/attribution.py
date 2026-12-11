"""SEE-1594 BTIDY（零行为拆分）：test-attribution/6 行级归属产物构建——
行事实/派生视图/臂级 payload/映射构建/产物与报告节。自 orchestrator.py
原行段物理迁移；`_derive_views_from_line_facts`、`_attribution_payload`、
`build_attribution_map`、`_attribution_section` 按阶段分解为 ≤50 行函数，
逻辑逐语句等价。"""

from __future__ import annotations

import json
from pathlib import Path

from .shadowio import _read_attr_merged, _read_registries

# SEE-1587：行级主真值 schema——行事实（per-test covered line sets）是唯一
# 主数据，file/function 视图退为派生投影；旧产物 fail-loud 拒绝（无兼容
# 别名，消费方 load 即报 schema 不符）。SEE-1631：/7——gherkin 臂归属
# 接入，新增 `gherkin://feature/...` 身份形态与 feature/scenario 反查视图。
ATTRIBUTION_SCHEMA = "test-attribution/7"
# SEE-1631：gherkin 身份规范形态（稳定、无 per-run token；feature 与
# scenario 两级身份均可反查行事实）。生成脚本路径（含 run token）只在
# 运行期注册表出现，收集期经 identity rewrite 映射为规范形态。
GHERKIN_IDENTITY_PREFIX = "gherkin://feature/"
# 生成脚本识别锚（原始身份路径含此段才参与改写/未映射计数）
_GHERKIN_GENERATED_ANCHOR = "/gherkin/generated/"
# 归属形态探针文本版本：插桩文本任何变化都要 bump，否则 prep 缓存会复用
# 旧模板（缓存键含 algo 但不含探针文本本身）。SEE-1587：归属粒度进 algo
# 键——全量与增量必须共用同一粒度键，fn 级旧条目（attr/6）与新 hit 级
# 条目（attr-line/1）绝不互相命中（SEE-1585 原型教训：同一键下两种形态
# 静默共存会让行集退化为函数入口行）。
ATTRIBUTION_ALGO_TAG = "attr-line/1"
# 归属身份的规范形态（映射键），产物与报告同源
_ATTRIBUTION_IDENTITY = "res://script::test_name"
# 报告 test_attribution 节从逐臂映射里抽出的汇总键（映射正文留在产物）
_ATTRIBUTION_SUMMARY_KEYS = (
    "tests", "scripts", "files", "pairs", "script_pairs", "function_pairs",
    "line_pairs", "script_line_pairs",
    "attributed_hit_events", "script_hit_events", "unattributed_hit_events",
    "lanes", "unattributed_phases", "unattributed_hotspots",
    "attributed_rate", "script_rate", "unattributed_rate",
    "files_with_unattributed", "unmapped_count", "unmapped_script_count")

_UNATTR_PHASES = ("bootstrap", "script_gap", "shutdown", "other")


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


def _gherkin_feature_of(ident: str) -> "str | None":
    """规范 gherkin 身份 → feature key；非规范形态返回 None。"""
    if not str(ident).startswith(GHERKIN_IDENTITY_PREFIX):
        return None
    return str(ident)[len(GHERKIN_IDENTITY_PREFIX):].split("::", 1)[0]


def _gherkin_views(test_to_lines: dict) -> dict:
    """SEE-1631：feature/scenario 两级反查视图（行事实单源派生）。

    - feature_to_lines：feature key → {rel: sorted union(scenario 行集)}
    - line_to_features：rel → 行 → 触达 feature key（行级反查）"""
    feature_to_lines: dict[str, dict[str, set]] = {}
    for ident, by_rel in test_to_lines.items():
        key = _gherkin_feature_of(ident)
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


def _fid_by_line_from_registry(registry: dict) -> dict[int, str]:
    """函数行区间 → fid（首个声明占据该行的函数胜出，与热点口径一致）。"""
    fid_by_line: dict[int, str] = {}
    for entry in (registry or {}).get("entries") or []:
        start = entry.get("start_line")
        end = entry.get("end_line")
        if isinstance(start, int) and isinstance(end, int):
            for line in range(start, end + 1):
                fid_by_line.setdefault(line, entry["fid"])
    return fid_by_line


def _collect_attribution(enabled: bool, root: Path, run_uuid: str, arm: str,
                         sink_by_rel, xdg_homes: list[str],
                         prepared: "dict[str, dict] | None" = None,
                         identity_rewrite: "dict | None" = None
                         ) -> dict | None:
    """§SPEC-083：xdg 清理前读回归属证据与注册表，聚合成臂级映射；
    开关关闭时不读任何 sink、返回 None。prepared 提供探针 manifest、
    func-registry 与块映射（行事实展开与派生视图的输入）。SEE-1631：
    gherkin 臂经 identity_rewrite 把生成身份改写为稳定规范形态。"""
    if not enabled:
        return None
    attr_by_rel = {
        rel: _read_attr_merged(root, run_uuid, rel, xdg_homes)
        for rel in sink_by_rel}
    registries = _read_registries(root, run_uuid, xdg_homes)
    # SEE-1728 J-R1：报错面只属于 GUT 臂（gherkin 臂无 tracker 语义）。
    gut_error_records = None
    if arm == "gut_full":
        from .shadowio import _read_error_sinks
        gut_error_records = _read_error_sinks(root, run_uuid, xdg_homes)
    gut_err_map = _gut_error_map(gut_error_records)
    probe_lines_by_rel: dict[str, list[int]] = {}
    block_map_by_rel: dict[str, dict] = {}
    fid_by_line_by_rel: dict[str, dict[int, str]] = {}
    for rel, item in (prepared or {}).items():
        probe_lines_by_rel[rel] = list(item.get("probe_lines") or [])
        block_map_by_rel[rel] = dict(item.get("block_map") or {})
        fid_by_line_by_rel[rel] = _fid_by_line_from_registry(
            item.get("registry") or {})
    result = build_attribution_map(
        arm, attr_by_rel, registries,
        probe_lines_by_rel=probe_lines_by_rel,
        block_map_by_rel=block_map_by_rel,
        fid_by_line_by_rel=fid_by_line_by_rel,
        identity_rewrite=identity_rewrite)
    # §SPEC-018（J-R1/J-R3）：报错面 map 随臂级结果上行到 section（doc
    # 键 arms.gut_full.gut_errors 由 section 落）。
    result["gut_errors_map"] = gut_err_map
    return result


def _tests_face_map(root: Path) -> dict[str, str]:
    """tests/ 树全部 .gd 的 rel→sha256（映射的测试面内容绑定）。

    A11（SEE-1594 S2）单一实现：本体在 coverlink.current_tests_face，
    此处只委派（消费侧 truth_select 同口径）。"""
    from ..mutation.coverlink import current_tests_face
    return current_tests_face(str(root))


def _assemble_arm_state(baseline_state: "dict | None", *,
                        invalid_reason: "str | None" = None,
                        leg_evidence: "dict | None" = None,
                        whole_arm: bool = False,
                        excluded_tests: "list | None" = None,
                        pairs: "int | None" = None) -> dict:
    """臂状态块单源装配表（§SPEC-048：两臂同一张表；I1：出场即 9 键，
    全量与增量共用）。档位：

    - invalid：9 键定值（与全量 `_gherkin_error_result` 经 `_arms_state`
      的 invalid 臂逐键相同，只有原因文案不同，C-3）；
    - 整臂替换（whole_arm）：valid，证据键本轮现算；`partial` /
      `excluded_tests` 按本轮分片排除取值；
    - 部分合并 / 纯继承：继承 `baseline_state`（缺键补 None，§5.1），
      `pairs` 按合并后行事实重算；`excluded_tests` 非空时承载按名排除
      披露（GUT 腿超时排除，§SPEC-047）。
    """
    if invalid_reason is not None:
        return {"state": "invalid", "invalid_reason": invalid_reason,
                "invalid_evidence": None, "partial": False,
                "excluded_tests": [], "bundles": 0, "pairs": 0,
                "probes_fired": 0, "vacuous": False}
    if whole_arm:
        ex = excluded_tests if excluded_tests is not None else []
        ev = leg_evidence or {}
        return {"state": "valid", "invalid_reason": None,
                "invalid_evidence": None,
                "partial": bool(ex),
                "excluded_tests": ex,
                "bundles": int(ev.get("bundles") or 0),
                "pairs": int(pairs or 0),
                "probes_fired": int(ev.get("probes_fired") or 0),
                "vacuous": bool(ev.get("vacuous"))}
    base = dict(baseline_state or {})
    base.setdefault("state", "valid")
    for k in ("invalid_reason", "invalid_evidence", "partial",
              "excluded_tests", "bundles", "probes_fired", "vacuous"):
        base.setdefault(k, None)
    if pairs is not None:
        base["pairs"] = int(pairs)
    if excluded_tests:
        base["partial"] = True
        base["excluded_tests"] = list(excluded_tests)
    return base


def _assemble_gherkin_arm_state(baseline: dict,
                                carried_gherkin: "dict | None",
                                *, invalid_reason: "str | None" = None,
                                leg_evidence: "dict | None" = None,
                                whole_arm: bool = False,
                                excluded_tests: "list | None" = None) -> dict:
    """gherkin 臂装配（§SPEC-048 通用表 `_assemble_arm_state` 的 gherkin
    入口；基线状态取 `arms_state.gherkin`，pairs 按合并后行事实）。"""
    return _assemble_arm_state(
        (baseline.get("arms_state") or {}).get("gherkin"),
        invalid_reason=invalid_reason, leg_evidence=leg_evidence,
        whole_arm=whole_arm, excluded_tests=excluded_tests,
        pairs=(int(carried_gherkin.get("pairs") or 0)
               if carried_gherkin else None))


def _gherkin_state_from_arm(arm: dict, _sent) -> dict:
    """gherkin **valid** 臂经 `_assemble_gherkin_arm_state` 装配（L-E：
    全量 valid 臂与增量侧同一装配单源）。invalid 臂不走此函数——T-1
    （§SPEC-044 形态矩阵 ③④⑤）：invalid 档的定值会清掉臂上的真实
    证据（`invalid_evidence` / partial / excluded_tests / 计数），与
    `1efdada` 输出不同；invalid 臂保持原内联块（`_generic_state_from_
    arm`），其与 `_gherkin_error_result` 形态逐键相同由
    `test_spec044_3` / `test_spec044_c3_*` 常驻钉住。"""
    sentinels = [_sent(b) for b in (arm.get("bundles_data")
                                    or {}).values()]
    attribution = arm.get("attribution") or {}
    return _assemble_gherkin_arm_state(
        {},
        whole_arm=True,
        leg_evidence={"bundles": arm.get("bundles"),
                      "probes_fired": sum(
                          int((s or {}).get("probes_fired") or 0)
                          for s in sentinels),
                      "vacuous": bool(sentinels) and all(
                          bool((s or {}).get("vacuous"))
                          for s in sentinels)},
        excluded_tests=arm.get("excluded_tests") or [],
        carried_gherkin={"pairs": sum(
            len(v) for v in
            (attribution.get("test_to_files") or {}).values())})


def _generic_state_from_arm(arm: dict, _sent) -> dict:
    """非 valid 臂（invalid / disabled 占位臂 / gut_full）的原内联装配块
    （SEE-1587 D3 逐字节形态；tidy-R8b/T-1 起 gherkin invalid 臂恢复
    走此块——输出与 `1efdada` 逐字节相同）。"""
    attribution = arm.get("attribution") or {}
    bundles_data = arm.get("bundles_data") or {}
    sentinels = [_sent(b) for b in bundles_data.values()]
    probes_fired = sum(int((s or {}).get("probes_fired") or 0)
                       for s in sentinels)
    vacuous = bool(sentinels) and all(
        bool((s or {}).get("vacuous")) for s in sentinels)
    return {
        "state": arm.get("state"),
        "invalid_reason": arm.get("invalid_reason"),
        "invalid_evidence": arm.get("invalid_evidence"),
        # §SPEC-TIMEOUT-ADAPT：partial + excluded_tests（按名排除，
        # reason=shard_timeout/explicit_partial_continue）
        "partial": bool(arm.get("excluded_tests")),
        "excluded_tests": arm.get("excluded_tests") or [],
        "bundles": int(arm.get("bundles") or 0),
        "pairs": sum(len(v) for v in
                     (attribution.get("test_to_files") or {}).values()),
        "probes_fired": probes_fired,
        "vacuous": vacuous,
    }


def _arms_state(arms: tuple[dict, ...]) -> dict:
    """臂有效性（失效臂的空映射不得被消费方当真值，fail-loud 于消费侧）。

    SEE-1587 D3（QA 回归）：除 state/bundles/pairs 外落盘**执行完整性
    证据**——`probes_fired`（本臂全部 bundle 的探针点火总数）与 `vacuous`
    （全体 bundle 零可执行行）。消费侧据此区分：
    - 零测试/探针未点火且非 vacuous → 不是有效测量（fail-loud）；
    - 合法空面（确有测试执行/探针点火，但无归属边）→ 仍可用。
    缺省字段（旧产物）= 无法证明测过 → 消费侧 fail-loud（不假新鲜）。
    gherkin **valid** 臂经 `_assemble_gherkin_arm_state` 装配（L-E：与
    增量侧同一装配单源）；invalid / disabled 臂保持原内联块（T-1/
    §SPEC-044：输出与 `1efdada` 逐字节相同，形态矩阵
    `test_see1654_arms_state_shapes_see1654.py` 常驻钉）。"""
    def _sent(bundle: dict) -> dict:
        # coverage-evidence/2 的哨兵嵌在 sentinels 下；顶层键形态留兜底
        # （直接调用方/测试可能给扁平 bundle）。
        return (bundle or {}).get("sentinels") or bundle or {}

    out: dict[str, dict] = {}
    for arm in arms:
        if arm.get("arm") == "gherkin" and arm.get("state") == "valid":
            out["gherkin"] = _gherkin_state_from_arm(arm, _sent)
            continue
        out[arm["arm"]] = _generic_state_from_arm(arm, _sent)
    return out


def _verdict_ident_key(ident: str) -> "tuple[str, str]":
    script, name = str(ident).split("::", 1)
    return (script.rsplit("/", 1)[-1], name)


def _verdict_is_gherkin(ident: str) -> bool:
    return str(ident).startswith("gherkin://")


def _verdict_norm_gherkin(pair: str) -> str:
    """gherkin raw 生成路径（`test_<key>.gd::<name>`）→ 规范身份
    `gherkin://feature/<key>::<name>`；非生成路径原样返回。"""
    import re as _re

    script, name = str(pair).split("::", 1)
    if "/gherkin/generated/" not in script.replace("\\", "/"):
        return str(pair)
    m = _re.search(r"test_(.+)\.gd$", script.replace("\\", "/"))
    if not m:
        return str(pair)
    return f"{GHERKIN_IDENTITY_PREFIX}{m.group(1).split('/')[-1]}::{name}"


def _verdict_collect_gut_arm(tf: dict, meta: dict,
                             red_by_class: dict) -> None:
    """gut_full 臂：三类红集按 basename::test 归一键归集（§SPEC-024：
    红对全路径形态与宇宙键统一归一）。"""
    for s, t in (meta.get("pairs") or []):
        red_by_class["pre_existing"].add(
            Path(str(s)).name + "::" + str(t))
    for pair in tf.get("instrumentation_intolerant") or []:
        sc, nm = str(pair).split("::", 1)
        red_by_class["suspected_intolerant"].add(
            Path(sc).name + "::" + nm)
    for pair in (tf.get("observed_pairs") or []) \
            + (tf.get("new_pairs") or []):
        sc, nm = str(pair).split("::", 1)
        red_by_class["new"].add(Path(sc).name + "::" + nm)


def _verdict_collect_gherkin_arm(tf: dict, red_by_class: dict) -> None:
    """gherkin 臂：三类红集按规范身份归一后归集。"""
    red_by_class["pre_existing"] |= {
        _verdict_norm_gherkin(p) for p in
        (tf.get("pre_existing_failures") or [])}
    red_by_class["suspected_intolerant"] |= {
        _verdict_norm_gherkin(p) for p in
        (tf.get("instrumentation_intolerant") or [])}
    for pair in (tf.get("new_pairs") or []) \
            + (tf.get("observed_pairs") or []):
        red_by_class["new"].add(_verdict_norm_gherkin(pair))


def _verdict_collect_arm(arm: dict, red_by_class: dict, universe: set,
                         universe_script: dict) -> None:
    """单臂：扩充行事实宇宙/宇宙脚本映射，并按臂类型归集红集。"""
    name = arm.get("arm")
    tf = arm.get("test_failures") or {}
    arm_universe = (arm.get("attribution") or {}).get("test_to_lines") or {}
    for ident in arm_universe:
        universe.add(ident)
        if not _verdict_is_gherkin(ident):
            universe_script.setdefault(_verdict_ident_key(ident)[0] + "::"
                                       + _verdict_ident_key(ident)[1],
                                       ident.split("::", 1)[0])
    if name == "gut_full":
        _verdict_collect_gut_arm(tf,
                                 arm.get("baseline_failures_meta") or {},
                                 red_by_class)
    elif name == "gherkin":
        _verdict_collect_gherkin_arm(tf, red_by_class)


def _verdict_red_scripts(arms: tuple[dict, ...]) -> dict:
    """红键 → 原始脚本路径映射（五源红对并集：基线 meta pairs +
    四 test_failures 源；归一键与规范身份双键）。§SPEC-030 同名碰撞
    消歧依赖这里的完整路径。"""
    red_script: dict[str, str] = {}
    for arm in arms:
        tf = arm.get("test_failures") or {}
        meta_pairs = [(s, t) for s, t in
                      (arm.get("baseline_failures_meta") or {})
                      .get("pairs") or []]
        for sc, nm in meta_pairs:
            key = Path(str(sc)).name + "::" + str(nm)
            red_script.setdefault(key, str(sc))
        for pair in (tf.get("observed_pairs") or []) \
                + (tf.get("new_pairs") or []) \
                + (tf.get("pre_existing_failures") or []) \
                + (tf.get("instrumentation_intolerant") or []):
            sc, nm = str(pair).split("::", 1)
            red_script.setdefault(Path(sc).name + "::" + nm, sc)
            red_script.setdefault(_verdict_norm_gherkin(pair), sc)
    return red_script


def _verdict_universe_by_key(universe: set) -> "dict[str, list[str]]":
    """归一键（basename::test）→ 行事实宇宙候选身份列表（gut 身份限定）。

    同名 basename 碰撞（两目录同名脚本同名测试）→ 同键多候选——红集
    发射按红对完整脚本路径消歧（§SPEC-030），不再 setdefault 静默吞并
    （D10：绿测身份被红测分类污染的根因）。"""
    by_key: dict[str, list[str]] = {}
    for ident in universe:
        if not _verdict_is_gherkin(ident):
            sc, nm = ident.split("::", 1)
            by_key.setdefault(Path(sc).name + "::" + nm, []).append(ident)
    return by_key


def _verdict_emit_reds(red_by_class: dict, universe: set,
                       universe_by_key: dict, red_script: dict,
                       universe_script: dict, out: dict,
                       collisions: "list[dict] | None" = None) -> None:
    """按车道优先级（pre_existing > suspected_intolerant > new，先到先得）
    发射红条目：命中共宇宙按宇宙身份、未命中宇宙按 raw 键如实记红。

    §SPEC-030/D10：同键多候选（同名 basename 碰撞）按红对完整脚本路径
    消歧——只命中路径匹配的候选身份，其余候选保持绿（另一目录的绿测
    不得并入红身份）；无路径匹配 → 按完整路径 raw 键记红并具名披露。
    空 script 红键（解析碎片）不入表、只披露（不得默认记 new）。"""
    for cls in ("pre_existing", "suspected_intolerant", "new"):
        for key in sorted(red_by_class[cls]):
            sc_full = red_script.get(key) or ""
            candidates = universe_by_key.get(key) or []
            if len(candidates) > 1:
                _emit_collided(key, cls, sc_full, candidates,
                               universe_script, out, collisions)
                continue
            _emit_unambiguous(key, cls, sc_full, candidates, universe,
                              universe_script, out, collisions)


def _emit_collided(key: str, cls: str, sc_full: str,
                   candidates: "list[str]", universe_script: dict,
                   out: dict, collisions: "list[dict] | None") -> None:
    """同名碰撞（同键多候选）：按完整脚本路径消歧（§SPEC-030）——
    命中路径匹配候选（碰撞同样具名披露，不静默）；无匹配保守全候选红
    + 具名披露。"""
    matched = _verdict_match_candidate(candidates, sc_full)
    if matched is not None:
        if matched not in out:
            out[matched] = {"verdict": "red",
                            "classification": cls,
                            "script": sc_full
                            or universe_script.get(key)
                            or matched.split("::", 1)[0]}
        if collisions is not None:
            # C3-R21（D2）：路径命中也要披露碰撞——§SPEC-030 第 3 句
            # 「消歧并披露碰撞」，静默消歧会让同 basename 事实不可见。
            collisions.append({
                "basename_key": key,
                "candidates": sorted(candidates),
                "resolved": matched,
                "reason": "same_basename_resolved_by_path",
            })
        return
    resolved = ""
    if sc_full:
        raw_key = f"{sc_full}::{key.split('::', 1)[1]}"
        if raw_key not in out:
            out[raw_key] = {"verdict": "red",
                            "classification": cls,
                            "script": sc_full}
        resolved = raw_key
    else:
        # 无法消歧 → 保守全候选红（不得静默放绿）
        for cand in candidates:
            if cand in out:
                continue
            out[cand] = {"verdict": "red", "classification": cls,
                         "script": universe_script.get(key)
                         or cand.split("::", 1)[0]}
    if collisions is not None:
        collisions.append({
            "basename_key": key,
            "candidates": sorted(candidates),
            "resolved": resolved,
            "reason": "same_basename_no_path_match",
        })


def _emit_unambiguous(key: str, cls: str, sc_full: str,
                      candidates: "list[str]", universe: set,
                      universe_script: dict, out: dict,
                      collisions: "list[dict] | None") -> None:
    """单候选主链：命中宇宙按宇宙身份、未命中按 raw 键如实记红；空
    script 红键（解析碎片）不入表、只披露（不得默认记 new）。"""
    ident = candidates[0] if candidates else None
    if ident is None and key in universe:
        ident = key
    if ident is not None:
        if ident in out:
            return
        script = sc_full \
            or universe_script.get(key) \
            or ident.split("::", 1)[0]
        out[ident] = {"verdict": "red", "classification": cls,
                      "script": script}
    elif "::" in key and key.split("::", 1)[0]:
        if key not in out:
            out[key] = {"verdict": "red", "classification": cls,
                        "script": sc_full or key.split("::", 1)[0]}
    elif collisions is not None:
        collisions.append({
            "basename_key": key,
            "candidates": [],
            "resolved": "",
            "reason": "empty_script_red_key_disclosed_not_emitted",
        })


def _verdict_match_candidate(candidates: "list[str]",
                             sc_full: str) -> "str | None":
    """同名碰撞候选消歧：红对完整脚本路径与候选身份脚本段**精确**匹配
    （res:// 归一后相等；basename 形态候选仅在 sc_full 以其目录前缀
    结尾时命中——绝不按裸 basename 回退，D10 同名污染根因）。"""
    if not sc_full:
        return None
    sc_norm = sc_full.removeprefix("res://")
    for ident in candidates:
        part_norm = str(ident).split("::", 1)[0].removeprefix("res://")
        if part_norm == sc_norm:
            return ident
    # basename 宇宙形态候选：目录前缀精确后缀（/basename 结尾且更短）
    for ident in candidates:
        part_norm = str(ident).split("::", 1)[0].removeprefix("res://")
        if "/" not in part_norm and sc_norm.endswith("/" + part_norm):
            return ident
    return None


def _test_verdict_table(arms: tuple[dict, ...]) -> dict:
    """verdict 表（兼容外壳）；碰撞披露走 `_verdict_identity_collisions`。"""
    return _verdict_build_table(arms)[0]


def _verdict_identity_collisions(arms: tuple[dict, ...]) -> "list[dict]":
    """§SPEC-030：同名碰撞/空 script 红键具名披露（产物
    `identity_collisions` 键）。"""
    return _verdict_build_table(arms)[1]


def _verdict_build_table(arms: tuple[dict, ...]) -> "tuple[dict, list]":
    """SEE-1631 §SPEC-020/024：逐测试 verdict 表（GUT 测试与 gherkin
    scenario 同表），身份与行事实宇宙归一。

    行事实宇宙键（gut_full）为 GUT 注册表形态——真机为裸 basename
    （`test_<file>.gd::<test>`），而红集来源（baseline_failures_meta
    .pairs 等）为 `res://<path>::<test>` 全路径。两侧统一按
    `basename(script)::test` 归一后再分类：
    - `{"verdict": "green"}`——宇宙内且未命中任何红集合；
    - `{"verdict": "red", "classification": "pre_existing"}`——既有失败
      （基线吸收，附 script 供基线合成/物理跳过）；
    - `{"verdict": "red", "classification": "suspected_intolerant"}`；
    - `{"verdict": "red", "classification": "new"}`——未分类红（臂应
      invalid、map 拒装）。
    归一失败（红对无法对齐宇宙）不落 green 兜底——按 raw 键如实记红。"""
    red_by_class: dict[str, set[str]] = {
        "pre_existing": set(), "suspected_intolerant": set(), "new": set()}
    universe: set[str] = set()
    universe_script: dict[str, str] = {}
    for arm in arms:
        _verdict_collect_arm(arm, red_by_class, universe, universe_script)
    red_script = _verdict_red_scripts(arms)
    out: dict[str, dict] = {}
    collisions: list[dict] = []
    # 归一键（basename::test）→ 行事实宇宙身份（red 命中宇宙即按宇宙
    # 身份发射；未命中宇宙 = 归一失败，按 raw 键如实记红，不落 green）
    universe_by_key = _verdict_universe_by_key(universe)
    # 车道优先级：pre_existing > suspected_intolerant > new（先到先得）；
    # 发射键 = 行事实宇宙身份（归一后的规范键），未命中宇宙的红对按 raw
    # 键如实记红（归一失败不落 green 兜底）。
    _verdict_emit_reds(red_by_class, universe, universe_by_key, red_script,
                       universe_script, out, collisions)
    for ident in universe:
        if ident not in out:
            out[ident] = {"verdict": "green"}
    return out, collisions


def _instrumentable_lines_from_prepared(prepared: dict) -> dict[str, list[int]]:
    """每目标文件的探针面（可插桩行全集）：块入口 probe_lines 经 block_map
    展开为全部块内语句起始行。Coverage Store 投影的合法跳过锚来源。"""
    out: dict[str, list[int]] = {}
    for rel, item in (prepared or {}).items():
        out[rel] = _probe_surface_lines(item.get("probe_lines") or [],
                                        item.get("block_map") or {})
    return out


def _production_content_fingerprint(root: Path) -> "dict[str, str]":
    """生产内容类文件指纹（rel→sha256；§SPEC-029 表 #5/#6）。

    生产 `.gd` 之外的场景/资源/数据文本与生产 `.gd` 同类——内容变更、
    新增、删除都判过期；二进制资产与引擎边车不纳入（表 #7）。"""
    import hashlib

    from .classify import production_content_files

    out: dict[str, str] = {}
    for rel in production_content_files(root):
        p = Path(root) / rel
        try:
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
    return out


def _gut_error_map(records: "list[dict] | None"
                   ) -> "dict[str, list[str]] | None":
    """§SPEC-018（J-R1）：报错记录 → {身份: [归一化键]}（按测试分组）。

    None = 报错面不可得（sink 缺席/读不出来，§SPEC-003）；[]（钩子跑过
    且零记录）= 已知空集 → {}（键照写，否则「基线没有报错」与「拿不到
    基线」分不开，没有报错的选面上差集击杀永不生效）。"""
    if records is None:
        return None
    from ..mutation.error_diff import (error_identity, normalize_gut_error)
    out: dict[str, list[str]] = {}
    for rec in records:
        ident = error_identity(rec)
        key = normalize_gut_error(rec)
        if not ident or not key:
            continue
        out.setdefault(ident, [])
        if key not in out[ident]:
            out[ident].append(key)
    return {k: sorted(v) for k, v in out.items()}


def _attribution_artifact(recipe_hash: str, recipe_pristine_hash: str | None,
                          project_root: Path, causal_meta: dict,
                          file_sha256: "dict[str, str] | None",
                          target_files: "list[str] | None",
                          tests_face: "dict[str, str] | None",
                          arms: tuple[dict, ...], arms_attr: dict,
                          notes: list[str],
                          gut_error_map: "dict[str, list[str]] | None" = None,
                          instrumentable_lines: "dict[str, list[int]] | None" = None,
                          baseline_meta: "dict | None" = None,
                          feature_sha256: "dict | None" = None,
                          preflight_meta: "dict | None" = None) -> dict:
    """归属产物正文：行级主真值 + 派生视图 + 臂有效性 + 新鲜绑定
    （recipe/文件/测试面）+ 探针面（可插桩行全集）。

    baseline_meta：本构建生效的基线失败集披露（§SPEC-060a——显式提供或
    懒获取的方式/对数/内容哈希/耗时）；无基线构建（绿臂零额外 GUT）为
    None，键不出场。增量刷新经 increment 产物携带（消费者不读不改语义）。"""
    # F-22（§SPEC-015）：判定表与碰撞披露只从有效臂派生——无效臂的行
    # 不得出场（`arms_state` 仍保留其 invalid 块，那是有效性披露）
    edge_arms = tuple(a for a in arms if a.get("state") != "invalid")
    # §SPEC-018（J-R1/§SPEC-001）：报错面落在 GUT 臂内
    # `arms.gut_full.gut_errors`（{身份: [归一化键]}）——与增量续新的
    # 读写位置同一键（全量写顶层而续新读写臂内的旧错位已收口）；
    # None（不可得）不写键，旧图缺键即按不可得退回。
    if gut_error_map is not None and "gut_full" in arms_attr:
        arms_attr = {**arms_attr, "gut_full": {**arms_attr["gut_full"],
                                               "gut_errors": gut_error_map}}
    doc = {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": recipe_hash,
        # SEE-1581：pristine recipe hash（注入 toolchain 之前）——消费方
        # 新鲜判据用它做零 godot 依赖的现算对照
        "recipe_hash_pristine": recipe_pristine_hash,
        # C3-R28（D4）：建图时事实——build_recipe 成功是建图前置条件，
        # 本文件在场即证明建图时配置面可构建；新鲜度对账据此区分「建图
        # 时可构建、现在不可构建」（具名过期）与「建图时即不可构建」
        # （合成夹具形态，跳过 pristine 对账保持现状）。增量产物沿基线
        # 继承同一事实。
        "recipe_buildable": True,
        "project_root": str(project_root),
        "identity": _ATTRIBUTION_IDENTITY,
        "causal": causal_meta,
        # SEE-1581：文件级新鲜绑定（mutation 真值选面的 file hash 判据）
        "file_sha256": dict(file_sha256 or {}),
        # §SPEC-029 表 #5/#6：生产**内容类**文件（场景/资源/数据文本）
        # 的内容指纹——建图不插桩它们，但内容变更/新增/删除必须判过期
        # （与生产 .gd 同一套 prod_changed/new/removed 逻辑）
        "production_content_sha256": _production_content_fingerprint(
            project_root),
        "target_files": list(target_files or []),
        # C3-R15/R16（定案 4/§SPEC-016）：feature 内容指纹随产物直建
        # 落盘（不在落盘后二次改写）；status/增量的 feature 失效面对账源。
        "feature_sha256": dict(feature_sha256 or {}),
        # 测试面内容绑定：测试脚本内容变化同样使映射过期（recipe 不含
        # 测试内容；覆盖边却依赖它）
        "tests_face": dict(tests_face or {}),
        # SEE-1587：每文件可插桩行全集（行级主真值的测量宇宙；Coverage
        # Store 投影的 instrumentable 锚直接取自此处）
        "instrumentable_lines": dict(instrumentable_lines or {}),
        "arms": arms_attr,
        "arms_state": _arms_state(arms),
        # SEE-1631 §SPEC-020：逐测试 verdict 表（mutation 判定原图）
        "test_verdicts": _test_verdict_table(edge_arms),
        # §SPEC-030：同名碰撞/空 script 红键具名披露（空列表常态键在场）
        "identity_collisions": _verdict_identity_collisions(edge_arms),
        "notes": notes,
    }
    if baseline_meta is not None:
        doc["baseline_failures_meta"] = baseline_meta
    # §SPEC-PREFLIGHT×PLANFIRST：基线预检产物（status=partial 时
    # excluded_tests 具名在 meta 内）——映射消费者直读「按名排除」事实
    if preflight_meta is not None:
        doc["baseline_preflight"] = preflight_meta
    return doc

# §SPEC-083：报告节固定 notes（causal 追加项运行时按开关拼接）
_ATTRIBUTION_NOTES = (
    "lanes: test = hits inside a GUT test window (start_test..end_test); "
    "script (R1) = hits between start_script and end_script outside any "
    "test window (before_all/after_all, inter-test execution); "
    "unattributed is subdivided into named phase buckets (方向③): "
    "bootstrap = before the first start_script, script_gap = between "
    "scripts, shutdown = after GUT end_run, other = defensive fallback",
    "SEE-1587 line-primary: every block-entry probe carries the "
    "attribution block (hit-level edges over the full probe surface); "
    "per-test/per-script covered line sets are the primary truth "
    "(test_to_lines / script_to_lines / line_to_tests), and file/"
    "function views are derived projections from line facts plus the "
    "source registry; lane event counts are all-probe events (not "
    "comparable to the old fn-entry counts)",
    "SEE-1631: both arms carry attribution (two-arm semantics restored "
    "from SEE-1581 §SPEC-083); the gherkin arm rewrites its generated "
    "suite identities to stable feature/scenario identities "
    "(gherkin://feature/<key>::<test_name>) at collection time, with "
    "feature_to_lines / line_to_features / gherkin_scenarios views for "
    "reverse lookup; unmapped generated identities are kept raw and "
    "counted in gherkin_unmapped_identities (never guessed away)",
    "every hit event is counted in exactly one lane/phase; rates use the "
    "three-lane sum as denominator — no hit is silently assigned",
    "unattributed_hotspots rank probe sites by unattributed hit events "
    "with line and function_id resolution",
    "this is a snapshot of one run bound to recipe_hash; code/"
    "test changes make it stale — rebuild periodically",
    "diagnostic evidence only — certification stays full-face "
    "(not_certified, exploratory)",
)


def _attribution_causal_meta(causal: bool,
                             causal_sites: "list[dict] | None") -> dict:
    """causal (R2) 元数据与追加 note（关闭时 enabled=False、零站点）。"""
    sites = causal_sites or []
    meta = {
        "enabled": bool(causal),
        "files_rewritten": len(sites),
        "sites_rewritten": sum(int(s["sites"]) for s in sites),
        "by_file": sites,
    }
    return meta


def _attribution_write_artifact(artifact: dict,
                                attribution_out: str | None) -> str | None:
    """产物落盘（attribution_out 非空时）；返回披露路径。落盘失败
    （目标是目录 / 父路径是普通文件 / 父不可写）转 MeasurementError
    ——SEE-1666 §SPEC-007（QA 复验扩圈）：该产物写于整轮测量之后、
    报告落盘之前，失败必须具名，不裸 OSError。符号链接按基点行为
    跟随写出（Atlas 复核 R5：非裸抛形态，不在收口范围）。"""
    if not attribution_out:
        return None
    from .backup import MeasurementError

    out_p = Path(attribution_out)
    try:
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(
            json.dumps(artifact, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError as e:
        raise MeasurementError(
            f"attribution artifact write failed: {out_p}: {e}") from e
    return str(out_p)


def _arms_attr_raw(arms: tuple[dict, ...]) -> dict:
    """臂记录 → 原始归属边 map（``_attribution_section`` 的臂面拆分，
    radon 棘轮面；SEE-1738 tidy）。

    F-22（§SPEC-015）：无效臂的归属边不出场——跑过但被判 invalid 的
    臂与增量侧同形（arms 块缺席、判定行不出场、arms_state 保留 invalid
    块与具名原因）。"""
    return {arm["arm"]: arm.get("attribution")
            for arm in arms
            if arm.get("attribution") is not None
            and arm.get("state") != "invalid"}


def _gut_err_map_of(arms: tuple[dict, ...]) -> "dict | None":
    """臂记录 → GUT 报错面 map（``_attribution_section`` 的臂面拆分，
    radon 棘轮面；SEE-1738 tidy）。

    §SPEC-018（J-R1）：GUT 臂上行来的报错面 map（None = 不可得退回；
    {} = 已知空集，同样要落键——「基线没有报错」与「拿不到基线」
    分得开，§SPEC-003）。SEE-1733 ①f 真机实证：该 map 在臂记录的
    `attribution` 子块（`_collect_attribution` 的返回值，arms.py 装进
    record["attribution"]）——原读取读到记录顶层恒 None，地图源因此
    永远不可得。"""
    return next(
        ((a.get("attribution") or {}).get("gut_errors_map") for a in arms
         if isinstance(a, dict)
         and (a.get("attribution") or {}).get("gut_errors_map") is not None),
        None)


def _strip_gut_errors_map(arms_attr: dict) -> dict:
    """归属边 map 剔中间键 ``gut_errors_map``（``_attribution_section``
    的臂面拆分，radon 棘轮面；SEE-1738 tidy）。

    中间键 `gut_errors_map` 只作臂级读侧来源，不进图产物：正式键
    `arms.gut_full.gut_errors` 已承载同一内容（空面写 {}、不可得不写
    键）。留在臂块里会让图多带一个契约未描述的键，也会让 c3r6 录制件
    的地图指纹多出一条非预期漂移（DEF-1 键级对照的差异项）。CR-L：
    剔除与报错面是否可得无关——不可得时同样不得在图里留下 null。"""
    return {name: {k: v for k, v in (attr or {}).items()
                   if k != "gut_errors_map"}
            for name, attr in arms_attr.items()}


def _arms_attr_of(arms: tuple[dict, ...]) -> "tuple[dict, dict | None]":
    """臂记录 → (剔除中间键的归属边 map, GUT 报错面 map)——``_arms_attr_raw``
    → ``_strip_gut_errors_map`` 与 ``_gut_err_map_of`` 的编排（语义与拆分前
    逐位一致；SEE-1738 tidy）。"""
    return _strip_gut_errors_map(_arms_attr_raw(arms)), _gut_err_map_of(arms)


def _attribution_section(enabled: bool, arms: tuple[dict, ...],
                         recipe_hash: str, project_root: Path,
                         attribution_out: str | None,
                         causal: bool = False,
                         causal_sites: "list[dict] | None" = None,
                         file_sha256: "dict[str, str] | None" = None,
                         target_files: "list[str] | None" = None,
                         recipe_pristine_hash: str | None = None,
                         tests_face: "dict[str, str] | None" = None,
                         feature_sha256: "dict | None" = None,
                         prepared: "dict[str, dict] | None" = None,
                         baseline_meta: "dict | None" = None,
                       preflight_meta: "dict | None" = None) -> dict:
    """§SPEC-083：measurement 报告的 test_attribution 节（归属产物在
    attribution_out 非空时落盘，与报告共用同一 notes 列表）。

    默认关闭返回空 dict——报告形状零变化。"""
    if not enabled:
        return {}
    notes = list(_ATTRIBUTION_NOTES)
    if causal:
        notes.append(
            "causal (R2): call_deferred/create_timer creation sites inside "
            "instrumented files are wrapped so callbacks run under the "
            "creator's context; deferred callbacks triggered from engine "
            "internals, uninstrumented code/addons, or after shutdown remain "
            "unattributed — coverage is bounded by those call sites only")
    causal_meta = _attribution_causal_meta(causal, causal_sites)
    arms_attr, gut_err_map = _arms_attr_of(arms)
    artifact = _attribution_artifact(
        recipe_hash, recipe_pristine_hash, project_root, causal_meta,
        file_sha256, target_files, tests_face, arms, arms_attr, notes,
        gut_error_map=gut_err_map,
        instrumentable_lines=_instrumentable_lines_from_prepared(prepared),
        baseline_meta=baseline_meta,
        feature_sha256=feature_sha256,
        preflight_meta=preflight_meta)
    artifact_path = _attribution_write_artifact(artifact, attribution_out)
    return {"test_attribution": {
        "schema_version": ATTRIBUTION_SCHEMA,
        "enabled": True,
        "artifact": artifact_path,
        "file_sha256_count": len(file_sha256 or {}),
        "identity": _ATTRIBUTION_IDENTITY,
        "causal": causal_meta,
        "arms": {
            name: {k: amap.get(k) for k in _ATTRIBUTION_SUMMARY_KEYS}
            for name, amap in arms_attr.items()},
        "notes": notes,
    }}
