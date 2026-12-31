"""SEE-1831② 变异批次编排与执行入口（自 mutation/runner.py 按职责整段搬移）"""
from __future__ import annotations

from pathlib import Path  # noqa: F401 — 签名注解模块级绑定
from godot_qa_toolkit.stagetiming import StageClock  # noqa: F401
from godot_qa_toolkit.mutation.ops import Mutant  # noqa: F401
from godot_qa_toolkit.mutation.runner import DEFAULT_BASELINE_DIRTY_TRIGGER  # noqa: F401



def run_mutation(file_path: str, project_root: str, budget: int = 50,
    timeout_s: int = 600, dry_run: bool = False,
    tests_glob: str | None = None,
    precomputed_baseline: dict | None = None,
    mutant_slice: tuple[int, int] | None = None, timing_store=None,
    binary_kind: str | None = None, mutation_warning: int | None = None,
    timeout_factor: float | None = None, mutate_all: bool = False,
    retry_ids: list[str] | None = None, resume2_store=None,
    select_ids: list[str] | None = None, select_lines: list[int] | None = None,
    reuse_coverage: bool = True, progress: dict | None = None,
    identity: dict | None = None, worker_channel: bool | None = None,
    select_mode: str = "full", selection_meta: dict | None = None,
    break_on_baseline_failure: bool = False,
    baseline_break_trigger: str = DEFAULT_BASELINE_DIRTY_TRIGGER,
    kill_bail: bool | None = None,
    jobs: int | None = None,
    command_started_monotonic: "float | None" = None,
    precomputed_plan: "dict | None" = None,
) -> dict:
    """单文件 mutation 入口（§SPEC-202 单位级测量面挂载点）。

    dry-run / 零位点 / setup 错误契约保持既有 summary 形态（零键增量）；
    完整报告路径在 summary 挂 stage_timings（8 阶段全键）+ rss_peak_mb
    （self VmHWM）——total 在包装层补记（覆盖核心体全程墙钟）。
    """
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    _seer_mod_handle_runner_plan = __import__('godot_qa_toolkit.mutation.runner_plan', fromlist=["x"])  # noqa: PLC0415
    t0 = _seer_mod_handle_runner.time.monotonic()
    # §SPEC-029：动态 ETA 起点提前到命令入口（含已发生的 CLI 相位），
    # 与初始估算统一 command_wall 参照——runner 路径经 progress ctx 下发。
    if command_started_monotonic is not None:
        progress = dict(progress or {})
        progress.setdefault("command_started_monotonic",
                            command_started_monotonic)
    result = _seer_mod_handle_runner_plan._run_mutation_core(
        file_path, project_root, budget=budget, timeout_s=timeout_s,
        dry_run=dry_run, tests_glob=tests_glob,
        precomputed_baseline=precomputed_baseline,
        mutant_slice=mutant_slice, timing_store=timing_store,
        binary_kind=binary_kind,
        mutation_warning=mutation_warning, timeout_factor=timeout_factor,
        mutate_all=mutate_all, retry_ids=retry_ids,
        resume2_store=resume2_store, select_ids=select_ids,
        select_lines=select_lines, reuse_coverage=reuse_coverage,
        progress=progress, identity=identity, worker_channel=worker_channel,
        select_mode=select_mode, selection_meta=selection_meta,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail,
        jobs=jobs,
        precomputed_plan=precomputed_plan
    )
    s = result.get("summary") if isinstance(result, dict) else None
    if isinstance(s, dict):
        # SEE-1589 A：有效选面唯一判别点（串行/卡尺/显式 --tests 同源）。
        from godot_qa_toolkit.mutation.testscan import resolve_selection_mode
        s.setdefault("selection_mode", resolve_selection_mode(
            select_mode, selection_meta or {}, select_ids, select_lines))
        # SEE-1717 §SPEC-017：低超时标记仅在用户显式压低时落键。
        if _seer_mod_handle_runner.timeout_below_default_disclosure(timeout_s):
            s.setdefault("timeout_below_default", True)
        _seer_mod_handle_runner._caliper_serial_perf_disclosure(s, select_ids, select_lines, jobs, project_root, timeout_s, dry_run=dry_run)
    if isinstance(s, dict) and "stage_timings" in s:
        wall_s = _seer_mod_handle_runner.time.monotonic() - t0
        s["stage_timings"]["total"] = round(wall_s, 3)
        s["stage_reconciliation"] = _seer_mod_handle_runner.reconcile(s["stage_timings"], wall_s)
        s["rss_peak_mb"] = _seer_mod_handle_runner.record_py_worker_sample(project_root, dry_run)
        # SEE-1754 §SPEC-004：正式单文件 run 回填 eta_actual（同命令墙钟
        # 口径实测；dry-run 不回填）并经单写者落同文件腿样本供下次校准。
        if not dry_run:
            pre_impl_s = None
            if command_started_monotonic is not None:
                pre_impl_s = round(max(t0 - command_started_monotonic, 0.0), 3)
            _record_eta_actual(s, wall_s, jobs, project_root, file_path,
                               pre_impl_s=pre_impl_s)
    return result


