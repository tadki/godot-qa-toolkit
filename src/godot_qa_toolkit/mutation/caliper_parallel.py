"""SEE-1726 §SPEC-004/§SPEC-005 — 多位点 `--lines` 卡尺的并行执行编排。

父层（本模块，单进程）：
1. 取一份**共享判定基线**（map 合成快照优先；冷源才实测一次 baseline）；
2. 按父层已完成的差分（reused 已排除）把 retry 位点均分成片；
3. 每片交给独立子进程跑 `run_mutation(retry_ids=slice)`——子进程复用既有
   冷/热通道路由、自适应 timeout、kill-bail 与 test 级过滤；
4. 分片报告按既有合并纪律（`merging._merge_results`）拼成单文件 summary，
   再由 `executor._inject_diff_results` 注入父层 reused / uncovered / 差分
   披露并**单点**写 resume v2 manifest（并发子进程不写 manifest，条目按
   stable-id 分片零重叠）。

安全边界：
- 只有显式 `--jobs > 1` 才进入本路径；`--jobs 1`、未请求并发、单点
  `--mutation` 与基线脏/中止形态都退回既有串行面（零语义分叉）。
- 每片继承**完全相同的 tests_glob / selection_meta**（卡尺行级测试面）——
  不静默扩大测试面；片间只是位点不同。
- 子进程复用同一 resume store key（tests_glob + 身份包），条目 disjoint；
  manifest 只有一个写者（父层）。
SEE-1796 Code 2A：池经 `perf.ask`+`perf.hold` 取额度（消费计划容量）；
片数钳制由旧键 `mutation_sites` 表达，预算原因经 `perf.refine_reason`。
"""

from __future__ import annotations

import uuid
from concurrent.futures import ProcessPoolExecutor

from godot_qa_toolkit.mutation.caliperchunks import chunk_ids, effective_jobs
from godot_qa_toolkit.stagetiming import StageClock

# 进程池工厂缝（单测可注入替身；§4.6 P2 收敛：裸类赋值改惰性解析）。
_pool_factory = (lambda: ProcessPoolExecutor)()


def _shared_baseline(path, project_root: str, tests_glob: str | None,
                     timeout_s: int, precomputed_baseline):
    """父层共享 baseline 快照（map 合成优先，冷源实测一次）。

    失败/中止形态返回 None——调用方退回串行面，由既有中止契约统一出
    named JSON（不在并行层复制第二套错误语义）。"""
    if precomputed_baseline is not None:
        return precomputed_baseline
    from godot_qa_toolkit.mutation import runner as _r
    try:
        snap = _r._synthesized_map_baseline(path, project_root, tests_glob)
    except Exception:  # noqa: BLE001 — 合成失败退回串行（具名语义在串行面）
        return None
    if snap is not None:
        return snap
    try:
        rc, tail, elapsed = _r._run_baseline(project_root, tests_glob,
                                             timeout_s)
    except Exception:  # noqa: BLE001 — 超时等中止交回串行面
        return None
    return {"rc": rc, "tail": tail, "elapsed": elapsed}


def _baseline_parallel_safe(snapshot: dict) -> bool:
    """基线脏 / 启动失败 / 中止开关 → 不并行（串行面语义更全）。"""
    from godot_qa_toolkit.gutexec.parse import _looks_like_godot_launch_failure, \
        _parse_failing_tests
    if int(snapshot.get("rc") or 0) != 0 \
            and _looks_like_godot_launch_failure(str(snapshot.get("tail")
                                                     or "")):
        return False
    return not _parse_failing_tests(str(snapshot.get("tail") or ""))


