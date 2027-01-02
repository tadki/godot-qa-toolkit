"""SEE-1831② 臂执行链与分片扫描原语（自 measurement/arms.py 按职责整段搬移）"""
from __future__ import annotations

from pathlib import Path  # noqa: F401 — 签名注解模块级绑定


def _instrument_shadow(shadow: Path, inst_by_rel: dict[str, str],
                       shadow_hook_files: list[tuple[str, str]]) -> None:
    """P2 双臂并行：插桩写入分片 shadow 而非项目根——两臂可并发执行
    而不互踩 uuid。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    for rel, inst in inst_by_rel.items():
        target = shadow / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(inst, encoding="utf-8")
    for relpath, text in shadow_hook_files:
        hp = shadow / relpath
        hp.parent.mkdir(parents=True, exist_ok=True)
        hp.write_text(text, encoding="utf-8")


def _shard_run_reps(root: Path, shadow: Path, args: list[str],
                    run_uuid: str, name: str, idx: int, reps: int,
                    timeout_s: int, adaptive_reps: bool, prev_union,
                    sink_by_rel: dict, manifest_by_rel: dict,
                    shard_log_dir: str | None,
                    xdg_homes: list[str]) -> "tuple[list[dict], frozenset]":
    """单分片逐 rep 执行 GUT（``exec_slot.rep_env_for``：槽内独立 env
    复用固定目录；非槽根保持 per-rep mkdtemp XDG）；adaptive_reps 并集
    停止增长即提前锁定（§SPEC-062C）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    MeasurementError = _arms_mod.MeasurementError
    Path = _arms_mod.Path
    _cause_tail = _arms_mod._cause_tail
    exec_slot = _arms_mod.exec_slot
    rep_records: list[dict] = []
    no_growth_rounds = 0
    for rep in range(reps):
        env, xdg = exec_slot.rep_env_for(shadow, run_uuid, idx, rep)
        # §SPEC-060e：env 就绪即注册 xdg_homes（槽 xdg 去重一次）
        if xdg not in xdg_homes:
            xdg_homes.append(xdg)
        try:
            from godot_qa_toolkit.measurement.shadowio import _run_one_gut as _run_gut
            from godot_qa_toolkit.measurement.runplan_gut import (
                run_gut_via_runplan)

            r, _w = run_gut_via_runplan(
                shadow, args, timeout_s, _run_gut,
                env=env, gate_root=root,
                execute_via_runplan=False)
            out = (r.stdout or "") + "\n" + (r.stderr or "")
            rc = r.returncode
            rep_timed_out = False
        except MeasurementError as e:
            te = getattr(e, "__cause__", None)
            out = str(e) + "\n" + _cause_tail(te)
            rc = None
            rep_timed_out = True
            r = None  # 超时腿无 CompletedProcess——gqt_status 置缺
        if shard_log_dir:
            log_dir = Path(shard_log_dir)
            log_path = log_dir / f"{name}-shard{idx}-rep{rep}.log"
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                log_path.write_text(out, encoding="utf-8")
            except OSError as e:
                # SEE-1666 §SPEC-007（QA F3）：--shard-log-dir 不可写是
                # 失败，不静默跳过——转 MeasurementError 经 CLI 既有
                # measurement_error 出口走具名信封。
                raise MeasurementError(
                    f"shard log write failed: {log_path}: {e}") from e
        rep_records.append(
            {"xdg": xdg, "rc": rc, "out": out,
             "timed_out": rep_timed_out,
             # SEE-1720 M-2 余量：具名状态随 rep 进问题分类
             "gqt_status": getattr(r, "gqt_status", None)})
        if adaptive_reps:
            shard_union: set[int] = set(prev_union or ())
            for rel in sink_by_rel:
                from godot_qa_toolkit.measurement.shadowio import _read_hits_merged
                hits, _ = _read_hits_merged(
                    root, run_uuid, rel, manifest_by_rel[rel],
                    [xdg], consume=False)
                shard_union |= set(hits)
            # §SPEC-051（决策 28 第 27 格）：连续两遍命中行集并集不增长
            # 即停（旧「一遍不增长即停」退役）；上限由 reps 截断。
            if frozenset(shard_union) == prev_union:
                no_growth_rounds += 1
                if no_growth_rounds >= 2:
                    break
            else:
                no_growth_rounds = 0
            prev_union = frozenset(shard_union)
    return rep_records, prev_union


