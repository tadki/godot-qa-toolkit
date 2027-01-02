"""§SPEC-070/071 剖析聚合与对比机制纯函数（合成 dict 进、dict 出，零子进程/零文件副作用）。

供 check_see1825_phase_profile.py、check_see1825_phase_speeddown.py 与判别单测调用。
"""

from __future__ import annotations

MIN_COVERAGE = 0.9
MAX_COVERAGE = 1.1
PROFILE_STAGES = ("templates", "instrument_and_slot_prep", "harvest_writeback")
NONEXEC_STAGES = ("selection", "templates", "instrument_and_slot_prep",
                  "harvest_writeback", "freshness_recheck")
REQUIRED_STAGES = ("selection", "templates", "instrument_and_slot_prep",
                   "harvest_writeback", "freshness_recheck")
VOLATILE_FIELDS = frozenset({
    "duration_s", "wall_s", "walls_s", "prep_s", "total_wall_s", "outer_wall_s",
    "measured_at", "time", "ts", "timestamp", "calibration_measured_at",
    "stall_s", "startup_overhead_s", "ideal_work_s", "startup_budget_s",
    "min_batch_work_over_c",
})


def norm_rel(p: str) -> str:
    return str(p or "").strip().removeprefix("res://").lstrip("/")


def aggregate_substeps(substeps: list, stage_total_s: float,
                       min_coverage: float = MIN_COVERAGE,
                       max_coverage: float = MAX_COVERAGE) -> dict:
    rows = []
    total = 0.0
    bad = []
    for s in substeps or []:
        d = float(s.get("duration_s") or 0.0)
        if d < 0:
            bad.append(f"{s.get('name')}: negative duration")
        total += d
        rows.append({"name": s.get("name"), "duration_s": round(d, 4),
                     "workload": dict(s.get("workload") or {})})
    base = float(stage_total_s or 0.0)
    coverage = round(total / base, 4) if base > 0 else None
    ok = coverage is not None and float(min_coverage) <= coverage <= float(max_coverage) and not bad
    reason = ""
    if coverage is None:
        reason = "stage total is zero"
    elif coverage < float(min_coverage):
        reason = f"substeps cover only {coverage:.2f} of stage wall (< {min_coverage}) — attribution incomplete"
    elif coverage > float(max_coverage):
        reason = f"substeps cover {coverage:.2f} of stage wall (> {max_coverage}) — possible double counting"
    for b in bad:
        reason = (reason + "; " + b) if reason else b
    return {"substep_total_s": round(total, 4), "stage_total_s": base,
            "coverage": coverage, "items": rows, "ok": ok, "reason": reason}


def aggregate_concurrent_substeps(substeps: list, stage_total_s: float,
                                  min_coverage: float = MIN_COVERAGE) -> dict:
    rows = []
    peak = 0.0
    for s in substeps or []:
        d = float(s.get("duration_s") or 0.0)
        peak = max(peak, d)
        rows.append({"name": s.get("name"), "duration_s": round(d, 4),
                     "workload": dict(s.get("workload") or {})})
    base = float(stage_total_s or 0.0)
    coverage = round(peak / base, 4) if base > 0 else None
    ok = coverage is not None and coverage >= float(min_coverage)
    reason = "" if ok else (f"peak substep covers only {coverage:.2f} of stage wall (< {min_coverage})"
                            if coverage is not None else "stage total is zero")
    return {"substep_total_s": round(peak, 4), "stage_total_s": base,
            "coverage": coverage, "items": rows, "ok": ok, "reason": reason}


