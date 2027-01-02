"""mutation runner dry-run/core 段（SEE-1754 Tidy 自 runner_support 再拆，零行为搬移）：前置探测与 dry-run 静态门、setup/caliper、ETA 回填投影、卡尺并行入口。经 runner 与 runner_support 重导出保持原引用面；回引 runner 命名空间时用函数级导入（仓内既有惯用法）。"""

from __future__ import annotations
import os
import sys
import json
import time
from pathlib import Path
from godot_qa_toolkit.source_io import anchor_to_project_root
from godot_qa_toolkit.grammar_override import GrammarDriftError
from godot_qa_toolkit.mutation.ops import (  # noqa: F401
    Mutant,
    _apply_arm_swap,
    _apply_mutation,
    _apply_mutation_fallback,
    _collect_mutations,
    _cond_span,
    _line_offsets,
    _span_mutants_for,
    _span_token_ops,
    _split_invalid_mutants,
    _subtree_has_mutable_node,
    _ternary_mutants,
    _token_mutants_for,
    _token_pos,
    _tree_depth_walk,
    mk_guard_not,
)
from godot_qa_toolkit.gutexec.engine import (
    forget_temp,
    godot_command,
    detect_binary_kind,
    godot_project_path as _unified_godot_project_path,
    IsolationProvisionError,
    make_user_dir,
    mutant_env,
    register_temp,
    spawn_godot,
)
from godot_qa_toolkit.mutation.identity import (COLD_SCHEME, INJECT_SCHEME,
                       WORKER_SCHEME, identity_pack, killer_certificate,
                       suspected_orphan)
from godot_qa_toolkit.stagetiming import StageClock, reconcile, self_rss_peak_mb
from godot_qa_toolkit.mutation.constants import DEFAULT_TIMEOUT_S
from godot_qa_toolkit.mutation.worker_channel import (RouteDriftError, build_worker_disclosure,
                             degraded_worker_disclosure, identity_for_target,
                             resolve_exec_scheme,
                             run_worker_legs, worker_enabled)
from godot_qa_toolkit.mutation.reporting import (
    BaselineRedUnskipped,
    _attention_note, _classify_mutant_run, _mutant_record,
    _no_sites_result, _record_invalid_mutants, _require_baseline_snapshot,
    _route_drift_result, _run_error_result,
    _setup_error_result,
    _mutation_report,
    _valid_mutants,
    classify_worker_leg, line_text_of,)
from godot_qa_toolkit.mutation.planner import dry_run_estimate, plan_execution
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.mutation.runhelp import (  # noqa: F401
    _attach_killed_certificate,
    _auto_scan_tests_glob,
    _auto_scan_tests_glob_meta,
    _BaselineDirtyFailure,
    _BaselineLaunchFailure,
    _caliper_lines,
    _exec_finalize,
    _exec_prep_results,
    _loop_slot,
    _negotiate_budget,
    _orphan_disclosure,
    _rebuild_reused_records,
    _record_timing_sample,
    _res_path_of,
    _resolve_auto_glob,
    _sm_classify,
    _sm_inject,
    _tally,
    adaptive_timeout_for,
)
from godot_qa_toolkit.mutation import caliperchunks, killbail
from godot_qa_toolkit.attrmap import face_events


def _godot_project_path(project_root: str) -> str:
    """--path 语义随 detect_binary_kind() 同源（§SPEC-1525-002）：委托
    inject.godot_project_path 统一原语——win64 通道 /mnt/ 转 Windows 形式
    （行为与 af728f5 逐字节一致）、linux 通道原生不转换，转换子进程行为
    与 coverage 共用一份，勿在此模块再分叉。"""
    return _unified_godot_project_path(project_root)


def _caliper_serial_disclosure(s: dict, select_ids, select_lines,
                               jobs: int | None) -> None:
    """SEE-1717 §SPEC-012 + SEE-1726 §SPEC-004：卡尺串行披露守门。

    多位点 `--lines` 在 `--jobs > 1` 时已由编排层并行（chunk_slices 在场）；
    本披露只覆盖走到本函数仍未并行的形态（单点 `--mutation`、单 retry
    位点、基线脏退回串行、顶层已分片的注入腿）——未传或 1 时零键增量。"""
    caliper_parallel = (s.get("chunk_slices") or 0) > 1 \
        and select_lines is not None and select_ids is None
    if not ((select_ids or select_lines) and jobs is not None and jobs > 1
            and not caliper_parallel):
        return
    from godot_qa_toolkit.mutation.testscan import concurrency_disclosure
    cap_disc = concurrency_disclosure(
        "lines", None, 1, requested_jobs=int(jobs),
        serial_reason="caliper_serial")
    if cap_disc:
        s.update(cap_disc)