def _chunk_payloads(*, path, project_root, slices, baseline,
                    budget, timeout_s, tests_glob, binary_kind, timeout_factor,
                    total_sites, identity, worker_channel, select_mode,
                    selection_meta, break_on_baseline_failure,
                    baseline_break_trigger, kill_bail, run_id, hang_run_id,
                    n_retry: int, changed_events: "dict | None" = None,
                    run_started_monotonic: "float | None" = None,
                    command_started_monotonic: "float | None" = None,
                    run_switches=None,
                    ) -> list[dict]:
    """分片 payload（字段与既有 `merging._chunk_worker` 契约同形）。

    `changed_events`：父层 prepare 的只读变更测试事件快照——显式随
    payload 穿线（spawn/forkserver 子进程模块全局为空也能拿到）；仅
    transport，不进 manifest/resume（§SPEC-002/005）。
    `run_switches`：SEE-1773 A3 返修1——旗标开关会话槽快照显式随分片
    穿透（同 changed_events 的 spawn/forkserver 理由）。"""
    snapshot = {k: list(v) for k, v in (changed_events or {}).items()}
    # §SPEC-026 提交 M（修正页 B）：尾段先验由父层下发（同 executor 的
    # _tail_ctx），本函数在父进程构建 payload，读校准史只发生一次。
    tail_ctx: dict = {}
    try:
        from godot_qa_toolkit.timing import project_relative as _pr
        from godot_qa_toolkit.mutation.eta import tail_prior
        tail_s, tail_lo, tail_hi, tail_source = tail_prior(
            project_root, "res://" + _pr(project_root, str(path)),
            "parallel")
        tail_ctx = {"tail_s": tail_s, "tail_lo": tail_lo,
                    "tail_hi": tail_hi, "tail_source": tail_source}
    except (OSError, ValueError):
        tail_ctx = {}
    payloads: list[dict] = []
    for i, ids in enumerate(slices):
        payloads.append({
            "file": str(path), "project_root": project_root,
            "budget": budget, "timeout_s": timeout_s,
            "tests_glob": tests_glob,
            # 条目与父层 manifest 同 key（组 glob 只承载测试面）。
            "store_tests_glob": tests_glob,
            "binary_kind": binary_kind,
            "timeout_factor": timeout_factor,
            "total_sites": total_sites,
            "attention": None,
            "mutate_all": False,
            "retry_ids": list(ids),
            "baseline": baseline,
            "progress": {"run_id": run_id, "worker": f"caliper{i + 1}",
                         # §SPEC-032 H4（二轮）：progress.py 以 slice_total
                         # 优先作在线 ETA 分母 → slice_total 必须是**本分片
                         # 位面 len(ids)**，total = 全 retry 面 n_retry
                         # （人读进度行分母）。旧两版各错一边：初版每片
                         # total=n_retry（Σ 放大 n 倍），r10 修复又写反。
                         "total": n_retry,
                         "slice_total": len(ids),
                         # SEE-1754 §SPEC-026/029：run 级起点
                         # run_started_monotonic（与 eta_actual.wall_s 同基）
                         # + 命令入口基点 command_started_monotonic（动态
                         # ETA 的 elapsed 基准，含已发生 CLI 相位）
                         # + 尾段先验 ctx
                         "run_started_monotonic": run_started_monotonic,
                         "command_started_monotonic":
                             command_started_monotonic,
                         **tail_ctx},
            "identity": identity,
            "worker_channel": worker_channel,
            "select_mode": select_mode,
            "selection_meta": selection_meta,
            "break_on_baseline_failure": break_on_baseline_failure,
            "baseline_break_trigger": baseline_break_trigger,
            "kill_bail": kill_bail,
            "hang_run_id": hang_run_id,
            "changed_events": {k: list(v) for k, v in snapshot.items()},
            "run_switches": run_switches,
        })
    # SEE-1836-s3 §SPEC-010：godot_bin 会话槽同款盖章（单源
    # merging.stamp_godot_bin，与 executor_impl._build_chunks 共用）——
    # 校准重试分片的 worker 装载与主线分片同一通道。
    from godot_qa_toolkit.mutation.merging import stamp_godot_bin
    return stamp_godot_bin(payloads)


def _plan_ctx(disclosures, executed_list, reused, untouched, header_hash,
              scope_hashes, store2, original_src, mutants, results_uncovered,
              selection_meta, select_mode, jobs_eff, total_sites, budget,
              n_slices: int) -> dict:
    """父层收尾上下文（`_inject_one` / manifest 单写者所需）。"""
    ctx = {
        "plan": _PlanProxy(reused, executed_list, untouched, disclosures),
        "executed": executed_list, "untouched": untouched,
        "header_hash": header_hash, "scope_hashes": scope_hashes,
        "store2": store2, "src": original_src, "mutants": mutants,
        "uncovered": list(results_uncovered or []),
        "test_selection": selection_meta, "selection_mode": select_mode,
        "requested_jobs": None, "effective_jobs": jobs_eff,
        "chunk_slices": n_slices,
        "coverage_prefilter_source": (disclosures or {}).get(
            "coverage_prefilter"),
    }
    if total_sites > budget:
        ctx["budget_truncated"] = True
        ctx["total_sites"] = total_sites
    return ctx


class _PlanProxy:
    """差分计划的最小只读视图（`_inject_one` 消费 reused/executed/untouched）。

    `diff_active` 由父层 disclosures 是否含 `diff_skipped` 决定（与串行
    caliper 同门：无 manifest / mutate-all 时不评估差分、不落 diff 键）。"""

    def __init__(self, reused, executed, untouched, disclosures=None):
        self.reused = reused or {}
        self.executed = executed or []
        self.untouched = untouched or []
        self.diff_active = bool((disclosures or {}).get("diff_skipped")
                                is not None)
        self.mutate_all = False