def templates_decomposition(parent_items, stage_wall_s, n_templates_files=0,
                            workers=1, parallel=False) -> dict:
    """D-026 并行模板段归因：进程池 worker 内的叶子不会回传父进程——父进程
    可见叶子照旧保留，剩余未覆盖墙钟记为一项进程池整体准备（名字含
    process_pool、不叫 glue），workload 写明模板文件数、池 worker 数及
    「未逐文件回收计时」（per_file_timing_recovered=False）。串行路径
    不加该项；覆盖、残差、不过计全部沿用 decompose_leg 原口径（叶子之和
    超墙钟仍判 over 与 ok=False）。"""
    items = [{"name": str(s.get("name")),
              "duration_s": round(float(s.get("duration_s") or 0.0), 4),
              "workload": dict(s.get("workload") or {})} for s in (parent_items or [])]
    wall = float(stage_wall_s or 0.0)
    if parallel and wall > 0:
        covered = sum(i["duration_s"] for i in items)
        rem = round(max(0.0, wall - covered), 4)
        if rem > 0:
            items.append({
                "name": "process_pool_prepare",
                "duration_s": rem,
                "workload": {"n_templates_files": int(n_templates_files or 0),
                             "workers": int(workers or 1),
                             "per_file_timing_recovered": False},
            })
    return decompose_leg(items, wall)


def reject_side_outliers(values, keep_min: int = 3, max_dev: float = 0.30) -> tuple:
    """D-029 多组交替剔除规则：同侧各轮的外层墙钟偏离本侧中位数超过
    ``max_dev`` 的轮剔除，重算中位并迭代到稳定；每侧至少保留 ``keep_min``
    轮，留不够判「测量不足」。返回 ``(kept_idx, rejected, median,
    insufficient)``——``rejected`` 为 ``(原索引, 值, 原因)`` 列表，
    ``median`` 只由留下的轮计算。每次迭代只剔偏离最大的一轮，避免把好轮
    一次性带走。"""
    vals = [float(v) for v in (values or [])]
    idxs = list(range(len(vals)))
    rejected = []
    while idxs:
        med = median_of([vals[i] for i in idxs])
        far = [i for i in idxs if med > 0 and abs(vals[i] - med) / med > max_dev]
        if not far:
            return idxs, rejected, med, len(idxs) < keep_min
        worst = max(far, key=lambda i: abs(vals[i] - med))
        rejected.append((worst, vals[worst],
                         f"偏离本侧中位数 {med} 超过 {max_dev:.0%}"))
        idxs.remove(worst)
        if len(idxs) < keep_min:
            return idxs, rejected, median_of([vals[i] for i in idxs]), True
    return [], rejected, 0.0, True


def capacity_gate_decision(lanes, waited_s, max_wait_s: float = 600.0) -> str:
    """D-030 容量闸决策：产品容量路数 >0 → 立即跑；为 0 且等待未达上限 →
    继续等；为 0 且等待已达上限 → 停（宿主满载，产品预算判 0 lanes）。"""
    if int(lanes or 0) > 0:
        return "run"
    return "wait" if float(waited_s) < float(max_wait_s) else "stop"


def round_eq_root(round_dict) -> str:
    """等价读取优先级（D-030）：`eq_snapshot`（随报告留档、不随工作区删除
    存活的账本快照）优先于 `eq_root`，再退回 `root`；全空返回空串。"""
    rd = round_dict or {}
    for key in ("eq_snapshot", "eq_root", "root"):
        v = rd.get(key)
        if v:
            return str(v)
    return ""


def parallel_templates_active(n_targets: int, workers: int, min_files) -> bool:
    """并行模板判定纯函数：基线旧模块缺阈值常量时 min_files 为 None，
    一律判非并行（串行原路径），避免跨版本 AttributeError。"""
    return (min_files is not None and int(n_targets or 0) >= int(min_files)
            and int(workers or 0) > 0)


def build_round_args(scenario: str, version: str, root_str: str,
                     fixture_scale: str = "", warmup: bool = False) -> list:
    """轮参数纯函数（§SPEC-075④＋D-026 批次裁决）：KOL 普通复制件分支与
    夹具 existing-copy 分支里，基线轮一律追加 --skip-coverage（基线旧代码
    缺新剖析缝隙，不做覆盖与残差校验），受验轮一律不带；预热轮走夹具
    生成参数且不带 --skip-coverage。"""
    args = ["--project-root", str(root_str), "--scenario", str(scenario)]
    if fixture_scale and warmup:
        args += ["--fixture", str(fixture_scale), "--small-root", str(root_str)]
    elif version == "baseline":
        args.append("--skip-coverage")
    return args