def _caliper_serial_perf_disclosure(s: dict, select_ids, select_lines,
                                    jobs: int | None, project_root: str,
                                    timeout_s: int,
                                    dry_run: bool = False) -> None:
    """卡尺串行披露 + 预算计划 perf 块（SEE-1809 R5，设计 §5.3
    T07/T08/T14）：显式多位点 `--lines` 且请求 `--jobs>1` 被动态上限
    钳到串行面时，`summary.perf` 携带计划授予值与预算原因
    （memory_budget / load_budget）——CLI 入口门窗口内复用同一计划
    （嵌套 hold 仅 _depth 计数，恰一份租约），库直调只用零账本预览
    口径取计划与预算原因（SEE-1811 D2：披露绝不新申请阻塞租约，也
    绝不向已跑完的主结果抛预算异常）。`dry_run=True` 时只落 summary
    键、perf 块整段跳过（SEE-1811 D1：dry-run 零非预览 ask、零租约、
    零账本写入，perf 块沿用 CLI 层既有预览逻辑）。
    零键增量不变：非卡尺面 / 未钳（无 caliper_serial）/ 已有 perf 块
    （并行面自落）不落。"""
    _caliper_serial_disclosure(s, select_ids, select_lines, jobs)
    if dry_run:
        return
    if not (select_ids is None and select_lines is not None
            and s.get("jobs_limit_reason") == "caliper_serial"
            and (jobs or 0) > 1 and "perf" not in s):
        return
    from godot_qa_toolkit.gutexec import perf
    req = {"entry": "mutation", "units": {"pool_worker": int(jobs)},
           "requested_jobs": int(jobs),
           "timeout_s": int(timeout_s or 600),
           "project_root": str(project_root)}
    # 库直调（无线程窗口）→ 零账本预览口径取块；窗口在场 → 复用窗口
    # 计划（lease_scope 经 resolve_entry_plan 命中同一 Hold，恰一份租约）。
    windowed = perf.thread_window_plan() is not None
    if not windowed:
        req["preview"] = True
    try:
        with perf.lease_scope(req, preview=not windowed) as (hold_obj,
                                                             dry_block):
            if hold_obj is not None:
                s.setdefault("perf", hold_obj.disclosure())
            elif dry_block is not None:
                s.setdefault("perf", dry_block)
    except (perf.BudgetUnavailableError, perf.BudgetWaitTimeoutError):
        # 保险（SEE-1811 D2）：取块过程绝不把预算异常抛向已跑完的主结果
        return


def _dry_run_envelope_with_perf(files, project_root, *, plan, dry_run,
                                budget, timeout_s, tests_glob, jobs,
                                binary_kind, timing_store, mutation_warning,
                                timeout_factor, mutate_all, reuse_coverage,
                                worker_channel, select_mode,
                                break_on_baseline_failure,
                                baseline_break_trigger, kill_bail) -> dict:
    """SEE-1796 2A（§SPEC-011）dry-run 信封与预览披露（CR1 M2：requested
    与目标宽同源）；自 `executor.run_mutation_files` 的 dry-run 分支原位
    抽出（SEE-1814 §SPEC-008 零行为：传出的实参集合、求值顺序与调用目标
    逐项不变；核心调用经 executor 模块属性活绑定，测试替身缝不变）。"""
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    from godot_qa_toolkit.gutexec import perf
    envelope = executor._run_mutation_files_impl(
        files, project_root, budget=budget, timeout_s=timeout_s,
        dry_run=dry_run, tests_glob=tests_glob, jobs=jobs,
        binary_kind=binary_kind, timing_store=timing_store,
        mutation_warning=mutation_warning,
        timeout_factor=timeout_factor, mutate_all=mutate_all,
        reuse_coverage=reuse_coverage, worker_channel=worker_channel,
        select_mode=select_mode,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail,
        precomputed_plan=plan if len(files) == 1 else None)
    block = perf.disclosure_block(perf.ask({
        "entry": "mutation",
        "units": {"pool_worker": executor.effective_jobs(jobs)},
        "requested_jobs": jobs if jobs is not None
        else executor.effective_jobs(jobs),
        "timeout_s": timeout_s, "preview": True,
        "project_root": project_root}))
    for r in envelope.get("results") or []:
        s = r.setdefault("summary", {})
        s.setdefault("perf", block)
        if isinstance(s.get("execution_plan"), dict):
            s["execution_plan"].setdefault("perf", block)
        meta = s.get("execution_plan_meta")
        if isinstance(meta, dict):
            meta.setdefault("perf", block)
    return envelope


def _parallel_perf_block(pool_hold) -> tuple:
    """并行面 perf 披露块与原因细化快照（原 `executor._impl_parallel_envelope`
    尾块前半，SEE-1814 §SPEC-008 零行为抽取）。"""
    from godot_qa_toolkit.gutexec import perf
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    block = pool_hold.disclosure()
    snap = perf.snapshot_cached()
    env_cap = executor._env_jobs_cap()
    eff = (block.get("plan") or {}).get("effective") or {}
    if eff.get("clamped") and eff.get("reason") in (
            "memory_budget", "load_budget"):
        eff["reason"] = perf.refine_reason("jobs_cap", snap, "mutation",
                                           env_cap)
    return block, snap, env_cap


