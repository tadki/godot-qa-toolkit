"""SEE-1831② 臂门控判定、对账与证据/结果装配（自 measurement/arms.py 按职责整段搬移）"""
from __future__ import annotations

from pathlib import Path  # noqa: F401 — 签名注解模块级绑定
from godot_qa_toolkit.gutexec.env_config import env_get



def _zero_evidence_gate(name: str, *, arm_valid: bool, invalid_reason,
                        invalid_evidence, gut_ok: bool, run_error: bool,
                        collected_total: int, executed_stream: bool,
                        timeout_excluded) -> tuple:
    """SEE-1623 M10：gut_full 的零执行证据门（真实管线）。

    - 收集 0 个测试脚本（tests 目录存在但零测试，F3）→ `empty_test_face`；
    - 收集 >0 但全部 rep 无 GUT 测试流（引擎 rc=0 零输出等）→
      `no_execution_evidence`（零执行证据不得判 valid 臂）。
    仅当臂当前 valid、无其它具名 invalid 原因且无超时排除时生效；
    gherkin 臂不参与（R-3 取证：零输出由对账 R2 挡住 →
    reconciliation_failed，零证据门扩臂属预加防线，已撤）。"""
    if (name != "gut_full" or not arm_valid or invalid_reason is not None
            or timeout_excluded):
        return arm_valid, invalid_reason, invalid_evidence, gut_ok, run_error
    if collected_total == 0:
        reason = "empty_test_face"
        note = ("selection collected 0 test scripts — no execution "
                "evidence is possible for this face; add tests or fix "
                "the tests glob/recipe")
    elif not executed_stream:
        reason = "no_execution_evidence"
        note = ("engine produced no GUT run stream for the collected "
                f"{collected_total} test script(s) (e.g. rc=0 with empty "
                "engine output) — execution cannot be attested; check the "
                "godot binary and engine stdout")
    else:
        return arm_valid, invalid_reason, invalid_evidence, gut_ok, run_error
    return (False, reason,
            {"note": note, "all_causes": [reason],
             "collected_scripts": int(collected_total)},
            False, True)


def _gate_ctx(baseline_failures, baseline_pairs: set,
              arm_fail_pairs: set, declared_scoped: set,
              declared_bare: set) -> tuple:
    """§SPEC-060a/064a 门控上下文：臂内生效基线 = 显式参数（或空）；
    Summary 段 ("", t) 是同 run 内已归因失败 (s, t) 的回显（同一失败的
    第二种披露形态）——其归因实例已被基线吸收或声明豁免时随同覆盖。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    _pairs_sha256 = _arms_mod._pairs_sha256
    def _exempt(p: tuple[str, str]) -> bool:
        if p in declared_scoped:
            return True
        return p[0] == "" and p[1] in declared_bare

    effective_baseline = set(baseline_pairs)
    baseline_meta: dict | None = None
    if baseline_failures is not None:
        baseline_meta = {"method": "explicit_param",
                         "count": len(effective_baseline),
                         "pairs": sorted([list(p) for p in effective_baseline]),
                         "sha256": _pairs_sha256(effective_baseline)}
    covered_attributed_names = {
        t for (s, t) in arm_fail_pairs
        if s and ((s, t) in effective_baseline
                  or (s, t) in declared_scoped)}

    def _covered(p: tuple[str, str]) -> bool:
        if _exempt(p) or p in effective_baseline:
            return True
        return p[0] == "" and p[1] in covered_attributed_names

    new_pairs = {p for p in arm_fail_pairs if not _covered(p)}
    exempt_pairs = {p for p in arm_fail_pairs if _exempt(p)}
    return effective_baseline, baseline_meta, new_pairs, exempt_pairs


def _suspected_draft(pairs: set) -> list:
    """SEE-1623 H5：疑似插桩不耐受 → --intolerant-tests 声明草稿
    （与声明配置同构：script 缺省 = bare-name 形态，仅豁免未归因失败）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    _SUSPECT_INTOL_REASON = _arms_mod._SUSPECT_INTOL_REASON
    out: list = []
    for s, t in sorted(pairs):
        entry = {"name": t, "reason": _SUSPECT_INTOL_REASON}
        if s:
            entry = {"script": s, **entry}
        out.append(entry)
    return out


