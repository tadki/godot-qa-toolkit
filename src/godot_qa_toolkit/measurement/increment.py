"""SEE-1581 方向① — attribution 映射增量重建（探索轮；SEE-1587 行级化）。

按变更分类计算失效面并重跑最小测试集，产出带 provenance 的增量映射
产物（schema 与全量归属产物同形，另附 `increment` 块）：

- 只改测试脚本 → 重跑该脚本、整体替换其全部行事实（test→lines /
  script→lines）与派生边；
- 改生产文件 → 失效面 = 触达该文件的测试（行事实反查）∪ 静态索引直连
  消费者（gdself depth==1），重跑候选脚本并整体替换其行事实；
- 新增生产文件 / recipe_hash 失配 / 校准到期 / 重跑面过大 → 回退全脸
  （内部转调 run_measurement，provenance.mode 标注原因）；
- 删除测试脚本 → 仅删边不重跑；改名 = 旧脚本删边 + 新脚本重跑。
- 删除生产文件（SEE-1610 §SPEC-N1，`prod_removed`）→ 失效面 = 行事实
  反查触达测试 ∪ 静态直连消费者，重跑并整体替换其行事实；旧图该文件
  死边从行事实主真值 purge（派生视图单源重算自动干净）；target 面/
  文件哈希/可插桩面同步剔除；
- 两臂都不认识的删除路径（§SPEC-046c）→ `untracked_removed` 零副作用
  车道；真·归不了类的路径（§SPEC-046d）→ 计划层 A-14 错误档，具名
  fail-loud 拒绝（不静默披露后照跑、不跑任何执行器）。

SEE-1587：行事实是主真值——file/function 视图与 line→tests 反查从合并后
行事实单源重算（`_derive_views_from_line_facts`），不独立拼接。

如实边界：车道事件计数（hit_events/rates/phases/hotspots）不做增量合并，
增量产物标记 `event_counts_stale: true`（结构统计 tests/files/pairs/
function_pairs/line_pairs 由合并后的行事实精确重算）。行为耦合超出圈定面、
单脚本运行与全脸运行的状态差异，都会体现为增量 vs 全量的边差分——差异
逐边披露，不用不一致的数据冒充新鲜（`diff_artifacts` 是差分的唯一出处）。
"""

from __future__ import annotations
from godot_qa_toolkit.digest import sha256_file

import json
import shutil
import sys
import time
from pathlib import Path

from godot_qa_toolkit.measurement.increment_runner import (
    execute_rerun_scripts,
    prepare_attr_templates,
)
from godot_qa_toolkit.measurement.attribution import (
    ATTRIBUTION_SCHEMA,
    _assemble_arm_state,
    _assemble_gherkin_arm_state,
    _derive_views_from_line_facts,
    _fid_by_line_from_registry,
    gherkin_feature_of,
    _line_facts_views,
    _line_pair_counts,
    _probe_surface_lines,
    build_attribution_map,
)
from godot_qa_toolkit.map_decision import (classify_changes, compute_invalidation,
    build_increment_plan,
    DEFAULT_RERUN_FULL_FACE_RATIO,
    DEFAULT_GHERKIN_RERUN_FULL_FACE_RATIO,
    baseline_gherkin_feature_keys,
    fid_file_of,
    script_name_of,)
from godot_qa_toolkit.measurement.shadowio import (
    _read_attr_merged,
    _read_registries,
)
from godot_qa_toolkit.measurement.orchestrator import (
    make_run_uuid,
    run_measurement,
)

