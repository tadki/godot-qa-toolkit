"""§SPEC-069 测量采样与统计防虚报纯函数（合成进程快照进、dict 出，零子进程/零文件副作用）。

供 tests/integration/check_see1825_budget_measure.py 与
tests/integration/check_see1825_budget_calibrated.py 调用；单测直接喂合成 dict 判别。
"""
from __future__ import annotations

import math
import re
import statistics
from pathlib import Path
from typing import Iterable

COLLECTION_METHOD = (
    "background thread sampling /proc: cpu = (utime+stime delta)/SC_CLK_TCK/"
    "per-pid read wall delta dt; memory = /proc/<pid>/smaps_rollup Pss and "
    "Private_Dirty+Private_Clean (USS) plus /proc/<pid>/status VmRSS/VmHWM; "
    "failed smaps_rollup/status reads skipped (never 0.0-filled) and counted in read_failures"
)

CPU_ACTIVE_MIN_CORES = 0.01  # 活跃窗口阈值：低于 0.01 核视为空闲窗口不稀释每路均值/分位（与既有 cpu_lane_statistic 口径一致）
GQT_CPU_KINDS = ("self", "engine", "worker")  # 本任务 gqt 进程 CPU 合计只算本进程树 self/engine/worker（不含 engine_orphan）
MIN_NORMAL_BATCHES = 3  # §SPEC-066① 每类负载不少于三批样本


def _exe_base_name(exe: str, comm: str = "") -> str:
    name = Path(str(exe)).name if exe else ""
    if not name and comm:
        name = str(comm).strip()
    return name.removesuffix(" (deleted)").lower()


def is_python_executable(exe: str, comm: str = "") -> bool:
    name = _exe_base_name(exe, comm)
    if name == "python" or name.startswith("pypy"):
        return True
    return re.fullmatch(r"python\d+(\.\d+)*[a-z]*", name) is not None


def is_godot_executable(exe: str, comm: str = "") -> bool:
    """按可执行文件本体判定 Godot 引擎：basename 以 godot 开头且不是 Python/工具包脚本。

    不看 cmdline 参数子串（`python3 -m godot...` 与 `--project-root godot-*` 都不影响判定）。
    """
    name = _exe_base_name(exe, comm)
    if not name or "godot_qa_toolkit" in name or "godot-qa-toolkit" in name:
        return False
    return name.startswith("godot") and not is_python_executable(exe, comm)


def is_python_process(snap: dict) -> bool:
    exe = snap.get("exe") or ""
    comm = snap.get("comm") or ""
    # exe 可读时只认 exe 本体身份；不拿 cmdline 覆盖（防 module 名带 godot 误判）
    if exe:
        return is_python_executable(exe)
    if comm:
        return is_python_executable("", comm)
    cmd = str(snap.get("cmd") or "").strip()
    first = cmd.split()[0] if cmd.split() else ""
    return is_python_executable(first)


def classify_process(snap: dict, tree_pids: Iterable[int], self_pid: int) -> str:
    """返回 self / engine / worker / engine_orphan / other。

    - engine：在本进程树内且 exe 是 Godot 二进制（不是 Python）；
    - engine_orphan：不在本进程树的 Godot 引擎进程（单列，不进 engine 池也不进 gqt CPU 合计）；
    - worker：本进程树内非引擎子进程（Python 工人、sh 包装等；python_workers 只取其中 Python 进程）；
    - other：本进程树外其它进程。
    """
    pid = snap.get("pid")
    if pid is not None and pid == self_pid:
        return "self"
    exe = snap.get("exe") or ""
    comm = snap.get("comm") or ""
    in_tree = pid in set(tree_pids)
    if is_godot_executable(exe, comm):
        return "engine" if in_tree else "engine_orphan"
    return "worker" if in_tree else "other"


