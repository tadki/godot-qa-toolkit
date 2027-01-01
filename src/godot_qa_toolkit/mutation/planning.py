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


def _x(name: str):
    """运行时经 executor 模块命名空间解析共享 helper（patch seam 保持）。"""
    import godot_qa_toolkit.mutation.executor as _e

    return getattr(_e, name)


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


def _ensure_shared_baseline(project_root: str, glob: str | None, jobs: int,
                            timeout_s: int, baselines: dict) -> dict | None:
    """SEE-1581：显式全脸审计面（`--select full`、无 scoped glob）也需要父层共享 baseline 快照，
    否则每文件退单 worker 串行、per-mutant 分片并行丢失（一次全脸 baseline 换取 N 路分片）。
    SEE-1795：map 源父层（无 --tests）按 None 键合成共享快照（键约定「scoped glob / None=全量面」），
    行级/fn 选面 per-file glob 取不到 → 补查 None 键（对齐 _synthesized_map_baseline 键回退；只读不冷跑）。"""
    baseline = baselines.get(glob) or baselines.get(None)
    if baseline is None and glob is None and jobs > 1:
        baseline = _x("_run_baseline_snapshot")(project_root, None,
                                                timeout_s)
        if baseline and baseline.get("rc") == 0:
            baselines[None] = baseline
        else:
            baseline = None
    return baseline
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


def _fid_of_line(registry: dict, line: int) -> str | None:
    for entry in (registry or {}).get("entries") or []:
        if not entry.get("instrumentable"):
            continue
        start, end = entry.get("start_line"), entry.get("end_line")
        if isinstance(start, int) and isinstance(end, int) \
                and start <= line <= end:
            return entry["fid"]
    return None


def _fn_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                     src, baseline, timeout_factor, timeout_s, budget,
                     mutate_all, attention, *, run_id, identity,
                     worker_channel, selection_meta, total_sites,
                     face=None):
    """按函数分组出 chunk：每 chunk 独立选择目录 glob，基线共享文件级面。

    函数不在映射（unknown/新函数）→ 文件级回退并披露（source=
    file_fallback）；组间由 worker 池并发复用 warm 槽。"""
    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.mutation import truth_select

    rel = _res_path_of(f, project_root).removeprefix("res://")
    registry = build_file_registry(src, file_label=rel)
    groups: dict[str | None, list] = {}
    for m in executed_list:
        fid = _fid_of_line(registry, getattr(m, "line", -1))
        groups.setdefault(fid, []).append(m)
    # B08-1（窄修 F1）：账本事实包恰一次装载；逐 fid 调
    # `resolve_function_selection`（组装单源：function_mapping/
    # file_fallback/ambiguous 不在本函数第二实现；装载不随 fn 组数增长）。
    facts = truth_select.selection_facts(
        str(Path(project_root).resolve()), rel)
    file_selection = {
        "source": "runtime_mapping", "zero_ref": False,
        "tests": selection_meta.get("tests") or [],
        "tests_glob": file_glob,
        "mapping": selection_meta.get("mapping"),
    }
    chunks: list[dict] = []
    meta: list[dict] = []
    for fid, mutants in sorted(groups.items(), key=lambda kv: str(kv[0])):
        try:
            sel = truth_select.resolve_function_selection(
                project_root, f, fid or "",
                file_selection=file_selection, facts=facts)
        except OSError as e:
            raise truth_select.MutationSelectionError(
                "selection_materialize_failed", str(e)) from e
        group_glob = sel.get("tests_glob") or file_glob
        source = ("file_fallback" if fid is None else sel.get("source"))
        reason = ("module_scope" if fid is None else sel.get("reason"))
        meta.append({"function_id": fid, "source": source, "reason": reason,
                     "tests": len(sel.get("tests") or []),
                     "mutants": len(mutants)})
        chunks.append({
            "file": f, "project_root": project_root, "budget": budget,
            "timeout_s": timeout_s, "tests_glob": group_glob,
            # SEE-1667 R-BUG-3 成因二：条目统一落文件级 store（与父层
            # manifest 同 key）——组 glob 只承载 GUT 测试面，不再分裂
            # 存储键。只有文件级选测集合变化（文件级选择目录内容变化）
            # 才换 store key → 旧 verdict 按构造不可复用（保守整文件
            # 重跑，方向安全）；组内面变化不换键。
            "store_tests_glob": file_glob,
            "binary_kind": binary_kind,
            "timeout_factor": timeout_factor, "total_sites": total_sites,
            "attention": attention, "mutate_all": mutate_all,
            "retry_ids": [m.stable_id for m in mutants],
            "baseline": baseline,
            "store_face_digest": store_face_digest(None, sel.get("tests") or None)
                                 if sel.get("tests") else face,
            "progress": {"run_id": run_id, "worker": f"fn:{fid or 'module'}",
                         "total": len(executed_list)},
            "identity": identity, "worker_channel": worker_channel,
        })
    return chunks, meta

