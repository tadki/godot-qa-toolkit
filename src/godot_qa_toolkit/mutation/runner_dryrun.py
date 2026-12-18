"""mutation runner dry-run/core 段（SEE-1754 Tidy 自 runner_support 再拆，零行为搬移）：前置探测与 dry-run 静态门、setup/caliper、ETA 回填投影、卡尺并行入口。经 runner 与 runner_support 重导出保持原引用面；回引 runner 命名空间时用函数级导入（仓内既有惯用法）。"""

from __future__ import annotations
import os
import sys
import time
from pathlib import Path
from ..source_io import anchor_to_project_root
from .ops import (  # noqa: F401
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
from ..gutexec.engine import (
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
from .identity import (COLD_SCHEME, INJECT_SCHEME,
                       WORKER_SCHEME, identity_pack, killer_certificate,
                       suspected_orphan)
from .stagetiming import StageClock, reconcile, self_rss_peak_mb
from .constants import DEFAULT_TIMEOUT_S
from .worker_channel import (RouteDriftError, build_worker_disclosure,
                             degraded_worker_disclosure, identity_for_target,
                             resolve_exec_scheme,
                             run_worker_legs, worker_enabled)
from .reporting import (
    BaselineRedUnskipped,
    _attention_note, _classify_mutant_run, _mutant_record,
    _no_sites_result, _record_invalid_mutants, _require_baseline_snapshot,
    _route_drift_result, _run_error_result,
    _setup_error_result,
    _mutation_report,
    _valid_mutants,
    classify_worker_leg, line_text_of,)
from .planner import dry_run_estimate, plan_execution
from .scopemanifest import build_manifest
from .runhelp import (  # noqa: F401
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
from . import caliperchunks, face_events, killbail


def _godot_project_path(project_root: str) -> str:
    """--path 语义随 detect_binary_kind() 同源（§SPEC-1525-002）：委托
    inject.godot_project_path 统一原语——win64 通道 /mnt/ 转 Windows 形式
    （行为与 af728f5 逐字节一致）、linux 通道原生不转换，转换子进程行为
    与 coverage 共用一份，勿在此模块再分叉。"""
    return _unified_godot_project_path(project_root)


def _record_eta_actual(s: dict, wall_s: float, jobs: "int | None",
                       project_root: str, file_path: str,
                       pre_impl_s: "float | None" = None) -> None:
    """eta_actual 回填 + 同文件腿样本单写（run_mutation 收尾点机械抽取）。

    wall_s = run_mutation 入口到统一 JSON 组装的墙钟（§SPEC-004 command_wall
    口径，不经 stage_timings.total 冒充）；executed = 实际执行位点数；
    腿样本 = 去固定项后按轮折算，供 dry-run 的 project_history 校准。"""
    from ..timing import project_relative
    from .executor import effective_jobs
    jobs_eff = int(s.get("jobs") or effective_jobs(jobs) or 1)
    executed = int(s.get("executed") or s.get("mutants") or 0)
    if executed <= 0:
        return
    stages = s.get("stage_timings") or {}
    fixed_s = sum(float(stages.get(k) or 0.0)
                  for k in ("farm_provision", "baseline", "prewarm",
                            "import_prepare", "gherkin_arm", "gut_full_arm"))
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
    from .eta import record_file_leg
    sample = {
        "leg_s": round(leg_s, 3), "jobs": jobs_eff, "executed": executed,
        "wall_s": round(wall_s, 3),
        "channel": "serial" if jobs_eff == 1 else "parallel",
        "at": round(time.time(), 3)}
    if step_s is not None:
        sample["step_s"] = step_s
        sample["impl_overhead_s"] = impl_overhead_s
    # §SPEC-027：CLI 相位（pre_impl_s = t0 − command_started，同一单调
    # 时钟直测）随既有腿样本入校准存储——可选字段，不读最终墙钟反推。
    if pre_impl_s is not None:
        sample["pre_impl_s"] = pre_impl_s
    calibration_recorded = record_file_leg(project_root, target_res, sample)
    s["eta_actual"] = {
        "scope": "command_wall",
        "wall_s": round(wall_s, 3),
        "channel": "serial" if jobs_eff == 1 else "parallel",
        "jobs": jobs_eff,
        "executed": executed,
        "baseline_source": "reused" if s.get("baseline_reused") else "cold",
        "calibration_recorded": bool(calibration_recorded),
    }
    # §SPEC-020：在线动态 ETA 判据快照（checkpoints + 终态）随 eta_actual
    # 出报告——只增键，不改变既有 eta_actual 语义。
    if s.get("eta_dynamic"):
        s["eta_actual"]["dynamic"] = s["eta_dynamic"]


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
    from .testscan import concurrency_disclosure
    cap_disc = concurrency_disclosure(
        "lines", None, 1, requested_jobs=int(jobs),
        serial_reason="caliper_serial")
    if cap_disc:
        s.update(cap_disc)


def _core_setup(file_path, project_root, tests_glob, binary_kind,
                worker_channel, identity, selection_meta, select_mode, clock,
                mutation_warning, dry_run=False) -> tuple:
    """core 前置：目标锚定、选面解析、源码/身份/路由、收集与 manifest 标定。
    返回 (error_result_or_None, ctx)；error 在场时 ctx 为空（目标缺失 /
    收集异常 → error 契约）。"""
    path = Path(anchor_to_project_root(file_path, project_root))
    if not path.is_file():
        raise FileNotFoundError(
            f"mutation target not found: {file_path} (anchored: {path})")
    selection_meta = dict(selection_meta or {})
    # SEE-1583 §SPEC-012：串行/卡尺路径与编排路径同源遵守 select_mode
    # （SEE-1587 默认 line）——不可用映射 fail-loud，无静默全脸路径。
    # SEE-1587：显式 --tests 也经同一守门函数，披露「未使用行级选面」。
    # SEE-1604 D2：dry-run 抑制映射续新（allow_renew=False）——清点操作
    # 绝不拉起全链 GUT；陈旧/自锁映射降级未圈定清点。
    with clock.stage("test_scan"):
        # §SPEC-032/D1：run 阶段不再自己续新 map（prepare 后再漂移 →
        # 既有具名失败、零 mutant）——renew 固定 False
        tests_glob, selection_meta = _resolve_auto_glob(
            tests_glob, str(path), project_root, selection_meta,
            select_mode=select_mode, allow_renew=False)
    # 活绑定写回 runner 命名空间：def 与全部读侧（含 reporting 的
    # getattr(runner, ...)）都在 runner 模块全局上，单写者单源。
    from . import runner as _rm
    _rm._FACE_SCRIPT_BY_BASENAME = {
        Path(t).name: t for t in (selection_meta.get("tests") or [])}
    original_src = path.read_text(encoding="utf-8")
    kind = binary_kind or detect_binary_kind()
    target_res_early = _res_path_of(str(path), str(project_root))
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
            return _route_drift_result(str(path), e), {}
    if identity is None:
        identity = identity_pack(project_root, kind, exec_scheme=exec_scheme)
    try:
        raw_mutants = _collect_mutations(original_src, str(path))
    except Exception as e:
        return _setup_error_result(str(path), e), {}
    # P1 manifest 标定（定案 D1/D2/D3 + L6）：scope 提取 → no-mutate 过滤
    # → stable id。total_sites 按过滤后位点数计（无位点 scope 不进 manifest）。
    header_hash, spans, mutants, scope_hashes = build_manifest(
        original_src, str(path), raw_mutants)
    # SEE-1756 B1：等价账本唯一询问入口——位点标定后、排运行计划之前，
    # 每个文件恰一次；算子/差分/报告不再判等价。schema 不合法 → 具名
    # fail-loud（零位点执行）。
    from . import equivalent as _equiv
    try:
        ledger = _equiv.query_file(project_root, original_src, mutants,
                                   file_label=str(path),
                                   scopes=scope_hashes)
    except _equiv.EquivalenceLedgerError as e:
        return _run_error_result(
            str(path),
            f"equivalence ledger invalid — zero sites executed: {e}",
            f"equivalence ledger schema error: {e}"),
        {}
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
    # R3 契约 5 粒度单源：每文件每次运行算一次，四条入口共用同一份
    # site_faces / site_selections / mapped_lines（planner.site_granularity
    # 唯一出处；串行/卡尺/dry-run/父层不再各算各的）。
    from .planner import site_granularity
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
    from .truth_select import resolve_line_group_selection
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
    """§SPEC-PREFLIGHT P3：--check-baseline（CLI 设 env 单点）。"""
    from .runner_support import _ENV_CHECK_BASELINE
    return os.environ.get(_ENV_CHECK_BASELINE, "").strip() \
        not in ("", "0", "false")


def _godot_binary_precondition(project_root: str, godot_ok: bool,
                               godot_evidence: str) -> dict:
    """§SPEC-DERIVED-A F1：godot_binary 前置块（只读探测）。

    ok 仅表解析/存在性——WSL 下 bash wrapper 是合法启动方式，**不得**
    因「非原生 ELF」判不可用；binary kind（detect_binary_kind 同源）与
    godot_launch_issue 静态诊断只如实落 evidence，供 dry-run 读者区分
    原生二进制与 wrapper。"""
    from ..gutexec.engine import detect_binary_kind, godot_launch_issue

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
    from .planner import selection_preview
    from .reporting import _setup_error_result
    try:
        selected, _sel_disc = selection_preview(mutants, select_ids,
                                                select_lines,
                                                project_root=project_root)
    except ValueError as e:
        return _setup_error_result(str(path), e), mutants, None
    return None, selected, len(selected)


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
                  t0: "float | None" = None) -> dict:
    """dry_run（SPEC-009）估算与选面/求交披露（与完整执行路径同一判别点）。"""
    from .runner import _dry_run_static_preconditions
    from . import runner  # seam 活绑定：测试经 runner.dry_run_estimate 打替身
    # §SPEC-PLANFIELD-A：clock/t0 由 _run_mutation_core 传入（含
    # _core_setup 的 test_scan 段——重度解析在 dry-run 早退路径同样计入）；
    # 直调（测试）缺省自建。
    if clock is None:
        clock = StageClock()
    if t0 is None:
        t0 = time.monotonic()
    _sel_err, mutants, _sel_total = _dry_run_selected_sites(
        path, mutants, select_ids, select_lines, project_root=project_root)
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
    from .testscan import resolve_selection_mode, selection_disclosure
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
    # SEE-1610 §SPEC-PLAN Phase 0：选面披露落定后重建同构 plan（V7 同构）。
    # SEE-1606 §SPEC-DERIVED-A：三静态输入独立成 derived 键（显式 timeout/
    # wiring hash/显式 tests glob；缺席不造）+ 只读静态前置块。
    from .executor import effective_jobs
    from .identity import boot_wiring_hash
    from .reporting import _execution_plan, _plan_meta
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
    from .truth_select import map_preview_state
    from ..gutexec._prewarm import _proof_paths
    _map_state = map_preview_state(str(project_root), str(path))
    _meta = _plan_meta(
        estimate["summary"]["execution_plan"], estimate["summary"],
        extra=derived_extra,
        map_state=_map_state,
        import_proof_present=(
            _proof_paths(str(project_root))[1].is_file()),
        static_preconditions=static_pc,
        expensive_operations=_expensive_operations())
    estimate["summary"]["execution_plan_meta"] = _meta
    # R-BUG-9（SEE-1668 §SPEC-004）：文档所述披露位置
    # summary.static_preconditions.baseline_health——此前新鲜图 dry-run 只把
    # 它嵌在 execution_plan_meta 下，照 help/runbook/contract 读看不到。
    # 既有嵌套键不删不改语义；本键只增，与 plan-only 形态同形。
    estimate["summary"]["static_preconditions"] = {
        "baseline_health": static_pc["baseline_health"]}
    # §SPEC-PLANFIELD-A：dry-run 同款全键阶段分解（planning/route_scan
    # 真实测量，其余阶段未发生为 0.0；total=墙钟基准，形态与实跑一致）
    # §SPEC-PLANFIRST：dry-run = plan 全部内容——静态问题清单（永不阻断，
    # severity 分级由消费方判；error 级在默认 run 入口阻断）
    from .plancheck import static_plan
    estimate["summary"]["plan"] = static_plan(
        str(project_root), str(path), tests_glob)
    # SEE-1754 §SPEC-001～005：静态 ETA——只读常数级计算（零引擎/GUT/
    # prepare 调用，计算 <1s）；一行 stderr 摘要；dry-run 不写校准。
    from .eta import compute_eta, stderr_line as _eta_stderr_line
    from ..timing import project_relative as _project_relative
    from .shadowpool import _pool_dir as _farm_pool_dir
    _farm_warm = any((_farm_pool_dir(str(project_root))).glob("slots/*"))
    _eta = compute_eta(
        executed=estimate["summary"].get("executed_estimate"),
        jobs_effective=jobs_eff,
        project_root=str(project_root),
        target_res="res://" + _project_relative(str(project_root),
                                                str(path)),
        map_reason=_map_state.get("reason"),
        import_missing=not static_pc["import_cache"]["ok"],
        farm_warm=_farm_warm)
    estimate["summary"]["plan"]["eta"] = _eta
    print(_eta_stderr_line(_eta), file=sys.stderr)
    estimate["summary"]["stage_timings"] = clock.disclosure()
    estimate["summary"]["stage_timings"]["total"] = round(
        time.monotonic() - t0, 3)
    return estimate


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
    from .caliper_parallel import run_parallel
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