from godot_qa_toolkit.measurement.increment_baseline import (
    _deleted_family_state,  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    IncrementError,
    _baseline_gherkin_dropped,
    _full_face_failure_cause,
    _gherkin_arm_out,
    _gherkin_facts_by_identity,
    _gherkin_scenarios_of_kept,
    _gherkin_views_from_lines,
    _identity_script_segment,
    _legacy_family_state,
    _line_to_features_view,
    _load_baseline_with_conservation,
    _merge_arm,
    _merge_gherkin_arm,
    _merged_identities,
    _merged_line_facts,
    _purge_removed_rels,
    _replace_surface_and_dead,
    load_baseline,
)
from godot_qa_toolkit.measurement.increment_verdict import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _RERUN_NOT_RUN_DETAIL,
    _canonical_verdict_dedup,
    _canonicalize_deleted_families,
    _canonicalize_one_family_entry,
    _disclose_unresolvable_legacy,
    _drop_gherkin_dropped,
    _drop_removed_test_identities,
    _gherkin_comparison_sets,
    _gherkin_failing_tests,
    _gherkin_leg_exec_source,
    _gherkin_rerun_all_passed,
    _gherkin_rerun_red_record,
    _is_rerun_timeout,
    _merge_plan_verdicts,
    _merged_test_verdicts,
    _merged_tests_face,
    _partition_rerun_executions,
    _rerun_evidence,
    _rerun_launch_failure,
    _rerun_not_run_shape,
    _script_scoped_failed,
    _strip_fresh_for_excluded,
    _verdict_add_new_identities,
    _verdict_case_a_concrete,
    _verdict_case_a_failures,
    _verdict_drop_removed,
    _verdict_gherkin_rerun,
    _verdict_identity_index,
    _verdict_per_script,
    _verdict_recompute_rerun,
)
from godot_qa_toolkit.measurement.increment_rerun import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _FWD_KEYS,
    _LINE_KEYS,
    _carried_gherkin_arm,
    _effective_targets,
    _increment_arms_block,
    _dropping_empty,
    _file_lists_dropping_empty,
    _gherkin_carry_and_state,
    _gherkin_leg_run,
    _gherkin_renewal_section,
    _gherkin_rerun_surface,
    _gut_leg_uninstrumented,
    _rel_keyed_dropping_removed,
    _resolve_merged_none_arm,
    _strip_fids_by_rel,
    _strip_lines_by_rel,
    diff_artifacts,
)

# SEE-1610 §SPEC-TH1 实测校准（KOL 824 文件/285 脚本 warm 副本）：增量墙钟
# ≈ 16s + 8.9s×重跑脚本数（S1 1.75%/5 脚本 → 60.5s，S2 37.5%/107 → 966s，
# S3 44.9%/128 → 1162s），暖全脸 223-227s——交叉点 ≈ 23.6 脚本（~8.3% 占比）。
# 0.5 在中位面上让增量比全脸慢 4.3-5.2 倍，故收紧到 0.05（≈14 脚本，帽内
# 增量仍 ≤ ~140s，保住 ≥38% 节省且留出噪声带余量）。









































def _deleted_family_state(baseline: dict, dropped_rels: "set[str]") -> dict:
    """删除面升级过渡家族态（C3-R24/N1）：从**基线**测试面现算（基线面
    含被删 rel，幸存者判定不受合并面新增同名脚本干扰）。"""
    return _legacy_family_state(dropped_rels,
                                baseline.get("tests_face") or {})


def run_attribution_increment(project_root: "str | Path",
                              target_files: list[str], recipe: dict,
                              baseline_path: str | Path,
                              changed_files: list[str],
                              out_path: "str | Path",
                              *, timeout_s: int = 180,
                              attribution_causal: bool = False,
                              calibration_every: int = 5,
                              rerun_full_face_ratio: float
                              = DEFAULT_RERUN_FULL_FACE_RATIO,
                              plan: "object" = None,
                              shard_width: int = 6,
                              gherkin_shards: int = 4,
                              current_env_hashes: bool = False) -> dict:
    """C3-R14（§SPEC-032③）插桩互斥外壳：增量腿同样把插桩文本写进源
    树，与测量臂共用 `<root>/.qa-cache/probe-rw.lock` 串行化。
    `plan`（C3-R32）：`map_plan.RefreshPlan`——两臂各自的动作与整份失效
    面随计划传入，腿只执行、不再决策（`_arm_full_gate` /
    `gherkin_arm_full_reason` 形参删除）。SEE-1806：账本路径传
    ``current_env_hashes=True``，产物两环境哈希取现值（缺省继承旧行为）。"""
    from godot_qa_toolkit.measurement.backup import probe_rw_lock

    if plan is None:
        # SEE-1771 r5：决策表 map_plan 已中立化为顶层共享基座——
        # 无计划入参时按同一决策核心现场构建（决策单源不变）。
        from godot_qa_toolkit.map_plan import FactorReport, decide
        _root = Path(project_root).resolve()
        _baseline = load_baseline(baseline_path)
        _since = int((_baseline.get("increment") or {})
                     .get("increments_since_full") or 0)
        from godot_qa_toolkit.measurement.toolchain import inject_toolchain
        _inputs, _extra = build_increment_plan(
            _root, inject_toolchain(_root, dict(recipe)), _baseline,
            changed_files, _since, calibration_every=calibration_every,
            rerun_full_face_ratio=rerun_full_face_ratio)
        plan = decide(FactorReport(True, tuple(_extra)), _inputs)
        if plan.gut.action == "error":
            # §SPEC-046d：真·归不了类的变更 → 具名失败（与四入口同语义；
            # 锁外早退，零 Godot 进程）
            raise IncrementError(plan.reason)

    with probe_rw_lock(project_root):
        return _run_attribution_increment_locked(
            project_root, target_files, recipe, baseline_path,
            changed_files, out_path, timeout_s=timeout_s,
            attribution_causal=attribution_causal,
            calibration_every=calibration_every,
            rerun_full_face_ratio=rerun_full_face_ratio,
            plan=plan, shard_width=shard_width,
            gherkin_shards=gherkin_shards,
            current_env_hashes=current_env_hashes)