def cleanup_xdg_homes(xdg_homes: list[str], label: str) -> None:
    """DEF-12：清理面＝本轮 per-run 子目录，共享路径不入清单。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    from godot_qa_toolkit.measurement.shadowio import force_rmtree
    for xdg in xdg_homes:
        force_rmtree(Path(xdg), label)


def _run_shard_leg(ip, *, name: str, plans: list[dict],
                   root: Path, run_uuid: str, reps: int, timeout_s: int,
                   adaptive_reps: bool, prev_union, sink_by_rel: dict,
                   manifest_by_rel: dict, shadow_instrument: bool,
                   inst_by_rel: dict[str, str],
                   shadow_hook_files: list[tuple[str, str]],
                   shard_log_dir: str | None,
                   xdg_homes: list[str]) -> dict:
    """单分片：隔离槽租约。DEF-12（R5）：每轮 XDG 落本轮专属子目录
    ``runs/<run_uuid>``，取租约**不清遗留**（残留属磁盘面，清理面＝
    本轮注册项）；DEF-13/14：披露接线与等槽超时具名状态。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    MeasurementError = _arms_mod.MeasurementError
    Path = _arms_mod.Path
    exec_slot = _arms_mod.exec_slot
    sys = _arms_mod.sys
    time = _arms_mod.time
    from godot_qa_toolkit.measurement.probe_templates import _PRE_HOOK_RELPATH
    idx, plan = ip
    args = list(plan["args"]) + [
        "-gpre_run_script=res://" + _PRE_HOOK_RELPATH]
    _t_shard = time.monotonic()
    print(f"measure: arm={name} shard={idx + 1}/{len(plans)} "
          f"rep=0/{reps} start", file=sys.stderr)
    slot_disclosure: dict = {}
    try:
        with exec_slot.acquire_synced_exec_slot(str(root), group=f"map-{name}") as (slot, slot_disclosure):
            if shadow_instrument:
                _instrument_shadow(slot.root, inst_by_rel, shadow_hook_files)
            rep_records, _pu = _shard_run_reps(
                root, slot.root, args, run_uuid, name, idx, reps, timeout_s,
                adaptive_reps, prev_union, sink_by_rel, manifest_by_rel,
                shard_log_dir, xdg_homes)
    except exec_slot.SlotSyncError as e:
        raise MeasurementError(str(e)) from e
    except exec_slot.engine.GateWaitTimeoutError as e:
        rep = {"xdg": None, "rc": None, "timed_out": False,
               "out": f"exec slot wait exceeded: {e}",
               "gqt_status": "gate_wait_timeout"}
        return {"plan": plan, "reps": [rep],
                "shadow_disclosure": slot_disclosure}
    print(f"measure: arm={name} shard={idx + 1}/{len(plans)} "
          f"done s={round(time.monotonic() - _t_shard, 1)}",
          file=sys.stderr)
    return {"plan": plan, "reps": rep_records,
            "shadow_disclosure": slot_disclosure}


