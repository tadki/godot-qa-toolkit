"""mutation runner 支撑层（SEE-1754 Tidy 自 runner 零行为搬入，同 SEE-1594 BTIDY 先例）：GUT 腿诊断/资源帽/超时披露、core 各段（setup/caliper/dry-run）、卡尺并行、复检与挂起面、baseline-skip 决策与槽位披露、地图 parity 门。经 runner 重导出保持原引用面与 monkeypatch 缝；回引 runner 命名空间（含活绑定可变全局）时用 runner.xxx / 函数级导入（仓内既有惯用法）。"""

from __future__ import annotations

import os
import sys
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


def note_shell_diagnostics(result) -> None:
    """冷腿/冷直驱腿的诊断收集（截断前取，公用入口单源）。"""
    from godot_qa_toolkit.gutexec import diagnostics as _diag
    _ledger_record(_diag.gut_diagnostics(result.stdout or "",
                                         result.stderr or ""), "mutation")


def note_leg_diagnostics(leg) -> None:
    """常驻腿（worker 会话合流日志）的诊断收集落点。"""
    _ledger_record(getattr(leg, "gut_diagnostics", None) or [], "mutation")


def note_shadowio_leg_diagnostics() -> None:
    """§SPEC-010（工作项 G-R9）：变异内部触发的建图/续新（truth_select
    经 run_measurement）的诊断吸收点——把 measurement 桶并入 mutation
    桶并清空来源桶（防重复计入）。SEE-1773 返修2 分桶后吸收语义经持有
    者 merge_scope 单源（原跨域手写吸收协议的持有者内化）；调用点钉
    （truth_select 两处经 runner.* 属性解析）与函数级 patch 缝不变。"""
    from godot_qa_toolkit.gutexec.diagnostics_ledger import merge_scope
    merge_scope("measurement", "mutation")


def _resource_cap_result(status: str, path, tail: str = ""):
    """被上限拦下的腿的具名 run_error 结果（不计通过/killed）。"""
    return _run_error_result(
        str(path), f"{status} — resource cap (named, not counted)",
        f"{status}: engine hit a gqt resource cap; "
        f"tail: {tail.strip()[-200:]}")


def timeout_below_default_disclosure(timeout_s: int,
                                     default: int = DEFAULT_TIMEOUT_S
                                     ) -> bool:
    """SEE-1717 §SPEC-017：显式 --timeout 低于默认值时是否披露。"""
    return int(timeout_s) < int(default)


def warn_timeout_below_default(timeout_s: int,
                               default: int = DEFAULT_TIMEOUT_S) -> None:
    """§SPEC-017：低于默认值打一行 stderr 提示；等于/高于默认零输出
    （stdout/stderr 相对基点逐字节不变）。"""
    if not timeout_below_default_disclosure(timeout_s, default):
        return
    print(f"mutation: --timeout {timeout_s} is below the {default}s "
          "default — timeouts are raised as their own verdict and block "
          "the ok gate (slow survivors surface as timeout, not killed)",
          file=sys.stderr)


def _allow_test_rows(ta: dict) -> list:
    """tests_allow → 宿主 allowlist 行（C3-R21 D2：basename 归一）。

    选择 wrapper 与原件同名；真建图身份脚本段是 res:// 全路径，统一归一
    为 basename 下发（合成夹具的裸 basename 不受影响）。"""
    rows = [[Path(str(i).partition("::")[0]).name,
             str(i).partition("::")[2]]
            for i in (ta.get("identities") or [])]
    rows += [[Path(str(s)).name, "*"] for s in (ta.get("script_lane") or [])]
    return rows


