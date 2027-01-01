"""SEE-1831② 变异执行计划/卡尺提前与基线循环（自 mutation/runner.py 按职责整段搬移）"""
from __future__ import annotations

from pathlib import Path  # noqa: F401 — 签名注解模块级绑定
from godot_qa_toolkit.stagetiming import StageClock  # noqa: F401
from godot_qa_toolkit.mutation.ops import Mutant  # noqa: F401
from godot_qa_toolkit.mutation.runner import DEFAULT_BASELINE_DIRTY_TRIGGER  # noqa: F401
from godot_qa_toolkit.coverlink import MAP_PATH_METADATA_INCONSISTENT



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
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    tests_glob = c["tests_glob"]
    selection_meta = c["selection_meta"]
    # SEE-1587：卡尺行级测试面（--mutation/--lines 默认 line 模式）。
    selection_meta, tests_glob = _seer_mod_handle_runner._core_caliper(
        project_root, path, mutants=c["mutants"], select_ids=select_ids,
        select_lines=select_lines, select_mode=select_mode,
        selection_meta=selection_meta, tests_glob=tests_glob)
    scoped = tests_glob is not None
    if dry_run:
        early = (_seer_mod_handle_runner._core_dry_run(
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
        return (_seer_mod_handle_runner._no_sites_result(str(path), scoped,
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
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.mutation.planner import scene_hash_for, store_face_digest
    store2 = resume2_store if resume2_store is not None else _seer_mod_handle_runner.ResumeStoreV2(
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
        results_uncovered = _seer_mod_handle_runner.plan_execution(
            path, project_root, c["mutants"], c["header_hash"],
            c["scope_hashes"], budget, tests_glob, binary_kind, resume2_store,
            mutate_all, retry_ids, select_ids, select_lines, reuse_coverage,
            c["attention"], mutant_slice, original_src, identity=identity,
            clock=clock,
            tests_scripts=selection_meta.get("tests") or None,
            map_path=_plan_map_path_of(selection_meta),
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
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    _seer_mod_handle_runner_batch = __import__('godot_qa_toolkit.mutation.runner_batch', fromlist=["x"])  # noqa: PLC0415
    _seer_mod_handle_runner._require_baseline_snapshot(mutant_slice, retry_ids, precomputed_baseline)
    t0 = _seer_mod_handle_runner.time.monotonic()
    clock = _seer_mod_handle_runner.StageClock()
    setup_error, c = _seer_mod_handle_runner._core_setup(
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
    _seer_mod_handle_runner._activate_allow_tests(selection_meta)
    scoped = tests_glob is not None
    plan = _core_plan(
        c, path, project_root, original_src, tests_glob=tests_glob,
        budget=budget, binary_kind=binary_kind, resume2_store=resume2_store,
        mutate_all=mutate_all, retry_ids=retry_ids, select_ids=select_ids,
        select_lines=select_lines, reuse_coverage=reuse_coverage,
        mutant_slice=mutant_slice, identity=identity, clock=clock,
        selection_meta=selection_meta)
    if plan is None:
        return _seer_mod_handle_runner._no_sites_result(str(path), scoped)
    (store2, prior_entries, reused, untouched, disclosures, executed_list,
     results_uncovered) = plan
    # SEE-1726 §SPEC-004：多位点 `--lines` 显式 `--jobs > 1` → 编排层并行
    # （retry 位点 disjoint 分片；父层单点写 manifest）。基线脏/中止形态
    # 由并行层返回 None 退回下方串行面，既有中止 JSON 契约不变。
    parallel = _seer_mod_handle_runner._try_caliper_parallel(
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
    return _seer_mod_handle_runner_batch._execute_planned(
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


def _run_baseline(project_root: str, tests_glob: str | None, timeout_s: int
                  ) -> tuple[int, str, float]:
    """跑 baseline 并计时；TimeoutExpired 由调用方按中止契约处理。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.mutation import runner as _r

    t0 = _seer_mod_handle_runner.time.monotonic()
    rc, tail = _r._run_gut_on_project(project_root, timeout_s=timeout_s,
                                      tests_glob=tests_glob)
    return rc, tail, _seer_mod_handle_runner.time.monotonic() - t0


def _plan_map_path_of(selection_meta: dict | None) -> "str | None | object":
    """selection_meta → prefilter map_path（本地派生，与 planning.py 同口径）：
    `mapping.path` 非空直接取；`source == "runtime_mapping"` 且无 `path` →
    `coverlink.MAP_PATH_METADATA_INCONSISTENT`（同一常量对象）。"""
    sel_mapping = (selection_meta or {}).get("mapping")
    map_path = (sel_mapping or {}).get("path")
    if not map_path and (selection_meta or {}).get("source") == "runtime_mapping":
        map_path = MAP_PATH_METADATA_INCONSISTENT
    return map_path


def _synthesized_map_baseline(path, project_root, tests_glob):
    """SEE-1631 §SPEC-020：判定基线单一真源——map 源时由账本判定快照合成
    既有形状的快照（下游解析/判定零改动）；非 map 源/显式 off 返回 None
    （冷启动照旧）。

    §SPEC-021：prepare 阶段（CLI）已自动续新；此处为库内直调兜底——
    合成前再校验账本新鲜，漂移即具名 fail-loud（不静默退化、run 期零续新，
    §SPEC-032 ④：D1 run 只读）。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    from godot_qa_toolkit.attrmap.map_source import mode as _map_mode
    from godot_qa_toolkit.attrmap.ledger_entry import verdict_baseline_snapshots
    from godot_qa_toolkit.attrmap.verdict_source import (
        BaselineSourceError, baseline_source,
    )

    if baseline_source() != "map" or _map_mode() == "off":
        return None
    try:
        syn, _fail = verdict_baseline_snapshots(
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
          "map (§SPEC-020; cold start skipped)", file=_seer_mod_handle_runner.sys.stderr)
    return snap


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
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    with _seer_mod_handle_runner.tempfile.TemporaryDirectory() as workdir:
        # SEE-1606 §SPEC-P1：baseline 前权威比对门——setup 权威 scheme 与
        # 实跑重解析漂移即具名失败（零 baseline 支付、零槽写入）。
        _preflight_route_check(identity, project_root, path, worker_channel)
        (baseline_failures, baseline_dirty, baseline_reused,
         baseline_elapsed, precomputed_baseline) = _seer_mod_handle_runner._loop_baseline(
            workdir, path, project_root,
            tests_glob, timeout_s,
            precomputed_baseline,
            timeout_factor,
            break_on_baseline_failure)
        clock = clock or _seer_mod_handle_runner.StageClock()
        # SEE-1606 §SPEC-P3：kill 即退有效开关在此解析（env/flag 单点），
        # 直驱脚本清单按面判定一次并贯穿 cold/worker 两条腿路径。
        bail_effective = _seer_mod_handle_runner.killbail.resolve_kill_bail(kill_bail)
        dirty_eff = (bool(baseline_failures)
                     or _seer_mod_handle_runner._map_reds_dirty(_seer_mod_handle_runner._BASELINE_RED_MAP))
        bail_scripts, bail_face, _ = _seer_mod_handle_runner._cold_direct_decision(
            bail_effective, str(project_root), tests_glob, dirty=dirty_eff)
        # SEE-1606 §SPEC-PERF1：历史杀手优先排序（仅置换清单，verdict 语义
        # 不变；缺失历史确定性原序；env 可关断）。
        bail_scripts = _seer_mod_handle_runner._ordered_bail_scripts(
            project_root, path, bail_scripts)
        # §SPEC-P2-R1：冷通道无法物理跳过红测试的面（显式目录/全脸/缺
        # gut.gd）+ 基线脏 → 具名拒绝；worker 通道（可控宿主）不受限。
        # §SPEC-P1：通道判读消费权威 scheme（不再重解析——preflight 门已
        # 保证 setup 权威与实跑一致）。
        skip = _seer_mod_handle_runner._skip_decision(baseline_failures, _seer_mod_handle_runner._BASELINE_RED_MAP,
                              dirty_eff, bail_scripts, identity,
                              face_kind=bail_face)
        (slot, idpack, auto_name, target_rel, target_res, scheme,
         slot_info, t_slot) = _seer_mod_handle_runner._loop_slot(
            project_root, path, _seer_mod_handle_runner.detect_binary_kind(), identity, tests_glob,
            worker_channel, targeted_only, clock)
        red_pairs = sorted(_seer_mod_handle_runner._BASELINE_RED_MAP) if skip.skip_applied else []
        raw_pairs = _seer_mod_handle_runner._loop_legs(
            path, project_root, original_src, backup, mutants, tests_glob,
            baseline_failures, baseline_dirty, slot, auto_name, target_rel,
            target_res, _seer_mod_handle_runner.detect_binary_kind(), idpack, scheme, worker_channel,
            reporter, store2, prior_entries, scopes, clock, slot_info, t_slot,
            bail_effective, bail_scripts, red_pairs, site_faces=site_faces)
        _seer_mod_handle_runner._map_parity_gate(slot_info, precomputed_baseline)
        _seer_mod_handle_runner._mutant_slot_disclosures(
            slot_info, idpack, slot, baseline_dirty, baseline_failures,
            break_on_baseline_failure, bail_effective, bail_face, kill_bail,
            bail_scripts)
        if skip.dirty:
            slot_info["baseline_skip"] = _seer_mod_handle_runner._baseline_skip_slot_info(
                slot_info, dirty=skip.dirty, skip_applied=skip.skip_applied,
                worker_host=skip.worker_host, bail_face=bail_face,
                bail_scripts=bail_scripts,
                requested=len(baseline_failures))
        if any(v["verdict"] == "survived" for _, v in raw_pairs):
            slot_info["suspected_orphan"] = _seer_mod_handle_runner._orphan_disclosure(
                project_root, target_res)
    return raw_pairs, baseline_reused, baseline_elapsed, slot_info


def _preflight_route_check(identity, project_root, path, worker_channel):
    """SEE-1606 §SPEC-P1：baseline 前权威比对门。

    setup/父层身份携带权威 exec_scheme 时，本地重解析只做漂移校验——
    不一致抛 RouteDriftError（where=pre_baseline），由 with_aborts 转具名
    JSON；此门保证漂移永不先付 baseline。identity 无权威 scheme（串行
    首解析前的 None 形态）时跳过——下游 _loop_slot 比对仍覆盖。"""
    _seer_mod_handle_runner = __import__('godot_qa_toolkit.mutation.runner', fromlist=["x"])  # noqa: PLC0415
    expected = (identity or {}).get("exec_scheme") \
        if isinstance(identity, dict) else None
    if expected is None:
        return
    scheme, _route = _seer_mod_handle_runner.resolve_exec_scheme(
        str(project_root), _seer_mod_handle_runner._res_path_of(str(path), str(project_root)),
        worker_channel)
    if scheme != expected:
        raise _seer_mod_handle_runner.RouteDriftError(_seer_mod_handle_runner._res_path_of(str(path), str(project_root)),
                              str(expected), str(scheme), "pre_baseline")
