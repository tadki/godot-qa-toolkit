
"""SEE-1321 mutation 编排：文件级并发 + 同文件 per-mutant 并发（SPEC-003/004/008）。

--jobs N（动态上限单源 perf，§SPEC-008）：
- 不同目标文件并发评估（SPEC-003 文件级路径）；
- 内存注入路径下同文件 per-mutant 并发放开（Atlas 裁决 2026-09-19：内存注入
  实证磁盘零竞态，取消「同文件多 worker」对注入路径的禁令——复用 per-mutant
  mutant_slice 分片；磁盘改写兜底路径若被引入仍严禁同文件多 worker）。
- 并发前预热 `godot --headless --import`（幂等）。
- 同次运行内 baseline 复用：同一 tests_glob 只冷启动跑一次，快照传各 worker；
  禁止跨 mtime 复用（快照不落盘、进程结束即失效）。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack, nullcontext
from pathlib import Path

from ..source_io import anchor_targets_to_project_root
from . import cost_priors, shadow
from .ops import _collect_mutations
from .reporting import (SURVIVOR_DETAIL_KEYS, SURVIVORS_CAP, _mutant_record,
                        _valid_mutants, reused_nontermination_killed_ids)
from ..coverlink import (COVERAGE_PREFILTER_MISS_STATES,
                        COVERAGE_PREFILTER_SOURCES, MAP_PATH_UNRESOLVED,
                        coverage_prefilter_summary, selection_map_path)
from .prefilter import apply_coverage_prefilter
from .identity import certificate_valid, identity_pack
from .baseline import (_BASELINE_FAILURE_REASONS, _baseline_key,
                       _run_baseline_snapshot)
from .progress import new_run_id
from .resume2 import ResumeStoreV2
from .diffengine import budget_on_retry, plan_diff, untouched_ranges
from .scopemanifest import build_manifest
from .shadow import qa_disk_bytes
from ..stagetiming import (StageClock, merge_execution_stages,
                          reconcile,
                          self_rss_peak_mb)
from .runner import (_auto_scan_tests_glob_meta, _resolve_auto_glob,
                     _res_path_of, DEFAULT_BASELINE_DIRTY_TRIGGER,
                     run_mutation)

# SEE-1796 Code 2A（§SPEC-008/011/022）：动态封顶/原因码/披露块的决策
# 单源在 gutexec.perf 公开面；executor 只做薄调用与参数传递。
from ..gutexec import perf

# SEE-1754 Tidy：ETA 聚合胶水物理迁至 eta_online 模块（零行为拆分，同
# SEE-1594 BTIDY 先例）；再导出保持既有 executor.* 引用面与 patch 缝。
from .eta_online import (_merge_eta_dynamic, _pick_latest_checkpoints,  # noqa: F401
    _pick_latest_final, _run_level_checkpoints, _tail_ctx)


# SEE-1770 §SPEC-003：seam 二选一——executor 命名空间的
# _apply_coverage_prefilter 改绑 planner 侧适配器（唯一活适配器，
# planning 版已删）；串行（planner）与并行（planning._x）同一解析点。
from .planner import _apply_coverage_prefilter  # noqa: F401 — patch 缝
# SEE-1594 BTIDY：规划/合并簇物理迁移至 planning/merging 模块（零行为拆分）；
# 再导出保持既有 executor.* 引用面与 monkeypatch seam（替身钉死契约）。
from .planning import (  # noqa: F401
    _attach_chunk_selection, _auto_scan_tests_glob, _ensure_shared_baseline,
    _fn_group_chunks, _fid_of_line, _line_group_chunks, _plan_file_chunks,
    _precompute_baselines, _prepare_baseline_root, _provision_farm_slot,
    _slice_retry_ids, _warn_serial_fallback, _warn_site_scale,
)
from .merging import (  # noqa: F401
    _accumulate_chunk, _attention_details, _chunk_worker, _file_summary,
    _merge_results, _order_results, _see1550_disclosures,
    _truncation_disclosure, strip_internal_result_keys,
)

# SEE-1754 Tidy：impl 编排支撑物理迁至 executor_impl 模块（零行为
# 拆分，同 SEE-1594 BTIDY 先例）；再导出保持既有引用面与 patch 缝。
from .executor_impl import (  # noqa: F401
    _dry_run_list, _serial_fast_path, _detect_binary_kind, _group_by_file,
    _guard_baseline, _impl_prep, _settled_error, _settled_no_sites,
    _settled_all_uncovered, _red_map_from_snapshots, _build_chunks,
    _gate_collect_total, _zero_ref_terminal, _single_file_serial_gate,
    _impl_serial_gate, _impl_fast_path, _project_host_wait,
    _merge_chunk_diagnostics, _VERDICT_SUMMARY_KEY, _inject_reused,
    _inject_selection_block, _inject_uncovered, _inject_diff_disclosure,
    _inject_one,
)

# 进程池工厂缝（tests setattr 注入替身；§4.6 P2 收敛：裸类赋值改惰性解析）。
_worker_pool = (lambda: ProcessPoolExecutor)()

# §SPEC-203 测量专用 gated 旋钮：缺省 = master 现行为（等价钉子钉死），
# set 时生效并在 stdout 披露（knobs_disclosure）。
ENV_JOBS_CAP = "GQT_MUTATION_JOBS_CAP"
ENV_BASELINE_IN_FARM = "GQT_MUTATION_BASELINE_IN_FARM"


def _env_jobs_cap() -> "int | None":
    """`GQT_MUTATION_JOBS_CAP` 解析（D-006 推荐 A）：未设/空 → None；
    正整数（含 1）→ 原值；`"0"`/负数/非数字 → stderr 告警（保留
    `invalid` 与变量名）后按未设处理。钳制合成在 perf.plan_job_width。"""
    raw = os.environ.get(ENV_JOBS_CAP, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        value = None
    if not value or value < 1:
        print(f"mutation: invalid {ENV_JOBS_CAP}={raw!r} — falling back to "
              f"the default cap", file=sys.stderr)
        return None
    return value

def jobs_cap() -> int:
    """动态基准上限 min(D, env_cap)（§SPEC-008 单源；env 覆写同样受 D
    封顶；D=0 = 需排队）。default_jobs/effective_jobs 经本函数同源。"""
    d = perf.entry_dynamic_cap(perf.snapshot_cached(), "mutation")
    env_cap = _env_jobs_cap()
    return d if env_cap is None else min(d, env_cap)

def default_jobs(jobs: int | None) -> int:
    """生效宽度单源（经 jobs_cap 同源；monkeypatch 缝保持有效）。"""
    return perf.plan_job_width(jobs, jobs_cap())

def effective_jobs(jobs: int | None) -> int:
    """真跑编排生效值（dry-run derived 同源）：显式 1 → 1，否则动态钳制。"""
    return default_jobs(jobs)

def baseline_in_farm_requested() -> bool:
    """§SPEC-203：baseline 移入 ext4 影子槽（opt-in，缺省 OFF——D5「真实仓
    baseline 权威」默认路径不动）。真值解析与 full_census_requested 同款。"""
    return os.environ.get(ENV_BASELINE_IN_FARM, "").strip() \
        not in ("", "0", "false")

def knobs_disclosure(baseline_in_farm_effective: bool | None = None) -> dict:
    """旋钮 set 时才披露（缺省全 unset = {}，stdout 逐位不变）。

    baseline_in_farm 披露【实际生效值】：制备失败降级回真实仓时为 False
    （降级本身已 stderr 告警，此处数据面如实登记）。"""
    disc: dict = {}
    if os.environ.get(ENV_JOBS_CAP, "").strip() != "":
        disc["jobs_cap"] = jobs_cap()
    if os.environ.get(shadow.ENV_POOL_MAX_SLOTS, "").strip() != "":
        disc["pool_max_slots"] = shadow.pool_max_slots()
    if baseline_in_farm_requested():
        disc["baseline_in_farm"] = bool(baseline_in_farm_effective)
    return disc


def prewarm_import(project_root: str) -> dict:
    """并发路径预热：导入幂等，消除 worker 首轮 .godot 缓存竞争。

    非 Godot 项目目录（无 project.godot，如单测 toy fixture）跳过——
    godot --import 会退化为全盘资源扫描挂住。预热失败（含超时）降级为
    告警继续——预热是优化项，其失败不得打破统一 JSON 契约（LOW-5）。

    SEE-1571 §SPEC-509：预热走新鲜度证明流（mutation/prewarm_proof.py，
    §SPEC-507 定案设计经质量门全闭）——默认启用，输入与导入产物双内容
    摘要与证书逐位一致才跳过导入；`GQT_PREWARM_SENTINEL=0|false|no` 为
    逃生门（始终导入）；fresh-skip 时 stderr 披露 proof_id 与双摘要前缀，
    重导入披露具体原因。
    """
    if not os.path.isfile(os.path.join(project_root, "project.godot")):
        return {"decision": "skipped_non_project", "import_calls": 0,
                "reason": "no_project_godot"}
    from ..gutexec import _prewarm as prewarm_proof
    return prewarm_proof.prewarm_with_proof(project_root)


def run_mutation_files(
    files: list[str],
    project_root: str,
    precomputed_plan: "dict | None" = None,
    budget: int = 50,
    timeout_s: int = 600,
    dry_run: bool = False,
    tests_glob: str | None = None,
    jobs: int | None = None,
    binary_kind: str | None = None,
    timing_store=None,
    mutation_warning: int | None = None,
    timeout_factor: float | None = None,
    mutate_all: bool = False,
    reuse_coverage: bool = True,
    worker_channel: bool | None = None,
    select_mode: str = "full",
    break_on_baseline_failure: bool = False,
    baseline_break_trigger: str = DEFAULT_BASELINE_DIRTY_TRIGGER,
    kill_bail: bool | None = None,
    run_t0: "float | None" = None,
    command_started_monotonic: "float | None" = None,
) -> dict:
    """多文件 / 多 mutant 编排入口（§SPEC-202 运行级测量面挂载点）。

    dry-run（SPEC-009 零 GUT 契约）信封不加测量字段；常规路径在信封挂
    stage_timings / rss_peak_mb / disk_delta_bytes（只加不改），旋钮 set
    时挂 knobs——单文件 flat CLI 契约的信封键随 unwrap 丢失，单文件时
    投影进 summary（多文件语义归 run，逐文件不投影）。
    """
    # SEE-1772 §SPEC-007 I17：run 从零收口 run_lifecycle.reset_run_state。
    from .run_lifecycle import reset_run_state
    reset_run_state(project_root)
    # §SPEC-PLANFIRST：默认 run 的第一步 = plan（静态穷查 ≤10s）——
    # error 级问题即停并列问题（不跑任何重活）；无问题自动进入 prepare。
    # §SPEC-032/D1：CLI 已跑过 plan 时直接复用（收敛重复 static_plan）
    plan = precomputed_plan
    if plan is None:
        from .plancheck import static_plan
        plan = static_plan(project_root, files[0] if files else None,
                           tests_glob)
    plan_errors = [p for p in plan["problems"] if p["severity"] == "error"]
    print(f"mutation: plan {len(plan['problems'])} problem(s) "
          f"({len(plan_errors)} error) in {plan['elapsed_s']}s"
          + (" — BLOCKED" if (plan_errors and not dry_run) else ""),
          file=sys.stderr)
    if plan_errors and not dry_run:
        # SEE-1623 M7：信封归一——plan 只在 summary（顶层 plan/error 键
        # 撤销），failures 恒在场（§SPEC-1312 flat 契约）。
        # SEE-1772 §SPEC-007 I6：信封构造收口 plancheck 公开单源。
        from .plancheck import build_plan_blocked_payload
        return build_plan_blocked_payload(
            plan, results=[{"file": f, "ok": False,
                            "summary": {"error": "plan_blocked",
                                        "plan": plan}}
                           for f in files])
    if dry_run:
        # SEE-1769 ①g（§SPEC-010）：单文件 dry-run 把 plan 门的
        # static_plan 结果下发到 per-file planning 复用——whole run 恰一次
        # 计算（内容与现地计算一致，见 _core_dry_run 注释）；多文件仍逐
        # 文件现算（plan 逐文件输入不同）。
        envelope = _run_mutation_files_impl(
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
        # SEE-1796 2A（§SPEC-011）：dry-run 预览披露（原始请求口径）。
        block = perf.disclosure_block(perf.ask({
            "entry": "mutation",
            "units": {"pool_worker": effective_jobs(jobs)},
            "requested_jobs": jobs if jobs is not None
            else max(2, (os.cpu_count() or 2) // 2),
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
    # §SPEC-PLANFIRST：prepare 启动披露（缺失前置将由既有惰性路径补齐，
    # 每步具名失败/独立超时保留）
    print("mutation: prepare filling missing preconditions "
          "(import -> map -> baseline) — see [[plan]] warnings above",
          file=sys.stderr)
    clock = StageClock()
    knob_state: dict = {}
    disk_before = qa_disk_bytes(project_root)
    t0 = time.monotonic()
    envelope = _run_mutation_files_impl(
        files, project_root, budget=budget, timeout_s=timeout_s,
        dry_run=dry_run, tests_glob=tests_glob, jobs=jobs,
        binary_kind=binary_kind, timing_store=timing_store,
        mutation_warning=mutation_warning, timeout_factor=timeout_factor,
        mutate_all=mutate_all, reuse_coverage=reuse_coverage,
        worker_channel=worker_channel, clock=clock, knob_state=knob_state,
        select_mode=select_mode, run_t0=t0,
        command_started_monotonic=command_started_monotonic,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail)
    # §SPEC-027/D-013：CLI 相位 = run t0 − 命令入口（同一单调时钟直测），
    # 信封内部测量字段——收尾单写进既有 file-timing 校准存储。
    if command_started_monotonic is not None:
        envelope["pre_impl_s"] = round(
            max(t0 - command_started_monotonic, 0.0), 3)
    return strip_internal_result_keys(_finalize_run_envelope(  # SEE-1802 2B 返修高 5：统一剥离内部临时键
        envelope, files, project_root, clock, knob_state, t0, disk_before))

def _finalize_run_envelope(envelope: dict, files: list[str],
                           project_root: str, clock: StageClock,
                           knob_state: dict, t0: float,
                           disk_before: int) -> dict:
    """常规路径信封装饰（§SPEC-202 只加不改）：总耗时与执行阶段合并、
    系统测量字段挂载、单文件投影、旋钮披露、E6-5 成本先验收尾写。"""
    wall_s = time.monotonic() - t0
    clock.add("total", wall_s)
    for r in envelope.get("results", []):
        merge_execution_stages(
            clock, (r.get("summary") or {}).get("stage_timings"))
    envelope["stage_timings"] = clock.disclosure()
    prewarm_info = envelope.get("prewarm") or {}
    envelope["stage_reconciliation"] = reconcile(
        envelope["stage_timings"], wall_s,
        prewarm_import_s=float(prewarm_info.get("import_wall_s") or 0.0),
        prewarm_decision=prewarm_info.get("decision"))
    envelope["rss_peak_mb"] = self_rss_peak_mb()
    envelope["disk_delta_bytes"] = qa_disk_bytes(project_root) - disk_before
    disc = knobs_disclosure(knob_state.get("baseline_in_farm"))
    if disc:
        envelope["knobs"] = disc
    _project_single_file(envelope, files, project_root)
    return envelope

def _project_run_fields(envelope: dict, results: list) -> None:
    """运行级测量字段投影进唯一文件 summary：磁盘增量、旋钮披露、
    prewarm、阶段对账、GUT 诊断、卡住登记与 host_wait 来源。"""
    results[0]["summary"]["disk_delta_bytes"] = \
        envelope["disk_delta_bytes"]
    if envelope.get("knobs"):
        results[0]["summary"]["knobs"] = envelope["knobs"]
    if envelope.get("prewarm"):
        results[0]["summary"]["prewarm"] = envelope["prewarm"]
    if envelope.get("stage_reconciliation"):
        results[0]["summary"]["stage_reconciliation"] = \
            envelope["stage_reconciliation"]
    # §SPEC-010 + §SPEC-023 + §SPEC-019 + SEE-1772 §SPEC-007 I17：
    # 尾投影收口 run_lifecycle.project_run_diagnostics。
    from .run_lifecycle import project_run_diagnostics
    project_run_diagnostics(results[0]["summary"])


def _project_eta_dynamic(envelope: dict, results: list, project_root: str,
                         files: list[str]) -> "tuple[dict | None, list]":
    """各 shard 的在线动态 ETA 合并投影；候选在合并覆盖前取
    （尾段回填复用候选 history）。"""
    # 候选须在合并覆盖 results[0] 之前取（否则尾段回填读到空 history）。
    from ..timing import project_relative as _pr_eta
    _cands = [r.get("summary", {}).get("eta_dynamic") or {}
              for r in results]
    dyn = _merge_eta_dynamic(_cands,
                             project_root=project_root,
                             target_res="res://" + _pr_eta(project_root,
                                                           files[0]))
    if dyn is not None:
        results[0]["summary"]["eta_dynamic"] = dyn
    return dyn, _cands


def _record_eta_actual_and_tail(envelope: dict, results: list,
                                project_root: str, files: list[str],
                                dyn: "dict | None", _cands: list) -> None:
    """eta_actual 以信封墙钟重建 + 尾段/步长/overhead 回填校准样本；
    键集与串行路径一致（schema 单源 ``eta.ETA_ACTUAL_KEYS``）；
    update 保原地变更语义（分片透传键面不被覆盖丢弃）。"""
    wall = (envelope.get("stage_reconciliation") or {}).get("wall_s")
    if not wall:
        return
    summary = results[0]["summary"]
    ea = summary.get("eta_actual") or {}
    from .eta import make_eta_actual
    ea.update(make_eta_actual(
        scope="command_wall", wall_s=round(float(wall), 3),
        channel="parallel", jobs=max(int(envelope.get("jobs") or 1), 1),
        executed=int(summary.get("executed")
                     or summary.get("mutants") or 0),
        baseline_source=("reused" if summary.get("baseline_reused")
                         else "cold"),
        calibration_recorded=bool(ea.get("calibration_recorded")),
        dynamic=dyn))
    results[0]["summary"]["eta_actual"] = ea
    # §SPEC-027/029/032-M4：CLI 相位、稳态步长、尾段与 impl 固定开销
    # 的直测样本——抽取为 ``_impl_calibration_numbers``；
    # record_file_leg 的落盘形态见 ``_emit_leg_sample``。
    last_done, _phase, _step, _tail, _overh = _impl_calibration_numbers(
        envelope, summary, wall, _cands)
    from ..timing import project_relative as _pr
    _res = "res://" + _pr(project_root, files[0])
    ea["calibration_recorded"] = bool(_emit_leg_sample(
        project_root, _res, last_done, _phase, _step, _tail, _overh))
    summary["eta_actual"] = ea


def _impl_calibration_numbers(envelope: dict, summary: dict, wall,
                              _cands: list) -> tuple:
    """尾段回填样本的直测数值：last_done（各分片末次完成时刻最大值）、
    CLI 相位、step_s、post_run_s（尾段）与 impl_overhead_s。"""
    last_done = _last_completion(_cands)
    _phase, _step, _tail, _overh = _calibration_step_tail(
        envelope, summary, wall, last_done)
    return last_done, _phase, _step, _tail, _overh


def _last_completion(_cands: list) -> "float | None":
    """SEE-1754 §SPEC-026 提交 B：各分片末次完成时刻最大值（同通道）——
    尾段 = run 结束 − 该时刻，供下次 dry-run 的尾段先验。"""
    last_done = None
    for c in _cands:
        for e in c.get("history") or []:
            le = float(e.get("elapsed_s") or 0.0)
            if last_done is None or le > last_done:
                last_done = le
    return last_done


def _calibration_step_tail(envelope: dict, summary: dict, wall,
                           last_done: "float | None") -> tuple:
    """§SPEC-027/029 修正页 B + §SPEC-032 M4：CLI 相位、稳态步长、尾段
    与 impl 固定开销的直测值。"""
    # §SPEC-027：CLI 相位随同一条收尾样本入校准存储（可选字段）。
    _phase = envelope.get("pre_impl_s")
    # step_s = Σ per-site 执行 / 位点数；impl_overhead_s = wall −
    # 轮数×步长 − 尾段（worker/pool/slot 固定项，静态模型加回）。
    _executed = int(summary.get("executed")
                    or summary.get("mutants") or 0)
    _jobs_eff = max(int(envelope.get("jobs") or 1), 1)
    _pm = float((envelope.get("stage_timings") or {})
                .get("per_mutant") or 0.0)
    _step = (round(_pm / _executed, 3)
             if _pm > 0 and _executed > 0 else None)
    _tail = None
    if last_done is not None:
        # §SPEC-029：history elapsed 自本提交起为 command 基点（含
        # CLI 相位），尾段必须与完成时刻同钟——run 总长（command 基
        # 准）= pre_impl + wall(impl 段)；旧公式 wall − last_done 在
        # 新基点下为负（r9 实证 −2.84s 污染尾段史）。
        _pre = float(envelope.get("pre_impl_s") or 0.0)
        _tail = round(_pre + float(wall) - last_done, 3)
    _overh = None
    if _step is not None:
        _overh = _impl_overhead(envelope, float(wall), _executed,
                                _jobs_eff, _step, _tail)
    return _phase, _step, _tail, _overh


def _impl_overhead(envelope: dict, wall: float, executed: int,
                   jobs_eff: int, step: float,
                   tail: "float | None") -> float:
    """§SPEC-032 M4：一次性固定项（baseline/farm/prewarm/import 等）由
    静态模型经 priors/map 独立加回——overhead 样本先扣除防双计；
    slot_sync/worker_boot 等经常性项留在 overhead。"""
    import math as _math
    from ..stagetiming import ETA_FIXED_STAGE_KEYS
    _st = envelope.get("stage_timings") or {}
    _one_shot = sum(float(_st.get(k) or 0.0) for k in ETA_FIXED_STAGE_KEYS)
    _work = max(1, _math.ceil(executed / jobs_eff)) * step
    return round(max(wall - _work - _one_shot
                     - (float(tail) if tail is not None else 0.0), 0.0), 3)


def _emit_leg_sample(project_root: str, res: str, last_done: "float | None",
                     phase: "float | None", step: "float | None",
                     tail: "float | None",
                     overh: "float | None") -> bool:
    """record_file_leg 单写者落盘（有完成点带 post_run_s；否则仅相位/步长）。
    返回 record_file_leg 的真实落盘结果（§SPEC-034 calibration_recorded）。"""
    from .eta import record_file_leg as _rfl
    if last_done is not None:
        return _rfl(project_root, res, {
            "leg_s": 0.0, "post_run_s": tail,
            "pre_impl_s": phase, "step_s": step,
            "impl_overhead_s": overh,
            "channel": "parallel", "at": round(time.time(), 3)})
    if phase is not None or step is not None:
        return _rfl(project_root, res, {
            "leg_s": 0.0, "pre_impl_s": phase, "step_s": step,
            "impl_overhead_s": overh,
            "channel": "parallel", "at": round(time.time(), 3)})
    return False


def _project_single_file(envelope: dict, files: list[str],
                         project_root: str) -> None:
    """单文件 flat CLI 契约投影：信封键随 unwrap 丢失——运行级测量字段
    （磁盘增量、旋钮披露）语义上就是该文件的 run，投影进唯一文件的
    summary；并执行 E6-5 成本先验收尾写（§SPEC-502，单写者，对齐
    manifest 收尾单点写惯例；0 值保留旧先验合并——串行轮测不到
    prewarm/baseline 阶段，写 0 不得覆盖既有测量，消除逐轮翻转；
    短路/零执行轮无新信息，record 内跳过）。本函数只编排；测量字段、
    ETA 投影与校准回填分别在 ``_project_run_fields`` /
    ``_project_eta_dynamic`` / ``_record_eta_actual_and_tail``。"""
    if not (len(files) == 1 and envelope.get("results")):
        return
    results = envelope["results"]
    _project_run_fields(envelope, results)
    summary = results[0].get("summary") or {}
    cost_priors.record(project_root, envelope.get("stage_timings") or {},
                       envelope.get("jobs") or 0,
                       int(summary.get("executed")
                           or summary.get("mutants") or 0))
    dyn, cands = _project_eta_dynamic(envelope, results, project_root, files)
    _record_eta_actual_and_tail(envelope, results, project_root, files,
                                dyn, cands)


def _gate_zero_ref(files, project_root, tests_glob, dry_run, total,
                   select_mode) -> tuple:
    """E2（§SPEC-501）零引用短路：派生 glob 零命中（非显式 --tests）且
    有可执行位点时，以披露记录替代全量 GUT 退路；门在 prewarm 之前。
    串行与并行共用 testscan 判据与记录形态——判据唯一出处 = 派生 glob。
    返回 (tests_glob, selection_meta, terminal_or_None)。"""
    selection_meta: dict = {}
    if tests_glob is None and not dry_run:
        derived, selection_meta = _auto_scan_tests_glob_meta(
            files[0], project_root, select_mode=select_mode)
        if derived is None:
            terminal = _zero_ref_terminal(files[0], total, selection_meta)
            if terminal is not None:
                return tests_glob, selection_meta, terminal
        else:
            tests_glob = derived
    return tests_glob, selection_meta, None

def _gate_serial_dispatch(files, project_root, *, budget, timeout_s,
                          tests_glob, jobs, total, binary_kind, timing_store,
                          mutation_warning, timeout_factor, mutate_all,
                          worker_channel, select_mode,
                          selection_meta,
                          break_on_baseline_failure: bool = False,
                          baseline_break_trigger: str =
                          DEFAULT_BASELINE_DIRTY_TRIGGER,
                          kill_bail: bool | None = None,
                          requested_jobs: int | None = None) -> dict | None:
    """E6-5（§SPEC-502）：成本感知仲裁（prewarm/baseline 之前）。"""
    cost_serial = (total > jobs
                   and cost_priors.prefers_serial(project_root, total,
                                                  jobs))
    if total == 0 or 0 < total <= jobs or cost_serial:
        # SEE-1796 Code 2A：串行面持 mutation_serial 档租约。
        from ..gutexec import perf
        serial_plan = perf.ask({"entry": "mutation_serial",
                                "units": {"engine": 1},
                                "timeout_s": timeout_s,
                                "project_root": project_root})
        with perf.hold(serial_plan) as serial_hold:
            r = run_mutation(files[0], project_root, budget=budget,
                             timeout_s=timeout_s, dry_run=False,
                             tests_glob=tests_glob,
                             binary_kind=binary_kind,
                             timing_store=timing_store,
                             mutation_warning=mutation_warning,
                             timeout_factor=timeout_factor,
                             mutate_all=mutate_all,
                             worker_channel=worker_channel,
                             select_mode=select_mode,
                             # 与门内扫描同源：避免二次扫描并把 zero_ref 语义
                             # 在改用例路径上丢失（SEE-1589 A-L2 实测）。
                             selection_meta=selection_meta,
                             break_on_baseline_failure=break_on_baseline_failure,
                             baseline_break_trigger=baseline_break_trigger,
                             kill_bail=kill_bail)
            r["summary"].setdefault("jobs", 1)
            r["summary"]["perf"] = serial_hold.disclosure()
            from .testscan import selection_disclosure
            r["summary"].update(selection_disclosure(selection_meta))
            # SEE-1717 §SPEC-012：退串行形态具名披露（位点数≤jobs 或成本
            # 先验触发；用户显式请求 > 1 时才披露——--jobs 1 即请求本身）。
            if requested_jobs is not None and requested_jobs > 1:
                reason = "cost_prior" if cost_serial else "serial_fallback"
                r["summary"]["requested_jobs"] = requested_jobs
                r["summary"]["jobs_limit_reason"] = reason
            return {"tool": "mutation", "ok": r["ok"], "jobs": 1,
                    "results": [r]}
    return None


def _impl_parallel_envelope(files, project_root, budget, timeout_s,
                            tests_glob, jobs, binary_kind,
                            mutation_warning, timeout_factor, mutate_all,
                            reuse_coverage, identity, worker_channel, clock,
                            knob_state, selection_meta, select_mode,
                            prewarm_info, pool_factory, perf_hold=None,
                            break_on_baseline_failure: bool = False,
                            baseline_break_trigger: str =
                            DEFAULT_BASELINE_DIRTY_TRIGGER,
                            kill_bail: bool | None = None,
                            requested_jobs: int | None = None,
                            run_t0: "float | None" = None,
                            command_started_monotonic: "float | None" = None
                            ) -> dict:
    """并行分片执行与信封组装（perf 池租约 + §5.3 原因细化）。"""
    # run 级单调起点与命令入口基点注入每个 chunk ctx（在线 ETA 基准）。
    t_impl_start = time.monotonic()
    chunks, settled, v2ctx = _build_chunks(files, project_root, budget,
                                           timeout_s, tests_glob, jobs,
                                           binary_kind=binary_kind,
                                           mutation_warning=mutation_warning,
                                           timeout_factor=timeout_factor,
                                           mutate_all=mutate_all,
                                           reuse_coverage=reuse_coverage,
                                           identity=identity,
                                           worker_channel=worker_channel,
                                           clock=clock,
                                           knob_state=knob_state,
                                           selection_meta=selection_meta,
                                           select_mode=select_mode,
                                           break_on_baseline_failure=
                                           break_on_baseline_failure,
                                           baseline_break_trigger=
                                           baseline_break_trigger,
                                           kill_bail=kill_bail,
                                           requested_jobs=requested_jobs)
    chunk_results = []
    pool_hold = None
    if chunks:
        for _ch in chunks:
            _ch.setdefault("progress", {})["run_started_monotonic"] = \
                run_t0 if run_t0 is not None else t_impl_start
            if command_started_monotonic is not None:
                _ch["progress"]["command_started_monotonic"] = \
                    command_started_monotonic
            _ch["progress"].update(_tail_ctx(project_root, _ch))

        # SEE-1796 2A：文件池 ask+hold；原始 requested 透传（如实披露）；
        # `--jobs 1` 时消费外部 mutation_serial 租约（不落池档）。
        if perf_hold is not None:
            pool_hold_ctx = nullcontext(perf_hold)
        else:  # SEE-1802 2B：CLI 门活跃租约复用；直调面无登记 → 自己 ask
            pool_hold_ctx = perf.hold(perf.resolve_entry_plan("mutation", {
                "entry": "mutation", "units": {"pool_worker": jobs},
                "requested_jobs": requested_jobs if requested_jobs is not None
                else max(2, (os.cpu_count() or 2) // 2),
                "timeout_s": timeout_s,
                "project_root": project_root}))
        if chunks:
            with pool_hold_ctx as pool_hold:
                with pool_hold.pool(_worker_pool) as pool:
                    chunk_results = pool_hold.dispatch(pool, _chunk_worker,
                                                       chunks)
    _merge_chunk_diagnostics(chunk_results)
    merged = _merge_results(chunks, chunk_results, jobs)
    results_merged = merged.pop("results")
    _inject_diff_results(results_merged, v2ctx)
    results = _order_results(files, results_merged, settled)
    _attach_chunk_selection(results, chunks)
    _project_host_wait(results)
    envelope = {**merged, "ok": all(r["ok"] for r in results),
                "results": results, "prewarm": prewarm_info}
    if len(files) > 1:
        envelope["summary"] = {"attention": _attention_details(results)}
    # SEE-1796 2A：summary.perf 披露 + §5.3 旧键原因细化（零分片零披露）。
    if pool_hold is not None:
        block = pool_hold.disclosure()
        snap = perf.snapshot_cached()
        env_cap = _env_jobs_cap()
        eff = (block.get("plan") or {}).get("effective") or {}
        if eff.get("clamped") and eff.get("reason") in (
                "memory_budget", "load_budget"):
            eff["reason"] = perf.refine_reason("jobs_cap", snap, "mutation",
                                               env_cap)
        for r in envelope.get("results") or []:
            r.setdefault("summary", {}).setdefault("perf", block)
            reason = r["summary"].get("jobs_limit_reason")
            if reason == "jobs_cap":
                r["summary"]["jobs_limit_reason"] = perf.refine_reason(
                    reason, snap, "mutation", env_cap)
        if isinstance(envelope.get("summary"), dict):
            envelope["summary"].setdefault("perf", block)
    return envelope


def _run_mutation_files_impl(
    files: list[str],
    project_root: str,
    budget: int = 50,
    timeout_s: int = 600,
    dry_run: bool = False,
    tests_glob: str | None = None,
    jobs: int | None = None,
    binary_kind: str | None = None,
    timing_store=None,
    mutation_warning: int | None = None,
    timeout_factor: float | None = None,
    mutate_all: bool = False,
    reuse_coverage: bool = True,
    worker_channel: bool | None = None,
    clock: StageClock | None = None,
    precomputed_plan: "dict | None" = None,
    knob_state: dict | None = None,
    select_mode: str = "full",
    break_on_baseline_failure: bool = False,
    baseline_break_trigger: str = DEFAULT_BASELINE_DIRTY_TRIGGER,
    kill_bail: bool | None = None,
    run_t0: "float | None" = None,
    command_started_monotonic: "float | None" = None,
) -> dict:
    """多文件 / 多 mutant 编排：统一 JSON 契约摘要输出。

    阶段纪律与各语义见 _impl_fast_path / _impl_serial_gate /
    _impl_parallel_envelope 分解函数——本函数只做顺序编排。
    """
    files, _kind, identity, clock, knob_state = _impl_prep(
        files, project_root, binary_kind, clock, knob_state)
    # SEE-1796 2A 返修：`--jobs 1` 真跑整段持 mutation_serial 租约。
    with ExitStack() as _stack:
        serial_hold = None
        if jobs == 1 and not dry_run:
            serial_hold = _stack.enter_context(perf.hold(
                perf.resolve_entry_plan("mutation_serial", {
                    "entry": "mutation_serial", "units": {"engine": 1},
                    "timeout_s": timeout_s,
                    "project_root": project_root})))
        def _attach_serial_perf(env):
            if serial_hold is not None:
                for r in env.get("results") or []:
                    r.setdefault("summary", {}).setdefault(
                        "perf", serial_hold.disclosure())

        fast = _impl_fast_path(files, project_root, budget, timeout_s,
                               dry_run, tests_glob, binary_kind, timing_store,
                               mutation_warning, timeout_factor,
                               reuse_coverage, identity, worker_channel,
                               select_mode, jobs,
                               break_on_baseline_failure,
                               baseline_break_trigger, kill_bail, mutate_all,
                               precomputed_plan=precomputed_plan)
        if fast is not None:
            _attach_serial_perf(fast)
            return fast
        # SEE-1717 §SPEC-012：raw 请求值在钳制前留档——并发披露区分用户请求
        # 与生效值（jobs_cap 钳制不再静默）。
        requested_jobs_raw = jobs
        jobs = default_jobs(jobs)
        ret, tests_glob, selection_meta = _impl_serial_gate(
            files, project_root, budget=budget, timeout_s=timeout_s,
            tests_glob=tests_glob, jobs=jobs, dry_run=dry_run,
            binary_kind=binary_kind, timing_store=timing_store,
            mutation_warning=mutation_warning, timeout_factor=timeout_factor,
            mutate_all=mutate_all, worker_channel=worker_channel,
            select_mode=select_mode, clock=clock,
            break_on_baseline_failure=break_on_baseline_failure,
            baseline_break_trigger=baseline_break_trigger,
            kill_bail=kill_bail, requested_jobs=requested_jobs_raw)
        if ret is not None:
            _attach_serial_perf(ret)
            return ret
        with clock.stage("prewarm"):
            prewarm_info = prewarm_import(project_root)
        return _impl_parallel_envelope(
            files, project_root, budget, timeout_s, tests_glob, jobs,
            binary_kind, mutation_warning, timeout_factor, mutate_all,
            reuse_coverage, identity, worker_channel, clock, knob_state,
            selection_meta, select_mode, prewarm_info,
            pool_factory=lambda max_workers: _worker_pool(max_workers=max_workers),
            perf_hold=serial_hold,
            break_on_baseline_failure=break_on_baseline_failure,
            baseline_break_trigger=baseline_break_trigger,
            kill_bail=kill_bail, requested_jobs=requested_jobs_raw,
            run_t0=run_t0,
            command_started_monotonic=command_started_monotonic)


def _inject_diff_results(results: list[dict], v2ctx: dict) -> None:
    """P1 差分收尾（父层单点）：reused 记录注入 + 披露字段 + manifest 落盘。

    只处理走 retry_ids 分片的文件（v2ctx 键集）；串行 fallback / executed 空
    的文件由 run_mutation 自建完整报告（已含 reused），不得重复注入。
    """
    if not v2ctx:
        return
    from ..timing import project_relative

    for r in results:
        ctx = v2ctx.get(r.get("summary", {}).get("file"))
        if ctx is None:
            continue
        _inject_one(r, ctx)
        # SEE-1756 B1：等价披露（父层单点注入 per-file summary）——系统条目
        # 命中时出现；项目条目生效/未生效与逐位点判定为加法键。
        eq_disc = ctx.get("equivalent_pruned")
        if eq_disc and eq_disc.get("items"):
            r.setdefault("summary", {})["equivalent_pruned"] = eq_disc
        if ctx.get("equivalent_registered"):
            r["summary"]["equivalent_registered"] = \
                ctx["equivalent_registered"]
        if ctx.get("equivalent_ineffective"):
            r["summary"]["equivalent_ineffective"] = \
                ctx["equivalent_ineffective"]
        if ctx.get("site_decisions"):
            r["summary"]["site_decisions"] = ctx["site_decisions"]
        # SEE-1754 §SPEC-007：load_time 位点具名随 summary 单列（零位点零键）
        if ctx.get("load_time"):
            from .planner import load_time_disclosure as _ltd
            disc = _ltd(ctx["load_time"])
            if disc:
                r["summary"]["load_time"] = disc
        if ctx.get("registration_stubs"):
            r["summary"]["registration_stubs"] = ctx["registration_stubs"]
        # manifest 索引层单点写（收尾方唯一写者——并发竞态规避）
        ctx["store2"].write_manifest(
            ctx["header_hash"], ctx["scope_hashes"],
            ResumeStoreV2._sha1_text(ctx["src"]),
            project_relative(ctx["store2"].project_root,
                             r["summary"]["file"]))