def process_tree_pids(snaps: list[dict], root_pid: int) -> set[int]:
    children: dict = {}
    for s in snaps:
        pid, ppid = s.get("pid"), s.get("ppid")
        if pid is None or ppid is None:
            continue
        children.setdefault(ppid, []).append(pid)
    tree: set = set()
    stack = [root_pid]
    seen = {root_pid}
    while stack:
        cur = stack.pop()
        for c in children.get(cur, ()):
            if c not in seen:
                seen.add(c)
                tree.add(c)
                stack.append(c)
    return tree


def gqt_cpu_cores_sum(rows: list[dict]) -> float:
    return sum(float(r.get("cpu") or 0.0) for r in rows if r.get("kind") in GQT_CPU_KINDS)


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    sv = sorted(float(v) for v in values)
    idx = min(len(sv) - 1, max(0, math.ceil(float(q) * len(sv)) - 1))
    return round(sv[idx], 3)


def metric_summary(values: list[float]) -> dict:
    vals = [float(v) for v in values]
    if not vals:
        return {"mean": None, "p50": None, "p95": None, "peak": None, "samples": 0}
    return {
        "mean": round(statistics.fmean(vals), 3),
        "p50": percentile(vals, 0.5),
        "p95": percentile(vals, 0.95),
        "peak": round(max(vals), 3),
        "samples": len(vals),
    }


def _valid_mem_values(rows: list[dict], key: str) -> list[float]:
    out = []
    for r in rows:
        v = r.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            out.append(float(v))
    return out


def memory_summary(rows: list[dict], key: str, source_name: str) -> dict:
    """某内存指标（pss/uss/rss）只汇总有效正数样本；None（读失败）与非正值跳过并计入 read_failures。"""
    vals = _valid_mem_values(rows, key)
    failed = 0
    for r in rows:
        v = r.get(key)
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
        rfs = r.get("read_failures") or []
        if not ok or source_name in rfs:
            failed += 1
    out = metric_summary(vals)
    out["skipped_samples"] = len(rows) - len(vals)
    out["read_failures"] = failed
    return out


def python_workers_summary(rows: list[dict]) -> dict:
    groups: dict = {}
    for r in rows:
        kind = r.get("kind")
        if kind == "self":
            groups.setdefault("orchestrator", []).append(r)
        elif kind == "worker" and r.get("is_python", True):
            groups.setdefault(str(r.get("pid")), []).append(r)
    out = {}
    for k, wr in sorted(groups.items(), key=lambda kv: (kv[0] != "orchestrator", kv[0])):
        out[k] = {
            "pid": ("self" if k == "orchestrator" else int(k) if k.isdigit() else k),
            "pss_mib": memory_summary(wr, "pss", "smaps_rollup"),
            "uss_mib": memory_summary(wr, "uss", "smaps_rollup"),
            "rss_mib": memory_summary(wr, "rss", "status"),
            "cpu_cores": metric_summary(
                [float(r["cpu"]) for r in wr if isinstance(r.get("cpu"), (int, float))]),
            "samples": len(wr),
            "read_failures": sum(len(r.get("read_failures") or []) for r in wr),
        }
    return out


