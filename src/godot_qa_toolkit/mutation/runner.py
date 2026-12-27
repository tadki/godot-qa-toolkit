"""Mutation runner: source-level GDScript mutants + kill/survive/timeout verdicts.

SEE-1268 自研（gdtoolkit lark AST 定位 → 源码 span 替换 → 跑 GUT 看该 mutant
是否被杀死）。kill rate 永不进验收证据（owner-order L5 条文）。

P0' 判定原则落点：每个 mutant 输出机器可判的 killed/survived/timeout 布尔 +
结构化 failures；exit 0=全部杀死 1=有存活/超时。

SEE-1312 增强：变异点扩展（三元/守卫/第二梯队算子/常量）、span 替换定位、
--dry-run/--tests/自适应 timeout 成本控制、invalid_mutant 预检与 suspect 标签。
"""

from __future__ import annotations

import os
import shutil
import signal  # noqa: F401  # 测试经 mrunner.signal monkeypatch signal.signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from godot_qa_toolkit.source_io import anchor_to_project_root

# 变异算子机制在 ops.py（runner <800 行约束拆分）；re-export 保持既有
# import / monkeypatch 名称空间稳定。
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
from godot_qa_toolkit.mutation import beacon, shadow, shadowpool
from godot_qa_toolkit.mutation.shadow import SlotProvisionError
from godot_qa_toolkit.mutation.identity import (COLD_SCHEME, INJECT_SCHEME,
                       WORKER_SCHEME, identity_pack, killer_certificate,
                       suspected_orphan)
from godot_qa_toolkit.mutation.channel_router import CHANNEL_WORKER, route_target
from godot_qa_toolkit.stagetiming import StageClock, reconcile, self_rss_peak_mb
# SEE-1717 T-2：默认超时常量迁中性模块 mutation/constants.py（runner↔
# merging 模块级环的解法）；runner 命名空间保持 DEFAULT_TIMEOUT_S 可用。
from godot_qa_toolkit.mutation.constants import DEFAULT_TIMEOUT_S
from godot_qa_toolkit.mutation.worker_channel import (RouteDriftError, build_worker_disclosure,
                             degraded_worker_disclosure, identity_for_target,
                             resolve_exec_scheme,
                             run_worker_legs, worker_enabled)
# 统一 mutant 明细记录形态（SEE-1416 扩列）、结果塑形契约与统一报告构建
# （SEE-1550 tidy 迁入）在 reporting.py（<800 行纪律拆分先例）；调用方留在
# runner，by-value import 经本命名空间解析——既有 monkeypatch seam 零变化。
from godot_qa_toolkit.mutation.reporting import (
    BaselineRedUnskipped,
    _attention_note, _classify_mutant_run, _mutant_record,
    _no_sites_result, _record_invalid_mutants, _require_baseline_snapshot,
    _route_drift_result, _run_error_result,
    _setup_error_result,
    _mutation_report,
    _valid_mutants,
    classify_worker_leg, line_text_of,)
from godot_qa_toolkit.gutexec.engine import GlobalGodotGate
from godot_qa_toolkit.mutation.diffengine import make_entry
from godot_qa_toolkit.coverlink import selection_map_path
from godot_qa_toolkit.mutation.planner import dry_run_estimate, plan_execution
from godot_qa_toolkit.mutation.progress import make_reporter
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.timing import (explicit_timing_meta, project_relative,
                      resolve_budget, suggested_action, suggested_action_kind)

# SEE-1754 Tidy：runner 支撑层物理迁至 runner_support / runner_dryrun
# 模块（零行为拆分，同 SEE-1594 BTIDY 先例）；再导出保持既有引用面与
# patch 缝。
from godot_qa_toolkit.mutation.runner_dryrun import (  # noqa: F401
    _caliper_serial_perf_disclosure,
    _check_baseline_requested,
    _core_caliper,
    _core_dry_run,
    _core_setup,
    _dry_run_lines_disclosure,
    _dry_run_selected_sites,
    _expensive_operations,
    _godot_binary_precondition,
    _godot_project_path,
    _try_caliper_parallel,
)
from godot_qa_toolkit.mutation.runner_support import (  # noqa: F401
    note_shell_diagnostics,
    note_leg_diagnostics,
    note_shadowio_leg_diagnostics,
    _resource_cap_result,
    timeout_below_default_disclosure,
    warn_timeout_below_default,
    _allow_test_rows,
    _record_normal_duration,
    _hang_meta,
    _recheck_and_archive,
    _nontermination_kill,
    _hang_face_of,
    _test_filter_disclosure,
    _map_parity_gate,
    _mutant_slot_disclosures,
    _map_reds_dirty,
    _skip_decision,
    _ordered_bail_scripts,
    _baseline_skip_disclosure,
    baseline_snapshot_from_map,
    _worker_degraded_state,
    _baseline_skip_slot_info,
    _cold_direct_decision,
    _SkipDecision,
    _BaselineSkipUnsupportedFace,
    _ENV_CHECK_BASELINE,
    _LAST_GUT_DIAGNOSTICS,
)

# C3-R29（D7）：基线脏中止的实际触发旗标——显式参数默认值（SEE-1668
# SEE-1660 原 #8：不再用模块级可变全局承载；CLI 派发按真实旗标显式
# 传参，库内直调保持此默认文案）。具名常量放 import 块后（run_mutation
# 签名在模块装配期引用它）。
DEFAULT_BASELINE_DIRTY_TRIGGER = "--break-on-baseline-failure"

# GUT 执行域判定原语在 gutrun.py（SEE-1420 <800 行纪律拆分）；re-export
# 保持既有 import / monkeypatch 名称空间稳定。

# SEE-1594 BTIDY：glob/util/loop 支撑簇物理迁移至 runhelp（零行为拆分）；
# 再导出保持既有 runner.* 引用面与 monkeypatch seam。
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
from godot_qa_toolkit.gutexec.parse import (
    GUT_SCRIPT_RES_PATH,
    _GUT_RUN_EVIDENCE,
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
)
# SEE-1679 M3 零行为抽取：冷通道本体（选面→argv 投影、spawn、tail 组帧）
# 物理迁至叶包 gutexec.cold；本命名空间按名再导出 `_gut_extra_args`
# （test_see1623 直接 import）。`_run_gut_on_project` 的 3 参外壳留在本
# 模块——它是旧命名空间动态补丁（`runner._run_gut_on_project` /
# `runner.spawn_godot` / `runner.GlobalGodotGate` / 模块级 `_ACTIVE_*`）
# 的唯一消费点，执行本体经 RunRequest 注入接缝值（调用时读取，不做顶层
# 直接绑定短路）。
from godot_qa_toolkit.gutexec.cold import _gut_extra_args  # noqa: E402,F401 — 同名转发
from godot_qa_toolkit.gutexec.cold import run_once as _gutexec_run_once, record_py_worker_sample  # noqa: E402 — SEE-1802 采样点 1
from godot_qa_toolkit.gutexec.types import RunRequest, Selection  # noqa: E402


