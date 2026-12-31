"""§SPEC-070 剖析聚合与校验纯函数（合成 dict 进、dict 出，零子进程/零文件副作用）。

供 tests/integration/check_see1825_phase_profile.py 与
tests/integration/check_see1825_phase_speeddown.py 调用；判别单测直接喂合成 dict。
"""

from __future__ import annotations

MIN_COVERAGE = 0.9
MAX_COVERAGE = 1.1
PROFILE_STAGES = ("templates", "instrument_and_slot_prep", "harvest_writeback")
NONEXEC_STAGES = ("selection", "templates", "instrument_and_slot_prep",
                  "harvest_writeback", "freshness_recheck")


def aggregate_substeps(substeps: list, stage_total_s: float,
                       min_coverage: float = MIN_COVERAGE,
                       max_coverage: float = MAX_COVERAGE) -> dict:
    """串行段聚合：子步骤墙钟之和对照段墙钟计覆盖率。

    - 覆盖率 < min_coverage → 拆分不足判红；
    - 覆盖率 > max_coverage → 疑似重复计时（§SPEC-070⑥ 负控：人为把子步骤
      重复计时后总和必然超过段墙钟），判红。
    每个子步骤 ``workload`` dict 原样透传为该步的单位工作量。
    """
    rows = []
    total = 0.0
    bad = []
    for s in substeps or []:
        d = float(s.get("duration_s") or 0.0)
        if d < 0:
            bad.append(f"{s.get('name')}: negative duration")
        total += d
        rows.append({"name": s.get("name"), "duration_s": round(d, 4),
                     "workload": s.get("workload") or {}})
    coverage = round(total / float(stage_total_s), 4) if float(stage_total_s) > 0 else None
    ok = coverage is not None and float(min_coverage) <= coverage <= float(max_coverage) and not bad
    reason = ""
    if coverage is None:
        reason = "stage total is zero"
    elif coverage < float(min_coverage):
        reason = (f"substeps cover only {coverage:.2f} of stage wall "
                  f"(< {min_coverage}) — attribution incomplete")
    elif coverage > float(max_coverage):
        reason = (f"substeps cover {coverage:.2f} of stage wall (> {max_coverage}) — "
                  "possible double counting")
    for b in bad:
        reason = (reason + "; " + b) if reason else b
    return {"substep_total_s": round(total, 4), "stage_total_s": float(stage_total_s),
            "coverage": coverage, "items": rows, "ok": ok, "reason": reason}


def aggregate_concurrent_substeps(substeps: list, stage_total_s: float,
                                  min_coverage: float = MIN_COVERAGE) -> dict:
    """并发段聚合：段墙钟 = 并发子步骤的 max（如 gut/gh 两腿并行准备）。"""
    rows = []
    peak = 0.0
    for s in substeps or []:
        d = float(s.get("duration_s") or 0.0)
        peak = max(peak, d)
        rows.append({"name": s.get("name"), "duration_s": round(d, 4),
                     "workload": s.get("workload") or {}})
    coverage = round(peak / float(stage_total_s), 4) if float(stage_total_s) > 0 else None
    ok = coverage is not None and coverage >= float(min_coverage)
    reason = "" if ok else (f"peak substep covers only {coverage:.2f} of stage wall (< {min_coverage})"
                            if coverage is not None else "stage total is zero")
    return {"substep_total_s": round(peak, 4), "stage_total_s": float(stage_total_s),
            "coverage": coverage, "items": rows, "ok": ok, "reason": reason}


def sums_for_report(stage_totals: dict) -> dict:
    """§SPEC-070④ 两个口径：三段合计与非执行开销合计（五段）。"""
    st = stage_totals or {}
    three = round(sum(float(st.get(k) or 0.0) for k in PROFILE_STAGES), 3)
    nonexec = round(sum(float(st.get(k) or 0.0) for k in NONEXEC_STAGES), 3)
    return {"three_stage_total_s": three, "nonexec_total_s": nonexec,
            "stage_totals": {k: float(st.get(k) or 0.0) for k in
                             ("selection", "templates", "instrument_and_slot_prep",
                              "gut_arm", "gherkin_arm", "harvest_writeback",
                              "freshness_recheck")}}


def validate_profile_report(report: dict) -> list:
    """剖析报告终检：逐项给出失败原因（空列表 = 通过）。"""
    fails = []
    loads = report.get("loads") or {}
    if not loads.get("fresh"):
        fails.append("ledger not fresh after profile run")
    if int(loads.get("missing_count") or 0) > 0:
        fails.append("unexecuted items present after profile run")
    for stage in ("templates", "instrument_and_slot_prep", "harvest_writeback"):
        agg = ((report.get("substeps") or {}).get(stage) or {})
        if agg and not agg.get("ok"):
            fails.append(f"{stage}: {agg.get('reason')}")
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


def compare_rounds(baseline_s: float, treated_s: float) -> dict:
    """§SPEC-071 单指标降幅：drop = (baseline - treated) / baseline。

    负控自测靠它：把两版计时对调后 drop 变负，``met`` 必为 False。
    """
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
    """任何一段不得比基线变慢超过一成；返回逐段明细与总判定。"""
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