def aggregate_samples(samples: list[dict]) -> dict:
    samples = list(samples or [])
    eng = [s for s in samples if s.get("kind") == "engine"]
    orph = [s for s in samples if s.get("kind") == "engine_orphan"]
    self_rows = [s for s in samples if s.get("kind") == "self"]
    all_cpu = [float(s["cpu"]) for s in eng if isinstance(s.get("cpu"), (int, float))]
    active_cpu = [c for c in all_cpu if c > CPU_ACTIVE_MIN_CORES]
    cpu_stat = metric_summary(active_cpu)
    cpu_stat["all_windows"] = metric_summary(all_cpu)
    hwm = [float(s["vmhwm"]) for s in eng
           if isinstance(s.get("vmhwm"), (int, float)) and s.get("vmhwm") > 0]
    smaps_fail = sum(1 for s in samples if "smaps_rollup" in (s.get("read_failures") or []))
    status_fail = sum(1 for s in samples if "status" in (s.get("read_failures") or []))
    total_fail = sum(len(s.get("read_failures") or []) for s in samples)
    workers = python_workers_summary(samples)
    self_pss = _valid_mem_values(self_rows, "pss")
    return {
        "engine": {
            "per_lane_cpu_cores": cpu_stat,
            "rss_mib": memory_summary(eng, "rss", "status"),
            "uss_mib": memory_summary(eng, "uss", "smaps_rollup"),
            "vmhwm_peak_mib": (round(max(hwm), 1) if hwm else None),
            "engine_process_count": len({s.get("pid") for s in eng}),
            "cpu_samples_active_windows": len(active_cpu),
            "cpu_samples_all_windows": len(all_cpu),
            "cpu_lane_statistic": (
                f"stats over active engine windows only (cpu_cores > {CPU_ACTIVE_MIN_CORES}); "
                f"kind=='engine' only (exe is Godot binary, not python, in process tree); "
                f"engine_orphan excluded from this pool"),
            "collection_method": COLLECTION_METHOD,
            "read_failures": sum(len(s.get("read_failures") or []) for s in eng),
        },
        "engine_orphan": {
            "process_count": len({s.get("pid") for s in orph}),
            "sample_count": len(orph),
            "rss_mib": memory_summary(orph, "rss", "status"),
            "uss_mib": memory_summary(orph, "uss", "smaps_rollup"),
            "note": "processes outside this run's process tree whose exe is a Godot binary; reported separately only",
        },
        "python_workers": workers,
        "orchestrator_base_pss_mib": (round(statistics.fmean(self_pss), 1) if self_pss else None),
        "python_worker_count": len(workers),
        "non_orchestrator_worker_count": len([k for k in workers if k != "orchestrator"]),
        "read_failures": {
            "smaps_rollup": smaps_fail, "status": status_fail, "total": total_fail,
        },
    }


def segment_aggregate(samples: list[dict]) -> dict:
    samples = list(samples or [])
    normal = [s for s in samples if s.get("segment") == "normal"]
    mutation = [s for s in samples if s.get("segment") == "mutation"]
    untagged = len(samples) - len(normal) - len(mutation)
    return {
        "normal": aggregate_samples(normal),
        "mutation": aggregate_samples(mutation),
        "untagged_samples": untagged,
    }


def merge_python_workers(sample_groups: list[list[dict]]) -> dict:
    merged = []
    for g in sample_groups or []:
        merged.extend(g or [])
    return python_workers_summary(merged)


