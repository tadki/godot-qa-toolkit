"""SEE-1594 BTIDY（零行为拆分）：mutation runner 支撑簇——glob/选面推导、
预算协商、执行收尾工具与逐 mutant 循环（baseline/槽/双腿）。自 runner.py
原行段物理迁移，逻辑逐语句等价。

**patch seam 纪律**：`_run_gut_on_project` 被测试钉在 `runner.*`（冷腿消费）
——`_run_cold_legs` 运行时经 runner 命名空间解析；自适应 timeout 全局
`_adaptive_timeout` 的消费方（`_run_single_mutant` / `_exec_finalize`）经
模块属性读取，保持「写入后同值可见」语义。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ..timing import project_relative
from . import beacon
from . import shadow
from . import shadowpool
from .diffengine import apply_timeout_streaks, make_entry, streak_for
from ..gutexec.engine import GlobalGodotGate
from .identity import INJECT_SCHEME, identity_pack
from .identity import identity_pack
from ..gutexec.engine import detect_binary_kind
from .ops import Mutant
from ..gutexec.engine import (
    forget_temp,
    godot_command,
    make_user_dir,
    mutant_env,
)
from ..gutexec.parse import (
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
    has_run_evidence,
)
from .ops import _apply_mutation, _collect_mutations
from .reporting import (_mutation_report, _record_invalid_mutants,
                        _run_error_result, _valid_mutants,
                        killed_by_certificate_rows,
                        reused_error_diff_killed_ids,
                        reused_nontermination_killed_ids)
from .planner import dry_run_estimate
from .progress import make_reporter
from ..gutexec.engine import register_temp
from ..gutexec.parse import GUT_SCRIPT_RES_PATH
from ..timing import suggested_action, suggested_action_kind
from .shadow import SlotProvisionError
from .reporting import _mutant_record
from .resume2 import ResumeStoreV2
from .scopemanifest import build_manifest
from . import killbail
from .stagetiming import StageClock
from ..timing import explicit_timing_meta, resolve_budget

_TIMEOUT_SCALE = 2.0
from .identity import killer_certificate, suspected_orphan
from .worker_channel import (WORKER_SCHEME, RouteDriftError,
                             build_worker_disclosure,
                             degraded_worker_disclosure, resolve_exec_scheme)

class _BaselineLaunchFailure(Exception):
    """baseline run 命中 godot 启动失败——mutant 数据不可信，run_mutation 层转中止契约。"""

    def __init__(self, tail: str):
        self.tail = tail
        super().__init__(tail[:200])


class _BaselineDirtyFailure(Exception):
    """SEE-1606 P2：`--break-on-baseline-failure` 下基线自带失败 → 中止。

    默认（开关关闭）不抛：继续跑变异批次，基线失败测试仅退出 kill 判定并
    在报告登记，对齐 Stryker `break-on-initial-test-failure=false`。
    """

    def __init__(self, names: list[str]):
        self.names = sorted(names)
        super().__init__(
            f"baseline has {len(self.names)} failing test(s)")



def _auto_scan_tests_glob(file_path: str, project_root: str,
                          select_mode: str = "full",
                          allow_renew: bool = True) -> str | None:
    """SPEC-001：目标 → 选面 glob（SEE-1581：运行时映射；full=显式全脸）。

    SEE-1581：自动选面唯一出处委托 _auto_scan_tests_glob_meta（运行时
    真值映射；A10 后静态强度选面已退役）。§SPEC-035/S4：run 侧调用点显式
    传 allow_renew=False（续新只在 prepare）。
    """
    from godot_qa_toolkit.mutation import runner as _r

    glob, _meta = _r._auto_scan_tests_glob_meta(file_path, project_root,
                                                select_mode=select_mode,
                                                allow_renew=allow_renew)
    return glob


def _resolve_auto_glob(tests_glob: str | None, file_path: str,
                       project_root: str,
                       selection_meta: dict,
                       select_mode: str = "full",
                       allow_renew: bool = True) -> tuple[str | None, dict]:
    """显式 `--tests` 直过（选测未发生，披露 meta 原样保留）；否则自动选测。

    §SPEC-613 判据唯一出处的守门形态：并行规划/串行门共用，禁止按 CLI
    参数推断选测是否发生。select_mode: line/fn/file（严格真值选面，不可用
    即 fail-loud）| full（显式审计全脸）。allow_renew=False（dry-run）抑制
    auto 续新（零 GUT），不可用映射仍 fail-loud（不静默全脸）。

    SEE-1587：显式 `--tests` 表示用户接管测试面——在 line/fn 模式下必须
    披露「未使用行级选面」（source=explicit_tests），不得静默。"""
    if tests_glob:
        if not selection_meta.get("source") \
                and str(select_mode).lower() in ("line", "fn"):
            selection_meta = {
                "source": "explicit_tests",
                "reason": "explicit --tests overrides line-level selection",
                "tests": [], "zero_ref": False, "mapping": None,
                "ambiguous_names": [],
            }
        # SEE-1717 §SPEC-013：显式测试面窄于目标位点的归因面时给精简
        # 警示（summary meta + 一行 stderr）；覆盖全部归因面/无映射时
        # 零键增量。不扩大用户的显式选择，纯咨询披露。
        if selection_meta.get("source") == "explicit_tests" \
                and str(select_mode).lower() in ("line", "fn"):
            from .testscan import explicit_face_warning
            warn = explicit_face_warning(str(project_root), file_path,
                                         str(tests_glob))
            if warn is not None:
                selection_meta["explicit_tests_narrower"] = warn
                print(
                    "mutation: explicit --tests face is narrower than the "
                    f"target's attribution face ({warn['selected_scripts']}"
                    f"/{warn['attribution_scripts']} scripts) — verdicts may "
                    "under-report kills", file=sys.stderr)
        return tests_glob, selection_meta
    from godot_qa_toolkit.mutation import runner as _r

    return _r._auto_scan_tests_glob_meta(file_path, project_root,
                                         select_mode=select_mode,
                                         allow_renew=allow_renew)


def _auto_scan_tests_glob_meta(file_path: str,
                               project_root: str,
                               select_mode: str = "full",
                               allow_renew: bool = True
                               ) -> tuple[str | None, dict]:
    """SEE-1581：选面改运行时真值映射（A09 后静态归属/静态选面零消费者）。

    - 新鲜映射（recipe_hash + 目标文件 sha256 绑定）→ 精确测试脚本集，
      tests_glob 指向选择目录（`.qa-cache/gqt-attr-select/<id>/`）；
    - 映射说零测试 → zero_ref=True（零引用短路以真值为准）；
    - fn/file 面：无映射 / 过期 / 歧义 → resolve_selection fail-loud 拒跑
      （唯 `--select full` 显式审计面 tests_glob=None，不再派生静态 glob）。
    allow_renew=False（SEE-1604 D2，dry-run）：仅抑制 auto 续新（零 GUT）；
    不可用映射仍 fail-loud（不静默全脸，既有契约不动）。
    meta 由调用方挂入 summary.test_selection（source/reason/mapping 披露）。
    """
    from .truth_select import MutationSelectionError, resolve_selection
    if (select_mode or "fn").lower() == "full":
        return None, {"source": "full_face", "reason": "explicit_full_face",
                      "tests": [], "zero_ref": False, "mapping": None,
                      "ambiguous_names": []}
    # Owner 定稿：映射不可用 → fail-loud 拒跑（全脸仅显式审计开关）。
    # dry-run 只关续新（renew=False），不改 fail-loud 语义。
    sel = resolve_selection(project_root, file_path, renew=allow_renew)
    meta = {"source": sel["source"], "reason": sel["reason"],
            "mapping": sel.get("mapping"), "tests": sel.get("tests", []),
            "zero_ref": sel.get("zero_ref", False),
            "ambiguous_names": sel.get("ambiguous_names", []),
            # SEE-1631 §SPEC-005：gherkin 臂命中披露（消费方式具名，
            # 选面可执行集保持 gut_full 口径不变）
            "gherkin": sel.get("gherkin")}
    if sel["source"] == "runtime_mapping" and not sel.get("zero_ref"):
        print(f"mutation: runtime-mapping selection for {file_path} -> "
              f"{len(sel['tests'])} test script(s)", file=sys.stderr)
    elif sel.get("zero_ref"):
        print(f"mutation: runtime mapping says no test touches {file_path}",
              file=sys.stderr)
    # fn/file 不可用即 fail-loud（上方 resolve_selection 已抛），无静默
    # 回退路径；explicit full 腿的 tests_glob=None 是显式审计语义
    return sel["tests_glob"], meta


def _exec_prep_results(path, project_root, original_src, mutants, executed_list,
                       reused, results_uncovered, scope_hashes, disclosures,
                       budget, store2, header_hash, retry_ids, total_sites) -> tuple:
    """复用/invalid/uncovered 记录重建 + manifest 索引层先行写（中断安全；
    worker 注入路径不写——父层合并后单点写，规避并发竞态）。
    返回 (results, invalid_count)。"""
    # 复用记录重建（全签名已验）——串行路径在此落报告面；worker 路径的
    # reused 为空（父层合并后单点注入，避免分片重复计数）。
    results = _rebuild_reused_records(reused, mutants, original_src)
    # _record_invalid_mutants 返回新列表——与 reused/uncovered 记录拼接而非覆盖。
    # O2：invalid_mutant（语法预检剔除）从未进入 GUT 执行——执行面以
    # _valid_mutants 过滤后的可执行集合为准。
    invalid_results, invalid_count = _record_invalid_mutants(
        original_src, executed_list, None)
    results = results + results_uncovered + invalid_results
    # O2 键在场性守卫：executed 只在【披露语义在场】时出现——在场时以
    # actually_executed 覆写计划面值（Revy 实机 20 vs mutants 19 口径漂移）。
    if "executed" in disclosures:
        disclosures["executed"] = len(_valid_mutants(original_src,
                                                     executed_list))
    if retry_ids is None:
        store2.write_manifest(header_hash, scope_hashes,
                              ResumeStoreV2._sha1_text(original_src),
                              project_relative(project_root, str(path)))
    return results, invalid_count


def _reuse_presence_disclosure(disclosures: "dict | None",
                               reused: dict) -> "dict | None":
    """SEE-1717 §SPEC-014：差分被评估时 resumed / killed_by_certificates
    恒在场（零复用 = 0/空列）；缺证书复用条数一并披露。返回需要并入
    disclosures 的增量片；未被评估返回 None。证书行与缺证书计数由
    reporting.killed_by_certificate_rows 单源拼装（T-3 合一）。"""
    if not ((disclosures or {}).get("diff_skipped") is not None):
        return None
    certs, omitted = killed_by_certificate_rows(reused)
    out: dict = {"resumed": len(reused) if reused else 0}
    out["killed_by_certificates"] = certs
    if omitted:
        out["killed_cert_omitted"] = omitted
    # R-11 余量：无证书的复用击杀条目在输出里分得出是不是报错差集击杀。
    ed_ids = reused_error_diff_killed_ids(reused)
    if ed_ids:
        out["reused_error_diff_killed"] = ed_ids
    # §SPEC-023(f)：无证书的复用击杀条目里「变异体导致不终止」的来源同样可分辨。
    nt_ids = reused_nontermination_killed_ids(reused)
    if nt_ids:
        out["reused_nontermination_killed"] = nt_ids
    return out


def _exec_finalize(path, results, raw_pairs, prior_entries, scope_hashes,
                   store2, timing_store, baseline_reused, baseline_elapsed,
                   timing_meta, reused, invalid_count, budget, scoped,
                   disclosures, slot_info, original_src, clock) -> dict:
    """D5 streak 落定（权威口径）：streak/pinned 转化 + 毒 run 修正——
    循环内乐观落盘已保证中断安全，毒窗口时改写条目为未递增 streak。"""
    from godot_qa_toolkit.mutation import runner as _r

    clock.add("baseline", baseline_elapsed)
    streaks = apply_timeout_streaks(raw_pairs, prior_entries, scope_hashes,
                                    time.time())
    results.extend(streaks.records)
    if streaks.suspended:
        for e in streaks.entries:
            store2.record_entry(e)
        print("mutation: timeout streak suspended: suspected infra run",
              file=sys.stderr)
    _record_timing_sample(timing_store, baseline_reused, baseline_elapsed,
                          timing_meta)
    # SEE-1717 §SPEC-014：差分复用被评估（diff_skipped 在场）时 resumed
    # 恒在场——零复用形态不再缺席；killed 证书随复用条目一并入披露。
    presence = _reuse_presence_disclosure(disclosures, reused)
    if presence is not None:
        disclosures.update(presence)
    diff_evaluated = presence is not None
    killed, survived, timeout_count, pinned_count, run_error_count, \
        suspect_count = _tally(results)
    return _mutation_report(str(path), killed, survived, timeout_count,
                            run_error_count, suspect_count,
                            pinned_count=pinned_count,
                            invalid_count=invalid_count,
                            budget=budget, results=results,
                            scoped=scoped, baseline_reused=baseline_reused,
                            timing_meta=timing_meta,
                            resumed=len(reused) if (reused or diff_evaluated)
                            else None,
                            disclosures=disclosures or None,
                            # §SPEC-020（K-R17）：pinned_count 取终态
                            # timeout_pinned 记录总数（streak 转化 ⊆ results
                            # 已被 _tally 计入；复用确认条目同样计入）——
                            # 串行与并行 summary 同面。
                            slot_info=slot_info, original_src=original_src,
                            adaptive_timeout_s=_r._adaptive_timeout,
                            stage_timings=clock.disclosure())


def _sm_inject(m, slot, target_rel, target_res, original_src, project_root,
               path, auto_name, direct_scripts: list[str] | None = None,
               baseline_failures: set[str] | None = None,
               bail_enabled: bool = True,
               red_pairs: list[tuple[str, str]] | None = None) -> tuple:
    """mutant 注入影子槽（临时文件 + os.replace，引擎启动前落盘）+ beacon/
    直驱配置与进程 env 准备。返回 (mutated_src, cfg_path, user_dir)。

    direct_scripts 在场（SEE-1606 §SPEC-P3 路线 B）= cold 一次性直驱宿主：
    cfg 换 directdrive.write_direct_cfg（含脚本清单 + baseline 失败名），
    宿主 .gd 由调用方经 directdrive.host_script_res 取。"""
    mutated_src = _apply_mutation(original_src, m)
    if target_res == "":
        target_res = _res_path_of(str(path), str(Path(project_root)))
    if target_rel == "":
        target_rel = project_relative(project_root, str(path))
    try:
        mutant_sha = shadow.inject_mutant(slot.root, target_rel, mutated_src)
    except (OSError, SlotProvisionError) as e:
        return _mutant_record(
            m, "run_error",
            f"disk injection failed for {target_res}: {e}",
            src=original_src), None, None
    if direct_scripts is not None:
        from godot_qa_toolkit.mutation import runner as _runner_mod
        from . import directdrive
        # SEE-1610 §SPEC-IMPL：test 级 allowlist 从 runner per-run 上下文
        # 取（_ACTIVE_ALLOW_TESTS；beacon 兜底腿不下发——宿主无该原语）。
        allow = getattr(_runner_mod, "_ACTIVE_ALLOW_TESTS", None)
        # §SPEC-032/D13（Leader 修正）：skip 对脚本身份映射到 wrapper
        # 完整路径（collector 只见 wrapper；basename 相同的另一个目录
        # 同名脚本不会被误跳——D10 语义保持）
        from pathlib import Path as _P
        wrapper_by_base = {_P(w).name: w for w in (direct_scripts or [])}
        skip_pairs = []
        for scr, nm in (red_pairs or []):
            skip_pairs.append((wrapper_by_base.get(_P(scr).name, scr), nm))
        cfg_path = directdrive.write_direct_cfg(
            slot.root, target_res, mutant_sha, auto_name, direct_scripts,
            sorted(baseline_failures or ()), bail_enabled=bail_enabled,
            skip_red_tests=skip_pairs, allow_tests=allow)
    else:
        cfg_path = beacon.write_beacon_cfg(slot.root, target_res, mutant_sha,
                                           auto_name)
    register_temp(cfg_path)
    from godot_qa_toolkit.mutation import runner as _r

    # §SPEC-019：make_user_dir 具名失败时显式摘除已登记的 cfg 临时文件
    # （不依赖 atexit 兜底），异常原样上抛转中止契约（不标 slot 语义）。
    try:
        user_dir = _r.make_user_dir()
    except BaseException:
        try:
            Path(cfg_path).unlink(missing_ok=True)
        finally:
            _r.forget_temp(cfg_path)
        raise
    env_extra, _ = mutant_env(str(cfg_path), user_dir)
    return mutated_src, cfg_path, user_dir


def _sm_classify(m, rc, tail, baseline_failures, baseline_dirty, original_src,
                 ownership_fn, project_root) -> dict:
    """beacon 四级失败分类 + kill 判定 + L4 GUT 运行证据门 + killed 证书。"""
    # SEE-1615 §SPEC-HANG：宿主具名 marker 优先于一切判定——脚本清单不可
    # 加载 / 宿主等待超界 → 具名 run_error（不得被误判 killed/survived）。
    bad = killbail.parse_scripts_fail_marker(tail or "")
    if bad is not None:
        return _mutant_record(
            m, "run_error",
            f"direct_scripts_unloadable: {bad['path']} — host fail-fast "
            f"before execution", src=original_src)
    hung = killbail.parse_host_hung_marker(tail or "")
    if hung is not None:
        # SEE-1728 §SPEC-020（K-3）：宿主不终止归 timeout 档（九态映射：
        # 死循环超时记 timeout / timeout_pinned，启动/自检/注入的环境失败
        # 才记 run_error）——不再记 run_error（run_error 每轮重跑且卡 ok 门）。
        return _mutant_record(
            m, "timeout",
            f"host_hung: direct-drive wait exceeded {hung['waited_ms']}ms "
            f"at scripts {hung['scripts_run']}/{hung['scripts_total']}",
            src=original_src)
    # 四级 beacon 失败分类：load-null/parse → invalid_mutant；
    # 哈希不符/实例不同源/基础设施 → run_error（§SPEC-003）。
    beacon_verdict = beacon.classify_beacon_failure(rc, tail)
    if beacon_verdict is not None:
        return _mutant_record(
            m, beacon_verdict,
            f"beacon failed ({beacon_verdict}): {tail.strip()[:200]}",
            src=original_src)
    # classify 保持 5 参签名（interrupt 令牌测试以同签名 fake 替换）；
    # line_text 统一在消费侧补——所有 verdict 记录同构（SEE-1416）。
    from godot_qa_toolkit.mutation import runner as _r

    verdict = _r._classify_mutant_run(m, rc, tail, baseline_failures,
                                      baseline_dirty)
    verdict = {**verdict, "line_text": _r.line_text_of(original_src, m.line)}
    # L4 GUT 运行证据门：无运行流不得 killed/survived（§SPEC-003）。
    # CR-H3：匹配必须先剥 ANSI——GUT 的测试行带颜色前缀，全绿腿只打
    # 「N/N passed.」，未剥色时真实跑过的腿会被当成没有运行流（与
    # gutrun 侧 `has_run_evidence` 同一判据单源；证据判据本体不变）。
    if verdict["verdict"] in ("killed", "survived") \
            and not has_run_evidence(tail):
        return _mutant_record(
            m, "run_error",
            f"no GUT run stream evidence for "
            f"{m.kind} {m.original}→{m.mutated} — engine output "
            f"lacks test-run markers: {tail.strip()[:200]}",
            src=original_src)
    # §SPEC-018（工作项 J）：报错差集击杀——与失败测试名差集**并列**的
    # 击杀来源。基线报错集不可得 → 退回现行判定并具名披露（不默认基线
    # 无报错）；差集非空且能归属到测试 → killed（survived 改判，killed
    # 断言击杀不动）；归属不到测试的报错只披露、不计击杀。
    verdict = _apply_error_diff_kill(verdict, m, tail, ownership_fn,
                                     project_root)
    _attach_killed_certificate(verdict, tail, baseline_failures,
                               ownership_fn, project_root)
    # SEE-1606 §SPEC-P3：早停 marker → 机器可读披露（宿主在首个新增失败
    # 处中断后续脚本；verdict 判定仍由差集语义完成，marker 只作披露）。
    bail_info = killbail.parse_bail_marker(tail)
    if bail_info is not None:
        verdict = {**verdict, "kill_bail_info": bail_info}
        print(f"mutation: kill-bail scripts="
              f"{bail_info['scripts_run']}/{bail_info['scripts_total']} "
              f"new_fail={bail_info['new_failure']}", file=sys.stderr)
    # §SPEC-P2-R1：红测试物理跳过 → 空差集即真实存活（干净批次），不再落
    # suspect 档；跳过标记/名单随 verdict 透出供机器核验（红名不在流中）。
    skip_red = killbail.parse_skip_red_marker(tail)
    if skip_red is not None:
        verdict = {**verdict, "skip_red": skip_red}
        if verdict["verdict"] == "suspect":
            verdict["verdict"] = "survived"
            verdict["reason"] = (
                f"{verdict['reason']} — baseline red tests physically "
                "skipped (clean batch)")
        print(f"mutation: baseline skip-red marked="
              f"{skip_red['marked']}/{skip_red['requested']}", file=sys.stderr)
    # SEE-1610 §SPEC-JSON/D2：test_face 披露（kept/removed/whole_script_fallback）。
    # 过滤启用但宿主未及打点（timeout/run_error 类）→ marker_missing 兜底键，
    # 保证所有 verdict 档机器落点在场且可对账。
    test_face = killbail.parse_test_face_marker(tail)
    if test_face is not None:
        verdict = {**verdict, "test_face": test_face}
        print(f"mutation: test-face kept={test_face['kept']} "
              f"removed={test_face['removed']} "
              f"whole={test_face['whole_script_fallback']}", file=sys.stderr)
    elif getattr(_runner_mod_allow(), "_ACTIVE_ALLOW_TESTS", None):
        verdict = {**verdict, "test_face": {
            "requested": None, "kept": None, "removed": None,
            "whole_script_fallback": None, "marker_missing": True}}
    return verdict


def _runner_mod_allow():
    from godot_qa_toolkit.mutation import runner as _r
    return _r


def _res_path_of(file_path: str, project_root: str) -> str:
    real = Path(file_path).resolve().as_posix()
    root = Path(project_root).resolve().as_posix()
    rel = real[len(root):].lstrip("/") if real.startswith(root) \
        else Path(file_path).name
    return "res://" + rel


def adaptive_timeout_for(baseline_elapsed: float, timeout_s: int,
                         factor: float | None = None) -> int:
    """§SPEC-1420-02：adaptive = max(timeout_s, baseline×F+1)。

    factor None → 模块默认 _TIMEOUT_SCALE（2.0，L5 定案"默认不动"）；
    显式 factor 只放大不收紧（低于显式 timeout 的派生值被显式值覆盖）。
    """
    k = _TIMEOUT_SCALE if factor is None else float(factor)
    return max(timeout_s, int(baseline_elapsed * k) + 1)


def _tally(results: list[dict]) -> tuple[int, int, int, int, int, int]:
    """results（含复用/invalid/streak 终态记录）→ 六档计数。

    timeout_pinned 档（K-R17）：串行直调路径的复用确认条目经
    `_rebuild_reused_records` 进 results——必须计入（与并行分片路径
    同面）；修前五档没有该键，串行 summary 的 timeout_pinned 恒缺席。"""
    tally = {"killed": 0, "survived": 0, "timeout": 0, "timeout_pinned": 0,
             "run_error": 0, "suspect": 0}
    for r in results:
        if r["verdict"] in tally:
            tally[r["verdict"]] += 1
    return (tally["killed"], tally["survived"], tally["timeout"],
            tally["timeout_pinned"], tally["run_error"], tally["suspect"])


def _record_timing_sample(timing_store, baseline_reused: bool,
                          baseline_elapsed: float, timing_meta: dict) -> None:
    """baseline 永远实测——只有亲自跑过 baseline 才采样（worker 不重复计数）。
    报告字段反映本轮采样后的 store 状态（samples_n/baseline_p90 为观察字段）。"""
    if timing_store is None or baseline_reused:
        return
    timing_store.record(baseline_elapsed)
    fresh = timing_store.read()
    if fresh:
        timing_meta["samples_n"] = fresh["samples_n"]
        timing_meta["baseline_p90"] = fresh["p90"]


def _negotiate_budget(timing_store, timeout_s: int,
                      precomputed_baseline: dict | None
                      ) -> tuple[int, dict]:
    """SEE-1356 L1 (§SPEC-L1-01)：预算协商。缓存只喂预算锚——baseline 永远
    实测（判定语义）；worker 分片（precomputed_baseline 携带者）跳过
    store 读写（executor 单进程拥有协商与采样）。"""
    timing_meta = explicit_timing_meta()
    if timing_store is None or precomputed_baseline is not None:
        return timeout_s, timing_meta
    hist = timing_store.read()
    anchor = hist["last"] if hist else None
    effective_timeout, timing_meta["timing_source"] = resolve_budget(
        timeout_s, anchor)
    timing_meta["samples_n"] = hist["samples_n"] if hist else 0
    timing_meta["baseline_p90"] = hist["p90"] if hist else None
    return effective_timeout, timing_meta


def _rebuild_reused_records(reused: dict, mutants: list,
                            original_src: str) -> list[dict]:
    """复用条目 → 报告记录重建（全签名已在 plan 阶段验证）。
    SEE-1667 R-BUG-3：复用 killed 条目带回 killed_by 证书（与实时
    通道同构——证书随存储条目落盘，复用轮判定与披露同形）。"""
    by_id_all = {m.stable_id: m for m in mutants}
    results: list[dict] = []
    for sid, entry in reused.items():
        m = by_id_all.get(sid)
        if m is not None:
            rec = _mutant_record(m, entry["verdict"],
                                 entry.get("reason", ""),
                                 src=original_src)
            if entry.get("killed_by") is not None:
                rec["killed_by"] = entry["killed_by"]
            results.append(rec)
    return results


def _orphan_disclosure(project_root: str, target_res: str) -> bool:
    """unreachable 不进 verdict、不 skip——静态零引用只做疑似孤儿披露。"""
    try:
        return suspected_orphan(project_root, target_res)
    except OSError as e:
        print(f"orphan scan failed for {target_res}: {e}", file=sys.stderr)
        return False


_ERROR_DIFF_DISCLOSED = False


def reset_error_diff_disclosure() -> None:
    """每次 run 从零（CR-L：同进程多次 run 不得沿用上一次的已披露态——
    第二个 run 的不可得披露会被上一 run 的旗标静默吞掉）。"""
    global _ERROR_DIFF_DISCLOSED
    _ERROR_DIFF_DISCLOSED = False


def _resolve_owner(ownership_fn, m=None):
    """归属函数解析（两态）：冷通道 `ownership_fn()`；worker 通道
    `ownership_fn(m)`——形态差异由本原语吸收，调用方零分支。"""
    if ownership_fn is None:
        return None
    try:
        return ownership_fn()
    except TypeError:
        return ownership_fn(m)


def apply_error_diff_kill_for_leg(verdict, m, leg, ownership_fn,
                                  project_root) -> dict:
    """§SPEC-018（J-R2）：worker 腿形态的并列判定入口（记录来自
    leg.gut_errors；基线集= runner 全局/ownership 随图，见
    _apply_error_diff_kill 的解析链）。"""
    return _apply_error_diff_kill(
        verdict, m, "", ownership_fn, project_root,
        mutant_recs=[e for e in (getattr(leg, "gut_errors", None) or [])
                     if e is not None])


def _apply_error_diff_kill(verdict: dict, m, tail: str, ownership_fn,
                           project_root: str,
                           mutant_recs: "list[dict] | None" = None) -> dict:
    """§SPEC-018（工作项 J）：报错差集并列判定（只增击杀来源，不放宽
    任何现有判定）。基线报错集不可得 → 退回现行判定并具名披露（一次）；
    差集非空且能归属到测试 → survived 改判 killed（killed 断言击杀不动）；
    差集非空但归属不到测试 → 只披露 handled_errors、不计击杀。"""
    global _ERROR_DIFF_DISCLOSED
    from . import runner as _runner
    from .error_diff import (error_diff_keys, normalize_gut_error,
                             owner_script_of, owner_test_of)
    from .identity import killer_certificate
    from .killbail import parse_gut_errors_marker

    if verdict["verdict"] not in ("survived", "killed"):
        return verdict
    if mutant_recs is None:
        # 冷通道：宿主单行 marker（tail）；worker 通道直接传 leg 记录。
        mutant_recs = [r for r in (parse_gut_errors_marker(tail) or [])
                       if r is not None]
    # 基线报错集解析链（§SPEC-018）：cold 源实测（runner 全局）→
    # 地图源随图（ownership 的 gut_errors 键集，随图新鲜度校验）→
    # 都不可得 → 退回现行判定并具名披露。
    baseline = getattr(_runner, "_BASELINE_GUT_ERRORS", None)
    if baseline is None and ownership_fn is not None:
        _owner = _resolve_owner(ownership_fn, m)
        baseline = getattr(_owner, "baseline_gut_error_keys", None)
    diff = error_diff_keys(mutant_recs, baseline)
    if diff is None:
        verdict = {**verdict, "error_diff": "unavailable"}
        if not _ERROR_DIFF_DISCLOSED:
            print("mutation: error-diff kill source unavailable "
                  "(no baseline error set for this source) — falling "
                  "back to failure-name diff", file=sys.stderr)
            _ERROR_DIFF_DISCLOSED = True
        return verdict
    verdict = _apply_survived_error_kill(verdict, mutant_recs, diff)
    verdict = _certify_error_diff_kills(verdict, mutant_recs, diff,
                                        ownership_fn, project_root, m)
    return verdict


def _apply_survived_error_kill(verdict, mutant_recs, diff) -> dict:
    """survived → killed 改判（差集可归属测试）；否则披露 handled_errors。"""
    attributable = _attributable_error_diff(mutant_recs, diff)
    if verdict["verdict"] == "survived":
        if attributable:
            return {**verdict, "verdict": "killed",
                    "killed_by_error_diff": True}
        if diff:
            return {**verdict,
                    "handled_errors": _unattributable_errors(
                        mutant_recs, diff)}
    return verdict


def _certify_error_diff_kills(verdict, mutant_recs, diff, ownership_fn,
                              project_root, m=None) -> dict:
    """报错差集击杀的证书附挂（killer-cert/3 同校验）。"""
    attributable = _attributable_error_diff(mutant_recs, diff)
    if not (verdict.get("killed_by_error_diff") and ownership_fn is not None):
        return verdict
    owner = _resolve_owner(ownership_fn, m)
    if owner is None:
        return verdict
    names = {t for (_rk, t) in attributable}
    cert = _certify_error_diff(names, mutant_recs, owner, project_root)
    if cert:
        verdict = {**verdict, "killed_by": cert}
    return verdict


def _attributable_error_diff(mutant_recs, diff) -> "set[tuple[str, str]]":
    """差集中能归属到测试的 (键, 归一化测试名) 对。"""
    from .error_diff import normalize_gut_error, owner_test_of
    return {(rk, t) for r, t in ((r, owner_test_of(r))
                                 for r in mutant_recs)
            for rk in [normalize_gut_error(r)]
            if t and rk and rk in diff}


def _unattributable_errors(mutant_recs, diff) -> "list[dict]":
    """差集中归属不到测试的原始记录（披露面，不计击杀）。"""
    from .error_diff import normalize_gut_error
    return [r for r, rk in ((r, normalize_gut_error(r))
                            for r in mutant_recs) if rk in diff]


def _certify_error_diff(names: "set[str]", mutant_recs, owner,
                        project_root: str) -> "list[dict] | None":
    """报错差集击杀的证书（killer-cert/3 同校验；None = 归属不确定，
    fail-safe 重跑）。"""
    from .error_diff import owner_script_of, owner_test_of
    from .identity import killer_certificate
    script_by_name = {t: sc
                      for t, sc in ((owner_test_of(r),
                                     owner_script_of(r))
                                    for r in mutant_recs)
                      if t and sc}
    return killer_certificate(names, owner, project_root,
                              ownership_source="runtime_error_diff",
                              script_by_name=script_by_name)



def _attach_killed_certificate(verdict: dict, tail: str,
                               baseline_failures: set[str], ownership_fn,
                               project_root: str) -> None:
    """killed 证书附挂（SEE-1581）：完整失败集 + 运行时归属。

    归属/闭包不确定（owner=None）→ 不附证书 → 下轮保守重跑；fail-safe
    只偏向重跑。"""
    if verdict["verdict"] != "killed" or ownership_fn is None:
        return
    owner = ownership_fn()
    if owner is None:
        return
    new_failures = _parse_failing_tests(tail) - baseline_failures
    # SEE-1728 I：运行流脚本头 → 归一化名映射（重名时按「脚本+测试名」
    # 归属；只剩 Run Summary、拿不到脚本头时维持不签发）。
    from .identity import normalize_test_name
    try:
        from ..gutexec.parse import parse_failures_with_scripts
        pairs = parse_failures_with_scripts(tail)
    except Exception:  # noqa: BLE001 — 解析失败即无脚本头（fail-safe 不变）
        pairs = set()
    script_by_name: dict[str, str] = {}
    for script, name in pairs:
        if script and script != "*":
            script_by_name[normalize_test_name(name)] = script
    disclose: "list[tuple[str, str]]" = []
    cert = killer_certificate(
        new_failures, owner, project_root,
        ownership_source=getattr(owner, "source", "runtime_mapping"),
        script_by_name=script_by_name, disclose=disclose)
    # 顺手披露（SEE-1728 I）：签不出来时点名哪个测试、卡在哪一步；
    # 只披露、不改判定。
    for _name, _step in disclose:
        print(f"mutation: killer certificate unsigned for {_name}: {_step}",
              file=sys.stderr)
    # §SPEC-018（J）：报错差集击杀时 killed_by 已由报错证书占用——失败名
    # 差集为空的证书（[]）不得覆盖它；有失败名证书时以失败名为准（并列
    # 来源里断言击杀的归因更具体）。
    if cert:
        verdict["killed_by"] = cert


def _caliper_lines(mutants: list, select_ids: "list[str] | None",
                   select_lines: "list[int] | set[int] | None") -> set[int]:
    """卡尺选中位点的实际行集合（--mutation id 先解析到行；--lines 求交）。

    未命中任何位点的请求（stale id / 越界行）不在此处失败——交由
    planner._plan_selection 的显式错误契约统一收口（单一失败出处）。"""
    if select_ids:
        wanted = set(select_ids)
        return {m.line for m in mutants if m.stable_id in wanted}
    lines = {int(l) for l in (select_lines or [])}
    return {m.line for m in mutants if m.line in lines}


def _loop_slot(project_root, path, kind, identity, tests_glob,
               worker_channel, targeted_only, clock) -> tuple:
    """身份包/影子槽获取/路由解析与机制披露。返回 (slot, idpack, auto_name,
    target_rel, target_res, exec_scheme, slot_info, t_slot)。"""
    # patch seam：resolve_exec_scheme / time 被测试钉在 runner.*（原闭包经
    # run_measurement/run_mutation 模块全局解析）——运行时经 runner 命名
    # 空间解析，补丁点调用链不变。
    from godot_qa_toolkit.mutation import runner as _r

    # SEE-1606 §SPEC-P1：权威 scheme 比对前置于取槽——漂移具名失败时零槽
    # 写入；identity 缺权威 scheme（None 首解析形态）跳过比对（本次解析
    # 即权威），稳定路径行为不变。
    authoritative = identity.get("exec_scheme") \
        if isinstance(identity, dict) else None
    idpack = identity if identity is not None else \
        identity_pack(project_root, kind)
    target_rel = project_relative(project_root, str(path))
    target_res = _res_path_of(str(path), str(Path(project_root)))
    auto_name = beacon.autoload_name_for(project_root, target_res)
    t_slot = _r.time.monotonic()
    # R-DW6 默认启用实测轮：身份与执行同源解析——store file_key 与实际
    # 执行通道一致，杜绝 scheme 漂移性 store-miss。
    with clock.stage("route_scan"):
        exec_scheme_resolved, route_resolved = _r.resolve_exec_scheme(
            project_root, target_res, worker_channel)
        if authoritative is not None \
                and authoritative != exec_scheme_resolved:
            raise RouteDriftError(target_res, str(authoritative),
                                  str(exec_scheme_resolved), "loop_slot")
    with clock.stage("farm_provision"):
        slot = shadowpool.acquire_slot(
            project_root, kind, [target_rel],
            idpack.get("boot_wiring_hash", ""),
            targeted_only=targeted_only,
            required_globs=[tests_glob] if tests_glob else None)
    slot_info: dict = {}
    slot_info["exec_scheme"] = exec_scheme_resolved
    slot_info["worker_channel"] = build_worker_disclosure(
        project_root, target_res, worker_channel, exec_scheme_resolved,
        route_resolved)
    slot_info["farm"] = dict(getattr(slot, "farm", {}) or {})
    return (slot, idpack, auto_name, target_rel, target_res,
            exec_scheme_resolved, slot_info, t_slot)