def _run_gut_on_project(project_root: str, timeout_s: int = 600,
                        tests_glob: str | None = None) -> tuple[int, str]:
    """在项目里 headless 跑 GUT；返回 (exit_code, 输出尾部)。

    -s 用 res:// 路径（绝对路径会让 godot 拒绝加载）；槽位闸/env/入口脚本
    经模块级 _ACTIVE_* 传递（3 参 fake 契约不变）；§SPEC-015 导入缓存缺失
    fail-fast。tail = 运行流 + stderr 尾部拼接（SPEC-017：注入失败与 GUT
    运行流互斥出现，拼接不互相挤出）。

    SEE-1679 M3 零行为抽取：执行本体物理迁至 ``gutexec.cold.run_once``
    （argv/env/闸/tail 组帧逐字节一致）；本外壳在调用时读取本模块的
    ``spawn_godot`` / ``GlobalGodotGate`` / ``godot_command`` /
    ``_godot_project_path`` 绑定与模块级 ``_ACTIVE_*``，经 ``RunRequest``
    注入执行层——旧命名空间动态补丁逐条继续命中权威对象。"""
    result = _gutexec_run_once(RunRequest(
        project_root=project_root, timeout_s=timeout_s,
        selection=Selection(tests_glob=tests_glob),
        env_extra=_ACTIVE_ENV, script=_ACTIVE_SCRIPT,
        gate_root=_ACTIVE_GATE_ROOT,
        # 旧外壳契约：TimeoutExpired 原样上抛（调用方按超时分类，见
        # _run_single_mutant/_run_baseline 的 except 面），行为逐位不变。
        raise_on_timeout=True,
        spawn=spawn_godot, command=godot_command,
        project_path=_godot_project_path, gate=GlobalGodotGate))
    # SEE-1720 M-2：具名状态模块级记录（仅信息性披露——消费走下面的
    # 具名异常通道，全局量不再承载判定，避免跨腿/跨测试泄漏）。
    global _LAST_RUN_STATUS
    _LAST_RUN_STATUS = result.status
    # §SPEC-010（工作项 G）：诊断在 tail 截断**之前**从完整引擎输出取
    # （冷腿与冷直驱宿主同经本外壳）；判定不消费，投影面披露。
    note_shell_diagnostics(result)
    if result.status in _RESOURCE_CAP_STATUSES:
        raise _GutResourceCap(result.status, result.tail)
    return result.rc, result.tail

# SEE-1720 M-2：最近一次 _run_gut_on_project 的具名状态
# （gate_wait_timeout / passed / …）；(rc, tail) 契约不变，供具名披露。
_LAST_RUN_STATUS: str | None = None
# §SPEC-010（工作项 G）：当次 mutation run 的工况诊断（冷腿/冷直驱经本外壳、
# 常驻腿经 worker_channel 收集，跨腿同文本去重）；投影面披露后清空。


# SEE-1720 M-2 余量：被资源上限拦下的腿的具名消费——基线转具名
# run_error、逐 mutant 记 run_error（不参与 killed/survive 判定）。
_RESOURCE_CAP_STATUSES = ("gate_wait_timeout", "engine_slot_denied")


class _GutResourceCap(RuntimeError):
    """SEE-1720 M-2 余量②：GUT 腿被等槽上限拦下（gate_wait_timeout）。

    具名异常通道取代模块级全局量的跨腿消费（全局量会跨腿/跨测试泄漏）；
    ``status``/``tail`` 随异常携带，消费点转具名 run_error（不计通过）。"""

    def __init__(self, status: str, tail: str = ""):
        super().__init__(f"{status} — resource cap (named, not counted)")
        self.status = status
        self.tail = tail


# 子进程环境/入口脚本的活动状态（mutant 循环内动态切换，见 _run_single_mutant）
_ACTIVE_ENV: dict | None = None
_ACTIVE_SCRIPT: str = GUT_SCRIPT_RES_PATH
# 槽位闸锚（SEE-1550）：mutant 轮指向真实仓根（闸必须跨 worker 全局计数，
# 不能锚到各 worker 各自的影子槽）；baseline 轮为 None → 回落 project_root。
_ACTIVE_GATE_ROOT: str | None = None

