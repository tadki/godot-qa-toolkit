"""SEE-1321 mutation 编排：文件级并发 + 同文件 per-mutant 并发（SPEC-003/004/008）。

--jobs N（默认/上限 max(2, cpu//2)）：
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
from pathlib import Path

from ..source_io import anchor_targets_to_project_root
from . import cost_priors, shadow
from .ops import _collect_mutations
from .reporting import (SURVIVOR_DETAIL_KEYS, SURVIVORS_CAP, _mutant_record,
                        _valid_mutants, reused_nontermination_killed_ids)
from .coverlink import (COVERAGE_PREFILTER_MISS_STATES,
                        COVERAGE_PREFILTER_SOURCES,
                        MAP_PATH_UNRESOLVED, apply_coverage_prefilter,
                        coverage_prefilter_summary, selection_map_path)
from .identity import certificate_valid, identity_pack
from .baseline import (_BASELINE_FAILURE_REASONS, _baseline_key,
                       _run_baseline_snapshot)
from .progress import new_run_id
from .resume2 import ResumeStoreV2
from .diffengine import budget_on_retry, plan_diff, untouched_ranges
from .scopemanifest import build_manifest
from .stagetiming import (StageClock, merge_execution_stages, qa_disk_bytes,
                          reconcile,
                          self_rss_peak_mb)
from .runner import (_auto_scan_tests_glob_meta, _resolve_auto_glob,
                     _res_path_of, DEFAULT_BASELINE_DIRTY_TRIGGER,
                     run_mutation)

# SEE-1594 BTIDY：规划/合并簇物理迁移至 planning/merging 模块（零行为拆分）；
# 再导出保持既有 executor.* 引用面与 monkeypatch seam（替身钉死契约）。
from .planning import (  # noqa: F401
    _apply_coverage_prefilter,
    _attach_chunk_selection,
    _auto_scan_tests_glob,
    _ensure_shared_baseline,
    _fn_group_chunks,
    _fid_of_line,
    _line_group_chunks,
    _plan_file_chunks,
    _precompute_baselines,
    _prepare_baseline_root,
    _provision_farm_slot,
    _slice_retry_ids,
    _warn_serial_fallback,
    _warn_site_scale,
)
from .merging import (  # noqa: F401
    _accumulate_chunk,
    _attention_details,
    _chunk_worker,
    _file_summary,
    _merge_results,
    _order_results,
    _see1550_disclosures,
    _truncation_disclosure,
)

# 进程池工厂（可注入替身做单测）
_worker_pool = ProcessPoolExecutor

# §SPEC-203 测量专用 gated 旋钮：缺省 = master 现行为（等价钉子钉死），
# set 时生效并在 stdout 披露（knobs_disclosure）。
ENV_JOBS_CAP = "GQT_MUTATION_JOBS_CAP"
ENV_BASELINE_IN_FARM = "GQT_MUTATION_BASELINE_IN_FARM"

def _serial_fast_path(f, project_root, budget, timeout_s, dry_run,
                      tests_glob, binary_kind, timing_store,
                      mutation_warning, timeout_factor, reuse_coverage,
                      identity, worker_channel=None,
                      select_mode: str = "full",
                      break_on_baseline_failure: bool = False,
                      baseline_break_trigger: str =
                      DEFAULT_BASELINE_DIRTY_TRIGGER,
                      kill_bail: bool | None = None,
                      mutate_all: bool = False,
                      jobs: int | None = None) -> dict:
    """--jobs 1 单文件串行快路径（SEE-1413；形态与串行路径一致 jobs=1）。
    SEE-1610 D3：补传 mutate_all（此前静默丢弃 → 差分复用照旧）。"""
    r = run_mutation(f, project_root, budget=budget, timeout_s=timeout_s,
                     dry_run=dry_run, tests_glob=tests_glob,
                     binary_kind=binary_kind, timing_store=timing_store,
                     mutation_warning=mutation_warning,
                     timeout_factor=timeout_factor,
                     reuse_coverage=reuse_coverage, identity=identity,
                     worker_channel=worker_channel, select_mode=select_mode,
                     break_on_baseline_failure=break_on_baseline_failure,
                     baseline_break_trigger=baseline_break_trigger,
                     kill_bail=kill_bail, mutate_all=mutate_all, jobs=jobs)
    r["summary"].setdefault("jobs", 1)
    return {"tool": "mutation", "ok": r["ok"], "jobs": 1, "results": [r]}

def _dry_run_list(files, project_root, budget, timeout_s, tests_glob,
                  binary_kind, mutation_warning, timeout_factor,
                  reuse_coverage, identity, worker_channel=None,
                  select_mode: str = "full",
                  jobs: int | None = None) -> dict:
    """多文件 dry-run 清点（零 GUT/零预热/零 baseline）。"""
    results = [
        run_mutation(f, project_root, budget=budget, timeout_s=timeout_s,
                     dry_run=True, tests_glob=tests_glob,
                     binary_kind=binary_kind,
                     mutation_warning=mutation_warning,
                     timeout_factor=timeout_factor,
                     reuse_coverage=reuse_coverage, identity=identity,
                     worker_channel=worker_channel, select_mode=select_mode,
                     jobs=jobs)
        for f in files
    ]
    for result in results:
        result["summary"].setdefault("jobs", 1)
    return {"tool": "mutation", "ok": all(r["ok"] for r in results),
            "jobs": 1, "results": results}

def _detect_binary_kind() -> str:
    from ..gutexec.engine import detect_binary_kind
    return detect_binary_kind()

def jobs_cap() -> int:
    """jobs 并发上限（§SPEC-203：GQT_MUTATION_JOBS_CAP 覆写，钳制保留）。

    缺省 = max(2, cpu//2)（master 公式逐位不变）；env 覆写值同样钳下限 2
    （cap>=2 不变式）；无效值 stderr 告警后回退默认（不静默）。"""
    raw = os.environ.get(ENV_JOBS_CAP, "")
    if raw.strip() == "":
        return max(2, (os.cpu_count() or 2) // 2)
    try:
        return max(2, int(raw))
    except ValueError:
        print(f"mutation: invalid {ENV_JOBS_CAP}={raw!r} — falling back to "
              f"the default cap", file=sys.stderr)
        return max(2, (os.cpu_count() or 2) // 2)

def default_jobs(jobs: int | None) -> int:
    """jobs 钳制：缺省给上限；显式值取 min(jobs, 上限) 且不低于 2。"""
    cap = jobs_cap()
    if jobs is None:
        return cap
    return max(2, min(jobs, cap))

def effective_jobs(jobs: int | None) -> int:
    """真跑编排的 effective jobs（§SPEC-PLANFIELD-A dry-run derived 披露
    同源）：显式 1 → 1（单文件/串行 gate 快路径语义），否则 default_jobs
    钳制。与 _run_mutation_files_impl 编排分支逐位同判。"""
    return 1 if jobs == 1 else default_jobs(jobs)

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

def _group_by_file(files: list[str]) -> list[str]:
    if len(set(files)) != len(files):
        raise ValueError(
            "duplicate mutation target files are forbidden — repeated CLI "
            f"paths of one file would race deduplication: {files}")
    return list(dict.fromkeys(files))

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

def _guard_baseline(root: str, project_root: str) -> tuple[bool, str]:
    """SEE-1571 §SPEC-507 §4：baseline 执行根双绑定（缺证 = 守卫不激活
    并披露；失配时调用方必须保持 baseline 计数 0 并走 MUST_REBUILD）。"""
    from ..gutexec import _prewarm as prewarm_proof
    ok, reason = prewarm_proof.guard_baseline_root(root, project_root)
    if ok and reason.startswith("guard inactive"):
        print(f"mutation: baseline double-binding inactive ({reason})",
              file=sys.stderr)
    return ok, reason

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
    from .runner import _LAST_GUT_DIAGNOSTICS as _ld
    _ld.clear()  # §SPEC-010：当次 run 的诊断累积面从零开始（跨 run 零泄漏）
    # §SPEC-023：卡住登记表（冷热共用、落盘带锁、跨次运行保留）绑定本轮
    # 项目根与运行号——并行分片在子进程里写同一张表。
    import uuid as _uuid_hang
    from . import hang_registry as _hang_registry
    _hang_run_id = _uuid_hang.uuid4().hex
    _hang_registry.configure(project_root, _hang_run_id)
    # §SPEC-019（K-1）/§SPEC-024：进程内窗口每次 run 从零；样本表落盘、
    # 跨进程与跨次运行共享——reset 之后装载本次项目根的落盘表。
    from .host_wait import configure as _configure_hw
    from .host_wait import reset_history as _reset_hw
    _reset_hw()
    # §SPEC-024：样本表落盘、跨进程与跨次运行共享——reset 之后装载本次
    # 项目根的落盘表。
    _configure_hw(project_root)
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
        failures = []
        for p in plan_errors:
            evidence_json = json.dumps(p["evidence"], ensure_ascii=False)
            failures.append({"reason": f"{p['code']}: {evidence_json}"})
        return {"tool": "mutation", "ok": False,
                "summary": {"error": "plan_blocked", "plan": plan},
                "results": [{"file": f, "ok": False,
                             "summary": {"error": "plan_blocked",
                                         "plan": plan}}
                            for f in files],
                "failures": failures}
    if dry_run:
        return _run_mutation_files_impl(
            files, project_root, budget=budget, timeout_s=timeout_s,
            dry_run=dry_run, tests_glob=tests_glob, jobs=jobs,
            binary_kind=binary_kind, timing_store=timing_store,
            mutation_warning=mutation_warning,
            timeout_factor=timeout_factor, mutate_all=mutate_all,
            reuse_coverage=reuse_coverage, worker_channel=worker_channel,
            select_mode=select_mode,
            break_on_baseline_failure=break_on_baseline_failure,
            baseline_break_trigger=baseline_break_trigger,
            kill_bail=kill_bail)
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
    return _finalize_run_envelope(envelope, files, project_root, clock,
                                  knob_state, t0, disk_before)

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
    # §SPEC-010（工作项 G）：当次 run 的引擎诊断（冷腿/冷直驱/常驻腿累积，
    # 跨腿同文本去重）投影进单文件 summary；判定不消费，无诊断零键增量。
    from .runner import _LAST_GUT_DIAGNOSTICS
    if _LAST_GUT_DIAGNOSTICS:
        results[0]["summary"]["gut_diagnostics"] = list(_LAST_GUT_DIAGNOSTICS)
    # §SPEC-023(c)：本轮卡住登记表进报告（落盘表、跨进程同一张）。
    from . import hang_registry as _hang_registry
    _hrows = _hang_registry.rows_this_run()
    if _hrows:
        results[0]["summary"]["hang_events"] = _hrows
    # §SPEC-019（K-1）：等待上限来源与样本数在报告里看得到。
    from .host_wait import last_resolution as _last_hw
    _hw = _last_hw()
    if _hw:
        results[0]["summary"]["host_wait"] = dict(_hw)


def _project_eta_dynamic(envelope: dict, results: list, project_root: str,
                         files: list[str]) -> "tuple[dict | None, list]":
    """各 shard 的在线动态 ETA 合并投影（§SPEC-020/021）；返回
    (合并结果, 候选)——候选须在合并覆盖 results[0] 之前取（§SPEC-026
    提交 B），尾段回填还要复用候选里的 history。"""
    # §SPEC-026 提交 B：候选须在合并覆盖 results[0] 之前取——合并后的
    # eta_dynamic 只剩 checkpoints/final（无 history），覆盖后再读会把
    # 尾段回填的 last_done 静默清空（r6 实证 post_run_s 从未落盘）。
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
    """eta_actual 以信封墙钟重建（整 run command_wall，单分片墙钟只覆盖
    本分片）+ 尾段/步长/overhead 单点回填校准样本（§SPEC-026 提交 B、
    §SPEC-029 修正页 B/M4）。"""
    wall = (envelope.get("stage_reconciliation") or {}).get("wall_s")
    if not wall:
        return
    ea = results[0]["summary"].get("eta_actual") or {}
    ea["scope"] = "command_wall"
    ea["wall_s"] = round(float(wall), 3)
    if dyn is not None:
        ea["dynamic"] = dyn
    results[0]["summary"]["eta_actual"] = ea
    # SEE-1754 §SPEC-026 提交 B：尾段单点回填——post_run_s = wall_s −
    # 各分片末次完成时刻最大值（同通道），供下次 dry-run 的尾段先验。
    last_done = None
    for c in _cands:
        for e in c.get("history") or []:
            le = float(e.get("elapsed_s") or 0.0)
            if last_done is None or le > last_done:
                last_done = le
    from .eta import record_file_leg as _rfl
    from ..timing import project_relative as _pr
    _res = "res://" + _pr(project_root, files[0])
    # §SPEC-027：CLI 相位随同一条收尾样本入校准存储（可选字段）。
    _phase = envelope.get("pre_impl_s")
    # §SPEC-029 修正页 B：稳态步长与 impl 固定开销直测入样本——
    # step_s = Σ per-site 执行 / 位点数；impl_overhead_s = wall −
    # 轮数×步长 − 尾段（worker/pool/slot 固定项，静态模型加回）。
    summary = results[0].get("summary") or {}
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
        import math as _math
        # §SPEC-032 M4：一次性固定项（baseline/farm/prewarm/import
        # 等）由静态模型经 priors/map 独立加回——overhead 样本先扣除
        # 防双计；slot_sync/worker_boot 等经常性项留在 overhead。
        _st = envelope.get("stage_timings") or {}
        _one_shot = sum(float(_st.get(k) or 0.0) for k in
                        ("baseline", "farm_provision", "prewarm",
                         "import_prepare", "gherkin_arm",
                         "gut_full_arm"))
        _work = max(1, _math.ceil(_executed / _jobs_eff)) * _step
        _overh = round(max(float(wall) - _work - _one_shot
                           - (float(_tail) if _tail is not None
                              else 0.0), 0.0), 3)
    if last_done is not None:
        _rfl(project_root, _res, {
            "leg_s": 0.0, "post_run_s": _tail,
            "pre_impl_s": _phase, "step_s": _step,
            "impl_overhead_s": _overh,
            "channel": "parallel", "at": round(time.time(), 3)})
    elif _phase is not None or _step is not None:
        _rfl(project_root, _res, {
            "leg_s": 0.0, "pre_impl_s": _phase, "step_s": _step,
            "impl_overhead_s": _overh,
            "channel": "parallel", "at": round(time.time(), 3)})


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
    dyn, cands = _project_eta_dynamic(envelope, results, project_root,
                                      files)
    _record_eta_actual_and_tail(envelope, results, project_root, files,
                                dyn, cands)


def _pick_latest_checkpoints(candidates: list) -> dict:
    """checkpoints 按 key 取 sample_count 最大者。"""
    checkpoints: dict = {}
    for c in candidates:
        for key, snap in (c.get("checkpoints") or {}).items():
            cur = checkpoints.get(key)
            if cur is None or (snap.get("sample_count") or 0) > \
                    (cur.get("sample_count") or 0):
                checkpoints[key] = snap
    return checkpoints


def _pick_latest_final(candidates: list) -> "dict | None":
    """final 取 updated_at 最新。"""
    final = None
    for c in candidates:
        cand_final = c.get("final") or {}
        if final is None or (cand_final.get("updated_at") or 0) > \
                (final.get("updated_at") or 0):
            final = cand_final
    return final


def _merge_eta_dynamic(candidates: list, project_root: str,
                       target_res: str) -> "dict | None":
    """各 shard 的 eta_dynamic 合并：checkpoints 按 key 取 sample_count
    最大者，final 取 updated_at 最新；全空 → None。
    SEE-1754 §SPEC-023：run 级首跨 checkpoint（n12/p50/p75）从各分片
    逐完成点历史重建——按分片内单调 elapsed 归并事件流，累计已完成
    （分片位面互斥、求和），首次跨线时以「跨线时刻已耗 + Σ各分片当时
    剩余」取精确快照（不受外部 1s 采样粒度影响）。"""
    picked = [c for c in candidates if isinstance(c, dict)]
    if not picked:
        return None
    checkpoints = _pick_latest_checkpoints(picked)
    final = _pick_latest_final(picked)
    # §SPEC-032 M5：候选 checkpoints 已是上游 run 级重建（merging
    # 单文件汇总路径）→ 不再同批候选重复全量重建。
    from .eta_online import strip_run_level_markers, \
        checkpoints_already_run_level
    if not any(checkpoints_already_run_level(c.get("checkpoints"))
               for c in picked):
        run_checkpoints = _run_level_checkpoints(picked, project_root,
                                                 target_res)
        if run_checkpoints:
            checkpoints = run_checkpoints
    return {"checkpoints": strip_run_level_markers(checkpoints),
            "final": final}


def _run_level_checkpoints(candidates: list, project_root: str,
                           target_res: str) -> "dict[str, dict]":
    """§SPEC-026：run 级首跨 checkpoint 统一重建（M 方案）。尾段先验
    （同通道近 ≤8 样本中位数 → 缺省 0.40s）在此并入；稳态队列感知，
    非稳态取队列感知与全局曲线最小二乘的较大者。"""
    from .eta import tail_prior
    from .eta_online import run_level_checkpoints_from_histories, \
        strip_run_level_markers, checkpoints_already_run_level
    tail_s, tail_lo, tail_hi, tail_source = tail_prior(
        project_root, target_res, "parallel")
    return run_level_checkpoints_from_histories(
        candidates, tail_s=tail_s, tail_lo=tail_lo, tail_hi=tail_hi,
        tail_source=tail_source)


def _tail_ctx(project_root: str, chunk: dict) -> dict:
    """§SPEC-026 提交 M（修正页 B）：尾段先验经分片 progress ctx 下发
    （数值 + 来源），worker 写进自己 eta reasons，读侧不额外读校准史。
    尾段按本分片文件的同通道历史取（近 ≤8 中位数 → 缺省 0.40s）。"""
    from ..timing import project_relative as _pr
    from .eta import tail_prior
    f = chunk.get("file")
    if not f:
        return {}
    try:
        tail_s, tail_lo, tail_hi, tail_source = tail_prior(
            project_root, "res://" + _pr(project_root, f), "parallel")
    except (OSError, ValueError):
        return {}
    return {"tail_s": tail_s, "tail_lo": tail_lo, "tail_hi": tail_hi,
            "tail_source": tail_source}


def _zero_ref_terminal(file: str, total: int,
                       selection_meta: dict) -> dict | None:
    """SEE-1581：仅当新鲜映射明确判零测试（zero_ref）才短路。

    None 不再是零引用判据——无新鲜映射时 resolve_selection fail-loud；
    仅 `--select full` 显式审计面才以 None 继续。"""
    if total <= 0 or not selection_meta.get("zero_ref"):
        return None
    from .testscan import disclose_zero_ref, selection_disclosure, \
        zero_ref_short_circuit_result
    disclose_zero_ref(file)
    result = zero_ref_short_circuit_result(file)
    # 双披露与常规轮同源：`summary.zero_ref_short_circuit` 之外，
    # `test_selection.zero_ref` 及来源继续在场（L2 键名一致性）。
    result["summary"].update(selection_disclosure(selection_meta))
    result["summary"]["selection_mode"] = selection_meta.get(
        "selection_mode") or "line"
    return {"tool": "mutation", "ok": True, "jobs": 1, "results": [result]}

def _gate_collect_total(files: list[str], budget: int) -> int:
    """门内位点收集：目标缺失与串行路径同款 FileNotFoundError；收集异常
    交给 _build_chunks 定终态（返回 -1，error 契约）。"""
    if not Path(files[0]).is_file():
        raise FileNotFoundError(f"mutation target not found: {files[0]}")
    try:
        src = open(files[0], encoding="utf-8").read()
        return min(len(_collect_mutations(src, files[0])), budget)
    except Exception:
        return -1

def _gate_zero_ref(files, project_root, tests_glob, dry_run, total,
                   select_mode) -> tuple:
    """E2（§SPEC-501）零引用短路：派生 glob 零命中（非显式 --tests）且
    有可执行位点时，以披露记录替代全量 GUT 退路；门在 prewarm 之前。
    串行与并行共用 testscan 判据与记录形态——判据唯一出处 = 派生 glob。
    返回 (tests_glob, selection_meta, terminal_or_None)。"""
    selection_meta: dict = {}
    if tests_glob is None and not dry_run:
        derived, selection_meta = _auto_scan_tests_glob_meta(
            files[0], project_root, select_mode=select_mode,
            allow_renew=False)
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
    """E6-5（§SPEC-502）：成本感知仲裁，仍锚定在 prewarm/baseline 之前
    （退串行判定前置纪律不回退）。total > jobs 才需仲裁；无先验/先验
    不可用 = 并行缺省（KOL 量级不误降级）。"""
    cost_serial = (total > jobs
                   and cost_priors.prefers_serial(project_root, total,
                                                  jobs))
    if total == 0 or 0 < total <= jobs or cost_serial:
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

def _single_file_serial_gate(files: list[str], project_root: str, *,
                             budget: int, timeout_s: int,
                             tests_glob: str | None, jobs: int,
                             dry_run: bool,
                             binary_kind: str | None, timing_store,
                             mutation_warning: int | None,
                             timeout_factor: float | None,
                             mutate_all: bool,
                             worker_channel: bool | None,
                             select_mode: str = "full",
                             break_on_baseline_failure: bool = False,
                             baseline_break_trigger: str =
                             DEFAULT_BASELINE_DIRTY_TRIGGER,
                             kill_bail: bool | None = None,
                             requested_jobs: int | None = None) -> tuple[
        dict | None, str | None, dict]:
    """单文件门（判定先于任何 GUT 调用的前置纪律在调用方保持）。

    流程：目标缺失检查 → 位点收集 → E2 零引用短路（§SPEC-501）→
    E6-5 成本仲裁（§SPEC-502）→ 小规模/零位点串行分派。
    返回 (result, tests_glob, selection_meta)：result 非 None 即终态（短路
    或串行分派），None = 并行路径继续；tests_glob 与 §SPEC-613 选测 meta
    原样回传（派生 glob 回填后由并行路径 _build_chunks 同源消费）。
    """
    total = _gate_collect_total(files, budget)
    tests_glob, selection_meta, terminal = _gate_zero_ref(
        files, project_root, tests_glob, dry_run, total, select_mode)
    if terminal is not None:
        return terminal, tests_glob, {}
    # SEE-1587：行级（默认）/fn 分组需要 per-group glob，必须走编排分片
    # 路径（不做单文件串行快路径）；显式 --tests / full 审计模式维持原语义。
    if str(select_mode or "line").lower() in ("line", "fn") \
            and tests_glob is not None and not dry_run:
        return None, tests_glob, selection_meta
    ret = _gate_serial_dispatch(
        files, project_root, budget=budget, timeout_s=timeout_s,
        tests_glob=tests_glob, jobs=jobs, total=total,
        binary_kind=binary_kind, timing_store=timing_store,
        mutation_warning=mutation_warning, timeout_factor=timeout_factor,
        mutate_all=mutate_all, worker_channel=worker_channel,
        select_mode=select_mode, selection_meta=selection_meta,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail, requested_jobs=requested_jobs)
    if ret is not None:
        return ret, tests_glob, selection_meta
    return None, tests_glob, selection_meta

def _impl_fast_path(files, project_root, budget, timeout_s, dry_run,
                    tests_glob, binary_kind, timing_store, mutation_warning,
                    timeout_factor, reuse_coverage, identity,
                    worker_channel, select_mode, jobs,
                    break_on_baseline_failure: bool = False,
                    baseline_break_trigger: str =
                    DEFAULT_BASELINE_DIRTY_TRIGGER,
                    kill_bail: bool | None = None,
                    mutate_all: bool = False) -> dict | None:
    """显式串行（--jobs 1）与 dry_run 快路径（判定先于 prewarm/baseline）。"""
    if len(files) == 1 and jobs == 1:
        return _serial_fast_path(files[0], project_root, budget, timeout_s,
                                 dry_run, tests_glob, binary_kind,
                                 timing_store, mutation_warning,
                                 timeout_factor, reuse_coverage, identity,
                                 worker_channel=worker_channel,
                                 select_mode=select_mode,
                                 break_on_baseline_failure=
                                 break_on_baseline_failure,
                                 baseline_break_trigger=
                                 baseline_break_trigger,
                                 kill_bail=kill_bail,
                                 mutate_all=mutate_all,
                                 jobs=jobs)
    if dry_run:
        return _dry_run_list(files, project_root, budget, timeout_s,
                             tests_glob, binary_kind, mutation_warning,
                             timeout_factor, reuse_coverage, identity,
                             worker_channel=worker_channel,
                             select_mode=select_mode, jobs=jobs)
    return None

def _impl_serial_gate(files, project_root, *, budget, timeout_s, tests_glob,
                      jobs, dry_run, binary_kind, timing_store,
                      mutation_warning, timeout_factor, mutate_all,
                      worker_channel, select_mode, clock,
                      break_on_baseline_failure: bool = False,
                      baseline_break_trigger: str =
                      DEFAULT_BASELINE_DIRTY_TRIGGER,
                      kill_bail: bool | None = None,
                      requested_jobs: int | None = None) -> tuple:
    """SEE-1413 退串行判定：必须在任何 GUT 调用（prewarm / 共享 baseline
    预跑）之前——变异点太少时走并发路径反而比纯串行慢。判定对缺省与
    显式 jobs 一体生效（§SPEC-002：总数 ≤ jobs 即退）；--jobs 1 在快路径
    已拦截。返回 (ret, tests_glob, selection_meta)。"""
    selection_meta: dict = {}
    if len(files) == 1:
        with clock.stage("planning"):
            ret, tests_glob, selection_meta = _single_file_serial_gate(
                files, project_root, budget=budget, timeout_s=timeout_s,
                tests_glob=tests_glob, jobs=jobs, dry_run=dry_run,
                binary_kind=binary_kind,
                timing_store=timing_store, mutation_warning=mutation_warning,
                timeout_factor=timeout_factor, mutate_all=mutate_all,
                worker_channel=worker_channel, select_mode=select_mode,
                break_on_baseline_failure=break_on_baseline_failure,
                baseline_break_trigger=baseline_break_trigger,
                kill_bail=kill_bail, requested_jobs=requested_jobs)
        if ret is not None:
            return ret, tests_glob, selection_meta
    return None, tests_glob, selection_meta

def _project_host_wait(results: list) -> None:
    """§SPEC-019（K-1/K-R4/K-R20）：等待上限来源/样本数投影到**每个**
    文件 summary（与串行同面；来源对同一 run 是全局一份，逐文件携带
    同一读数）。"""
    from .host_wait import last_resolution as _last_hw

    _hw = _last_hw()
    if _hw:
        for r in results:
            r.setdefault("summary", {})["host_wait"] = dict(_hw)


def _merge_chunk_diagnostics(chunk_results: list) -> None:
    """父层合并落点：子进程分片带回的诊断并入当次累积面（跨片同文本
    去重）并剥离传输键；等待上限解析结果（§SPEC-019 K-R4）一并采纳，
    使并行形态的 summary.host_wait 与串行同面。"""
    from .runner import _LAST_GUT_DIAGNOSTICS
    from .host_wait import adopt_resolution
    hw_resolution = None
    for _cr in chunk_results:
        for _d in _cr.pop("_gut_diag_transfer", None) or []:
            if _d not in _LAST_GUT_DIAGNOSTICS:
                _LAST_GUT_DIAGNOSTICS.append(_d)
        if hw_resolution is None:
            hw_resolution = _cr.pop("_hw_transfer", None)
    adopt_resolution(hw_resolution)


def _impl_parallel_envelope(files, project_root, budget, timeout_s,
                            tests_glob, jobs, binary_kind,
                            mutation_warning, timeout_factor, mutate_all,
                            reuse_coverage, identity, worker_channel, clock,
                            knob_state, selection_meta, select_mode,
                            prewarm_info, pool_factory,
                            break_on_baseline_failure: bool = False,
                            baseline_break_trigger: str =
                            DEFAULT_BASELINE_DIRTY_TRIGGER,
                            kill_bail: bool | None = None,
                            requested_jobs: int | None = None,
                            run_t0: "float | None" = None,
                            command_started_monotonic: "float | None" = None
                            ) -> dict:
    """并行分片执行与多文件信封组装（P1 差分父层单点注入 + settled 留痕
    + SEE-1416 attention 投影）。"""
    # SEE-1754 §SPEC-024：父层 run 级单调起点——注入每个 chunk ctx，
    # worker 的在线 ETA 以 run 起点为 elapsed 基准（与 eta_actual.wall_s
    # 同基，消除父层 prepare 偏移的系统性过估）。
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
    if chunks:
        for _ch in chunks:
            # SEE-1754 §SPEC-026 提交 B：下发 wall_s 同源的 run 级起点
            # （原为 t_impl_start，少记父层 prepare 偏移 H 0.545–2.10s）。
            _ch.setdefault("progress", {})["run_started_monotonic"] = \
                run_t0 if run_t0 is not None else t_impl_start
            # §SPEC-029：动态 ETA 起点提前到命令入口（含已发生的 CLI
            # 相位），与初始估算统一 command_wall 参照。
            if command_started_monotonic is not None:
                _ch["progress"]["command_started_monotonic"] = \
                    command_started_monotonic
            # 提交 M（修正页 B）：尾段数值与来源由父层经分片 ctx 下发，
            # 分片写进自己 reasons，读侧不额外读校准史。
            _ch["progress"].update(_tail_ctx(project_root, _ch))

        # pool_factory = 模块变量 `_worker_pool` seam（可被替身注入）
        with pool_factory(max_workers=jobs) as pool:
            chunk_results = list(pool.map(_chunk_worker, chunks))
    # §SPEC-010（工作项 G-R2）：子进程分片的诊断随结果回传，父层合并去重
    # 并剥离传输键（不进输出契约）；父进程自有腿已直接进累积面。
    _merge_chunk_diagnostics(chunk_results)
    merged = _merge_results(chunks, chunk_results, jobs)
    results_merged = merged.pop("results")
    # P1 差分（SEE-1420）：父层单点注入 reused 记录与差分披露，并写
    # manifest 索引层（worker 不写——并发竞态规避，D5 高风险通道裁决）。
    _inject_diff_results(results_merged, v2ctx)
    # settled（异常/零变异文件）按输入顺序并入 results——任何输入文件都留痕
    results = _order_results(files, results_merged, settled)
    _attach_chunk_selection(results, chunks)
    # §SPEC-019（K-1/K-R4/K-R20）：并行形态的等待上限来源/样本数落到
    # **每个文件**的 summary（与串行同面）——采纳子进程回传的解析结果
    # 后统一投影；来源对同一 run 是全局一份，逐文件携带同一读数。
    _project_host_wait(results)
    envelope = {**merged, "ok": all(r["ok"] for r in results),
                "results": results, "prewarm": prewarm_info}
    # SEE-1416 §SPEC-1416-3：多文件信封顶层 summary.attention——跨文件
    # 非 killed 明细合并投影（≤5 条，B 记录形态）；单文件 flat 契径不加
    # attention（保持既有形态，兼容判据 §SPEC-1416-3）。
    if len(files) > 1:
        envelope["summary"] = {"attention": _attention_details(results)}
    return envelope

def _impl_prep(files, project_root, binary_kind, clock, knob_state) -> tuple:
    """入口归一：§SPEC-610 相对目标锚定 + 身份包 + 时钟/旋钮态（调用方
    传入优先，缺省兜底）。"""
    files = anchor_targets_to_project_root(_group_by_file(files),
                                           project_root)
    kind = binary_kind or _detect_binary_kind()
    # SEE-1623 H2：编排层占位身份不声称权威 scheme——缺省 cold 值在
    # dry-run 直通权威比对门（worker 默认启用下假性 route_drift，只读
    # 预览被拦）。None = 未解析；planning/core 首次解析即权威。
    identity = identity_pack(project_root, kind, exec_scheme=None)
    clock = clock or StageClock()
    knob_state = knob_state if knob_state is not None else {}
    return files, kind, identity, clock, knob_state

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
    fast = _impl_fast_path(files, project_root, budget, timeout_s, dry_run,
                           tests_glob, binary_kind, timing_store,
                           mutation_warning, timeout_factor, reuse_coverage,
                           identity, worker_channel, select_mode, jobs,
                           break_on_baseline_failure, baseline_break_trigger,
                           kill_bail, mutate_all)
    if fast is not None:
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
        return ret
    with clock.stage("prewarm"):
        prewarm_info = prewarm_import(project_root)
    return _impl_parallel_envelope(
        files, project_root, budget, timeout_s, tests_glob, jobs,
        binary_kind, mutation_warning, timeout_factor, mutate_all,
        reuse_coverage, identity, worker_channel, clock, knob_state,
        selection_meta, select_mode, prewarm_info,
        pool_factory=lambda max_workers: _worker_pool(max_workers=max_workers),
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail, requested_jobs=requested_jobs_raw,
        run_t0=run_t0,
        command_started_monotonic=command_started_monotonic)


def _settled_error(file: str, err) -> dict:
    """收集异常（如不可解析 GDScript）的定终态 error 契约——
    与 runner._setup_error_result 同构（单文件路径的既定形态）。"""
    return {
        "tool": "mutation",
        "ok": False,
        "summary": {"file": file, "mutants": 0, "jobs": 0, "error": str(err)},
        "failures": [{"reason": f"mutation setup failed: {err}"}],
    }

def _settled_no_sites(file: str, scoped: bool) -> dict:
    """零变异文件的定终态 no_sites 契约——与 runner._no_sites_result 同构。"""
    return {
        "tool": "mutation",
        "ok": True,
        "summary": {"file": file, "mutants": 0, "jobs": 0,
                    "killed": 0, "survived": 0,
                    "timeout": 0, "kill_rate": 0.0, "note": "no mutation sites",
                    "scoped": bool(scoped)},
        "failures": [],
    }

def _settled_all_uncovered(file: str, records: list[dict],
                           total_sites: int,
                           reuse: dict | None = None,
                           load_time: "list | None" = None) -> dict:
    """SEE-1587：全部位点落在无映射测试行 → 定终态（零执行、uncovered 全
    披露、不进 ok 门禁）——零 chunk 也不得让文件从报告中消失。
    SEE-1717 §SPEC-014：差分复用在场时并入恒在场复用披露，note 如实反映
    「N 位点已复用 + M 位点未覆盖」形态（原 note 在复用在场时误导）。
    SEE-1754 §SPEC-007：load_time 位点（不可插桩且无测试身份）随 summary
    具名单列，不占 uncovered 计数。"""
    summary = {
        "file": file, "mutants": 0, "jobs": 0,
        "killed": 0, "survived": 0, "timeout": 0, "run_errors": 0,
        "suspect": 0, "invalid_mutants": 0, "kill_rate": 0.0,
        "scoped": True, "total_sites": total_sites,
        "uncovered": len(records),
        "note": ("all mutation sites fall on lines without mapped tests "
                 "(line-level selection; uncovered, not executed)"),
    }
    if reuse:
        summary.update(reuse)
        summary["note"] = (
            f"{reuse.get('resumed', 0)} covered site(s) diff-skipped "
            f"(reused); {len(records)} uncovered site(s) not executed "
            "(line-level selection)")
    from .planner import load_time_disclosure
    disc = load_time_disclosure(load_time or [])
    if disc:
        summary["load_time"] = disc
        summary["note"] += (f"; {disc['count']} load-time site(s) not "
                            "executable (module-scope/declaration lines)")
    return {
        "tool": "mutation",
        "ok": True,
        "summary": summary,
        "failures": records,
    }

def _red_map_from_snapshots(baselines: dict) -> "set[tuple[str, str]]":
    """map 源 chunk 基线 → 脚本限定红集合（零行为拆分）。"""
    from ..gutexec.parse import parse_failures_with_scripts

    out: set[tuple[str, str]] = set()
    for snap in baselines.values():
        out |= {(scr, name) for scr, name in
                parse_failures_with_scripts(str(snap.get("tail") or ""))
                if scr and scr != "*"}
    return out

def _build_chunks(files: list[str], project_root: str, budget: int,
                  timeout_s: int, tests_glob: str | None, jobs: int,
                  binary_kind: str | None = None,
                  mutation_warning: int | None = None,
                  timeout_factor: float | None = None,
                  mutate_all: bool = False,
                  reuse_coverage: bool = True,
                  identity: dict | None = None,
                  worker_channel: bool | None = None,
                  clock: StageClock | None = None,
                  knob_state: dict | None = None,
                  selection_meta: dict | None = None,
                  select_mode: str = "full",
                  break_on_baseline_failure: bool = False,
                  baseline_break_trigger: str =
                  DEFAULT_BASELINE_DIRTY_TRIGGER,
                  kill_bail: bool | None = None,
                  requested_jobs: int | None = None,
                  ) -> tuple[list[dict], list[dict], dict]:
    """父层：per-file 收集 → 差分规划 → 分片；同样 glob 共享一份 baseline。

    返回 (chunks, settled, v2ctx)。P1 差分规划在父层单点完成（D4/D6）：
    plan_diff + budget_on_retry 后按 retry 位点分片，worker 只执行注入的
    retry_ids——分片间零重叠，per-id 条目写天然无竞态。v2ctx 供合并层注入
    reused 记录/披露并单点写 manifest（D5 高风险通道：并发下 manifest 索引
    层只允许收尾方写）。
    settled 是收集异常（error 契约）与零变异（no_sites 契约）的定终态文件
    ——SPEC-016：任何输入文件都不得从报告消失。
    run_id（SEE-1525）是本 run 的进度面标识，随 chunk 穿透到各 worker（同一
    run 的 per-worker 分片聚合在同一个目录下）。
    """
    # A19（SEE-1594 S5）：baseline 共享判定必须使用实际生效的 select_mode
    # （缺省 full 会把自动选面 glob 判成 None → 多文件 baseline 不共享 →
    # chunk 退串行）。
    # SEE-1631 §SPEC-020：判定基线单一真源——默认读 map verdict 表合成
    # 快照（零冷启动）；`GQT_MUTATION_BASELINE_SOURCE=cold` 显式回退旧
    # 冷启动路径。map 缺失/过期/与树不一致 → BaselineSourceError 具名
    # fail-loud（不静默退化全脸）。
    from .verdict_source import baseline_source
    from .runner import _synthesized_map_baseline

    if baseline_source() == "map":
        # §SPEC-032/D1：基线合成单点（runner._synthesized_map_baseline；
        # 防线保留：chunk 红集合填充仍在此处）——scoped glob 逐文件合成
        # 同源快照池（files 多文件 = 多 glob 键共享同一 map）。
        baselines: dict = {}
        if tests_glob:
            for f in files:
                syn = _synthesized_map_baseline(
                    Path(project_root) / f, project_root, tests_glob)
                if syn is not None:
                    baselines[tests_glob] = syn
        else:
            # §SPEC-059d（FR-4）：无 scoped glob（--select full 全脸）——
            # 以 None 为键从地图合成一次，键与红集过滤同改：此前目标路径
            # 被当 glob 键与过滤前缀，消费方按 None 取不到 → 冷跑一次全脸
            # 未插桩基线（与同分支 "cold start skipped" 自相矛盾），红集
            # 被目录前缀滤空后空快照还会真正喂给 worker。
            from .verdict_source import map_baseline_snapshots

            baselines, _ = map_baseline_snapshots(
                files, project_root, None, select_mode=select_mode)
        if not baselines:
            from .verdict_source import map_baseline_snapshots
            baselines, _ = map_baseline_snapshots(
                files, project_root, tests_glob, select_mode=select_mode)
        baseline_failures = {}
        # §SPEC-027/D7（R4）：map 源 chunk 基线同步填充脚本限定红集合
        # （runner._BASELINE_RED_MAP）——worker 腿 skip_red_tests 与
        # 同名豁免判定都消费它；此前只有 _loop_baseline 实测路径填充，
        # worker 分支红测不跳过 → 红测失败被计 kill（canary 兜底整批
        # 作废）。合成 tail 带 res:// 脚本头，qualified 解析逐位可用。
        from . import runner as _runner_mod
        _runner_mod._BASELINE_RED_MAP |= _red_map_from_snapshots(baselines)
        print("mutation: verdict baseline sourced from attribution map "
              "(§SPEC-020; cold start skipped)", file=sys.stderr)
    else:
        print("mutation: verdict baseline via legacy cold start "
              "(GQT_MUTATION_BASELINE_SOURCE=cold, disclosed)",
              file=sys.stderr)
        baselines, baseline_failures = _precompute_baselines(
            files, project_root, timeout_s, tests_glob, clock=clock,
            knob_state=knob_state, select_mode=select_mode)
    run_id = new_run_id()
    chunks: list[dict] = []
    settled: list[dict] = []
    v2ctx: dict = {}
    for f in files:
        file_chunks, file_ctx, file_settled = _plan_file_chunks(
            f, project_root, budget, timeout_s, tests_glob, jobs,
            binary_kind, mutation_warning, timeout_factor, mutate_all,
            reuse_coverage, baselines, baseline_failures, run_id,
            identity=identity, worker_channel=worker_channel, clock=clock,
            auto_selection=selection_meta, select_mode=select_mode,
            break_on_baseline_failure=break_on_baseline_failure,
            baseline_break_trigger=baseline_break_trigger,
            kill_bail=kill_bail, requested_jobs=requested_jobs)
        chunks.extend(file_chunks)
        if file_ctx is not None:
            v2ctx[f] = file_ctx
        if file_settled is not None:
            settled.append(file_settled)
    # SEE-1606 P2/P3：开关随每个分片穿透到 worker（单点盖章，避免各分片
    # 构造函数各写一遍）。SEE-1668 SEE-1660 原 #8：触发旗标名同批穿透
    # （显式传参，worker 不再依赖父进程模块全局）。
    from . import hang_registry as _hang_reg
    from .face_events import current_events
    for chunk in chunks:
        chunk["break_on_baseline_failure"] = break_on_baseline_failure
        chunk["baseline_break_trigger"] = baseline_break_trigger
        # §SPEC-023(c)：分片子进程沿用父层的运行号写同一张卡住登记表。
        chunk["hang_run_id"] = _hang_reg.run_id()
        chunk["kill_bail"] = kill_bail
        # SEE-1726 MEDIUM-1：changed-first run-local 事件快照显式随分片穿线
        # （spawn/forkserver 子进程模块全局为空，不能靠继承）。
        chunk["changed_events"] = current_events()
    return chunks, settled, v2ctx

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

_VERDICT_SUMMARY_KEY = {"killed": "killed", "survived": "survived",
                        "timeout": "timeout", "run_error": "run_errors",
                        "suspect": "suspect"}

def _inject_reused(r: dict, ctx: dict) -> None:
    """reused 条目 → 报告记录重建 + 计数并入（全签名已在 plan 阶段验证）。
    SEE-1667 R-BUG-3：复用 killed 条目带回 killed_by 证书并并入
    killed_by_certificates（与实时通道同构）；缺证书的复用 killed 计入
    killed_cert_omitted（与 reporting 同名键）。"""
    s = r["summary"]
    for sid, entry in ctx["plan"].reused.items():
        m = next((x for x in ctx["mutants"] if x.stable_id == sid), None)
        if m is None:
            continue
        rec = _mutant_record(m, entry["verdict"],
                             entry.get("reason", ""), src=ctx["src"])
        # §SPEC-023(f)：击杀来源随条目带回（v2 库存 `killed_by_nontermination`）
        # ——复用条目在报告里分得出来源。
        if entry.get("killed_by_nontermination"):
            rec["killed_by_nontermination"] = True
        if entry.get("killed_by") is not None:
            rec["killed_by"] = entry["killed_by"]
        # §SPEC-609（SEE-1576 R-4）：failures[] 与常规路径 reporting 口径一致
        # （verdict != killed 才进）；killed 复用记录经 summary 计数 +
        # diff_skipped 呈现，不回放进 failures。
        if rec["verdict"] != "killed":
            r["failures"].append(rec)
        if rec["verdict"] == "killed":
            if rec.get("killed_by") is not None:
                row = {"id": sid, "killed_by": rec["killed_by"]}
                if rec.get("killed_by_nontermination"):
                    row["killed_by_nontermination"] = True
                s.setdefault("killed_by_certificates", []).append(row)
            elif not rec.get("killed_by_nontermination"):
                # R2-返修 E：不终止击杀没有证书是设计如此 → 不算漏签。
                s["killed_cert_omitted"] = s.get("killed_cert_omitted", 0) + 1
        if rec["verdict"] in _VERDICT_SUMMARY_KEY:
            k = _VERDICT_SUMMARY_KEY[rec["verdict"]]
            s[k] = s.get(k, 0) + 1
        s["mutants"] += 1
    # §SPEC-023(f)：无证书的复用击杀条目里「变异体导致不终止」的来源可分辨
    # （有证书的已随证书行携带来源）。
    nt_ids = reused_nontermination_killed_ids(ctx["plan"].reused)
    if nt_ids:
        s["reused_nontermination_killed"] = nt_ids
    s["resumed"] = len(ctx["plan"].reused)

def _inject_selection_block(s: dict, ctx: dict) -> None:
    """§SPEC-613：自动选测披露随报告透出（显式 --tests 时缺省缺席）；
    selection_mode / 并发上限披露按组数修正。SEE-1717 §SPEC-012：ctx 携带
    用户显式 requested_jobs（钳制前）与生效值/cap 时，cap 钳制具名披露
    （requested_jobs + jobs_limit_reason=jobs_cap），不再静默。"""
    from .testscan import (concurrency_disclosure, resolve_selection_mode,
                           selection_disclosure)
    s.update(selection_disclosure(ctx["test_selection"]))
    if ctx.get("selection_mode"):
        s["selection_mode"] = resolve_selection_mode(
            ctx["selection_mode"], ctx.get("test_selection"))
        groups = len(ctx.get("selection_groups") or []) or None
        effective = ctx.get("effective_jobs")
        cap = concurrency_disclosure(
            ctx["selection_mode"], groups,
            effective if effective is not None else ctx.get("requested_jobs"),
            slices=ctx.get("chunk_slices"),
            requested_jobs=ctx.get("requested_jobs"))
        if cap:
            s.update(cap)
        elif ctx.get("selection_groups"):
            s["selection_groups"] = list(ctx["selection_groups"])
    # SEE-1691 §SPEC-003：组内分片数披露（有效并发不再仅由组数钳制）
    if ctx.get("chunk_slices"):
        s["chunk_slices"] = ctx["chunk_slices"]
    # SEE-1691 §SPEC-001：折叠映射与不可归属负例具名披露（无折叠不落键）
    if ctx.get("site_fold"):
        s["site_fold"] = ctx["site_fold"]
    # SEE-1717 §SPEC-011：实跑 budget 截断（父层规划判定）具名落 summary；
    # M-2：executed 同场（无 manifest 首跑无差分披露，也必须给实际执行数）；
    # 未截断时 ctx 无键，stdout 相对基点逐字节不变。
    if ctx.get("budget_truncated"):
        s["budget_truncated"] = True
        if ctx.get("total_sites") is not None:
            s["total_sites"] = ctx["total_sites"]
        s.setdefault("executed",
                     len(_valid_mutants(ctx["src"], ctx["executed"])))
    # SEE-1717 §SPEC-022：类型感知过滤计数（未过滤零键增量）。
    if ctx.get("operator_filter"):
        s["operator_type_filter"] = ctx["operator_filter"]

def _inject_uncovered(r: dict, s: dict, ctx: dict) -> None:
    """§SPEC-1420-12（P2）：uncovered 位点不执行、不进 ok 门禁，failures
    显式标记（计数与覆盖执行面在 summary.coverage_prefilter 披露）。"""
    uncovered = ctx.get("uncovered") or []
    pf_source = ctx.get("coverage_prefilter_source")
    if uncovered:
        reasons = ctx.get("uncovered_reasons") or {}
        for m in uncovered:
            r["failures"].append(_mutant_record(
                m, "uncovered",
                reasons.get(m.stable_id)
                or f"line {m.line} not covered by tests (reused coverage "
                   f"prefilter; site never executed)", src=ctx["src"]))
        # A08：summary.coverage_prefilter 唯一 writer（coverlink）
        s["coverage_prefilter"] = coverage_prefilter_summary(
            pf_source or None, len(uncovered), len(ctx["executed"]))
    elif isinstance(pf_source, str) and pf_source in COVERAGE_PREFILTER_SOURCES:
        # SEE-1587：prefilter 成功生效（零 uncovered）也必须披露来源——
        # 「默认路径不再常态 store miss」的证据面；miss 态不在此新增键。
        s["coverage_prefilter"] = coverage_prefilter_summary(
            pf_source, 0, len(ctx["executed"]))

def _inject_diff_disclosure(s: dict, ctx: dict) -> None:
    """§SPEC-1420-07（D6）+ O3 键集对齐：差分在场与 --mutate-all 两径披露
    同一键集（--mutate-all 全量面也可见：executed == retry_total、
    diff_skipped 空）。SEE-1717 §SPEC-014：复用被评估时 resumed 与
    killed_by_certificates 恒在场（零复用 = 空列/0，不缺席）。"""
    plan = ctx["plan"]
    if plan.diff_active or plan.mutate_all:
        s["diff_skipped"] = sorted(plan.reused)
        s["retry_total"] = len(plan.executed)
        s.setdefault("executed",
                     len(_valid_mutants(ctx["src"], ctx["executed"])))
        s["untouched_ranges"] = untouched_ranges(ctx["untouched"])
        # §SPEC-014：_inject_reused 只在 reused 非空时落键——零复用形态
        # 由这里补 0/空列，保证「被评估即恒在场」。
        s.setdefault("resumed", 0)
        s.setdefault("killed_by_certificates", [])

def _inject_one(r: dict, ctx: dict) -> None:
    """单文件收尾注入：reused/uncovered 记录 + 差分与覆盖披露 + gate 重算。"""
    plan = ctx["plan"]
    s = r["summary"]
    _inject_selection_block(s, ctx)
    if plan.reused:
        _inject_reused(r, ctx)
    _inject_uncovered(r, s, ctx)
    _inject_diff_disclosure(s, ctx)
    # C3-R29（D7）：中止就是失败——run_error 中止形态（基线脏中止 /
    # 启动失败 / 超时中止等）的 ok 由中止契约承载，整个计数收尾跳过
    # （中止信封无计数键；并行/cold 通道下中止计数全 0 → ok 曾被翻真、
    # exit 0，违反 §SPEC-033 退出语义）。串行路径本就不经此收尾。
    if s.get("run_error"):
        return
    total = s["mutants"]
    s["kill_rate"] = round(s["killed"] / total, 4) if total else 0.0
    r["ok"] = (s["survived"] == 0 and s["timeout"] == 0
               and s["run_errors"] == 0 and s["suspect"] == 0)

