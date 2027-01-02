"""SEE-1594 BTIDY（零行为拆分）：批式臂执行——单臂（§SPEC-052 并行分片、
XDG 隔离、shadow 插桩、门控/对账/bundle）与 gherkin 臂编排。自
orchestrator.py 的 run_measurement 内嵌闭包 `_arm` / `_gherkin_flow`
提升为模块级并按阶段分解为 ≤50 行函数；闭包变量显式参数化，逻辑逐语句
等价。"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import uuid
from pathlib import Path
from godot_qa_toolkit.coverage.evidence import (
    build_bundle,
    build_run_record,
    clear_sink,
    make_run_uuid,
    update_run_record,
    write_bundle,
    write_run_record,
)
from godot_qa_toolkit.coverage.runner import (
    GUT_RUN_EVIDENCE,
    looks_like_godot_launch_failure,
)
from godot_qa_toolkit.coverage.union import arm_record_from_bundle
from godot_qa_toolkit.gherkin.run import GherkinRunError, replay_check
from godot_qa_toolkit.gherkin.addon import (AddonError, compile_preflight,
                             normalize_feature_key,
                             run_validator_preflight)
from godot_qa_toolkit.gherkin.suite import (
    SuiteError,
    cleanup_suite_dir,
    snapshot_main,
    compile_keys_to_suite,
    create_suite_dir,
    reconcile,
)
from godot_qa_toolkit.measurement.errors import MeasurementError
from godot_qa_toolkit.measurement.backup import _backup_base, batch_sink_name, file_key8
from godot_qa_toolkit.measurement.crapbuild import _cause_tail, _pairs_sha256  # noqa: F401
from godot_qa_toolkit.measurement.arms_stage import (  # noqa: F401 — 迁移绑定保持既有补丁面
    _arm_inject_root,
    _arm_plans,
    _arm_restore,
    _arm_stage_created,
    _stage_arm_files,
)
from godot_qa_toolkit.measurement.probe_templates import (
    _ATTR_CTX_RELPATH,
    _FLUSHER_RELPATH,
    _PRE_HOOK_RELPATH,
)
from godot_qa_toolkit.measurement.shadowio import (
    _shard_groups,
    leg_cap_status,
)
from godot_qa_toolkit.measurement.attribution import _collect_attribution
from godot_qa_toolkit.gutexec import exec_slot


"""SEE-1594 BTIDY（零行为拆分）：批式臂执行——单臂（§SPEC-052 并行分片、
XDG 隔离、shadow 插桩、门控/对账/bundle）与 gherkin 臂编排。自
orchestrator.py 的 run_measurement 内嵌闭包 `_arm` / `_gherkin_flow`
提升为模块级并按阶段分解为 ≤50 行函数；闭包变量显式参数化，逻辑逐语句
等价。"""


_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


_BASELINE_TOP_N = 10  # 具名披露 top-N（与预检路径同口径）


_SUSPECT_INTOL_REASON = ("suspected_instrumentation_intolerance: passes "
                         "uninstrumented baseline, fails instrumented run "
                         "— confirm to exempt or investigate instrumentation")


def run_arm(name: str, *, root: Path, prepared: dict, recipe: dict,
            gherkin: dict | None = None, shadow_instrument: bool = False,
            adaptive_reps: bool = False, test_attribution: bool = False,
            attribution_causal: bool = False, shard_width: int = 6,
            shard_log_dir: str | None = None, timeout_s: int = 180,
            timeout_s_source: str = "parameter",
            gherkin_repeats: int = 3,
            baseline_failures: "set[tuple[str, str]] | None" = None,
            baseline_pairs: "set[tuple[str, str]] | None" = None,
            declared_scoped: "set[tuple[str, str]] | None" = None,
            declared_bare: "set[str] | None" = None,
            arms_parallel: bool = False, evidence_dir=None,
            concurrency: int | None = None) -> dict:
    """一条批式臂（§SPEC-052 并行分片）：装载 → 分片扇出 → 门控 → 读回
    → vacuous 车道。shadow_instrument/adaptive_reps 语义见各分解函数。"""
    _m_arms_exec = __import__('godot_qa_toolkit.measurement.arms_exec', fromlist=["x"])  # noqa: PLC0415
    _arm_execute = _m_arms_exec._arm_execute
    _arm_stage = _m_arms_exec._arm_stage
    _m_arms_gate = __import__('godot_qa_toolkit.measurement.arms_gate', fromlist=["x"])  # noqa: PLC0415
    _arm_gate = _m_arms_gate._arm_gate
    _arm_result = _m_arms_gate._arm_result
    _zero_evidence_gate = _m_arms_gate._zero_evidence_gate
    stage = _arm_stage(
        name, root=root, prepared=prepared, recipe=recipe,
        test_attribution=test_attribution,
        attribution_causal=attribution_causal,
        shadow_instrument=shadow_instrument, shard_width=shard_width,
        gherkin=gherkin, gherkin_repeats=gherkin_repeats,
        adaptive_reps=adaptive_reps)
    run_uuid, plans, reps = stage["run_uuid"], stage["plans"], stage["reps"]
    sink_by_rel, manifest_by_rel = stage["sink_by_rel"], stage["manifest_by_rel"]
    vacuous_rels = stage["vacuous_rels"]
    (results, gut_ok, run_error, timed_out, wall_s, xdg_homes,
     arm_failures, arm_fail_pairs, timeout_excluded,
     all_keys, collected_total, executed_stream) = _arm_execute(
        name, root=root, shadow_instrument=shadow_instrument,
        timeout_s=timeout_s, adaptive_reps=adaptive_reps,
        shard_log_dir=shard_log_dir, stage=stage,
        concurrency=concurrency)
    (gut_ok, run_error, baseline_meta, new_pairs, exempt_pairs,
     reconciliation, arm_valid, invalid_reason, invalid_evidence,
     timeout_excluded, suspected_draft) = _arm_gate(
        name, root=root, recipe=recipe, timeout_s=timeout_s,
        baseline_failures=baseline_failures, baseline_pairs=baseline_pairs,
        declared_scoped=declared_scoped, declared_bare=declared_bare,
        arm_fail_pairs=arm_fail_pairs, gut_ok=gut_ok,
        gherkin=gherkin, results=results, run_error=run_error,
        timed_out=timed_out)
    # SEE-1623 M10：零执行证据门（真实管线收集计数 + 测试流证据）。
    (arm_valid, invalid_reason, invalid_evidence, gut_ok,
     run_error) = _zero_evidence_gate(
        name, arm_valid=arm_valid, invalid_reason=invalid_reason,
        invalid_evidence=invalid_evidence, gut_ok=gut_ok,
        run_error=run_error, collected_total=collected_total,
        executed_stream=executed_stream,
        timeout_excluded=timeout_excluded)
    doc = _arm_result(
        name, root=root, prepared=prepared, gherkin=gherkin,
        arms_parallel=arms_parallel, evidence_dir=evidence_dir,
        shard_log_dir=shard_log_dir, timeout_s=timeout_s,
        adaptive_reps=adaptive_reps and gherkin is not None,
        test_attribution=test_attribution, results=results,
        run_uuid=run_uuid, wall_s=wall_s, gut_ok=gut_ok,
        run_error=run_error, timed_out=timed_out,
        invalid_evidence=invalid_evidence,
        arm_failures=arm_failures, arm_fail_pairs=arm_fail_pairs,
        new_pairs=new_pairs, exempt_pairs=exempt_pairs,
        baseline_meta=baseline_meta, reconciliation=reconciliation,
        arm_valid=arm_valid, invalid_reason=invalid_reason, reps=reps,
        plans=plans, sink_by_rel=sink_by_rel,
        manifest_by_rel=manifest_by_rel, xdg_homes=xdg_homes,
        vacuous_rels=vacuous_rels,
        suspected_draft=suspected_draft)
    if name == "gut_full":
        # SEE-1623 M10：真实收集执行面作为臂证据披露（机器可审计）。
        doc["collected_scripts"] = int(collected_total)
        doc["execution_stream"] = bool(executed_stream)
    return doc


def _ensure_gherkin_harness(root: Path) -> None:
    """SEE-1624 §SPEC-002：契约位在场断言（单根裁决下的连带简化）。

    生成测试加载位 `res://addons/gqt_gherkin/harness.gd` 是 addon 单根
    的受控源文件（KOL M1 后随 addon 入库）；缺失即布局错误 fail-loud，
    不再从旧路径复制（cp 接线退役，无双根/回退/自动复制）。"""
    dest = root / "addons" / "gqt_gherkin" / "harness.gd"
    if not dest.is_file():
        raise MeasurementError(
            f"gherkin harness contract position missing: "
            f"res://addons/gqt_gherkin/harness.gd — addon single-root "
            f"layout required (no cp wiring, no legacy fallback)")


def _gherkin_groups(keys: list[str], shards: int) -> list[list[str]]:
    """§SPEC-005 共享分片：排序去重后均衡切分为 shards 组（组数=分片数，
    组内多 key 共享 suite/进程）。keys <= shards 时退化为单 key 组。

    §SPEC-019 HIGH-4：key 一律归一（与编译产物/manifest 同口径）——
    连字符 stem 分组后仍与生成物键一致，对账不崩。"""
    ks = sorted({normalize_feature_key(k) for k in keys})
    n = max(1, int(shards or 1))
    n = min(n, len(ks)) if ks else 1
    groups: list[list[str]] = [[] for _ in range(n)]
    for i, k in enumerate(ks):
        groups[i % n].append(k)
    return [g for g in groups if g]


def _gherkin_error_result(e: Exception, groups: list[dict],
                          root: Path) -> dict:
    """异常路径：回收已建 suite 并组装 invalid 结果。
    §SPEC-025：清理失败 = 残留 = 具名 suite_residue，不得静默。"""
    residue: list[str] = []
    for g in groups:
        try:
            cleanup_suite_dir(Path(g["suite_dir"]), root)
        except OSError as ce:
            residue.append(f"{g['suite_dir']}: {ce}")
    reason = f"suite_error:{e}"
    if residue:
        reason += f" | suite_residue: {'; '.join(residue)}"
    return {"arm": "gherkin", "run_uuid": None, "wall_s": 0.0,
            "gut_ok": False, "timed_out": False, "state": "invalid",
            "invalid_reason": reason, "process_fallbacks": [],
            "bundles": 0,
            "bundles_data": {}, "reconciliation": None,
            "test_failures": {"observed": [], "observed_pairs": [],
                              "new": [], "new_pairs": [],
                              "instrumentation_intolerant": []},
            "repeats": 0, "convergence": None}


_GHERKIN_INTOL_REASON = (
    "uninstrumented comparison green while attribution-instrumented red "
    "(gherkin arm, SEE-1631 §SPEC-017 suspected instrumentation "
    "intolerance)")


def _script_key(script: str) -> "str | None":
    m = re.search(r"test_(.+)\.gd$", script.replace("\\", "/"))
    return m.group(1) if m else None


def _observed_failed_keys(result: dict, groups: list[dict]) -> list[str]:
    """共享轮观测红 key 集（§SPEC-017 对照腿的对象：只看红的 feature）。"""
    keys = {k for pair in (result.get("test_failures") or {}).get(
        "observed_pairs", []) if (k := _script_key(pair.split("::", 1)[0]))}
    return sorted(k for k in keys
                  if any(k in g["keys"] for g in groups))


def _compile_into(sd: Path, root: Path, chunk: list[str]) -> dict:
    """私有 suite 组编译 + 逐 key 重放校验（目录即选择集）。SEE-1631：
    返回 {feature_key: manifest scenario 归属条目}——suite 目录在读回段
    前被清理，feature/scenario 身份必须在编译期捕获。"""
    out = compile_keys_to_suite(root, chunk, sd)
    for k in chunk:
        replay_check(root, k, suite_dir=sd)
    return {key: (out["manifests"].get(key) or {}).get("attribution") or []
            for key in chunk}


def _finish_gherkin_result(result: dict) -> dict:
    """成功路径收口：process_fallbacks 键保留恒空（§SPEC-017——判断
    "同进程污染"的带归属插桩单例重跑已退役，feature 已全部原子化）。"""
    result["process_fallbacks"] = []
    return result


def _gherkin_uninstrumented_comparison(root: Path, failed_keys: list[str],
                                       timeout_s: int) -> dict:
    """§SPEC-017：红 feature 未插桩对照（零探针）。干净树逐 key 编译
    私有 suite 并无钩子跑 GUT：对照绿 → suspected intolerance；对照红
    → 既有失败；rc!=0 零失败对 → no_evidence（臂保持 invalid）。
    编译/预检失败 → 全员 no_evidence（fail-loud）。"""
    from godot_qa_toolkit.measurement.baseline import _parse_failing_pairs
    executions: list[dict] = []
    green: set[str] = set()
    red: set[str] = set()
    no_evidence: set[str] = set()
    preflight_error: "str | None" = None
    try:
        compile_preflight(root)
    except (AddonError, GherkinRunError) as e:
        preflight_error = str(e)
    for key in failed_keys:
        if preflight_error is not None:
            no_evidence.add(key)
            executions.append({"key": key, "rc": None,
                               "error": f"preflight: {preflight_error}"})
            continue
        # §SPEC-059a（FR-1）：私有 suite 目录经 `create_suite_dir` 创建——
        # 所有权标记是 `cleanup_suite_dir` 的删除前提（与 C3-R31 增量腿
        # 同根因同修法；此前裸 mkdir 缺标记 → 对照目录在使用方项目里
        # 只增不减）。token 保留 `cmp-` 前缀以便日志区分对照目录。
        suite_dir = create_suite_dir(
            root, run_uuid=f"cmp-{uuid.uuid4().hex[:12]}")
        xdg: "str | None" = None
        try:
            compile_keys_to_suite(root, [key], suite_dir)
            replay_check(root, key, suite_dir=suite_dir)
            gen_res = ("res://" + suite_dir.joinpath("generated")
                       .relative_to(root).as_posix())
            import tempfile as _tempfile
            xdg = _tempfile.mkdtemp(prefix="gqt-gh-cmp-")
            argv = [f"-gdir={gen_res}"]   # 零探针：无 -gpre_run_script
            from godot_qa_toolkit.measurement.shadowio import _run_one_gut
            env = dict(os.environ)
            from godot_qa_toolkit.gutexec import godot_bin_slot  # noqa: PLC0415
            godot_bin_slot.merge_into_env(env)
            env["XDG_DATA_HOME"] = xdg
            r, _w = _run_one_gut(root, argv, timeout_s, env=env,
                                 gate_root=root)
            out = (r.stdout or "") + "\n" + (r.stderr or "")
            pairs = _parse_failing_pairs(out)
            _cap = leg_cap_status(r)
            executions.append({"key": key, "rc": r.returncode,
                               "pairs": len(pairs),
                               "error": (f"[{_cap}] resource cap (named, "
                                         f"not counted)" if _cap else None),
                               "gqt_status": _cap})
            if r.returncode == 0:
                green.add(key)
            elif pairs:
                red.add(key)
            else:
                no_evidence.add(key)
        except (SuiteError, AddonError, GherkinRunError, OSError) as e:
            no_evidence.add(key)
            executions.append({"key": key, "rc": None, "error": str(e)})
        finally:
            # §SPEC-059b（FR-2）：对照 XDG 临时目录与两臂同走 §SPEC-051
            # 删除阶梯（force_rmtree）——此前用后不删，每个红 feature 每次
            # 对照在系统临时目录泄漏一个。
            if xdg is not None:
                from godot_qa_toolkit.measurement.shadowio import force_rmtree

                force_rmtree(Path(xdg), "gherkin comparison xdg")
            try:
                cleanup_suite_dir(suite_dir, root)
            except OSError:
                pass
    return {"green": green, "red": red, "no_evidence": no_evidence,
            "executions": executions}


def _gherkin_name_to_key(tf: dict) -> dict:
    """name → key 映射：Run Summary 段的未归因对（空脚本段）按同名归因对
    解析 feature key（归因对在 observed_pairs 中恒在场）。"""
    name_to_key: dict[str, str] = {}
    for pair in tf.get("observed_pairs") or []:
        script, name = pair.split("::", 1)
        k = _script_key(script)
        if k:
            name_to_key.setdefault(name, k)
    return name_to_key


def _route_gherkin_new_pairs(tf: dict, verdict: dict,
                             name_to_key: dict) -> "tuple[list, list, list, list]":
    """new_pairs 按对照结论三路路由（车道形态与 gut_full 一致——sorted
    "s::t" 对字符串，报告聚合块按 set(pairs) 消费；dict 声明草稿走
    suspected_intolerance_draft）。返回 (intolerant, pre_existing,
    kept_new_pairs, draft)。"""
    intolerant = list(tf.get("instrumentation_intolerant") or [])
    pre_existing: list[str] = []
    kept_new_pairs: list[str] = []
    draft: list[dict] = []
    for pair in tf.get("new_pairs") or []:
        script, name = pair.split("::", 1)
        k = _script_key(script) or name_to_key.get(name)
        if k in verdict["green"]:
            intolerant.append(pair)
            draft.append({"script": script, "name": name,
                          "reason": _GHERKIN_INTOL_REASON})
        elif k in verdict["red"]:
            pre_existing.append(pair)
        else:
            kept_new_pairs.append(pair)
    return intolerant, pre_existing, kept_new_pairs, draft


def _apply_gherkin_comparison(result: dict, root: Path,
                              failed_keys: list[str], timeout_s: int) -> None:
    """§SPEC-017：对照结果路由 + 臂状态按真实残集重算（H5 同语义）。

    - 对照绿：失败对迁入具名 `instrumentation_intolerant` 车道 + 声明
      草稿（stderr 披露），退出 new_failures 门禁——臂保持 valid；
    - 对照红：既有失败吸收（`pre_existing_failures` 具名），臂保持
      valid；
    - 取不到证据：失败对保持 new_failures——臂保持 invalid（fail-loud）。
    对账未执行的事实如实标注（executed=False），不虚构对账失败。"""
    verdict = _gherkin_uninstrumented_comparison(root, failed_keys,
                                                 timeout_s)
    result["gherkin_comparison"] = {
        "green": sorted(verdict["green"]), "red": sorted(verdict["red"]),
        "no_evidence": sorted(verdict["no_evidence"]),
        "executions": verdict["executions"]}
    tf = result.get("test_failures") or {}
    name_to_key = _gherkin_name_to_key(tf)
    intolerant, pre_existing, kept_new_pairs, draft = \
        _route_gherkin_new_pairs(tf, verdict, name_to_key)
    tf["instrumentation_intolerant"] = intolerant
    tf["pre_existing_failures"] = pre_existing
    tf["new_pairs"] = kept_new_pairs
    tf["new"] = sorted(p.split("::", 1)[1] for p in kept_new_pairs)
    result["test_failures"] = tf
    kept_new_pairs_set = {tuple(p.split("::", 1)) for p in kept_new_pairs}
    # C3-R2 口径：顶层失败对以 sorted "s::t" 字符串列表承载（JSON 面）
    kept_pairs = sorted(f"{s}::{t}" for (s, t) in kept_new_pairs_set)
    result["arm_fail_pairs"] = kept_pairs
    result["arm_failures"] = sorted({t for (_s, t) in kept_new_pairs_set})
    result["new_pairs"] = kept_pairs
    # 声明草稿披露（SEE-1717 M-1：草稿走证据文件并补自含忽略——stderr
    # 只留精简一行指向文件；与 gut_full 懒基线通道同形）
    if draft:
        draft_note = ""
        try:
            draft_file = Path(root) / ".qa-cache" / \
                "gqt-intolerance-draft.json"
            draft_file.parent.mkdir(parents=True, exist_ok=True)
            gi = draft_file.parent / ".gitignore"
            if not gi.exists():
                gi.write_text("*\n", encoding="utf-8")
            draft_file.write_text(
                json.dumps({"tests": draft, "coverage_limitations": []},
                           ensure_ascii=False, indent=2), encoding="utf-8")
            draft_note = (f"; declaration draft written to {draft_file} — "
                          f"rerun with --intolerant-tests {draft_file}")
        except OSError:
            draft_note = ""
        print(f"measure: gherkin suspected instrumentation intolerance — "
              f"{len(draft)} pair(s) (uninstrumented green, instrumented "
              f"red){draft_note}", file=sys.stderr)
    if not kept_new_pairs:
        # 全部红有对照结论 → 臂保持 valid（吸收/车道），对账未执行如实标注
        result["state"] = "valid"
        result["invalid_reason"] = None
        result["invalid_evidence"] = None
        result["gut_ok"] = True
    else:
        result["state"] = "invalid"
        result["invalid_reason"] = "new_failures"
    result["reconciliation"] = {"ok": None, "executed": False,
                                "skipped_reason": ("new_failures_route"),
                                "shards": []}
    result["suspected_intolerance_draft"] = draft


def run_gherkin_flow(*, root: Path, recipe: dict,
                     gherkin_keys: list[str] | None,
                     gherkin_shards: int,
                     arms_parallel: bool, gherkin_adaptive: bool,
                     arm_kwargs: dict,
                     shadow_instrument: "bool | None" = None) -> dict:
    """臂 gherkin：预检 → suite 编译/重放 → validator → 并行扇出 GUT。
    ``shadow_instrument`` 缺省 = 既有 ``arms_parallel`` 行为；SEE-1805
    D12 归属建图时由 execute_arms 显式传 True（插桩写隔离槽副本）。"""
    keys = list(gherkin_keys) if gherkin_keys else [
        f["key"] for f in recipe["gherkin_face"]["features"]]
    snapshot = snapshot_main(root)
    groups: list[dict] = []
    cleanup_done = False
    try:
        try:
            compile_preflight(root)
        except AddonError as e:
            # measure 绕过 CLI 的核心路径同样被预检守门：失败具名 invalid
            # 且无 suite 残留（由 except 分支统一回收）。
            raise GherkinRunError(f"gherkin preflight failed: {e}") from e
        _ensure_gherkin_harness(root)
        # §SPEC-005：恢复 gherkin_shards 共享分片——44 feature 已过
        # gherkin-feature-state-isolation 原子化门（SEE-1619 C1），
        # 同进程共享 suite 不再有跨 feature 残留（R1 槽位缝 + 零写入判据
        # 闭环）。shards = 共享组数，并发上限同步收敛到组数；扇出 =
        # len(groups) × reps（非 keys × reps）。
        identities: dict[str, list] = {}
        for chunk in _gherkin_groups(keys, gherkin_shards):
            sd = create_suite_dir(root)
            groups.append({"suite_dir": sd, "keys": list(chunk)})
            identities.update(_compile_into(sd, root, chunk))

        # 编译/重放（纯域）全过之后、业务扇出之前：validator 恰好一次。
        try:
            run_validator_preflight(root)
        except AddonError as e:
            raise GherkinRunError(f"gherkin preflight failed: {e}") from e

        result = run_arm("gherkin", root=root, recipe=recipe,
                         gherkin={"groups": groups, "snapshot": snapshot,
                                  "identities": identities},
                         shadow_instrument=(arms_parallel
                                            if shadow_instrument is None
                                            else shadow_instrument),
                         adaptive_reps=gherkin_adaptive,
                         concurrency=max(1, int(gherkin_shards or 1)),
                         **arm_kwargs)

        # SEE-1631 §SPEC-017（Owner 裁决）：归属插桩单例重跑退役——红了
        # 只对红的 feature 做未插桩对照（零探针、非整脸）：对照绿 = 疑似
        # 插桩不耐受（具名车道 + 声明草稿，臂保持 valid，与 gut_full H5
        # 同语义）；对照红 = 既有失败（吸收，具名）；取不到证据 = 臂保持
        # invalid（不静默转绿）。"是否同进程污染"的重跑不再存在
        # （feature 已全部原子化）；process_fallbacks 键保留恒空。
        failed = _observed_failed_keys(result, groups)
        if failed:
            _apply_gherkin_comparison(
                result, root, failed,
                timeout_s=int(arm_kwargs.get("timeout_s") or 180))

        cleanup_done = True
        return _finish_gherkin_result(result)
    except (SuiteError, GherkinRunError, MeasurementError, AddonError) as e:
        # §SPEC-025：异常路径必须连 fallback singleton suite 一并回收
        # （旧实现只清 shared groups，cleanup_done=True 跳过 finally，
        # 第二个 singleton 编译失败时前一个 singleton 目录泄漏）。
        # SEE-1631 §SPEC-007：AddonError（缺根/空 features/未知 key 在
        # 编译期被发现）同样具名转 invalid——不得裸 traceback 逃逸。
        result = _gherkin_error_result(e, groups, root)
        cleanup_done = True
        return result
    finally:
        # D22/D23：兜底清理覆盖**所有退出路径**——run_arm 等未列名异常
        # 冒泡时，本次新建的 suite 目录一并回收（异常照常传播，不吞；
        # 清理自身失败逐项写 stderr，不静默）。已显式清理的路径由
        # cleanup_done 跳过（成功路径 suites 由 run_arm 读回段清理）。
        if not cleanup_done:
            for g in groups:
                try:
                    cleanup_suite_dir(Path(g["suite_dir"]), root)
                except OSError as e:
                    print(f"measure: gherkin suite cleanup failed "
                          f"({g['suite_dir']}): {e}", file=sys.stderr)


def guard_gut_face_not_fully_excluded(recipe: dict) -> None:
    """SEE-1667 B-BUG-003（复核返工目标7）：全排除的具名失败必须在任何
    臂启动 GUT 之前——serial 与 --arms-parallel 两种形态共用本入口
    （execute_arms 顶部）；此前检查在 gut_full 臂舞台内，并行形态下
    gherkin 臂会先并发跑完 GUT 腿。"""
    from godot_qa_toolkit.measurement.errors import MeasurementError
    # P4b（r2.7）：直取 exclusion_face 单源（orchestrator 内 wrapper 为
    # 直透 re-export，arms→orchestrator 残边随本改道断开）
    from godot_qa_toolkit.measurement.exclusion_face import gut_dirs_after_exclusions

    face = list((recipe.get("gut_face") or {}).get("dirs") or [])
    dirs = gut_dirs_after_exclusions(recipe)
    if face and not dirs:
        excluded = [str(x.get("entry") or "") for x in
                    (recipe.get("exclusions") or [])
                    if x.get("scope") == "gut_dir"]
        raise MeasurementError(
            "gut_dir exclusions remove every gut_face dir — nothing left "
            f"to run (face={face}, exclusions={excluded}); adjust "
            "--exclude so at least one gut dir remains")


def execute_arms(*, root: Path, recipe: dict, arms_parallel: bool,
                 gherkin_keys: list[str] | None,
                 gherkin_shards: int, gherkin_adaptive: bool,
                 arm_kwargs: dict) -> tuple[dict, dict]:
    """双臂执行：arms_parallel 时 gherkin 臂 shadow 内插桩；D12 归属
    建图两臂强制槽内插桩；非归属行为不变。"""
    guard_gut_face_not_fully_excluded(recipe)
    kw = dict(arm_kwargs)
    gh_shadow = True if kw.get("test_attribution") else None
    if gh_shadow:
        kw["shadow_instrument"] = True
    if arms_parallel:
        from godot_qa_toolkit import runplan
        from godot_qa_toolkit.measurement.runplan_arms import (
            ArmsParallelAdapter)

        adapter = ArmsParallelAdapter(
            run_arm, run_gherkin_flow, root=root, recipe=recipe,
            arm_kw=kw, gherkin_keys=gherkin_keys,
            gherkin_shards=gherkin_shards,
            gherkin_adaptive=gherkin_adaptive, gh_shadow=gh_shadow,
            arm_kwargs=arm_kwargs)
        spec = runplan.RunSpec(
            kind=runplan.RunKind.GUT_ASSERT,
            units=("gut_full_arm", "gherkin_arm"),
            data_needs=runplan.DataNeeds(probe_mode="flags"),
            project_root=str(root))
        opts = runplan.RunOptions(
            channel="cold", parallelism=2, num_batches=2,
            explicit_batch_sizes=(1, 1), bail=False,
            perf_entry="measure_run")
        obs = runplan.execute_run(
            spec, opts, project_root=str(root),
            adapters=runplan.RunAdapters(probe_sink=adapter))
        arms_map = (obs.domain_evidence or {}).get("arms") or {}
        arm_a, arm_b = arms_map["gut_full_arm"], arms_map["gherkin_arm"]
    else:
        # 臂 gut_full：.gutconfig 面（无 -gdir——GUT 缺省读配置）
        arm_a = run_arm("gut_full", root=root, recipe=recipe, **kw)
        arm_b = run_gherkin_flow(
            root=root, recipe=recipe, gherkin_keys=gherkin_keys,
            gherkin_shards=gherkin_shards,
            arms_parallel=arms_parallel,
            gherkin_adaptive=gherkin_adaptive,
            shadow_instrument=gh_shadow,
            arm_kwargs=arm_kwargs)
    return arm_a, arm_b


def _scan_shard_problems(results, timeout_s: int, timeout_source: str):
    """§SPEC-PLANFIRST：分片级问题扫描——(launch, timeouts, unattributed)
    三类明细（超时分片带超时值与来源；不可归因分片带 rc 与输出尾部）。"""
    unattributed: list[dict] = []
    timeouts: list[dict] = []
    launch: list[dict] = []
    capped: list[dict] = []
    for r in results or []:
        ident = (r.get("plan") or {}).get("keys") or \
            (r.get("plan") or {}).get("suite_dir") or \
            f"shard#{(results or []).index(r)}"
        for rep in r.get("reps") or []:
            problem = _classify_rep_problem(rep, ident, timeout_s,
                                            timeout_source)
            if problem is None:
                continue
            kind, rec = problem
            {"timeout": timeouts, "launch": launch,
             "unattributed": unattributed,
             "capped": capped}[kind].append(rec)
    return launch, timeouts, unattributed, capped


def _classify_rep_problem(rep, ident, timeout_s: int, timeout_source: str):
    """单 rep 问题归类：None=正常；("timeout"/"launch"/"unattributed"/"capped", 记录)。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    looks_like_godot_launch_failure = _arms_mod.looks_like_godot_launch_failure
    from godot_qa_toolkit.measurement.baseline import _parse_failing_pairs

    ident = str(ident)[:120]
    # SEE-1720 M-2 余量：被上限拦下的 rep 具名归类（先于 rc 形态判定——
    # gate_wait 的 rc=None 修前会被当「正常」计数，方向最危险）
    status = rep.get("gqt_status")
    if status in ("gate_wait_timeout",):
        tail = (rep.get("out") or "").strip().splitlines()[-3:]
        return "capped", {"shard": ident, "reason": status,
                          "rc": rep.get("rc"), "tail": tail}
    if rep.get("timed_out"):
        return "timeout", {"shard": ident, "timeout_s": timeout_s,
                           "timeout_source": timeout_source}
    if rep.get("rc") in (0, None):
        return None
    tail = (rep.get("out") or "").strip().splitlines()[-3:]
    if looks_like_godot_launch_failure(rep.get("out") or ""):
        return "launch", {"shard": ident, "rc": rep.get("rc"),
                          "tail": tail}
    if not _parse_failing_pairs(rep.get("out") or ""):
        return "unattributed", {"shard": ident, "rc": rep.get("rc"),
                                "tail": tail}
    return None