def _record_normal_duration(tests_glob: "str | None", verdict: dict,
                            tail: "str | None",
                            direct_scripts: "list[str] | None" = None) -> None:
    """§SPEC-019（K-1/K-R1/K-R2）：正常跑完的腿耗时入 timing history。

    选面键 = face_key(tests_glob)（目录键——常驻腿请求键；脚本清单键由
    `_recheck_and_archive` 记，两侧与各自请求侧同键）。入窗条件 =
    **跑完整选面**（DIRECT_SCRIPTS marker 的 run==total；kill-bail 早停
    的腿只跑了一部分，当样本会把 P90 拉低、上限偏紧——K-R2）。挂起/
    超时腿不采信。"""
    if tail is None:
        return
    if (verdict or {}).get("verdict") in ("timeout", "run_error"):
        return
    from godot_qa_toolkit.mutation.killbail import (parse_gut_timing_marker,
                           parse_scripts_progress)
    from godot_qa_toolkit.mutation.host_wait import face_key, record_normal_run
    progress = parse_scripts_progress(tail)
    if progress is not None and progress[0] != progress[1]:
        return  # kill-bail 早停：未跑完整选面，不当样本
    ms = parse_gut_timing_marker(tail)
    if ms:
        record_normal_run(face_key(tests_glob, direct_scripts), ms)


def _hang_meta() -> "tuple[dict, int | None, str | None]":
    """一次卡住腿的登记元数据：等待上限解析、宿主报的实际等待、分片进度。

    R2-返修 C：每次尝试各取各的（`_LAST_LEG_TAIL` 与 `last_resolution`
    在每次腿跑完时被刷新）。"""
    from godot_qa_toolkit.mutation.host_wait import last_resolution as _last_hw
    from godot_qa_toolkit.mutation.killbail import parse_scripts_progress
    from godot_qa_toolkit.mutation import runner  # 活绑定：_LAST_LEG_TAIL 由 runner 侧腿收尾刷新
    res = _last_hw() or {}
    hung = killbail.parse_host_hung_marker(runner._LAST_LEG_TAIL or "")
    waited = (int(hung.get("waited_ms") or 0) or None) if hung else None
    prog = (parse_scripts_progress(runner._LAST_LEG_TAIL or "")
            if runner._LAST_LEG_TAIL else None)
    return res, waited, (f"{prog[0]}/{prog[1]}" if prog else None)


def _recheck_and_archive(verdict: dict, tests_glob: "str | None",
                         direct_scripts: "list[str] | None" = None) -> None:
    """§SPEC-020（K-3）：正常耗时入窗（单腿；脚本清单面）。

    入窗条件与 `_record_normal_duration` 同门（K-R2）：直驱腿必须跑完整
    选面（marker 已跑==总数；kill-bail 早停只跑一部分，当样本会把 P90
    拉低、上限偏紧）；单块选面上早停的腿已跑数==总数，正确放行。"""
    # K-R19：目录形态（direct_scripts=None）的入窗单点在
    # `_record_normal_duration`（同键）——两处都记会让同一条腿在同一个
    # 键上双计样本（不再依赖「目录形态宿主恰好不打 marker」不触发）。
    if direct_scripts is None:
        return
    from godot_qa_toolkit.mutation.killbail import (parse_gut_timing_marker, parse_scripts_progress)
    from godot_qa_toolkit.mutation import runner  # 活绑定：_LAST_LEG_TAIL 由 runner 侧腿收尾刷新
    tail = runner._LAST_LEG_TAIL
    if tail is None:
        return
    if (verdict or {}).get("verdict") in ("timeout", "run_error"):
        return
    progress = parse_scripts_progress(tail)
    if progress is not None and progress[0] != progress[1]:
        return  # kill-bail 早停：未跑完整选面，不当样本（K-R2）
    ms = parse_gut_timing_marker(tail)
    if ms:
        from godot_qa_toolkit.mutation.host_wait import face_key, record_normal_run
        key = face_key(tests_glob, direct_scripts)
        record_normal_run(key, ms)