def _parallel_perf_disclosure(envelope: dict, pool_hold) -> None:
    """SEE-1796 2A：并行面 summary.perf 披露 + §5.3 旧键原因细化（零分片
    零披露）；自 `executor._impl_parallel_envelope` 的尾披露块原位抽出
    （SEE-1814 §SPEC-008 零行为：guard 改提前返回，逐键写入顺序不变）。"""
    if pool_hold is None:
        return
    from godot_qa_toolkit.gutexec import perf
    block, snap, env_cap = _parallel_perf_block(pool_hold)
    for r in envelope.get("results") or []:
        r.setdefault("summary", {}).setdefault("perf", block)
        reason = r["summary"].get("jobs_limit_reason")
        if reason == "jobs_cap":
            r["summary"]["jobs_limit_reason"] = perf.refine_reason(
                reason, snap, "mutation", env_cap)
    if isinstance(envelope.get("summary"), dict):
        envelope["summary"].setdefault("perf", block)


def _setup_anchor_target(file_path, project_root) -> Path:
    path = Path(anchor_to_project_root(file_path, project_root))
    if not path.is_file():
        raise FileNotFoundError(
            f"mutation target not found: {file_path} (anchored: {path})")
    return path


def _setup_selection_glob(path, tests_glob, project_root, selection_meta,
                          select_mode, clock) -> tuple:
    """runtime-mapping 选面（selection 阶段）。"""
    # SEE-1583 §SPEC-012：串行/卡尺路径与编排路径同源遵守 select_mode
    # （SEE-1587 默认 line）——不可用映射 fail-loud，无静默全脸路径。
    # SEE-1587：显式 --tests 也经同一守门函数，披露「未使用行级选面」。
    # SEE-1604 D2：dry-run 抑制映射续新（allow_renew=False）——清点操作
    # 绝不拉起全链 GUT；陈旧/自锁映射降级未圈定清点。
    # SEE-1769 ①g（§SPEC-010）：runtime-mapping 选面（resolve_selection，
    # 大地图装载 + 过滤）按 D-010 语义计入单元级 selection；test_scan 是
    # 父层编排阶段（单元恒 0）。
    with clock.stage("selection"):
        # §SPEC-032/D1：run 阶段不再自己续新 map（prepare 后再漂移 →
        # 既有具名失败、零 mutant）——renew 固定 False
        return _resolve_auto_glob(
            tests_glob, str(path), project_root, selection_meta,
            select_mode=select_mode, )


def _bind_face_scripts(selection_meta) -> None:
    # 活绑定写回 runner 命名空间：def 与全部读侧（含 reporting 的
    # getattr(runner, ...)）都在 runner 模块全局上，单写者单源。
    from godot_qa_toolkit.mutation import runner as _rm
    _rm._FACE_SCRIPT_BY_BASENAME = {
        Path(name).name: name for name in (selection_meta.get("tests") or [])}


def _setup_route_identity(identity, project_root, path, target_res_early,
                          worker_channel, clock) -> tuple:
    """route_scan 阶段：目标路由身份重解析（比对/权威）。"""
    # SEE-1550 §SPEC-020：exec_scheme 按目标路由入身份包（worker 显式启用且
    # 路由判 worker 才 worker-reset/1；A9 默认冷）。
    # SEE-1606 §SPEC-P1：父层 identity 已带权威 exec_scheme 时（planning
    # 注入），本地重解析只做比对——不一致具名 route_drift（baseline 前
    # fail-loud，禁止静默覆盖 file_key 面）；父层无 scheme（串行首解析）
    # 本次解析即权威，行为不变。
    with clock.stage("route_scan"):
        try:
            identity, _route, exec_scheme = identity_for_target(
                identity, project_root, target_res_early, worker_channel,
                check=True)
        except RouteDriftError as e:
            return _route_drift_result(str(path), e), None, None
    return None, identity, exec_scheme


def _setup_collect_manifest(original_src, path, clock) -> tuple:
    """selection 阶段：位点收集 + P1 manifest 标定。"""
    with clock.stage("selection"):
        try:
            raw_mutants = _collect_mutations(original_src, str(path))
        except GrammarDriftError:
            # SEE-1769 ①e-2：漂移不落 setup_error——具名上抛（cli.main 转信封）
            raise
        except Exception as e:
            return _setup_error_result(str(path), e), None, None, None, None
        # P1 manifest 标定（定案 D1/D2/D3 + L6）：scope 提取 → no-mutate 过滤
        # → stable id。total_sites 按过滤后位点数计（无位点 scope 不进 manifest）。
        header_hash, spans, mutants, scope_hashes = build_manifest(
            original_src, str(path), raw_mutants)
    return None, header_hash, spans, mutants, scope_hashes