def _run_increment_arm(root: Path, target_files: list[str], recipe: dict,
                       rerun: set[str], timeout_s: int,
                       causal: bool) -> tuple[float, dict, list[dict],
                                              dict[str, dict[int, str]]]:
    """在插桩副本上只跑 rerun 脚本，读回归属证据并聚合成臂级映射。
    返回 (读回+聚合秒数, fresh 边/行事实集, 逐脚本执行结果, fid_by_line_by_rel)
    ——fid 行映射覆盖全部目标文件（模板面），供合并侧派生视图单源重算。"""
    templates = prepare_attr_templates(root, target_files, recipe, causal)
    gut_dirs = list(recipe["gut_face"].get("dirs") or [])
    run_uuid = make_run_uuid()
    results, xdg_homes = execute_rerun_scripts(
        root, gut_dirs, sorted(rerun), timeout_s, templates, causal,
        run_uuid)
    t0 = time.monotonic()
    attr_by_rel = {
        rel: _read_attr_merged(root, run_uuid, rel, xdg_homes)
        for rel in templates}
    registries = _read_registries(root, run_uuid, xdg_homes)
    fid_by_line_by_rel = {rel: _fid_by_line_from_registry(it["registry"])
                          for rel, it in templates.items()}
    arm_map = build_attribution_map(
        "increment", attr_by_rel, registries,
        probe_lines_by_rel={rel: it["probe_lines"]
                            for rel, it in templates.items()},
        block_map_by_rel={rel: it["block_map"]
                          for rel, it in templates.items()},
        fid_by_line_by_rel=fid_by_line_by_rel)
    from godot_qa_toolkit.measurement.shadowio import force_rmtree

    for xdg in xdg_homes:
        force_rmtree(Path(xdg), "increment gut xdg")
    return (round(time.monotonic() - t0, 3), _group_fresh_edges(arm_map),
            results, fid_by_line_by_rel)


def _group_fresh_edges(inc_arm: dict) -> dict:
    out = {}
    for key in _FWD_KEYS + _LINE_KEYS:
        out[key] = {k: {r: list(ls) for r, ls in v.items()}
                    if key in _LINE_KEYS else list(v)
                    for k, v in (inc_arm.get(key) or {}).items()}
    return out