def _nontermination_kill(m, base: dict, original_src: str) -> dict:
    """§SPEC-023(a)：两次未被判成瞬时的卡住 → 击杀（具名理由 + 单列计数）。"""
    return {**_mutant_record(
        m, "killed",
        "mutation-induced non-termination: hung twice — "
        + str((base or {}).get("reason") or ""), src=original_src),
        "killed_by_nontermination": True}


def _hang_face_of(tests_glob, direct_scripts) -> tuple:
    from godot_qa_toolkit.mutation.host_wait import face_key
    return (face_key(tests_glob, direct_scripts),
            "scripts" if direct_scripts is not None else "dir")


def _test_filter_disclosure(active_allow) -> dict:
    """SEE-1610 §SPEC-JSON：test_filter 摘要披露（开关 + 实际下发规模；
    逐腿 kept/removed/whole_script_fallback 在 verdict.test_face）。"""
    from godot_qa_toolkit.mutation import runner  # 活绑定：_ACTIVE_ALLOW_SCOPE 由 runner 侧刷新
    at = active_allow or []
    return {
        "enabled": killbail.resolve_test_filter(),
        "disabled_by": killbail.test_filter_disabled_by(None),
        "applied": bool(at),
        "allow_identities": sum(1 for p in at if p[1] != "*"),
        "script_lane_fallback": sum(1 for p in at if p[1] == "*"),
        # SEE-1610 D1：闭包形态（file = 归因有损文件整文件面回退）。
        "scope": runner._ACTIVE_ALLOW_SCOPE if at else None}


def _map_parity_gate(slot_info: dict, precomputed_baseline) -> None:
    """SEE-1631 §SPEC-020：map 源判定基线下 parity 门失配 = "map 说绿
    而执行红（或反之）"被实跑证伪——整批作废、具名 fail-loud（不得
    降级继续产出批量假 kill）。冷源（legacy）维持原降级语义。"""
    if not baseline_snapshot_from_map(precomputed_baseline):
        return
    for ev in slot_info.get("worker_fatal_events") or []:
        if str(ev).startswith("mode parity gate"):
            from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError

            raise BaselineSourceError(
                "baseline_map_mismatch: attribution-map verdict "
                "baseline diverged from real execution "
                f"(parity gate) — batch invalidated: {ev}")


def _mutant_slot_disclosures(slot_info: dict, idpack: dict, slot,
                             baseline_dirty: bool, baseline_failures,
                             break_on_baseline_failure: bool,
                             bail_effective, bail_face, kill_bail,
                             bail_scripts) -> None:
    """slot_info 判定与披露字段登记（键序与既有产物形状逐项一致）。"""
    slot_info["inject_scheme"] = idpack.get("inject_scheme", INJECT_SCHEME)
    slot_info["slot_mode"] = slot.mode
    slot_info["freshness"] = list(slot.freshness)
    # SEE-1606 P2：基线失败登记披露（默认继续跑；失败测试不参与 kill
    # 判定——判定侧 `- baseline_failures` 差集保证）。
    slot_info["baseline_dirty"] = baseline_dirty
    slot_info["baseline_failures"] = len(baseline_failures)
    slot_info["baseline_failure_names"] = sorted(baseline_failures)
    slot_info["break_on_baseline_failure"] = bool(
        break_on_baseline_failure)
    slot_info["kill_bail"] = bail_effective
    slot_info["kill_bail_face"] = bail_face
    slot_info["kill_bail_disabled_by"] = killbail.disabled_by(kill_bail)
    slot_info["kill_bail_scripts"] = (
        len(bail_scripts) if bail_scripts is not None else None)
    # SEE-1610 §SPEC-JSON：test_filter 摘要披露（开关 + 实际下发规模；
    # 逐腿 kept/removed/whole_script_fallback 在 verdict.test_face）。
    from godot_qa_toolkit.mutation import runner  # 活绑定：_ACTIVE_ALLOW_TESTS 由 runner 侧刷新
    slot_info["test_filter"] = _test_filter_disclosure(
        runner._ACTIVE_ALLOW_TESTS)


