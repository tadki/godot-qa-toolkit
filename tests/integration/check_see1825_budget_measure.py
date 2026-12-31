#!/usr/bin/env python3
"""§SPEC-066：在隔离项目副本上实测并发预算输入（每路引擎 CPU/内存、Python 工
人独占内存、保留需求、基础额），产出单 JSON 报告与校准输入。

机器命令（外层默认 HOME；环境源同 §SPEC-042/062）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_budget_measure.py --help

rc：0 通过；1 判据不满足；2 守卫/环境拒绝。stdout 输出单 JSON 摘要。

测量口径（ADR-0034 与 §SPEC-069 防虚报硬门）：
- 普通负载：运行前删掉复制件账本目录 `.qa-cache/ledger-v1`（同时删掉旧 `renew-progress.json`
  断点与旧 `renew-unit-costs.json`），让 `refresh_ledger(files=None)` 做真实无 header 全量建账，
  不走 `noop` 短路；报告原样记录返回的 `channel` 与 `already_fresh`；
- 批数：普通两臂本次执行批数取运行前后 costs 差分（本脚本先删旧账，删前累计另字段披露），
  账本 `renew-unit-costs.json` 历史累计批数另列，自检 `normal_*_batches_ge3` 只看本次差分；
- 进程身份：按 `/proc/<pid>/exe` 解析出的真实二进制 basename 分类（Godot 二进制且非 Python
  才是引擎），不读 cmdline 子串；非本进程树引擎归 `engine_orphan` 单列报告，不进 `engine` 每路池，
  也不计入本任务 gqt 进程 CPU 合计；
- 分段：普通负载与变异负载各自独立 `ProcSampler` 实例、独立样本池与计时，互不混池；
- 内存：`smaps_rollup` 读取失败（含截断无 Pss）记 `pss=None, uss=None` 并累计 `read_failures`，
  0.0 绝不入池；RSS/USS/CPU 逐项给 mean/p50/p95/peak 与各自样本数；
- 公式输入 `lane_cpu_cores`（普通段引擎 CPU p50）、`lane_cpu_p95_cores`（普通段引擎 CPU p95）、
  `per_lane_mem_mib`（普通段引擎独占 USS p95 稳健代表值）与 `base_mem_mib` 只来自普通负载段。
"""

from __future__ import annotations

import argparse
import json
import hashlib
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_HERE.parent))

import check_see1825_renew_preflight as pf  # noqa: E402
from tests.support import budget_measure_guards as g  # noqa: E402
from tests.support import budget_script_guards as bsg  # noqa: E402

SCRIPT_NAME = "see1825_budget_measure"
SAMPLE_INTERVAL_S = 0.25
CLK_TCK = os.sysconf("SC_CLK_TCK") or 100

SMALL_PROD_SRC = (
    "extends Node\n\n"
    "func value() -> int:\n"
    "\treturn 2 + 3\n\n"
    "func bonus(x: int) -> int:\n"
    "\tif x > 10:\n"
    "\t\treturn x * 2\n"
    "\treturn x + 1\n"
)

def _small_gut_src(idx: int, prod: str) -> str:
    hi, lo = 15 + (idx % 5), 3 + (idx % 4)
    return (
        f'extends GutTest\nconst P0 = preload("res://scripts/{prod}")\n\n'
        "func test_value() -> void:\n\tassert_eq(P0.new().value(), 5)\n\n"
        f"func test_bonus_hi() -> void:\n\tassert_eq(P0.new().bonus({hi}), {hi * 2})\n\n"
        f"func test_bonus_lo() -> void:\n\tassert_eq(P0.new().bonus({lo}), {lo + 1})\n"
    )


def _fail(report: dict, stage: str, msg: str, rc: int = 1) -> int:
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    rep_path = report.get("_report_path")
    if rep_path:
        try:
            Path(rep_path).write_text(
                json.dumps(report, ensure_ascii=False, indent=1, default=str),
                encoding="utf-8")
        except OSError as exc:
            print(f"warning: fail report write failed: {exc}", file=sys.stderr)
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return rc


def _summary(report: dict) -> dict:
    keep = ("script", "ok", "stage", "error", "project_root", "root_mode",
            "checks", "failures", "formula_inputs", "loads", "cpu_over_limit_windows",
            "gqt_cpu_peak_cores", "mem", "calibration_path", "calibration_measured_at",
            "walls_s")
    return {k: report[k] for k in keep if k in report}