def _pos(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0


def split_python_workers_by_sample_count(python_workers: dict, min_samples: int = 2) -> tuple[dict, dict]:
    """把非编排器样本数不足 min_samples 的瞬时工人分到单独披露字典，编排器始终保留。"""
    kept, short = {}, {}
    for k, v in (python_workers or {}).items():
        n = (v or {}).get("samples") if isinstance(v, dict) else 0
        if k == "orchestrator" or (n or 0) >= int(min_samples):
            kept[k] = v
        else:
            short[k] = v
    return kept, short


def check_worker_memory_both_views(python_workers: dict) -> dict:
    """逐项核验每个工人 PSS 与 USS 均来自有效非零样本，且存在非编排器工人且其样本数 >1。"""
    failures: list[str] = []
    pw = python_workers if isinstance(python_workers, dict) else {}
    non_orch = [k for k in pw if k != "orchestrator"]
    if not non_orch:
        failures.append("no_non_orchestrator_python_worker")
    for k in sorted(pw.keys(), key=str):
        w = pw[k] if isinstance(pw[k], dict) else {}
        for view in ("pss_mib", "uss_mib"):
            m = w.get(view) if isinstance(w.get(view), dict) else {}
            n = m.get("samples") or 0
            if (not isinstance(n, (int, float))) or n < 1 or not _pos(m.get("mean")) \
                    or not _pos(m.get("p50")) or not _pos(m.get("peak")):
                failures.append(f"{k}.{view}_must_have_valid_nonzero_samples")
        if k != "orchestrator" and (w.get("samples") or 0) <= 1:
            failures.append(f"{k}.samples_not_gt_1")
    return {"ok": not failures, "failures": failures, "non_orchestrator_worker_count": len(non_orch)}


def _costs_count(doc: dict, key: str) -> int:
    sums = (doc or {}).get(key) if isinstance(doc, dict) else {}
    if not isinstance(sums, dict):
        return 0
    total = 0
    for v in sums.values():
        if isinstance(v, list) and len(v) >= 2 and isinstance(v[1], (int, float)) and not isinstance(v[1], bool):
            total += int(v[1])
    return total


def diff_batch_counts(before_costs: dict, after_costs: dict) -> dict:
    """本次实际执行批数 = 运行前后 renew-unit-costs.json 计数差分；历史累计另字段列出。"""
    bg, ag = _costs_count(before_costs, "gut_size_sums"), _costs_count(after_costs, "gut_size_sums")
    bh, ah = _costs_count(before_costs, "gh_size_sums"), _costs_count(after_costs, "gh_size_sums")
    return {
        "gut_batches_this_run": max(0, ag - bg),
        "gherkin_batches_this_run": max(0, ah - bh),
        "gut_batches_history_cum_before": bg,
        "gut_batches_history_cum_after": ag,
        "gherkin_batches_history_cum_before": bh,
        "gherkin_batches_history_cum_after": ah,
        "batch_count_source": "delta of renew-unit-costs.json size_sums leg counts (after minus before); history fields are cumulative totals, never used as this-run samples",
    }


def normal_batch_checks(batch_diff: dict) -> dict:
    b = batch_diff if isinstance(batch_diff, dict) else {}
    return {
        "normal_gut_batches_ge3": (b.get("gut_batches_this_run") or 0) >= MIN_NORMAL_BATCHES,
        "normal_gherkin_batches_ge3": (b.get("gherkin_batches_this_run") or 0) >= MIN_NORMAL_BATCHES,
    }


def normal_execution_checks(outcome: dict) -> dict:
    out = outcome if isinstance(outcome, dict) else {}
    ex = out.get("executor") if isinstance(out.get("executor"), dict) else {}
    channel = ex.get("channel") if "channel" in ex else out.get("channel")
    raw_af = out.get("already_fresh")
    return {
        "channel": channel,
        "already_fresh": raw_af,
        "fresh": bool(out.get("fresh")),
        "normal_channel_not_noop": channel is not None and channel != "noop",
        "normal_not_already_fresh": raw_af is False,
    }


def build_formula_inputs(normal_stats: dict, non_gqt_pss_mean: float | None = None,
                         limit_source: str = "") -> dict:
    """§SPEC-065 公式输入只取普通负载真实引擎样本（拒绝空池/0.0 与变异负载代算）。"""
    ns = normal_stats if isinstance(normal_stats, dict) else {}
    eng = ns.get("engine") if isinstance(ns.get("engine"), dict) else {}
    cpu = eng.get("per_lane_cpu_cores") if isinstance(eng.get("per_lane_cpu_cores"), dict) else {}
    uss = eng.get("uss_mib") if isinstance(eng.get("uss_mib"), dict) else {}
    lane_cpu, lane_p95 = cpu.get("p50"), cpu.get("p95")
    if not (cpu.get("samples") or 0) or not _pos(lane_cpu) or not _pos(lane_p95):
        raise ValueError(
            f"normal-load engine active CPU samples missing or non-positive (samples={cpu.get('samples')}, "
            f"p50={lane_cpu}, p95={lane_p95}); refuse to fall back to mutation pool or defaults")
    mem_p95 = uss.get("p95")
    if not (uss.get("samples") or 0) or not _pos(mem_p95):
        raise ValueError(
            f"normal-load engine USS samples missing or non-positive (samples={uss.get('samples')}, "
            f"p95={mem_p95}); refuse to fall back to mutation pool, RSS peak or single max")
    base = ns.get("orchestrator_base_pss_mib")
    if not _pos(base):
        raise ValueError(f"orchestrator base PSS from valid smaps_rollup samples missing/non-positive: {base}")
    inputs = {
        "lane_cpu_cores": float(lane_cpu),
        "lane_cpu_p95_cores": float(lane_p95),
        "per_lane_mem_mib": float(mem_p95),
        "reserve_mem_mib": 0.0,
        "base_mem_mib": float(base),
    }
    prov = {
        "lane_cpu_cores": (
            f"normal-load engine per-lane CPU p50 over {cpu['samples']} active sample windows "
            f"(cpu>0.01, kind=engine exe-verified Godot binaries only, no orphans/no python/no mutation samples); "
            f"{COLLECTION_METHOD}"),
        "lane_cpu_p95_cores": (
            f"normal-load engine per-lane CPU p95 over {cpu['samples']} active engine sample windows "
            f"(lease per-lane weight = ceil(p95), anti-spike bound)"),
        "per_lane_mem_mib": (
            f"normal-load engine exclusive USS (smaps_rollup Private_Dirty+Private_Clean, exclusive of shared pages) "
            f"p95 quantile over {uss['samples']} valid non-zero samples; distribution MiB "
            f"mean={uss.get('mean')} p50={uss.get('p50')} p95={uss.get('p95')} peak={uss.get('peak')}; "
            f"p95 robust representative chosen per §SPEC-066 per-lane exclusive memory definition instead of "
            f"single global max {uss.get('peak')} (single max is not typical per-lane occupancy)"),
        "reserve_mem_mib": (
            "extra safety margin inside kernel available memory = 0.0 MiB (T1 ruling: MemAvailable "
            f"already nets out non-gqt usage; measured non-gqt PSS mean {non_gqt_pss_mean} MiB recorded as "
            "reference only, NOT deducted again; extra_engine 2x lane reserve added at plan time)"),
        "base_mem_mib": (
            f"normal-load orchestrator Python process PSS mean ({round(base, 3)} MiB) from valid "
            "non-failed smaps_rollup samples only"),
        "limit_cores": limit_source,
        "segment_scope": "all formula engine inputs (lane_cpu_cores, lane_cpu_p95_cores, per_lane_mem_mib) and base_mem_mib are computed from the normal-load segment only; mutation segment metrics are reported separately",
    }
    return {"inputs": inputs, "provenance": prov}


def calibration_source_report_path(calib_doc: dict) -> str:
    doc = calib_doc if isinstance(calib_doc, dict) else {}
    src = str(doc.get("source") or "")
    if " report " in src:
        return src.split(" report ", 1)[1].strip()
    return ""


def check_calibration_traceability(calib_doc: dict, source_report: dict | None) -> dict:
    doc = calib_doc if isinstance(calib_doc, dict) else {}
    failures: list[str] = []
    ma = doc.get("measured_at")
    if not isinstance(ma, (int, float)) or isinstance(ma, bool) or ma <= 0:
        failures.append("calibration_measured_at_missing_or_invalid")
    src = str(doc.get("source") or "")
    if "see1825_budget_measure" not in src or not calibration_source_report_path(doc):
        failures.append("calibration_source_not_a_budget_measure_report_path")
    if not isinstance(source_report, dict) or not source_report:
        failures.append("source_report_missing_or_unreadable")
    else:
        if source_report.get("script") != "see1825_budget_measure":
            failures.append("source_report_script_is_not_see1825_budget_measure")
        rma = source_report.get("calibration_measured_at")
        if (not isinstance(rma, (int, float)) or isinstance(rma, bool)
                or not isinstance(ma, (int, float)) or abs(rma - ma) > 1e-6):
            failures.append("calibration_measured_at_differs_from_source_report")
        fi = source_report.get("formula_inputs")
        fi = fi if isinstance(fi, dict) else {}
        for k in ("lane_cpu_cores", "per_lane_mem_mib", "reserve_mem_mib", "base_mem_mib"):
            cv, rv = doc.get(k), fi.get(k)
            if cv is None or rv is None or abs(float(cv) - float(rv)) > 1e-6:
                failures.append(f"calibration_value_differs_from_report:{k}")
    return {
        "ok": not failures, "failures": failures, "measured_at": ma,
        "source": src, "source_report_path": calibration_source_report_path(doc),
    }