def _scan_shard(r: dict, keys: list[str], shard_id: str) -> dict:
    """§SPEC-TIMEOUT-ADAPT：单分片扫描（超时→按名排除标记；rc!=0 无可
    解析失败名→fail-closed）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    looks_like_godot_launch_failure = _arms_mod.looks_like_godot_launch_failure
    from godot_qa_toolkit.measurement.baseline import _parse_failing_pairs

    out = {"timed_out": False, "gut_ok": True, "run_error": False,
           "fail_pairs": set(), "failures": set(),
           "shard_id": shard_id}
    for rep in r.get("reps") or []:
        if rep["timed_out"]:
            out["timed_out"] = True
            continue
        pairs = _parse_failing_pairs(rep["out"])
        out["fail_pairs"] |= pairs
        out["failures"] |= {t for (_s, t) in pairs}
        if rep["rc"] != 0:
            if looks_like_godot_launch_failure(rep["out"]) or not pairs:
                out["gut_ok"] = False
                out["run_error"] = True
    return out


def _arm_fail_scan(results: list[dict]) -> tuple:
    """§SPEC-063a/c：失败身份解析为 (script, test) 对；任一 rep rc!=0
    且无可解析失败名（含启动失败）→ 不可归因失败 fail-closed 门控，
    不得出分。

    §SPEC-TIMEOUT-ADAPT：分片超时**不再置 run_error**——该分片计划内
    测试按名收进 timeout_excluded（reason=shard_timeout，PLANFIRST
    partial 语义），仅有其它失败仍照旧 fail-closed。

    SEE-1623 M10：返回追加 (collected_total, executed_stream)——真实
    收集脚本数与"任一 rep 出现 GUT 测试流证据"（零执行证据门证据）。"""
    gut_ok = True
    run_error = False
    timed_out = False
    arm_failures: set[str] = set()
    arm_fail_pairs: set[tuple[str, str]] = set()
    timeout_excluded: list[dict] = []
    all_keys: list[str] = []
    collected_total = 0
    executed_stream = False
    for r in results:
        shard = _scan_shard_row(r)
        timed_out = timed_out or shard["timed_out"]
        gut_ok = gut_ok and shard["gut_ok"]
        run_error = run_error or shard["run_error"]
        arm_fail_pairs |= shard["fail_pairs"]
        arm_failures |= shard["failures"]
        all_keys += shard["keys"]
        collected_total += shard["collected"]
        executed_stream = executed_stream or shard["stream"]
        if shard["timed_out"]:
            timeout_excluded.append({"shard": shard["shard_id"],
                                     "keys": shard["keys"],
                                     "reason": "shard_timeout"})
    return _finalize_shard_scan(gut_ok, run_error, timed_out, arm_failures,
                                arm_fail_pairs, timeout_excluded, all_keys,
                                collected_total, executed_stream)


def _plan_collection_evidence(plan: dict) -> tuple:
    """SEE-1623 M10：分片计划的收集证据 → (collected, keys)。

    `collected` = arms_stage 注入的真实 test_*.gd 脚本数（可能缺省 0）；
    `keys` 保持既有语义——gut_full 为 `-gdir` 目录组 token（仅作超时
    排除粒度），gherkin 按名。"""
    keys = ([str(k) for k in (plan.get("keys") or [])]
            or [a for a in (plan.get("args") or [])
                if str(a).startswith("-gdir=")])
    return int(plan.get("collected") or 0), keys


def _shard_stream_evidence(r: dict) -> bool:
    """SEE-1623 M10：任一非超时 rep 输出含 GUT 测试流证据。

    GUT 在带色输出下测试流行以 ANSI SGR 前缀开头（如
    `\\x1b[0m* test_add`），`^` 锚定会失配——先剥 ANSI 再判定。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    GUT_RUN_EVIDENCE = _arms_mod.GUT_RUN_EVIDENCE
    _ANSI_SGR_RE = _arms_mod._ANSI_SGR_RE
    return any(
        GUT_RUN_EVIDENCE.search(
            _ANSI_SGR_RE.sub("", rep.get("out") or ""))
        for rep in (r.get("reps") or []) if not rep.get("timed_out"))


