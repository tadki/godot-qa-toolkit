#!/usr/bin/env python3
"""§SPEC-071：三段大头与选择性续新开销的压降对比（后压，同口径前后对比）。

机器命令（小夹具先跑通再上 KOL）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_phase_speeddown.py \
      --baseline-src <基线导出副本的 src 目录> \
      [--baseline-commit 5901c81c7b154de332dfc299db800ffa552c60da] \
      --project-root <KOL 基底的普通复制件，只读源> \
      --scenario <full、gut、feature、small 之一> --report <JSON 路径> [--retry]

rc：0 达标且可信；1 未达标/判据失败/负载不对称不可信；2 守卫拒绝。
默认只跑一组四轮（基线、受验、受验、基线）；显式传 --retry 才在首轮未达标时复跑一组。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(_REPO_ROOT))

from tests.support import phase_profile as pp  # noqa: E402

SCRIPT_NAME = "see1825_phase_speeddown"
PROTECTED = (Path("/tmp/see1807-kol-ledger-seed"), Path("/tmp/see1807-d013-new-baseline"))


def _fail(report, stage, msg, rc=1):
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    rp = report.get("_report_path")
    if rp:
        Path(rp).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return rc


def _summary(r):
    keep = ("script", "ok", "stage", "error", "scenario", "versions", "sweeps",
            "evaluation", "equivalence", "negative_control", "checks", "failed_round")
    return {k: r[k] for k in keep if k in r}


def _load1():
    return round(os.getloadavg()[0], 3)


def _negctl_selftest():
    fwd = pp.compare_rounds(100.0, 50.0)
    swp = pp.compare_rounds(50.0, 100.0)
    return fwd["met"] is True and swp["drop"] is not None and swp["drop"] < 0 and swp["met"] is False


def _git_head():
    r = subprocess.run(["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
                       capture_output=True, text=True, timeout=20)
    return r.stdout.strip()


def _guard_source(source: Path, baseline_src: Path, scenario: str) -> str:
    if not (baseline_src / "godot_qa_toolkit").is_dir():
        return f"baseline-src has no godot_qa_toolkit package: {baseline_src}"
    if scenario == "small":
        reason = pp.guard_root_pure(str(source), True, True, False, True,
                                    [str(p) for p in PROTECTED], False)
        return reason
    reason = pp.guard_root_pure(str(source), source.exists(), source.is_dir(),
                                ".git" in source.parts or (source / ".git").exists(),
                                (source / "project.godot").is_file(),
                                [str(p) for p in PROTECTED], True)
    if reason:
        return reason
    hl = subprocess.run(["find", str(source), "-type", "f", "-links", "+1"], capture_output=True, text=True)
    if hl.stdout.strip():
        return "read-only source contains hardlinked files"
    return ""
def _reset_ledger_from_snapshot(fixture_root: Path, snapshot: Path) -> None:
    """把夹具根的账本恢复到快照态（版本隔离：每轮都从同一账本状态
    出发；夹具文件本身保持热树，避免冷扫描把 prep 顶出十秒量级）。"""
    ledger_dir = fixture_root / ".qa-cache" / "ledger-v1"
    shutil.rmtree(ledger_dir, ignore_errors=True)
    if snapshot.is_dir():
        shutil.copytree(snapshot, ledger_dir)


def _snapshot_round_ledger(fixture_root: Path, ws_root: Path, idx: int) -> "Path | None":
    """轮结束的账本态快照（等价比对用它当该轮 root——每轮独立账本，
    等价不再空转）。"""
    ledger_dir = fixture_root / ".qa-cache" / "ledger-v1"
    if not ledger_dir.is_dir():
        return None
    snap_root = ws_root / f"eq_round{idx}"
    shutil.rmtree(snap_root, ignore_errors=True)
    (snap_root / ".qa-cache").mkdir(parents=True)
    shutil.copytree(ledger_dir, snap_root / ".qa-cache" / "ledger-v1")
    return snap_root


def _run_round(idx, version, version_src, scenario, source, ws_root, godot, commit,
               small_fixture="", expect_commit="", fixture_root=None,
               ledger_snapshot=None):
    ws = ws_root / f"round{idx}_{version}"
    ws.mkdir(parents=True, exist_ok=True)
    prof = ws / "check_see1825_phase_profile.py"
    pre = ws / "check_see1825_renew_preflight.py"
    shutil.copy2(_HERE.parent / "check_see1825_phase_profile.py", prof)
    shutil.copy2(_HERE.parent / "check_see1825_renew_preflight.py", pre)
    budget_dir = ws / "budget"
    budget_dir.mkdir(exist_ok=True)
    if scenario == "small" and not small_fixture:
        root = ws / "small_fixture"
        args = ["--project-root", str(root), "--scenario", "small", "--small-root", str(root)]
    elif small_fixture and fixture_root is not None:
        # §SPEC-075①②（停点 B 二审）：夹具只建一次（预热轮 idx=0，
        # --fixture 档位 + --small-root 共享根，绝不删除）；各轮共享同
        # 一热夹具根，轮前把账本恢复到预热后的快照态（版本隔离），以
        # existing-copy 方式跑场景——prep 走热树，等价比对用每轮结束
        # 时的独立账本快照（_snapshot_round_ledger），不再空转。
        root = fixture_root
        if idx == 0:
            args = ["--project-root", str(root), "--fixture", small_fixture,
                    "--scenario", scenario, "--small-root", str(root)]
        else:
            if ledger_snapshot is not None:
                _reset_ledger_from_snapshot(fixture_root, ledger_snapshot)
            args = ["--project-root", str(root), "--scenario", scenario]
            if version == "baseline":
                # §SPEC-075④：基线轮跳过覆盖与残差校验（报告标明），其余照常
                args.append("--skip-coverage")
    elif small_fixture:
        root = ws / "fixture"
        args = ["--project-root", str(root), "--fixture", small_fixture,
                "--scenario", scenario, "--small-root", str(root)]
    else:
        root = ws / "copy"
        subprocess.run(["cp", "-a", str(source) + "/.", str(root) + "/"], check=True, timeout=900)
        args = ["--project-root", str(root), "--scenario", scenario]
    report_p = ws / "round_report.json"
    args = args + ["--commit", commit]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(version_src) + os.pathsep + str(_REPO_ROOT)
    env["GQT_GODOT_BIN"] = godot
    env["GQT_PERF_BUDGET_DIR"] = str(budget_dir)
    l_start = _load1()
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, str(prof), *args, "--report", str(report_p)],
                          capture_output=True, text=True, timeout=7200, env=env, cwd=str(ws))
    wall = round(time.monotonic() - t0, 3)
    l_end = _load1()
    rd = json.loads(report_p.read_text(encoding="utf-8")) if report_p.is_file() else {}
    sums = rd.get("sums") or {}
    r = {"idx": idx, "version": version, "commit": commit, "rc": proc.returncode,
         "args": args,
         "process_wall_s": wall, "outer_wall_s": (rd.get("walls_s") or {}).get("outer_wall_s"),
         "three_stage_total_s": sums.get("three_stage_total_s"),
         "root": rd.get("project_root") or str(root),
         "load_start": l_start, "load_end": l_end,
         "load_mean": round((l_start + l_end) / 2.0, 3),
         "round_report": {"sums": sums, "loads": rd.get("loads") or {}, "commit": rd.get("commit"),
                          "coverage_gate": rd.get("coverage_gate")},
         "stdout_tail": (proc.stdout or "")[-400:], "stderr_tail": (proc.stderr or "")[-400:]}
    if fixture_root is not None and proc.returncode == 0:
        snap = _snapshot_round_ledger(fixture_root, ws_root, idx)
        if snap is not None:
            r["eq_root"] = str(snap)
            r["root"] = str(snap)
    r["gates_errors"] = pp.validate_round(r, expect_commit=expect_commit)
    return r
def _clean_rounds(rounds):
    out = []
    for r in rounds:
        d = {k: v for k, v in r.items() if k != "round_report"}
        out.append(d)
    return out


def _equivalence(base_round, treated_round):
    from godot_qa_toolkit.attrmap import ledger_store as ls

    def load(root):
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
    base_res = {"baseline_identities": len(b_ids), "treated_identities": len(t_ids),
                "volatile_fields_excluded": sorted(pp.VOLATILE_FIELDS)}
    if not b_ids or not t_ids:
        base_res.update({"only_in_baseline": [], "only_in_treated": [], "field_diffs": [],
                         "field_diff_count": 0, "equal": False,
                         "reason": "empty ledger on one side — equivalence vacuous"})
        return base_res
    only_b = sorted(b_ids - t_ids)
    only_t = sorted(t_ids - b_ids)
    diffs = []
    for k in sorted(b_ids & t_ids):
        fb = {kk: vv for kk, vv in b[k].items() if kk not in pp.VOLATILE_FIELDS}
        ft = {kk: vv for kk, vv in t[k].items() if kk not in pp.VOLATILE_FIELDS}
        if json.dumps(fb, sort_keys=True, ensure_ascii=False, default=str) != json.dumps(ft, sort_keys=True, ensure_ascii=False, default=str):
            diffs.append(k[:100])
    base_res.update({"only_in_baseline": only_b[:20], "only_in_treated": only_t[:20],
                     "field_diffs": diffs[:20], "field_diff_count": len(diffs),
                     "equal": not only_b and not only_t and not diffs})
    return base_res


def _evaluate(rds, scenario, same_code=False):
    b_r = [r for r in rds if r["version"] == "baseline"]
    t_r = [r for r in rds if r["version"] == "treated"]
    sym = pp.load_symmetry([r["load_mean"] for r in b_r], [r["load_mean"] for r in t_r], 0.30)
    mb3 = pp.median_of([r["three_stage_total_s"] for r in b_r])
    mt3 = pp.median_of([r["three_stage_total_s"] for r in t_r])
    mow_b = pp.median_of([r["outer_wall_s"] for r in b_r])
    mow_t = pp.median_of([r["outer_wall_s"] for r in t_r])
    st_b, st_t = {}, {}
    for r in b_r:
        for k, v in (r["round_report"].get("sums", {}).get("stage_totals") or {}).items():
            st_b.setdefault(k, []).append(v)
    for r in t_r:
        for k, v in (r["round_report"].get("sums", {}).get("stage_totals") or {}).items():
            st_t.setdefault(k, []).append(v)
    st_bm = {k: pp.median_of(v) for k, v in st_b.items()}
    st_tm = {k: pp.median_of(v) for k, v in st_t.items()}
    reg = pp.stage_regression_ok(st_bm, st_tm, 0.1)
    d3 = pp.compare_rounds(mb3, mt3)
    dow = pp.compare_rounds(mow_b, mow_t)
    outl = pp.outlier_reason([r["outer_wall_s"] for r in b_r], [r["outer_wall_s"] for r in t_r])
    if same_code:
        # §SPEC-075③ 真同码：两侧同一份代码，降幅是纯噪声——按 ±10%
        # 噪声带判；场景降幅门槛与逐段回归门不适用（同码抖动必然穿透
        # 它们），负载对称与离群门照常。
        gates = {"noise_band_10pct": {"max_abs_drop": 0.1, **dow,
                                      "met": pp.same_code_band_met(dow["drop"], 0.1)}}
        all_met = sym["symmetric"] and not outl and all(g["met"] for g in gates.values())
    elif scenario == "full":
        gates = {"three_stage_drop": {"min_drop": 0.4, **d3, "met": pp.threshold_met(d3["drop"], 0.4)},
                 "outer_wall_drop": {"min_drop": 0.2, **dow, "met": pp.threshold_met(dow["drop"], 0.2)}}
        all_met = sym["symmetric"] and reg["ok"] and not outl and all(g["met"] for g in gates.values())
    else:
        # Owner 裁决（裁决卡 01a2ce48）：gut 门槛四成、feature 门槛两成
        # （任一段不变慢超一成、记录等价、复跑规则不变）。
        min_drop = 0.4 if scenario == "gut" else 0.2
        gates = {"outer_wall_drop": {"min_drop": min_drop, **dow, "met": pp.threshold_met(dow["drop"], min_drop)}}
        all_met = sym["symmetric"] and reg["ok"] and not outl and all(g["met"] for g in gates.values())
    return {"load_symmetry": sym, "trustworthy": sym["symmetric"], "label": ("负载对称" if sym["symmetric"] else "负载不对称、结果不可信"),
            "outlier": outl,
            "medians": {"baseline": {"three_stage_total_s": mb3, "outer_wall_s": mow_b, "stages": st_bm},
                        "treated": {"three_stage_total_s": mt3, "outer_wall_s": mow_t, "stages": st_tm}},
            "gates": gates, "stage_regression": reg, "all_met": all_met}
def _run_sweep(start_idx, scenario, source, ws_root, godot, bsrc, tsrc, bcommit, tcommit,
               small_fixture="", fixture_root=None, ledger_snapshot=None):
    order = [("baseline", bsrc, bcommit), ("treated", tsrc, tcommit),
             ("treated", tsrc, tcommit), ("baseline", bsrc, bcommit)]
    rds = []
    for k, (ver, vsrc, cm) in enumerate(order):
        idx = start_idx + k
        r = _run_round(idx, ver, vsrc, scenario, source, ws_root, godot, cm,
                       small_fixture=small_fixture, expect_commit=cm,
                       fixture_root=fixture_root, ledger_snapshot=ledger_snapshot)
        rds.append(r)
        if r["gates_errors"]:
            return rds, {"idx": idx, "version": ver, "reasons": r["gates_errors"]}
    return rds, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline-src", required=False, default="")
    ap.add_argument("--baseline-commit", default="5901c81c7b154de332dfc299db800ffa552c60da")
    ap.add_argument("--project-root", required=False, default="")
    ap.add_argument("--scenario", required=True, choices=("full", "gut", "feature", "small"))
    ap.add_argument("--report", required=True)
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--keep-ws", action="store_true")
    ap.add_argument("--small-fixture", action="store_true",
                    help="full/gut/feature 在自建小夹具上跑前后对比（停点 B 前置 3）；与 --fixture 互斥的旧别名")
    ap.add_argument("--fixture", default="", choices=("", "small", "mid"),
                    help="§SPEC-075：full/gut/feature 在确定性夹具档上跑前后对比")
    ap.add_argument("--same-code", action="store_true",
                    help="§SPEC-075③ 真同码：基线侧=受验 HEAD 的导出副本（噪声带验证）")
    args = ap.parse_args()
    report = {"script": SCRIPT_NAME, "ok": False, "scenario": args.scenario}
    report["_report_path"] = str(Path(args.report).resolve())
    if not _negctl_selftest():
        return _fail(report, "negative_control", "negctl selftest failed", 1)
    report["negative_control"] = {"ran": True, "flagged": True}
    if args.fixture and args.small_fixture:
        return _fail(report, "guard", "--fixture 与 --small-fixture 互斥", 2)
    fixture_scale = args.fixture or ("small" if args.small_fixture else "")
    tcommit = _git_head()
    if args.same_code:
        bcommit = tcommit
    else:
        bcommit = args.baseline_commit
    sc = pp.same_code_guard(bcommit if args.same_code else args.baseline_commit, tcommit) \
        if args.same_code else ""
    if sc:
        return _fail(report, "guard", sc, 2)
    dirty = subprocess.run(["git", "-C", str(_REPO_ROOT), "status", "--porcelain"],
                           capture_output=True, text=True)
    dg = pp.dirty_tree_guard(len(dirty.stdout.splitlines()))
    if dg:
        return _fail(report, "guard", dg, 2)
    if args.same_code:
        ws_root0 = Path(tempfile.mkdtemp(prefix="b06e2_samecode_src_"))
        tar_p = ws_root0 / "head.tar"
        subprocess.run(["git", "-C", str(_REPO_ROOT), "archive", "--format=tar",
                        "-o", str(tar_p), tcommit], check=True, timeout=300)
        (ws_root0 / "src_out").mkdir()
        with tarfile.open(str(tar_p)) as tf:
            tf.extractall(str(ws_root0 / "src_out"))
        bsrc = ws_root0 / "src_out" / "src"
        report["same_code_export"] = str(ws_root0 / "src_out")
    else:
        if not args.baseline_src:
            return _fail(report, "guard", "--baseline-src is required without --same-code", 2)
        bsrc = Path(args.baseline_src).resolve()
    source = Path(args.project_root).resolve()
    gerr = _guard_source(source, bsrc, "small" if fixture_scale else args.scenario)
    if gerr:
        return _fail(report, "guard", gerr, 2)
    tsrc = str(_REPO_ROOT / "src")
    tcommit = _git_head()
    report["versions"] = {"baseline_commit": bcommit, "treated_commit": tcommit,
                          "baseline_src": str(bsrc), "treated_src": tsrc,
                          "same_code": bool(args.same_code),
                          "fixture_scale": fixture_scale or "kol-copy"}
    report["load_at_start"] = _load1()
    ws_root = Path(tempfile.mkdtemp(prefix="b06e2_speeddown_ws_"))
    report["workspace"] = str(ws_root)
    godot = os.environ.get("GQT_GODOT_BIN") or ""
    if not godot:
        return _fail(report, "guard", "GQT_GODOT_BIN not set — engine path must come from env (no machine-local default)", 2)
    try:
        fx_root = (ws_root / "fixture") if fixture_scale else None
        warm = _run_round(0, "treated", tsrc, args.scenario, source, ws_root, godot, tcommit,
                          small_fixture=fixture_scale, expect_commit=tcommit,
                          fixture_root=fx_root)
        report["warmup"] = {k: v for k, v in warm.items() if k != "round_report"}
        report["warmup"]["excluded"] = True
        if warm["gates_errors"]:
            report["failed_round"] = {"idx": 0, "version": "warmup", "reasons": warm["gates_errors"]}
            report["rounds"] = [report["warmup"]]
            report["checks"] = {"warmup_gate": False}
            return _fail(report, "warmup", "warmup round failed rc/fields gate", 1)
        ledger_snapshot = None
        if fixture_scale and fx_root is not None:
            ledger_snapshot = ws_root / "ledger_snapshot"
            ledger_dir = fx_root / ".qa-cache" / "ledger-v1"
            if ledger_dir.is_dir():
                shutil.rmtree(ledger_snapshot, ignore_errors=True)
                shutil.copytree(ledger_dir, ledger_snapshot)
        rds, ferr = _run_sweep(1, args.scenario, source, ws_root, godot, str(bsrc), str(tsrc),
                               bcommit, tcommit, small_fixture=fixture_scale,
                               fixture_root=fx_root, ledger_snapshot=ledger_snapshot)
        if ferr:
            report["failed_round"] = ferr
            report["rounds"] = _clean_rounds(rds)
            report["checks"] = {"round_rc_gate": False}
            return _fail(report, "round_rc_gate", "round failed rc/fields gate — stopped immediately", 1)
        ev1 = _evaluate(rds, args.scenario, same_code=bool(args.same_code))
        sweeps = [{"sweep": 1, **ev1}]
        all_rds = list(rds)
        if pp.outlier_retry_allowed(args.retry, len(sweeps), bool(ev1.get("outlier"))) \
                and not ev1["all_met"]:
            rds2, ferr2 = _run_sweep(5, args.scenario, source, ws_root, godot, str(bsrc), str(tsrc),
                                     bcommit, tcommit, small_fixture=fixture_scale,
                                     fixture_root=fx_root, ledger_snapshot=ledger_snapshot)
            if ferr2:
                report["failed_round"] = ferr2
                report["rounds"] = _clean_rounds(all_rds + rds2)
                report["checks"] = {"round_rc_gate": False}
                return _fail(report, "round_rc_gate", "retry round failed rc gate", 1)
            ev2 = _evaluate(rds2, args.scenario, same_code=bool(args.same_code))
            sweeps.append({"sweep": 2, **ev2})
            all_rds += rds2
        chosen = sweeps[1] if (len(sweeps) > 1 and sweeps[1]["all_met"]) else sweeps[0]
        report["sweeps"] = sweeps
        report["chosen_sweep"] = chosen["sweep"]
        report["evaluation"] = chosen
        b_last = [r for r in all_rds if r["version"] == "baseline"][-1]
        t_last = [r for r in all_rds if r["version"] == "treated"][-1]
        eq = _equivalence(b_last, t_last)
        report["equivalence"] = eq
        report["rounds"] = _clean_rounds(all_rds)
        report["checks"] = {"round_rc_gate": True, "load_symmetric": chosen["load_symmetry"]["symmetric"],
                            "no_outlier": not chosen.get("outlier"),
                            "records_equivalent": eq["equal"]}
        if args.same_code:
            # §SPEC-075③：同码组判据 = ±10% 噪声带 + 负载对称（等价照常）；
            # 场景降幅门槛与逐段回归门不适用。
            report["checks"]["noise_band_10pct"] = bool(
                chosen["gates"].get("noise_band_10pct", {}).get("met"))
        else:
            report["checks"]["no_stage_regression"] = bool(chosen["stage_regression"]["ok"])
            report["checks"]["all_thresholds_met"] = chosen["all_met"]
        report["failures"] = [k for k, v in report["checks"].items() if not v]
        report["ok"] = not report["failures"]
        Path(report["_report_path"]).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(json.dumps(_summary(report), ensure_ascii=False, default=str))
        return 0 if report["ok"] else 1
    finally:
        if not args.keep_ws:
            shutil.rmtree(ws_root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