def _map_reds_dirty(red_map) -> bool:
    """C3-R10 退回4：chunk/worker 路径的 baseline_failures 恒空（map 红
    集经 executor 填入 _BASELINE_RED_MAP）——map 红集非空时视同基线脏，
    启用 skip 与 parity 门（负对照：map 谎报红 → parity 腿全脸实测绿 →
    失配整批作废）。"""
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source as _bs

    return _bs() == "map" and bool(red_map)


def _skip_decision(baseline_failures, red_map, dirty_eff, bail_scripts,
                   identity, face_kind=None):
    """§SPEC-P2-R1：冷通道无法物理跳过红测试的面（显式目录/全脸/缺
    gut.gd）+ 基线脏 → 具名拒绝；worker 通道（可控宿主）不受限。"""
    worker_host = (dirty_eff and (identity or {}).get("exec_scheme")
                   == WORKER_SCHEME)
    if dirty_eff and bail_scripts is None and not worker_host:
        face_kind = face_kind or "unsupported_explicit_or_full"
        raise _BaselineSkipUnsupportedFace(
            sorted(baseline_failures) or sorted(red_map), face_kind)
    skip_applied = dirty_eff and (bail_scripts is not None or worker_host)
    return _SkipDecision(dirty_eff, worker_host, bail_scripts, skip_applied)


def _ordered_bail_scripts(project_root, path, bail_scripts):
    """SEE-1726 §SPEC-002 + SEE-1606 §SPEC-PERF1：kill-bail 脚本排序。

    新/变更测试优先（默认面）→ 逐测试历史击杀降序（env opt-in）→ 原序。
    None / 空清单 / 两段证据皆空 → 原样返回。只读 run-local 证据面与
    resume 证书；不写任何持久 verdict/cache。"""
    if not bail_scripts:
        return bail_scripts
    changed = face_events.current_changed_res()
    history = (killbail.kill_history(str(project_root), str(path))
               if killbail.resolve_test_order() else {})
    if not changed and not history:
        return bail_scripts
    return killbail.order_scripts_by_changed_and_history(
        bail_scripts, changed_res=changed, history=history)


def _baseline_skip_disclosure(*, dirty: bool, skip_applied: bool,
                              worker_host: bool, bail_face: str,
                              requested: int,
                              effective_face: str | None = None,
                              degrade_reason: str | None = None,
                              cold_can_skip: bool = True) -> dict:
    """SEE-1623 M3：baseline_skip 披露自洽（单一出处）。

    计划面 = worker 直驱（宿主可物理跳红测）或冷通道 bail 面；有效执行面
    = 实际跑腿的面（worker 直驱因 parity 失配等降级冷通道后为冷面）。
    `applied` 只在有效执行面确实能物理跳过红测时为真；降级时显式给出
    planned_face / degrade_reason——不得出现「face=worker_direct_drive
    且 applied=true 而实际执行面为 cold」的矛盾（QA 观察 2）。"""
    planned = ("worker_direct_drive" if (dirty and worker_host)
               else bail_face)
    effective = effective_face or planned
    applied = (bool(skip_applied) if effective == planned
               else bool(skip_applied) and bool(cold_can_skip))
    out = {"applied": applied, "face": effective,
           "requested": int(requested)}
    if effective != planned:
        out["planned_face"] = planned
        out["degraded"] = True
        out["degrade_reason"] = degrade_reason or "worker_degraded_cold"
    return out


def baseline_snapshot_from_map(precomputed_baseline: dict | None) -> bool:
    """SEE-1631 §SPEC-020：当前判定基线是否来自 attribution map。"""
    return bool(precomputed_baseline
                and precomputed_baseline.get("source") == "map")