def _line_map_sets(f, project_root, selection_meta, executed_list,
                   src=None) -> tuple:
    """S2.3 守卫（runtime_mapping 必携带账本标识——缺失 = 具名 fail-loud，
    绝不回退默认重猜）+ 账本行事实包装载 + 行/名双表。

    B08-1：数据源 = `ledger_entry.file_probe_coverage`（零旧图、零
    `view().doc`）。SEE-1691 §SPEC-001：续行位点按折叠后的语句起始行取
    行事实（cov 键是语句起始行），结果按原位点行键控——分组签名/披露键
    保持位点原行。"""
    from godot_qa_toolkit.mutation import truth_select

    mapping_path = (selection_meta.get("mapping") or {}).get("path")
    if selection_meta.get("source") == "runtime_mapping" and not mapping_path:
        raise truth_select.MutationSelectionError(
            "selection_metadata_inconsistent",
            "line_group_chunks: source=runtime_mapping without a resolved "
            "ledger identity — refusing to re-guess the default "
            "attribution map")
    rel = _res_path_of(f, project_root).removeprefix("res://")
    # B08-1：账本行事实经统一公开接口（读门异常 → 具名 fail-loud）。
    from godot_qa_toolkit.map_error_types import MapContractError

    def _le():
        return __import__('importlib').import_module(
            'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation

    try:
        pack = _le().file_probe_coverage(str(Path(project_root).resolve()),
                                         rel)
    except MapContractError as e:  # noqa: BLE001 — 不可用即 fail-loud
        raise truth_select.MutationSelectionError(
            "line_selection_map_unusable", str(e)) from e
    want = {getattr(m, "line", -1) for m in executed_list}
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, _unattributed = fold_for_file(
        str(Path(project_root).resolve()), rel, want, src=src)
    lookup = {folded.get(ln, ln) for ln in want}
    by_line_folded = truth_select._line_script_sets(pack, lookup)
    # SEE-1610 §SPEC-IMPL：test 级 allowlist 数据（身份 + script 车道）。
    from godot_qa_toolkit.mutation.truth_lines import line_identity_sets
    idents_folded, lane = line_identity_sets(pack, lookup)
    by_line = {ln: by_line_folded.get(folded.get(ln, ln), set())
               for ln in want}
    idents = {ln: idents_folded.get(folded.get(ln, ln), []) for ln in want}
    by_name = truth_select._test_scripts_by_name(
        str(Path(project_root).resolve()))
    return by_line, by_name, idents, lane


def _line_partitions(executed_list: list, by_line: dict) -> tuple:
    """位点按行测试集签名分组；无映射行不静默丢弃（uncovered 口径返回）。"""
    groups: dict[frozenset, list] = {}
    no_mapped: list = []          # Mutant 对象（与 prefilter uncovered 同形态）
    for m in executed_list:
        names = frozenset(by_line.get(getattr(m, "line", -1)) or ())
        if not names:
            no_mapped.append(m)
            continue
        groups.setdefault(names, []).append(m)
    return groups, no_mapped


def _line_chunk_for(f, project_root, file_glob, binary_kind, names, mutants,
                    *, baseline, timeout_factor, timeout_s, budget,
                    mutate_all, attention, run_id, identity, worker_channel,
                    total_sites, selection_meta, by_name, seq,
                    executed_list, allow_identities=None,
                    allow_lane=None, face=None) -> tuple:
    """单签名组 → 物化选择目录 glob → chunk。脚本漂移（行事实指向的脚本
    不在 tests 树）按 uncovered 口径返回（与无映射行同形态）。"""
    from godot_qa_toolkit.mutation import truth_select

    scripts, ambiguous = truth_select._resolve_script_paths(by_name,
                                                            names)
    if ambiguous:
        raise truth_select.MutationSelectionError(
            "ambiguous_test_names", str(sorted(ambiguous)[:5]))
    if not scripts:
        return None, mutants, None
    try:
        group_glob = truth_select.materialize_selection(
            str(Path(project_root).resolve()), scripts)
    except OSError as e:
        raise truth_select.MutationSelectionError(
            "selection_materialize_failed", str(e)) from e
    meta = {"signature": sorted(names), "tests": len(scripts),
            "mutants": len(mutants)}
    chunk = {
        "file": f, "project_root": project_root, "budget": budget,
        "timeout_s": timeout_s, "tests_glob": group_glob,
        # SEE-1667 R-BUG-3 成因二：条目统一落文件级 store（见 fn 组同款注）。
        "store_tests_glob": file_glob,
        "binary_kind": binary_kind,
        "timeout_factor": timeout_factor, "total_sites": total_sites,
        "attention": attention, "mutate_all": mutate_all,
        "retry_ids": [m.stable_id for m in mutants],
        "baseline": baseline,
        # SEE-1756 A3+契约 5 粒度：worker 分片的条目落盘带**本组**测试
        # 面摘要（与父层按位点算的组摘要同源同值）。
        "store_face_digest": store_face_digest(None, scripts),
        # SEE-1587：worker 侧 prefilter 投影需要该 glob 实际承载的测试
        # 脚本集（组内签名），不用文件级并集冒充组面。
        "selection_meta": {**selection_meta, "tests": scripts,
                           "source": "runtime_mapping",
                           "reason": "line_mapping_fresh",
                           # SEE-1610 §SPEC-IMPL：组内 test 级 allowlist
                           # （identities=[script::name]，script_lane=[script]
                           # 整脚本保留——runner 入口解析进宿主 allow_tests）。
                           "tests_allow": {
                               "identities": list(allow_identities or []),
                               "script_lane": list(allow_lane or [])}},
        "selection_mode": "line",
        "progress": {"run_id": run_id,
                     "worker": f"line:{seq}",
                     "total": len(executed_list)},
        "identity": identity, "worker_channel": worker_channel,
    }
    return chunk, meta, None


def _split_group_chunk(chunk: dict, jobs: "int | None") -> list:
    """SEE-1691 §SPEC-003：同签名组内按 mutant 分片（jobs>1 且组内多位点
    时生效）——分片间 retry_ids 零重叠、继承组 glob / allowlist / store
    键 / 身份（与 `_slice_retry_ids` 同一保序纪律，per-id 条目写无竞态）；
    有效 jobs 不再仅由组数钳制。均分切分（每片非空，片数恰为
    min(jobs, 组内位点数)）。jobs 缺省或 ≤1 保持整组单 chunk（既有形状）。

    返修（Atlas Code Review HIGH-1）：分片只授权给**冷通道**——权威身份
    包 exec_scheme=worker-reset/1 的目标保持整组单 chunk（worker 会话
    的逐腿调度语义不因本位改变）；未解析身份按缺省冷语义处理。"""
    scheme = (chunk.get("identity") or {}).get("exec_scheme")
    if scheme == WORKER_SCHEME:
        return [chunk]
    ids = chunk.get("retry_ids") or []
    if not jobs or jobs <= 1 or len(ids) <= 1:
        return [chunk]
    n = min(jobs, len(ids))
    base, rem = divmod(len(ids), n)
    base_worker = (chunk.get("progress") or {}).get("worker") or "line"
    out: list = []
    start = 0
    for i in range(n):
        take = base + (1 if i < rem else 0)
        slice_ids = ids[start:start + take]
        start += take
        out.append({**chunk,
                    "retry_ids": slice_ids,
                    "progress": {**(chunk.get("progress") or {}),
                                 "worker": f"{base_worker}.{i + 1}"}})
    return out


def _line_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                       selection_meta, baseline, timeout_factor,
                       timeout_s, budget, mutate_all, attention, *, run_id,
                       identity, worker_channel, total_sites, src=None,
                       jobs=None, face=None):
    """SEE-1587 行级分组：按位点所在行的测试集签名 `frozenset(line→tests)`
    分组，同签名共享一个物化选择目录 glob（组数 = 不同测试集合数）。
    SEE-1691 §SPEC-003：组内按 mutant 分片（jobs 驱动），判定语义零变化。

    返回 (chunks, group_meta, uncovered_records)。"""
    by_line, by_name, idents_by_line, lane_scripts = _line_map_sets(
        f, project_root, selection_meta, executed_list, src=src)
    groups, no_mapped = _line_partitions(executed_list, by_line)
    chunks: list[dict] = []
    meta: list[dict] = []
    for names, mutants in sorted(groups.items(),
                                 key=lambda kv: (len(kv[0]), sorted(kv[0]))):
        # SEE-1610 §SPEC-IMPL：组内行集 → 身份并集 + script 车道整脚本。
        group_lines = {getattr(mm, "line", -1) for mm in mutants}
        group_idents: set[str] = set()
        for ln in group_lines:
            group_idents.update(idents_by_line.get(ln, ()))
        group_lane = sorted(set(names) & set(lane_scripts))
        chunk, m, extra = _line_chunk_for(
            f, project_root, file_glob, binary_kind, names, mutants,
            baseline=baseline, timeout_factor=timeout_factor,
            timeout_s=timeout_s, budget=budget, mutate_all=mutate_all,
            attention=attention, run_id=run_id, identity=identity,
            worker_channel=worker_channel, total_sites=total_sites,
            selection_meta=selection_meta, by_name=by_name,
            seq=len(meta) + 1, executed_list=executed_list,
            allow_identities=sorted(group_idents), allow_lane=group_lane,
            face=face)
        if chunk is None:
            no_mapped.extend(extra)
            continue
        chunks.extend(_split_group_chunk(chunk, jobs))
        meta.append(m)
    return chunks, meta, no_mapped