def _run_attribution_increment_locked(
        project_root: str | Path, target_files: list[str],
        recipe: dict, baseline_path: str | Path,
        changed_files: list[str], out_path: str | Path,
        *, timeout_s: int = 180,
        attribution_causal: bool = False,
        calibration_every: int = 5,
        rerun_full_face_ratio: float
        = DEFAULT_RERUN_FULL_FACE_RATIO,
        plan: "object" = None, shard_width: int = 6,
        gherkin_shards: int = 4,
        current_env_hashes: bool = False) -> dict:
    """增量重建主入口（含产物落盘与 provenance）。C3-R14：插桩互斥
    外壳。C3-R32：两臂动作与失效面随计划传入（`plan.inputs`），本函数
    只执行——GUT 臂重跑 `plan.gut.rerun`，feature 臂按 `plan.feature`
    分派；GUT 侧回退全量直达 `fallback_full_face`。"""
    root = Path(project_root).resolve()
    baseline = _load_baseline_with_conservation(baseline_path)
    t0 = time.monotonic()
    # D1：先存 raw recipe（toolchain 注入前）。回退全脸重建必须用它——
    # run_measurement 自行注入并据此计算 pristine hash；若传已注入配方，
    # pristine 会被写成注入域 hash → 映射永久"不新鲜"自锁。
    raw_recipe = dict(recipe)
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    recipe = inject_toolchain(root, dict(recipe))
    inputs = plan.inputs
    since_full = int(inputs.since_full or 0)
    classes = dict(inputs.classes or {})
    if plan.gut.action == "full":
        # GUT 侧回退全量必须传 **raw recipe**（run_measurement 自行注入
        # 并计算 pristine hash；传已注入配方会把 pristine 写成注入
        # hash → 映射永久"不新鲜"自锁）
        return fallback_full_face(root, target_files, raw_recipe, out_path,
                                   classes, plan.gut.reason,
                                   attribution_causal, timeout_s, t0,
                                   shard_width=shard_width,
                                   gherkin_shards=gherkin_shards)
    rerun = set(inputs.gut_rerun)
    removed = set(classes.get("prod_removed") or [])
    invalidation = {"rerun": rerun,
                    "dropped": set(inputs.gut_dropped),
                    "sources": dict(inputs.gut_sources or {})}
    # 删除文件不进插桩臂（无源码可模板化）；其边由合并侧 purge。
    arm_targets = [t for t in target_files if Path(t).is_file()]
    arm_exec_s, fresh, executions, fid_by_line_by_rel = _run_increment_arm(
        root, arm_targets, recipe, rerun, timeout_s, attribution_causal)
    # §SPEC-047：重跑账三分离——「没跑成」（拉起失败 / rc 缺失 / rc≠0 无
    # 失败名 / rc=0 零执行证据）= 这一轮续新不算数：具名失败、地图字节
    # 不变（修复后下一次命令自动重做）；超时 = 该脚本按名排除（旧行事
    # 实与判定原样继承，partial 披露）；跑成了但失败照旧逐名记红。
    ran, timed_out, not_run = _partition_rerun_executions(executions)
    if not_run:
        detail = "; ".join(f"script={e['script']} shape={e['shape']} "
                           f"detail={e['detail']}" for e in not_run)
        raise IncrementError(
            "gut rerun script did not run (arm=gut_full) — incremental "
            f"renewal voided (§SPEC-047: not-run is not red): {detail}")
    gut_excluded = sorted(set(timed_out))
    fresh = _strip_fresh_for_excluded(fresh, set(timed_out))
    # C3-R24（N1/§SPEC-038⑤）：升级过渡家族态从**基线**测试面现算
    # （基线面含被删 rel，幸存者判定不受合并面新增同名脚本干扰）。
    legacy_families = _deleted_family_state(baseline,
                                            set(invalidation["dropped"]))
    merged = _merge_arm(baseline["arms"]["gut_full"], fresh,
                        invalidation["dropped"], fid_by_line_by_rel,
                        removed_rels=removed,
                        legacy_families=legacy_families)
    # SEE-1631 §SPEC-016：gherkin 臂增量腿——只重跑失效 feature（与
    # gut_full 同粒度），其余 feature 原样继承；templates 为 attr 模板
    # （与 gut 重跑同一插桩文本单源）。
    invalidation, gherkin_rerun, gherkin_dropped, fresh_gherkin, \
        gh_executions, gh_exec_s, merged_gherkin, arm_invalid_reason, \
        gh_comparison = _gherkin_renewal_section(
            baseline, root, arm_targets, recipe, classes, invalidation,
            removed, plan, timeout_s, attribution_causal)
    # SEE-1631 §SPEC-025：verdict 表守恒——重跑身份按新执行结果重算
    # （脚本级执行账 out 解析失败名），未重跑身份原样继承，删除剔除。
    merged_verdicts, merge_collisions, gh_disclosure = _merge_plan_verdicts(
        baseline, root, classes, ran, rerun, invalidation["dropped"],
        removed, fresh_gherkin, gh_executions, gherkin_rerun,
        gherkin_dropped, merged, merged_gherkin, legacy_families,
        arm_invalid_reason, gh_comparison=gh_comparison)
    # §SPEC-050 GUT 腿对照：基线绿、本轮红的脚本多跑一次不插桩 GUT
    # （无新红零额外进程）；对照结果路由 + 台账随产物。
    gut_cmp, gut_cmp_draft = _gut_leg_uninstrumented(
        root, recipe, merged_verdicts, baseline, rerun, timeout_s)
    # §SPEC-057：feature 腿对照绿的声明草稿经 `_verdict_gherkin_rerun`
    # 的 disclosure 接上（此前调用点丢弃返回值 → 草稿缺席）；两腿同轮
    # 都有草稿时合在同一 `suspected_intolerance_draft` 键下。
    suspected_draft = list(gut_cmp_draft or []) + \
        list(gh_disclosure.get("draft") or [])
    artifact = _build_increment_artifact(
        baseline, merged, recipe, root, classes,
        sorted(rerun), invalidation, since_full, arm_exec_s,
        executions, merged_gherkin=merged_gherkin,
        gh_exec_s=gh_exec_s, gh_executions=gh_executions,
        merged_verdicts=merged_verdicts, merge_collisions=merge_collisions,
        gherkin_arm_full_reason=plan.feature_arm_full_reason,
        gherkin_arm_invalid_reason=arm_invalid_reason,
        gut_excluded_tests=gut_excluded,
        gh_uninstrumented=gh_comparison, gut_uninstrumented=gut_cmp,
        suspected_draft=suspected_draft,
        current_env_hashes=current_env_hashes)
    return _increment_emit(root, out_path, artifact, merged, classes, rerun,
                           invalidation, arm_exec_s, t0)



































