def _baseline_health_precondition(project_root: str,
                                  timeout_s: int) -> dict:
    """§SPEC-PREFLIGHT P3：dry-run 计划的基线健康前置。

    默认 not_checked + 原因（不假装全绿）；--check-baseline 只读跑一次
    未插桩基线 GUT（不写 map、零副作用面=一次 GUT 进程）——红即具名
    （count/top-N），绿 green，获取失败 unknown + 原因。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    if not _seer_mod_handle_runner._check_baseline_requested():
        return {"status": "not_checked",
                "reason": "check_baseline_not_requested"}
    try:
        # P4b（§SPEC-005 r2.7）：懒基线唯一实现迁 measurement/baseline
        from godot_qa_toolkit.measurement.baseline import acquire_lazy_baseline, \
            gutconfig_face_args
        from godot_qa_toolkit.measurement.recipe import build_recipe
        recipe, err = build_recipe(_seer_mod_handle_runner.Path(project_root))
        if err is not None:
            return {"status": "unknown",
                    "reason": f"recipe unavailable: {err}"}
        pairs, meta = acquire_lazy_baseline(
            _seer_mod_handle_runner.Path(project_root), gutconfig_face_args(recipe), timeout_s)
    except Exception as e:  # noqa: BLE001 — 探测失败具名落块（不假装绿）
        return {"status": "unknown", "reason": f"{type(e).__name__}: {e}"}
    if pairs:
        top = sorted(pairs)[:10]
        return {"status": "red", "count": len(pairs),
                "top": [f"{sr}::{t}" for sr, t in top],
                "face": meta.get("face"), "wall_s": meta.get("wall_s")}
    return {"status": "green", "count": 0, "face": meta.get("face"),
            "wall_s": meta.get("wall_s")}


def _dry_run_static_preconditions(project_root, timeout_s) -> dict:
    """dry-run 的只读静态前置探测（_core_dry_run 机械抽取，探测顺序与
    证据文本不变）：import 缓存缺失清单、gut_cmdln 在场性、引擎二进制
    可解析性（解析失败具名落块）、基线健康。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.mutation.shadow import _IMPORT_ARTIFACTS
    godot_dir = _seer_mod_handle_runner.Path(project_root) / ".godot"
    import_missing = [n for n in _IMPORT_ARTIFACTS
                      if not (godot_dir / n).exists()]
    gut_cmdln = _seer_mod_handle_runner.Path(project_root) / "addons" / "gut" / "gut_cmdln.gd"
    try:
        from godot_qa_toolkit.gutexec.engine import godot_command
        godot_bin = godot_command()
        godot_ok, godot_evidence = _seer_mod_handle_runner.Path(godot_bin).is_file(), str(godot_bin)
    except Exception as e:  # noqa: BLE001 — 解析失败具名落块（只读探测）
        godot_ok, godot_evidence = False, f"{type(e).__name__}: {e}"
    return {
        "import_cache": {
            "ok": not import_missing,
            "evidence": (f"{godot_dir} missing={import_missing}"
                         if import_missing else str(godot_dir))},
        "gut_cmdln": {"ok": gut_cmdln.is_file(), "evidence": str(gut_cmdln)},
        "godot_binary": _seer_mod_handle_runner._godot_binary_precondition(project_root, godot_ok,
                                                   godot_evidence),
        "baseline_health": _baseline_health_precondition(
            project_root, int(timeout_s or 600)),
    }