def _scan_shard_row(r: dict) -> dict:
    """§SPEC-TIMEOUT-ADAPT：单分片行扫描（keys 解析 + 逐 rep 归类）。

    SEE-1623 M10：追加真实收集证据——`collected`（分片计划中的
    test_*.gd 脚本数，来自 arms_stage 的同一发现口径）与 `stream`
    （任一非超时 rep 的输出含 GUT 测试流证据）。目录 token 不再冒充
    "非空测试键集"。"""
    plan = r.get("plan") or {}
    collected, keys = _plan_collection_evidence(plan)
    shard_id = str(plan.get("keys") or plan.get("suite_dir")
                   or ";".join(keys) or "")[:120]
    shard = _scan_shard(r, keys, shard_id)
    shard["keys"] = keys
    shard["collected"] = collected
    shard["stream"] = _shard_stream_evidence(r)
    return shard


def _finalize_shard_scan(gut_ok: bool, run_error: bool, timed_out: bool,
                         arm_failures: set, arm_fail_pairs: set,
                         timeout_excluded: "list[dict]",
                         all_keys: "list[str]",
                         collected_total: int = 0,
                         executed_stream: bool = False) -> tuple:
    """§SPEC-TIMEOUT-ADAPT：排除后无可用测试 → 整体拒绝。"""
    excluded_keys = {k for e in timeout_excluded for k in e["keys"]}
    usable = [k for k in all_keys if k not in excluded_keys]
    if timed_out and not usable:
        gut_ok = False
        run_error = True
    return (gut_ok, run_error, timed_out, arm_failures, arm_fail_pairs,
            timeout_excluded, all_keys, collected_total, executed_stream)


def _arm_hit_bundles(name: str, prepared: dict, sink_by_rel: dict,
                     manifest_by_rel: dict, xdg_homes: list[str],
                     root: Path, run_uuid: str, gut_ok: bool,
                     run_error: bool, timed_out: bool,
                     evidence_dir, shard_log_dir: str | None) -> dict:
    """逐文件 sink 读回 → 块入口命中展开（§SPEC-055/070 FR-4 行覆盖近似，
    在报告 coverage_semantics 显式披露）→ bundle。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _bundle_with_evidence = _arms_mod._bundle_with_evidence
    clear_sink = _arms_mod.clear_sink
    bundles: dict[str, dict] = {}
    for rel, sink in sink_by_rel.items():
        item = prepared[rel]
        retain = (Path(shard_log_dir) / f"{name}-sinks"
                  if shard_log_dir else None)
        from godot_qa_toolkit.measurement.shadowio import _read_hits_merged
        hits, probes_fired = _read_hits_merged(
            root, run_uuid, rel, manifest_by_rel[rel], xdg_homes,
            retain_dir=retain)
        block_map = prepared[rel].get("block_map") or {}
        if block_map:
            # §SPEC-055/070 FR-4：块入口命中展开为块内全部语句起始行
            # ——这是行覆盖近似而非逐语句精确测量：块内后继语句被
            # 运行期错误中止时仍会被计为已覆盖。该近似在报告
            # coverage_semantics 显式披露，不冒充精确
            # statement_start_line。
            hits = {ln for start in hits
                    for ln in block_map.get(start, [start])}
        bundles[rel] = _bundle_with_evidence(
            item, rel, name, run_uuid, sorted(hits), probes_fired,
            gut_ok, run_error, timed_out, False, evidence_dir)
        clear_sink(None, str(root), sink)
    return bundles


def _arm_vacuous_bundles(name: str, prepared: dict, vacuous_rels: list[str],
                         run_uuid: str, gut_ok: bool, run_error: bool,
                         timed_out: bool, evidence_dir) -> dict:
    """§SPEC-042：零可执行行 → 显式 vacuous 车道（bundle 落盘、
    union 按 §SPEC-036 严格语义仍 invalid，reason=vacuous）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    _bundle_with_evidence = _arms_mod._bundle_with_evidence
    bundles: dict[str, dict] = {}
    for rel in vacuous_rels:
        bundles[rel] = _bundle_with_evidence(
            prepared[rel], rel, name, run_uuid, [], 0,
            gut_ok, run_error, timed_out, True, evidence_dir)
    return bundles