def _setup_equivalent_ledger(project_root, original_src, mutants, path,
                             scope_hashes, clock) -> tuple:
    """selection 阶段：等价账本唯一询问入口（schema 不合法 → 具名 fail-loud）。"""
    # SEE-1756 B1：等价账本唯一询问入口——位点标定后、排运行计划之前，
    # 每个文件恰一次；算子/差分/报告不再判等价。schema 不合法 → 具名
    # fail-loud（零位点执行）。①g（§SPEC-010）：与位点收集/标定同段计入
    # selection（选面与位点准备面）。
    from godot_qa_toolkit.mutation import equivalent as _equiv
    with clock.stage("selection"):
        try:
            ledger = _equiv.query_file(project_root, original_src, mutants,
                                       file_label=str(path),
                                       scopes=scope_hashes)
        except _equiv.EquivalenceLedgerError as e:
            # SEE-1769 §SPEC-013：返回 (error_result, {}) 两值形状——调用方
            # `runner._run_mutation_core` 按 `setup_error, c = _core_setup(...)`
            # 两值解包；此前的尾逗号让 `{}` 不可达、返回 1 元组，
            # dry-run/实跑两径都会在解包处抛 ValueError 而不是具名信封。
            return _run_error_result(
                str(path),
                f"equivalence ledger invalid — zero sites executed: {e}",
                f"equivalence ledger schema error: {e}",
            ), None
    return None, ledger


def _apply_site_granularity(ctx, project_root, path, original_src, mutants,
                            selection_meta, select_mode, clock) -> None:
    """selection 阶段：粒度单源回填 ctx（解析不可得 → 回退标量）。"""
    # R3 契约 5 粒度单源：每文件每次运行算一次，四条入口共用同一份
    # site_faces / site_selections / mapped_lines（planner.site_granularity
    # 唯一出处；串行/卡尺/dry-run/父层不再各算各的）。
    from godot_qa_toolkit.mutation.planner import site_granularity
    with clock.stage("selection"):
        try:
            (ctx["site_faces"], ctx["site_selections"], ctx["mapped_lines"],
             ctx["instrumentable_lines"]) = site_granularity(
                project_root, path, original_src, mutants, selection_meta,
                select_mode)
        except Exception as e:  # noqa: BLE001 — 解析不可得 = 回退标量（保守）
            print(f"site granularity unavailable ({type(e).__name__}: {e}) — "
                  "falling back to file-level face", file=sys.stderr)
            ctx["site_faces"], ctx["site_selections"], ctx["mapped_lines"], \
                ctx["instrumentable_lines"] = None, None, None, None


def _core_setup(file_path, project_root, tests_glob, binary_kind,
                worker_channel, identity, selection_meta, select_mode, clock,
                mutation_warning, dry_run=False) -> tuple:
    """core 前置：目标锚定、选面解析、源码/身份/路由、收集与 manifest 标定。
    返回 (error_result_or_None, ctx)；error 在场时 ctx 为空（目标缺失 /
    收集异常 → error 契约）。"""
    path = _setup_anchor_target(file_path, project_root)
    selection_meta = dict(selection_meta or {})
    tests_glob, selection_meta = _setup_selection_glob(
        path, tests_glob, project_root, selection_meta, select_mode, clock)
    _bind_face_scripts(selection_meta)
    original_src = path.read_text(encoding="utf-8")
    kind = binary_kind or detect_binary_kind()
    target_res_early = _res_path_of(str(path), str(project_root))
    err, identity, exec_scheme = _setup_route_identity(
        identity, project_root, path, target_res_early, worker_channel, clock)
    if err is not None:
        return err, {}
    if identity is None:
        identity = identity_pack(project_root, kind, exec_scheme=exec_scheme)
    # SEE-1769 ①g（§SPEC-010）：位点收集/manifest 标定/等价账本询问都是
    # 选面与位点准备面——计入 selection，消灭 collect 段的 in-wall 缝隙。
    err, header_hash, spans, mutants, scope_hashes = _setup_collect_manifest(
        original_src, path, clock)
    if err is not None:
        return err, {}
    err, ledger = _setup_equivalent_ledger(
        project_root, original_src, mutants, path, scope_hashes, clock)
    if err is not None:
        return err, {}
    ctx = {
        "path": path, "tests_glob": tests_glob, "selection_meta": selection_meta,
        "original_src": original_src, "kind": kind, "identity": identity,
        "header_hash": header_hash, "spans": spans, "mutants": mutants,
        "scope_hashes": scope_hashes, "total_sites": len(mutants),
        "attention": _attention_note(mutation_warning, len(mutants),
                                     str(path)),
        "equivalent": ledger.matches,
        "equivalent_pruned": ledger.system_pruned,
        "equivalent_registered": ledger.registered,
        "equivalent_ineffective": ledger.ineffective,
        # 契约 7：summary.operator_filter 保留形态，计数改由账本系统条目
        # 命中得出。
        "operator_filter": ledger.system_counts or None,
    }
    _apply_site_granularity(ctx, project_root, path, original_src, mutants,
                            selection_meta, select_mode, clock)
    return None, ctx