def _execute_planned(path, project_root, original_src, backup, mutants,
                     executed_list, reused, results_uncovered, prior_entries,
                     scope_hashes, disclosures, budget, tests_glob,
                     timing_store, timeout_s, precomputed_baseline, store2,
                     timeout_factor, header_hash, retry_ids, scoped,
                     total_sites, progress=None, identity=None,
                     targeted_only=False, worker_channel=None,
                     clock: StageClock | None = None,
                     break_on_baseline_failure: bool = False,
                     baseline_break_trigger: str =
                     DEFAULT_BASELINE_DIRTY_TRIGGER,
                     kill_bail: bool | None = None,
                     site_faces: "dict | None" = None,
                     jobs: int | None = None,
                     eta_started_monotonic: "float | None" = None):
    """执行规划面 → 统一 JSON 报告（run_mutation 的执行尾）。
    R3：site_faces 随执行链下传——串行腿逐位点落盘的摘要按位点组算
    （契约 5 粒度；store2.face_digest 为文件级回退）。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    clock = clock or _seer_mod_handle_runner.StageClock()
    if not executed_list and not reused:
        r = _seer_mod_handle_runner._no_sites_result(str(path), scoped)
        if results_uncovered:
            # 零执行但有未执行记录（uncovered/load_time）：报告留痕，
            # 不静默消失（SEE-1587 精神；§SPEC-007 load_time 具名随披露）。
            r["failures"] = list(results_uncovered)
            r["summary"]["uncovered"] = len(results_uncovered)
            r["summary"]["note"] = ("all mutation sites skipped before "
                                    "execution (uncovered/load-time; not "
                                    "executed)")
        elif (disclosures or {}).get("load_time"):
            # §SPEC-030 H2：全 load_time——位点存在但不可执行（模块作用
            # 域/声明行）：保留 count/sites/site_decisions，不是 no_sites。
            ltd = disclosures["load_time"]
            r["summary"]["load_time"] = ltd
            r["summary"]["note"] = (
                f"all {ltd['count']} mutation site(s) are load-time "
                "(module-scope/declaration lines; not executable); zero "
                "GUT, not executed")
        if disclosures:
            r["summary"].update(disclosures)
        return r
    if total_sites > budget:
        disclosures["total_sites"] = total_sites
        disclosures.setdefault("executed", len(executed_list))
    results, invalid_count = _seer_mod_handle_runner._exec_prep_results(
        path, project_root, original_src, mutants, executed_list, reused,
        results_uncovered, scope_hashes, disclosures, budget, store2,
        header_hash, retry_ids, total_sites)
    effective_timeout, timing_meta = _seer_mod_handle_runner._negotiate_budget(
        timing_store, timeout_s, precomputed_baseline)
    # SEE-1525 进度面：分母 = 本 worker 真实 GUT 执行面（invalid 预检剔除后）；
    # 并行分片由父层注入全局分母（progress["total"]，含 invalid 位点）。
    reporter = _seer_mod_handle_runner.make_reporter(project_root, str(path), progress,
                             len(executed_list) - invalid_count,
                             invalid_count, jobs=jobs,
                             started_monotonic=eta_started_monotonic)
    # 磁盘影子注入（SEE-1550 M0）：目标文件写入全部发生在影子槽内，真实仓
    # 目标文件零写入。
    outcome = _seer_mod_handle_runner._run_mutant_loop_with_aborts(
        path, project_root, original_src, backup, executed_list,
        tests_glob, effective_timeout, precomputed_baseline,
        store2, prior_entries, scope_hashes, timeout_factor,
        reporter=reporter, identity=identity, targeted_only=targeted_only,
        worker_channel=worker_channel, clock=clock,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail, site_faces=site_faces)
    if isinstance(outcome, dict):
        return outcome  # baseline 中止契约（timeout / launch failure）
    raw_pairs, baseline_reused, baseline_elapsed, slot_info = outcome
    # SEE-1754 §SPEC-020：在线动态 ETA 判据快照（checkpoints + 终态）随
    # disclosures 进 summary；零判定影响（纯观测面）。
    if reporter is not None and reporter.eta_disclosure() is not None:
        disclosures["eta_dynamic"] = reporter.eta_disclosure()
    return _seer_mod_handle_runner._exec_finalize(path, results, raw_pairs, prior_entries,
                          scope_hashes, store2, timing_store, baseline_reused,
                          baseline_elapsed, timing_meta, reused, invalid_count,
                          budget, scoped, disclosures, slot_info,
                          original_src, clock)


def _worker_branch_baseline(baseline_failures, baseline_dirty,
                            red_pairs) -> tuple:
    """C3-R10 退回4：chunk 路径 baseline_failures 恒空（map 红集经
    executor 填入 _BASELINE_RED_MAP，ProcessPool 子进程全局不复用）——
    map 红集非空时视同基线脏并填充失败集/红对，让 worker parity 门拿到
    真实期望集（负对照：map 谎报红 → 整批作废）。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source as _bs

    wf_baseline_failures = baseline_failures
    wf_dirty = baseline_dirty
    wf_red_pairs = red_pairs
    if _bs() == "map" and _seer_mod_handle_runner._BASELINE_RED_MAP:
        if not wf_baseline_failures:
            wf_baseline_failures = {n for _s, n in _seer_mod_handle_runner._BASELINE_RED_MAP}
        if not wf_red_pairs:
            wf_red_pairs = sorted(_seer_mod_handle_runner._BASELINE_RED_MAP)
        wf_dirty = True
    return wf_baseline_failures, wf_dirty, wf_red_pairs