def _lazy_absorption_meta(lazy_pairs: set, baseline_meta: dict) -> dict:
    """SEE-1623 M11：懒吸收与预检路径（status=partial + EXCLUDED by name）
    披露对齐（自 _lazy_baseline_merge 原样搬移）——被基线吸收的红测试具名
    在场，不再只有「only NEW failures gate」一句话而无名单。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    _BASELINE_TOP_N = _arms_mod._BASELINE_TOP_N
    sys = _arms_mod.sys
    meta = {**baseline_meta, "status": "partial",
            "excluded_tests": sorted(
                f"{s}::{t}" for (s, t) in lazy_pairs)}
    named = ", ".join(sorted(
        f"{s}::{t}" for (s, t) in lazy_pairs)[:_BASELINE_TOP_N]
        or [""])
    print(f"measure: lazy baseline ABSORBED {len(lazy_pairs)} "
          f"pre-existing failing pair(s) EXCLUDED by name "
          f"(top-{min(len(lazy_pairs), _BASELINE_TOP_N)}: {named}); "
          f"baseline marked partial", file=sys.stderr)
    return meta


def _new_pairs_after_absorption(arm_fail_pairs: set, declared_scoped: set,
                                effective_baseline: set) -> set:
    """§SPEC-064a：懒基线吸收后的新增失败重算（自 _lazy_baseline_merge
    原样搬移）——归因实例被基线/声明覆盖时，其未归因回显随之吸收。"""
    covered_attributed_names = {
        t for (s, t) in arm_fail_pairs
        if s and ((s, t) in effective_baseline
                  or (s, t) in declared_scoped)}

    def _covered(p: tuple[str, str]) -> bool:
        if p in declared_scoped or p in effective_baseline:
            return True
        return p[0] == "" and p[1] in covered_attributed_names

    return {p for p in arm_fail_pairs if not _covered(p)}


def _classify_suspected_intolerance(new_pairs: set,
                                    draft_path: "Path | str | None" = None
                                    ) -> set:
    """SEE-1623 H5：懒基线实测证明「未插桩通过、插桩失败」的失败 → 疑似
    插桩不耐受车道（自 _lazy_baseline_merge 原样搬移）。身份规范化复用
    M8 单一出处 canonical_failure_pairs（同一失败的双形态只保留归因形态，
    车道计数不翻倍）。
    SEE-1717 §SPEC-017：声明草稿走证据文件（draft_path），stderr 只留
    精简一行（不再内联 JSON）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    json = _arms_mod.json
    sys = _arms_mod.sys
    from godot_qa_toolkit.measurement.baseline import canonical_failure_pairs

    suspected = canonical_failure_pairs(new_pairs)
    draft = _suspected_draft(suspected)
    if draft_path is not None:
        try:
            draft_path = Path(draft_path)
            draft_path.parent.mkdir(parents=True, exist_ok=True)
            # SEE-1717 M-1：首次触达项目的 .qa-cache 无自含忽略——草稿写入
            # 前补 `.gitignore`（内容 ``*``），中断后 git status 保持空。
            gi = draft_path.parent / ".gitignore"
            if not gi.exists():
                gi.write_text("*\n", encoding="utf-8")
            draft_path.write_text(
                json.dumps({"tests": draft, "coverage_limitations": []},
                           ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            # 草稿落盘失败不阻断中断路径（伪 root/只读树）：走不带路径的
            # 精简行，如实说明草稿没有写出（SEE-1728 CR-L1，不再出现
            # "written to None"）。
            print(f"measure: {len(suspected)} failing pair(s) classified "
                  f"suspected_instrumentation_intolerance (pass "
                  f"uninstrumented baseline, fail instrumented) — routed "
                  f"out of new_failures; declaration draft not written "
                  f"(draft path unwritable) — rerun with --intolerant-tests "
                  f"once the draft path is writable", file=sys.stderr)
            return suspected
        print(f"measure: {len(suspected)} failing pair(s) classified "
              f"suspected_instrumentation_intolerance (pass "
              f"uninstrumented baseline, fail instrumented) — routed "
              f"out of new_failures; declaration draft written to "
              f"{draft_path} — rerun with --intolerant-tests {draft_path}",
              file=sys.stderr)
    else:
        print(f"measure: {len(suspected)} failing pair(s) classified "
              f"suspected_instrumentation_intolerance (pass "
              f"uninstrumented baseline, fail instrumented) — routed "
              f"out of new_failures",
              file=sys.stderr)
    return suspected


def _lazy_baseline_merge(name: str, root: Path, recipe: dict,
                         timeout_s: int, arm_fail_pairs: set,
                         declared_scoped: set, effective_baseline: set,
                         new_pairs: set,
                         baseline_failures,
                         baseline_meta: dict | None) -> tuple:
    """§SPEC-064a 懒获取（成本裁定）：绿臂零额外 GUT；观测到失败且未
    显式提供基线时才跑一次同面无插桩 GUT 取基线并复核。获取失败 → 具名
    stderr + 臂保持 invalid（fail-loud，不按空基线静默转绿）。
    gherkin 臂不得继承 gut_full 的懒基线（其失败保持可见）。

    SEE-1623 H5：懒基线实测后仍新增的失败 = 实测证明「未插桩通过、插桩
    失败」——按 suspected_instrumentation_intolerance 迁出 new_failures
    门禁，入具名不耐受车道并附 --intolerant-tests 声明草稿（gut_full
    限定；获取失败无实测证明不分类，fail-loud 语义不弱化）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    MeasurementError = _arms_mod.MeasurementError
    Path = _arms_mod.Path
    sys = _arms_mod.sys
    # P4b（§SPEC-005 r2.7）：懒基线唯一实现迁 measurement/baseline
    from godot_qa_toolkit.measurement.baseline import acquire_lazy_baseline, gutconfig_face_args

    suspected: set = set()
    if not (name == "gut_full" and new_pairs
            and baseline_failures is None):
        return effective_baseline, baseline_meta, new_pairs, suspected
    try:
        lazy_pairs, baseline_meta = acquire_lazy_baseline(
            root, gutconfig_face_args(recipe), timeout_s)
    except MeasurementError as e:
        print(f"measure: {e} — observed failures stay unabsorbed; "
              f"arm {name} invalid (fail-loud)", file=sys.stderr)
        baseline_meta = None  # 懒获取失败：基线披露缺席（fail-loud 已声明）
    else:
        effective_baseline = effective_baseline | set(lazy_pairs)
        if lazy_pairs:
            baseline_meta = _lazy_absorption_meta(lazy_pairs, baseline_meta)
        new_pairs = _new_pairs_after_absorption(
            arm_fail_pairs, declared_scoped, effective_baseline)
        print(f"measure: lazy baseline {baseline_meta['count']} "
              f"failing pairs acquired uninstrumented "
              f"({baseline_meta['wall_s']}s) — only NEW failures "
              f"gate the arm", file=sys.stderr)
        if new_pairs:
            suspected = _classify_suspected_intolerance(
                new_pairs,
                draft_path=root / ".qa-cache" / "gqt-intolerance-draft.json")
            new_pairs = set()
    return effective_baseline, baseline_meta, new_pairs, suspected


def _arm_reconcile(root: Path, gherkin: dict | None, results: list[dict],
                   run_error: bool) -> tuple:
    """§SPEC-035 对账：分片组逐 rep 对账（rep 间独立进程独立输出），
    任一 false → 臂 invalid；§SPEC-063b：结构对账失败必须传入 union
    失败哨兵（run_error）——对账失败不得静默出分。suite 目录清理。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    cleanup_suite_dir = _arms_mod.cleanup_suite_dir
    reconcile = _arms_mod.reconcile
    reconciliation = None
    arm_valid = not run_error
    invalid_reason = None
    gut_ok_delta = False
    if gherkin is not None and not run_error:
        recs = []
        ok_all = True
        for r in results:
            for rep in r["reps"]:
                rec = reconcile(
                    root, r["plan"]["suite_dir"], r["plan"]["keys"],
                    rep["out"], replay_ok=True,
                    main_snapshot=gherkin["snapshot"])
                recs.append(rec)
                ok_all = ok_all and bool(rec.get("ok"))
        reconciliation = {"ok": ok_all, "shards": recs}
        if not ok_all:
            arm_valid = False
            invalid_reason = "reconciliation_failed"
            gut_ok_delta = True
            run_error = True
    if gherkin is not None:
        for r in results:
            if r["plan"].get("suite_dir") is not None:
                cleanup_suite_dir(Path(r["plan"]["suite_dir"]), root)
    return (reconciliation, arm_valid, invalid_reason, gut_ok_delta,
            run_error)


def _bundle_with_evidence(prepared_item: dict, rel: str, name: str,
                          run_uuid: str, hits_lines: list,
                          probes_fired: int, gut_ok: bool, run_error: bool,
                          timed_out: bool, vacuous: bool,
                          evidence_dir) -> dict:
    """单文件 bundle 构建与 evidence 落盘（批式同臂共享 run_uuid——
    evidence 文件名必须带 per-file 后缀防互相覆盖，R3 实证缺陷）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    MeasurementError = _arms_mod.MeasurementError
    build_bundle = _arms_mod.build_bundle
    build_run_record = _arms_mod.build_run_record
    file_key8 = _arms_mod.file_key8
    update_run_record = _arms_mod.update_run_record
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    write_bundle = _arms_mod.write_bundle
    write_run_record = _arms_mod.write_run_record
    bundle = build_bundle(
        run_uuid=run_uuid, file_path="res://" + rel,
        gd_source=prepared_item["src"], tests_glob=None,
        registry=prepared_item["registry"],
        probe_manifest=prepared_item["probe_manifest"],
        hits_lines=hits_lines, probes_fired=probes_fired,
        gut_ok=gut_ok, run_error=run_error, timeout=timed_out,
        zero_tests=False, vacuous=vacuous, arm=name)
    if evidence_dir is not None:
        suffix = f"-{file_key8(rel)}"
        record = build_run_record(
            run_uuid=run_uuid, file_path="res://" + rel,
            gd_source=prepared_item["src"], tests_glob=None,
            probe_manifest=prepared_item["probe_manifest"], arm=name)
        # §SPEC-070 FR-5：不再写入 sink_path——批式 sink 在分片
        # XDG 下且读回即消费，指向 evidence_dir/<sink> 是不存在
        # 位置的虚假路径
        try:
            write_run_record(evidence_dir, record, name_suffix=suffix)
            write_bundle(evidence_dir, bundle, name_suffix=suffix)
            update_run_record(evidence_dir, run_uuid, name_suffix=suffix,
                              status="bundle_written")
        except OSError as e:
            # SEE-1666 §SPEC-007（QA F2）：--evidence-dir 不可写是失败，
            # 不静默跳过——转 MeasurementError 经 CLI 既有 measurement_
            # error 出口走具名信封；臂的插桩恢复由上层既有 finally 完成。
            raise MeasurementError(
                f"evidence record write failed: {evidence_dir}: {e}") from e
    return bundle


def _gherkin_rep_plan(gherkin_repeats: int, adaptive: bool,
                      has_gherkin: bool) -> int:
    """§SPEC-051 轮数旋钮（纯函数单源）：默认（自适应关）只跑一遍；
    自适应开 → 上限遍数（`--gherkin-repeats`，缺省 3，下限 1）；无
    gherkin 臂（gut_full）恒单轮。"""
    if not has_gherkin:
        return 1
    if not adaptive:
        return 1
    return max(1, int(gherkin_repeats))


def _arm_gate(name: str, *, root: Path, recipe: dict, timeout_s: int,
              baseline_failures, baseline_pairs, declared_scoped,
              declared_bare, arm_fail_pairs, gut_ok, gherkin,
              results, run_error, timed_out: bool = False,
              timeout_excluded: "list[dict] | None" = None,
              all_keys: "list[str] | None" = None,
              timeout_s_source: str = "parameter") -> tuple:
    """§SPEC-060a/061b/063c 门控（树已还原=无插桩；懒基线获取在此执行）：
    新增失败门控 + 具名排除按 (script, test) 身份吸收 + reconcile。
    返回 (gut_ok, run_error, baseline_meta, new_pairs, exempt_pairs,
    reconciliation, arm_valid, invalid_reason)。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _classify_invalid = _arms_mod._classify_invalid
    os = _arms_mod.os
    sys = _arms_mod.sys
    declared_scoped = declared_scoped or set()
    declared_bare = declared_bare or set()
    baseline_pairs = baseline_pairs or set()
    (effective_baseline, baseline_meta, new_pairs, exempt_pairs) = \
        _gate_ctx(baseline_failures, baseline_pairs, arm_fail_pairs,
                  declared_scoped, declared_bare)
    (effective_baseline, baseline_meta, new_pairs, suspected_pairs) = \
        _lazy_baseline_merge(
            name, root, recipe, timeout_s, arm_fail_pairs, declared_scoped,
            effective_baseline, new_pairs, baseline_failures,
            baseline_meta)
    # SEE-1623 H5：疑似不耐受对入具名车道（observed 非空），不进
    # new_failures 门禁；草稿随臂文档出报告块。
    exempt_pairs = set(exempt_pairs) | suspected_pairs
    suspected_draft = _suspected_draft(suspected_pairs) if suspected_pairs \
        else None
    excluded: list[dict] = []
    # §SPEC-TIMEOUT-ADAPT：超时分片按名排除（partial），非 run_error——
    # 仅排除后无可用测试才整体拒绝（判定在 _arm_fail_scan）
    if timeout_excluded:
        excluded += [dict(e, timeout_s=timeout_s,
                          timeout_s_source=timeout_s_source)
                     for e in timeout_excluded]
        print(f"measure: shard_timeout — "
              f"{sum(len(e.get('keys') or []) for e in timeout_excluded)} "
              f"test(s) EXCLUDED by name; mapping marked partial",
              file=sys.stderr)
    # §SPEC-TIMEOUT-ADAPT：EXPLICIT_PARTIAL_CONTINUE 接线（中断报告
    # 选项 c）——显式 env 下新增失败按名排除继续（partial），不中断
    if new_pairs and env_get("GQT_MEASUREMENT_EXPLICIT_PARTIAL_CONTINUE", "").strip() \
            not in ("", "0", "false"):
        excluded.append({"reason": "explicit_partial_continue",
                         "keys": sorted(f"{a}::{b}" for a, b in new_pairs)})
        print(f"measure: EXPLICIT_PARTIAL_CONTINUE — {len(new_pairs)} new "
              f"failing pair(s) EXCLUDED by name; mapping marked partial",
              file=sys.stderr)
        new_pairs = set()
    if new_pairs:
        gut_ok = False
        run_error = True
    (reconciliation, arm_valid, invalid_reason, gut_ok_delta,
     run_error) = _arm_reconcile(root, gherkin, results, run_error)
    gut_ok = gut_ok and not gut_ok_delta
    # §SPEC-PLANFIRST 证据补强：invalid 时细分原因 + 证据块（不再只有
    # 通用「new failures gate the build」文案）
    invalid_evidence = None
    if not arm_valid:
        invalid_reason, invalid_evidence = _classify_invalid(
            name, results=results, timed_out=timed_out, run_error=run_error,
            new_pairs=new_pairs, effective_baseline=effective_baseline,
            timeout_s=timeout_s,
            timeout_source=f"parameter timeout_s={timeout_s}s",
            reconciliation_failed=(invalid_reason
                                   == "reconciliation_failed"))
    return (gut_ok, run_error, baseline_meta, new_pairs, exempt_pairs,
            reconciliation, arm_valid, invalid_reason, invalid_evidence,
            excluded, suspected_draft)


def _arm_state_block(arm_valid: bool, run_error: bool, invalid_reason,
                     timed_out: bool, timeout_excluded,
                     invalid_evidence=None) -> dict:
    """§SPEC-TIMEOUT-ADAPT：state/invalid_reason/evidence/excluded 块。

    仅超时排除（partial，无其它 invalid 原因）→ 臂仍 valid，partial
    语义由 excluded_tests 披露承载；invalid_reason 不再回退 shard_timeout
    （排除已按名披露，不虚构 reason）。"""
    only_timeout = (timed_out and not run_error
                    and invalid_reason is None and timeout_excluded)
    return {
        "state": ("valid" if (arm_valid or only_timeout) else "invalid"),
        "invalid_reason": (invalid_reason
                           if invalid_reason is not None
                           else (None if only_timeout
                                 else ("run_error" if run_error else None))),
        "invalid_evidence": invalid_evidence,
        "excluded_tests": timeout_excluded or [],
    }


def _lazy_absorbed_names(baseline_meta: "dict | None") -> "list[str]":
    """§SPEC-026：懒基线吸收的既有失败名（s::t 列表）；非 partial = []。"""
    if not baseline_meta or baseline_meta.get("status") != "partial":
        return []
    out = []
    for p in baseline_meta.get("excluded_tests") or []:
        out.append(p if isinstance(p, str) else f"{p[0]}::{p[1]}")
    return out


def _arm_doc(name: str, run_uuid: str, wall_s: float, gut_ok: bool,
             timed_out: bool, arm_valid: bool, invalid_reason, run_error: bool,
             baseline_meta, arm_failures, arm_fail_pairs, new_pairs,
             exempt_pairs, reps: int, convergence, adaptive_rounds_used,
             arms_parallel: bool, attribution, bundles: dict,
             reconciliation, plans: list, results,
             invalid_evidence: "dict | None" = None,
             timeout_excluded: "list[dict] | None" = None) -> dict:
    """结果文档组装（键序 = 结果 JSON 契约）。"""
    return {
        "arm": name, "run_uuid": run_uuid, "wall_s": round(wall_s, 3),
        "gut_ok": gut_ok, "timed_out": timed_out,
        **_arm_state_block(arm_valid, run_error, invalid_reason, timed_out,
                           timeout_excluded, invalid_evidence),
        "invalid_evidence": invalid_evidence,
        # SEE-1631 §SPEC-026：懒基线吸收的 partial 披露与 stderr 一致地
        # 落到臂文档（absorbed names 并入 excluded_tests，partial=true）
        "excluded_tests": ((timeout_excluded or [])
                           + _lazy_absorbed_names(baseline_meta)),
        "partial": bool(_lazy_absorbed_names(baseline_meta))
        if name == "gut_full" and baseline_meta
        and baseline_meta.get("status") == "partial"
        else bool(timeout_excluded or []),
        "baseline_failures_meta": baseline_meta,
        "test_failures": {"observed": sorted(arm_failures),
                          "observed_pairs": sorted(
                              f"{s}::{t}" for (s, t) in arm_fail_pairs),
                          "new": sorted({t for (_s, t) in new_pairs}),
                          "new_pairs": sorted(
                              f"{s}::{t}" for (s, t) in new_pairs),
                          "instrumentation_intolerant": sorted(
                              f"{s}::{t}" for (s, t) in exempt_pairs)},
        # §SPEC-062C：验收臂 N 次重复与收敛披露（gut_full 恒单轮）
        "repeats": reps,
        "convergence": convergence,
        "adaptive_rounds_used": adaptive_rounds_used,
        "arms_parallel": arms_parallel,
        "attribution": attribution,
        "bundles": len(bundles), "bundles_data": bundles,
        "reconciliation": reconciliation,
        "shards": len(plans),
        "shadowed": True,
        # §SPEC-071 H1：shadow symlink 消解计数显式披露
        "shadow_disclosure": {
            "symlinks_dereferenced": sum(
                r.get("shadow_disclosure", {}).get(
                    "symlinks_dereferenced", 0) for r in results),
            "dangling_links_removed": sum(
                r.get("shadow_disclosure", {}).get(
                    "dangling_links_removed", 0) for r in results),
        },
    }


def _arm_result(name: str, *, root: Path, prepared: dict, gherkin,
                arms_parallel: bool, evidence_dir, shard_log_dir: str | None,
                timeout_s: int, adaptive_reps: bool, test_attribution: bool,
                results, run_uuid: str, wall_s: float, gut_ok: bool,
                run_error: bool, timed_out: bool, arm_failures,
                arm_fail_pairs, new_pairs, exempt_pairs, baseline_meta,
                reconciliation, arm_valid: bool, invalid_reason, reps: int,
                plans: list, sink_by_rel: dict, manifest_by_rel: dict,
                xdg_homes: list[str], vacuous_rels: list,
                invalid_evidence: "dict | None" = None,
                timeout_excluded: "list[dict] | None" = None,
                suspected_draft: "list | None" = None) -> dict:
    """读回段：convergence/bundles/attribution（xdg 清理前读回归属）→
    vacuous 车道 → 结果文档组装（键序 = 结果 JSON 契约）。"""
    _arms_mod = __import__("godot_qa_toolkit.measurement.arms", fromlist=["x"])  # noqa: PLC0415
    Path = _arms_mod.Path
    _arm_readback = _arms_mod._arm_readback
    sys = _arms_mod.sys
    convergence, attribution, bundles = _arm_readback(
        name, root=root, prepared=prepared, gherkin=gherkin,
        test_attribution=test_attribution, results=results,
        run_uuid=run_uuid, reps=reps, sink_by_rel=sink_by_rel,
        manifest_by_rel=manifest_by_rel, xdg_homes=xdg_homes, gut_ok=gut_ok,
        run_error=run_error, timed_out=timed_out, vacuous_rels=vacuous_rels,
        evidence_dir=evidence_dir, shard_log_dir=shard_log_dir)
    # C3-R5 项3：本行为臂阶段中间态（对账/吸收前的初步分类）——最终
    # 态以产物 arms_state 为准（红可经懒基线吸收/车道化翻 valid）
    print(f"measure: arm={name} done state="
          f"{'valid' if arm_valid else 'invalid'} (pre-reconciliation "
          f"intermediate; final state in artifact arms_state) "
          f"wall_s={round(wall_s, 1)}", file=sys.stderr)
    adaptive_rounds_used = max(
        (len(r["reps"]) for r in results), default=0) if adaptive_reps else None
    doc = _arm_doc(
        name, run_uuid, wall_s, gut_ok, timed_out, arm_valid, invalid_reason,
        run_error, baseline_meta, arm_failures, arm_fail_pairs, new_pairs,
        exempt_pairs, reps, convergence, adaptive_rounds_used, arms_parallel,
        attribution, bundles, reconciliation, plans, results,
        invalid_evidence=invalid_evidence,
        timeout_excluded=timeout_excluded)
    if suspected_draft:
        # SEE-1623 H5：声明草稿随臂文档出报告块（空 = 键缺席，零契约噪音）
        doc["suspected_intolerance_draft"] = suspected_draft
    return doc