def _core_caliper(project_root, path, mutants, select_ids, select_lines,
                  select_mode, selection_meta, tests_glob) -> tuple:
    """SEE-1587 卡尺行级测试面：`--mutation`/`--lines` 默认（line 模式）消费
    选中位点所在行的测试集合并集物化为单一 glob；无映射测试的选中位点照常
    执行（公平重跑通道）并披露 no_mapped_tests。显式 --tests 用户接管时不
    参与。返回 (selection_meta, tests_glob)。"""
    if not ((select_ids or select_lines)
            and str(select_mode).lower() == "line"
            and selection_meta.get("source") != "explicit_tests"):
        return selection_meta, tests_glob
    caliper_lines = _caliper_lines(mutants, select_ids, select_lines)
    if not caliper_lines:
        return selection_meta, tests_glob
    from godot_qa_toolkit.mutation.truth_select import resolve_line_group_selection
    file_sel = {"source": "runtime_mapping", "zero_ref": False,
                "tests": selection_meta.get("tests") or [],
                "tests_glob": tests_glob,
                "mapping": selection_meta.get("mapping")}
    sel = resolve_line_group_selection(
        project_root, str(path), caliper_lines,
        file_selection=file_sel)
    selection_meta = {
        **selection_meta,
        "source": sel.get("source"),
        "reason": ("caliper_line_mapping"
                   if sel.get("source") == "line_mapping"
                   else "caliper_line_has_no_mapped_tests"),
        "tests": sel.get("tests") or [],
        "lines": sel.get("lines") or sorted(caliper_lines),
        "no_mapped_tests": sel.get("no_mapped_tests") or [],
        # SEE-1691 §SPEC-001（Doc 复核）：折叠映射随 selection_meta 透传
        # ——test_selection 是 CLI 报告的披露面，重建时不得丢弃。
        "folded_lines": sel.get("folded_lines") or {},
        # SEE-1610 §SPEC-IMPL：组内 allowlist 透传（resolve 侧已组装）。
        "tests_allow": sel.get("tests_allow"),
    }
    if sel.get("tests_glob"):
        tests_glob = sel["tests_glob"]
    return selection_meta, tests_glob


def _expensive_operations() -> list:
    """§SPEC-PLANFIRST：plan 必须列出的贵操作与成本口径（静态清单，
    成本为经验默认而非实测——实测面见 stage_timings/预检 wall_s）。"""
    return [
        {"op": "baseline_gut", "when": "map build path",
         "cost": "uninstrumented full-face GUT (minutes-scale)",
         "skippable": False,
         "reuse": "preflight result reused for arms (P4, no second run)"},
        {"op": "attribution_map_build",
         "when": "map missing/stale (auto mode)",
         "cost": "instrumented gut_full arm + acceptance GUT (minutes)",
         "skippable": True, "reuse": "fresh map; partial map on red/"
         "timeout baseline (PLANFIRST)"},
        {"op": "mutation_legs", "when": "always",
         "cost": "per-mutant GUT legs (budget x timeout_s)",
         "skippable": False, "reuse": "resume v2 store (diff/resume)"},
    ]


def _check_baseline_requested() -> bool:
    """§SPEC-PREFLIGHT P3：--check-baseline（SEE-1773 A3：CLI 旗标经
    run_switches 会话槽显式注入，优先于 env；env 回退保留用户 shell 与
    测试注入面）。"""
    from godot_qa_toolkit.run_switches import session_check_baseline
    explicit = session_check_baseline()
    if explicit is not None:
        return explicit
    from godot_qa_toolkit.mutation.runner_support import _ENV_CHECK_BASELINE
    return os.environ.get(_ENV_CHECK_BASELINE, "").strip() \
        not in ("", "0", "false")


def _godot_binary_precondition(project_root: str, godot_ok: bool,
                               godot_evidence: str) -> dict:
    """§SPEC-DERIVED-A F1：godot_binary 前置块（只读探测）。

    ok 仅表解析/存在性——WSL 下 bash wrapper 是合法启动方式，**不得**
    因「非原生 ELF」判不可用；binary kind（detect_binary_kind 同源）与
    godot_launch_issue 静态诊断只如实落 evidence，供 dry-run 读者区分
    原生二进制与 wrapper。"""
    from godot_qa_toolkit.gutexec.engine import detect_binary_kind, godot_launch_issue

    _, issue = godot_launch_issue(str(project_root))
    kind = detect_binary_kind()
    evidence = (f"{godot_evidence} | kind={kind} | launch_issue="
                + (issue if issue else "none"))
    return {"ok": godot_ok, "evidence": evidence}


def _dry_run_lines_disclosure(select_lines, mutants) -> "dict | None":
    """卡尺 `--lines` 的求交披露在 dry-run 也与完整路径同源（requested/
    hit/skipped_no_site），避免只在实际执行轮才可见（自 _core_dry_run
    原样搬移）。未请求 `--lines` 返回 None。"""
    if select_lines is None:
        return None
    lines = {int(v) for v in select_lines}
    dry_hit = sorted({m.line for m in mutants if m.line in lines})
    return {
        "requested": sorted(lines),
        "requested_count": len(lines),
        "hit": dry_hit,
        "hit_count": len(dry_hit),
        "skipped_no_site": sorted(lines - set(dry_hit)),
    }


