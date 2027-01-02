"""mutation impl 编排支撑（SEE-1754 Tidy 自 executor 零行为搬入，同 SEE-1594 BTIDY 先例）：零引用门/单文件串行门/impl 快路径、settled 结果构造与结果注入簇、分片构建与诊断合并。经 executor 重导出保持原引用面与 monkeypatch 缝；回引 executor 命名空间时用函数级导入（仓内既有惯用法）。"""

from __future__ import annotations

from godot_qa_toolkit.grammar_override import GrammarDriftError
from godot_qa_toolkit.coverlink import (COVERAGE_PREFILTER_MISS_STATES,
                        COVERAGE_PREFILTER_SOURCES, MAP_PATH_UNRESOLVED,
                        coverage_prefilter_summary, selection_map_path)
from godot_qa_toolkit.mutation.prefilter import apply_coverage_prefilter
from godot_qa_toolkit.mutation.runner import (_auto_scan_tests_glob_meta, _resolve_auto_glob,
                     _res_path_of, DEFAULT_BASELINE_DIRTY_TRIGGER,
                     run_mutation)
from pathlib import Path
from godot_qa_toolkit.mutation.shadow import qa_disk_bytes
from godot_qa_toolkit.stagetiming import (StageClock, merge_execution_stages,
                          reconcile,
                          self_rss_peak_mb)
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.reporting import (SURVIVOR_DETAIL_KEYS, SURVIVORS_CAP, _mutant_record,
                        _valid_mutants, reused_nontermination_killed_ids)