def decompose_leg(substep_records: list, leg_wall_s: float) -> dict:
    """§SPEC-074①（停点 B 二审第 3 项）：`_residual_uncovered` 不计入
    子步之和——`substep_total_s` 只含真实子步；残差单列 `residual_s` 与
    `residual_ratio`（≤0.3 才算覆盖合格）；`coverage` 按真实子步计算。"""
    items = [{"name": str(s.get("name")), "duration_s": round(float(s.get("duration_s") or 0.0), 4),
              "workload": dict(s.get("workload") or {})} for s in (substep_records or [])]
    s_sum = round(sum(i["duration_s"] for i in items), 4)
    wall = float(leg_wall_s or 0.0)
    resid = round(max(0.0, wall - s_sum), 4)
    over = s_sum > wall * 1.01 + 0.05
    zero_work = wall == 0.0 and s_sum <= 0.05
    ratio = round(resid / wall, 4) if wall > 0 else 0.0
    cov = (round(s_sum / wall, 4) if wall > 0 else (1.0 if zero_work else None))
    ok = (not over) and ((wall > 0 and s_sum >= wall * MIN_COVERAGE and ratio <= 0.3)
                         or zero_work)
    return {"wall_s": round(wall, 4), "substep_total_s": s_sum,
            "residual_s": resid, "residual_ratio": ratio,
            "over": over, "coverage": cov, "ok": ok, "items": items}


def overlap_concurrency(windows: list, span: tuple) -> dict:
    wins = [(float(a), float(b)) for a, b in (windows or []) if float(b) > float(a)]
    if not wins:
        return {"windows": 0, "peak_concurrency": 0, "effective_concurrency": 0.0}
    s0, s1 = float(span[0]), float(span[1])
    if s1 <= s0:
        s0 = min(a for a, _ in wins)
        s1 = max(b for _, b in wins)
    events = []
    for a, b in wins:
        events.append((a, 1))
        events.append((b, -1))
    events.sort(key=lambda e: (e[0], e[1]))
    cur = 0
    peak = 0
    busy = 0.0
    last_t = None
    for t, delta in events:
        if last_t is not None and t > last_t and cur > 0:
            busy += t - last_t
        cur += delta
        peak = max(peak, cur)
        last_t = t
    span_len = (s1 - s0) if s1 > s0 else max(1e-9, max(b for _, b in wins) - min(a for a, _ in wins))
    work = sum(b - a for a, b in wins)
    return {"windows": len(wins), "peak_concurrency": peak,
            "effective_concurrency": round(work / span_len, 4) if span_len > 0 else 0.0,
            "overlap_fraction": round(busy / span_len, 4) if span_len > 0 else 0.0}


def sums_for_report(stage_totals: dict) -> dict:
    st = stage_totals or {}
    three = round(sum(float(st.get(k) or 0.0) for k in PROFILE_STAGES), 3)
    nonexec = round(sum(float(st.get(k) or 0.0) for k in NONEXEC_STAGES), 3)
    return {"three_stage_total_s": three, "nonexec_total_s": nonexec,
            "stage_totals": {k: float(st.get(k) or 0.0) for k in
                             ("selection", "templates", "instrument_and_slot_prep",
                              "gut_arm", "gherkin_arm", "harvest_writeback",
                              "freshness_recheck")}}