def _dry_run_selected_sites(path, mutants, select_ids, select_lines,
                            project_root=None) -> tuple:
    """SEE-1623 M5：dry-run 预览与真实执行同构（自 _core_dry_run 原样搬移）
    ——显式寻址（--mutation/--lines）先于估算应用（此前计数用全量位点，
    预览失真且掩盖数值校验）；全无位点抛与真实运行同文的显式错误（不再
    exit 0 假成功）。

    返回 (error_result, mutants, total_sites)：error_result 非 None 即调用
    方原样返回终止；未显式寻址时 total_sites 为 None（调用方保持原值）。"""
    if select_ids is None and select_lines is None:
        return None, mutants, None
    from godot_qa_toolkit.mutation.planner import selection_preview
    from godot_qa_toolkit.mutation.reporting import _setup_error_result
    try:
        selected, _sel_disc = selection_preview(mutants, select_ids,
                                                select_lines,
                                                project_root=project_root)
    except ValueError as e:
        return _setup_error_result(str(path), e), mutants, None
    return None, selected, len(selected)


def dry_run_map_preview(project_root: str, target_file: str | None = None) -> dict:
    """dry-run 预览的账本在场/新鲜状态只读探测（零续新零 GUT，不 import map_status）。

    数据源 `ledger_entry.freshness_state`；返回 `{"present", "fresh", "reason"}`，
    reason 词表保持 `map_missing`/`map_unusable`/`map_fresh`/`map_stale:<detail>`，
    `map_stale:` 前缀稳定（B08-2 D18 账本口径）。"""
    from godot_qa_toolkit.attrmap import ledger_entry

    try:
        st = ledger_entry.freshness_state(str(project_root))
    except Exception:  # noqa: BLE001 — 预览探测失败保守未知披露，不上抛
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    if not st.get("present"):
        return {"present": False, "fresh": None, "reason": "map_missing"}
    if st.get("fresh"):
        return {"present": True, "fresh": True, "reason": "map_fresh"}
    detail = ",".join(st.get("factors") or []) or "stale"
    return {"present": True, "fresh": False, "reason": f"map_stale:{detail}"}


