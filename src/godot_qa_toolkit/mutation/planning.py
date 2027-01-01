"""SEE-1594 BTIDY（零行为拆分）：mutation 父层规划——单文件规划（收集
→ 差分 → prefilter → budget → 分片）、行级/fn 分组、baseline 预跑与
farm 槽制备。自 executor.py 原行段物理迁移；`_plan_file_chunks`、
`_line_group_chunks`、`_precompute_baselines` 分解为 ≤50 行阶段函数。

**patch seam 纪律**：被测试钉在 `executor.*` 上的名字（`run_mutation` /
`budget_on_retry` / `_apply_coverage_prefilter` / `_run_baseline_snapshot`
/ `_baseline_key` / `_BASELINE_FAILURE_REASONS` / `baseline_in_farm_requested`
/ settled 契约）一律经 `_x()` 运行时从 executor 模块命名空间解析——调用
链与拆分前逐点等价。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

from godot_qa_toolkit.stagetiming import StageClock
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2; from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.mutation.planner import (reuse_disclosure_from_plan, scene_hash_for,
                      selection_scripts_for_gate, store_face_digest)
from godot_qa_toolkit.grammar_override import GrammarDriftError
from godot_qa_toolkit.mutation.equivalent import EquivalenceLedgerError
from godot_qa_toolkit.mutation.sitegate import decide as gate_decide
from godot_qa_toolkit.mutation.identity import WORKER_SCHEME, certificate_valid
from godot_qa_toolkit.mutation.reporting import _mutant_record
from godot_qa_toolkit.mutation.runner import (DEFAULT_BASELINE_DIRTY_TRIGGER, _resolve_auto_glob,
                     _res_path_of)
from godot_qa_toolkit.coverlink import MAP_PATH_METADATA_INCONSISTENT

from godot_qa_toolkit.mutation.planning_baseline import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _auto_scan_tests_glob,
    _baseline_globs,
    _ensure_shared_baseline,
    _precompute_baselines,
    _prepare_baseline_root,
    _provision_farm_slot,
    _x,
)
from godot_qa_toolkit.mutation.planning_lines import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _attach_chunk_selection,
    _fid_of_line,
    _fn_group_chunks,
    _line_chunk_for,
    _line_group_chunks,
    _line_map_sets,
    _line_partitions,
    _split_group_chunk,
)




def _warn_site_scale(f: str, raw_total: int,
                     mutation_warning: int | None) -> str | None:
    """§SPEC-1420-01：位点数超告警线 → 父层发一次告警，返回提示文本。

    按截断前全量位点数判定（budget 截断不掩盖规模问题）；未超线返回 None。"""
    if mutation_warning is None or raw_total <= mutation_warning:
        return None
    print(f"mutation-warning: {raw_total} mutation sites exceed "
          f"--mutation-warning {mutation_warning} in {f} — consider "
          f"splitting this file", file=sys.stderr)
    return (f"{raw_total} mutation sites exceed "
            f"--mutation-warning {mutation_warning} — consider "
            f"splitting this file")


def _plan_collect(f: str) -> tuple:
    """收集变异位点；异常按 error 契约定终态。返回
    (src, collected, raw_total, settled_or_None, None)。"""
    try:
        src = open(f, encoding="utf-8").read()
        collected = _x("_collect_mutations")(src, f)
        return src, collected, len(collected), None, None
    except GrammarDriftError:
        # SEE-1769 ①e-2：漂移不落 settled_error——具名上抛（cli.main 转信封）
        raise
    except Exception as e:
        return None, None, None, _x("_settled_error")(f, e), None


def _plan_resolve_gate(tests_glob, f, project_root, selection_meta,
                       select_mode, clock, raw_total, budget,
                       mutation_warning):
    """规模告警 → 选面解析 → no_sites / zero_ref 终态门。
    返回 (glob, selection_meta, attention, settled_or_None)。"""
    # §SPEC-1420-01：告警由父层发一次（并发 worker 不重复）——按截断前
    # 全量位点数判定，budget 截断不掩盖规模问题。
    attention = _warn_site_scale(f, raw_total, mutation_warning)
    selection_meta = dict(selection_meta or {})
    with clock.stage("test_scan"):
        # §SPEC-032/D1：run 阶段零续新（prepare 专用）
        glob, selection_meta = _resolve_auto_glob(tests_glob, f,
                                                  project_root,
                                                  selection_meta,
                                                  select_mode=select_mode,
                                                  )
    # 负/零 budget 与零位点同态：无执行面即 no_sites（jobs=0 契约），
    # 不得触发 baseline/prewarm。
    if raw_total <= 0 or budget <= 0:
        return glob, selection_meta, attention, _x("_settled_no_sites")(
            f, bool(glob))
    # E2（§SPEC-501）+ SEE-1581：自动面 glob=None 且 fresh 映射判零测试
    # （zero_ref）→ settled 披露记录；显式审计面 → tests_glob None 即
    # 全量面继续。
    if glob is None and selection_meta.get("zero_ref"):
        from godot_qa_toolkit.mutation.testscan import disclose_zero_ref, zero_ref_short_circuit_result
        disclose_zero_ref(f)
        return glob, selection_meta, attention, zero_ref_short_circuit_result(f)
    return glob, selection_meta, attention, None


def _plan_diff_phase(src, collected, f, project_root, identity,
                     worker_channel, mutate_all, glob,
                     binary_kind, tests_scripts=None, budget=0,
                     reuse_coverage=True, selection_meta=None,
                     clock=None, select_mode="full") -> tuple:
    """manifest 构建 + 身份注入（D-1 同通道同键）+ resume store 载入 +
    等价账本询问（B1，每文件恰一次）+ sitegate 固定顺序（A7）。

    返回 (header_hash, mutants, scope_hashes, identity, store2, plan,
    eq_disclosure, face, ledger, gate)。SEE-1756 A2/A3：复用门带证书选面
    门与测试面摘要（store face 与父层判定同源——worker 分片经 payload
    携带同值）。"""
    header_hash, spans, mutants, scope_hashes = build_manifest(
        src, f, collected)
    from godot_qa_toolkit.mutation.worker_channel import identity_for_target
    identity, _route, _scheme = identity_for_target(
        identity, project_root, _res_path_of(f, project_root), worker_channel)
    face = store_face_digest(glob, tests_scripts,
                             project_root=project_root)
    scene = scene_hash_for(project_root, f)
    store2 = ResumeStoreV2(project_root, f, glob, binary_kind=binary_kind,
                           identity=identity, face_digest=face,
                           scene_hash=scene)
    old_manifest = store2.load_manifest()
    entries = store2.load_entries()
    # SEE-1756 B1：等价账本唯一询问入口（位点标定后、排运行计划之前）；
    # 项目账本 schema 不合法 → 具名 fail-loud（零位点执行）。
    from godot_qa_toolkit.mutation import equivalent as _equiv
    ledger = _equiv.query_file(project_root, src, mutants,
                               file_label=f, scopes=scope_hashes)
    clock = clock or StageClock()
    prefilter_disclosures: dict = {}
    # B08-1：直接读选面元数据里的账本标识（coverlink.selection_map_path
    # 调用清零，helper 本身归 B08-2 退役）；S2.2 哨兵语义本地保留——
    # source=runtime_mapping 而无标识 → 元数据不一致哨兵（绝不误报
    # explicit --tests、绝不默认重猜）。
    _sel_mapping = (selection_meta or {}).get("mapping")
    map_path = (_sel_mapping or {}).get("path")
    if not map_path and (selection_meta or {}).get("source") \
            == "runtime_mapping":
        map_path = MAP_PATH_METADATA_INCONSISTENT
    # 契约 5 粒度：行级选面下按「位点所在行的测试组」算选面与摘要。
    from godot_qa_toolkit.mutation import planner as _planner_mod
    from godot_qa_toolkit.mutation.planner import site_granularity
    site_faces, site_selections, mapped_by_line, instrumentable_lines = \
        site_granularity(project_root, f, src, mutants, selection_meta or {},
                         select_mode)
    rel_for_fold = None
    from pathlib import Path as _P
    root_abs = str(_P(str(project_root)).resolve())
    f_abs = _P(str(f)).resolve().as_posix()
    if f_abs.startswith(root_abs):
        rel_for_fold = f_abs[len(root_abs):].lstrip("/")

    # steer-8：覆盖段判定收敛到共用实现（与串行自规划同一出处）；
    # 解析链单源 = mutation.prefilter.resolve_coverage_for_prefilter——SEE-1770
    # seam 二选一后 planning 不再持有适配器，经 executor 缝
    # _apply_coverage_prefilter → planner 适配器消费同一链（_x seam 保持
    # planning 侧可注入，行组折行走 sitefold）。
    from godot_qa_toolkit.mutation.sitefold import fold_for_file as _fold_for_file
    from functools import partial as _partial
    _coverage = _planner_mod.coverage_gate_callback(
        mapped_by_line=mapped_by_line,
        fold_fn=(_partial(_fold_for_file, root_abs, rel_for_fold, src=src)
                 if rel_for_fold is not None else None),
        reuse_coverage=reuse_coverage,
        prefilter=lambda pool: _x("_apply_coverage_prefilter")(
            pool, f, project_root, glob, binary_kind,
            reuse_coverage, identity=identity,
            tests_scripts=tests_scripts,
            disclosures=prefilter_disclosures, map_path=map_path),
        clock=clock, instrumentable=instrumentable_lines)

    gate = gate_decide(
        mutants=mutants, header_hash=header_hash, scopes=scope_hashes,
        old_manifest=old_manifest, entries=entries, equivalent=ledger.matches,
        mutate_all=mutate_all, addressed=False,
        cert_validator=lambda kb: certificate_valid(kb, project_root),
        face_digest=face,
        selection_scripts=selection_scripts_for_gate(
            project_root, glob, tests_scripts),
        face_complete=glob is None, scene_hash=scene,
        coverage=_coverage, budget=budget,
        budget_fn=_x("budget_on_retry"),
        site_faces=site_faces, site_selections=site_selections)
    # prefilter 披露随 gate 回传（ctx 注入 summary.coverage_prefilter 源）
    gate.prefilter_disclosures = prefilter_disclosures
    return (header_hash, mutants, scope_hashes, identity, store2,
            gate.diff_plan, ledger.system_pruned, face, ledger, gate)


def _shared_baseline_phase(f, project_root, glob, jobs, timeout_s,
                           baselines) -> "object | None":
    """共享 baseline 取用（prefilter/budget 已在 sitegate 内落定）。"""
    return _ensure_shared_baseline(project_root, glob, jobs, timeout_s,
                                   baselines)


def _plan_serial_finish(f, project_root, budget, timeout_s, glob,
                        binary_kind, timeout_factor, mutate_all, baseline,
                        run_id, reuse_coverage, identity, worker_channel,
                        select_mode, selection_meta,
                        break_on_baseline_failure: bool = False,
                        kill_bail: bool | None = None,
                        baseline_break_trigger: str =
                        DEFAULT_BASELINE_DIRTY_TRIGGER,
                        reuse: dict | None = None):
    """差分后零执行（全 reused / budget=0）：串行路径收尾（零 mutant
    GUT + 1 baseline 锚）。父层已预跑的共享 baseline 快照必须注入
    （SEE-1420 QA 实证：不注入则 run_mutation「永远实测」再跑一轮）。
    HB-1（SEE-1668）：显式透传实际触发旗标名（SEE-1660 原 #8 移除模块级
    全局后，本路径不得回退缺省名）；缺省值与旧行为逐字一致。
    SEE-1717 §SPEC-014：reuse 在场时把父层差分复用披露并入收尾 summary
    （全复用形态不得丢失 resumed/diff_skipped/证书键）。"""
    r = _x("run_mutation")(
        f, project_root, budget=budget,
        timeout_s=timeout_s, tests_glob=glob,
        binary_kind=binary_kind,
        mutation_warning=None, timeout_factor=timeout_factor,
        mutate_all=mutate_all,
        precomputed_baseline=baseline,
        progress={"run_id": run_id, "worker": "serial",
                  "total": 0},
        reuse_coverage=reuse_coverage,
        identity=identity,
        worker_channel=worker_channel,
        select_mode=select_mode,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail)
    r["summary"].setdefault("jobs", 1)
    from godot_qa_toolkit.mutation.testscan import selection_disclosure
    r["summary"].update(selection_disclosure(selection_meta))
    if reuse:
        r["summary"].update(reuse)
    return r


def _plan_serial_chunk(f, project_root, budget, timeout_s, glob, binary_kind,
                       timeout_factor, mutate_all, selection_meta,
                       select_mode, raw_total, attention, run_id,
                       executed_list, identity, worker_channel) -> dict:
    """baseline 快照失败 → 该文件整卷退回串行单任务（worker 自跑
    baseline 并自建差分报告——父层不注入，防重复计数）。"""
    return {
        "file": f, "project_root": project_root, "budget": budget,
        "timeout_s": timeout_s, "tests_glob": glob, "serial": True,
        "selection_meta": selection_meta, "selection_mode": select_mode,
        "binary_kind": binary_kind,
        "timeout_factor": timeout_factor, "total_sites": raw_total,
        "attention": attention, "mutate_all": mutate_all,
        "progress": {"run_id": run_id, "worker": "serial",
                     "total": len(executed_list)},
        "identity": identity,
        "worker_channel": worker_channel,
    }


def _plan_grouped_chunks(f, project_root, select_mode, glob, binary_kind,
                         executed_list, src, baseline, timeout_factor,
                         timeout_s, budget, mutate_all, attention, run_id,
                         identity, worker_channel, selection_meta,
                         raw_total, ctx, jobs=None, face=None) -> tuple:
    """SEE-1587：行级（默认）按实际位点的 frozenset(line→tests) 签名分组，
    同签名共享一个 glob；fn 为显式校准视图（按包围函数分组）。基线仍用
    文件级并集面——既有失败集是超集，killed 判定语义不变。
    SEE-1691 §SPEC-003：行级组内按 mutant 分片（jobs 驱动）。
    返回 (chunks, ctx, settled_or_None)。"""
    if select_mode == "line":
        chunks, groups, no_mapped = _line_group_chunks(
            f, project_root, glob, binary_kind, executed_list,
            selection_meta, baseline, timeout_factor, timeout_s,
            budget, mutate_all, attention, run_id=run_id,
            identity=identity, worker_channel=worker_channel,
            total_sites=raw_total, src=src, jobs=jobs, face=face)
        # SEE-1691 §SPEC-003：分片数随编排上下文披露（父层 summary 注入
        # chunk_slices；并发钳制披露按分片数计算，不再仅由组数钳制）。
        ctx["chunk_slices"] = len(chunks)
        # SEE-1691 §SPEC-001：折叠映射与不可归属负例随编排上下文具名披露
        # （父层合并注入 summary.site_fold）。
        rel = _res_path_of(f, project_root).removeprefix("res://")
        from godot_qa_toolkit.mutation.sitefold import fold_for_file
        folded, unattributed = fold_for_file(
            str(Path(project_root).resolve()), rel,
            {getattr(m, "line", -1) for m in executed_list}, src=src)
        ctx["site_fold"] = {
            "folded_lines": {str(ln): folded[ln] for ln in sorted(folded)
                             if folded[ln] != ln},
            "unattributable_lines": sorted(unattributed),
        }
        # 无映射测试行的位点：默认路径按 uncovered 口径标记（不执行、
        # 不进 ok 门禁），与 prefilter uncovered 记录同一形态合并；
        # 原因按来源区分（行级无映射 ≠ prefilter 未覆盖）。
        ctx["uncovered"] = list(ctx.get("uncovered") or []) + no_mapped
        ctx.setdefault("uncovered_reasons", {}).update({
            m.stable_id: (f"line {m.line} has no mapped tests "
                          f"(line-level selection; site not executed)")
            for m in no_mapped})
        ctx["selection_groups"] = groups
        if not chunks:
            # 全部位点落在无映射行：零 chunk 也必须留文件痕迹（报告
            # 完备性——任何输入文件都不得从报告中消失）。SEE-1717
            # §SPEC-014：plan 仍有复用条目时并入恒在场复用披露并如实 note。
            reuse = None
            if getattr(ctx.get("plan"), "reused", None) \
                    and ctx.get("store2") is not None:
                reuse = reuse_disclosure_from_plan(ctx["plan"])
            return [], None, _x("_settled_all_uncovered")(
                f, [_mutant_record(
                    m, "uncovered",
                    f"line {m.line} has no mapped tests (line-level "
                    f"selection; site not executed)", src=src)
                    for m in no_mapped], raw_total, reuse=reuse)
        return chunks, ctx, None
    chunks, groups = _fn_group_chunks(
        f, project_root, glob, binary_kind, executed_list, src,
        baseline, timeout_factor, timeout_s, budget, mutate_all,
        attention, run_id=run_id, identity=identity,
        worker_channel=worker_channel, selection_meta=selection_meta,
        total_sites=raw_total, face=face)
    ctx["selection_groups"] = groups
    return chunks, ctx, None


def _plan_make_ctx(plan, executed_list, untouched, header_hash, scope_hashes,
                   store2, src, mutants, uncovered_mutants, selection_meta,
                   select_mode, jobs, prefilter_disclosures,
                   equivalent_pruned=None, requested_jobs: int | None = None,
                   budget_truncated: bool = False,
                   total_sites: int | None = None,
                   operator_filter: dict | None = None) -> dict:
    """v2ctx 组装（差分收尾注入与合并层的共享上下文）。"""
    ctx = {
        "plan": plan, "executed": executed_list, "untouched": untouched,
        "header_hash": header_hash, "scope_hashes": scope_hashes,
        "store2": store2, "src": src, "mutants": mutants,
        "uncovered": uncovered_mutants, "test_selection": selection_meta,
        "selection_mode": select_mode,
        # SEE-1717 §SPEC-012：requested_jobs = 用户显式请求值（钳制前），
        # effective_jobs = 钳后生效值。
        "requested_jobs": requested_jobs if requested_jobs is not None
        else jobs,
        "effective_jobs": jobs,
        "coverage_prefilter_source": prefilter_disclosures.get(
            "coverage_prefilter"),
        # SEE-1615 §SPEC-PERF2：等价剪枝披露（父层合并层注入 summary）
        "equivalent_pruned": equivalent_pruned,
    }
    if operator_filter:
        # SEE-1717 §SPEC-022：类型感知过滤计数（未过滤零键）。
        ctx["operator_filter"] = operator_filter
    if budget_truncated:
        # SEE-1717 §SPEC-011：实跑截断具名披露（executor 合并层注入
        # summary；未截断零键增量）。
        ctx["budget_truncated"] = True
        if total_sites is not None:
            ctx["total_sites"] = total_sites
    return ctx


def _plan_serial_fallback(f, project_root, budget, timeout_s, glob,
                          binary_kind, timeout_factor, mutate_all,
                          selection_meta, select_mode, raw_total, attention,
                          run_id, executed_list, identity, worker_channel,
                          baseline_failures) -> list[dict]:
    """baseline 快照失败 → 整卷退串行单任务（SEE-1525 显式降级告警）。"""
    if glob is not None:
        _warn_serial_fallback(f, (baseline_failures or {}).get(glob))
    return [_plan_serial_chunk(
        f, project_root, budget, timeout_s, glob, binary_kind,
        timeout_factor, mutate_all, selection_meta, select_mode,
        raw_total, attention, run_id, executed_list, identity,
        worker_channel)]


def _plan_dispatch(f, project_root, select_mode, glob, binary_kind,
                   executed_list, src, baseline, timeout_factor, timeout_s,
                   budget, mutate_all, attention, jobs, run_id, identity,
                   worker_channel, selection_meta, raw_total, ctx,
                   face=None) -> tuple:
    """分片派发：line/fn 运行时映射 → 分组分片；否则 retry 位点保序分片。"""
    if select_mode in ("line", "fn") and glob is not None \
            and selection_meta.get("source") == "runtime_mapping":
        return _plan_grouped_chunks(
            f, project_root, select_mode, glob, binary_kind, executed_list,
            src, baseline, timeout_factor, timeout_s, budget, mutate_all,
            attention, run_id, identity, worker_channel, selection_meta,
            raw_total, ctx, jobs=jobs, face=face)
    chunks = _slice_retry_ids(f, project_root, budget, timeout_s, glob,
                              binary_kind, [m.stable_id for m in executed_list],
                              baseline, timeout_factor, raw_total, attention,
                              jobs, run_id=run_id, identity=identity,
                              worker_channel=worker_channel,
                              select_mode=select_mode, face=face)
    return chunks, ctx, None


def _plan_file_chunks(f, project_root, budget, timeout_s, tests_glob, jobs,
                      binary_kind, mutation_warning, timeout_factor,
                      mutate_all, reuse_coverage, baselines,
                      baseline_failures=None, run_id=None,
                      identity: dict | None = None,
                      worker_channel: bool | None = None,
                      clock: StageClock | None = None,
                      auto_selection: dict | None = None,
                      select_mode: str = "full",
                      break_on_baseline_failure: bool = False,
                      baseline_break_trigger: str =
                      DEFAULT_BASELINE_DIRTY_TRIGGER,
                      kill_bail: bool | None = None,
                      requested_jobs: int | None = None):
    """单文件规划（收集→差分→prefilter→budget→分片）。
    HB-1（SEE-1668）：触发旗标名随零执行串行收尾路径透传（不回退缺省）。"""
    clock = clock or StageClock()
    src, collected, raw_total, settled, _ = _plan_collect(f)
    if settled is not None:
        return [], None, settled
    glob, selection_meta, attention, gate_settled = _plan_resolve_gate(
        tests_glob, f, project_root, auto_selection or {}, select_mode,
        clock, raw_total, budget, mutation_warning)
    if gate_settled is not None:
        return [], None, gate_settled
    try:
        (header_hash, mutants, scope_hashes, identity, store2,
         plan, equivalent_pruned, face, ledger, gate) = _plan_diff_phase(
            src, collected, f, project_root, identity, worker_channel,
            mutate_all, glob, binary_kind,
            tests_scripts=selection_meta.get("tests") or None,
            budget=budget, reuse_coverage=reuse_coverage,
            selection_meta=selection_meta, clock=clock,
            select_mode=select_mode)
    except EquivalenceLedgerError as e:
        return [], None, _x("_settled_error")(f, e)
    uncovered_mutants = gate.uncovered
    executed_list, untouched = gate.executed, gate.untouched
    budget_truncated = gate.budget_truncated
    prefilter_disclosures = getattr(gate, "prefilter_disclosures", {})
    baseline = _shared_baseline_phase(f, project_root, glob, jobs, timeout_s,
                                      baselines)
    if not executed_list:
        reuse = None
        if getattr(plan, "reused", None):
            reuse = reuse_disclosure_from_plan(plan)
        # R2-M6：全位点被判定函数前段拦截（等价/无覆盖）且零复用时，文件
        # 仍须留 uncovered 定终态痕迹（零执行、不进 ok 门禁）——不得落到
        # 串行收尾再实测一轮 baseline。
        if uncovered_mutants and not reuse:
            reasons = getattr(gate, "uncovered_reasons", {}) or {}

            def _reason_text(m):
                why = reasons.get(m.stable_id, "uncovered:not_covered")
                line = getattr(m, "line", -1)
                if why == "uncovered:no_mapped_tests":
                    return (f"line {line} has no mapped tests (line-level "
                            "selection; site not executed)")
                return (f"line {line} not covered by tests (reused coverage "
                        "prefilter; site never executed)")
            records = [_mutant_record(m, "uncovered", _reason_text(m),
                                      src=src)
                       for m in uncovered_mutants]
            return [], None, _x("_settled_all_uncovered")(
                f, records, raw_total, reuse=None,
                load_time=getattr(gate, "load_time", None))
        r = _plan_serial_finish(
            f, project_root, budget, timeout_s, glob, binary_kind,
            timeout_factor, mutate_all, baseline, run_id, reuse_coverage,
            identity, worker_channel, select_mode, selection_meta,
            break_on_baseline_failure, kill_bail,
            baseline_break_trigger=baseline_break_trigger, reuse=reuse)
        # 全部位点 load_time（零 uncovered）：文件痕迹保留（零执行），
        # load_time 具名随 summary 披露（§SPEC-007）。
        from godot_qa_toolkit.mutation.planner import load_time_disclosure as _ltd
        disc = _ltd(getattr(gate, "load_time", None) or [])
        if disc:
            r["summary"]["load_time"] = disc
        return [], None, r
    if baseline is None:
        return _plan_serial_fallback(
            f, project_root, budget, timeout_s, glob, binary_kind,
            timeout_factor, mutate_all, selection_meta, select_mode,
            raw_total, attention, run_id, executed_list, identity,
            worker_channel, baseline_failures), None, None
    ctx = _plan_make_ctx(plan, executed_list, untouched, header_hash,
                         scope_hashes, store2, src, mutants,
                         uncovered_mutants, selection_meta, select_mode,
                         jobs, prefilter_disclosures,
                         equivalent_pruned=equivalent_pruned,
                         requested_jobs=requested_jobs,
                         budget_truncated=budget_truncated,
                         total_sites=raw_total,
                         operator_filter=ledger.system_counts or None)
    ctx["store_face_digest"] = face
    # SEE-1756 B1/A7：等价披露与逐位点判定随 ctx 进父层合并（加法键）
    ctx["equivalent"] = ledger.matches
    ctx["equivalent_registered"] = ledger.registered
    ctx["equivalent_ineffective"] = ledger.ineffective
    ctx["site_decisions"] = gate.triggers
    # SEE-1754 §SPEC-007：load_time 位点随 ctx 进父层合并（summary 具名单列）
    ctx["load_time"] = getattr(gate, "load_time", []) or None
    # 契约 13：执行过的位点给出登记桩（位点签名 + scope_id + scope_hash）
    from godot_qa_toolkit.mutation.planner import registration_stubs as _reg_stubs
    ctx["registration_stubs"] = _reg_stubs(executed_list, scope_hashes,
                                           project_root, f)
    return _plan_dispatch(f, project_root, select_mode, glob, binary_kind,
                          executed_list, src, baseline, timeout_factor,
                          timeout_s, budget, mutate_all, attention, jobs,
                          run_id, identity, worker_channel, selection_meta,
                          raw_total, ctx, face=face)

















def _warn_serial_fallback(file: str, reason: str | None) -> None:
    """基线快照失败 → 整文件退单 worker 串行：stderr 显式告警（不失败）。

    风格对齐既有 `prewarm import failed … — continuing`：只披露降级与其
    原因摘要，判定行为零变化（进度与失败语义都不受影响）。
    """
    detail = reason or "no baseline snapshot returned"
    print(f"mutation: baseline snapshot failed for {file}: {detail} — this "
          f"file falls back to serial single-worker execution (continuing)",
          file=sys.stderr)


def line_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                      selection_meta, baseline, timeout_factor,
                      timeout_s, budget, mutate_all, attention, *, run_id,
                      identity, worker_channel, total_sites, src=None,
                      jobs=None, face=None):
    """行组切分公开缝（B08-1：零旧图探针走公开名；实体本体 =
    `planning_lines._line_group_chunks`，零第二实现）。"""
    from godot_qa_toolkit.mutation.planning_lines import \
        _line_group_chunks as _impl
    return _impl(
        f, project_root, file_glob, binary_kind, executed_list,
        selection_meta, baseline, timeout_factor, timeout_s, budget,
        mutate_all, attention, run_id=run_id, identity=identity,
        worker_channel=worker_channel, total_sites=total_sites, src=src,
        jobs=jobs, face=face)


def _slice_retry_ids(f, project_root, budget, timeout_s, glob, binary_kind,
                     ids, baseline, timeout_factor, raw_total,
                     attention, jobs, run_id=None, identity=None,
                     worker_channel=None, select_mode: str = "full",
                     face=None):
    """retry 位点保序分片（拒轮转——分片间零重叠，per-id 条目写无竞态）。

    progress（SEE-1525）：各分片共用同一 run_id 与**全局分母** `len(ids)`，
    worker 槽位名进进度行尾与分片文件名——每分片只写自己的进度分片，聚合
    在读侧完成（无共享写者，故无并行写竞争）。
    """
    n_chunks = min(jobs, len(ids))
    size = (len(ids) + n_chunks - 1) // n_chunks
    chunks = []
    for i in range(n_chunks):
        slice_ids = ids[i * size:(i + 1) * size]
        if not slice_ids:
            continue
        chunks.append({
            "file": f,
            "project_root": project_root,
            "budget": budget,
            "timeout_s": timeout_s,
            "tests_glob": glob,
            # SEE-1667 R-BUG-3 成因二：与父层 manifest 同 store key。
            "store_tests_glob": glob,
            "binary_kind": binary_kind,
            "retry_ids": slice_ids,
            "baseline": baseline,
            # resume 已退役（A13）：worker payload 不再携带
            "store_face_digest": face,

            "timeout_factor": timeout_factor,
            "total_sites": raw_total,
            "attention": attention,
            "progress": {"run_id": run_id, "worker": f"w{i}",
                         "total": len(ids), "jobs": jobs,
                         # SEE-1754 §SPEC-020：分片在线 ETA 的本分片分母。
                         "slice_total": len(slice_ids)},
            "identity": identity,
            "worker_channel": worker_channel,
            "selection_mode": select_mode,
        })
    return chunks