_PROTECTED_BODIES_DEFAULT = (
    "/tmp/see1807-kol-ledger-seed", "/tmp/see1807-d013-new-baseline")


def _copy_probes(root: Path) -> tuple[int, list]:
    hard = 0
    escapes = []
    root_s = str(root)
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            p = Path(dirpath) / name
            try:
                if p.is_symlink():
                    rp = os.path.realpath(p)
                    if rp != root_s and not rp.startswith(root_s + os.sep):
                        escapes.append(str(p))
                    continue
                if p.stat().st_nlink > 1:
                    hard += 1
            except OSError:
                continue
    return hard, escapes


def _engine_face() -> dict:
    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or ""
    face = {"path": str(cand) if cand else None}
    if cand and Path(cand).is_file():
        h = hashlib.sha256()
        with open(cand, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        face["sha256"] = h.hexdigest()
    else:
        face["sha256"] = None
    return face


def _guard(root: Path, report: dict) -> tuple[str | None, str]:
    if ".git" in root.parts or (root / ".git").exists():
        return None, f"project_root must be a plain copy without .git: {root}"
    if "godot-qa-toolkit" in str(root):
        return None, "project_root must not be the gqt repo itself"
    if root.exists() and not root.is_dir():
        return None, f"project_root is not a directory: {root}"
    protected = [p for p in os.environ.get(
        "GQT_PROTECTED_BODIES", ":".join(_PROTECTED_BODIES_DEFAULT)).split(":") if p]
    reason = bsg.protected_root_reason(str(root), protected)
    if reason:
        return None, reason
    if root.exists():
        hard, escapes = _copy_probes(root)
        reason = bsg.copy_integrity_reason(hard, escapes)
        if reason:
            return None, reason
    return "ok", ""

def _fixture_env() -> tuple[str, str, str, list[str]]:
    godot = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or ""
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR") or ""
    gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR") or ""
    missing = [n for n, v in (("GQT_GODOT_BIN", godot), ("GQT_FORMS_GUT_DIR", gut_src),
                              ("GQT_GHERKIN_ADDON_DIR", gh_src)) if not v or not Path(v).exists()]
    return godot, gut_src, gh_src, missing


def _write_fixture_files(root: Path, gut_src: str, gh_src: str,
                         gut_n: int, feature_n: int) -> None:
    prods = list(pf.PROD_FILES)
    root.mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="b06e1_fixture"\n\n'
        '[autoload]\nProbe="*res://scripts/probe.gd"\n', encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/unit"], "include_subdirs": True,
        "prefix": "test_", "should_exit": True}), encoding="utf-8")
    (root / "scripts" / "probe.gd").write_text(pf._prod_src(), encoding="utf-8")
    for prod in prods:
        (root / "scripts" / prod).write_text(SMALL_PROD_SRC, encoding="utf-8")
    tests_dir = root / "tests" / "unit"
    tests_dir.mkdir(parents=True, exist_ok=True)
    for i in range(gut_n):
        (tests_dir / f"test_s{i + 1:02d}.gd").write_text(
            _small_gut_src(i, prods[i % len(prods)]), encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut", dirs_exist_ok=True)
    shutil.copytree(gh_src, root / "addons" / "gqt_gherkin", dirs_exist_ok=True)
    gh_dir = tests_dir.parent.parent / "addons" / "gqt_gherkin"
    (gh_dir / "harness.gd").write_text(pf._HARNESS_GD, encoding="utf-8")
    for leftover in ("project_checks.gd", "project_checks.gd.uid"):
        lp = gh_dir / leftover
        if lp.is_file():
            lp.unlink()
    feats_dir = gh_dir / "features"
    feats_dir.mkdir(parents=True, exist_ok=True)
    for old in feats_dir.glob("*.feature"):
        old.unlink()
    for i in range(feature_n):
        name = f"f{i + 1:02d}"
        (feats_dir / f"{name}.feature").write_text(pf._feature_src(name), encoding="utf-8")

def _build_small_fixture(root: Path, report: dict,
                         gut_n: int = 12, feature_n: int = 8) -> str | None:
    from godot_qa_toolkit.measurement.renew_runtime import (
        isolated_probe_env, remove_isolated_probe_env)

    godot, gut_src, gh_src, missing = _fixture_env()
    if missing:
        return f"small fixture needs env sources, missing: {missing}"
    t0 = time.monotonic()
    try:
        if root.exists():
            shutil.rmtree(root)
        _write_fixture_files(root, gut_src, gh_src, gut_n, feature_n)
        env, iso_root = isolated_probe_env()
        try:
            proc = subprocess.run(
                [godot, "--headless", "--path", str(root), "--import"],
                capture_output=True, text=True, timeout=180,
                env={**env, "GQT_CSV_READ_LOG": ""})
            if proc.returncode != 0:
                return f"fixture --import rc={proc.returncode}: {(proc.stderr or '')[-400:]}"
        finally:
            remove_isolated_probe_env(iso_root)
    except Exception as exc:  # noqa: BLE001 — fixture failure reported with stage
        return f"small fixture build failed: {type(exc).__name__}: {exc}"
    report["fixture"] = {
        "fixture_kind": "small-both-arms-first-run-samples",
        "gut_scripts": gut_n, "features": feature_n,
        "fixture_setup_wall_s": round(time.monotonic() - t0, 1),
        "normal_mode": "remove-ledger-dir-full-first-build",
        "choice_rationale": (
            "chose remove-ledger full first build over touching one prod file: "
            "full build exercises both arms at full universe size without depending on one "
            "file's coverage fan-out, and first-run batch sample plan (§SPEC-068③, n>=6 -> "
            "two size groups x >=2 batches) yields >=4 real batches per arm"),
    }
    return None

def _effective_limit_cores() -> tuple[float, str]:
    try:
        quota_txt = Path("/sys/fs/cgroup/cpu.max").read_text(encoding="utf-8").split()
        if quota_txt[0] != "max":
            return float(quota_txt[0]) / float(quota_txt[1]), "cgroup cpu.max quota"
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


def _read_smaps(pid: int) -> tuple[float | None, float | None]:
    try:
        txt = Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="utf-8")
    except OSError:
        return None, None
    pss = None
    uss_kb = 0.0
    for line in txt.splitlines():
        parts = line.split()
        if not parts or len(parts) < 2:
            continue
        if line.startswith("Pss:"):
            pss = float(parts[1]) / 1024.0
        elif line.startswith("Private_Dirty:") or line.startswith("Private_Clean:"):
            uss_kb += float(parts[1])
    if pss is None:
        return None, None
    return pss, uss_kb / 1024.0