def _attach_chunk_selection(results: list[dict], chunks: list[dict]) -> None:
    """串行回退/无 ctx 的 chunk 也要带选面披露（观测面不因降级而丢失）。"""
    from godot_qa_toolkit.mutation.testscan import selection_disclosure
    by_file = {r.get("summary", {}).get("file"): r for r in results}
    for ch in chunks:
        meta = ch.get("selection_meta")
        r = by_file.get(ch.get("file"))
        if not meta or r is None:
            continue
        r["summary"].update(selection_disclosure(meta))
        if ch.get("selection_mode"):
            r["summary"].setdefault("selection_mode", ch["selection_mode"])


def _warn_serial_fallback(file: str, reason: str | None) -> None:
    """基线快照失败 → 整文件退单 worker 串行：stderr 显式告警（不失败）。

    风格对齐既有 `prewarm import failed … — continuing`：只披露降级与其
    原因摘要，判定行为零变化（进度与失败语义都不受影响）。
    """
    detail = reason or "no baseline snapshot returned"
    print(f"mutation: baseline snapshot failed for {file}: {detail} — this "
          f"file falls back to serial single-worker execution (continuing)",
          file=sys.stderr)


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

def _prepare_baseline_root(project_root: str, knob_state: dict | None,
                           clock: StageClock,
                           globs: dict) -> tuple[str, object, tuple | None]:
    """baseline 执行根制备（§SPEC-210 farm 槽 opt-in / §SPEC-507 §4 双绑定）。

    制备段整体计入 clock 的 "baseline" stage。返回 (farm_root, farm_slot,
    veto)：veto 非 None 时为 (baselines, failures) 终态——真实仓重签证后
    仍漂移，baselines 收缴为 0（MUST_REBUILD 纪律），调用方直接返回。
    """
    farm_root, farm_slot = project_root, None
    with clock.stage("baseline"):
        if knob_state is not None and _x(
                "baseline_in_farm_requested")():
            farm_root, farm_slot = _provision_farm_slot(
                project_root, knob_state)
        else:
            # §SPEC-507 §4：真实仓 baseline 前双绑定（缺证 = 守卫不激活，
            # 如实披露；失配 → MUST_REBUILD 重签证一次）。
            ok, reason = _x("_guard_baseline")(farm_root, project_root)
            if not ok:
                print(f"mutation: real-repo baseline drift ({reason}) — "
                      f"reissuing prewarm proof before baseline",
                      file=sys.stderr)
                from godot_qa_toolkit.gutexec import _prewarm as prewarm_proof
                prewarm_proof.reissue_after_drift(project_root)
                ok, reason = _x("_guard_baseline")(farm_root, project_root)
                if not ok:
                    print(f"mutation: real-repo proof still drifted "
                          f"({reason}) — baselines withheld (count=0)",
                          file=sys.stderr)
                    return farm_root, farm_slot, ({},
                                                  {g: f"prewarm proof drift "
                                                      f"persists: {reason}"
                                                   for g in set(globs.values())
                                                   if g is not None})
    return farm_root, farm_slot, None


