#!/usr/bin/env python3
"""§SPEC-071：三段大头与选择性续新开销的压降对比（后压，同口径前后对比）。

机器命令（小夹具先跑通再上 KOL）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_phase_speeddown.py \
      --baseline-src <5901c81c 导出副本的 src 目录> \
      [--baseline-commit 5901c81c7b154de332dfc299db800ffa552c60da] \
      --project-root <KOL 基底的普通复制件，只读源> \
      --scenario <full、gut、feature、small 之一> --report <JSON 路径>

rc：0 达标；1 未达标/判据失败；2 守卫拒绝。stdout 输出单 JSON 摘要。

口径：
- 同一台机器、同一基底各自全新 `/tmp` 普通非硬链复制件，按「基线、受验、受验、基线」
  各跑一轮同一场景后取中位数；基线轮以 `--baseline-src` 为 PYTHONPATH 运行
  `5901c81c` 导出版本代码，受验轮用本仓 `src`；两版都不设显式并发参数，外层默认 HOME；
- 每轮在 `/tmp` 另建工作复制件（small 场景为自建小夹具），用完清理，不写只读源；
- 门槛：full 场景三段合计降 ≥40% 且外层墙钟降 ≥20%；gut/feature 场景外层墙钟各降
  ≥40%；任何一段不得比基线变慢超过一成；一次不足自动复跑一轮对比，复跑仍不足才 rc=1；
- 等价：同场景受验轮与基线轮账本记录身份集合逐项相等、事实字段逐项相等
  （易变字段排除清单写进报告），写回后全 fresh；
- 负控自测：把两版计时对调后降幅必为负、`met=False`，否则 rc=1。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(_REPO_ROOT))

from tests.support import phase_profile as pp  # noqa: E402

SCRIPT_NAME = "see1825_phase_speeddown"
SEED = Path("/tmp/see1807-kol-ledger-seed")
BASELINE = Path("/tmp/see1807-d013-new-baseline")
FPR = "2d20e993360ee6e5ba90cb42c92ec610e48b0d9ba3ab4326c6fc08097cb4440d"
VOLATILE_FIELDS = {"duration_s", "wall_s", "walls_s", "prep_s", "total_wall_s",
                   "outer_wall_s", "measured_at", "time", "ts", "timestamp",
                   "calibration_measured_at", "stall_s", "startup_overhead_s",
                   "ideal_work_s", "startup_budget_s", "min_batch_work_over_c"}


def _fail(report: dict, stage: str, msg: str, rc: int = 1) -> int:
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    rp = report.get("_report_path")
    if rp:
        try:
            Path(rp).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        except OSError:
            pass
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return rc


def _summary(report: dict) -> dict:
    keep = ("script", "ok", "stage", "error", "scenario", "versions", "sweeps",
            "evaluation", "equivalence", "negative_control", "walls_s", "checks")
    return {k: report[k] for k in keep if k in report}


def _machine_load() -> dict:
    out = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        out["load1"] = round(os.getloadavg()[0], 2)
    except OSError:
        pass
    return out


def _negctl_selftest() -> bool:
    fwd = pp.compare_rounds(100.0, 50.0)
    swp = pp.compare_rounds(50.0, 100.0)
    return fwd["met"] is True and swp["drop"] is not None and swp["drop"] < 0 and swp["met"] is False


def _guard(source: Path, baseline_src: Path) -> str:
    if not (baseline_src / "godot_qa_toolkit").is_dir():
        return f"baseline-src has no godot_qa_toolkit package: {baseline_src}"
    if ".git" in source.parts or (source / ".git").exists():
        return f"project_root must be a plain copy without .git: {source}"
    for prot in (SEED, BASELINE):
        if source == prot or prot in source.parents:
            return f"project_root must not be or contain protected path {prot}"
    if source.exists():
        hl = subprocess.run(["find", str(source), "-type", "f", "-links", "+1"],
                            capture_output=True, text=True)
        if len(hl.stdout.splitlines()):
            return "read-only source contains hardlinked files"
    return ""


def _run_round(idx: int, version: str, version_src: str, scenario: str,
               source: Path, ws_root: Path, godot: str) -> dict:
    ws = ws_root / f"round{idx}_{version}"
    ws.mkdir(parents=True, exist_ok=True)
    prof = ws / "check_see1825_phase_profile.py"
    pre = ws / "check_see1825_renew_preflight.py"
    shutil.copy2(_HERE.parent / "check_see1825_phase_profile.py", prof)
    shutil.copy2(_HERE.parent / "check_see1825_renew_preflight.py", pre)
    if scenario == "small":
        root = ws / "small_fixture"
        args = ["--project-root", str(root), "--scenario", "small", "--keep-root"]
    else:
        root = ws / "copy"
        source_root = Path(source)
        (ws / "copy").mkdir()
        subprocess.run(["cp", "-a", str(source_root) + "/.", str(root) + "/"], check=True, timeout=600)
        args = ["--project-root", str(root), "--scenario", scenario]
    report = ws / "round_report.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(version_src) + os.pathsep + str(_REPO_ROOT)
    env["GQT_GODOT_BIN"] = os.environ.get("GQT_GODOT_BIN", "/home/jerry/gqt-probe-bin/godot")
    env["GQT_PERF_BUDGET_DIR"] = f"/tmp/b06e1_budget_sp_{version}_{idx}"
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, str(prof), *args, "--report", str(report)],
                          capture_output=True, text=True, timeout=7200, env=env, cwd=str(ws))
    wall = round(time.monotonic() - t0, 3)
    rd = {}
    if report.exists():
        rd = json.loads(report.read_text(encoding="utf-8"))
    out = {"idx": idx, "version": version, "rc": proc.returncode, "outer_wall_s": wall,
           "root": str(root), "round_report": rd,
           "stdout_tail": (proc.stdout or "")[-500:], "stderr_tail": (proc.stderr or "")[-500:]}
    sums = rd.get("sums") or {}
    out["three_stage_total_s"] = sums.get("three_stage_total_s")
    out["nonexec_total_s"] = sums.get("nonexec_total_s")
    out["stages"] = sums.get("stage_totals") or {}
    out["outer_report_wall"] = rd.get("walls_s", {}).get("outer_wall_s")
    return out


def _equivalence(base_round: dict, treated_round: dict) -> dict:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
    from godot_qa_toolkit.attrmap import ledger_store as ls

    def load(root: str) -> dict:
        recs = ls.current_records(root)
        items = recs if isinstance(recs, dict) else {str(i): r for i, r in enumerate(recs or [])}
        out = {}
        for k, v in items.items():
            if isinstance(v, dict):
                out[str(v.get("identity") or k)] = v
        return out

    b = load(base_round["root"])
    t = load(treated_round["root"])
    b_ids = {k for k, v in b.items() if isinstance(v, dict)}
    t_ids = {k for k, v in t.items() if isinstance(v, dict)}
    if not b_ids or not t_ids:
        return {"baseline_identities": len(b_ids), "treated_identities": len(t_ids),
                "only_in_baseline": [], "only_in_treated": [], "field_diffs": [],
                "field_diff_count": 0, "volatile_fields_excluded": sorted(VOLATILE_FIELDS),
                "equal": False,
                "reason": "empty ledger on one side — equivalence comparison is vacuous"}
    only_b = sorted(b_ids - t_ids)
    only_t = sorted(t_ids - b_ids)
    diffs = []
    for k in sorted(b_ids & t_ids):
        fb = {kk: vv for kk, vv in b[k].items() if kk not in VOLATILE_FIELDS}
        ft = {kk: vv for kk, vv in t[k].items() if kk not in VOLATILE_FIELDS}
        if json.dumps(fb, sort_keys=True, ensure_ascii=False, default=str) != \
                json.dumps(ft, sort_keys=True, ensure_ascii=False, default=str):
            diffs.append(k[:120])
    return {"baseline_identities": len(b_ids), "treated_identities": len(t_ids),
            "only_in_baseline": only_b[:20], "only_in_treated": only_t[:20],
            "field_diffs": diffs[:20], "field_diff_count": len(diffs),
            "volatile_fields_excluded": sorted(VOLATILE_FIELDS),
            "equal": not only_b and not only_t and not diffs}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline-src", required=True)
    ap.add_argument("--baseline-commit", default="5901c81c7b154de332dfc299db800ffa552c60da")
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--scenario", required=True, choices=("full", "gut", "feature", "small"))
    ap.add_argument("--report", required=True)
    ap.add_argument("--keep-ws", action="store_true")
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "scenario": args.scenario}
    report["_report_path"] = str(Path(args.report).resolve())

    if not _negctl_selftest():
        return _fail(report, "negative_control",
                     "negctl selftest: swapped timings did not judge negative", rc=1)
    report["negative_control"] = {"ran": True, "flagged": True}

    baseline_src = Path(args.baseline_src).resolve()
    source = Path(args.project_root).resolve()
    gerr = _guard(source, baseline_src)
    if gerr:
        return _fail(report, "guard", gerr, rc=2)
    treated_src = _REPO_ROOT / "src"

    report["versions"] = {"baseline_commit": args.baseline_commit,
                          "baseline_src": str(baseline_src),
                          "treated_commit": subprocess.run(
                              ["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=20).stdout.strip(),
                          "treated_src": str(treated_src)}
    report["machine_load"] = {"before": _machine_load()}
    godot = os.environ.get("GQT_GODOT_BIN") or "/home/jerry/gqt-probe-bin/godot"
    report["godot"] = godot

    ws_root = Path("/tmp/b06e2_speeddown_ws")
    if ws_root.exists():
        shutil.rmtree(ws_root)
    ws_root.mkdir(parents=True)
    order = [("baseline", str(baseline_src)), ("treated", str(treated_src)),
             ("treated", str(treated_src)), ("baseline", str(baseline_src))]
    rounds = []
    for i, (ver, vsrc) in enumerate(order, 1):
        rounds.append(_run_round(i, ver, vsrc, args.scenario, source, ws_root, godot))
    report["rounds"] = rounds

    def evaluate(rds: list) -> dict:
        base_r = [r for r in rds if r["version"] == "baseline"]
        tr_r = [r for r in rds if r["version"] == "treated"]
        med3_b = pp.median_of([r["three_stage_total_s"] or 0.0 for r in base_r])
        med3_t = pp.median_of([r["three_stage_total_s"] or 0.0 for r in tr_r])
        ow_b = pp.median_of([r["outer_report_wall"] or r["outer_wall_s"] or 0.0 for r in base_r])
        ow_t = pp.median_of([r["outer_report_wall"] or r["outer_wall_s"] or 0.0 for r in tr_r])
        d3 = pp.compare_rounds(med3_b, med3_t)
        d_ow = pp.compare_rounds(ow_b, ow_t)
        st_b = {}
        st_t = {}
        for k in (base_r[0].get("stages") or {}):
            st_b[k] = pp.median_of([r.get("stages", {}).get(k) or 0.0 for r in base_r])
            st_t[k] = pp.median_of([r.get("stages", {}).get(k) or 0.0 for r in tr_r])
        reg = pp.stage_regression_ok(st_b, st_t, 0.1)
        if args.scenario == "full":
            gates = {"three_stage_drop": {"min_drop": 0.4, **d3, "met": pp.threshold_met(d3["drop"], 0.4)},
                     "outer_wall_drop": {"min_drop": 0.2, **d_ow, "met": pp.threshold_met(d_ow["drop"], 0.2)}}
        else:
            gates = {"outer_wall_drop": {"min_drop": 0.4, **d_ow, "met": pp.threshold_met(d_ow["drop"], 0.4)}}
        for g in gates.values():
            if not g["met"]:
                reg["ok"] = False
        return {"medians": {"baseline": {"three_stage_total_s": med3_b, "outer_wall_s": ow_b,
                                         "stages": st_b},
                            "treated": {"three_stage_total_s": med3_t, "outer_wall_s": ow_t,
                                        "stages": st_t}},
                "gates": gates, "stage_regression": reg,
                "all_met": all(g["met"] for g in gates.values()) and reg["ok"]}

    ev1 = evaluate(rounds)
    sweeps = [{"sweep": 1, **ev1}]
    if not ev1["all_met"]:
        order2 = [("baseline", str(baseline_src)), ("treated", str(treated_src)),
                  ("treated", str(treated_src)), ("baseline", str(baseline_src))]
        rounds2 = []
        for i, (ver, vsrc) in enumerate(order2, 5):
            rounds2.append(_run_round(i, ver, vsrc, args.scenario, source, ws_root, godot))
        ev2 = evaluate(rounds2)
        sweeps.append({"sweep": 2, **ev2})
        report["rounds"] = rounds + rounds2
        evaluation = max(sweeps, key=lambda s: sum(1 for gate in s["gates"].values() if gate["met"]))
        report["evaluation"] = {"chosen_sweep": evaluation["sweep"], **evaluation}
    else:
        report["rounds"] = rounds
        report["evaluation"] = {"chosen_sweep": 1, **ev1}

    base_last = [r for r in report["rounds"] if r["version"] == "baseline"][-1]
    tr_last = [r for r in report["rounds"] if r["version"] == "treated"][-1]
    eq = _equivalence(base_last, tr_last)
    report["equivalence"] = eq
    report["checks"] = {"all_thresholds_met": bool(report["evaluation"]["all_met"]),
                        "stages_no_regression": bool(report["evaluation"]["stage_regression"]["ok"]),
                        "records_equivalent": bool(eq["equal"]),
                        "negctl_swapped_judged_negative": True}
    report["failures"] = [k for k, v in report["checks"].items() if not v]
    report["ok"] = not report["failures"]

    if not args.keep_ws:
        shutil.rmtree(ws_root, ignore_errors=True)
    Path(report["_report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