# 自适应 timeout 倍数：per-mutant 上限 = baseline 实测耗时 × 该倍数。
_TIMEOUT_SCALE = 2.0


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
    t0 = time.monotonic()
    # §SPEC-029：动态 ETA 起点提前到命令入口（含已发生的 CLI 相位），
    # 与初始估算统一 command_wall 参照——runner 路径经 progress ctx 下发。
    if command_started_monotonic is not None:
        progress = dict(progress or {})
        progress.setdefault("command_started_monotonic",
                            command_started_monotonic)
    result = _run_mutation_core(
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
        if timeout_below_default_disclosure(timeout_s):
            s.setdefault("timeout_below_default", True)
        _caliper_serial_perf_disclosure(s, select_ids, select_lines, jobs, project_root, timeout_s, dry_run=dry_run)
    if isinstance(s, dict) and "stage_timings" in s:
        wall_s = time.monotonic() - t0
        s["stage_timings"]["total"] = round(wall_s, 3)
        s["stage_reconciliation"] = reconcile(s["stage_timings"], wall_s)
        s["rss_peak_mb"] = record_py_worker_sample(project_root, dry_run)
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
    if not _check_baseline_requested():
        return {"status": "not_checked",
                "reason": "check_baseline_not_requested"}
    try:
        # P4b（§SPEC-005 r2.7）：懒基线唯一实现迁 measurement/baseline
        from godot_qa_toolkit.measurement.baseline import acquire_lazy_baseline, \
            gutconfig_face_args
        from godot_qa_toolkit.measurement.recipe import build_recipe
        recipe, err = build_recipe(Path(project_root))
        if err is not None:
            return {"status": "unknown",
                    "reason": f"recipe unavailable: {err}"}
        pairs, meta = acquire_lazy_baseline(
            Path(project_root), gutconfig_face_args(recipe), timeout_s)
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
    from godot_qa_toolkit.mutation.shadow import _IMPORT_ARTIFACTS
    godot_dir = Path(project_root) / ".godot"
    import_missing = [n for n in _IMPORT_ARTIFACTS
                      if not (godot_dir / n).exists()]
    gut_cmdln = Path(project_root) / "addons" / "gut" / "gut_cmdln.gd"
    try:
        from godot_qa_toolkit.gutexec.engine import godot_command
        godot_bin = godot_command()
        godot_ok, godot_evidence = Path(godot_bin).is_file(), str(godot_bin)
    except Exception as e:  # noqa: BLE001 — 解析失败具名落块（只读探测）
        godot_ok, godot_evidence = False, f"{type(e).__name__}: {e}"
    return {
        "import_cache": {
            "ok": not import_missing,
            "evidence": (f"{godot_dir} missing={import_missing}"
                         if import_missing else str(godot_dir))},
        "gut_cmdln": {"ok": gut_cmdln.is_file(), "evidence": str(gut_cmdln)},
        "godot_binary": _godot_binary_precondition(project_root, godot_ok,
                                                   godot_evidence),
        "baseline_health": _baseline_health_precondition(
            project_root, int(timeout_s or 600)),
    }

def _core_caliper_and_early(c: dict, project_root: str, path: Path, *,
                            select_ids, select_lines, select_mode, dry_run,
                            budget, timeout_s: int, binary_kind,
                            resume2_store, mutate_all, identity,
                            jobs: int | None = None,
                            clock: "StageClock | None" = None,
                            t0: "float | None" = None,
                            precomputed_plan: "dict | None" = None) -> tuple:
    """卡尺选面 + dry-run / 零位点两个早退出口。返回 (early_or_None,
    tests_glob, selection_meta)。"""
    tests_glob = c["tests_glob"]
    selection_meta = c["selection_meta"]
    # SEE-1587：卡尺行级测试面（--mutation/--lines 默认 line 模式）。
    selection_meta, tests_glob = _core_caliper(
        project_root, path, mutants=c["mutants"], select_ids=select_ids,
        select_lines=select_lines, select_mode=select_mode,
        selection_meta=selection_meta, tests_glob=tests_glob)
    scoped = tests_glob is not None
    if dry_run:
        early = (_core_dry_run(
            path, c["mutants"], budget, scoped, c["total_sites"],
            project_root, tests_glob, binary_kind, resume2_store, mutate_all,
            c["header_hash"], c["scope_hashes"], c["attention"], identity,
            selection_meta, select_ids, select_lines, select_mode,
            equivalent=c.get("equivalent"),
            site_faces=c.get("site_faces"),
            site_selections=c.get("site_selections"),
            timeout_s=timeout_s, jobs=jobs, clock=clock,
            t0=t0, precomputed_plan=precomputed_plan),
        tests_glob, selection_meta)
        # SEE-1717 §SPEC-022：类型感知过滤计数随 dry-run summary 透出。
        if c.get("operator_filter") and early[0].get("summary") is not None:
            early[0]["summary"]["operator_type_filter"] = \
                c["operator_filter"]
        return early
    if not c["mutants"]:
        return (_no_sites_result(str(path), scoped,
                                 zero_ref=bool(selection_meta.get("zero_ref"))),
                tests_glob, selection_meta)
    return None, tests_glob, selection_meta


def _core_plan(c: dict, path: Path, project_root: str, original_src: str, *,
               tests_glob, budget, binary_kind, resume2_store, mutate_all,
               retry_ids, select_ids, select_lines, reuse_coverage,
               mutant_slice, identity, clock, selection_meta) -> "tuple | None":
    """P1 差分（定案 D4）：串行路径自建 plan；worker 注入路径只执行
    retry_ids；`--mutation` 单 id 强制新执行绕过差分，`--lines` /
    `file#lines` 行寻址走差分复用（SEE-1691 §SPEC-004）。
    返回 (store2, prior_entries, reused, untouched, disclosures,
    executed_list, results_uncovered)；零执行且零复用 → None（零 GUT）。"""
    from godot_qa_toolkit.mutation.planner import scene_hash_for, store_face_digest
    store2 = resume2_store if resume2_store is not None else ResumeStoreV2(
        project_root, str(path), tests_glob, binary_kind=binary_kind,
        identity=identity,
        face_digest=store_face_digest(tests_glob,
                                      selection_meta.get("tests") or None,
                                      project_root=project_root),
        scene_hash=scene_hash_for(project_root, path))
    # R3 契约 5 粒度：串行腿逐位点落盘的摘要按位点组算（make_entry 经
    # site_faces 解析；store2.face_digest 保留为文件级回退）。
    site_faces = c.get("site_faces")
    mapped_lines = c.get("mapped_lines")
    prior_entries, reused, untouched, disclosures, executed_list, \
        results_uncovered = plan_execution(
            path, project_root, c["mutants"], c["header_hash"],
            c["scope_hashes"], budget, tests_glob, binary_kind, resume2_store,
            mutate_all, retry_ids, select_ids, select_lines, reuse_coverage,
            c["attention"], mutant_slice, original_src, identity=identity,
            clock=clock,
            tests_scripts=selection_meta.get("tests") or None,
            map_path=selection_map_path(selection_meta),
            equivalent=c.get("equivalent"),
            site_faces=site_faces,
            site_selections=c.get("site_selections"),
            mapped_lines=mapped_lines,
            instrumentable_lines=c.get("instrumentable_lines"))
    # budget 吃光且无可报告复用——零 mutant 不得触发 baseline GUT（硬化
    # 反例实证：白付一轮 108s baseline）。有 uncovered/load_time 记录时
    # 仍要回传（§SPEC-007/SEE-1587：文件不得从报告中静默消失）。
    if not executed_list and not reused:
        if not results_uncovered:
            # §SPEC-030 H2：全 load_time（零执行零复用）不得落 no_sites。
            # 生产源 = 本次 plan_execution 返回的 disclosures['load_time']
            # （planner 在 gate 判定处写入）；site_decisions 同源同场。
            ltd = (disclosures or {}).get("load_time")
            if ltd:
                if disclosures.get("site_decisions"):
                    ltd = dict(ltd, site_decisions=dict(
                        disclosures["site_decisions"]))
                return (store2, prior_entries, reused, untouched,
                        disclosures, executed_list, results_uncovered)
            return None
        return (store2, prior_entries, reused, untouched, disclosures,
                executed_list, results_uncovered)
    from godot_qa_toolkit.mutation.testscan import selection_disclosure
    # §SPEC-613：自动选测披露（弱选测时 weak=true 随 summary 透出）。
    disclosures.update(selection_disclosure(selection_meta))
    # SEE-1717 §SPEC-022：类型感知过滤计数（ctx 收集期累计；未过滤零键）。
    if c.get("operator_filter"):
        disclosures["operator_type_filter"] = c["operator_filter"]
    # SEE-1756 B1：等价披露——系统条目命中时出现（enabled 表示总开关）；
    # 项目条目生效/未生效清单与逐位点判定随同披露（加法键）。
    eq_disc = c.get("equivalent_pruned")
    if eq_disc and eq_disc.get("items"):
        disclosures["equivalent_pruned"] = eq_disc
    if c.get("equivalent_registered"):
        disclosures["equivalent_registered"] = c["equivalent_registered"]
    if c.get("equivalent_ineffective"):
        disclosures["equivalent_ineffective"] = c["equivalent_ineffective"]
    if c["total_sites"] > budget:
        disclosures["total_sites"] = c["total_sites"]
        # O2：此处 executed 仍为计划面预估——_execute_planned 在 invalid
        # 预检后以 actually_executed 覆写（实际执行语义的唯一出处）。
        disclosures.setdefault("executed", len(executed_list))
    return (store2, prior_entries, reused, untouched, disclosures,
            executed_list, results_uncovered)


def _run_mutation_core(file_path: str, project_root: str, budget: int = 50,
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
    precomputed_plan: "dict | None" = None) -> dict:
    """对单个 .gd 文件做变异测试并出统一 JSON 契约。分解见 _core_setup/
    _core_caliper_and_early/_core_plan + _execute_planned。"""
    _require_baseline_snapshot(mutant_slice, retry_ids, precomputed_baseline)
    t0 = time.monotonic()
    clock = StageClock()
    setup_error, c = _core_setup(
        file_path, project_root, tests_glob, binary_kind, worker_channel,
        identity, selection_meta, select_mode, clock, mutation_warning,
        dry_run=dry_run)
    if setup_error is not None:
        return setup_error
    path, original_src, identity = c["path"], c["original_src"], c["identity"]
    early, tests_glob, selection_meta = _core_caliper_and_early(
        c, project_root, path, select_ids=select_ids,
        select_lines=select_lines, select_mode=select_mode, dry_run=dry_run,
        budget=budget, timeout_s=timeout_s, binary_kind=binary_kind,
        resume2_store=resume2_store, mutate_all=mutate_all,
        identity=identity, jobs=jobs, clock=clock, t0=t0,
        precomputed_plan=precomputed_plan)
    if early is not None:
        return early
    # SEE-1610 §SPEC-IMPL：test 级筛选开关（默认开启，flag/env 可关断）。
    # 仅当 chunk 携带组内映射（tests_allow）且开关开启时下发宿主；
    # fn/file/full 选面与无映射组天然不含 tests_allow → 行为不变。
    _activate_allow_tests(selection_meta)
    scoped = tests_glob is not None
    plan = _core_plan(
        c, path, project_root, original_src, tests_glob=tests_glob,
        budget=budget, binary_kind=binary_kind, resume2_store=resume2_store,
        mutate_all=mutate_all, retry_ids=retry_ids, select_ids=select_ids,
        select_lines=select_lines, reuse_coverage=reuse_coverage,
        mutant_slice=mutant_slice, identity=identity, clock=clock,
        selection_meta=selection_meta)
    if plan is None:
        return _no_sites_result(str(path), scoped)
    (store2, prior_entries, reused, untouched, disclosures, executed_list,
     results_uncovered) = plan
    # SEE-1726 §SPEC-004：多位点 `--lines` 显式 `--jobs > 1` → 编排层并行
    # （retry 位点 disjoint 分片；父层单点写 manifest）。基线脏/中止形态
    # 由并行层返回 None 退回下方串行面，既有中止 JSON 契约不变。
    parallel = _try_caliper_parallel(
        c=c, path=path, project_root=project_root,
        original_src=original_src, executed_list=executed_list,
        reused=reused, results_uncovered=results_uncovered,
        prior_entries=prior_entries, disclosures=disclosures,
        budget=budget, tests_glob=tests_glob, timeout_s=timeout_s,
        precomputed_baseline=precomputed_baseline, store2=store2,
        timeout_factor=timeout_factor, scoped=scoped, identity=identity,
        worker_channel=worker_channel, select_mode=select_mode,
        selection_meta=selection_meta, retry_ids=retry_ids,
        select_ids=select_ids, select_lines=select_lines, jobs=jobs,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger, kill_bail=kill_bail,
        clock=clock, binary_kind=binary_kind,
        # §SPEC-029/032：动态基点 = 命令入口（含已发生 CLI 相位）
        eta_started_monotonic=(
            (progress or {}).get("command_started_monotonic")
            if isinstance(progress, dict) else None) or t0)
    if parallel is not None:
        return parallel
    return _execute_planned(
        path, project_root, original_src, original_src, c["mutants"],
        executed_list, reused, results_uncovered, prior_entries,
        c["scope_hashes"], disclosures, budget, tests_glob, timing_store,
        timeout_s, precomputed_baseline, store2, timeout_factor,
        c["header_hash"], retry_ids, scoped, c["total_sites"],
        progress=progress, identity=identity,
        targeted_only=bool(select_ids or select_lines),
        worker_channel=worker_channel, clock=clock,
        break_on_baseline_failure=break_on_baseline_failure,
        baseline_break_trigger=baseline_break_trigger,
        kill_bail=kill_bail, site_faces=c.get("site_faces"),
        jobs=jobs, eta_started_monotonic=t0)


def _activate_allow_tests(selection_meta: dict | None) -> None:
    """宿主 test 级 allowlist 的 per-run 进程级上下文（SEE-1610 §SPEC-IMPL）。"""
    global _ACTIVE_ALLOW_TESTS, _ACTIVE_ALLOW_SCOPE
    _ta = (selection_meta or {}).get("tests_allow") or {}
    active = bool(_ta) and killbail.resolve_test_filter()
    _ACTIVE_ALLOW_TESTS = _allow_test_rows(_ta) if active else None
    _ACTIVE_ALLOW_SCOPE = str(_ta.get("scope") or "line") if _ta else None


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
    clock = clock or StageClock()
    if not executed_list and not reused:
        r = _no_sites_result(str(path), scoped)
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
    results, invalid_count = _exec_prep_results(
        path, project_root, original_src, mutants, executed_list, reused,
        results_uncovered, scope_hashes, disclosures, budget, store2,
        header_hash, retry_ids, total_sites)
    effective_timeout, timing_meta = _negotiate_budget(
        timing_store, timeout_s, precomputed_baseline)
    # SEE-1525 进度面：分母 = 本 worker 真实 GUT 执行面（invalid 预检剔除后）；
    # 并行分片由父层注入全局分母（progress["total"]，含 invalid 位点）。
    reporter = make_reporter(project_root, str(path), progress,
                             len(executed_list) - invalid_count,
                             invalid_count, jobs=jobs,
                             started_monotonic=eta_started_monotonic)
    # 磁盘影子注入（SEE-1550 M0）：目标文件写入全部发生在影子槽内，真实仓
    # 目标文件零写入。
    outcome = _run_mutant_loop_with_aborts(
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
    return _exec_finalize(path, results, raw_pairs, prior_entries,
                          scope_hashes, store2, timing_store, baseline_reused,
                          baseline_elapsed, timing_meta, reused, invalid_count,
                          budget, scoped, disclosures, slot_info,
                          original_src, clock)

# per-mutant 自适应上限（baseline 耗时决定，_run_mutant_loop 内写入；统一
# 报告构建已迁 reporting.py，经参数传入读取时刻同值）。
_adaptive_timeout = 0
# SEE-1615 §SPEC-HANG：腿 spawn 超时下限（秒）——缺失/0 兜底，防立即超时。
_LEG_TIMEOUT_FLOOR = 120

# §SPEC-P2-R1-D2：本轮 baseline 红测试的脚本限定身份集 {(script, name)}，
# 由 _loop_baseline 每轮重置；供（1）宿主红测跳过配对（2）同名列 kill 判
# 定的保守豁免。空集 = 基线流无脚本标题可解析 → 回退裸名语义。
_BASELINE_RED_MAP: set[tuple[str, str]] = set()
# §SPEC-032/D13：行选面 wrapper basename → 原脚本 res:// 完整路径
# （选择目录物化保名；同名歧义由选择目录具名拒绝——see1581）
_FACE_SCRIPT_BY_BASENAME: dict[str, str] = {}

# SEE-1610 §SPEC-IMPL：本 run 的 test 级 allowlist（selection_meta.tests_allow
# 解析产物：[script, name] / [script, "*"]）。None = 本腿不启用过滤（开关
# 关断 / 非 line 选面 / 组内无映射）。per-run 进程级上下文，与
# _BASELINE_RED_MAP 同款（chunk 进程各自在 run_mutation 入口重置）。
_ACTIVE_ALLOW_TESTS: list | None = None
# 闭包形态（"line"|"file"；None=未启用）。file = 归因有损文件的整文件面。
_ACTIVE_ALLOW_SCOPE: str | None = None

def _run_single_mutant(m: Mutant, path, project_root: str, original_src: str,
                       backup: str, tests_glob: str | None, seq: int,
                       baseline_failures: set[str], baseline_dirty: bool,
                       slot=None, auto_name: str = "",
                       ownership_fn=None, target_rel: str = "",
                       target_res: str = "",
                       direct_scripts: list[str] | None = None,
                       bail_enabled: bool = True,
                       red_pairs: list[tuple[str, str]] | None = None) -> dict:
    """磁盘影子注入 → 跑 GUT → 分类；真实仓目标文件全程零写入（SEE-1550）。

    - 注入：每 mutant 一次 replace，无恢复步，写失败上抛转 run_error。
    - 四级 beacon：任何一级失败都不得产出 killed/survived。
    - direct_scripts 在场（§SPEC-P3 路线 B）= cold 一次性直驱宿主：进程数
      不变，宿主内按脚本顺序执行并新增失败早停。"""
    global _ACTIVE_ENV, _ACTIVE_SCRIPT, _ACTIVE_GATE_ROOT
    injected, cfg_path, user_dir = _sm_inject(
        m, slot, target_rel, target_res, original_src, project_root, path,
        auto_name, direct_scripts=direct_scripts,
        baseline_failures=baseline_failures, bail_enabled=bail_enabled,
        red_pairs=red_pairs)
    if cfg_path is None:
        # D2：注入失败腿（宿主未跑）在过滤启用时同样携带 test_face 兜底键。
        if _ACTIVE_ALLOW_TESTS:
            injected = {**injected, "test_face": {
                "requested": None, "kept": None, "removed": None,
                "whole_script_fallback": None, "marker_missing": True}}
        return injected  # 注入失败 run_error 契约
    _ACTIVE_ENV, _ = mutant_env(str(cfg_path), user_dir)
    if direct_scripts is not None:
        from godot_qa_toolkit.mutation import directdrive
        _ACTIVE_SCRIPT = directdrive.host_script_res(slot.root)
    else:
        _ACTIVE_SCRIPT = beacon.beacon_script_res(slot.root)
    # §SPEC-018：冷腿闸锚恢复真实仓根（SEE-1594 拆分时误删的赋值——注释
    # 与消费点 :167「闸必须跨 worker 全局计数，不能锚到各 worker 各自的
    # 影子槽」本来描述的就是这个设计）。每进程串行（ProcessPoolExecutor
    # chunk 内串行）前提下进程级全局安全。
    _ACTIVE_GATE_ROOT = project_root
    try:
        try:
            # SEE-1615 §SPEC-HANG：仅当 _adaptive_timeout 缺失/≤0（未跑
            # baseline 的调用面）时用有界兜底 120s——正常自适应值（含显式
            # 60s）保持既有语义不抬高。
            _leg_timeout = int(_adaptive_timeout or 0)
            rc, tail = _run_gut_on_project(
                str(slot.root),
                timeout_s=(_leg_timeout if _leg_timeout > 0
                           else _LEG_TIMEOUT_FLOOR),
                tests_glob=tests_glob)
            global _LAST_LEG_TAIL
            _LAST_LEG_TAIL = tail
            verdict = _sm_classify(m, rc, tail, baseline_failures,
                                   baseline_dirty, original_src, ownership_fn,
                                   project_root)
        except subprocess.TimeoutExpired:
            verdict = _mutant_record(m, "timeout",
                                     f"GUT timed out after {m.kind} {m.original}→{m.mutated}",
                                     src=original_src)
        except _GutResourceCap as e:
            # SEE-1720 M-2 余量：被上限拦下的 mutant 记具名 run_error，
            # 不进 killed/survive 判定
            verdict = _mutant_record(
                m, "run_error",
                f"{e.status} — resource cap (named, not counted); "
                f"tail: {e.tail.strip()[-300:]}",
                src=original_src)
            if _ACTIVE_ALLOW_TESTS:
                verdict["test_face"] = {
                    "requested": None, "kept": None, "removed": None,
                    "whole_script_fallback": None, "marker_missing": True}
    finally:
        _ACTIVE_ENV = None
        _ACTIVE_SCRIPT = GUT_SCRIPT_RES_PATH
        _ACTIVE_GATE_ROOT = None
        Path(cfg_path).unlink(missing_ok=True)
        forget_temp(cfg_path)
        if user_dir:
            shutil.rmtree(user_dir, ignore_errors=True)
    return verdict

def _run_baseline(project_root: str, tests_glob: str | None, timeout_s: int
                  ) -> tuple[int, str, float]:
    """跑 baseline 并计时；TimeoutExpired 由调用方按中止契约处理。"""
    from godot_qa_toolkit.mutation import runner as _r

    t0 = time.monotonic()
    rc, tail = _r._run_gut_on_project(project_root, timeout_s=timeout_s,
                                      tests_glob=tests_glob)
    return rc, tail, time.monotonic() - t0


_LAST_LEG_TAIL: "str | None" = None


def _run_single_mutant_with_recheck(m, path, project_root: str,
                                    original_src: str, backup: str,
                                    tests_glob: "str | None", seq: int,
                                    baseline_failures: "set[str]",
                                    baseline_dirty: bool, slot=None,
                                    auto_name: str = "",
                                    ownership_fn=None, target_rel: str = "",
                                    target_res: str = "",
                                    direct_scripts=None,
                                    bail_enabled: bool = True,
                                    red_pairs=None,
                                    scope_hash: "str | None" = None) -> dict:
    """§SPEC-020（K-3）/ §SPEC-023：跑一腿；timeout 时同轮复核一次。

    §SPEC-023(b)：第一次卡住、同轮复核正常 → 取复核结果，这次卡住记为
    瞬时。§SPEC-023(a)：两次未被判成瞬时的卡住（含热一次 + 冷一次、
    跨轮累计，登记表落在 `hang_registry`）→ 判击杀，理由具名「变异体
    导致不终止」。"""
    from godot_qa_toolkit.mutation import hang_registry
    verdict = _run_single_mutant(
        m, path, project_root, original_src, backup, tests_glob, seq,
        baseline_failures, baseline_dirty, slot=slot, auto_name=auto_name,
        ownership_fn=ownership_fn, target_rel=target_rel,
        target_res=target_res, direct_scripts=direct_scripts,
        bail_enabled=bail_enabled, red_pairs=red_pairs)
    if verdict.get("verdict") != "timeout":
        return verdict
    # §SPEC-023(c)：每次卡住都登记到共用表（含等待上限来源与实际等待）；
    # R2-返修 C：每条行取**本次尝试**的等待元数据（复核行不照抄首次）。
    face, selection = _hang_face_of(tests_glob, direct_scripts)
    res, waited, progress = _hang_meta()
    row = hang_registry.record(
        m, channel="cold", selection=selection, face=face,
        scope_hash=scope_hash, target=str(target_res),
        wait_cap_ms=res.get("ms"), wait_source=res.get("source"),
        waited_ms=waited, progress=progress)
    if hang_registry.is_confirmed(m, face=face, scope_hash=scope_hash,
                                  target=str(target_res)):
        hang_registry.confirm(getattr(m, "stable_id", "") or "", face=face,
                              scope_hash=scope_hash, target=str(target_res))
        return _nontermination_kill(m, verdict, original_src)
    recheck = _run_single_mutant(
        m, path, project_root, original_src, backup, tests_glob, seq,
        baseline_failures, baseline_dirty, slot=slot, auto_name=auto_name,
        ownership_fn=ownership_fn, target_rel=target_rel,
        target_res=target_res, direct_scripts=direct_scripts,
        bail_enabled=bail_enabled, red_pairs=red_pairs)
    if recheck.get("verdict") != "timeout":
        hang_registry.resolve_transient(row)
        return {**recheck,
                "reason": ("transient hang: first attempt timed out, "
                           "same-round recheck completed — "
                           + str(recheck.get("reason") or ""))}
    res2, waited2, progress2 = _hang_meta()
    hang_registry.record(
        m, channel="cold", selection=selection, face=face,
        scope_hash=scope_hash, target=str(target_res),
        wait_cap_ms=res2.get("ms"), wait_source=res2.get("source"),
        waited_ms=waited2, progress=progress2)
    if hang_registry.is_confirmed(m, face=face, scope_hash=scope_hash,
                                  target=str(target_res)):
        hang_registry.confirm(getattr(m, "stable_id", "") or "", face=face,
                              scope_hash=scope_hash, target=str(target_res))
        return _nontermination_kill(m, recheck, original_src)
    return {**recheck, "verdict": "timeout",
            "reason": str(recheck.get("reason") or "")}


# §SPEC-023（Owner 2026-12-12 裁决）：卡住判定与击杀口径——冷热共用
# `hang_registry` 这一张落盘带锁的表（位点/次数/时间与运行号/通道与选法/
# 进度/等待上限来源与实际等待/结局），判击杀规则也在该模块内；
# 本模块不再各写一套计数。


def _run_cold_legs(path, project_root, original_src, backup, mutants,
                   tests_glob, baseline_failures, baseline_dirty, slot,
                   auto_name, target_rel, target_res, ownership_fn, reporter,
                   store2, prior_entries, scopes, kill_bail=False,
                   direct_scripts=None, red_pairs=None,
                   site_faces: "dict | None" = None):
    """冷通道（M0）逐 mutant 执行循环（默认路径）。

    §SPEC-023(d)：「同批卡住多就算机器问题」的保护已移除——样本丢弃与
    归档回退不再因卡住数量改变判定；同轮两次卡住由
    `_run_single_mutant_with_recheck` 直接判击杀（§SPEC-023(a)）。"""
    raw_pairs: list[tuple] = []
    for seq, m in enumerate(mutants):
        t_mutant = time.monotonic()
        verdict = _run_single_mutant_with_recheck(
            m, path, project_root, original_src, backup, tests_glob, seq,
            baseline_failures, baseline_dirty, slot=slot,
            auto_name=auto_name, ownership_fn=ownership_fn,
            target_rel=target_rel, target_res=target_res,
            direct_scripts=direct_scripts, bail_enabled=kill_bail,
            red_pairs=red_pairs,
            scope_hash=(scopes or {}).get(getattr(m, "scope_id", "")))
        # §SPEC-019（K-1）：正常跑完的耗时入 timing history（挂起腿不采信）；
        # §SPEC-023：毒 run 的样本丢弃已随机器问题保护移除，判定不再按卡住
        # 数量改变样本口径。
        _record_normal_duration(tests_glob, verdict, _LAST_LEG_TAIL)
        raw_pairs.append((m, verdict))
        # SEE-1525 进度面唯一计数点：人眼进度行 + 机器可读分片。
        if reporter is not None:
            reporter.record(m, verdict, time.monotonic() - t_mutant)
        # 逐腿落盘（中断安全增量落盘；卡住计数唯一活在卡住登记表，
        # 条目无 streak——SEE-1756 A5；测试面摘要随条目——A3）。
        if store2 is not None:
            # R3 契约 5 粒度：位点落盘摘要按位点组算（位点级缺省回退
            # store2 的文件级摘要）。
            face = (site_faces or {}).get(getattr(m, "stable_id", "")) \
                or getattr(store2, "face_digest", None)
            store2.record_entry(make_entry(
                m, verdict, verdict["verdict"], scopes or {}, time.time(),
                face_digest=face))
        # SEE-1405 发现三毒条目防护由 resume2.record_entry 承接
        # （启动失败类 run_error 拒收——verdict 零信息量）。
        # SEE-1728（K-R6 单次记录）：本腿耗时入窗（K-R1 键 / K-R2 完整面门）
        _recheck_and_archive(verdict, tests_glob, direct_scripts)
    return raw_pairs

def _synthesized_map_baseline(path, project_root, tests_glob):
    """SEE-1631 §SPEC-020：判定基线单一真源——map 源时由 verdict 表合成
    既有形状的快照（下游解析/判定零改动）；非 map 源/显式 off 返回 None
    （冷启动照旧）。

    §SPEC-021：prepare 阶段（CLI）已自动续新；此处为库内直调兜底——
    合成前再校验一致性，漂移即具名 fail-loud（不静默退化、run 期零续新，
    §SPEC-032 ④：D1 run 只读）。引擎重新导入已在 CLI prepare 链中先于
    refresh 完成（C3-R11 退回2 根因修复：侧车纳入 map 指纹）。"""
    from godot_qa_toolkit.attrmap.map_source import mode as _map_mode
    from godot_qa_toolkit.attrmap.verdict_source import (
        BaselineSourceError, baseline_source, map_baseline_snapshots,
    )

    if baseline_source() != "map" or _map_mode() == "off":
        return None
    try:
        syn, _fail = map_baseline_snapshots(
            [str(path)], project_root, tests_glob)
    except BaselineSourceError as e:
        raise BaselineSourceError(
            f"loop baseline: {e}") from e
    snap = syn.get(tests_glob) or syn.get(None)
    if snap is None:
        raise BaselineSourceError(
            "loop baseline: map produced no baseline snapshot "
            f"for glob {tests_glob!r}")
    print("mutation: verdict baseline sourced from attribution "
          "map (§SPEC-020; cold start skipped)", file=sys.stderr)
    return snap


def _worker_branch_baseline(baseline_failures, baseline_dirty,
                            red_pairs) -> tuple:
    """C3-R10 退回4：chunk 路径 baseline_failures 恒空（map 红集经
    executor 填入 _BASELINE_RED_MAP，ProcessPool 子进程全局不复用）——
    map 红集非空时视同基线脏并填充失败集/红对，让 worker parity 门拿到
    真实期望集（负对照：map 谎报红 → 整批作废）。"""
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source as _bs

    wf_baseline_failures = baseline_failures
    wf_dirty = baseline_dirty
    wf_red_pairs = red_pairs
    if _bs() == "map" and _BASELINE_RED_MAP:
        if not wf_baseline_failures:
            wf_baseline_failures = {n for _s, n in _BASELINE_RED_MAP}
        if not wf_red_pairs:
            wf_red_pairs = sorted(_BASELINE_RED_MAP)
        wf_dirty = True
    return wf_baseline_failures, wf_dirty, wf_red_pairs


def _loop_baseline(workdir, path, project_root, tests_glob, timeout_s,
                   precomputed_baseline, timeout_factor,
                   break_on_baseline_failure: bool = False) -> tuple:
    """workdir 备份 + baseline 实测/复用 + 自适应 timeout 锚 + 启动失败守卫。
    判定基线优先复用调用方预取的快照（地图源判定基线，§SPEC-021/决策 6
    单一真源）；无快照时才实测——实测 rc/tail 是判定语义锚；快照
    elapsed 只喂预算锚。"""
    backup_path = os.path.join(workdir, "original.gd")
    shutil.copy2(str(path), backup_path)
    if precomputed_baseline is None:
        precomputed_baseline = _synthesized_map_baseline(
            path, project_root, tests_glob)
    if precomputed_baseline is not None:
        baseline_rc = int(precomputed_baseline["rc"])
        baseline_tail = str(precomputed_baseline["tail"])
        baseline_elapsed = float(precomputed_baseline["elapsed"])
        baseline_reused = True
    else:
        # Revy QA retest 实证：baseline 必然花最久——timeout 漏网按 run_error
        # JSON 契约归一（与 per-mutant 循环同款处理）。
        baseline_rc, baseline_tail, baseline_elapsed = _run_baseline(
            project_root, tests_glob, timeout_s)
        baseline_reused = False

    # SPEC-009 自适应 timeout：per-mutant 上限 = baseline 耗时 × F（只放大）。
    global _adaptive_timeout
    _adaptive_timeout = adaptive_timeout_for(baseline_elapsed, timeout_s,
                                             timeout_factor)
    if baseline_rc != 0 and _looks_like_godot_launch_failure(baseline_tail):
        raise _BaselineLaunchFailure(baseline_tail)
    baseline_failures = _parse_failing_tests(baseline_tail)
    # §SPEC-P2-R1-D2：红测试身份 = 脚本归属 + 测试名（裸名跨脚本删除是
    # D2 缺陷根因）。脚本限定集供跳过与同名列 kill 判定使用。
    global _BASELINE_RED_MAP
    from godot_qa_toolkit.gutexec.parse import parse_failures_with_scripts
    qualified = parse_failures_with_scripts(baseline_tail)
    _BASELINE_RED_MAP = {(scr, name) for scr, name in qualified
                         if scr and scr != "*"}
    # SEE-1606 P2：开关关闭（默认）时继续跑并只做披露；打开时 fail-loud，
    # 零 mutant GUT（对齐 Stryker break-on-initial-test-failure=true）。
    if break_on_baseline_failure and baseline_failures:
        raise _BaselineDirtyFailure(baseline_failures)
    # SEE-1631 §SPEC-022（Owner 终裁）：map 新鲜且与当前树一致时，跑
    # mutant 之前不执行任何未插桩全脸基线/验证运行——判定基线 = map
    # verdict 表（树一致性已在合成前 fail-loud 门承担）。残余通道内不
    # 一致由既有 parity 门 / re-canary / 失配整批作废守护兜底。
    # C3-R10 退回4：合成基线在函数内部生成时回传给调用方——否则
    # _map_parity_gate 拿到的 precomputed_baseline 仍是 None，--select
    # full 入口的"map 与实跑分歧整批作废"负对照失效。
    return baseline_failures, bool(baseline_failures), baseline_reused, \
        baseline_elapsed, precomputed_baseline

def _loop_legs(path, project_root, original_src, backup, mutants, tests_glob,
               baseline_failures, baseline_dirty, slot, auto_name, target_rel,
               target_res, kind, idpack, exec_scheme_resolved, worker_channel,
               reporter, store2, prior_entries, scopes, clock, slot_info,
               t_slot, kill_bail=False, direct_scripts=None,
               red_pairs=None,
               site_faces: "dict | None" = None) -> list:
    """beacon 播种 → worker/冷腿执行 → 槽归还断言与 slot_sync 计时。"""
    ownership_holder: list = []

    def _ownership():
        if not ownership_holder:
            from godot_qa_toolkit.mutation.truth_lines import ownership_for
            ownership_holder.append(
                ownership_for(str(project_root), str(path)))
        return ownership_holder[0]

    use_worker = exec_scheme_resolved == WORKER_SCHEME
    timings_out: dict = {}
    try:
        beacon.seed_beacon_script(slot.root)
        if direct_scripts is not None:
            # §SPEC-P3 路线 B + D1-R1：cold 直驱宿主随 run 播种（per-PID，
            # 与 beacon 同款隔离）。播种不得区分 worker/冷分支——worker 分
            # 支的 cold canary/cold 腿同样可能走直驱宿主（D1-R1 未播种挂
            # 死路径）。
            from godot_qa_toolkit.mutation import directdrive
            directdrive.seed_direct_host(slot.root)
        if use_worker:
            from godot_qa_toolkit.mutation.worker_channel import execute_worker_branch
            wf_baseline_failures, wf_dirty, wf_red_pairs = \
                _worker_branch_baseline(baseline_failures, baseline_dirty,
                                        red_pairs)
            with clock.stage("per_mutant"):
                raw_pairs, fatal_events = execute_worker_branch(
                    path, project_root, original_src, mutants, tests_glob,
                    wf_baseline_failures, wf_dirty, slot, auto_name,
                    target_rel, target_res, kind, reporter, store2,
                    prior_entries, scopes, _ownership, site_faces=site_faces,
                    timings_out=timings_out, kill_bail=kill_bail,
                    tests_scripts=direct_scripts, red_pairs=wf_red_pairs,
                    baseline_red_map=_BASELINE_RED_MAP,
                    allow_tests=_ACTIVE_ALLOW_TESTS,
                    expected_scheme=exec_scheme_resolved)
            clock.add("worker_boot",
                      timings_out.get("worker_boot_s", 0.0))
            if fatal_events:
                slot_info["worker_fatal_events"] = fatal_events
                slot_info["worker_channel"] = degraded_worker_disclosure(
                    slot_info.get("worker_channel") or {}, fatal_events)
        else:
            with clock.stage("per_mutant"):
                raw_pairs = _run_cold_legs(
                    path, project_root, original_src, backup, mutants,
                    tests_glob, baseline_failures, baseline_dirty, slot,
                    auto_name, target_rel, target_res, _ownership, reporter,
                    store2, prior_entries, scopes, kill_bail=kill_bail,
                    direct_scripts=direct_scripts, red_pairs=red_pairs,
                    site_faces=site_faces)
    finally:
        release_problems = shadowpool.release_slot(slot)
        # §SPEC-202 slot_sync = 槽获取→归还断言全程；槽位固定成本 = 其与
        # per_mutant 之差（§SPEC-210 LOW-1 口径修正）。
        clock.add("slot_sync", time.monotonic() - t_slot)
        if release_problems:
            slot_info["release_problems"] = release_problems
    return raw_pairs


def _run_mutant_loop(
    path, project_root: str, original_src: str, backup: str,
    mutants: list[Mutant], tests_glob: str | None, timeout_s: int,
    precomputed_baseline: dict | None = None,
    store2=None, prior_entries: dict | None = None, scopes: dict | None = None,
    timeout_factor: float | None = None, reporter=None,
    identity: dict | None = None, targeted_only: bool = False,
    worker_channel=None, clock: StageClock | None = None,
    break_on_baseline_failure: bool = False,
    kill_bail: bool | None = None,
    site_faces: "dict | None" = None,
) -> tuple[list, bool, float, dict]:
    """逐 mutant 跑 GUT 并分类判定；返回 (raw_pairs, baseline_reused,
    baseline_elapsed, slot_info)。verdict 记录不在此处进 results——由调用方
    收尾统一扩展（SEE-1756 A5：streak 窗口落定已退役，逐腿终态即终态）。"""
    with tempfile.TemporaryDirectory() as workdir:
        # SEE-1606 §SPEC-P1：baseline 前权威比对门——setup 权威 scheme 与
        # 实跑重解析漂移即具名失败（零 baseline 支付、零槽写入）。
        _preflight_route_check(identity, project_root, path, worker_channel)
        (baseline_failures, baseline_dirty, baseline_reused,
         baseline_elapsed, precomputed_baseline) = _loop_baseline(
            workdir, path, project_root,
            tests_glob, timeout_s,
            precomputed_baseline,
            timeout_factor,
            break_on_baseline_failure)
        clock = clock or StageClock()
        # SEE-1606 §SPEC-P3：kill 即退有效开关在此解析（env/flag 单点），
        # 直驱脚本清单按面判定一次并贯穿 cold/worker 两条腿路径。
        bail_effective = killbail.resolve_kill_bail(kill_bail)
        dirty_eff = (bool(baseline_failures)
                     or _map_reds_dirty(_BASELINE_RED_MAP))
        bail_scripts, bail_face, _ = _cold_direct_decision(
            bail_effective, str(project_root), tests_glob, dirty=dirty_eff)
        # SEE-1606 §SPEC-PERF1：历史杀手优先排序（仅置换清单，verdict 语义
        # 不变；缺失历史确定性原序；env 可关断）。
        bail_scripts = _ordered_bail_scripts(
            project_root, path, bail_scripts)
        # §SPEC-P2-R1：冷通道无法物理跳过红测试的面（显式目录/全脸/缺
        # gut.gd）+ 基线脏 → 具名拒绝；worker 通道（可控宿主）不受限。
        # §SPEC-P1：通道判读消费权威 scheme（不再重解析——preflight 门已
        # 保证 setup 权威与实跑一致）。
        skip = _skip_decision(baseline_failures, _BASELINE_RED_MAP,
                              dirty_eff, bail_scripts, identity,
                              face_kind=bail_face)
        (slot, idpack, auto_name, target_rel, target_res, scheme,
         slot_info, t_slot) = _loop_slot(
            project_root, path, detect_binary_kind(), identity, tests_glob,
            worker_channel, targeted_only, clock)
        red_pairs = sorted(_BASELINE_RED_MAP) if skip.skip_applied else []
        raw_pairs = _loop_legs(
            path, project_root, original_src, backup, mutants, tests_glob,
            baseline_failures, baseline_dirty, slot, auto_name, target_rel,
            target_res, detect_binary_kind(), idpack, scheme, worker_channel,
            reporter, store2, prior_entries, scopes, clock, slot_info, t_slot,
            bail_effective, bail_scripts, red_pairs, site_faces=site_faces)
        _map_parity_gate(slot_info, precomputed_baseline)
        _mutant_slot_disclosures(
            slot_info, idpack, slot, baseline_dirty, baseline_failures,
            break_on_baseline_failure, bail_effective, bail_face, kill_bail,
            bail_scripts)
        if skip.dirty:
            slot_info["baseline_skip"] = _baseline_skip_slot_info(
                slot_info, dirty=skip.dirty, skip_applied=skip.skip_applied,
                worker_host=skip.worker_host, bail_face=bail_face,
                bail_scripts=bail_scripts,
                requested=len(baseline_failures))
        if any(v["verdict"] == "survived" for _, v in raw_pairs):
            slot_info["suspected_orphan"] = _orphan_disclosure(
                project_root, target_res)
    return raw_pairs, baseline_reused, baseline_elapsed, slot_info


def _preflight_route_check(identity, project_root, path, worker_channel):
    """SEE-1606 §SPEC-P1：baseline 前权威比对门。

    setup/父层身份携带权威 exec_scheme 时，本地重解析只做漂移校验——
    不一致抛 RouteDriftError（where=pre_baseline），由 with_aborts 转具名
    JSON；此门保证漂移永不先付 baseline。identity 无权威 scheme（串行
    首解析前的 None 形态）时跳过——下游 _loop_slot 比对仍覆盖。"""
    expected = (identity or {}).get("exec_scheme") \
        if isinstance(identity, dict) else None
    if expected is None:
        return
    scheme, _route = resolve_exec_scheme(
        str(project_root), _res_path_of(str(path), str(project_root)),
        worker_channel)
    if scheme != expected:
        raise RouteDriftError(_res_path_of(str(path), str(project_root)),
                              str(expected), str(scheme), "pre_baseline")


def _run_mutant_loop_with_aborts(path, project_root, original_src, backup,
                                 executed_list, tests_glob, timeout_s,
                                 precomputed_baseline=None,
                                 store2=None, prior_entries=None,
                                 scopes=None,
                                 timeout_factor: float | None = None,
                                 reporter=None, identity=None,
                                 targeted_only: bool = False,
                                 site_faces: "dict | None" = None,
                                 worker_channel=None,
                                 clock: StageClock | None = None,
                                 break_on_baseline_failure: bool = False,
                                 baseline_break_trigger: str =
                                 DEFAULT_BASELINE_DIRTY_TRIGGER,
                                 kill_bail: bool | None = None):
    """baseline 中止形态转统一 JSON（timeout / godot 启动失败）；否则返回 raw。"""
    try:
        return _run_mutant_loop(
            path, project_root, original_src, backup,
            _valid_mutants(original_src, executed_list), tests_glob, timeout_s,
            precomputed_baseline, store2, prior_entries, scopes,
            timeout_factor, reporter=reporter, identity=identity,
            targeted_only=targeted_only, worker_channel=worker_channel,
            clock=clock,
            break_on_baseline_failure=break_on_baseline_failure,
            kill_bail=kill_bail, site_faces=site_faces,
        )
    except _GutResourceCap as e:
        # SEE-1720 M-2 余量：基线被上限拦下 → 具名 run_error（不计通过）
        return _resource_cap_result(e.status, str(path), e.tail)
    except subprocess.TimeoutExpired:
        # SEE-1356 L1 (§SPEC-L1-03)：预算超时附机器可执行的补救指令。
        return _run_error_result(
            str(path),
            f"baseline GUT timed out after {timeout_s}s — mutation data untrustworthy",
            f"baseline GUT timed out after {timeout_s}s (project's baseline run exceeds "
            f"the timeout — raise --timeout or check why tests are this slow)",
            hint=suggested_action(timeout_s),
            action_kind=suggested_action_kind(timeout_s),
        )
    except _BaselineDirtyFailure as e:
        # SEE-1606 P2：显式 --break-on-baseline-failure 下的基线脏中止。
        # 默认路径不走这里（继续跑 + 失败测试退出 kill 判定）。
        # C3-R29（D7）：文案指向实际触发的旗标（--fail-on-red-baseline
        # 与本旗标通道合流后共用此出口；SEE-1668 SEE-1660 原 #8 改显式
        # 传参——不再读模块级全局）。
        from godot_qa_toolkit.mutation.reporting import _break_on_baseline_result
        return _break_on_baseline_result(str(path), e.names,
                                         trigger=baseline_break_trigger)
    except _BaselineSkipUnsupportedFace as e:
        # §SPEC-P2-R1：基线脏 ∧ 冷通道面无法物理跳过 → 具名拒绝（结构性
        # 限制的最小可执行方案：拒绝，不退回「跑了但不算」）。
        from godot_qa_toolkit.mutation.reporting import _baseline_skip_unsupported_result
        return _baseline_skip_unsupported_result(str(path), e.names,
                                                 e.face_kind)
    except BaselineRedUnskipped as e:
        # SEE-1756 A6 + R2-M11：基线脏且红测试未被物理剔除 → 整个 run
        # 具名中止（先修基线）；撤除撤到**文件级**——同文件其它分片本轮
        # 的判定一并撤除（A1 后分片同键同目录，方向安全：只缩小复用）。
        if store2 is not None:
            store2.purge_file_entries()
        from godot_qa_toolkit.mutation.reporting import _baseline_dirty_unskipped_result
        return _baseline_dirty_unskipped_result(str(path), e.names)
    except _BaselineLaunchFailure as e:
        return _run_error_result(
            str(path),
            "godot launch failed on baseline — mutation data untrustworthy",
            f"godot launch failed on baseline run: {e.tail.strip()[:200]}",
        )
    except SlotProvisionError as e:
        # 影子槽制备失败（.gitignore fail-loud / 磁盘不足）——数据不可信，
        # 中止契约转统一 JSON（与 baseline 启动失败同档）。
        return _run_error_result(
            str(path),
            "shadow slot provisioning failed — mutation data untrustworthy",
            f"shadow slot provisioning failed: {e}",
        )
    except IsolationProvisionError as e:
        # §SPEC-019：一次性 user:// 隔离目录建不出——具名失败中止（数据
        # 不可信），语义独立于 slot provisioning failed；两个调用点都在
        # 引擎拉起之前失败，不留 cfg 临时文件、worker 侧不占槽。
        return _run_error_result(
            str(path),
            "user:// isolation provisioning failed — mutation data untrustworthy",
            f"user:// isolation provisioning failed: {e}",
        )
    except RouteDriftError as e:
        # SEE-1606 §SPEC-P1：route 漂移（pre_baseline 门 / _loop_slot /
        # worker 注入）→ 具名中止契约（零 baseline / 零错误 key 写入）。
        return _route_drift_result(str(path), e)


# SEE-1754 Tidy：回填投影留驻 runner（该函数在基点即 cc>15 集内成员，
# 搬移会让 (file,name) 棘轮出现同名新条目；移回保持棘轮集合不变）。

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
        "at": round(time.time(), 3)}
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