def _provision_farm_slot(project_root: str,
                         knob_state: dict) -> tuple[str, object]:
    """§SPEC-210 opt-in farm 槽制备 + §SPEC-507 §4 执行根双绑定。

    复制后、任何 baseline 启动前重算 input+output 双摘要；失配废弃重建
    一次（MUST_REBUILD），仍失配退回真实仓；制备失败同样退回真实仓
    （D5 权威不动，降级 stderr 告警）。返回 (farm_root, farm_slot)。
    """
    from godot_qa_toolkit.mutation.shadow import SlotProvisionError, create_slot

    try:
        root, _prov = create_slot(project_root, "linux")
        farm_root, farm_slot = str(root), root
        ok, reason = _x("_guard_baseline")(farm_root, project_root)
        if not ok:
            print(f"mutation: baseline-in-farm root drift "
                  f"({reason}) — rebuilding slot once",
                  file=sys.stderr)
            shutil.rmtree(farm_slot, ignore_errors=True)
            root, _prov = create_slot(project_root, "linux")
            farm_root, farm_slot = str(root), root
            ok, reason = _x("_guard_baseline")(farm_root, project_root)
        if not ok:
            print(f"mutation: baseline-in-farm root still "
                  f"drifted ({reason}) — baseline falls back to "
                  f"the real repo", file=sys.stderr)
            return project_root, None
        knob_state["baseline_in_farm"] = True
        return farm_root, farm_slot
    except SlotProvisionError as e:
        knob_state["baseline_in_farm"] = False
        print(f"mutation: baseline-in-farm requested but slot "
              f"provisioning failed ({e}) — baseline runs on the "
              f"real repo (D5 authority unchanged)",
              file=sys.stderr)
        return project_root, None