def validate_profile_report(report: dict, baseline: bool = False) -> list:
    fails = []
    loads = report.get("loads") or {}
    if not loads.get("fresh"):
        fails.append("ledger not fresh after profile run")
    if int(loads.get("missing_count") or 0) > 0:
        fails.append("unexecuted items present after profile run")
    checks = report.get("checks")
    if not isinstance(checks, dict) or not checks:
        fails.append("checks block missing")
    else:
        for k, v in checks.items():
            if not v:
                fails.append(f"check {k} is false")
    substeps = report.get("substeps") or {}
    for stage in REQUIRED_STAGES:
        agg = substeps.get(stage)
        if not isinstance(agg, dict) or not agg:
            fails.append(f"substeps missing for stage {stage}")
            continue
        if not agg.get("items") and float(agg.get("wall_s") or 0) > 0:
            fails.append(f"substeps empty for stage {stage}")
        # 零工作量段（wall=0，如 feature 场景的 templates）合法空子步
        if not agg.get("ok") and not baseline:
            if baseline:
                # §SPEC-075④：基线轮跳过覆盖与残差校验（旧代码没有新缝隙），
                # rc/计时字段/提交号/负载/负控照常校验。
                continue
            fails.append(f"{stage}: {agg.get('reason')}")
        prep = agg.get("legs")
        if isinstance(prep, dict):
            for leg, d in prep.items():
                if not d.get("ok") or d.get("over"):
                    fails.append(f"{stage}.{leg}: substep over-counting or zero wall")
    sums = report.get("sums") or {}
    st = sums.get("stage_totals") or {}
    three = round(sum(float(st.get(k) or 0.0) for k in PROFILE_STAGES), 3)
    if abs(three - float(sums.get("three_stage_total_s") or 0.0)) > 0.01:
        fails.append("three_stage_total_s mismatch")
    nc = report.get("negative_control") or {}
    if not nc.get("ran"):
        fails.append("negative control self-test did not run")
    elif not nc.get("flagged"):
        fails.append("negative control: doubled substep timing was NOT flagged red")
    if not report.get("commit"):
        fails.append("verified commit missing from report")
    if not (report.get("machine_load") or {}).get("load1"):
        fails.append("machine load snapshot missing")
    return fails


# ── 选靶纯函数（与 ledger_key 单源规则一致的纯 Python 提取，不依赖账本实例） ──


def _is_gherkin_record(rec: dict) -> bool:
    ident = str(rec.get("identity") or "")
    if ident.startswith("gherkin://"):
        return True
    arm = str(rec.get("arm") or "")
    return arm == "gherkin"


def _gut_script_rel(rec: dict) -> str:
    sr = rec.get("script_rel")
    if sr:
        return norm_rel(sr)
    ident = str(rec.get("identity") or "")
    return norm_rel(ident.partition("::")[0])


def _prod_rels_of(rec: dict) -> set:
    inp = rec.get("input_files") or {}
    keys = list(inp.keys()) if isinstance(inp, dict) else (list(inp) if isinstance(inp, (list, tuple, set)) else [])
    out = set()
    for k in keys:
        rk = norm_rel(k)
        if rk.endswith(".gd") and rk.startswith("systems/"):
            out.add(rk)
    return out


def select_gut_target(records: list, prod_rels: list, lo: int = 20, hi: int = 40) -> dict:
    """按不同 GUT 脚本计入选数（不是测试身份条数）；优先选入选数落在 [lo, hi] 的文件。"""
    prod_set = {norm_rel(p) for p in (prod_rels or []) if norm_rel(p).endswith(".gd")}
    scripts_by_prod = {}
    rec_count = 0
    for rec in (records or []):
        if not isinstance(rec, dict) or _is_gherkin_record(rec):
            continue
        rec_count += 1
        s_rel = _gut_script_rel(rec)
        if not s_rel.endswith(".gd"):
            continue
        for pr in _prod_rels_of(rec):
            if not prod_set or pr in prod_set:
                scripts_by_prod.setdefault(pr, set()).add(s_rel)
    ranked = []
    for pr, s_set in scripts_by_prod.items():
        n = len(s_set)
        in_r = lo <= n <= hi
        ranked.append({"file": pr, "distinct_gut_scripts": n, "in_range": in_r})
    ranked.sort(key=lambda d: (not d["in_range"], -d["distinct_gut_scripts"], d["file"]))
    chosen = ranked[0] if ranked else {}
    return {"chosen": chosen, "candidates": ranked[:20],
            "gut_records": rec_count, "gut_scripts_total": len({s for v in scripts_by_prod.values() for s in v}),
            "range": [int(lo), int(hi)]}


def select_feature_target(records: list, feature_rels: list | None = None) -> dict:
    if feature_rels is None:
        derived = {norm_rel(r.get("feature_path") or "") for r in (records or [])
                   if isinstance(r, dict) and _is_gherkin_record(r)
                   and norm_rel(r.get("feature_path") or "").endswith(".feature")}
        feat_set = derived
    else:
        feat_set = {norm_rel(p) for p in feature_rels if norm_rel(p).endswith(".feature")}
    with_rec = set()
    for rec in (records or []):
        if not isinstance(rec, dict) or not _is_gherkin_record(rec):
            continue
        fp = norm_rel(rec.get("feature_path") or "")
        if fp.endswith(".feature"):
            with_rec.add(fp)
    pool = [f for f in sorted(feat_set) if not with_rec or f in with_rec]
    chosen = pool[0] if pool else ""
    return {"file": chosen, "candidates": pool[:10], "has_ledger_records": chosen in with_rec}


