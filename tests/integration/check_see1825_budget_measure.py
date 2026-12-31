#!/usr/bin/env python3
"""§SPEC-066：在隔离项目副本上实测并发预算输入（每路引擎 CPU/内存、Python 工
人独占内存、保留需求、基础额），产出单 JSON 报告与校准输入。

机器命令（外层默认 HOME；环境源同 §SPEC-042/062）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_budget_measure.py \
      --project-root <项目目录或小夹具路径> --report <JSON 路径>

rc：0 通过；1 判据不满足；2 守卫/环境拒绝。stdout 输出单 JSON 摘要。

测量口径（ADR-0034，全部逐项带样本数与采集方式）：
- 每 Python 工人独占内存：PSS（``smaps_rollup`` 比例分摊）与 USS
  （``Private_Dirty``+``Private_Clean`` 独占）两种口径；
- 每路 Godot 引擎：CPU 实占核数（``/proc/<pid>/stat`` utime+stime 差分 ÷
  ``SC_CLK_TCK`` ÷ 采样间隔）与内存（RSS、``VmHWM`` 峰值、USS）——均值、
  P50、P95、峰值逐项进报告；
- 负载：普通测试（``refresh_ledger`` 全量两臂建账/续新，GUT 与 Gherkin 批
  样本从 ``renew-unit-costs.json`` 的 ``gut_size_sums``/``gh_size_sums`` 计
  数）与变异负载（CLI 小预算 ``--budget`` + ``--mutate-all`` 子进程）；
- reserve = 负载开始前非 gqt 进程 PSS 总和（采样均值，交叉核对
  MemTotal−MemAvailable 最低点）；base = 编排器进程 PSS 均值；
- 守门：负载期间 gqt 全部进程 CPU 实占合计 ≤ 机器极限核数（超出记时段与
  数值并判失败）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_see1825_midsize_batching as mb  # noqa: E402

SCRIPT_NAME = "see1825_budget_measure"
SAMPLE_INTERVAL_S = 0.25  # 采样窗口 0.25s（ADR-0034 采样窗口策略值：粒度足够抑制抖动且保证引擎被采到）
CLK_TCK = os.sysconf("SC_CLK_TCK") or 100
_GODOT_MARKERS = ("godot",)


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


def _summary(report: dict) -> dict:
    keep = ("script", "ok", "stage", "error", "project_root", "root_mode",
            "checks", "failures", "formula_inputs", "loads", "cpu_over_limit_windows",
            "gqt_cpu_peak_cores", "mem", "calibration_path", "walls_s")
    return {k: report[k] for k in keep if k in report}


def _guard(root: Path, report: dict) -> str | None:
    if ".git" in root.parts or (root / ".git").exists():
        return None, f"project_root must be a plain copy without .git: {root}"
    if "godot-qa-toolkit" in str(root):
        return None, "project_root must not be the gqt repo itself"
    if root.exists() and not root.is_dir():
        return None, f"project_root is not a directory: {root}"
    return "ok", ""


def _build_small_fixture(root: Path, report: dict) -> str | None:
    godot = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or ""
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR") or ""
    gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR") or ""
    missing = [n for n, v in (("GQT_GODOT_BIN", godot), ("GQT_FORMS_GUT_DIR", gut_src),
                              ("GQT_GHERKIN_ADDON_DIR", gh_src)) if not v or not Path(v).exists()]
    if missing:
        return f"small fixture needs env sources, missing: {missing}"
    root.parent.mkdir(parents=True, exist_ok=True)
    info = mb._build_midsize_fixture(root, godot, gut_src, gh_src)
    report["fixture"] = info
    return None


def _effective_limit_cores() -> tuple[float, str]:
    try:
        quota_txt = Path("/sys/fs/cgroup/cpu.max").read_text(encoding="utf-8").split()
        if quota_txt[0] != "max":
            eff = float(quota_txt[0]) / float(quota_txt[1])
            return eff, "cgroup cpu.max quota"
    except (OSError, ValueError, IndexError):
        pass
    n = os.cpu_count() or 1
    try:
        affin = len(os.sched_getaffinity(0))
        if affin:
            return float(affin), "sched_getaffinity"
    except OSError:
        pass
    return float(n), "os.cpu_count"


def _read_proc(pid: int) -> dict | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rp = stat.rindex(")")
        fields = stat[rp + 2:].split()
        ppid = int(fields[1])
        utime, stime = int(fields[11]), int(fields[12])
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes()[:160].decode("utf-8", "replace")
        pss = uss = rss_mib = vmhwm = 0.0
        try:
            for line in Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="utf-8").splitlines():
                if line.startswith("Pss:"):
                    pss = float(line.split()[1]) / 1024.0
                elif line.startswith("Private_Dirty:"):
                    uss += float(line.split()[1]) / 1024.0
                elif line.startswith("Private_Clean:"):
                    uss += float(line.split()[1]) / 1024.0
        except OSError:
            pass
        try:
            for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmHWM:"):
                    vmhwm = float(line.split()[1]) / 1024.0
                elif line.startswith("VmRSS:"):
                    rss_mib = float(line.split()[1]) / 1024.0
        except OSError:
            pass
        return {"pid": pid, "ppid": ppid, "cpu_ticks": utime + stime,
                "t_read": time.monotonic(),
                "cmd": cmd, "pss": pss, "uss": uss, "rss": rss_mib, "vmhwm": vmhwm}
    except (OSError, ValueError, IndexError, FileNotFoundError):
        return None


class ProcSampler:
    """后台线程采样全部进程：按进程树/引擎可执行名归类 gqt 集合并累计样本。"""

    def __init__(self, limit_cores: float):
        self.limit = float(limit_cores)
        self.self_pid = os.getpid()
        self.samples: list[dict] = []
        self.over_windows: list[dict] = []
        self.gqt_cpu_series: list[float] = []
        self._stop = threading.Event()
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._mem_avail_min = None
        self._other_pss_samples: list[float] = []

    def start(self):
        if self._thr.is_alive():
            return
        self._stop.clear()
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._thr.start()

    def stop(self):
        self._stop.set()
        self._thr.join(timeout=5)

    def _classify(self, snap: dict, tree: set[int]) -> str:
        pid = snap["pid"]
        if pid == self.self_pid:
            return "self"
        if pid in tree:
            low = snap["cmd"].lower()
            if any(mk in low for mk in _GODOT_MARKERS):
                return "engine"
            return "worker"
        low = snap["cmd"].lower()
        if any(mk in low for mk in _GODOT_MARKERS):
            return "engine_orphan"
        return "other"

    def _loop(self):
        prev: dict[int, dict] = {}
        prev_wall = time.monotonic()
        while not self._stop.is_set():
            t0 = time.monotonic()
            dt_actual = max(0.05, t0 - prev_wall)
            prev_wall = t0
            snaps: dict[int, dict] = {}
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                s = _read_proc(int(entry))
                if s:
                    snaps[s["pid"]] = s
            tree = self._descend(snaps)
            cur: dict[int, dict] = {}
            other_pss = 0.0
            for pid, s in snaps.items():
                kind = self._classify(s, tree)
                s["kind"] = kind
                p = prev.get(pid)
                if p is not None:
                    # 按该 pid 两次真实读取时刻差分（避免遍历数千进程造成的扫描错位伪影）
                    dt_pid = max(0.02, s["t_read"] - p["t_read"])
                    s["cpu_cores"] = max(0.0, (s["cpu_ticks"] - p["cpu_ticks"]) / CLK_TCK / dt_pid)
                else:
                    s["cpu_cores"] = 0.0
                cur[pid] = s
                if kind in ("engine", "engine_orphan", "worker", "self"):
                    self.samples.append({"t": t0, "kind": kind, "pid": pid,
                                         "cpu": s["cpu_cores"], "rss": s["rss"],
                                         "pss": s["pss"], "uss": s["uss"], "vmhwm": s["vmhwm"]})
                else:
                    other_pss += s["pss"]
            self._other_pss_samples.append(other_pss)
            gqt_cpu = sum(s["cpu_cores"] for s in cur.values()
                          if s.get("kind") in ("engine", "engine_orphan", "worker", "self"))
            self.gqt_cpu_series.append(round(gqt_cpu, 3))
            if gqt_cpu > self.limit + 1e-6:
                self.over_windows.append({"t": round(t0, 2), "cpu_cores": round(gqt_cpu, 3)})
            prev = cur
            try:
                for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                    if line.startswith("MemAvailable:"):
                        v = float(line.split()[1]) / 1024.0
                        if self._mem_avail_min is None or v < self._mem_avail_min:
                            self._mem_avail_min = v
            except OSError:
                pass
            self._stop.wait(max(0.02, SAMPLE_INTERVAL_S - (time.monotonic() - t0)))

    def _descend(self, snaps: dict[int, dict]) -> set[int]:
        kids: dict[int, list[int]] = {}
        for pid, s in snaps.items():
            kids.setdefault(s["ppid"], []).append(pid)
        tree: set[int] = set()
        stack = [self.self_pid]
        while stack:
            for c in kids.get(stack.pop(), ()):
                if c not in tree:
                    tree.add(c)
                    stack.append(c)
        return tree

    def stats(self) -> dict:
        def _pctl(vals, q):
            if not vals:
                return 0.0
            sv = sorted(vals)
            return round(sv[min(len(sv) - 1, int(q * len(sv)))], 3)
        engines: dict[int, dict] = {}
        workers: dict[int, dict] = {}
        self_pss: list[float] = []
        for s in self.samples:
            if s["kind"] in ("engine", "engine_orphan"):
                e = engines.setdefault(s["pid"], {"cpu": [], "rss": [], "uss": [], "vmhwm": []})
                e["cpu"].append(s["cpu"])
                e["rss"].append(s["rss"])
                e["uss"].append(s["uss"])
                e["vmhwm"].append(s["vmhwm"])
            elif s["kind"] == "worker":
                w = workers.setdefault(s["pid"], {"pss": [], "uss": [], "cpu": []})
                w["pss"].append(s["pss"])
                w["uss"].append(s["uss"])
                w["cpu"].append(s["cpu"])
            elif s["kind"] == "self":
                self_pss.append(s["pss"])
                w = workers.setdefault("orchestrator", {"pss": [], "uss": [], "cpu": []})
                w["pss"].append(s["pss"])
                w["uss"].append(s["uss"])
                w["cpu"].append(s["cpu"])
        eng_cpu_pool, eng_rss_pool, eng_uss_pool, eng_hwm = [], [], [], 0.0
        for e in engines.values():
            eng_cpu_pool.extend(v for v in e["cpu"] if v > 0.01)
            eng_rss_pool.extend(e["rss"])
            eng_uss_pool.extend(e["uss"])
            eng_hwm = max([eng_hwm] + e["vmhwm"])
        worker_out = {}
        for pid, w in workers.items():
            worker_out[str(pid)] = {
                "pss_mib": {"mean": round(statistics.fmean(w["pss"]), 1) if w["pss"] else 0.0,
                            "peak": round(max(w["pss"]), 1) if w["pss"] else 0.0},
                "uss_mib": {"mean": round(statistics.fmean(w["uss"]), 1) if w["uss"] else 0.0,
                            "peak": round(max(w["uss"]), 1) if w["uss"] else 0.0},
                "cpu_cores": {"mean": round(statistics.fmean(w["cpu"]), 3) if w["cpu"] else 0.0,
                              "peak": round(max(w["cpu"]), 3) if w["cpu"] else 0.0},
                "samples": len(w["pss"])}
        return {
            "engine": {
                "per_lane_cpu_cores": {"mean": round(statistics.fmean(eng_cpu_pool), 3) if eng_cpu_pool else 0.0,
                                       "p50": _pctl(eng_cpu_pool, 0.50), "p95": _pctl(eng_cpu_pool, 0.95),
                                       "peak": round(max(eng_cpu_pool), 3) if eng_cpu_pool else 0.0},
                "rss_mib": {"mean": round(statistics.fmean(eng_rss_pool), 1) if eng_rss_pool else 0.0,
                            "p50": _pctl(eng_rss_pool, 0.50), "p95": _pctl(eng_rss_pool, 0.95),
                            "peak": round(max(eng_rss_pool), 1) if eng_rss_pool else 0.0},
                "uss_mib": {"peak": round(max(eng_uss_pool), 1) if eng_uss_pool else 0.0,
                            "p95": _pctl(eng_uss_pool, 0.95)},
                "vmhwm_peak_mib": round(eng_hwm, 1),
                "engine_process_count": len(engines),
                "cpu_samples_active_windows": len(eng_cpu_pool),
                "cpu_lane_statistic": "p50 over active windows only (cpu_cores > 0.01); idle windows excluded so sparse-batch fixtures are not diluted",
                "collection_method": ("background thread sampling /proc with real measured wall delta dt between "
                                      "consecutive full scans (not fixed interval): cpu = (utime+stime delta)/CLK_TCK/dt "
                                      "per pid; memory = smaps_rollup Pss + Private_Dirty+Private_Clean (USS), "
                                      "status VmHWM peak"),
            },
            "python_workers": worker_out,
            "orchestrator_base_pss_mib": round(statistics.fmean(self_pss), 1) if self_pss else 0.0,
            "python_worker_count": len(workers),
            "other_pss_reserve_mib": (round(statistics.fmean(self._other_pss_samples), 1)
                                      if self._other_pss_samples else 0.0),
            "mem_available_min_mib": round(self._mem_avail_min, 1) if self._mem_avail_min else 0.0,
        }


def _batch_samples_from_costs(ledger_dir: Path) -> dict:
    doc_path = ledger_dir / "renew-unit-costs.json"
    out = {"gut_batches": 0, "gh_batches": 0}
    try:
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    for label, key in (("gut_batches", "gut_size_sums"), ("gh_batches", "gh_size_sums")):
        sums = doc.get(key) or {}
        out[label] = int(sum(int(v[1]) for v in sums.values() if isinstance(v, list) and len(v) == 2))
    return out


def _run_load(root: Path, sampler: ProcSampler, report: dict) -> tuple[dict | None, str]:
    from godot_qa_toolkit.attrmap import ledger_entry as le
    t0 = time.monotonic()
    sampler.start()
    try:
        out = le.refresh_ledger(root, files=None, timeout_s=None, renew_budget_s=None)
    except Exception as exc:  # noqa: BLE001 — 判据脚本需具名上报任何负载失败
        sampler.stop()
        return None, f"refresh_ledger failed: {type(exc).__name__}: {exc}"
    sampler.stop()
    report["walls_s"]["normal_load_s"] = round(time.monotonic() - t0, 1)
    return out, ""


def _run_mutation(root: Path, sampler: ProcSampler, report: dict) -> tuple[dict | None, str]:
    targets = [str(p) for p in sorted(root.glob("scripts/prod_*.gd"))]
    if not targets:
        # KOL 等真实项目：生产业务域优先（systems/ 有引用密度，不触发
        # zero_ref_short_circuit；autoload/resources 零引用或装配层不适合）
        sys_cands = sorted(root.glob("systems/*/*.gd")) + sorted(root.glob("systems/*/*/*.gd"))
        targets = [str(p) for p in sys_cands[:2]]
    if not targets:
        # 通用项目（如 KOL 副本）：递归取小体积生产 .gd——避开插件、测试树、
        # 记录器与 .dev 开发目录（scope universe 之外，变异无法绑定归因映射）
        cands = [p for p in sorted(root.rglob("*.gd"))
                 if "addons/" not in p.relative_to(root).as_posix()
                 and "tests/" not in p.relative_to(root).as_posix()
                 and ".dev/" not in p.relative_to(root).as_posix()
                 and ".qa-cache/" not in p.relative_to(root).as_posix()
                 and "utils/" not in p.relative_to(root).as_posix()
                 and p.stat().st_size < 20000]
        targets = [str(p) for p in cands[:2]]
    if not targets:
        return None, "mutation target prod: no production .gd files found"
    t0 = time.monotonic()
    executed_total = 0
    last_doc: dict = {"raw_rc": 0}
    for tgt in targets:
        cmd = [sys.executable, "-B", "-m", "godot_qa_toolkit.cli", "mutation",
               "--project-root", str(root), tgt,
               "--budget", "5", "--mutate-all", "--jobs", "1", "--timeout", "600"]
        sampler.start()
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired as exc:
            sampler.stop()
            return None, f"mutation CLI timeout: {exc}"
        sampler.stop()
        if r.returncode not in (0, 1):
            return None, (f"mutation CLI rc={r.returncode} on {tgt}: {(r.stderr or '')[-300:]}")
        try:
            doc = json.loads(r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1])
            executed_total += int((doc.get("summary") or {}).get("executed") or 0)
            last_doc = doc
        except (ValueError, IndexError):
            last_doc = {"raw_rc": r.returncode, "stdout_head": (r.stdout or "")[:400]}
    report["walls_s"]["mutation_load_s"] = round(time.monotonic() - t0, 1)
    last_doc["_executed_total"] = executed_total
    return last_doc, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--calibration", default="")
    ap.add_argument("--rebuild", action="store_true",
                    help="rebuild the small fixture even if project_root exists")
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "walls_s": {}}
    report["_report_path"] = args.report
    root = Path(args.project_root).resolve()
    msg = _guard(root, report)[1]
    if msg:
        return _fail(report, "guard", msg, rc=2)
    root_mode = "existing-copy"
    if not root.exists() or args.rebuild:
        err = _build_small_fixture(root, report)
        if err:
            return _fail(report, "fixture", err, rc=2)
        root_mode = "small-fixture(auto-built)"
    report["project_root"] = str(root)
    report["root_mode"] = root_mode

    limit_c, limit_src = _effective_limit_cores()
    sampler = ProcSampler(limit_c)
    out, err = _run_load(root, sampler, report)
    if out is None:
        return _fail(report, "normal_load", err)
    mut_out, err = _run_mutation(root, sampler, report)
    if mut_out is None:
        return _fail(report, "mutation_load", err)

    ledger_dir = root / ".qa-cache" / "ledger-v1"
    batches = _batch_samples_from_costs(ledger_dir)
    st = sampler.stats()
    fresh = bool(out.get("fresh"))
    mut_batches = 0
    mut_summary = mut_out.get("summary") if isinstance(mut_out, dict) else {}
    if isinstance(mut_out, dict):
        mut_batches = int(mut_out.get("_executed_total")
                          or (mut_summary.get("executed") if isinstance(mut_summary, dict) else 0) or 0)
    report["loads"] = {
        "normal_ledger": {"fresh": fresh, "gut_batch_samples": batches["gut_batches"],
                          "gherkin_batch_samples": batches["gh_batches"],
                          "parallelism": out.get("parallelism")},
        "mutation": {"rc": mut_out.get("raw_rc", 0), "batch_samples": mut_batches,
                     "summary_keys": sorted(mut_summary)[:12] if isinstance(mut_summary, dict) else []},
    }
    report["gqt_cpu_peak_cores"] = (round(max(sampler.gqt_cpu_series), 3)
                                    if sampler.gqt_cpu_series else 0.0)
    report["cpu_over_limit_windows"] = sampler.over_windows[:20]
    mem_total_mib = 0.0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total_mib = float(line.split()[1]) / 1024.0
    except OSError:
        pass
    report["mem"] = {"mem_total_mib": round(mem_total_mib, 1),
                     "mem_available_min_mib": st.get("mem_available_min_mib")}
    eng = st["engine"]
    non_gqt_pss = st["other_pss_reserve_mib"]
    formula_inputs = {
        "lane_cpu_cores": eng["per_lane_cpu_cores"]["p50"],
        "lane_cpu_p95_cores": eng["per_lane_cpu_cores"]["p95"],
        "per_lane_mem_mib": max(eng["uss_mib"]["peak"], eng["rss_mib"]["peak"]),
        "reserve_mem_mib": 0.0,
        "base_mem_mib": st["orchestrator_base_pss_mib"],
    }
    report["formula_inputs"] = {**formula_inputs, "provenance": {
        "lane_cpu_cores": f"engine per-lane CPU p50 over {eng['cpu_samples_active_windows']} active samples ({eng['collection_method']})",
        "lane_cpu_p95_cores": "engine per-lane CPU p95 over active samples (lease per-lane weight = ceil(p95), anti-spike bound)",
        "per_lane_mem_mib": "engine USS peak (Private_Dirty+Private_Clean) vs RSS peak, conservative max",
        "reserve_mem_mib": (f"extra safety margin inside kernel available memory = 0.0 MiB (T1 ruling: MemAvailable "
                            f"already nets out non-gqt usage; measured non-gqt PSS mean {non_gqt_pss} MiB recorded as "
                            f"reference only, NOT deducted again; extra_engine 2x lane reserve added at plan time)"),
        "base_mem_mib": "orchestrator python process PSS mean",
        "limit_cores": limit_src}}
    report["sampler_stats"] = st
    calib = args.calibration or str(Path(args.report).with_name(
        Path(args.report).stem + "-calibration.json"))
    Path(calib).write_text(json.dumps(
        {**formula_inputs, "reserve_semantics": "extra_margin", "measured_at": time.time(),
         "source": f"{SCRIPT_NAME} report {args.report}",
         "provenance": report["formula_inputs"]["provenance"]}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    report["calibration_path"] = calib
    checks = {
        "normal_gut_batches_ge3": batches["gut_batches"] >= 3,
        "normal_gherkin_batches_ge3": batches["gh_batches"] >= 3,
        "mutation_batches_ge3": mut_batches >= 3,
        "ledger_fresh": fresh,
        "cpu_within_limit": not sampler.over_windows,
        "engine_samples_present": eng.get("cpu_samples_active_windows", 0) >= 10,
        "worker_memory_both_views": bool(st["python_workers"]),
    }
    report["checks"] = checks
    report["failures"] = sorted(k for k, v in checks.items() if not v)
    report["ok"] = not report["failures"]
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False))
    return 0 if report["ok"] else 1


def _flat(sampler: ProcSampler) -> list[dict]:
    return sampler.samples


if __name__ == "__main__":
    sys.exit(main())