def _auto_scan_tests_glob(file_path: str, project_root: str,
                          select_mode: str = "full") -> str | None:
    """父层推导 scoped glob（与 worker 侧 run_mutation 内推导同口径）。"""
    from godot_qa_toolkit.mutation.runner import _auto_scan_tests_glob as _runner_scan
    return _runner_scan(file_path, project_root)


def _baseline_globs(files, project_root, tests_glob, clock: StageClock,
                    select_mode: str) -> dict:
    """每文件 baseline 共享 glob 判定（显式相同 / 全量 / 自动扫描推导）；
    单文件选面不可用 → glob=None 跳过预跑——逐文件的 fail-loud/settled
    归属后续 _plan_file_chunks。"""
    from godot_qa_toolkit.mutation.runner import _auto_scan_tests_glob

    globs = {}
    for f in files:
        with clock.stage("test_scan"):
            if tests_glob:
                g = tests_glob
            else:
                # A19：baseline 共享判定使用实际生效 select_mode。
                from godot_qa_toolkit.mutation.truth_select import MutationSelectionError
                try:
                    g = _auto_scan_tests_glob(f, project_root,
                                              select_mode=select_mode,
                                              )
                except MutationSelectionError as e:
                    print(f"baseline pre-run: selection unavailable for "
                          f"{f} ({e}) — skipping shared baseline for this "
                          f"file", file=sys.stderr)
                    g = None
        globs[f] = g
    return globs