def _read_status(pid: int) -> tuple[float | None, float | None]:
    try:
        txt = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return None, None
    rss = vmhwm = None
    for line in txt.splitlines():
        if line.startswith("VmRSS:"):
            rss = float(line.split()[1]) / 1024.0
        elif line.startswith("VmHWM:"):
            vmhwm = float(line.split()[1]) / 1024.0
    return rss, vmhwm


def _basic_proc(pid: int) -> dict | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        fields = raw[raw.rindex(")") + 2:].split()
        ppid, utime, stime = int(fields[1]), int(fields[11]), int(fields[12])
    except (OSError, ValueError, IndexError):
        return None
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
    except OSError:
        exe = ""
    return {"pid": pid, "ppid": ppid, "cpu_ticks": utime + stime,
            "t_read": time.monotonic(), "exe": exe, "cmd": "", "comm": "",
            "pss": None, "uss": None, "rss": None, "vmhwm": None,
            "read_failures": [], "mem_sampled": False}


def _enrich_proc(s: dict) -> None:
    pid = s["pid"]
    try:
        s["comm"] = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        s["comm"] = ""
    try:
        s["cmd"] = (Path(f"/proc/{pid}/cmdline").read_bytes()
                    .replace(b"\x00", b" ").decode("utf-8", "replace")[:512])
    except OSError:
        s["cmd"] = ""
    pss, uss = _read_smaps(pid)
    rss, vmhwm = _read_status(pid)
    s["pss"], s["uss"], s["rss"], s["vmhwm"] = pss, uss, rss, vmhwm
    s["mem_sampled"] = True
    rf = []
    if pss is None:
        rf.append("smaps_rollup")
    if rss is None:
        rf.append("status")
    s["read_failures"] = rf


def _read_proc(pid: int) -> dict | None:
    s = _basic_proc(pid)
    if s is None:
        return None
    _enrich_proc(s)
    return s