# SEE-1770 §SPEC-003：seam 二选一——改绑 planner 侧适配器（唯一活适配器）。
from godot_qa_toolkit.mutation.planner import _apply_coverage_prefilter  # noqa: F401 — patch 缝
from godot_qa_toolkit.mutation.planning import (  # noqa: F401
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
from godot_qa_toolkit.source_io import anchor_targets_to_project_root
from godot_qa_toolkit.mutation.identity import certificate_valid, identity_pack
from godot_qa_toolkit.mutation.progress import new_run_id
import sys
from godot_qa_toolkit.mutation.diffengine import budget_on_retry, plan_diff, untouched_ranges


def _detect_binary_kind() -> str:
    from godot_qa_toolkit.gutexec.engine import detect_binary_kind
    return detect_binary_kind()


def _group_by_file(files: list[str]) -> list[str]:
    if len(set(files)) != len(files):
        raise ValueError(
            "duplicate mutation target files are forbidden — repeated CLI "
            f"paths of one file would race deduplication: {files}")
    return list(dict.fromkeys(files))


def _guard_baseline(root: str, project_root: str) -> tuple[bool, str]:
    """SEE-1571 §SPEC-507 §4：baseline 执行根双绑定（缺证 = 守卫不激活
    并披露；失配时调用方必须保持 baseline 计数 0 并走 MUST_REBUILD）。"""
    from godot_qa_toolkit.gutexec import _prewarm as prewarm_proof
    ok, reason = prewarm_proof.guard_baseline_root(root, project_root)
    if ok and reason.startswith("guard inactive"):
        print(f"mutation: baseline double-binding inactive ({reason})",
              file=sys.stderr)
    return ok, reason


def _impl_prep(files, project_root, binary_kind, clock, knob_state) -> tuple:
    """入口归一：§SPEC-610 相对目标锚定 + 身份包 + 时钟/旋钮态（调用方
    传入优先，缺省兜底）。"""
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    files = anchor_targets_to_project_root(_group_by_file(files),
                                           project_root)
    kind = binary_kind or executor._detect_binary_kind()
    # SEE-1623 H2：编排层占位身份不声称权威 scheme——缺省 cold 值在
    # dry-run 直通权威比对门（worker 默认启用下假性 route_drift，只读
    # 预览被拦）。None = 未解析；planning/core 首次解析即权威。
    identity = executor.identity_pack(project_root, kind, exec_scheme=None)
    clock = clock or StageClock()
    knob_state = knob_state if knob_state is not None else {}
    return files, kind, identity, clock, knob_state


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
    from godot_qa_toolkit.mutation.planner import load_time_disclosure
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
    from godot_qa_toolkit.gutexec.parse import parse_failures_with_scripts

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
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    # A19（SEE-1594 S5）：baseline 共享判定必须使用实际生效的 select_mode
    # （缺省 full 会把自动选面 glob 判成 None → 多文件 baseline 不共享 →
    # chunk 退串行）。
    # SEE-1631 §SPEC-020：判定基线单一真源——默认读 map verdict 表合成
    # 快照（零冷启动）；`GQT_MUTATION_BASELINE_SOURCE=cold` 显式回退旧
    # 冷启动路径。map 缺失/过期/与树不一致 → BaselineSourceError 具名
    # fail-loud（不静默退化全脸）。
    from godot_qa_toolkit.attrmap.verdict_source import baseline_source
    from godot_qa_toolkit.mutation.runner import _synthesized_map_baseline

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
            from godot_qa_toolkit.attrmap.verdict_source import map_baseline_snapshots

            baselines, _ = map_baseline_snapshots(
                files, project_root, None, select_mode=select_mode)
        if not baselines:
            from godot_qa_toolkit.attrmap.verdict_source import map_baseline_snapshots
            baselines, _ = map_baseline_snapshots(
                files, project_root, tests_glob, select_mode=select_mode)
        baseline_failures = {}
        # §SPEC-027/D7（R4）：map 源 chunk 基线同步填充脚本限定红集合
        # （runner._BASELINE_RED_MAP）——worker 腿 skip_red_tests 与
        # 同名豁免判定都消费它；此前只有 _loop_baseline 实测路径填充，
        # worker 分支红测不跳过 → 红测失败被计 kill（canary 兜底整批
        # 作废）。合成 tail 带 res:// 脚本头，qualified 解析逐位可用。
        from godot_qa_toolkit.mutation import runner as _runner_mod
        _runner_mod._BASELINE_RED_MAP |= _red_map_from_snapshots(baselines)
        print("mutation: verdict baseline sourced from attribution map "
              "(§SPEC-020; cold start skipped)", file=sys.stderr)
    else:
        print("mutation: verdict baseline via legacy cold start "
              "(GQT_MUTATION_BASELINE_SOURCE=cold, disclosed)",
              file=sys.stderr)
        baselines, baseline_failures = executor._precompute_baselines(
            files, project_root, timeout_s, tests_glob, clock=clock,
            knob_state=knob_state, select_mode=select_mode)
    run_id = new_run_id()
    chunks: list[dict] = []
    settled: list[dict] = []
    v2ctx: dict = {}
    for f in files:
        file_chunks, file_ctx, file_settled = executor._plan_file_chunks(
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
    from godot_qa_toolkit.mutation import hang_registry as _hang_reg
    from godot_qa_toolkit.attrmap.face_events import current_events
    for chunk in chunks:
        chunk["break_on_baseline_failure"] = break_on_baseline_failure
        chunk["baseline_break_trigger"] = baseline_break_trigger
        # §SPEC-023(c)：分片子进程沿用父层的运行号写同一张卡住登记表。
        chunk["hang_run_id"] = _hang_reg.run_id()
        chunk["kill_bail"] = kill_bail
        # SEE-1726 MEDIUM-1：changed-first run-local 事件快照显式随分片穿线
        # （spawn/forkserver 子进程模块全局为空，不能靠继承）。
        chunk["changed_events"] = current_events()
    # SEE-1773 A3 返修1：旗标开关随每个分片显式穿透到 worker——
    # spawn/forkserver 子进程的 run_switches 会话槽为空且 env 已不写，
    # 不能靠 fork 继承（worker 内建图/续新消费点 truth_select 读开关）。
    _stamp_worker_switches(chunks)
    # SEE-1836-s3 §SPEC-010：godot_bin 会话槽同款盖章（单源
    # merging.stamp_godot_bin，与 caliper._chunk_payloads 共用）。
    from godot_qa_toolkit.mutation.merging import stamp_godot_bin
    stamp_godot_bin(chunks)
    return chunks, settled, v2ctx


def _stamp_worker_switches(chunks: list) -> None:
    """把当前 run 的会话槽快照盖章进每个分片 payload（单点盖章，与
    SEE-1606 P2/P3 的开关穿透同款）。"""
    from godot_qa_toolkit.run_switches import get_active_switches
    switches = get_active_switches()
    for chunk in chunks:
        chunk["run_switches"] = switches


def _gate_collect_total(files: list[str], budget: int) -> int:
    """门内位点收集：目标缺失与串行路径同款 FileNotFoundError；收集异常
    交给 _build_chunks 定终态（返回 -1，error 契约）。"""
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    if not Path(files[0]).is_file():
        raise FileNotFoundError(f"mutation target not found: {files[0]}")
    try:
        src = open(files[0], encoding="utf-8").read()
        return min(len(executor._collect_mutations(src, files[0])), budget)
    except GrammarDriftError:
        # SEE-1769 ①e-2：漂移不吞成收集失败 -1——具名上抛
        raise
    except Exception:
        return -1


def _zero_ref_terminal(file: str, total: int,
                       selection_meta: dict) -> dict | None:
    """SEE-1581：仅当新鲜映射明确判零测试（zero_ref）才短路。

    None 不再是零引用判据——无新鲜映射时 resolve_selection fail-loud；
    仅 `--select full` 显式审计面才以 None 继续。"""
    if total <= 0 or not selection_meta.get("zero_ref"):
        return None
    from godot_qa_toolkit.mutation.testscan import disclose_zero_ref, selection_disclosure, \
        zero_ref_short_circuit_result
    disclose_zero_ref(file)
    result = zero_ref_short_circuit_result(file)
    # 双披露与常规轮同源：`summary.zero_ref_short_circuit` 之外，
    # `test_selection.zero_ref` 及来源继续在场（L2 键名一致性）。
    result["summary"].update(selection_disclosure(selection_meta))
    result["summary"]["selection_mode"] = selection_meta.get(
        "selection_mode") or "line"
    return {"tool": "mutation", "ok": True, "jobs": 1, "results": [result]}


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
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    from godot_qa_toolkit.mutation.executor import _gate_serial_dispatch, _gate_zero_ref
    total = executor._gate_collect_total(files, budget)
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
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    selection_meta: dict = {}
    if len(files) == 1:
        with clock.stage("planning"):
            ret, tests_glob, selection_meta = executor._single_file_serial_gate(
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


def _dry_run_list(files, project_root, budget, timeout_s, tests_glob,
                  binary_kind, mutation_warning, timeout_factor,
                  reuse_coverage, identity, worker_channel=None,
                  select_mode: str = "full",
                  jobs: int | None = None,
                  precomputed_plan: "dict | None" = None) -> dict:
    """多文件 dry-run 清点（零 GUT/零预热/零 baseline）。precomputed_plan
    仅单文件链路下发（plan 逐文件输入不同，多文件各自现算——①g）。"""
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.run_mutation 打替身
    results = [
        executor.run_mutation(f, project_root, budget=budget,
                              timeout_s=timeout_s,
                     dry_run=True, tests_glob=tests_glob,
                     binary_kind=binary_kind,
                     mutation_warning=mutation_warning,
                     timeout_factor=timeout_factor,
                     reuse_coverage=reuse_coverage, identity=identity,
                     precomputed_plan=precomputed_plan,
                     worker_channel=worker_channel, select_mode=select_mode,
                     jobs=jobs)
        for f in files
    ]
    for result in results:
        result["summary"].setdefault("jobs", 1)
    return {"tool": "mutation", "ok": all(r["ok"] for r in results),
            "jobs": 1, "results": results}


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
                      jobs: int | None = None,
                      precomputed_plan: "dict | None" = None) -> dict:
    """--jobs 1 单文件串行快路径（SEE-1413；形态与串行路径一致 jobs=1）。
    SEE-1610 D3：补传 mutate_all（此前静默丢弃 → 差分复用照旧）。"""
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.run_mutation 打替身
    r = executor.run_mutation(f, project_root, budget=budget, timeout_s=timeout_s,
                     dry_run=dry_run, tests_glob=tests_glob,
                     binary_kind=binary_kind, timing_store=timing_store,
                     mutation_warning=mutation_warning,
                     timeout_factor=timeout_factor,
                     reuse_coverage=reuse_coverage, identity=identity,
                     worker_channel=worker_channel, select_mode=select_mode,
                     break_on_baseline_failure=break_on_baseline_failure,
                     baseline_break_trigger=baseline_break_trigger,
                     kill_bail=kill_bail, mutate_all=mutate_all, jobs=jobs,
                     precomputed_plan=precomputed_plan)
    r["summary"].setdefault("jobs", 1)
    return {"tool": "mutation", "ok": r["ok"], "jobs": 1, "results": [r]}


def _impl_fast_path(files, project_root, budget, timeout_s, dry_run,
                    tests_glob, binary_kind, timing_store, mutation_warning,
                    timeout_factor, reuse_coverage, identity,
                    worker_channel, select_mode, jobs,
                    break_on_baseline_failure: bool = False,
                    baseline_break_trigger: str =
                    DEFAULT_BASELINE_DIRTY_TRIGGER,
                    kill_bail: bool | None = None,
                    mutate_all: bool = False,
                    precomputed_plan: "dict | None" = None) -> dict | None:
    """显式串行（--jobs 1）与 dry_run 快路径（判定先于 prewarm/baseline）。"""
    from godot_qa_toolkit.mutation.executor import _dry_run_list, _serial_fast_path  # seam 活绑定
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
                                 jobs=jobs,
                                 precomputed_plan=precomputed_plan)
    if dry_run:
        return _dry_run_list(files, project_root, budget, timeout_s,
                             tests_glob, binary_kind, mutation_warning,
                             timeout_factor, reuse_coverage, identity,
                             worker_channel=worker_channel,
                             select_mode=select_mode, jobs=jobs,
                             precomputed_plan=precomputed_plan)
    return None


def _project_host_wait(results: list) -> None:
    """§SPEC-019（K-1/K-R4/K-R20）：等待上限来源/样本数投影到**每个**
    文件 summary（与串行同面；来源对同一 run 是全局一份，逐文件携带
    同一读数）。"""
    from godot_qa_toolkit.mutation.host_wait import last_resolution as _last_hw

    _hw = _last_hw()
    if _hw:
        for r in results:
            r.setdefault("summary", {})["host_wait"] = dict(_hw)


def _merge_chunk_diagnostics(chunk_results: list) -> None:
    """父层合并落点：子进程分片带回的诊断并入当次累积面（跨片同文本
    去重）并剥离传输键；等待上限解析结果（§SPEC-019 K-R4）一并采纳，
    使并行形态的 summary.host_wait 与串行同面。"""
    from godot_qa_toolkit.gutexec.diagnostics_ledger import record as _ledger_record
    from godot_qa_toolkit.mutation.host_wait import adopt_resolution
    hw_resolution = None
    for _cr in chunk_results:
        _ledger_record(_cr.pop("_gut_diag_transfer", None) or [], "mutation")
        if hw_resolution is None:
            hw_resolution = _cr.pop("_hw_transfer", None)
    adopt_resolution(hw_resolution)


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
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    from godot_qa_toolkit.mutation.testscan import (concurrency_disclosure, resolve_selection_mode,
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
                     len(executor._valid_mutants(ctx["src"], ctx["executed"])))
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
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    plan = ctx["plan"]
    if plan.diff_active or plan.mutate_all:
        s["diff_skipped"] = sorted(plan.reused)
        s["retry_total"] = len(plan.executed)
        s.setdefault("executed",
                     len(executor._valid_mutants(ctx["src"], ctx["executed"])))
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


def serial_request(timeout_s, project_root) -> dict:
    """串行档预算请求单点：executor 内三处串行租约（显式 `--jobs 1` 整段
    租约、成本/规模仲裁退串行、单文件串行命令入口）共用同一请求字面。"""
    return {"entry": "mutation_serial", "units": {"engine": 1},
            "timeout_s": timeout_s, "project_root": project_root}


def run_mutation_serial(
    file_path: str, project_root: str, *, budget: int = 50,
    timeout_s: int = 600, dry_run: bool = False,
    tests_glob: "str | None" = None, timing_store=None,
    binary_kind: "str | None" = None, mutation_warning: "int | None" = None,
    timeout_factor: "float | None" = None, mutate_all: bool = False,
    reuse_coverage: bool = True, worker_channel: "bool | None" = None,
    select_mode: str = "full", break_on_baseline_failure: bool = False,
    baseline_break_trigger: str = DEFAULT_BASELINE_DIRTY_TRIGGER,
    kill_bail: "bool | None" = None, select_ids: "list[str] | None" = None,
    select_lines: "list[int] | None" = None, jobs: "int | None" = None,
    caliper: "bool | None" = None,
    command_started_monotonic: "float | None" = None,
    precomputed_plan: "dict | None" = None,
) -> dict:
    """单文件串行命令入口（SEE-1814）：卡尺/单点寻址与显式串行选面的
    编排单点——TimingStore 构造、run 从零、串行档租约、诊断尾投影都在
    executor 核心；返回 flat 单文件契约（非信封）。多位点 `--lines` 显式
    `--jobs > 1` 的并行在 runner 内编排（卡尺面不在此持租约）。

    `timing_store` 为 None 且非 dry-run 时在入口内构造（调用方给了就用其
    的）；`caliper` 为 None 时按实参推断，CLI 显式传入以与旗标判定严格
    同式（`--mutation` 空串与 `--lines` 并存时不随 select_ids 真值折叠）。"""
    from contextlib import nullcontext
    from godot_qa_toolkit.timing import TimingStore
    from godot_qa_toolkit.mutation import executor  # seam 活绑定：测试经 executor.* 打替身
    from godot_qa_toolkit.mutation.run_lifecycle import project_run_diagnostics, reset_run_state
    from godot_qa_toolkit.gutexec import perf
    # SEE-1356 L1：dry-run 跳过 timing store 读写；未给 store 的非 dry
    # 请求在 run 从零之前构造（与原 CLI 串行体同式、同先后）。
    if timing_store is None and not dry_run:
        timing_store = TimingStore(project_root, file_path, "mutation",
                                   tests_glob, binary_kind=binary_kind)
    reset_run_state(project_root)
    if caliper is None:
        caliper = (select_ids is None and select_lines is not None
                   and int(jobs or 0) > 1)
    scope = (nullcontext((None, None)) if caliper
             else perf.lease_scope(
                 serial_request(int(timeout_s or 600), project_root), dry_run))
    with scope as (hold_obj, dry_block):
        # 全关键字调用：与原 CLI 串行体同形（测试桩 `spy(**kwargs)` 不变）。
        r = executor.run_mutation(
            file_path=file_path, project_root=project_root,
            budget=budget, timeout_s=timeout_s,
            dry_run=dry_run, tests_glob=tests_glob,
            precomputed_plan=precomputed_plan, timing_store=timing_store,
            binary_kind=binary_kind, mutation_warning=mutation_warning,
            timeout_factor=timeout_factor, mutate_all=mutate_all,
            select_ids=select_ids, select_lines=select_lines,
            reuse_coverage=reuse_coverage, worker_channel=worker_channel,
            select_mode=select_mode,
            break_on_baseline_failure=break_on_baseline_failure,
            baseline_break_trigger=baseline_break_trigger, kill_bail=kill_bail,
            jobs=jobs, command_started_monotonic=command_started_monotonic)
        if hold_obj is not None:
            r["summary"]["perf"] = hold_obj.disclosure()
        elif dry_block is not None:
            r["summary"]["perf"] = dry_block
    r["summary"].setdefault("jobs", 1)
    project_run_diagnostics(r["summary"])
    return r