# ── 根守卫纯函数 ──


def guard_root_pure(root: str, exists: bool, is_dir: bool, has_git: bool,
                    has_project_godot: bool, protected: list,
                    require_project_godot: bool = True) -> str:
    """字符串与布尔进：拒绝不存在、非目录、含 .git、无 project.godot、与只读本体含和被含。"""
    if not root:
        return "project_root is empty"
    if not exists:
        return f"project_root does not exist (non-small scenario never auto-builds): {root}"
    if not is_dir:
        return f"project_root is not a directory: {root}"
    for prot in protected or []:
        p = str(prot).rstrip("/")
        if root == p or root.startswith(p + "/") or p.startswith(root + "/"):
            return (f"project_root {root} overlaps protected read-only path {p} "
                    "(equals, inside, or contains it)")
    if has_git:
        return f"project_root must not contain .git: {root}"
    if require_project_godot and not has_project_godot:
        return f"project_root has no project.godot: {root}"
    return ""


# ── 对比脚本机制纯函数 ──


def validate_round(r: dict, expect_commit: str = "") -> list:
    """每轮 rc 门：任一条件不满足即返回具名原因，调用方必须立即停止，绝不把 0 塞进中位数。
    ``expect_commit`` 非空时额外校验该轮报告提交号 == 实际预期运行提交（§SPEC-075④）。"""
    reasons = []
    if int(r.get("rc") or 0) != 0:
        reasons.append(f"round {r.get('idx')} rc={r.get('rc')} != 0")
    rd = r.get("round_report")
    if not isinstance(rd, dict) or not rd:
        reasons.append(f"round {r.get('idx')} report missing")
        return reasons
    if not r.get("commit") or not str(r.get("commit")).strip():
        reasons.append(f"round {r.get('idx')} commit missing")
    elif expect_commit:
        cm = expected_commit_guard(str(r.get("commit")), expect_commit)
        if cm:
            reasons.append(f"round {r.get('idx')} {cm}")
    if r.get("outer_wall_s") is None or float(r.get("outer_wall_s") or 0) <= 0:
        reasons.append(f"round {r.get('idx')} outer_wall_s missing/non-positive")
    sums = rd.get("sums") or {}
    if sums.get("three_stage_total_s") is None or float(sums.get("three_stage_total_s") or 0) < 0:
        reasons.append(f"round {r.get('idx')} three_stage_total_s missing")
    loads = rd.get("loads") or {}
    if not loads.get("fresh"):
        reasons.append(f"round {r.get('idx')} ledger not fresh")
    return reasons


def load_symmetry(baseline_loads: list, treated_loads: list, max_diff: float = 0.30) -> dict:
    b = median_of(baseline_loads)
    t = median_of(treated_loads)
    denom = max(b, 1e-9)
    ratio = round(abs(b - t) / denom, 4) if (baseline_loads and treated_loads) else None
    sym = ratio is not None and ratio <= float(max_diff)
    return {"baseline_median_load1": b, "treated_median_load1": t,
            "diff_ratio": ratio, "max_diff": float(max_diff), "symmetric": sym,
            "label": "负载对称" if sym else "负载不对称、结果不可信"}


def retry_allowed(explicit_retry_flag: bool, sweeps_done: int) -> bool:
    """复跑必须显式开启（--retry）且最多两组，默认（flag=False）恒不重跑。"""
    return bool(explicit_retry_flag) and int(sweeps_done) < 2


def outlier_retry_allowed(explicit_retry_flag: bool, sweeps_done: int,
                          outlier_present: bool) -> bool:
    """§SPEC-075④：出现离群轮时禁止因 --retry 自动复跑——离群本身
    就是停下报告的信号；无离群时沿用 retry_allowed。"""
    if outlier_present:
        return False
    return retry_allowed(explicit_retry_flag, sweeps_done)