def _rerun_error_disclosure(executions: "list[dict] | None") -> "list[dict]":
    """C3-R25（N6）/C3-R26（D2）披露键：执行异常与不可归因账的具名披露
    （超时 / 拉起失败 / rc 缺失 / rc=0 且零执行证据）。§SPEC-047 起对应
    脚本的处置是「没跑成 = 续新作废（不出判定行）」与「超时 = 按名排除
    （判定原样继承）」——本列表只作执行证据披露，不再承载判定语义。"""
    out: "list[dict]" = []
    for r in executions or []:
        script = str(r.get("script") or "")
        err = r.get("error")
        if err or r.get("rc") is None:
            out.append({"script": script,
                        "error": str(err or "rc missing")})
            continue
        ev = r.get("evidence")
        if (int(r.get("rc") or 0) == 0 and isinstance(ev, dict)
                and not (ev.get("executed") or ev.get("pairs")
                         or ev.get("failing"))):
            out.append({"script": script,
                        "error": "unattributable: rc=0 with zero "
                                 "execution evidence (no script headers, "
                                 "no failure pairs, no failing names)"})
    return out








def _build_increment_artifact(baseline: dict, merged: dict, recipe: dict,
                              root: Path, classes: dict, rerun_list: list[str],
                              invalidation: dict, since_full: int,
                              arm_exec_s: float,
                              executions: list[dict] | None = None, *,
                              merged_gherkin: "dict | None" = None,
                              gh_exec_s: float = 0.0,
                              gh_executions: "list[dict] | None" = None,
                              merged_verdicts: "dict | None" = None,
                              merge_collisions: "list[dict] | None" = None,
                              gherkin_arm_full_reason: "str | None" = None,
                              gherkin_arm_invalid_reason: "str | None" = None,
                              gut_excluded_tests: "list[str] | None" = None,
                              gh_uninstrumented: "dict | None" = None,
                              gut_uninstrumented: "dict | None" = None,
                              suspected_draft: "list | None" = None,
                              current_env_hashes: bool = False
                              ) -> dict:
    removed = set(classes.get("prod_removed") or [])
    carried_gherkin, merged_verdicts, gh_state_out = \
        _gherkin_carry_and_state(baseline, removed, merged_gherkin,
                                 merged_verdicts, gherkin_arm_full_reason,
                                 gherkin_arm_invalid_reason,
                                 gherkin_dropped=invalidation.get(
                                     "gherkin_dropped"))
    # §SPEC-048：两臂臂状态块按同一张表取值——GUT 增量（部分合并/纯
    # 继承档）= 继承基线（缺键补 None）+ `pairs` 按合并后行事实重算 +
    # 超时排除披露（§SPEC-047）。
    gut_state_out = _assemble_arm_state(
        (baseline.get("arms_state") or {}).get("gut_full"),
        pairs=int(merged.get("pairs") or 0),
        excluded_tests=(sorted(gut_excluded_tests)
                        if gut_excluded_tests else None))
    targets = _effective_targets(baseline, root, removed)
    env_pristine = baseline.get("recipe_hash_pristine")
    if current_env_hashes:
        from godot_qa_toolkit.toolchain_face import fresh_recipe_hash

        env_pristine = fresh_recipe_hash(str(root))
    return {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": recipe["recipe_hash"],
        "recipe_hash_pristine": env_pristine,
        # C3-R28（D4）：建图时事实沿基线继承（配置面可构建性由全量重建
        # 重新写入；增量不改写）
        "recipe_buildable": baseline.get("recipe_buildable"),
        # C3-R15（定案 4/§SPEC-016）：feature 内容指纹随增量产物前进，
        # 供 status/增量的 feature 失效面对账（per-feature 重跑通道）。
        "feature_sha256": (recipe.get("gherkin_face") or {})
        .get("feature_sha256") or {},
        "project_root": str(root),
        "identity": baseline.get("identity"),
        "causal": baseline.get("causal"),
        "file_sha256": _merged_file_sha(root, baseline, classes),
        "target_files": targets,
        "tests_face": _merged_tests_face(root, baseline, classes),
        "instrumentable_lines": _merged_instrumentable_lines(root, baseline,
                                                             classes),
        # §SPEC-029 表 #5/#6（C3-R5 项1）：生产内容指纹——场景/资源/数据
        # 文本与生产 .gd 同类，增量产物必须携带（否则续新后第一条命令即
        # 报"116 new universe files"）。按当前树现算（内容变更/新增/删除
        # 同一套逻辑）。
        "production_content_sha256": _merged_production_content(
            root, baseline, classes),
        # SEE-1631 §SPEC-021/025：arms 块（tidy 拆分 _increment_arms_block）
        # + verdict 表守恒（未重跑身份原样继承、重跑身份按新执行结果重算、
        # 删除剔除；缺表 = 消费方具名 fail-loud，不得当空红集）。
        "arms": _increment_arms_block(baseline, merged, classes,
                                      carried_gherkin),
        "test_verdicts": merged_verdicts if merged_verdicts is not None
        else dict(baseline.get("test_verdicts") or {}),
        # C3-R22（D4）：升级过渡的规范身份去重披露（旧 basename 条目被
        # 规范条目替换 / 无法恢复的旧条目保留）——与全量建图的
        # identity_collisions 同键（空列表常态键在场）。
        "identity_collisions": list(merge_collisions or []),
        "arms_state": {**dict(baseline.get("arms_state") or {}),
                       "gut_full": gut_state_out,
                       **({"gherkin": gh_state_out}
                          if (carried_gherkin or gherkin_arm_invalid_reason)
                          else {})},
        "baseline_failures_meta": baseline.get("baseline_failures_meta"),
        # §SPEC-050：声明草稿随产物出报告块（空 = 键缺席，与全量路径
        # suspected_intolerance_draft 同构）
        **({"suspected_intolerance_draft": suspected_draft}
           if suspected_draft else {}),
        "notes": list(baseline.get("notes") or []),
        "increment": _increment_ledger(
            baseline, classes, rerun_list, invalidation, since_full,
            arm_exec_s, gh_exec_s, gh_executions, executions,
            gherkin_arm_full_reason,
            gh_uninstrumented=gh_uninstrumented,
            gut_uninstrumented=gut_uninstrumented),
    }