def _record_eta_actual(s: dict, wall_s: float, jobs: "int | None",
                       project_root: str, file_path: str,
                       pre_impl_s: "float | None" = None) -> None:
    """eta_actual 回填 + 同文件腿样本单写（run_mutation 收尾点机械抽取）。

    wall_s = run_mutation 入口到统一 JSON 组装的实现段墙钟（scope 标签仍为
    公共字面量 command_wall，取值不含其前的 CLI 相位，不经
    stage_timings.total 冒充）；动态 ETA 的 elapsed 基点是命令入口
    （progress ctx 的 command_started_monotonic），与本值不同基。
    executed = 实际执行位点数；
    腿样本 = 去固定项后按轮折算，供 dry-run 的 project_history 校准。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.timing import project_relative
    from godot_qa_toolkit.mutation.executor import effective_jobs
    jobs_eff = int(s.get("jobs") or effective_jobs(jobs) or 1)
    executed = int(s.get("executed") or s.get("mutants") or 0)
    if executed <= 0:
        return
    stages = s.get("stage_timings") or {}
    from godot_qa_toolkit.stagetiming import ETA_FIXED_STAGE_KEYS
    fixed_s = sum(float(stages.get(k) or 0.0) for k in ETA_FIXED_STAGE_KEYS)
    # §SPEC-023：腿 = 每**执行位点**均摊（编排 chunk worker 串行跑自己
    # 的分片；旧 rounds 折算在 worker 上高估 ~jobs 倍，实证 0.77→8.4）。
    leg_s = max((wall_s - fixed_s) / max(executed, 1), 0.1)
    # §SPEC-029 修正页 B：稳态步长与 impl 固定开销直测（静态模型同构）。
    # step_s = Σ per-site 执行 / 位点数（不同分片大小天然按位点归一）；
    # impl_overhead_s = wall − 轮数×步长（worker/pool/slot 启动固定项）。
    _pm = float(stages.get("per_mutant") or 0.0)
    step_s = (round(_pm / max(executed, 1), 3)
              if _pm > 0 else None)
    impl_overhead_s = None
    if step_s is not None:
        # 该样本的位点由同一 worker 队列串行执行（串行整跑或分片切片
        # 同理）：work = executed × step——不是 ceil(executed/jobs) 轮
        # （jobs 是槽位数，r10 实证 worker 样本误用轮数把 overhead 抬到
        # 6.5–8.2s 污染中位数）。§SPEC-032 M4：再扣一次性固定项
        # （baseline/farm/prewarm/import 等）——静态模型经 priors_
        # baseline/map/import 独立加回，不扣即双计。
        _work = executed * step_s + fixed_s
        impl_overhead_s = round(max(wall_s - _work, 0.0), 3)
    target_res = "res://" + project_relative(project_root, file_path)
    from godot_qa_toolkit.mutation.eta import make_eta_actual, record_file_leg
    sample = {
        "leg_s": round(leg_s, 3), "jobs": jobs_eff, "executed": executed,
        "wall_s": round(wall_s, 3),
        "channel": "serial" if jobs_eff == 1 else "parallel",
        "at": round(_seer_mod_handle_runner.time.time(), 3)}
    if step_s is not None:
        sample["step_s"] = step_s
        sample["impl_overhead_s"] = impl_overhead_s
    # §SPEC-027：CLI 相位（pre_impl_s = t0 − command_started，同一单调
    # 时钟直测）随既有腿样本入校准存储——可选字段，不读最终墙钟反推。
    if pre_impl_s is not None:
        sample["pre_impl_s"] = pre_impl_s
    calibration_recorded = record_file_leg(project_root, target_res, sample)
    # §SPEC-020：在线动态 ETA 判据快照（checkpoints + 终态）随 eta_actual
    # 出报告——只增键，不改变既有 eta_actual 语义。键集 schema 单源见
    # eta.make_eta_actual（dynamic 空值不写键，与既有 if 判定逐位一致）。
    s["eta_actual"] = make_eta_actual(
        scope="command_wall",
        wall_s=round(wall_s, 3),
        channel="serial" if jobs_eff == 1 else "parallel",
        jobs=jobs_eff,
        executed=executed,
        baseline_source="reused" if s.get("baseline_reused") else "cold",
        calibration_recorded=bool(calibration_recorded),
        dynamic=(s.get("eta_dynamic") or None))