def _classify_invalid(name: str, *, results, timed_out: bool,
                      run_error: bool, new_pairs: set,
                      effective_baseline: set, timeout_s: int,
                      timeout_source: str,
                      reconciliation_failed: bool) -> "tuple[str, dict | None]":
    """§SPEC-PLANFIRST 证据补强：臂 invalid 的细分原因与证据（不再只有
    通用文案）。优先级：launch_failure > shard_timeout >
    unattributed_failures > new_failures > reconciliation_failed；
    证据块带全部命中类的明细。"""
    launch, timeouts, unattributed, capped = _scan_shard_problems(
        results, timeout_s, timeout_source)
    hits: list[str] = []
    evidence: dict = {}
    if capped:
        # SEE-1720 M-2 余量：被内存/等槽上限拦下的分片——具名、不计通过
        hits.append("resource_capped")
        evidence["resource_capped_shards"] = capped
    if launch:
        hits.append("launch_failure")
        evidence["launch_failures"] = launch
    if timeouts:
        hits.append("shard_timeout")
        evidence["shard_timeouts"] = timeouts
    if unattributed:
        hits.append("unattributed_failures")
        evidence["unattributed_shards"] = unattributed
    if new_pairs:
        hits.append("new_failures")
        evidence["new_pairs"] = sorted(f"{a}::{b}" for a, b in new_pairs)
        evidence["baseline_absorbed"] = len(effective_baseline or set())
    if reconciliation_failed:
        hits.append("reconciliation_failed")
    if not hits:
        return ("run_error", {"note": "arm invalid without a classified "
                              "cause (legacy generic reason)"})
    evidence["all_causes"] = hits
    return hits[0], evidence


# SEE-1831② 拆分转发（PEP 562 动态属性解析）：非补丁搬走函数经本模块属性读取时
# 动态从新模块取回，避免静态 re-export 造成 BUILD deps 环，也不产生静态快照副本。
def __getattr__(name):
    for _m in ('arms_exec', 'arms_gate'):
        _mod = __import__(f'godot_qa_toolkit.measurement.{_m}', fromlist=['x'])
        _v = _mod.__dict__.get(name, _SENTINEL)
        if _v is not _SENTINEL:
            return _v
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_SENTINEL = object()