def _worker_degraded_state(slot_info: dict) -> tuple[bool, str | None]:
    """worker 直驱是否已降级冷通道（parity 失配 / 会话致命 / canary 否证）
    → (degraded, reason)；未降级 → (False, None)。"""
    wc = slot_info.get("worker_channel") or {}
    decision = str(wc.get("decision") or "")
    events = slot_info.get("worker_fatal_events") or []
    if events or decision.startswith("worker_degraded"):
        reason = wc.get("reason") or (events[0] if events else None)
        return True, str(reason or "worker_degraded_cold")
    return False, None


def _baseline_skip_slot_info(slot_info: dict, *, dirty: bool,
                              skip_applied: bool, worker_host: bool,
                              bail_face: str, bail_scripts,
                              requested: int) -> dict:
    """SEE-1623 M3：baseline_skip 披露构建（抽函数保复杂度棘轮）。

    worker 直驱降级冷通道后，披露反映**有效执行面**（冷面 + degraded +
    原因），计划面另存 planned_face。"""
    degraded, degrade_reason = _worker_degraded_state(slot_info)
    return _baseline_skip_disclosure(
        dirty=dirty, skip_applied=skip_applied, worker_host=worker_host,
        bail_face=bail_face, requested=requested,
        effective_face=(bail_face if degraded else None),
        degrade_reason=degrade_reason,
        cold_can_skip=bail_scripts is not None)


def _cold_direct_decision(kb_effective: bool, project_root: str,
                          tests_glob: str | None, dirty: bool = False,
                          ) -> tuple[list[str] | None, str, bool]:
    """cold 直驱宿主启用判定（§SPEC-P3 路线 B + §SPEC-P2-R1 单点）。

    返回 (脚本清单|None, face 种类, gut_ok)。清单非 None = 启用直驱宿主；
    None = 既有 beacon+gut_cmdln 路径（face/gut 缺失具名落在
    kill_bail_face）。宿主启用条件：bail 开启，或基线脏（§SPEC-P2-R1
    红测试物理跳过必须在可控宿主内进行，gut_cmdln 无法按单测过滤）。"""
    from godot_qa_toolkit.mutation.worker_channel import gut_direct_drive_available

    scripts, face_kind = killbail.face_scripts(project_root, tests_glob)
    gut_ok = gut_direct_drive_available(project_root)
    if scripts is None or not gut_ok:
        return None, ("gut_addon_missing" if scripts is not None
                      else face_kind), gut_ok
    if not (kb_effective or dirty):
        return None, face_kind, gut_ok
    return scripts, face_kind, gut_ok


class _SkipDecision:
    """skip/parity 门判定结果（C3-R10 退回4：dirty_eff 单点判定）。"""

    def __init__(self, dirty, worker_host, bail_scripts, skip_applied):
        self.dirty = dirty
        self.worker_host = worker_host
        self.bail_scripts = bail_scripts
        self.skip_applied = skip_applied


class _BaselineSkipUnsupportedFace(Exception):
    """§SPEC-P2-R1：基线脏 ∧ 冷通道面无法物理跳过红测试 → 具名拒绝。"""

    def __init__(self, names: list[str], face_kind: str):
        self.names = sorted(names)
        self.face_kind = face_kind
        super().__init__(
            f"baseline has {len(self.names)} failing test(s); cold legacy "
            f"face cannot physically skip them (face={face_kind})")


_ENV_CHECK_BASELINE = "GQT_MUTATION_CHECK_BASELINE"


# SEE-1773 A5：GUT 诊断累积面上收 gutexec.diagnostics_ledger 单一持有者
# （返修2：按域分桶）；本名保留为退役兼容别名（绑定 mutation 桶的 list
# 对象，承载既有测试直接操作面与 runner.py 再导出缝），域内写读一律走
# record/snapshot/take/clear（显式 scope）。
from godot_qa_toolkit.gutexec.diagnostics_ledger import ledger_list as _ledger_list
from godot_qa_toolkit.gutexec.diagnostics_ledger import record as _ledger_record

_LAST_GUT_DIAGNOSTICS = _ledger_list("mutation")
