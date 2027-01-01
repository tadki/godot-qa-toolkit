"""Mutation runner: source-level GDScript mutants + kill/survive/timeout verdicts.

SEE-1268 自研（gdtoolkit lark AST 定位 → 源码 span 替换 → 跑 GUT 看该 mutant
是否被杀死）。kill rate 永不进验收证据（owner-order L5 条文）。

P0' 判定原则落点：每个 mutant 输出机器可判的 killed/survived/timeout 布尔 +
结构化 failures；exit 0=全部杀死 1=有存活/超时。

SEE-1312 增强：变异点扩展（三元/守卫/第二梯队算子/常量）、span 替换定位、
--dry-run/--tests/自适应 timeout 成本控制、invalid_mutant 预检与 suspect 标签。
"""

from __future__ import annotations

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
from godot_qa_toolkit.gutexec.engine import GlobalGodotGate
from godot_qa_toolkit.mutation.diffengine import make_entry
from godot_qa_toolkit.coverlink import selection_map_path
from godot_qa_toolkit.mutation.planner import dry_run_estimate, plan_execution
from godot_qa_toolkit.mutation.progress import make_reporter
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.timing import (explicit_timing_meta, project_relative,
                      resolve_budget, suggested_action, suggested_action_kind)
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
from godot_qa_toolkit.gutexec.cold import _gut_extra_args  # noqa: E402,F401 — 同名转发
import godot_qa_toolkit.gutexec.cold as _cold_exec  # noqa: E402 — 定义模块查找（§SPEC-008）
from godot_qa_toolkit.gutexec.cold import record_py_worker_sample  # noqa: E402 — SEE-1802 采样点 1
from godot_qa_toolkit.gutexec.types import RunRequest, Selection  # noqa: E402


"""Mutation runner: source-level GDScript mutants + kill/survive/timeout verdicts.

SEE-1268 自研（gdtoolkit lark AST 定位 → 源码 span 替换 → 跑 GUT 看该 mutant
是否被杀死）。kill rate 永不进验收证据（owner-order L5 条文）。

P0' 判定原则落点：每个 mutant 输出机器可判的 killed/survived/timeout 布尔 +
结构化 failures；exit 0=全部杀死 1=有存活/超时。

SEE-1312 增强：变异点扩展（三元/守卫/第二梯队算子/常量）、span 替换定位、
--dry-run/--tests/自适应 timeout 成本控制、invalid_mutant 预检与 suspect 标签。
"""


# C3-R29（D7）：基线脏中止的实际触发旗标——显式参数默认值（SEE-1668
# SEE-1660 原 #8：不再用模块级可变全局承载；CLI 派发按真实旗标显式
# 传参，库内直调保持此默认文案）。具名常量放 import 块后（run_mutation
# 签名在模块装配期引用它）。
DEFAULT_BASELINE_DIRTY_TRIGGER = "--break-on-baseline-failure"


def _gutexec_run_once(request: RunRequest):
    """兼容薄转发（§SPEC-008 第 3.3 节行为等价）：移除按值导入后保留模块级
    绑定名，旧测试打在 ``runner._gutexec_run_once`` 的补丁经模块全局查找
    命中；未打补丁时经定义模块 ``cold.run_once`` 调用，登记接缝补丁同命中。"""
    return _cold_exec.run_once(request)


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


def _activate_allow_tests(selection_meta: dict | None) -> None:
    """宿主 test 级 allowlist 的 per-run 进程级上下文（SEE-1610 §SPEC-IMPL）。"""
    global _ACTIVE_ALLOW_TESTS, _ACTIVE_ALLOW_SCOPE
    _ta = (selection_meta or {}).get("tests_allow") or {}
    active = bool(_ta) and killbail.resolve_test_filter()
    _ACTIVE_ALLOW_TESTS = _allow_test_rows(_ta) if active else None
    _ACTIVE_ALLOW_SCOPE = str(_ta.get("scope") or "line") if _ta else None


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


def _loop_baseline(workdir, path, project_root, tests_glob, timeout_s,
                   precomputed_baseline, timeout_factor,
                   break_on_baseline_failure: bool = False) -> tuple:
    """workdir 备份 + baseline 实测/复用 + 自适应 timeout 锚 + 启动失败守卫。
    判定基线优先复用调用方预取的快照（地图源判定基线，§SPEC-021/决策 6
    单一真源）；无快照时才实测——实测 rc/tail 是判定语义锚；快照
    elapsed 只喂预算锚。"""
    _seer_mod_handle_runner_plan = __import__('godot_qa_toolkit.mutation.runner_plan', fromlist=["x"])  # noqa: PLC0415
    backup_path = os.path.join(workdir, "original.gd")
    shutil.copy2(str(path), backup_path)
    if precomputed_baseline is None:
        precomputed_baseline = _seer_mod_handle_runner_plan._synthesized_map_baseline(
            path, project_root, tests_glob)
    if precomputed_baseline is not None:
        baseline_rc = int(precomputed_baseline["rc"])
        baseline_tail = str(precomputed_baseline["tail"])
        baseline_elapsed = float(precomputed_baseline["elapsed"])
        baseline_reused = True
    else:
        # Revy QA retest 实证：baseline 必然花最久——timeout 漏网按 run_error
        # JSON 契约归一（与 per-mutant 循环同款处理）。
        baseline_rc, baseline_tail, baseline_elapsed = _seer_mod_handle_runner_plan._run_baseline(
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
    _seer_mod_handle_runner_batch = __import__('godot_qa_toolkit.mutation.runner_batch', fromlist=["x"])  # noqa: PLC0415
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
                _seer_mod_handle_runner_batch._worker_branch_baseline(baseline_failures, baseline_dirty,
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
    _seer_mod_handle_runner_plan = __import__('godot_qa_toolkit.mutation.runner_plan', fromlist=["x"])  # noqa: PLC0415
    try:
        return _seer_mod_handle_runner_plan._run_mutant_loop(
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


# SEE-1831② 拆分转发（PEP 562 动态属性解析，仅供外部读取兼容）
def __getattr__(name):
    for _m_name in ('runner_plan', 'runner_batch'):
        _mod = __import__(f'godot_qa_toolkit.mutation.{_m_name}', fromlist=['x'])
        _v = _mod.__dict__.get(name, _SENTINEL)
        if _v is not _SENTINEL:
            return _v
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SENTINEL = object()