def _merge(reports: list[dict], payloads: list[dict], jobs_eff: int) -> dict:
    """既有合并纪律复用（计数求和/失败去重/证书拼接 + 诊断/等待上限聚合）。"""
    from godot_qa_toolkit.mutation.executor import _merge_chunk_diagnostics
    from godot_qa_toolkit.mutation.merging import _merge_results

    # SEE-1726 返修：与 executor 并行路径同面——子进程诊断随分片回传并
    # 去重并入当次累积面，host_wait 解析结果由父层 adopted（剥离传输键）。
    _merge_chunk_diagnostics(reports)
    merged = _merge_results(payloads, reports, jobs_eff)
    results = merged.pop("results")
    merged.pop("failures", None)
    return {**merged, "results": results}


def run_parallel(*, path, project_root: str, original_src: str, mutants,
                 executed_list, reused, results_uncovered, prior_entries,
                 scope_hashes, disclosures, budget, tests_glob, timeout_s,
                 precomputed_baseline, store2, timeout_factor, header_hash,
                 scoped: bool, total_sites, identity, worker_channel,
                 select_mode: str, selection_meta: dict, requested_jobs: int,
                 break_on_baseline_failure: bool,
                 baseline_break_trigger: str, kill_bail,
                 clock: "StageClock | None" = None,
                 binary_kind: str | None = None,
                 run_started_monotonic: "float | None" = None,
                 command_started_monotonic: "float | None" = None,
                 ) -> "dict | None":
    """并行执行卡尺 retry 位点并返回单文件 flat 报告；不可并行返回 None。"""
    clock = clock or StageClock()
    if len(executed_list) <= 1:
        return None
    with clock.stage("baseline"):
        baseline = _shared_baseline(path, project_root, tests_glob,
                                    int(timeout_s), precomputed_baseline)
    if baseline is None or not _baseline_parallel_safe(baseline):
        return None
    jobs_eff = effective_jobs(requested_jobs)
    # SEE-1809 R5（T07/T08/T14）：切片宽对齐动态上限**预览**口径（公开缝
    # entry_dynamic_cap：纯快照零账本动作，不破坏 pool-life 时序契约）；
    # 预算强制在下方 perf.hold 的计划消费与串行退路的 lease_scope 披露
    # （runner._caliper_serial_perf_disclosure：granted 与预算原因具名）。
    # SEE-1811 次要点(a)：线程窗口在场时切片宽再与窗口计划授予值对齐
    # （下方 resolve_entry_plan 复用的正是该计划，jobs/chunk_slices 披露
    # 与「jobs ≤ granted」断言保持一致）——纯线程局部读，零账本动作，
    # 不走 resolve+hold 进出（该路已证破坏 pool-life 时序契约）。
    from godot_qa_toolkit.gutexec import perf
    cap = int(perf.entry_dynamic_cap(perf.snapshot_cached(), "mutation"))
    window = perf.thread_window_plan()
    if window is not None:
        cap = min(cap, int((window.get("effective") or {}).get("granted", 0)))
    jobs_eff = max(1, min(jobs_eff, cap))
    slices = chunk_ids([m.stable_id for m in executed_list], jobs_eff)
    if len(slices) <= 1:
        return None
    from godot_qa_toolkit.mutation.progress import new_run_id
    run_id = new_run_id()
    from godot_qa_toolkit.mutation import hang_registry as _hang_reg
    hang_run_id = _hang_reg.run_id() or uuid.uuid4().hex
    if not _hang_reg.run_id():
        _hang_reg.configure(project_root, hang_run_id)
    from godot_qa_toolkit.attrmap.face_events import current_events
    from godot_qa_toolkit.run_switches import get_active_switches
    payloads = _chunk_payloads(
        path=path, project_root=project_root,
        slices=slices, baseline=baseline, budget=budget, timeout_s=timeout_s,
        tests_glob=tests_glob, binary_kind=binary_kind,
        timeout_factor=timeout_factor, total_sites=total_sites,
        identity=identity, worker_channel=worker_channel,
        select_mode=select_mode, selection_meta=selection_meta,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger, kill_bail=kill_bail,
        run_started_monotonic=run_started_monotonic,
        command_started_monotonic=command_started_monotonic,
        run_id=run_id, hang_run_id=hang_run_id,
        n_retry=len(executed_list), changed_events=current_events(),
        run_switches=get_active_switches())
    from godot_qa_toolkit.mutation.executor import _env_jobs_cap
    from godot_qa_toolkit.mutation.merging import _chunk_worker
    from godot_qa_toolkit.gutexec import perf
    with clock.stage("per_mutant"):
        # SEE-1796 2A 返修（高 2）：units 传预算目标宽度 jobs_eff（不按
        # 片数截断——片数钳制由旧键 mutation_sites 表达）；池大小按
        # min(计划池容量, 片数) 交给池工厂；原因细化带 env 维度。
        # SEE-1809 R5：切片前已按动态上限预览钳宽，此处 resolve 计划并
        # 持 Hold 消费预算（窗口复用恰一次租约）。
        plan = perf.resolve_entry_plan("mutation", {
            "entry": "mutation", "units": {"pool_worker": jobs_eff},
            "requested_jobs": int(requested_jobs),
            "timeout_s": int(timeout_s),
            "project_root": str(project_root)})
        with perf.hold(plan) as h:
            # SEE-1802 高 1：池放进 with 上下文——内层退出先关池，外层
            # hold 退出才释放预算租约（先关池、再放额度）；宽度传片数，
            # 计划 ceiling 夹紧在 `Hold.pool` 内部（中 1）。
            with h.pool(_pool_factory, max_workers=len(slices)) as pool:
                reports = h.dispatch(pool, _chunk_worker, payloads)
                perf_block = h.disclosure()
    merged = _merge(reports, payloads, jobs_eff)
    result = merged["results"][0]
    ctx = _plan_ctx(disclosures, executed_list, reused, [], header_hash,
                    scope_hashes, store2, original_src, mutants,
                    results_uncovered, selection_meta, select_mode, jobs_eff,
                    total_sites, budget, len(slices))
    from godot_qa_toolkit.mutation.executor import _inject_diff_results
    _inject_diff_results([result], {str(path): ctx})
    _apply_scheduling(result, len(slices), jobs_eff, requested_jobs)
    _apply_caliper_disclosures(result, disclosures, clock, baseline)
    # §SPEC-032 H4：带 stage_timings 回父层——run_mutation 收尾的
    # eta_actual 回填与校准单写不再被提前返回绕过（per_mutant/baseline
    # 阶段在 clock 内，step/impl_overhead 样本由此可得）。
    s = result.setdefault("summary", {})
    s.setdefault("perf", perf_block)  # SEE-1796 Code 2A：卡尺面 perf 披露
    s.setdefault("stage_timings", clock.disclosure())
    return result