def same_code_guard(baseline_commit: str, treated_commit: str) -> str:
    """§SPEC-075③ 真同码：--same-code 时基线侧提交必须与受验侧一致，
    否则给具名拒绝理由（那是前后对比不是噪声带）。"""
    if str(baseline_commit or "").strip() != str(treated_commit or "").strip():
        return (f"same-code requires baseline commit == treated commit "
                f"({baseline_commit!r} != {treated_commit!r})")
    return ""


def same_code_band_met(drop: "float | None", max_abs: float = 0.10) -> bool:
    """§SPEC-075③ 真同码噪声带：同一份代码两侧的降幅是纯噪声——
    ``|drop| ≤ max_abs``（默认 ±10%）为过；场景降幅门槛与逐段回归门
    不适用于同码组（同码抖动必然穿透它们），负载对称与离群门照常。"""
    return drop is not None and abs(float(drop)) <= float(max_abs)


def dirty_tree_guard(porcelain_lines: int) -> str:
    """§SPEC-075④ 证据守卫：受验工作区不干净（有未提交改动）时拒绝
    出报告——报告里的受验提交号必须就是实际运行的代码所在提交。"""
    if int(porcelain_lines or 0) != 0:
        return (f"treated worktree dirty ({porcelain_lines} entries) — "
                f"refusing to emit a report whose commit claim would not "
                f"match the running code")
    return ""


def expected_commit_guard(actual: str, want: str) -> str:
    """§SPEC-075④：报告里的受验提交号必须等于实际运行的代码所在提交。"""
    if str(actual or "").strip() != str(want or "").strip():
        return f"report commit {actual!r} != expected running commit {want!r}"
    return ""


def compare_rounds(baseline_s: float, treated_s: float) -> dict:
    base = float(baseline_s)
    tr = float(treated_s)
    if base <= 0:
        return {"drop": None, "met": False, "reason": "baseline value not positive"}
    drop = round((base - tr) / base, 4)
    return {"baseline_s": round(base, 4), "treated_s": round(tr, 4),
            "drop": drop, "met": drop > 0.0,
            "reason": "" if drop > 0.0 else "treated is not faster than baseline"}


def threshold_met(drop: float, min_drop: float) -> bool:
    return drop is not None and float(drop) >= float(min_drop)


def stage_regression_ok(baseline_stages: dict, treated_stages: dict,
                        max_slowdown: float = 0.1) -> dict:
    items = {}
    ok = True
    for k, base in (baseline_stages or {}).items():
        b = float(base or 0.0)
        t = float((treated_stages or {}).get(k) or 0.0)
        slow = round((t - b) / b, 4) if b > 0 else 0.0
        items[k] = {"baseline_s": round(b, 3), "treated_s": round(t, 3),
                    "slowdown": slow, "over": bool(b > 0 and slow > float(max_slowdown))}
        if items[k]["over"]:
            ok = False
    return {"items": items, "ok": ok, "max_slowdown": float(max_slowdown)}


def median_of(values: list) -> float:
    vals = sorted(float(v) for v in (values or []))
    if not vals:
        return 0.0
    n = len(vals)
    mid = n // 2
    if n % 2:
        return vals[mid]
    return round((vals[mid - 1] + vals[mid]) / 2.0, 4)


def outlier_reason(b_vals: list, t_vals: list, max_spread: float = 0.30) -> "str | None":
    """停点 B 前置 1（离群判定）：同一侧轮间（最大-最小）/最小 超过三成
    → 返回具名该侧的「离群」理由（报告须停下、不出达标结论）；贴着
    三成以内（含相等）不算离群。"""
    for side, vals in (("baseline", b_vals), ("treated", t_vals)):
        v = [float(x) for x in (vals or []) if float(x) > 0]
        if len(v) >= 2:
            lo, hi = min(v), max(v)
            if lo > 0 and (hi - lo) / lo > max_spread:
                return (f"离群：{side} 侧轮间差 {(hi - lo) / lo:.1%} 超过 "
                        f"{max_spread:.0%}（min={lo:.3f}s max={hi:.3f}s）— "
                        f"报告停下，不出达标结论")
    return None
