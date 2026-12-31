"""SEE-1831② 零行为拆分：增量重建的基线加载与家族归并——基线读取/两臂 gherkin 合并、身份规范化、家族归并与面替换。自 increment.py 物理迁出；`_merge_arm`/`_merge_gherkin_arm` 等归并主体按职责聚为本模块，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.measurement.attribution import ATTRIBUTION_SCHEMA, _derive_views_from_line_facts, _line_pair_counts, _line_facts_views

from pathlib import Path

import json

def _full_face_failure_cause(report: dict) -> "str | None":
    """L-A2：从失败全量重建的 report 提取**主测臂**（gut_full）的
    臂门原因——gherkin 臂 invalid 不构成全量失败（其 invalid 态在产物
    中照常披露，消费方按 §SPEC-039/015 容忍）。None = 主测臂健康。"""
    for arm in report.get("arms") or []:
        if isinstance(arm, dict) and arm.get("arm") == "gut_full" \
                and arm.get("state") not in ("valid", "disabled", None):
            return f"gut_full: {arm.get('invalid_reason')}"
    return None


class IncrementError(Exception):
    """增量入参/基线违例（CLI 转领域 JSON）。"""


def load_baseline(path: str | Path) -> dict:
    try:
        baseline = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IncrementError(f"baseline load failed: {e}") from e
    if baseline.get("schema_version") != ATTRIBUTION_SCHEMA:
        raise IncrementError(
            f"baseline schema {baseline.get('schema_version')!r} != "
            f"{ATTRIBUTION_SCHEMA!r}")
    arm = (baseline.get("arms") or {}).get("gut_full")
    if not isinstance(arm, dict) or "test_to_files" not in arm:
        raise IncrementError("baseline missing arms.gut_full edge maps")
    return baseline


def _load_baseline_with_conservation(baseline_path: str | Path) -> dict:
    """C3-R14（§SPEC-025）表守恒入口检查：基线缺 `test_verdicts` 键 →
    增量会补出空表冒充守恒（MapView 的"表在场"检查反而通过）。
    具名拒绝，走全量。（C3-R32 决策表 §3 的「两处入口预检」核对结论：
    两处文案各有既有测试钉住（test_c3r14），按派单约束两处都保留。）"""
    baseline = load_baseline(baseline_path)
    if "test_verdicts" not in (baseline or {}):
        raise IncrementError(
            "incremental rebuild refused: baseline map is missing "
            "`test_verdicts` (§SPEC-025 table conservation) — rebuild "
            "the attribution map from scratch")
    return baseline


def _baseline_gherkin_dropped(baseline: dict,
                              classes: dict[str, list[str]]) -> set[str]:
    """SEE-1631 §SPEC-016：删除 feature 键集（边剔除、无重跑）。"""
    from godot_qa_toolkit.gherkin.addon import normalize_feature_key

    out: set[str] = set()
    for rel in classes.get("feature_removed", []):
        out.add(normalize_feature_key(Path(rel).stem))
    return out


def _gherkin_facts_by_identity(facts: "dict | None",
                               skip_feature_keys: set[str]) -> dict:
    """按 feature key 过滤拷贝行事实（身份 → {rel: [lines] } 浅拷贝，
    行列表独立复制；skip 命中身份所属 feature 的整身份剔除）。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    out: dict = {}
    for i, by_rel in (facts or {}).items():
        if gherkin_feature_of(str(i)) in skip_feature_keys:
            continue
        out[i] = {r: list(ls) for r, ls in by_rel.items()}
    return out


def _merged_line_facts(sources: "list[dict]",
                       removed_rels: set[str]) -> "dict[str, dict[str, set]]":
    """多源行事实同键合并（先到先建槽位，removed_rels 的边剔除）。"""
    merged: dict[str, dict[str, set]] = {}
    for src in sources:
        for i, by_rel in src.items():
            slot = merged.setdefault(i, {})
            for r, ls in by_rel.items():
                if r in removed_rels:
                    continue
                slot.setdefault(r, set()).update(ls)
    return merged