def _ledger_info_bytes(project_root: str | None) -> int:
    """账本真实信息量（当前指针判定记录序列化字节量，非负 int）。

    P3：账本标识字符串不得当文件路径 stat——旧实现对 mapping.path（账本目录）
    取目录大小属假值；本口径取账本记录载荷大小，无账本/零记录为 0。"""
    if not project_root:
        return 0
    from godot_qa_toolkit.attrmap import ledger_entry

    try:
        rows = ledger_entry.record_query(str(project_root)).get("records") or []
    except Exception as e:  # noqa: BLE001 — 显式披露后按 0 兜底，不静默吞错
        print(f"mutation: ledger record_query for map_bytes failed "
              f"({type(e).__name__}: {e})", file=sys.stderr)
        return 0
    if not rows:
        return 0
    return len(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8"))


def _selection_scale(selection_meta: dict | None,
                     project_root: str | None = None) -> dict:
    """Map selection scale disclosure for dry-run：账本信息量字节数 + 选面命中脚本数。"""
    mapping = ((selection_meta or {}).get("mapping") or {})
    map_path = mapping.get("path")
    map_bytes = _ledger_info_bytes(project_root)
    tests = list((selection_meta or {}).get("tests") or [])
    return {
        "map_path": str(map_path) if map_path else None,
        "map_bytes": map_bytes,
        "selected_test_scripts": len(tests),
    }


def _core_dry_run(path, mutants, budget, scoped, total_sites, project_root,
                  tests_glob, binary_kind, resume2_store, mutate_all,
                  header_hash, scope_hashes, attention, identity,
                  selection_meta, select_ids, select_lines, select_mode,
                  equivalent: "dict | None" = None,
                  site_faces: "dict | None" = None,
                  site_selections: "dict | None" = None,
                  timeout_s: int = 600,
                  jobs: int | None = None,
                  clock: "StageClock | None" = None,
                  t0: "float | None" = None,
                  precomputed_plan: "dict | None" = None) -> dict:
    """dry_run（SPEC-009）估算与选面/求交披露（与完整执行路径同一判别点）。"""
    from godot_qa_toolkit.mutation import runner  # seam 活绑定：测试经 runner.dry_run_estimate 打替身
    # §SPEC-PLANFIELD-A：clock/t0 由 _run_mutation_core 传入（含
    # _core_setup 的 test_scan 段——重度解析在 dry-run 早退路径同样计入）；
    # 直调（测试）缺省自建。
    if clock is None:
        clock = StageClock()
    if t0 is None:
        t0 = time.monotonic()
    # SEE-1769 ①f（§SPEC-010）：选点/求交披露与真实执行路径同构——计入
    # selection 阶段，不留对账缝隙。
    with clock.stage("selection"):
        _sel_err, mutants, _sel_total = _dry_run_selected_sites(
            path, mutants, select_ids, select_lines,
            project_root=project_root)
        if _sel_err is not None:
            return _sel_err
        if _sel_total is not None:
            total_sites = _sel_total
    with clock.stage("planning"):
        estimate = runner.dry_run_estimate(
            str(path), mutants, budget, scoped, total_sites,
            project_root, tests_glob, binary_kind, resume2_store,
            mutate_all, header_hash, scope_hashes, attention=attention,
            identity=identity, select_ids=select_ids,
            select_lines=select_lines,
            tests_scripts=(selection_meta or {}).get("tests") or None,
            equivalent=equivalent,
            site_faces=site_faces, site_selections=site_selections)
    _dry_run_route_disclosure(estimate, selection_meta, select_mode,
                              select_ids, select_lines, mutants, clock)
    # SEE-1610 §SPEC-PLAN Phase 0：选面披露落定后重建同构 plan（V7 同构）。
    # SEE-1606 §SPEC-DERIVED-A：三静态输入独立成 derived 键（显式 timeout/
    # wiring hash/显式 tests glob；缺席不造）+ 只读静态前置块。
    # SEE-1769 ①f（§SPEC-010）：plan 组装全部计入 planning——静态前置、
    # execution_plan/meta（含映射预览对大地图的装载）、静态 plan、
    # 静态 ETA 与选面规模披露都在 dry-run 的 plan 工作里，不再留成
    # unexplained（复用既有 planning 键，不新增键面）。
    with clock.stage("planning"):
        facts = _dry_run_plan_facts(
            estimate, budget=budget, tests_glob=tests_glob,
            selection_meta=selection_meta, project_root=project_root,
            path=path, timeout_s=timeout_s, jobs=jobs)
        _dry_run_plan_eta(estimate, precomputed_plan=precomputed_plan,
                          facts=facts, tests_glob=tests_glob,
                          selection_meta=selection_meta,
                          project_root=project_root, path=path)
    estimate["summary"]["stage_timings"] = clock.disclosure()
    estimate["summary"]["stage_timings"]["total"] = round(
        time.monotonic() - t0, 3)
    return estimate


def _dry_run_route_disclosure(estimate, selection_meta, select_mode,
                              select_ids, select_lines, mutants, clock) -> None:
    """route_scan 段：选面披露 + selection_mode 兜底 + 卡尺求交披露。"""
    from godot_qa_toolkit.mutation.testscan import resolve_selection_mode, selection_disclosure
    with clock.stage("route_scan"):
        estimate["summary"].update(selection_disclosure(selection_meta))
    estimate["summary"].setdefault(
        "selection_mode",
        resolve_selection_mode(select_mode, selection_meta or {},
                               select_ids, select_lines))
    # 卡尺 `--lines` 的求交披露在 dry-run 也与完整路径同源（requested/
    # hit/skipped_no_site），避免只在实际执行轮才可见。
    _lines_disc = _dry_run_lines_disclosure(select_lines, mutants)
    if _lines_disc is not None:
        estimate["summary"]["lines_selection"] = _lines_disc


def _dry_run_plan_facts(estimate, *, budget, tests_glob, selection_meta,
                        project_root, path, timeout_s, jobs) -> dict:
    """planning 段前半：derived 键、execution_plan/meta 与静态前置披露。"""
    # seam 经 runner 模块属性运行时解析（测试在该处打替身）
    from godot_qa_toolkit.mutation.runner import _dry_run_static_preconditions
    from godot_qa_toolkit.mutation.executor import effective_jobs
    from godot_qa_toolkit.mutation.identity import boot_wiring_hash
    from godot_qa_toolkit.mutation.reporting import _execution_plan, _plan_meta
    explicit_glob = tests_glob if (selection_meta or {}).get(
        "source") == "explicit_tests" else None
    jobs_eff = effective_jobs(jobs)
    static_pc = _dry_run_static_preconditions(project_root, timeout_s)
    derived_extra = {"budget": budget, "explicit_timeout_s": timeout_s,
                     "boot_wiring_hash": boot_wiring_hash(str(project_root)),
                     "explicit_tests_glob": explicit_glob,
                     "jobs": jobs_eff}
    estimate["summary"]["execution_plan"] = _execution_plan(
        estimate["summary"], extra=derived_extra)
    # SEE-1606 §SPEC-P2：dry-run 计划预览元数据——映射状态/证明存在性
    # 只读探测（零续新、零 import、零 census；不计算 import_proof）；
    # validate_plan lint 仅供消费侧，不作运行门（此处不调用）。
    from godot_qa_toolkit.gutexec._prewarm import _proof_paths
    map_state = dry_run_map_preview(str(project_root), str(path))
    meta = _plan_meta(
        estimate["summary"]["execution_plan"], estimate["summary"],
        extra=derived_extra,
        map_state=map_state,
        import_proof_present=(
            _proof_paths(str(project_root))[1].is_file()),
        static_preconditions=static_pc,
        expensive_operations=_expensive_operations())
    estimate["summary"]["execution_plan_meta"] = meta
    # R-BUG-9（SEE-1668 §SPEC-004）：文档所述披露位置
    # summary.static_preconditions.baseline_health——此前新鲜图 dry-run 只把
    # 它嵌在 execution_plan_meta 下，照 help/runbook/contract 读看不到。
    # 既有嵌套键不删不改语义；本键只增，与 plan-only 形态同形。
    estimate["summary"]["static_preconditions"] = {
        "baseline_health": static_pc["baseline_health"]}
    return {"jobs_eff": jobs_eff, "static_pc": static_pc,
            "map_state": map_state}


def _dry_run_plan_eta(estimate, *, precomputed_plan, facts, tests_glob,
                      selection_meta, project_root, path) -> None:
    """planning 段后半：同构 plan 复用/重建、静态 ETA 与选面规模披露。"""
    # §SPEC-PLANFIELD-A：dry-run 同款全键阶段分解（planning/route_scan
    # 真实测量，其余阶段未发生为 0.0；total=墙钟基准，形态与实跑一致）
    # §SPEC-PLANFIRST：dry-run = plan 全部内容——静态问题清单（永不阻断，
    # severity 分级由消费方判；error 级在默认 run 入口阻断）
    # SEE-1769 ①g（§SPEC-010）：plan 门已算的 plan 直接复用（单文件
    # 链路下发）——实测两种 glob 形态（raw / 解析后 select-dir）的
    # plan 内容逐字段一致（仅 elapsed_s 反映唯一一次真实计算），避免
    # dry-run 的第二次 static_plan（QA 实测大地图上 ~11.6s 纯重复）。
    if precomputed_plan is not None:
        # 浅拷贝脱钩：plan 门的那份还归 plan 门所有，dry-run 侧随后的
        # eta 写入不得写进共享对象。
        estimate["summary"]["plan"] = dict(precomputed_plan)
    else:
        from godot_qa_toolkit.mutation.plancheck import static_plan
        estimate["summary"]["plan"] = static_plan(
            str(project_root), str(path), tests_glob)
    # SEE-1754 §SPEC-001～005：静态 ETA——只读常数级计算（零引擎/GUT/
    # prepare 调用，计算 <1s）；一行 stderr 摘要；dry-run 不写校准。
    from godot_qa_toolkit.mutation.eta import compute_eta, stderr_line as _eta_stderr_line
    from godot_qa_toolkit.timing import project_relative as _project_relative
    from godot_qa_toolkit.mutation.shadowpool import _pool_dir as _farm_pool_dir
    farm_warm = any((_farm_pool_dir(str(project_root))).glob("slots/*"))
    eta = compute_eta(
        executed=estimate["summary"].get("executed_estimate"),
        jobs_effective=facts["jobs_eff"],
        project_root=str(project_root),
        target_res="res://" + _project_relative(str(project_root),
                                                str(path)),
        map_reason=facts["map_state"].get("reason"),
        import_missing=not facts["static_pc"]["import_cache"]["ok"],
        farm_warm=farm_warm)
    estimate["summary"]["plan"]["eta"] = eta
    print(_eta_stderr_line(eta), file=sys.stderr)
    estimate["summary"]["selection_scale"] = _selection_scale(
        selection_meta, project_root=project_root)


def _try_caliper_parallel(*, c: dict, path, project_root: str,
                          original_src: str, executed_list, reused,
                          results_uncovered, prior_entries, disclosures,
                          budget, tests_glob, timeout_s,
                          precomputed_baseline, store2, timeout_factor,
                          scoped: bool, identity, worker_channel,
                          select_mode: str, selection_meta: dict, retry_ids,
                          select_ids, select_lines, jobs,
                          break_on_baseline_failure: bool,
                          baseline_break_trigger: str, kill_bail,
                          clock: StageClock, binary_kind: str | None,
                          eta_started_monotonic: "float | None" = None):
    """SEE-1726 §SPEC-004：多位点卡尺并行派发门（不可并行面返回 None）。

    基线脏/中止形态由并行层返回 None，调用方退回串行面（既有中止 JSON
    契约单源）。"""
    if not caliperchunks.parallel_eligible(
            select_lines=select_lines, select_ids=select_ids,
            retry_ids=retry_ids, jobs=jobs, n_retry=len(executed_list)):
        return None
    from godot_qa_toolkit.mutation.caliper_parallel import run_parallel
    # §SPEC-032 H3/H4：与 run_parallel 签名一致（旧调用误传 jobs/
    # eta_started_monotonic → 必现 TypeError）；动态基点 = 命令入口
    # （调用方已把 command_started 换入 eta_started_monotonic）。
    return run_parallel(
        path=path, project_root=project_root, original_src=original_src,
        mutants=c["mutants"], executed_list=executed_list, reused=reused,
        results_uncovered=results_uncovered, prior_entries=prior_entries,
        scope_hashes=c["scope_hashes"], disclosures=disclosures,
        budget=budget, tests_glob=tests_glob, timeout_s=timeout_s,
        precomputed_baseline=precomputed_baseline, store2=store2,
        timeout_factor=timeout_factor, header_hash=c["header_hash"],
        scoped=scoped, total_sites=c["total_sites"], identity=identity,
        worker_channel=worker_channel, select_mode=select_mode,
        selection_meta=selection_meta, requested_jobs=int(jobs),
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger, kill_bail=kill_bail,
        clock=clock, binary_kind=binary_kind,
        run_started_monotonic=eta_started_monotonic,
        command_started_monotonic=eta_started_monotonic)