def _precompute_baselines(files, project_root, timeout_s, tests_glob,
                          clock: StageClock | None = None,
                          knob_state: dict | None = None,
                          select_mode: str = "full"):
    """并发分派【之前】单进程冷启动 baseline（SPEC-005 锚点）。

    复用条件（SPEC-008）：同一 tests_glob 跨文件共享一份；代码状态 =
    目标文件此刻都是仓库原始态，快照不落盘，禁止跨 mtime 复用。

    §SPEC-203（opt-in）：GQT_MUTATION_BASELINE_IN_FARM 置位时 baseline 在
    ext4 影子槽副本内实测——缺省与制备失败都落在真实仓（D5 权威不动）。
    返回 (baselines, failures)：failures 只含**尝试过且失败**的 glob →
    原因摘要；glob=None（全量面未预跑）不在其中。
    """
    clock = clock or StageClock()
    globs = _baseline_globs(files, project_root, tests_glob, clock,
                            select_mode)
    baselines: dict = {}
    failures: dict[str, str] = {}
    farm_slot = None
    try:
        # §SPEC-210 MED-1：stage 粒度单计——制备段与逐 glob 快照段各自成
        # 一段；制备开销（opt-in 时）仍计入 baseline 阶段总额，占比归因
        # 口径不变。
        farm_root, farm_slot, veto = _x("_prepare_baseline_root")(
            project_root, knob_state, clock, globs)
        if veto is not None:
            return veto
        for g in set(globs.values()):
            if g is None:
                continue
            with clock.stage("baseline"):
                baseline = _x("_run_baseline_snapshot")(farm_root, g,
                                                        timeout_s)
            if baseline and baseline.get("rc") == 0:
                baselines[g] = baseline
            else:
                failures[g] = _x("_BASELINE_FAILURE_REASONS").pop(
                    _x("_baseline_key")(farm_root, g),
                    "no baseline snapshot returned")
    finally:
        if farm_slot is not None:
            shutil.rmtree(farm_slot, ignore_errors=True)
    return baselines, failures


def line_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                      selection_meta, baseline, timeout_factor,
                      timeout_s, budget, mutate_all, attention, *, run_id,
                      identity, worker_channel, total_sites, src=None,
                      jobs=None, face=None):
    """公开缝薄包装（F4：实体本体 = `_line_group_chunks`，零第二实现）。"""
    return _line_group_chunks(
        f, project_root, file_glob, binary_kind, executed_list,
        selection_meta, baseline, timeout_factor, timeout_s, budget,
        mutate_all, attention, run_id=run_id, identity=identity,
        worker_channel=worker_channel, total_sites=total_sites, src=src,
        jobs=jobs, face=face)