def _arm_stage(name: str, *, root: Path, prepared: dict, recipe: dict,
               test_attribution: bool, attribution_causal: bool,
               shadow_instrument: bool, shard_width: int,
               gherkin, gherkin_repeats: int,
               adaptive_reps: bool = False) -> tuple:
    """臂前置：uuid/备份/装载/pg 检查/created 清单/分片计划/钩子文本。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _arm_plans = _arms_mod._arm_plans
    _arm_stage_created = _arms_mod._arm_stage_created
    _backup_base = _arms_mod._backup_base
    _gherkin_rep_plan = _arms_mod._gherkin_rep_plan
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    _stage_arm_files = _arms_mod._stage_arm_files
    make_run_uuid = _arms_mod.make_run_uuid
    from godot_qa_toolkit.measurement.instrument import _hook_templates
    from godot_qa_toolkit.measurement.probe_templates import (
        _ATTR_CTX_GD,
        _FLUSHER_RELPATH,
        _PRE_HOOK_RELPATH,
        _ATTR_CTX_RELPATH,
    )

    run_uuid = make_run_uuid()
    backup_dir = _backup_base(root) / run_uuid
    backup_dir.mkdir(mode=0o700)
    try:
        (started, sink_by_rel, manifest_by_rel, instrumented_files,
         inst_by_rel, vacuous_rels) = _stage_arm_files(
            name, prepared, run_uuid, test_attribution)
        started["project_root"] = str(root)
        _arm_stage_created(root, started, name, attribution_causal,
                           shadow_instrument, backup_dir)
        plans = _arm_plans(root, recipe, gherkin, shard_width)
        # §SPEC-051（决策 28 第 27 格）：默认只跑一遍（`2dcb752` 上全量
        # 默认 3 遍的旧默认退役）；自适应开时重复到「连续两遍命中并集
        # 不增长」或上限遍数（`--gherkin-repeats`，缺省 3）。gut_full
        # 面单轮（确定性面）。
        reps = _gherkin_rep_plan(gherkin_repeats, adaptive_reps,
                                 gherkin is not None)
        # P2（双臂并行）：gherkin 臂在 shadow 内插桩——钩子文本按本臂
        # uuid 生成，写入每个 shadow 的 addons/（根树不被本臂触碰）。
        # SEE-1631：双臂同权——归属开启时 gherkin 臂与 gut_full 同用 attr 钩子。
        flusher_gd, pre_hook_gd = _hook_templates(test_attribution, run_uuid)
        shadow_hook_files = [(_FLUSHER_RELPATH, flusher_gd),
                             (_PRE_HOOK_RELPATH, pre_hook_gd)]
        if attribution_causal:
            shadow_hook_files.append((_ATTR_CTX_RELPATH, _ATTR_CTX_GD))
    except Exception:
        # C3-R2 项2 + C3-R7：创建后到返回前的任何一步失败，由本进程清掉
        # 自己建的这个目录（备份目录是插桩还原的信任边界——不做全量
        # 扫描式清理；空运行目录也是残留）
        from godot_qa_toolkit.measurement.shadowio import force_rmtree

        force_rmtree(backup_dir, f"{name} backup")
        raise
    return {"run_uuid": run_uuid, "backup_dir": backup_dir, "started": started,
            "sink_by_rel": sink_by_rel, "manifest_by_rel": manifest_by_rel,
            "instrumented_files": instrumented_files, "inst_by_rel": inst_by_rel,
            "vacuous_rels": vacuous_rels, "plans": plans, "reps": reps,
            "shadow_hook_files": shadow_hook_files,
            "attribution_causal": attribution_causal}


def _arm_fanout(name: str, *, root: Path, run_uuid: str, plans: list,
                reps: int, timeout_s: int, adaptive_reps: bool,
                sink_by_rel: dict, manifest_by_rel: dict,
                shadow_instrument: bool, inst_by_rel: dict,
                shadow_hook_files: list, shard_log_dir: str | None,
                xdg_homes: list[str],
                concurrency: int | None = None) -> list[dict]:
    """分片扇出：一次 `runplan.execute_run` 按生效 `concurrency` 并发调度各分片腿。

    §SPEC-060e：worker 生命周期异常终止（如 shadow 构建失败）→ 已创建的
    XDG 立即清理；全部在飞分片结束后闭包注册表完整。"""
    from godot_qa_toolkit import runplan
    from godot_qa_toolkit.measurement.runplan_arms import ArmShardMap

    if not plans:
        return []
    eff_width = (max(1, min(int(concurrency), len(plans)))
                 if concurrency else max(1, len(plans)))
    units = tuple(f"arm_shard_{i}" for i in range(len(plans)))
    unit_to_idx = {u: i for i, u in enumerate(units)}

    def _run_by_unit(scripts, t_eff):
        idx = unit_to_idx.get(str(scripts[0]))
        if idx is None:
            raise RuntimeError(f"unknown shard unit: {scripts}")
        return _run_shard_leg(
            (idx, plans[idx]), name=name, plans=plans,
            root=root, run_uuid=run_uuid,
            reps=reps, timeout_s=int(t_eff),
            adaptive_reps=adaptive_reps, prev_union=None,
            sink_by_rel=sink_by_rel,
            manifest_by_rel=manifest_by_rel,
            shadow_instrument=shadow_instrument,
            inst_by_rel=inst_by_rel,
            shadow_hook_files=shadow_hook_files,
            shard_log_dir=shard_log_dir,
            xdg_homes=xdg_homes)

    collector = ArmShardMap(_run_by_unit)
    spec = runplan.RunSpec(
        kind=runplan.RunKind.GUT_ASSERT, units=units,
        data_needs=runplan.DataNeeds(probe_mode="none"),
        project_root=str(root))
    opts = runplan.RunOptions(
        channel="cold", parallelism=eff_width, bail=False,
        perf_entry="measure_run",
        explicit_batch_sizes=tuple(1 for _ in units))
    try:
        runplan.execute_run(
            spec, opts, timeout_s=timeout_s, project_root=str(root),
            adapters=runplan.RunAdapters(
                cold_batch_runner=collector.cold_batch_runner))
        results = [collector.results.get((u,)) for u in units]
        if any(r is None for r in results):
            raise RuntimeError("arm shard execution produced incomplete results")
    except BaseException:
        cleanup_xdg_homes(xdg_homes, f"{name} shard xdg")
        xdg_homes.clear()
        raise
    return results


def _arm_execute(name: str, *, root: Path, shadow_instrument: bool,
                 timeout_s: int, adaptive_reps: bool, shard_log_dir: str | None,
                 stage: dict, concurrency: int | None = None) -> tuple:
    """执行段：根树注入 → 分片扇出 → XDG 异步清理 → 失败扫描。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _arm_inject_root = _arms_mod._arm_inject_root
    _arm_restore = _arms_mod._arm_restore
    sys = _arms_mod.sys
    time = _arms_mod.time
    run_uuid = stage["run_uuid"]
    backup_dir = stage["backup_dir"]
    started = stage["started"]
    sink_by_rel = stage["sink_by_rel"]
    manifest_by_rel = stage["manifest_by_rel"]
    inst_by_rel = stage["inst_by_rel"]
    plans = stage["plans"]
    reps = stage["reps"]
    shadow_hook_files = stage["shadow_hook_files"]
    causal = stage["attribution_causal"]
    xdg_homes: list[str] = []
    t_arm = time.monotonic()
    try:
        if not shadow_instrument:
            _arm_inject_root(root, stage["instrumented_files"],
                             shadow_hook_files, causal, name)
        print(f"measure: arm={name} start shards={len(plans)} "
              f"reps={reps}", file=sys.stderr)
        results = _arm_fanout(
            name, root=root, run_uuid=run_uuid, plans=plans, reps=reps,
            timeout_s=timeout_s, adaptive_reps=adaptive_reps,
            sink_by_rel=sink_by_rel, manifest_by_rel=manifest_by_rel,
            shadow_instrument=shadow_instrument, inst_by_rel=inst_by_rel,
            shadow_hook_files=shadow_hook_files,
            shard_log_dir=shard_log_dir, xdg_homes=xdg_homes,
            concurrency=concurrency)
        wall_s = time.monotonic() - t_arm
        (gut_ok, run_error, timed_out, arm_failures, arm_fail_pairs,
         timeout_excluded, all_keys, collected_total,
         executed_stream) = _arm_fail_scan(results)
    finally:
        _arm_restore(root, started, backup_dir)
    return (results, gut_ok, run_error, timed_out, wall_s, xdg_homes,
            arm_failures, arm_fail_pairs, timeout_excluded, all_keys,
            collected_total, executed_stream)