class ProcSampler:
    """Background thread sampler with explicit segment label and exe-identity kinds."""

    def __init__(self, limit_cores: float, segment: str = "normal"):
        self.limit = float(limit_cores)
        self.segment = str(segment or "normal")
        self.self_pid = os.getpid()
        self.samples: list[dict] = []
        self.over_windows: list[dict] = []
        self.gqt_cpu_series: list[float] = []
        self._stop = threading.Event()
        self._thr: threading.Thread | None = None
        self._mem_avail_min: float | None = None
        self._other_pss_samples: list[float] = []

    def start(self) -> None:
        if self._thr is not None and self._thr.is_alive():
            return
        self._stop.clear()
        self._thr = threading.Thread(target=self._loop, daemon=True)
        self._thr.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thr is not None:
            self._thr.join(timeout=5)

    def _classify(self, snap: dict, tree: set) -> str:
        return g.classify_process(snap, tree, self.self_pid)

    def _descend(self, snaps: dict) -> set:
        return g.process_tree_pids(list(snaps.values()), self.self_pid)

    def _loop(self) -> None:
        prev: dict = {}
        while not self._stop.is_set():
            t0 = time.monotonic()
            snaps = {}
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                s = _basic_proc(int(entry))
                if s is not None:
                    snaps[s["pid"]] = s
            tree = self._descend(snaps)
            for pid, s in snaps.items():
                if pid == self.self_pid or pid in tree or g.is_godot_executable(s["exe"], ""):
                    _enrich_proc(s)
            prev = self._absorb(t0, snaps, prev, tree)
            self._track_mem()
            self._stop.wait(max(0.02, SAMPLE_INTERVAL_S - (time.monotonic() - t0)))

    def _absorb(self, t0: float, snaps: dict, prev: dict, tree: set) -> None:
        other_pss = 0.0
        cpu_rows = []
        for pid, s in snaps.items():
            kind = self._classify(s, tree)
            s["kind"] = kind
            p = prev.get(pid)
            cpu = 0.0
            if p is not None and s["cpu_ticks"] >= p["cpu_ticks"]:
                cpu = max(0.0, (s["cpu_ticks"] - p["cpu_ticks"]) / CLK_TCK / max(0.02, s["t_read"] - p["t_read"]))
            s["cpu_cores"] = cpu
            cpu_rows.append({"kind": kind, "cpu": cpu})
            if kind in ("engine", "worker", "self", "engine_orphan"):
                self.samples.append({
                    "t": t0, "segment": self.segment, "kind": kind, "pid": pid,
                    "is_python": g.is_python_process(s), "cpu": cpu,
                    "rss": s["rss"], "pss": s["pss"], "uss": s["uss"],
                    "vmhwm": s["vmhwm"], "read_failures": s["read_failures"]})
            elif kind == "other" and s["pss"] is not None:
                other_pss += s["pss"]
        if other_pss > 0.0:
            self._other_pss_samples.append(other_pss)
        total = g.gqt_cpu_cores_sum(cpu_rows)
        self.gqt_cpu_series.append(round(total, 3))
        if total > self.limit + 1e-6:
            self.over_windows.append({"t": round(t0, 2), "cpu_cores": round(total, 3), "segment": self.segment})
        return snaps

    def _track_mem(self) -> None:
        try:
            lines = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines:
            if line.startswith("MemAvailable:"):
                v = float(line.split()[1]) / 1024.0
                if self._mem_avail_min is None or v < self._mem_avail_min:
                    self._mem_avail_min = v

    def stats(self) -> dict:
        out = g.aggregate_samples(self.samples)
        out["segment"] = self.segment
        out["mem_available_min_mib"] = (
            round(self._mem_avail_min, 1) if self._mem_avail_min is not None else None)
        out["other_pss_reserve_mib"] = (
            round(statistics.fmean(self._other_pss_samples), 1) if self._other_pss_samples else None)
        return out