def _increment_ledger(baseline: dict, classes: dict, rerun_list: list[str],
                      invalidation: dict, since_full: int, arm_exec_s: float,
                      gh_exec_s: float, gh_executions: "list[dict] | None",
                      executions: "list[dict] | None",
                      feature_full_code: "str | None" = None,
                      gh_uninstrumented: "dict | None" = None,
                      gut_uninstrumented: "dict | None" = None) -> dict:
    """增量台账块（C3-R28 零行为拆分）。D5：臂级全量时 mode/reason 携带
    具名原因（feature 臂重建；对外响应 mode 仍取 status 预言的
    full/increment）。C3-R32（I6/O-7/C-7）：两臂全量归零（
    `fallback_full_face` 自写 0）；增量管线一律 +1——含臂级全量
    （清零会让 GUT 校准被无限推迟，X5/X15）。"""
    return {
        "mode": feature_full_code or "incremental",
        "reason": feature_full_code,
        "base_recipe_hash": baseline.get("report_recipe_hash"),
        "changed_files": classes,
        "rerun_scripts": rerun_list,
        "dropped_scripts": sorted(invalidation["dropped"]),
        "rerun_sources": invalidation["sources"],
        "gherkin_rerun_features": sorted(
            invalidation.get("gherkin_rerun") or []),
        "gherkin_dropped_features": sorted(
            invalidation.get("gherkin_dropped") or []),
        "increments_since_full": since_full + 1,
        "calibration_policy": ("full face every N increments or on "
                               "hash mismatch / new prod file / "
                               "oversized rerun surface (deleted prod "
                               "files stay incremental: edge purge + "
                               "toucher rerun, SEE-1610 §SPEC-N1); "
                               "gherkin features rerun per invalidation "
                               "surface, own ratio cap (SEE-1631 "
                               "§SPEC-016)"),
        "event_counts_stale": True,
        "arm_exec_s": arm_exec_s,
        "gherkin_leg_exec_s": gh_exec_s,
        "gherkin_leg_executions": gh_executions or [],
        "rerun_executions": executions or [],
        # C3-R25（N6）披露键保留：§SPEC-047 起这些账的处置是「没跑成 =
        # 续新作废 / 超时 = 按名排除」，不再是保守记红——披露仅作执行
        # 证据（对应脚本不出判定行或原样继承）
        "rerun_execution_errors": _rerun_error_disclosure(executions),
        # §SPEC-050：不插桩对照进两条增量腿（键名 Bachi 定；空对照键缺席）
        **({"gherkin_uninstrumented": gh_uninstrumented}
           if gh_uninstrumented else {}),
        **({"gut_uninstrumented": gut_uninstrumented}
           if gut_uninstrumented else {}),
    }