def _arm_readback(name: str, *, root: Path, prepared: dict, gherkin,
                  test_attribution: bool, results, run_uuid: str, reps: int,
                  sink_by_rel: dict, manifest_by_rel: dict,
                  xdg_homes: list[str], gut_ok: bool, run_error: bool,
                  timed_out: bool, vacuous_rels: list, evidence_dir,
                  shard_log_dir: str | None) -> tuple:
    """读回段：convergence/bundles/attribution（xdg 清理前读回归属）→
    vacuous 车道并入。返回 (convergence, attribution, bundles)。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _collect_attribution = _arms_mod._collect_attribution
    convergence = None
    attribution = None
    bundles: dict[str, dict] = {}
    try:
        if gherkin is not None and reps > 1:
            # §SPEC-062C：逐轮行集并集收敛轮数（rep 间独立进程，
            # 并集对轮序不敏感）
            from godot_qa_toolkit.measurement.arms_stage import _gherkin_convergence
            convergence = _gherkin_convergence(
                root, run_uuid, sink_by_rel, manifest_by_rel,
                results, reps)
        bundles = _arm_hit_bundles(
            name, prepared, sink_by_rel, manifest_by_rel, xdg_homes,
            root, run_uuid, gut_ok, run_error, timed_out,
            evidence_dir, shard_log_dir)
        # §SPEC-083：归属证据与注册表必须在 xdg 清理前读回（归属臂）。
        # SEE-1631：双臂同权收集；gherkin 臂按编译期 manifest 把生成脚本
        # 身份改写为稳定 feature/scenario 身份。
        identity_rewrite = None
        if name == "gherkin" and gherkin is not None:
            from godot_qa_toolkit.measurement.attribution import _gherkin_identity_rewrite
            identity_rewrite = _gherkin_identity_rewrite(
                root, gherkin.get("groups") or [],
                gherkin.get("identities") or {})
        # SEE-1805 §3.5：耗时采集（xdg 清理前，consume=False 不动归属读回）
        if test_attribution:
            from godot_qa_toolkit.measurement.shadowio import persist_duration_summary
            persist_duration_summary(root, run_uuid, xdg_homes)
        attribution = _collect_attribution(
            test_attribution, root, run_uuid, name,
            sink_by_rel, xdg_homes, prepared=prepared,
            identity_rewrite=identity_rewrite)
    finally:
        cleanup_xdg_homes(xdg_homes, f"{name} xdg")
    bundles.update(_arm_vacuous_bundles(
        name, prepared, vacuous_rels, run_uuid, gut_ok, run_error,
        timed_out, evidence_dir))
    return convergence, attribution, bundles
