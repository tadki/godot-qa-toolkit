"""SEE-1831② 零行为拆分：增量重建的重跑执行与合并兜底——gut 重跑臂（`_run_increment_arm`）、gherkin 腿执行/续跑面（`_gherkin_renewal_section`）、裁剪助手、None 臂兜底与 `_gherkin_carry_and_state` 合并态组装、全脸回退（`fallback_full_face`）与产物 diff。自 increment.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.map_decision import baseline_gherkin_feature_keys, fid_file_of

from godot_qa_toolkit.measurement.attribution import _assemble_gherkin_arm_state, _fid_by_line_from_registry, build_attribution_map

from godot_qa_toolkit.measurement.increment_runner import prepare_attr_templates, execute_rerun_scripts

from godot_qa_toolkit.measurement.orchestrator import make_run_uuid


from pathlib import Path

import json
import sys

import time

from godot_qa_toolkit.measurement.increment_baseline import (

    _baseline_gherkin_dropped,

    _merge_gherkin_arm,

)

def _gherkin_rerun_surface(root: Path, invalidation: dict,
                           arm_full_reason: "str | None") -> "set[str]":
    """gherkin 重跑面（零行为拆分）：失效面；臂级全量 = 全部盘上
    feature（同一盘上检测源）。"""
    if not arm_full_reason:
        return set(invalidation.get("feature_rerun") or [])
    from godot_qa_toolkit.map_facts import features_disk_sha256

    return set(features_disk_sha256(root))


def _gherkin_leg_run(root: Path, gherkin_rerun: "set[str]", templates: dict,
                     recipe: dict, causal: bool, timeout_s: int
                     ) -> "tuple[dict | None, list[dict], float, str | None, dict | None]":
    """gherkin 腿调用。C3-R31（决策 25/§SPEC-039）：腿失败（预检 / 编译 /
    适配器 / suite 一族——全量重建会记该臂 invalid 的同一族；
    C3-R32/C-4：补 `MeasurementError`）不抛出、不降级——返回该臂
    invalid 的具名原因，由调用方把 feature 臂记为 invalid + 原因
    （GUT 臂原样继承、命令成功、地图回到新鲜）；其余异常原样抛出
    （fail-loud）。"""
    if not gherkin_rerun:
        return None, [], 0.0, None, None
    from godot_qa_toolkit.measurement.increment_runner import run_gherkin_increment_leg
    from godot_qa_toolkit.coverage.evidence import make_run_uuid
    from godot_qa_toolkit.gherkin.addon import AddonError
    from godot_qa_toolkit.gherkin.run import GherkinRunError
    from godot_qa_toolkit.gherkin.suite import SuiteError
    from godot_qa_toolkit.measurement.errors import MeasurementError

    t_gh = time.monotonic()
    try:
        fresh_gherkin, gh_executions, gh_comparison = \
            run_gherkin_increment_leg(
                root, sorted(gherkin_rerun), templates, recipe, causal,
                make_run_uuid(), timeout_s)
    except (GherkinRunError, SuiteError, AddonError, MeasurementError) as e:
        reason = f"feature arm rebuild failed: {type(e).__name__}: {e}"
        print(f"measure: feature arm invalid — {reason}; GUT arm "
              f"results kept (decision 25: arms decoupled)", file=sys.stderr)
        return None, [], 0.0, reason, None
    if gh_comparison is not None:
        # 台账/产物 JSON 可序列化：对照集合转排序列表（成员判定 `in`
        # 语义不变）
        gh_comparison = {k: (sorted(v) if isinstance(v, (set, frozenset))
                             else v)
                         for k, v in gh_comparison.items()}
    return fresh_gherkin, gh_executions, \
        round(time.monotonic() - t_gh, 3), None, gh_comparison


def _gherkin_renewal_section(
        baseline: dict, root: Path, arm_targets: "list[str]",
        recipe: dict, classes: dict, invalidation: dict,
        removed: "set[str]", plan: "object",
        timeout_s: int, causal: bool
        ) -> "tuple[dict, set[str], set[str], dict | None, list[dict], float, dict | None, str | None, dict | None]":
    """gherkin 臂段（C3-R32：按计划执行 feature 臂动作）：

    - full：整臂替换——重跑面 = 全部盘上 feature（腿成功即整臂替换，
      I8 键集 = 盘上键集；基线有盘上无的键补记 dropped，O-8）
    - rerun：按计划重跑面部分合并
    - clean：零进程只清（删除键剔除，R9/O-3(a)）
    - keep：零进程原样继承
    腿失败（L2）仍返回计划重跑面（C-11：失败轮台账不丢审计面）与臂
    invalid 具名原因。"""
    action = plan.feature.action
    if action == "full":
        gherkin_rerun = _gherkin_rerun_surface(root, invalidation,
                                               plan.feature.reason)
        from godot_qa_toolkit.map_facts import features_disk_sha256

        gherkin_dropped = sorted(
            set(baseline_gherkin_feature_keys(baseline))
            - set(features_disk_sha256(root)))
    elif action == "clean":
        gherkin_rerun = set()
        gherkin_dropped = set(plan.inputs.feature_dropped)
    elif action == "rerun":
        gherkin_rerun = set(plan.inputs.feature_rerun)
        gherkin_dropped = _baseline_gherkin_dropped(baseline, classes)
    else:
        gherkin_rerun = set()
        gherkin_dropped = _baseline_gherkin_dropped(baseline, classes)
    templates = prepare_attr_templates(root, arm_targets, recipe, causal)
    fresh_gherkin, gh_executions, gh_exec_s, arm_invalid_reason, \
        gh_comparison = _gherkin_leg_run(
            root, gherkin_rerun, templates, recipe, causal, timeout_s)
    if arm_invalid_reason:
        # C-11：失败轮台账记计划键（`gherkin_rerun` 原样返回）。
        # §SPEC-059e（FR-5）：早退前同样把两个计划键并进 `invalidation`
        # ——`_increment_ledger` 从 invalidation 取
        # `gherkin_rerun` / `gherkin_dropped`（此前只在成功路径并键，
        # 失败轮的落盘台账是 `[]`，C-11 的审计面只在返回值上成立）。
        invalidation = {**invalidation,
                        "gherkin_rerun": sorted(gherkin_rerun),
                        "gherkin_dropped": sorted(gherkin_dropped)}
        return (invalidation, gherkin_rerun, gherkin_dropped, None, [],
                0.0, None, arm_invalid_reason, gh_comparison)
    baseline_gherkin = (baseline.get("arms") or {}).get("gherkin")
    if action == "full" and fresh_gherkin is not None:
        # I8：整臂替换——产物 feature 键集 = 盘上键集（腿账逐名重算的
        # 行事实整臂进场，基线键不残留）
        merged_gherkin = fresh_gherkin
    elif isinstance(baseline_gherkin, dict) and baseline_gherkin or \
            fresh_gherkin:
        merged_gherkin = _merge_gherkin_arm(
            baseline_gherkin, fresh_gherkin,
            rerun_keys=gherkin_rerun, dropped_keys=gherkin_dropped,
            removed_rels=removed)
    else:
        merged_gherkin = None
    invalidation = {**invalidation,
                    "gherkin_rerun": sorted(gherkin_rerun),
                    "gherkin_dropped": sorted(gherkin_dropped)}
    return (invalidation, gherkin_rerun, gherkin_dropped, fresh_gherkin,
            gh_executions, gh_exec_s, merged_gherkin, None, gh_comparison)


def _strip_lines_by_rel(by_ident: "dict | None",
                        removed_rels: set[str]) -> dict:
    """行事实剔除已删除生产文件的边（行列表 sorted 拷贝，身份原序保留）。"""
    return {i: {r: sorted(ls) for r, ls in by_rel.items()
                if r not in removed_rels}
            for i, by_rel in (by_ident or {}).items()}


def _strip_fids_by_rel(by_ident: "dict | None",
                       removed_rels: set[str]) -> dict:
    """fn 视图剔除已删除生产文件的 fid（fid 列表 sorted 拷贝）。"""
    return {i: sorted(f for f in (fids or [])
                      if fid_file_of(f) not in removed_rels)
            for i, fids in (by_ident or {}).items()}


def _dropping_empty(mapping: dict) -> dict:
    """丢弃空值条目（列表/字典视图共用的收尾过滤，顺序保留）。"""
    return {k: v for k, v in mapping.items() if v}


def _file_lists_dropping_empty(by_ident: "dict | None",
                               removed_rels: set[str]) -> dict:
    """file 列表剔除已删除生产文件并丢弃空列表身份（与既有全量口径一致）。"""
    stripped = {i: sorted(f for f in (files or [])
                          if f not in removed_rels)
                for i, files in (by_ident or {}).items()}
    return _dropping_empty(stripped)


def _rel_keyed_dropping_removed(mapping: "dict | None",
                                removed_rels: set[str]) -> dict:
    """rel 键视图（file_to_* / line_to_*）剔除已删除生产文件的键。"""
    return {r: v for r, v in (mapping or {}).items()
            if r not in removed_rels}


def _carried_gherkin_arm(baseline: dict,
                         removed_rels: set[str]) -> "dict | None":
    """SEE-1631 §SPEC-004：增量产物的 gherkin 臂继承（无 feature 失效面）。

    身份稳定原样继承；已删除生产文件的边全视图剔除（行事实/file 反查/
    fn 视图/feature 视图/计数），不残留死边。基线无 gherkin 臂 → None
    （arms.gherkin 键不出场，X56：不凭空造臂）；基线 disabled 占位
    （空 dict）→ {} 原样保留（R8c：E+ 但为 {}，状态保持 disabled 9 键）。"""
    garm = (baseline.get("arms") or {}).get("gherkin")
    if not isinstance(garm, dict):
        return None
    if not garm:
        # R8c/X24：disabled 占位臂原样保留空 dict（不做剔除加工）
        return {}
    out = {k: v for k, v in garm.items()
           if k not in ("test_to_lines", "script_to_lines", "line_to_tests",
                        "test_to_files", "script_to_files", "file_to_tests",
                        "file_to_scripts", "test_to_functions",
                        "script_to_functions", "feature_to_lines",
                        "line_to_features")}

    test_to_lines = _strip_lines_by_rel(garm.get("test_to_lines"),
                                        removed_rels)
    script_to_lines = _strip_lines_by_rel(garm.get("script_to_lines"),
                                          removed_rels)
    test_to_files = _file_lists_dropping_empty(garm.get("test_to_files"),
                                               removed_rels)
    script_to_files = _file_lists_dropping_empty(garm.get("script_to_files"),
                                                 removed_rels)
    file_to_tests = _rel_keyed_dropping_removed(garm.get("file_to_tests"),
                                                removed_rels)
    file_to_scripts = _rel_keyed_dropping_removed(garm.get("file_to_scripts"),
                                                  removed_rels)
    test_to_functions = _dropping_empty(
        _strip_fids_by_rel(garm.get("test_to_functions"), removed_rels))
    script_to_functions = _dropping_empty(
        _strip_fids_by_rel(garm.get("script_to_functions"), removed_rels))
    line_to_tests = _rel_keyed_dropping_removed(garm.get("line_to_tests"),
                                                removed_rels)
    feature_to_lines = _dropping_empty(
        _strip_lines_by_rel(garm.get("feature_to_lines"), removed_rels))
    line_to_features = _rel_keyed_dropping_removed(
        garm.get("line_to_features"), removed_rels)
    out.update({
        "test_to_lines": test_to_lines, "script_to_lines": script_to_lines,
        "line_to_tests": line_to_tests,
        "test_to_files": test_to_files, "script_to_files": script_to_files,
        "file_to_tests": file_to_tests, "file_to_scripts": file_to_scripts,
        "test_to_functions": test_to_functions,
        "script_to_functions": script_to_functions,
        "feature_to_lines": feature_to_lines,
        "line_to_features": line_to_features,
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in test_to_functions.values()),
        "line_pairs": sum(len(ls) for by_rel in test_to_lines.values()
                          for ls in by_rel.values()),
        "script_line_pairs": sum(len(ls) for by_rel in script_to_lines.values()
                                 for ls in by_rel.values()),
    })
    return out


def _resolve_merged_none_arm(baseline: dict, removed: set,
                             gherkin_dropped: "set | None"
                             ) -> "dict | None":
    """§SPEC-059f（FR-6）：merged_gherkin 为 None 时的继承解析（tidy 先例
    的零行为拆分——`_gherkin_carry_and_state` 的合并为空分支独立成函数）。

    基线有真值臂而合并结果为空时，回落与否由「删除键是否触及基线臂
    feature 键」判定——触及（删光全部 feature 等）= 合并已判定臂出场
    （决策表 R9：删除键移除、0 行），不得回落继承基线臂（已删 feature
    的幽灵臂会留到下一次全量重建）；未触及（纯重跑/继承轮腿未产出行
    事实——重跑键的旧行事实全被换出面）→ §SPEC-004 原样继承不变。
    基线无臂 / disabled 占位（真值 dict 之外）回落语义照旧（X56 不凭空
    造臂 / R8c 占位原样保留）。"""
    base_arm = (baseline.get("arms") or {}).get("gherkin")
    if not (isinstance(base_arm, dict) and base_arm):
        return _carried_gherkin_arm(baseline, removed)
    dropped = set(gherkin_dropped or ())
    arm_keys = set(base_arm.get("feature_to_lines") or {})
    if dropped & arm_keys:
        return None
    return _carried_gherkin_arm(baseline, removed)


def _gherkin_carry_and_state(baseline: dict, removed: set,
                             merged_gherkin: "dict | None",
                             merged_verdicts: "dict | None",
                             gherkin_arm_full_reason: "str | None",
                             gherkin_arm_invalid_reason: "str | None",
                             gherkin_dropped: "set | None" = None
                             ) -> "tuple[dict | None, dict | None, dict]":
    """feature 臂继承解析 + arms_state 单源装配（原样搬动的三段）：
    carried 解析（invalid 臂行事实不出场）、判定表 gherkin 行剥离、
    I1 四档装配（整臂替换的证据键从腿账取出——`leg_evidence` 由腿内
    同一读回函数现算，随整臂进场、装配期剥离，不进产物 arms 块）。"""
    # SEE-1631 §SPEC-016：gherkin 臂继承（merged_gherkin None = 基线无
    # gherkin 臂，arms.gherkin 键不出场）；删除生产文件触达的 gherkin 边
    # 同步 purge。
    # C3-R31（决策 25/§SPEC-039）：feature 臂本轮 invalid → 行事实不出场
    # （arms.gherkin 缺省、判定表无 gherkin:// 行），GUT 臂原样继承。
    # §SPEC-059f（FR-6）：合并为空的回落解析单点在
    # `_resolve_merged_none_arm`（删除键触及基线臂 → 臂出场不回落；
    # 未触及 → §SPEC-004 原样继承；基线无臂/占位照旧）。
    carried_gherkin = merged_gherkin
    if carried_gherkin is None:
        carried_gherkin = _resolve_merged_none_arm(baseline, removed,
                                                   gherkin_dropped)
    if gherkin_arm_invalid_reason:
        carried_gherkin = None
    # C3-R31（§SPEC-039）：判定表无 gherkin:// 行——invalid 臂的判定
    # 不出场（装配点保证产物形态，任一调用方一致）。
    merged_verdicts = merged_verdicts if merged_verdicts is not None else \
        dict(baseline.get("test_verdicts") or {})
    if gherkin_arm_invalid_reason:
        merged_verdicts = {k: v for k, v in merged_verdicts.items()
                           if not str(k).startswith("gherkin://")}
    # C3-R32（I1/C-3）：arms_state.gherkin 单源装配（§2.4 四档）。
    leg_evidence = None
    if gherkin_arm_full_reason and not gherkin_arm_invalid_reason and \
            isinstance(carried_gherkin, dict):
        leg_evidence = carried_gherkin.pop("leg_evidence", None)
    gh_state_out = _assemble_gherkin_arm_state(
        baseline, carried_gherkin, invalid_reason=gherkin_arm_invalid_reason,
        leg_evidence=leg_evidence,
        whole_arm=bool(gherkin_arm_full_reason and not gherkin_arm_invalid_reason
                       and carried_gherkin))
    return carried_gherkin, merged_verdicts, gh_state_out


def _gut_leg_uninstrumented(root: Path, recipe: dict, merged_verdicts: dict,
                            baseline: dict, rerun: set, timeout_s: int
                            ) -> "tuple[dict, list]":
    """§SPEC-050 GUT 增量腿对照：重跑后出现「基线绿、本轮红」的测试的
    脚本，多跑一次不插桩 GUT；不插桩通过的新红测试记
    `suspected_intolerant`（附声明草稿），其余沿基线或记 new；没有新红的
    脚本零额外 GUT 进程。返回 (对照结果, 声明草稿)。

    §SPEC-056（QA-R13b HIGH-N1）：候选只取本轮 GUT 重跑面里的 **GUT
    脚本身份**（决策 16：完整 `res://` 路径）——`gherkin://` 等其他车道的
    红行不进对照、也不被对照结果改写（feature 腿的判定与声明草稿在
    GUT 对照之后保持不变）。"""
    from godot_qa_toolkit.measurement.increment_runner import (
        _apply_gut_uninstrumented, run_uninstrumented_gut_scripts,
    )

    baseline_verdicts = baseline.get("test_verdicts") or {}
    new_red_scripts: set[str] = set()
    for ident, entry in (merged_verdicts or {}).items():
        script = str(ident).split("::", 1)[0]
        if not script.startswith("res://"):
            continue  # 非 GUT 车道（feature 等）——不进 GUT 对照
        if Path(script).name not in (rerun or set()):
            continue  # 不在本轮 GUT 重跑面内
        if entry.get("verdict") != "red":
            continue
        base = baseline_verdicts.get(ident) or {}
        if base.get("verdict") == "red":
            continue
        new_red_scripts.add(Path(script).name)
    if not new_red_scripts:
        return {}, []
    gut_dirs = list(recipe.get("gut_face", {}).get("dirs") or [])
    scripts = sorted(new_red_scripts)
    comparison = run_uninstrumented_gut_scripts(root, gut_dirs, scripts,
                                                timeout_s)
    applied = _apply_gut_uninstrumented(merged_verdicts, baseline_verdicts,
                                        comparison)
    comparison["suspected"] = applied["suspected"]
    comparison["no_execution_evidence"] = applied["no_execution_evidence"]
    return comparison, applied["draft"]






def diff_artifacts(a_doc: dict, b_doc: dict) -> dict:
    """两张归属产物的逐边差分（file/function 边 + 行事实三元组）。

    返回每张边的 {added_count, removed_count, added_edges(截断 200),
    removed_edges(截断 200)}——added = 仅 b 有，removed = 仅 a 有。
    行事实边按 (identity, rel, line) 三元组粒度差分。"""
    def edges(doc: dict, key: str) -> dict[str, set[str]]:
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        return {k: set(v) for k, v in (arm.get(key) or {}).items()}

    def line_edges(doc: dict, key: str) -> dict[str, set[str]]:
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        out: dict[str, set[str]] = {}
        for identity, by_rel in (arm.get(key) or {}).items():
            for rel, lines in by_rel.items():
                edge = f"{identity} -> {rel}"
                out.setdefault(edge, set()).update(
                    str(ln) for ln in lines)
        return out

    def _diff(a: dict, b: dict) -> dict:
        added = sorted(f"{k} -> {x}" for k, v in b.items()
                       for x in v - a.get(k, set()))
        removed = sorted(f"{k} -> {x}" for k, v in a.items()
                         for x in v - b.get(k, set()))
        return {
            "added_count": len(added), "removed_count": len(removed),
            "added_edges": added[:200], "removed_edges": removed[:200],
        }

    out = {}
    for key in _FWD_KEYS:
        out[key] = _diff(edges(a_doc, key), edges(b_doc, key))
    for key in _LINE_KEYS:
        out[key] = _diff(line_edges(a_doc, key), line_edges(b_doc, key))
    return out


# SEE-1631 §SPEC-016：gherkin 臂自身的重跑比例上限（与 gut_full 同语义的
# 经济性闸——重跑面超过基线 feature 数 × cap 时，整臂全脸回退更便宜）。
# 校准基准待 KOL 复测由 Owner 判定；初值沿用 gut 侧实测口径。
_FWD_KEYS = ("test_to_files", "test_to_functions",
             "script_to_files", "script_to_functions")


_LINE_KEYS = ("test_to_lines", "script_to_lines")






def _effective_targets(baseline: dict, root: Path,
                       removed: set[str]) -> list[str]:
    """SEE-1610 §SPEC-N1：target 面剔除已删除文件（abs/rel 双形态匹配——
    target_files 存储格式随入口不同）。"""
    removed_abs = {str((root / r).resolve()) for r in removed}
    return [t for t in (baseline.get("target_files")
                        or sorted((baseline.get("file_sha256") or {})))
            if t not in removed and str(Path(t).resolve()) not in removed_abs]


def _increment_arms_block(baseline: dict, merged: dict, classes: dict,
                          carried_gherkin: "dict | None") -> dict:
    """arms 块：gut_full 保守并集 + gherkin 臂按存在性出场。

    SEE-1610 D1：增量产物无法重测未归属事件——保守并集（基线名单
    ∪ 本轮变更/新增文件）供 test 筛选闭包整文件面判定。
    SEE-1631 §SPEC-016：gherkin 臂 feature 粒度增量——重跑键整体替换、
    其余原样继承（不因增量被静默清空）；超比例上限才具名整臂回退
    （行事实由全脸重建重绑）。"""
    arms: dict = {"gut_full": {
        **merged,
        "unattributed_files": sorted(
            set((baseline.get("arms", {}).get("gut_full") or {})
                .get("unattributed_files") or [])
            | set(classes.get("prod_changed") or [])
            | set(classes.get("prod_new") or []))}}
    if carried_gherkin is not None:
        # C3-R32（R8c/X24）：disabled 占位臂 = 空 dict 原样出场（None =
        # 基线无臂，键不出场）；部分合并/整臂替换/纯继承按各自档出场。
        arms["gherkin"] = carried_gherkin
    return arms