def _read_json_file(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _hist_sums(costs: dict) -> tuple[int, int]:
    out = []
    for key in ("gut_size_sums", "gh_size_sums"):
        sub = (costs or {}).get(key) or {}
        total = sum(int(v[1]) for v in sub.values() if isinstance(v, list) and len(v) == 2) if isinstance(sub, dict) else 0
        out.append(total)
    return out[0], out[1]


def _records_state_summary(root: Path) -> dict:
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    st = lg.records_state(str(root))
    kinds: dict[str, int] = {}
    for mm in st.get("mismatches") or []:
        key = str(mm.get("kind") or mm.get("code") or "unknown")
        kinds[key] = int(kinds.get(key, 0)) + 1
    return {"fresh": bool(st.get("fresh")), "mismatch_count": len(st.get("mismatches") or []),
            "missing_count": len(st.get("missing") or []), "mismatch_kinds": kinds}


def _prepare_normal_reset(root: Path) -> tuple[str, dict, dict]:
    ledger_dir = root / ".qa-cache" / "ledger-v1"
    costs_path = ledger_dir / "renew-unit-costs.json"
    pre_hist_g, pre_hist_gh = _hist_sums(_read_json_file(costs_path))
    existed = ledger_dir.exists()
    try:
        if existed:
            shutil.rmtree(ledger_dir)
    except OSError as exc:
        return f"remove ledger dir failed ({ledger_dir}): {type(exc).__name__}: {exc}", {}, {}
    before_for_diff = _read_json_file(costs_path)
    info = {
        "strategy": "remove-ledger-dir-for-full-first-build",
        "ledger_dir": str(ledger_dir),
        "ledger_existed_before": existed,
        "ledger_heads_present_after_removal": (ledger_dir / "heads.json").is_file(),
        "pre_removal_history_cum_batches": {"gut": pre_hist_g, "gherkin": pre_hist_gh},
        "why": (
            "chose remove-ledger full first build over touching one production file: "
            "full first build runs both arms over the whole universe without depending on a single "
            "file's fan-out; first-run batch plan (no prior fit, n>=6 -> two size groups x >=2 batches) "
            "yields >=4 batches per arm; removing ledger-v1 also drops renew-progress.json resume "
            "checkpoints and old renew-unit-costs so diff baseline is the post-reset file"),
    }
    return "", info, before_for_diff

def _run_normal_load(root: Path, limit_c: float, report: dict):
    err, info, before_for_diff = _prepare_normal_reset(root)
    report["normal_load_preparation"] = info
    sampler = ProcSampler(limit_c, segment="normal")
    if err:
        return None, sampler, before_for_diff, err
    from godot_qa_toolkit.attrmap import ledger_entry as le

    t0 = time.monotonic()
    out = None
    run_err = ""
    sampler.start()
    try:
        out = le.refresh_ledger(str(root), files=None, timeout_s=None, renew_budget_s=None)
    except Exception as exc:  # noqa: BLE001 — criterion script reports any load failure by name
        run_err = f"refresh_ledger failed: {type(exc).__name__}: {exc}"
    sampler.stop()
    report["walls_s"]["normal_load_s"] = round(time.monotonic() - t0, 1)
    return out, sampler, before_for_diff, run_err

def _mutation_targets(root: Path) -> list[str]:
    targets = [str(p) for p in sorted(root.glob("scripts/prod_*.gd"))[:2]]
    if not targets:
        sys_cands = sorted(root.glob("systems/*/*.gd")) + sorted(root.glob("systems/*/*/*.gd"))
        targets = [str(p) for p in sys_cands[:2]]
    if not targets:
        skip = {"addons", "tests", ".dev", ".qa-cache", "utils"}
        cands = [p for p in sorted(root.rglob("*.gd"))
                 if not (skip & set(p.relative_to(root).parts)) and p.stat().st_size < 20000]
        targets = [str(p) for p in cands[:2]]
    return targets


def _run_one_mutation(tgt: str, root: Path, env: dict) -> tuple[dict, int, str]:
    cmd = [sys.executable, "-B", "-m", "godot_qa_toolkit.cli", "mutation",
           "--project-root", str(root), tgt,
           "--budget", "5", "--mutate-all", "--jobs", "1", "--timeout", "600"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=env)
    except subprocess.TimeoutExpired as exc:
        return {}, 0, f"mutation CLI timeout on {tgt}: {exc}"
    if r.returncode not in (0, 1):
        return {}, 0, f"mutation CLI rc={r.returncode} on {tgt}: {(r.stderr or '')[-300:]}"
    out = r.stdout or ""
    i, j = out.find("{"), out.rfind("}")
    try:
        doc = json.loads(out[i:j + 1]) if 0 <= i < j else {}
    except ValueError:
        doc = {}
    if not isinstance(doc, dict):
        doc = {}
    executed = int((doc.get("summary") or {}).get("executed") or 0)
    return doc, executed, ""

def _run_mutation(root: Path, limit_c: float, report: dict) -> tuple[dict | None, str, ProcSampler]:
    targets = _mutation_targets(root)
    sampler = ProcSampler(limit_c, segment="mutation")
    if not targets:
        return None, "mutation target prod: no production .gd files found", sampler
    env = dict(os.environ)
    src_dir = str(Path(__file__).resolve().parents[2] / "src")
    extra = env.get("PYTHONPATH") or ""
    env["PYTHONPATH"] = src_dir + (os.pathsep + extra if env.get("PYTHONPATH") else "")
    report["mutation_targets"] = [str(Path(t).relative_to(root)) for t in targets]
    t0 = time.monotonic()
    total = 0
    last_doc: dict = {"raw_rc": 0}
    err = ""
    sampler.start()
    for tgt in targets:
        doc, n, e = _run_one_mutation(tgt, root, env)
        total += n
        if e:
            err = e
            break
        last_doc = dict(doc)
        last_doc["_last_target"] = str(Path(tgt).relative_to(root))
    sampler.stop()
    report["walls_s"]["mutation_load_s"] = round(time.monotonic() - t0, 1)
    last_doc["_executed_total"] = int(total)
    if err:
        return None, err, sampler
    return last_doc, "", sampler

def _normal_output_block(out: dict, before_for_diff: dict, root: Path) -> tuple[dict, dict]:
    ex_checks = g.normal_execution_checks(out)
    after_costs = _read_json_file(root / ".qa-cache" / "ledger-v1" / "renew-unit-costs.json")
    diff = g.diff_batch_counts(before_for_diff, after_costs)
    hist_g_after, hist_gh_after = _hist_sums(after_costs)
    par = out.get("parallelism") if isinstance(out.get("parallelism"), dict) else {}
    block = {
        "fresh": ex_checks["fresh"],
        "channel": ex_checks["channel"],
        "already_fresh": ex_checks["already_fresh"],
        "gut_batches_this_run": diff["gut_batches_this_run"],
        "gherkin_batches_this_run": diff["gherkin_batches_this_run"],
        "gut_batches_history_cum": hist_g_after,
        "gherkin_batches_history_cum": hist_gh_after,
        "gut_batch_samples": diff["gut_batches_this_run"],
        "gherkin_batch_samples": diff["gherkin_batches_this_run"],
        "batch_samples_note": "gut_batch_samples/gherkin_batch_samples equal *this_run counts; historical cum listed separately",
        "batch_counts": diff,
        "executed_scripts_count": len(out.get("selected_scripts") or []),
        "parallelism": par,
        "records_after": _records_state_summary(root),
    }
    return block, ex_checks

def _worker_and_formula_summary(normal_samples: list, mutation_samples: list, non_gqt_pss_ref, limit_src: str) -> dict:
    all_samples = list(normal_samples) + list(mutation_samples)
    seg = g.segment_aggregate(all_samples)
    merged = g.merge_python_workers([list(normal_samples), list(mutation_samples)])
    kept, short = g.split_python_workers_by_sample_count(merged, min_samples=2)
    worker_check = g.check_worker_memory_both_views(kept)
    formula_ok = True
    formula_err = ""
    formula_inputs: dict = {}
    try:
        built = g.build_formula_inputs(seg["normal"], non_gqt_pss_ref, limit_src)
        formula_inputs = {**built["inputs"], "provenance": built["provenance"]}
    except ValueError as exc:
        formula_ok = False
        formula_err = str(exc)
    n_act = sum(1 for s in normal_samples if s.get("kind") == "engine" and (s.get("cpu") or 0) > g.CPU_ACTIVE_MIN_CORES)
    m_act = sum(1 for s in mutation_samples if s.get("kind") == "engine" and (s.get("cpu") or 0) > g.CPU_ACTIVE_MIN_CORES)
    seg_ok = (seg["untagged_samples"] == 0
              and seg["normal"]["engine"]["cpu_samples_active_windows"] == n_act
              and seg["mutation"]["engine"]["cpu_samples_active_windows"] == m_act)
    return {
        "seg": seg, "merged_workers": merged, "kept_workers": kept,
        "short_workers": short, "worker_check": worker_check,
        "formula_ok": formula_ok, "formula_err": formula_err,
        "formula_inputs": formula_inputs, "segments_disjoint": seg_ok,
    }

def _vals_complete(metric: dict) -> bool:
    m = metric if isinstance(metric, dict) else {}
    vals = [m.get(k) for k in ("mean", "p50", "p95", "peak")]
    return all(v is not None for v in vals) and (m.get("samples") or 0) > 0


def _min_avail(vals: list) -> float | None:
    good = [float(v) for v in vals if v is not None]
    return round(min(good), 1) if good else None

def _sampler_block(normal_s: ProcSampler, mutation_s: ProcSampler, wf: dict) -> dict:
    n_st, m_st = normal_s.stats(), mutation_s.stats()
    avail_min = _min_avail([n_st.get("mem_available_min_mib"), m_st.get("mem_available_min_mib")])
    return {
        "scope_note": "top-level engine/python_workers come from normal segment (workers merged across normal+mutation); mutation pool reported separately",
        "engine": n_st["engine"],
        "engine_orphan": n_st["engine_orphan"],
        "python_workers": wf["kept_workers"],
        "python_workers_all_observed": wf["merged_workers"],
        "python_workers_short_lived_excluded": wf["short_workers"],
        "worker_memory_check": wf["worker_check"],
        "orchestrator_base_pss_mib": n_st.get("orchestrator_base_pss_mib"),
        "python_worker_count": len(wf["kept_workers"]),
        "read_failures": n_st["read_failures"],
        "mem_available_min_mib": avail_min,
        "mutation": m_st,
        "normal": n_st,
    }

def _checks_block(normal_block: dict, ex_checks: dict, mut_batches: int, wf: dict,
                  over_windows: list, formula_ok: bool) -> dict:
    eng = normal_block["engine"]
    bflags = g.normal_batch_checks(normal_block["batch_counts"])
    rec_after = normal_block["records_after"]
    return {
        "normal_channel_not_noop": bool(ex_checks["normal_channel_not_noop"]),
        "normal_not_already_fresh": bool(ex_checks["normal_not_already_fresh"]),
        "normal_gut_batches_ge3": bool(bflags["normal_gut_batches_ge3"]),
        "normal_gherkin_batches_ge3": bool(bflags["normal_gherkin_batches_ge3"]),
        "mutation_batches_ge3": mut_batches >= 3,
        "ledger_fresh": bool(normal_block["fresh"] and rec_after.get("fresh")),
        "cpu_within_limit": not over_windows,
        "engine_samples_present": (eng["cpu_samples_active_windows"] or 0) >= 10,
        "engine_cpu_stats_complete": _vals_complete(eng["per_lane_cpu_cores"]),
        "engine_mem_stats_complete": _vals_complete(eng["rss_mib"]) and _vals_complete(eng["uss_mib"]),
        "worker_memory_both_views": bool(wf["worker_check"]["ok"]),
        "segments_disjoint": bool(wf["segments_disjoint"]),
        "formula_inputs_valid": bool(formula_ok),
    }

def _write_calibration(inputs: dict, provenance: dict, report_path: str, calib_arg: str) -> tuple[str, float]:
    calib_path = calib_arg or str(Path(report_path).with_name(Path(report_path).stem + "-calibration.json"))
    ts = time.time()
    keys = ("lane_cpu_cores", "lane_cpu_p95_cores", "per_lane_mem_mib", "reserve_mem_mib", "base_mem_mib")
    doc = {k: inputs.get(k) for k in keys}
    doc.update({
        "reserve_semantics": "extra_margin",
        "measured_at": ts,
        "source": f"{SCRIPT_NAME} report {report_path}",
        "provenance": provenance,
    })
    Path(calib_path).write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return calib_path, ts

def _finalize_and_emit(report: dict, out: dict, normal_s: ProcSampler, mut_s: ProcSampler,
                       mut_out: dict, before_for_diff: dict, limit_src: str, calib_arg: str) -> int:
    normal_block, ex_checks = _normal_output_block(out, before_for_diff, Path(report["project_root"]))
    mut_batches = int(mut_out.get("_executed_total") or 0)
    mut_sum = mut_out.get("summary") if isinstance(mut_out.get("summary"), dict) else {}
    normal_block["engine"] = normal_s.stats()["engine"]
    over_windows = list(normal_s.over_windows) + list(mut_s.over_windows)
    series = list(normal_s.gqt_cpu_series) + list(mut_s.gqt_cpu_series)
    non_gqt = normal_s.stats().get("other_pss_reserve_mib")
    wf = _worker_and_formula_summary(normal_s.samples, mut_s.samples, non_gqt, limit_src)
    sblock = _sampler_block(normal_s, mut_s, wf)
    mem_total = 0.0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total = float(line.split()[1]) / 1024.0
    except OSError as exc:
        report.setdefault("mem_read_warnings", []).append(str(exc))
    report["loads"] = {
        "normal_ledger": normal_block,
        "mutation": {"rc": int(mut_out.get("raw_rc", 0)), "batch_samples": mut_batches,
                     "summary_keys": sorted(mut_sum)[:12], "engine": mut_s.stats()["engine"],
                     "python_workers": mut_s.stats()["python_workers"],
                     "read_failures": mut_s.stats()["read_failures"]},
    }
    report["gqt_cpu_peak_cores"] = round(max(series), 3) if series else 0.0
    report["cpu_over_limit_windows"] = over_windows[:40]
    report["mem"] = {"mem_total_mib": round(mem_total, 1),
                     "mem_available_min_mib": sblock["mem_available_min_mib"]}
    report["sampler_stats"] = sblock
    report["formula_inputs"] = wf["formula_inputs"]
    report["formula_inputs_error"] = wf["formula_err"]
    report["normal_execution_evidence"] = ex_checks
    report["checks"] = _checks_block(normal_block, ex_checks, mut_batches, wf, over_windows, wf["formula_ok"])
    report["failures"] = sorted(k for k, v in report["checks"].items() if not v)
    report["ok"] = not report["failures"]
    if wf["formula_ok"]:
        prov = dict(wf["formula_inputs"].get("provenance") or {})
        calib_path, ts = _write_calibration(wf["formula_inputs"], prov, report["_report_path"], calib_arg)
        report["calibration_path"] = calib_path
        report["calibration_measured_at"] = ts
    report["_flat_segment_samples"] = {
        "normal": len(normal_s.samples), "mutation": len(mut_s.samples),
        "engine_sample_counts_by_segment": {
            "normal": normal_block["engine"]["cpu_samples_active_windows"],
            "mutation": report["loads"]["mutation"]["engine"]["cpu_samples_active_windows"],
        },
    }
    Path(report["_report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--calibration", default="")
    ap.add_argument("--rebuild", action="store_true",
                    help="rebuild the small fixture even if project_root exists")
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "walls_s": {}}
    report["_report_path"] = str(Path(args.report).resolve())
    root = Path(args.project_root).resolve()
    _, guard_err = _guard(root, report)
    if guard_err:
        return _fail(report, "guard", guard_err, rc=2)
    root_mode = "existing-copy"
    if not root.exists() or args.rebuild:
        fix_err = _build_small_fixture(root, report)
        if fix_err:
            return _fail(report, "fixture", fix_err, rc=2)
        root_mode = "small-fixture(auto-built)"
        notices = bsg.fixture_notice_lines(True)
        report["fixture_notices"] = notices
        for ln in notices:
            print(ln, file=sys.stderr)
    report["project_root"] = str(root)
    report["root_mode"] = root_mode
    report["engine_face"] = _engine_face()
    limit_c, limit_src = _effective_limit_cores()
    report["limit_cores"] = {"value": limit_c, "source": limit_src}
    out, normal_s, before_for_diff, n_err = _run_normal_load(root, limit_c, report)
    if out is None:
        return _fail(report, "normal_load", n_err or "normal refresh_ledger failed")
    mut_out, m_err, mut_s = _run_mutation(root, limit_c, report)
    if mut_out is None:
        report["loads"] = {"normal_ledger": _normal_output_block(out, before_for_diff, root)[0],
                           "normal_partial_engine": normal_s.stats()["engine"]}
        return _fail(report, "mutation_load", m_err or "mutation load failed")
    return _finalize_and_emit(report, out, normal_s, mut_s, mut_out,
                              before_for_diff, limit_src, args.calibration)


if __name__ == "__main__":
    sys.exit(main())