def _gherkin_scenarios_of_kept(scenarios: "dict | None",
                               skip_feature_keys: set[str]) -> dict:
    """按 feature key 过滤 scenario 视图（skip 命中身份所属 feature 的
    整条剔除；值原样保留引用——与全量产物同口径）。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    return {i: v for i, v in (scenarios or {}).items()
            if gherkin_feature_of(str(i)) not in skip_feature_keys}


def _merge_gherkin_arm(baseline_gherkin: "dict | None",
                       fresh: "dict | None",
                       rerun_keys: set[str],
                       dropped_keys: set[str],
                       removed_rels: set[str]) -> "dict | None":
    """SEE-1631 §SPEC-016：gherkin 臂增量合并（与 gut_full 同口径）。

    重跑 feature 的身份整体替换为 fresh；删除 feature 与被删除生产文件
    触达的边剔除；其余 feature 原样继承（行事实逐位不变）。行事实是主
    真值——feature/scenario 视图与计数从合并后行事实单源重算。基线无
    gherkin 臂 → fresh 原样（无重跑键时 None）。"""
    keep_skip = rerun_keys | dropped_keys
    base_facts = _gherkin_facts_by_identity(
        (baseline_gherkin or {}).get("test_to_lines"), keep_skip)
    base_script_facts = _gherkin_facts_by_identity(
        (baseline_gherkin or {}).get("script_to_lines"), keep_skip)
    fresh_facts = _gherkin_facts_by_identity(
        (fresh or {}).get("test_to_lines"), set())
    fresh_script_facts = _gherkin_facts_by_identity(
        (fresh or {}).get("script_to_lines"), set())
    test_to_lines = _merged_line_facts([base_facts, fresh_facts],
                                       removed_rels)
    script_to_lines = _merged_line_facts([base_script_facts,
                                          fresh_script_facts], removed_rels)
    if not test_to_lines and not script_to_lines:
        return None
    from godot_qa_toolkit.measurement.attribution import (
        _derive_views_from_line_facts,
        _line_pair_counts,
    )

    derived = _derive_views_from_line_facts(test_to_lines, script_to_lines,
                                            None)
    scenarios = _gherkin_scenarios_of_kept(
        (baseline_gherkin or {}).get("gherkin_scenarios"), keep_skip)
    scenarios.update({i: v for i, v in ((fresh or {}).get(
        "gherkin_scenarios") or {}).items()})
    line_pairs, script_line_pairs = _line_pair_counts(test_to_lines,
                                                      script_to_lines)
    unmapped = int(((fresh if fresh is not None else baseline_gherkin)
                    or {}).get("gherkin_unmapped_identities") or 0)
    return _gherkin_arm_out(derived, test_to_lines, script_to_lines,
                            scenarios, unmapped, line_pairs,
                            script_line_pairs)


def _gherkin_arm_out(derived: dict, test_to_lines: dict, script_to_lines: dict,
                     scenarios: dict, unmapped: int, line_pairs: int,
                     script_line_pairs: int) -> dict:
    """合并后派生数据 → gherkin 臂 payload（与全量相同的序列化出口：
    derived 内是 set 形态，直接落盘会 JSON 爆炸——SEE-1587 口径：视图
    永不裸奔）。"""
    from godot_qa_toolkit.measurement.attribution import (
        _attribution_view_block,
        _line_facts_views,
    )

    return {
        **_attribution_view_block(derived),
        **_line_facts_views(test_to_lines, script_to_lines,
                            derived["line_to_tests"]),
        "feature_to_lines": _gherkin_views_from_lines(test_to_lines),
        "line_to_features": _line_to_features_view(test_to_lines),
        "gherkin_scenarios": scenarios,
        "gherkin_unmapped_identities": unmapped,
        "tests": len(derived["test_to_files"]),
        "scripts": len(derived["script_to_files"]),
        "files": len(derived["file_to_tests"]),
        "pairs": sum(len(v) for v in derived["test_to_files"].values()),
        "script_pairs": sum(len(v) for v in derived["script_to_files"]
                            .values()),
        "function_pairs": sum(len(v) for v in derived["test_to_functions"]
                              .values()),
        "line_pairs": line_pairs,
        "script_line_pairs": script_line_pairs,
    }


def _gherkin_views_from_lines(test_to_lines: dict) -> dict:
    """合并后行事实 → feature_to_lines（单源重算，与全量口径一致）。"""
    from godot_qa_toolkit.measurement.attribution import _gherkin_views

    return _gherkin_views(test_to_lines)["feature_to_lines"]


def _line_to_features_view(test_to_lines: dict) -> dict:
    from godot_qa_toolkit.measurement.attribution import _gherkin_views

    return _gherkin_views(test_to_lines)["line_to_features"]


def _identity_script_segment(identity) -> str:
    """身份 → 脚本段（test 身份取 `::` 前段；script 车道键无 `::` 时取
    整键）。"""
    return str(identity).partition("::")[0]


def _legacy_family_state(dropped_rels: "set[str] | None",
                         tests_face: "dict | None") -> dict:
    """C3-R24（N1/§SPEC-038⑤）：删除面的升级过渡家族态——basename →
    (族是否全删, 幸存 rel 列表)。旧 basename 形态身份无法按路径定向：
    唯一幸存者可改写规范形态，多幸存者无法消歧只能披露，整族全删才可
    剔除。`tests_face` 兼容基线面与删除后合并面两种口径（幸存者按
    `rel not in dropped_rels` 判定，两口径同结果）。"""
    out: dict[str, tuple] = {}
    for rel in dropped_rels or ():
        base = Path(rel).name
        if base in out:
            continue
        survivors = [r for r in (tests_face or {})
                     if Path(r).name == base and r not in dropped_rels]
        out[base] = (not survivors, survivors)
    return out


def _merged_identities(key: str, arm: dict, fresh: dict, dropped: set[str],
                       replace_segments: set[str], replace_bases: set[str],
                       legacy_dead_bases: "set[str] | None") -> dict:
    """同语义合并：dropped 删边（完整路径身份精确匹配；升级过渡旧
    basename 键仅整族已删才剔除）+ replace 整体替换（规范键按完整路径、
    旧键按 basename——D4 升级过渡语义不回退）+ 其余身份原样保留 +
    fresh 注入。C3-R24（N1/决策 16）：basename 只是「选哪些脚本来跑」
    的入口，不得反向放大到边面。"""
    base = {}
    for identity, value in (arm.get(key) or {}).items():
        sc = _identity_script_segment(identity)
        if sc.startswith("res://"):
            if sc[len("res://"):] in dropped or sc in replace_segments:
                continue
        elif Path(sc).name in replace_bases \
                or (legacy_dead_bases
                    and Path(sc).name in legacy_dead_bases):
            continue
        base[identity] = value
    for identity, value in (fresh.get(key) or {}).items():
        base[identity] = value
    return base


def _purge_removed_rels(test_to_lines: dict, script_to_lines: dict,
                        removed_rels: set[str]) -> tuple[dict, dict]:
    """SEE-1610 §SPEC-N1：从合并后行事实剔除已删除生产文件的全部边
    （触达身份已整体替换，purge 是死边兜底）。"""
    def strip(by_ident: dict) -> dict:
        return {i: {r: ls for r, ls in by_rel.items()
                    if r not in removed_rels}
                for i, by_rel in by_ident.items()}
    return strip(test_to_lines), strip(script_to_lines)


def _replace_surface_and_dead(fresh: dict,
                              legacy_families: "dict | None"
                              ) -> "tuple[set[str], set[str], set[str] | None]":
    """替换面与升级过渡死族（C3-R24/N1/决策 16）：规范 res:// 键按完整
    路径替换；旧 basename 键沿用 basename 口径——D4 升级过渡语义不回退；
    整族已删的 basename 集来自删除家族态（basename 只是「选哪些脚本」
    入口，不得反向放大到边面）。"""
    replace_segments = {_identity_script_segment(i) for i in
                        (fresh.get("test_to_files") or {})}
    replace_segments |= {_identity_script_segment(k) for k in
                         (fresh.get("script_to_files") or {})}
    replace_bases = {Path(s).name for s in replace_segments}
    dead_bases = {base for base, (dead, _surv)
                  in (legacy_families or {}).items() if dead} or None
    return replace_segments, replace_bases, dead_bases


def _merge_arm(arm: dict, fresh: dict, dropped: set[str],
               fid_by_line_by_rel: "dict[str, dict[int, str]] | None" = None,
               removed_rels: "set[str] | None" = None,
               legacy_families: "dict | None" = None) -> dict:
    """按身份替换/删边合并一张臂级映射；行事实同语义合并（重跑脚本
    整体替换、删除脚本删边、其余身份原样保留），file/function 视图与
    line→tests 反查从合并后行事实单源重算（SEE-1587：视图永不独立拼接）。
    `removed_rels`（SEE-1610 §SPEC-N1）＝已删除生产文件：从合并后行事实
    purge 该文件的全部边（触达身份已整体替换，purge 是死边兜底）。
    `legacy_families`（C3-R24/§SPEC-038⑤）＝删除面升级过渡家族态。
    结构性统计精确重算。"""
    replace_segments, replace_bases, dead_bases = \
        _replace_surface_and_dead(fresh, legacy_families)
    test_to_lines = _merged_identities(
        "test_to_lines", arm, fresh, dropped, replace_segments,
        replace_bases, dead_bases)
    script_to_lines = _merged_identities(
        "script_to_lines", arm, fresh, dropped, replace_segments,
        replace_bases, dead_bases)
    if removed_rels:
        test_to_lines, script_to_lines = _purge_removed_rels(
            test_to_lines, script_to_lines, removed_rels)
    # file/function 边不再独立合并：从合并后行事实派生（行事实是主真值）。
    derived = _derive_views_from_line_facts(test_to_lines, script_to_lines,
                                            fid_by_line_by_rel)
    test_to_files = derived["test_to_files"]
    script_to_files = derived["script_to_files"]
    test_to_functions = derived["test_to_functions"]
    script_to_functions = derived["script_to_functions"]
    file_to_tests = derived["file_to_tests"]
    file_to_scripts = derived["file_to_scripts"]
    line_to_tests = derived["line_to_tests"]
    line_pairs, script_line_pairs = _line_pair_counts(test_to_lines,
                                                      script_to_lines)
    return {
        "tests": len(test_to_files),
        "scripts": len(script_to_files),
        "files": len(file_to_tests),
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in test_to_functions.values()),
        "line_pairs": line_pairs,
        "script_line_pairs": script_line_pairs,
        "test_to_files": {k: sorted(v)
                          for k, v in sorted(test_to_files.items())},
        "test_to_functions": {k: sorted(v)
                              for k, v in sorted(test_to_functions.items())},
        "script_to_files": {k: sorted(v)
                            for k, v in sorted(script_to_files.items())},
        "script_to_functions": {k: sorted(v)
                                for k, v in sorted(script_to_functions.items())},
        "file_to_tests": {k: sorted(v)
                          for k, v in sorted(file_to_tests.items())},
        "file_to_scripts": {k: sorted(v)
                            for k, v in sorted(file_to_scripts.items())},
        **_line_facts_views(test_to_lines, script_to_lines, line_to_tests),
    }


def _deleted_family_state(baseline: dict, dropped_rels: "set[str]") -> dict:
    """删除面升级过渡家族态（C3-R24/N1）：从**基线**测试面现算（基线面
    含被删 rel，幸存者判定不受合并面新增同名脚本干扰）。"""
    return _legacy_family_state(dropped_rels,
                                baseline.get("tests_face") or {})