def _merged_production_content(root: Path, baseline: dict,
                               classes: dict) -> "dict[str, str]":
    """生产内容指纹继承（§SPEC-029 表 #5/#6）：基线指纹 + 变更/新增
    重算 + 删除剔除；范围不可闭合时继承基线（不归零）。"""
    import hashlib

    from godot_qa_toolkit.measurement.classify import production_content_files, ScopeError

    face = dict(baseline.get("production_content_sha256") or {})
    try:
        content = production_content_files(root)
    except ScopeError:
        return face
    for rel in content:
        p = Path(root) / rel
        if not p.is_file():
            face.pop(rel, None)
            continue
        face[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    for rel in classes.get("prod_removed", []):
        face.pop(rel, None)
    # C3-R9 退回1：已删除的非脚本内容文件不再在盘上（上面的重算循环扫
    # 不到它们）——陈旧指纹条目必须剔除，否则装填后复检永不过期
    on_disk = set(content)
    for rel in list(face):
        if rel not in on_disk:
            face.pop(rel, None)
    return face



def _merged_file_sha(root: Path, baseline: dict,
                     classes: dict) -> dict:
    """基线文件哈希继承 + 变更生产文件按当前内容重算、删除文件剔除
    （增量新鲜绑定）。"""
    shas = dict(baseline.get("file_sha256") or {})
    for rel in classes.get("prod_changed", []) + classes.get("prod_new", []):
        p = Path(root) / rel
        if p.is_file():
            shas[rel] = sha256_file(p)
    for rel in classes.get("prod_removed", []):
        shas.pop(rel, None)
    return shas

def _merged_instrumentable_lines(root: Path, baseline: dict,
                                 classes: dict) -> dict:
    """探针面（可插桩行全集）继承 + 变更生产文件按当前源码重算——
    与模板构建同源（instrument_blocks），行级主真值的测量宇宙随之更新。"""
    surface = dict(baseline.get("instrumentable_lines") or {})
    from godot_qa_toolkit.coverage.runner import instrument_blocks
    for rel in classes.get("prod_changed", []) + classes.get("prod_new", []):
        p = Path(root) / rel
        if not p.is_file():
            surface.pop(rel, None)
            continue
        src = p.read_text(encoding="utf-8")
        _tpl, probe_lines, block_map = instrument_blocks(
            src, "gqt-surface-computation.txt", runtime_sink=False)
        surface[rel] = _probe_surface_lines(probe_lines, block_map)
    for rel in classes.get("prod_removed", []):
        surface.pop(rel, None)
    return surface

def fallback_full_face(root: Path, target_files: list[str], recipe: dict,
                        out_path: str | Path, classes: dict, reason: str,
                        causal: bool, timeout_s: int, t0: float, *,
                        renew_deadline: "float | None" = None,
                        renew_budget_s: "int | float | None" = None,
                        renew_budget_source: str = "",
                        shard_width: int = 6,
                        gherkin_shards: int = 4) -> dict:
    # D1：新增生产文件必须并入重建 target 面——否则 brand_new.gd 永远
    # 不进图（回退仅重建基线 targets 时新文件被静默漏测）。
    # SEE-1610 §SPEC-N1：已删除文件从重建 target 面剔除（基线继承的
    # target 列表可能仍含删除 rel——auto 续新路径以基线 target_files 为入参）。
    targets = [t for t in target_files if Path(t).is_file()]
    for rel in classes.get("prod_new") or []:
        abs_path = str((Path(root) / rel).resolve())
        if abs_path not in targets:
            targets.append(abs_path)
    report = run_measurement(root, targets, recipe,
                           timeout_s=timeout_s, test_attribution=True,
                           attribution_causal=causal,
                           attribution_out=str(out_path),
                           renew_deadline=renew_deadline,
                           renew_budget_s=renew_budget_s,
                           renew_budget_source=renew_budget_source,
                           shard_width=shard_width,
                           gherkin_shards=gherkin_shards)
    # L-A2：失败全量重建（坏脚本 / 超时分片等）→ 具名错误指向臂门原因，
    # 不再落成下游 `attribution map missing arms.gut_full` 的文案错位
    # （report ok=False 或产物缺有效臂 = 重建没成立，fail-loud、旧图不变）。
    from godot_qa_toolkit.map_error_types import MapContractError

    cause = _full_face_failure_cause(report)
    if cause is not None:
        raise MapContractError(
            f"fallback full-face rebuild failed: {cause}")
    artifact_path = Path(out_path)
    if artifact_path.is_file():
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        # SEE-1666 §SPEC-006（SEE-1660 原 #4）：GUT 侧全量回退的
        # `mode` 只装形态值 `full`，原因码只在 `reason`（消费方
        # truth_select 续新台账事件随契约同步，披露不变少）。
        artifact["increment"] = {
            "mode": "full",
            "base_recipe_hash": None,
            "changed_files": classes,
            "increments_since_full": 0,
            "reason": reason,
        }
        artifact_path.write_text(
            json.dumps(artifact, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return {
        "mode": "full",
        "reason": reason,
        "artifact": str(artifact_path),
        "changed": classes,
        "canonical_ok": bool(report.get("ok")),
        "wall_s": round(time.monotonic() - t0, 3),
    }


def _increment_emit(root: Path, out_path, artifact: dict, merged: dict,
                    classes: dict, rerun: set, invalidation: dict,
                    arm_exec_s, t0: float) -> dict:
    """产物落盘（父目录自建）+ 增量报告组装（provenance/merged_stats）。"""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(artifact, ensure_ascii=False, indent=2),
                     encoding="utf-8")
    return {
        "mode": "incremental",
        "artifact": str(out_p),
        "changed": classes,
        "rerun_scripts": sorted(rerun),
        "dropped": sorted(invalidation["dropped"]),
        "rerun_sources": {k: v for k, v in
                          invalidation["sources"].items()
                          if k in set(rerun)},
        "merged_stats": {k: merged[k] for k in
                         ("tests", "scripts", "files", "pairs",
                          "function_pairs")},
        "event_counts_stale": True,
        "wall_s": round(time.monotonic() - t0, 3),
        "arm_exec_s": arm_exec_s,
    }