def _apply_scheduling(result: dict, n_slices: int, jobs_eff: int,
                      requested_jobs: int) -> None:
    """summary 的调度披露（真实生效并发，不虚报）。

    `lines_selection` 契约对象由父层 `disclosures`（`_apply_caliper_disclosures`）
    注入，与串行路径同形 `{requested, requested_count, hit, hit_count,
    skipped_no_site}`——本函数不再用行号 list 覆盖。"""
    from godot_qa_toolkit.mutation.caliperchunks import scheduling_disclosure
    from godot_qa_toolkit.mutation.executor import _env_jobs_cap

    s = result.setdefault("summary", {})
    s["jobs"] = min(jobs_eff, n_slices)
    s["chunk_slices"] = n_slices
    if requested_jobs is not None and int(requested_jobs) > 1:
        s["requested_jobs"] = int(requested_jobs)
        reason = scheduling_disclosure(
            n_slices, requested_jobs, jobs_eff).get("jobs_limit_reason")
        if reason:
            from godot_qa_toolkit.gutexec import perf as _perf
            s["jobs_limit_reason"] = _perf.refine_reason(
                reason, _perf.snapshot_cached(), "mutation", _env_jobs_cap())
    s["selection_mode"] = "lines"


def _apply_caliper_disclosures(result: dict, disclosures: dict,
                               clock: StageClock, baseline: dict) -> None:
    """卡尺选面/差分披露与父层 baseline 计时并入 summary。"""
    s = result.setdefault("summary", {})
    for k, v in (disclosures or {}).items():
        if k in ("lines_selection", "test_selection", "diff_skipped",
                 "resumed", "killed_by_certificates", "executed",
                 "coverage_prefilter"):
            s.setdefault(k, v)
        elif k == "selected":
            continue
        else:
            s.setdefault(k, v)
    # 判定基线来自 map 合成快照（未实跑 GUT）才 reused=True；冷源父层实测
    # baseline（elapsed>0 且无 map source）与串行面同值 False。
    s["baseline_reused"] = bool(baseline.get("source") == "map")
    st = s.setdefault("stage_timings", {})
    elapsed = float(baseline.get("elapsed") or 0.0)
    # 父层共享 baseline 只执行一次；子片报告的 baseline 耗时是同一份快照
    # 的 elapsed（合并会乘 N），此处以父层实测值覆盖（不虚报）。
    st["baseline"] = round(elapsed, 3)
