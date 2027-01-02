#!/usr/bin/env python3
"""§SPEC-067：校准后在 KOL 规模上实跑校验（外层默认 HOME；复制件不带 .git）。

机器命令：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_budget_calibrated.py \
      --project-root <KOL 基底的全新普通普通复制件> --report <JSON 路径> \
      [--calibration <§SPEC-066 校准 JSON>]

rc：0 通过；1 判据不满足；2 守卫/环境拒绝。stdout 输出单 JSON 摘要。

流程：
① 起跑前 ``records_state`` 核对全部记录 fresh（不 fresh 停下查明，不带病跑）；
②A 全量建账：把 ``--project-root`` 复制成不带账本（``.qa-cache``）与 ``.git``
   的普通副本（shutil.copytree，无硬链），``refresh_ledger`` 全量跑完；
②B 增量续新：在 ``--project-root`` 上给一个生产 ``.gd`` 追加注释行，
   ``refresh_ledger(files=[rel])`` 增量跑完；两轮核对全 fresh、无未执行项、
   环境变化为 0；
③ 两轮全程后台采样：gqt 全部进程 CPU 实占合计 ≤ 极限核数、内存不耗尽；
④ 生效并发与批数及其来源（实测或显式参数，估计标明）进报告；
⑤ 单 JSON 报告含两轮分阶段耗时、并发批数来源、CPU/内存峰值。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_see1825_budget_measure as bm  # noqa: E402
from tests.support import budget_measure_guards as bg  # noqa: E402
from tests.support import budget_script_guards as bsg  # noqa: E402


def _load_source_report(calib_raw: dict) -> "dict | None":
    path = bg.calibration_source_report_path(calib_raw)
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

SCRIPT_NAME = "see1825_budget_calibrated"


def _calibration_in_effect(block: dict, calib_expected: dict) -> bool:
    """硬判据：执行计划四项校准输入的来源都写明出自校准文件且数值与校准一致（N1）。"""
    d = block.get("budget_plan_disclosure") or {}
    srcs = d.get("calibration_sources") or {}
    vals = d.get("calibration_values") or {}
    keys = ("lane_cpu_cores", "lane_mem_mib", "reserve_mem_mib", "base_mem_mib")
    if not all("measured calibration file" in str(srcs.get(k) or "") for k in keys):
        return False
    for mk, ck in (("lane_cpu_cores", "lane_cpu_cores"), ("lane_mem_mib", "per_lane_mem_mib"),
                   ("base_mem_mib", "base_mem_mib")):
        ev = vals.get(mk)
        cv = calib_expected.get(ck)
        if ev is None or cv is None or abs(float(ev) - float(cv)) > 1e-6:
            return False
    lr = d.get("lease_reserve_mem_mib")
    cr = calib_expected.get("reserve_mem_mib") or 0.0
    return lr is not None and abs(float(lr) - float(cr)) < 1e-6


def _calibration_trace_check(calib_doc_raw: dict) -> dict:
    rep_path = bg.calibration_source_report_path(calib_doc_raw)
    src_doc = None
    read_err = ""
    if rep_path:
        try:
            src_doc = json.loads(Path(rep_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            read_err = f"{type(exc).__name__}: {exc}"
    tr = bg.check_calibration_traceability(calib_doc_raw, src_doc)
    tr["source_report_read_error"] = read_err
    return tr


def _summary(report: dict) -> dict:
    keep = ("script", "ok", "stage", "error", "project_root", "checks", "failures",
            "preflight", "full_build", "incremental", "cpu_over_limit_windows",
            "gqt_cpu_peak_cores", "mem", "walls_s", "calibration_used",
            "calibration_trace", "calibration_measured_at")
    return {k: report[k] for k in keep if k in report}


def _fail(report: dict, stage: str, msg: str, rc: int = 1) -> int:
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    rep_path = report.get("_report_path")
    if rep_path:
        try:
            Path(rep_path).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
    print(json.dumps(_summary(report), ensure_ascii=False))
    return rc


def _records_state_summary(root: Path) -> dict:
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    st = lg.records_state(str(root))
    kinds: dict[str, int] = {}
    for mm in st.get("mismatches") or []:
        kinds[str(mm.get("kind") or mm.get("code") or "unknown")] = \
            kinds.get(str(mm.get("kind") or mm.get("code") or "unknown"), 0) + 1
    return {"fresh": bool(st.get("fresh")), "mismatch_count": len(st.get("mismatches") or []),
            "missing_count": len(st.get("missing") or []), "mismatch_kinds": kinds}


def _referenced_prod_counts(root: Path) -> dict[str, tuple[int, int]]:
    """统计生产文件分别被 GUT 与 Gherkin 账本记录引用的次数（T3：只选确实被引用文件）。"""
    from godot_qa_toolkit.attrmap import ledger_key as lk
    from godot_qa_toolkit.attrmap import ledger_store as ls

    heads = ls.read_heads(str(root))
    if not heads:
        return {}
    try:
        records = lk.load_ledger_records(str(root), heads)
    except Exception:  # noqa: BLE001 — 读失败退化目录兜底
        return {}
    sys_rels = [p.relative_to(root).as_posix() for p in root.glob("systems/*/*.gd")]
    sys_rels += [p.relative_to(root).as_posix() for p in root.glob("systems/*/*/*.gd")]
    out: dict[str, tuple[int, int]] = {}
    items = records.values() if isinstance(records, dict) else (records or [])
    for rec in items:
        if not isinstance(rec, dict):
            continue
        ident = str(rec.get("identity") or rec.get("id") or "")
        blob = json.dumps(rec, ensure_ascii=False, default=str)
        is_gh = ident.startswith("gherkin://") or "gherkin://" in blob.lower()[:600]
        for rel in sys_rels:
            if rel in blob:
                g_g, g_h = out.get(rel, (0, 0))
                out[rel] = (g_g + (0 if is_gh else 1), g_h + (1 if is_gh else 0))
    return out


def _candidate_prod_rels(root: Path) -> list[str]:
    """候选生产文件列表：优先账本引用里同时命中 GUT 与 Gherkin 的文件，其次高引用文件。"""
    sys_files = sorted(root.glob("systems/*/*.gd")) + sorted(root.glob("systems/*/*/*.gd"))
    if not sys_files:
        sys_files = sorted(p for p in root.glob("scripts/*.gd") if p.name != "probe.gd")
    counts = _referenced_prod_counts(root)
    ranked = []
    for p in sys_files:
        rel = p.relative_to(root).as_posix()
        g_cnt, h_cnt = counts.get(rel, (0, 0))
        both = (g_cnt > 0 and h_cnt > 0)
        ranked.append((1 if both else 0, min(g_cnt, h_cnt), g_cnt + h_cnt, -p.stat().st_size, rel))
    ranked.sort(reverse=True)
    return [r[4] for r in ranked]


def _pick_prod_rel(root: Path) -> str:
    cands = _candidate_prod_rels(root)
    return cands[0] if cands else ""


def _run_full_build(root: Path, report: dict) -> tuple[dict | None, str]:
    from godot_qa_toolkit.attrmap import ledger_entry as le

    workdir = Path(report["_report_path"]).parent
    full_copy = workdir / (root.name + "-fullbuild")
    if full_copy.exists():
        shutil.rmtree(full_copy)

    def _skip(_dir, names):
        return {n for n in names if n in (".git", ".qa-cache")}

    shutil.copytree(root, full_copy, ignore=_skip, symlinks=False)
    git_dir = full_copy / ".git"
    if git_dir.exists():
        shutil.rmtree(git_dir, ignore_errors=True)
    limit_c, _src = bm._effective_limit_cores()
    sampler = bm.ProcSampler(limit_c)
    t0 = time.monotonic()
    sampler.start()
    try:
        out = le.refresh_ledger(str(full_copy), files=None, timeout_s=None, renew_budget_s=None)
    except Exception as exc:  # noqa: BLE001 — 判据脚本具名上报
        sampler.stop()
        return None, f"full build refresh failed: {type(exc).__name__}: {exc}"
    sampler.stop()
    report["walls_s"]["full_build_s"] = round(time.monotonic() - t0, 1)
    return {"outcome": out, "copy": str(full_copy), "sampler": sampler}, ""


def _run_incremental(root: Path, prod_rel: str, report: dict) -> tuple[dict | None, str]:
    from godot_qa_toolkit.attrmap import ledger_entry as le

    p = root / prod_rel
    txt = p.read_text(encoding="utf-8")
    p.write_text(txt + "\n\n# b06e1 calibration touch: incremental renewal probe\n", encoding="utf-8")
    limit_c, _src = bm._effective_limit_cores()
    sampler = bm.ProcSampler(limit_c)
    t0 = time.monotonic()
    sampler.start()
    try:
        out = le.refresh_ledger(str(root), files=[prod_rel], timeout_s=None, renew_budget_s=None)
    except Exception as exc:  # noqa: BLE001 — 判据脚本具名上报
        sampler.stop()
        return None, f"incremental refresh failed: {type(exc).__name__}: {exc}"
    sampler.stop()
    report["walls_s"]["incremental_s"] = round(time.monotonic() - t0, 1)
    return {"outcome": out, "sampler": sampler}, ""


def _run_block(run: dict, state_root: Path) -> dict:
    out = run["outcome"]
    sampler: bm.ProcSampler = run["sampler"]
    st = sampler.stats()
    par = (out.get("parallelism") or {})
    bp = (par.get("budget_plan") or {})
    ex = (out.get("executor") or {})
    return {
        "fresh": bool(out.get("fresh")),
        "already_fresh": bool(out.get("already_fresh")),
        "executed_scripts": len(out.get("selected_scripts") or []),
        "records_after": _records_state_summary(state_root),
        "stages_s": ex.get("stages_s"),
        "total_wall_s": ex.get("total_wall_s"),
        "peak_rss_mib": ex.get("peak_rss_mib"),
        "parallelism_sources": {k: par.get(k) for k in
                                ("shard_width", "shard_width_source", "gherkin_shards",
                                 "gherkin_shards_source", "gut_parallelism", "gherkin_parallelism")},
        "budget_plan_disclosure": {
            "total_slots": bp.get("total_slots"),
            "gut_batches": bp.get("gut_batches"), "gut_batch_size": bp.get("gut_batch_size"),
            "gherkin_batches": bp.get("gherkin_batches"), "gherkin_batch_size": bp.get("gherkin_batch_size"),
            "estimated_fields": bp.get("estimated_fields"),
            "capacity": bp.get("capacity"),
            "gut_cost_source": ((bp.get("batch_derivation") or {}).get("gut") or {}).get("cost_source"),
            "gut_estimated": ((bp.get("batch_derivation") or {}).get("gut") or {}).get("estimated"),
            "gut_fit_status_note": ((bp.get("batch_derivation") or {}).get("gut") or {}).get("fit_status_note"),
            "calibration_sources": {
                k: ((bp.get("machine") or {}).get("measured_sources") or {}).get(k)
                for k in ("lane_cpu_cores", "lane_mem_mib", "reserve_mem_mib", "base_mem_mib")},
            "calibration_values": {
                k: ((bp.get("machine") or {}).get(k))
                for k in ("lane_cpu_cores", "lane_mem_mib", "base_mem_mib")},
            "lease_reserve_mem_mib": (bp.get("machine") or {}).get("lease_reserve_mem_mib"),
        },
        "gqt_cpu_peak_cores": (round(max(sampler.gqt_cpu_series), 3)
                               if sampler.gqt_cpu_series else 0.0),
        "cpu_over_limit_windows": sampler.over_windows[:20],
        "engine_mem": {"vmhwm_peak_mib": st["engine"]["vmhwm_peak_mib"],
                       "rss_peak_mib": st["engine"]["rss_mib"]["peak"]},
        "mem_available_min_mib": st.get("mem_available_min_mib"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--calibration", default="")
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "walls_s": {}}
    report["_report_path"] = args.report
    root = Path(args.project_root).resolve()
    if ".git" in root.parts or (root / ".git").exists():
        return _fail(report, "guard", f"project_root must be a plain copy without .git: {root}", rc=2)
    if not (root / "project.godot").is_file():
        return _fail(report, "guard", f"project_root has no project.godot: {root}", rc=2)
    if "godot-qa-toolkit" in str(root):
        return _fail(report, "guard", "project_root must not be the gqt repo itself", rc=2)
    if not root.exists():
        return _fail(report, "guard", f"project_root does not exist: {root}", rc=2)
    protected = [p for p in os.environ.get(
        "GQT_PROTECTED_BODIES", ":".join(bm._PROTECTED_BODIES_DEFAULT)).split(":") if p]
    guard_reason = bsg.protected_root_reason(str(root), protected)
    if guard_reason:
        return _fail(report, "guard", guard_reason, rc=2)
    hard, escapes = bm._copy_probes(root)
    guard_reason = bsg.copy_integrity_reason(hard, escapes)
    if guard_reason:
        return _fail(report, "guard", guard_reason, rc=2)
    report["project_root"] = str(root)

    calib = args.calibration
    if not calib:
        default_c = Path(args.report).with_name(Path(args.report).stem + "-calibration.json")
        calib = str(default_c) if default_c.exists() else ""
    if not calib or not Path(calib).is_file():
        return _fail(report, "calibration", f"§SPEC-066 calibration JSON not found: {calib}", rc=2)
    calib_doc = Path(calib).read_text(encoding="utf-8")
    # §SPEC-073②③：装回校准之前先过来源闸（root_mode=existing-copy、
    # ok=true、failures 为空），不满足以 rc=2 具名拒绝；引擎面期望/实际
    # 一并给出（期望取来源 066 报告的 engine_face，实际为当前解析）。
    calib_raw = json.loads(calib_doc)
    src_report = _load_source_report(calib_raw)
    admit_err = bsg.source_report_admission_reason(src_report or {})
    if admit_err:
        report["calibration_installed_at"] = None
        return _fail(report, "calibration_source", admit_err, rc=2)
    report["engine_face"] = {"expected": (src_report or {}).get("engine_face"),
                             "actual": bm._engine_face()}
    # Owner 2026-12-31 裁决：不改进程环境变量——校准以项目根固定文件显式生效。
    # N1 修复：先删残留做基底原状预检①，预检通过后在两次运行之前重新装回校准，
    # 使全量建账副本（copytree 自带）与增量续新都在校准生效下运行。
    try:
        (root / ".gqt-measured-budget.json").unlink()
    except FileNotFoundError:
        pass
    pre = _records_state_summary(root)
    report["preflight"] = pre
    if not pre["fresh"]:
        report["calibration_installed_at"] = None
        from godot_qa_toolkit.attrmap import ledger_gate as lg
        raw_mis = lg.records_state(str(root)).get("mismatches") or []
        detail = bsg.preflight_mismatch_summary(raw_mis,
                                                report["engine_face"]["expected"],
                                                report["engine_face"]["actual"])
        report["preflight_detail"] = detail
        print("§SPEC-073④ preflight mismatch detail: "
              + json.dumps(detail, ensure_ascii=False, default=str), file=sys.stderr)
        return _fail(report, "preflight",
                     f"records not fresh before start (带病不跑): {pre['mismatch_kinds']}")
    (root / ".gqt-measured-budget.json").write_text(calib_doc, encoding="utf-8")
    report["calibration_used"] = calib
    report["calibration_installed_at"] = str(root / ".gqt-measured-budget.json")
    calib_raw = json.loads(calib_doc)
    calib_expected = calib_raw.get("formula_inputs", calib_raw)
    trace = _calibration_trace_check(calib_raw)
    report["calibration_trace"] = {
        "ok": trace["ok"], "failures": trace["failures"],
        "source": trace.get("source"), "source_report_path": trace.get("source_report_path"),
        "calibration_measured_at": trace.get("measured_at"),
        "source_report_read_error": trace.get("source_report_read_error", ""),
    }
    report["calibration_measured_at"] = trace.get("measured_at")
    if not trace["ok"]:
        report["checks"] = {"calibration_source_traceable": False}
        report["failures"] = ["calibration_source_traceable"]
        return _fail(report, "calibration_trace",
                     f"calibration source/measured_at traceability failed: {trace['failures']}", rc=1)

    cands = _candidate_prod_rels(root)[:6]
    if not cands:
        return _fail(report, "guard", "no production .gd found for incremental touch", rc=2)
    report["incremental_candidates"] = cands

    full, err = _run_full_build(root, report)
    if full is None:
        return _fail(report, "full_build", err)
    report["full_build"] = _run_block(full, Path(full["copy"]))
    fb_records = report["full_build"]["records_after"]
    # T3：增量必须真实触发两臂重跑（两臂批数均 >0、执行脚本数 >0）；若某候选只命中
    # 单臂，本轮已提交回 fresh，继续试下一个候选（尝试全程如实入报告）。
    inc_block = None
    attempts = []
    for rel in cands:
        report["incremental_target"] = rel
        inc, err = _run_incremental(root, rel, report)
        if inc is None:
            return _fail(report, "incremental", err)
        b = _run_block(inc, root)
        d = b["budget_plan_disclosure"]
        attempts.append({"file": rel, "gut_batches": d.get("gut_batches"),
                         "gherkin_batches": d.get("gherkin_batches"),
                         "executed_scripts": b["executed_scripts"]})
        inc_block = b
        if (int(d.get("gut_batches") or 0) > 0 and int(d.get("gherkin_batches") or 0) > 0
                and b["executed_scripts"] > 0):
            break
    report["incremental_attempts"] = attempts
    report["incremental"] = inc_block

    inc_disc = report["incremental"]["budget_plan_disclosure"]
    inc_g = int(inc_disc.get("gut_batches") or 0)
    inc_h = int(inc_disc.get("gherkin_batches") or 0)
    inc_b_sum = inc_g + inc_h
    checks = {
        "preflight_fresh": pre["fresh"],
        "full_build_fresh": report["full_build"]["fresh"] and fb_records["fresh"],
        "full_build_zero_missing": fb_records["missing_count"] == 0,
        "incremental_fresh": report["incremental"]["fresh"] and report["incremental"]["records_after"]["fresh"],
        "incremental_zero_missing": report["incremental"]["records_after"]["missing_count"] == 0,
        "incremental_batches_positive": inc_b_sum > 0,
        "incremental_both_arms_batches_positive": inc_g > 0 and inc_h > 0,
        "incremental_executed_scripts_positive": report["incremental"]["executed_scripts"] > 0,
        "cpu_within_limit_full": not report["full_build"]["cpu_over_limit_windows"],
        "cpu_within_limit_incremental": not report["incremental"]["cpu_over_limit_windows"],
        "memory_not_exhausted": (report["full_build"]["mem_available_min_mib"] > 512
                                 and report["incremental"]["mem_available_min_mib"] > 512),
        "plan_sources_disclosed": bool(report["full_build"]["parallelism_sources"].get("shard_width_source")),
        "calibration_in_effect_full": _calibration_in_effect(report["full_build"], calib_expected),
        "calibration_in_effect_incremental": _calibration_in_effect(report["incremental"], calib_expected),
        "calibration_source_traceable": True,
    }
    report["checks"] = checks
    report["failures"] = sorted(k for k, v in checks.items() if not v)
    report["ok"] = not report["failures"]
    limit_note = report["full_build"]["parallelism_sources"]
    report["cpu_over_limit_windows"] = (report["full_build"]["cpu_over_limit_windows"]
                                        + report["incremental"]["cpu_over_limit_windows"])
    report["gqt_cpu_peak_cores"] = max(report["full_build"]["gqt_cpu_peak_cores"],
                                       report["incremental"]["gqt_cpu_peak_cores"])
    report["mem"] = {"full_build_mem_avail_min_mib": report["full_build"]["mem_available_min_mib"],
                     "incremental_mem_avail_min_mib": report["incremental"]["mem_available_min_mib"],
                     "plan_capacity_note": limit_note}
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
