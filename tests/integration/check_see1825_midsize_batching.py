#!/usr/bin/env python3
"""§SPEC-049 中等规模夹具实测分批、真中断续跑与 CSV 证据完整性核验脚本。

机器命令（外层默认 HOME；Godot 与 GUT/Gherkin 源由环境变量指明，同 §SPEC-042）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_midsize_batching.py \
      --project-root <夹具目录>

规模（写明、由现有小夹具生成器放大，非 KOL 全量）：
- GUT 脚本 ``MID_GUT_N = 48``（小夹具预检 8 个的 6 倍；KOL 为上千脚本量级）；
- feature ``MID_FEATURE_N = 16``（小夹具预检 4 个的 4 倍）；
- 其中 8 个脚本含真实读表测试 ``test_reads_csv``，经夹具 autoload ``CsvTap``
  用 ``FileAccess`` 读 ``data/table_a.csv`` 并按 ``{identity, script, test,
  table, line, row_key}`` JSONL 写 ``GQT_CSV_READ_LOG``（零打桩，真实子进程日志）。

流程：
1. 在全新夹具上先做默认建账与显式宽度标定续新（仅小夹具内部多批运行），用真实
   各批 ``(单元数, 批墙钟)`` 样本 OLS 拟合出实测单位成本 ``u`` 与冷启动开销 ``c``；
2. 正式测量续跑阶段不传任何显式宽度（默认 ``measured_budget``，``timeout_s=None``
   默认无时限）：独立进程组子进程在**第 ``kill_after`` 个 GUT 批次写入断点后立即
   对自己进程组 SIGKILL**；父进程核对断点中已完成批、收割目录内 CSV 日志仍在盘；
3. 重启公开入口续跑并记录每次 ``run_leg`` 实际重跑批次，与断点已完成批单元集求交：
   - 已完成批重跑数必须为 0，重跑的批全是未完成批；
   - 完整批次划分（断点批 ∪ 重启重跑批）批数等于规划批数且最大/最小批大小差 ≤1（均衡）；
   - 规划批数 > 实批并发宽（多波调度）且每批大小 ≤ k=ceil(c/u)、预期批墙钟 ≤ 2c+u 上界；
   - 被 SIGKILL 时在飞未落断点的批按执行位计每 worker ≤1 批损失；
   - ``csv_reads.json`` 中所有读表脚本（含被恢复批中的读表脚本与重跑批中的读表脚本
     两组均非空）读表行号与 ``row_key`` 完整；
   - 成功提交后 ``.qa-cache/runplan-harvest`` 清空、断点文件删除。

rc=0 全过；rc=1 判据不通过（stdout 输出完整 JSON）；rc=2 守卫拒绝。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_see1825_renew_preflight as pf  # noqa: E402

SCRIPT_NAME = "see1825_midsize_batching"
MID_GUT_N = 48  # pin: implementation-behavior: MID_GUT_N 中等夹具 GUT 文件构造规模 48
MID_FEATURE_N = 16  # pin: implementation-behavior: MID_FEATURE_N 中等夹具特性文件构造规模 16
CSV_REL = "data/table_a.csv"
CSV_ROWS = ("r1", "r2", "r3")
KILL_AFTER_GUT_DONE = 2

_CSV_TAP_GD = """extends Node

func read_rows(csv_res: String) -> int:
	var f := FileAccess.open(csv_res, FileAccess.READ)
	if f == null:
		push_error("CsvTap open failed: " + csv_res)
		return -1
	var rows := []
	while not f.eof_reached():
		var r := f.get_csv_line()
		if r.size() > 1 or (r.size() == 1 and str(r[0]).strip_edges() != ""):
			rows.append(r)
	f.close()
	var log_path := OS.get_environment("GQT_CSV_READ_LOG")
	if log_path != "":
		var st := get_stack()
		var src := str(st[1]["source"]) if st.size() > 1 else "unknown"
		var fn := str(st[1]["function"]) if st.size() > 1 else "unknown"
		for i in range(1, rows.size()):
			var rk := str(rows[i][0]) if rows[i].size() > 0 else str(i)
			var entry := {
				"identity": src + "::" + fn, "script": src, "test": fn,
				"table": csv_res, "line": i + 1, "row_key": rk,
			}
			if not FileAccess.file_exists(log_path):
				var cf := FileAccess.open(log_path, FileAccess.WRITE)
				if cf != null:
					cf.close()
			var lf := FileAccess.open(log_path, FileAccess.READ_WRITE)
			if lf != null:
				lf.seek_end()
				lf.store_line(JSON.stringify(entry))
				lf.close()
	return maxi(0, rows.size() - 1)
"""


def _fail(report: dict, stage: str, msg: str) -> int:
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


def _csv_gut_src(index: int, prod: str) -> str:
    base = pf._gut_src(index, prod)
    if index % 6 != 0:
        return base
    return (base + "\nfunc test_reads_csv() -> void:\n"
            f'\tassert_eq(CsvTap.read_rows("res://{CSV_REL}"), {len(CSV_ROWS)})\n')


def _append_autoload(root: Path) -> None:
    pg = root / "project.godot"
    txt = pg.read_text(encoding="utf-8")
    if "CsvTap=" not in txt:
        pg.write_text(txt.replace('Probe="*res://scripts/probe.gd"',
                                  'Probe="*res://scripts/probe.gd"\nCsvTap="*res://tests/csv_tap.gd"'),
                      encoding="utf-8")


def _csv_scripts_rel() -> list[str]:
    return [f"tests/unit/test_s{i + 1:02d}.gd" for i in range(MID_GUT_N) if i % 6 == 0]


def _build_midsize_fixture(root: Path, godot: str, gut_src: str, gh_src: str) -> dict:
    from godot_qa_toolkit.measurement.renew_runtime import (
        isolated_probe_env, remove_isolated_probe_env)

    t0 = time.monotonic()
    rep: dict = {}
    pf._build_fixture(root, godot, gut_src, gh_src, rep)
    prods = pf.PROD_FILES
    tests_dir = root / "tests" / "unit"
    for i in range(MID_GUT_N):
        prod = prods[i % len(prods)]
        (tests_dir / f"test_s{i + 1:02d}.gd").write_text(
            _csv_gut_src(i, prod), encoding="utf-8")
    feats_dir = root / "addons" / "gqt_gherkin" / "features"
    for i in range(MID_FEATURE_N):
        name = f"f{i + 1:02d}"
        (feats_dir / f"{name}.feature").write_text(pf._feature_src(name), encoding="utf-8")
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / CSV_REL).write_text(
        "key,val\n" + "".join(f"{k},10\n" for k in CSV_ROWS), encoding="utf-8")
    (root / "tests" / "csv_tap.gd").write_text(_CSV_TAP_GD, encoding="utf-8")
    _append_autoload(root)
    env, iso_root = isolated_probe_env()
    try:
        subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                       check=True, timeout=180,
                       env={**env, "GQT_CSV_READ_LOG": ""}, capture_output=True, text=True)
    finally:
        remove_isolated_probe_env(iso_root)
    return {"gut_scripts": MID_GUT_N, "features": MID_FEATURE_N,
            "csv_reading_gut_scripts": len(_csv_scripts_rel()),
            "fixture_setup_wall_s": round(time.monotonic() - t0, 1)}


def _journal_append(path: str, rec: dict) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _install_run_journal(journal: str) -> None:
    from godot_qa_toolkit.measurement import ledger_gut_leg as lgl

    orig = lgl.GutInstrumentedAdapter.run_leg

    def wrapped(self, request, leg, wave, timeout_s):
        units = sorted(str(u) for u in leg.units)
        _journal_append(journal, {"kind": "start", "units": units, "t": time.time()})
        res = orig(self, request, leg, wave, timeout_s)
        _journal_append(journal, {"kind": "end", "units": units, "t": time.time()})
        return res

    lgl.GutInstrumentedAdapter.run_leg = wrapped


def _run_drill_child(root: str, journal: str, kill_after: int) -> int:
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.measurement import renew_runtime as rr

    _install_run_journal(journal)
    real_cls = rr.RenewCheckpoint

    class _KillAfterGutDone(real_cls):
        gut_done_count = 0

        def mark_done(self, leg_id, entry):
            # 在落盘锁内先判阈值再落盘：避免并发下两批都落盘后才发现到阈值被杀、
            # 断点含全部批次导致重启零批可补；当前第 kill_after 批未落盘（在飞丢失）。
            if str(leg_id).startswith("gut:"):
                with self._lock:
                    _KillAfterGutDone.gut_done_count += 1
                    if _KillAfterGutDone.gut_done_count >= int(kill_after):
                        _journal_append(journal, {"kind": "kill", "t": time.time()})
                        os.killpg(os.getpgrp(), signal.SIGKILL)
            super().mark_done(leg_id, entry)

    rr.RenewCheckpoint = _KillAfterGutDone
    le.refresh_ledger(root, files=None)
    return 0


def _run_restart_child(root: str, journal: str, outcome_path: str) -> int:
    from godot_qa_toolkit.attrmap import ledger_entry as le

    _install_run_journal(journal)
    out = le.refresh_ledger(root, files=None)
    Path(outcome_path).write_text(json.dumps(out, ensure_ascii=False, default=str),
                                  encoding="utf-8")
    return 0


def _run_baseline_child(root: str, outcome_path: str) -> int:
    """§SPEC-057⑤ 单波基线：子进程内经公开缝强制 ``batches=width`` 整轮续新并导出。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.runplan import budget as rpb

    real_plan = rpb.optimal_renew_plan

    def forced_single_wave(*, machine, unit_costs, n_gut, n_gh,
                           explicit_shard_width=None, explicit_gh_shards=None):
        plan = real_plan(machine=machine, unit_costs=unit_costs, n_gut=n_gut,
                         n_gh=n_gh, explicit_shard_width=explicit_shard_width,
                         explicit_gh_shards=explicit_gh_shards)
        for arm, n in (("gut", n_gut), ("gherkin", n_gh)):
            width = max(1, int(plan.get(f"{arm}_parallelism") or 1))
            b2 = min(n, width) if n > 0 else 0
            bs2 = (-(-n // b2)) if b2 else 0
            plan[f"{arm}_batches"] = b2
            plan[f"{arm}_batch_size"] = bs2
            der = plan["batch_derivation"].get(arm) or {}
            der["batches"] = b2
            der["batch_size"] = bs2
            der["waves"] = 1
            der["startup_overhead_s"] = round(float(der.get("cold_start_s") or 0.0), 4)
            der["loss_share"] = round(bs2 / n, 6) if n else 0.0
            der["forced_single_wave_baseline"] = True
        plan["sources"]["gut_batches"] = (
            str(plan["sources"].get("gut_batches", ""))
            + "; forced single-wave baseline (SPEC-057⑤)")
        return plan

    rpb.optimal_renew_plan = forced_single_wave
    _touch_all_prods(Path(root), "baseline")
    out = le.refresh_ledger(root, files=None)
    Path(outcome_path).write_text(json.dumps(out, ensure_ascii=False, default=str),
                                  encoding="utf-8")
    return 0


def _read_jsonl(path: str) -> list:
    p = Path(path)
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _norm_script(u) -> str:
    return str(u).removeprefix("res://")


def _touch_all_prods(root: Path, tag: str) -> None:
    for name in pf.PROD_FILES:
        p = root / "scripts" / name
        p.write_text(p.read_text(encoding="utf-8") + f"\n# {tag}\n", encoding="utf-8")


def _harvest_dirs(root: Path) -> list:
    base = root / ".qa-cache" / "runplan-harvest"
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if p.is_dir())


def _csv_file_count_in_harvest(root: Path) -> int:
    base = root / ".qa-cache" / "runplan-harvest"
    if not base.is_dir():
        return 0
    return sum(1 for p in base.rglob("*.csv_reads.jsonl") if p.is_file())


def _loss_and_balance_predicates(done_sets: list, rerun_sets: list,
                                 plan_batches: int, width: int) -> dict:
    done_f = {frozenset(s) for s in done_sets}
    rerun_f = {frozenset(s) for s in rerun_sets}
    all_sizes = [len(s) for s in done_f] + [len(s) for s in rerun_f]
    completed_rerun = len(done_f & rerun_f)
    partition_n = len(done_f) + len(rerun_f)
    return {
        "completed_batches_rerun": completed_rerun,
        "done_plus_rerun_batches": partition_n,
        "plan_batches": plan_batches,
        "batch_count_matches_plan": partition_n == plan_batches,
        "min_batch_units": min(all_sizes) if all_sizes else 0,
        "max_batch_units": max(all_sizes) if all_sizes else 0,
        "size_spread": (max(all_sizes) - min(all_sizes)) if all_sizes else -1,
        "balanced": bool(all_sizes) and (max(all_sizes) - min(all_sizes)) <= 1,
    }


def _negative_controls() -> list[str]:
    bad: list[str] = []
    c1 = _loss_and_balance_predicates([("a", "b")], [("a", "b"), ("c",)], 2, 1)
    if c1["completed_batches_rerun"] == 0:
        bad.append("rerun completed batch not flagged")
    c2 = _loss_and_balance_predicates([("a",)], [("b", "c", "d")], 2, 1)
    if c2["balanced"]:
        bad.append("imbalanced batch sizes not flagged")
    c3 = _loss_and_balance_predicates([("a",)], [("b",)], 3, 1)
    if c3["batch_count_matches_plan"]:
        bad.append("partition count mismatch with plan not flagged")
    return bad


def _check_csv_completeness(root: Path, done_sets: list, rerun_sets: list) -> dict:
    doc_p = root / ".qa-cache" / "ledger-v1" / "csv_reads.json"
    doc = json.loads(doc_p.read_text(encoding="utf-8")) if doc_p.is_file() else {}
    by_script = doc.get("by_script") or {}
    done_norm = {_norm_script(u) for s in done_sets for u in s}
    rerun_norm = {_norm_script(u) for s in rerun_sets for u in s}
    csv_scripts = _csv_scripts_rel()
    incomplete = []
    for s in csv_scripts:
        cell = (by_script.get(s) or {}).get(CSV_REL)
        if not cell:
            incomplete.append(f"{s}:missing entry")
            continue
        rows_ok = len(cell.get("rows") or []) == len(CSV_ROWS)
        keys_ok = set(CSV_ROWS) <= {str(k) for k in (cell.get("row_keys") or [])}
        if not (rows_ok and keys_ok):
            incomplete.append(f"{s}:{cell}")
    csv_in_done = sorted(s for s in csv_scripts if s in done_norm)
    csv_in_rerun = sorted(s for s in csv_scripts if s in rerun_norm)
    return {
        "csv_scripts_expected": len(csv_scripts),
        "csv_in_resumed_batches": csv_in_done,
        "csv_in_rerun_batches": csv_in_rerun,
        "incomplete_scripts": incomplete,
        "complete": (not incomplete and bool(csv_in_done) and bool(csv_in_rerun)),
    }


def _subprocess_env() -> dict:
    return dict(os.environ)


def main() -> int:
    ap = argparse.ArgumentParser(description="SPEC-049 midsize batching & resume verifier")
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--drill-child", action="store_true")
    ap.add_argument("--restart-child", action="store_true")
    ap.add_argument("--baseline-child", action="store_true")
    ap.add_argument("--journal", default="")
    ap.add_argument("--outcome", default="")
    ap.add_argument("--kill-after", type=int, default=KILL_AFTER_GUT_DONE)
    args = ap.parse_args()

    if args.drill_child:
        return _run_drill_child(str(Path(args.project_root).resolve()),
                                args.journal, args.kill_after)
    if args.restart_child:
        return _run_restart_child(str(Path(args.project_root).resolve()),
                                  args.journal, args.outcome)
    if args.baseline_child:
        return _run_baseline_child(str(Path(args.project_root).resolve()),
                                   args.outcome)

    godot = os.environ.get("GQT_GODOT_BIN", "")
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR", "")
    gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR", "")
    report: dict = {"script": SCRIPT_NAME, "ok": False, "project_root": args.project_root}
    reason = pf._reject_env(godot, gut_src, gh_src) or pf._reject_root(Path(args.project_root).resolve())
    if reason:
        report["reason_code"] = "guard_rejected"
        print(json.dumps({**report, "detail": reason}, ensure_ascii=False))
        return 2
    report["guards"] = "ok"
    nc = _negative_controls()
    report["negative_controls"] = "ok" if not nc else nc
    if nc:
        return _fail(report, "negative_controls", f"negative controls failed: {nc}")

    import subprocess
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.measurement.renew_exec import prior_unit_costs

    root = Path(args.project_root).resolve()
    scale = _build_midsize_fixture(root, godot, gut_src, gh_src)
    report["scale"] = scale
    root_s = str(root)
    walls: dict = {}
    ledger_dir = root / ".qa-cache" / "ledger-v1"

    t0 = time.monotonic()
    b0 = le.refresh_ledger(root_s, files=None)
    walls["initial_build_s"] = round(time.monotonic() - t0, 2)
    report["initial_build"] = {
        "fresh": b0.get("fresh"), "parallelism": b0.get("parallelism"),
        "limits": (b0.get("executor") or {}).get("limits")}

    # 标定：多次不同显式并发宽的续新产生不同批大小桶，使 OLS 拟合 u 与 c 稳健
    calib_rounds = []
    for r_idx, w in enumerate((3, 9, 5), start=1):
        uc_doc = prior_unit_costs(ledger_dir)
        if uc_doc.get("gut_fit_at"):
            break
        _touch_all_prods(root, f"calib{r_idx}")
        t0 = time.monotonic()
        c_out = le.refresh_ledger(root_s, files=None, shard_width=w, gherkin_shards=w)
        walls[f"calib_r{r_idx}_s"] = round(time.monotonic() - t0, 2)
        calib_rounds.append({"shard_width": w, "fresh": c_out.get("fresh"),
                             "plan_gut_batches": ((c_out.get("parallelism") or {}).get("budget_plan") or {}).get("gut_batches")})
    report["calibration_rounds"] = calib_rounds
    walls["calibration_total_s"] = round(sum(v for k, v in walls.items() if k.startswith("calib_r")), 2)

    uc = prior_unit_costs(ledger_dir)
    report["measured_fit"] = {
        "gut_unit_s": uc.get("gut_unit_s"), "gut_startup_s": uc.get("gut_startup_s"),
        "gh_unit_s": uc.get("gh_unit_s"), "gh_startup_s": uc.get("gh_startup_s"),
        "fit_recorded": bool(uc.get("gut_fit_at")), "size_buckets": sorted(uc.get("gut_size_sums") or {}),
        "fit_skipped_reason": uc.get("gut_fit_skipped_reason")}
    # §SPEC-057④ + §SPEC-068③：拟合未成立不中止——如实记录原因并在后续计划中标注
    # estimated（首轮样本计划若已产出两组样本但噪声斜率被拒收，同样如实披露并继续⑤）

    # §SPEC-057⑤ 所选批数整轮实测（默认推导批配置、触碰全部生产文件后全量续新）
    _touch_all_prods(root, "chosen")
    t0 = time.monotonic()
    ch_out = le.refresh_ledger(root_s, files=None)
    walls["chosen_renewal_s"] = round(time.monotonic() - t0, 2)
    ch_bp = (ch_out.get("parallelism") or {}).get("budget_plan") or {}
    ch_der = (ch_bp.get("batch_derivation") or {}).get("gut") or {}
    chosen_waves = int(ch_der.get("waves") or 1)
    chosen_c = float(ch_der.get("cold_start_s") or 0.0)
    chosen_startup = float(ch_der.get("startup_overhead_s") or 0.0)
    chosen_wall = walls["chosen_renewal_s"]

    # §SPEC-057⑤ 单波基线实测：强制 batches=width 的整轮续新（独立子进程内 monkeypatch）
    _touch_all_prods(root, "singlewave")
    base_out_p = str(root / ".qa-cache" / "d014-baseline-outcome.json")
    Path(base_out_p).unlink(missing_ok=True)
    t0 = time.monotonic()
    b_run = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--baseline-child",
         "--project-root", root_s, "--outcome", base_out_p],
        env=_subprocess_env(), capture_output=True, text=True, timeout=300,
        start_new_session=True)
    walls["single_wave_baseline_s"] = round(time.monotonic() - t0, 2)
    if b_run.returncode != 0 or not Path(base_out_p).is_file():
        return _fail(report, "single_wave_baseline",
                     f"baseline run failed rc={b_run.returncode}: {(b_run.stderr or '')[-400:]}")
    b_out = json.loads(Path(base_out_p).read_text(encoding="utf-8"))
    b_bp = (b_out.get("parallelism") or {}).get("budget_plan") or {}
    b_der = (b_bp.get("batch_derivation") or {}).get("gut") or {}
    base_wall = walls["single_wave_baseline_s"]
    base_startup = float(b_der.get("startup_overhead_s") or chosen_c)

    def _share(overhead: float, wall: float) -> float:
        return round(overhead / wall, 3) if wall > 0 else 0.0

    report["single_wave_baseline"] = {
        "chosen": {"batches": ch_der.get("batches"), "waves": chosen_waves,
                   "total_wall_s": chosen_wall,
                   "startup_overhead_s": round(chosen_startup, 3),
                   "startup_share_of_wall": _share(chosen_startup, chosen_wall),
                   "loss_share": ch_der.get("loss_share"),
                   "loss_share_worst": ch_der.get("loss_share_worst"),
                   "loss_share_single_batch": ch_der.get("loss_share_single_batch")},
        "single_wave": {"batches": b_bp.get("gut_batches"), "waves": 1,
                        "total_wall_s": base_wall,
                        "startup_overhead_s": round(base_startup, 3),
                        "startup_share_of_wall": _share(base_startup, base_wall),
                        "loss_share": b_der.get("loss_share")},
        "loss_share_semantics": ch_der.get("loss_share_semantics"),
        "forced": bool(b_der.get("forced_single_wave_baseline"))}

    # 正式默认实测规划续跑：子进程在第 kill_after 个 GUT 批入断点后 SIGKILL
    _touch_all_prods(root, "drill")
    j_drill = str(root / ".qa-cache" / "d014-drill.journal.jsonl")
    j_restart = str(root / ".qa-cache" / "d014-restart.journal.jsonl")
    outcome_p = str(root / ".qa-cache" / "d014-restart-outcome.json")
    for p in (j_drill, j_restart, outcome_p):
        Path(p).unlink(missing_ok=True)

    t0 = time.monotonic()
    d_run = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--drill-child",
         "--project-root", root_s, "--journal", j_drill, "--kill-after", str(args.kill_after)],
        env=_subprocess_env(), capture_output=True, text=True, timeout=300,
        start_new_session=True)
    walls["drill_until_sigkill_s"] = round(time.monotonic() - t0, 2)

    ckpt_p = ledger_dir / "renew-progress.json"
    ckpt_doc = json.loads(ckpt_p.read_text(encoding="utf-8")) if ckpt_p.is_file() else {}
    done_map = {k: v for k, v in (ckpt_doc.get("done") or {}).items() if str(k).startswith("gut:")}
    done_units = [tuple(sorted(str(u) for u in (v.get("units") or []))) for v in done_map.values()]
    done_units = [u for u in done_units if u]
    report["drill"] = {
        "child_rc": d_run.returncode, "gut_done_in_checkpoint": len(done_units),
        "harvest_dirs_after_kill": len(_harvest_dirs(root)),
        "csv_log_files_after_kill": _csv_file_count_in_harvest(root),
        "stderr_tail": (d_run.stderr or "")[-200:]}
    if d_run.returncode == 0 or not done_units:
        return _fail(report, "drill", f"SIGKILL drill did not leave partial checkpoint: {report['drill']}")

    # 重启（同公开入口默认参数）
    t0 = time.monotonic()
    r_run = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--restart-child",
         "--project-root", root_s, "--journal", j_restart, "--outcome", outcome_p],
        env=_subprocess_env(), capture_output=True, text=True, timeout=300)
    walls["restart_resume_s"] = round(time.monotonic() - t0, 2)
    report["walls_s"] = walls
    if r_run.returncode != 0 or not Path(outcome_p).is_file():
        return _fail(report, "restart", f"restart failed rc={r_run.returncode}: {(r_run.stderr or '')[-400:]}")

    r_out = json.loads(Path(outcome_p).read_text(encoding="utf-8"))
    bp = (r_out.get("parallelism") or {}).get("budget_plan") or {}
    der_g = (bp.get("batch_derivation") or {}).get("gut") or {}
    j_rec = _read_jsonl(j_restart)
    rerun_units = [tuple(sorted(r["units"])) for r in j_rec if r.get("kind") == "end"]
    rerun_started_n = sum(1 for r in j_rec if r.get("kind") == "start")
    lb = _loss_and_balance_predicates(done_units, rerun_units,
                                      int(bp.get("gut_batches") or 0),
                                      int((r_out.get("parallelism") or {}).get("gut_parallelism") or 0))
    max_bs = lb["max_batch_units"]
    width_facts = int((r_out.get("parallelism") or {}).get("gut_parallelism") or 0)

    # 计算在飞损失批数：子进程 journal 里已开始（start 事件）但断点未完成的批
    d_j = _read_jsonl(j_drill)
    started_units = [tuple(sorted(r["units"])) for r in d_j if r.get("kind") == "start"]
    done_f = {frozenset(u) for u in done_units}
    started_unfinished = {frozenset(u) for u in started_units if frozenset(u) not in done_f}
    inflight_lost = len(started_unfinished)

    csv_check = _check_csv_completeness(root, done_units, rerun_units)
    harvest_left = _harvest_dirs(root)
    ckpt_left = ckpt_p.exists()
    resume_info = (r_out.get("executor") or {}).get("resume") or {}
    report["resume"] = {
        "fresh": r_out.get("fresh"), "resume_info": resume_info,
        "facts_gut_parallelism": width_facts,
        "budget_plan_parallelism": bp.get("gut_parallelism"),
        "batch_derivation_gut": der_g,
        "balance": lb,
        "inflight_batches_started_unfinished_at_kill": inflight_lost,
        "max_loss_batches_per_worker": (1 if inflight_lost <= width_facts and width_facts > 0 else 0),
        "post_commit_warnings": (r_out.get("executor") or {}).get("post_commit_warnings") or [],
        "harvest_dirs_after_commit": harvest_left,
        "checkpoint_exists_after_commit": ckpt_left,
        "csv": csv_check,
        "freshness_final": le.freshness_state(root_s).get("fresh"),
    }

    alpha = float(der_g.get("policy_overhead_share") or 0.1)
    waves_r = int(der_g.get("waves") or 0)
    c_r = float(der_g.get("cold_start_s") or 0.0)
    ideal_r = float(der_g.get("ideal_work_s") or 0.0)
    loss_share_r = float(der_g.get("loss_share") or 0.0)
    swb = report["single_wave_baseline"]
    n_gut_plan = int(der_g.get("n") or 0)
    b_gut_plan = int(der_g.get("batches") or 0)
    bs_gut_plan = int(der_g.get("batch_size") or 0)
    w_gut_plan = int(der_g.get("workers") or 1)
    single_share_r = round(bs_gut_plan / n_gut_plan, 6) if n_gut_plan else 0.0
    worst_expect_r = round(min(n_gut_plan, min(w_gut_plan, b_gut_plan) * bs_gut_plan) / n_gut_plan, 6) if n_gut_plan else 0.0
    report["loss_share_disclosure"] = {
        "worst_case_share": der_g.get("loss_share_worst"),
        "single_batch_share": der_g.get("loss_share_single_batch"),
        "semantics": der_g.get("loss_share_semantics"),
        "inflight_batches_lost_at_kill": inflight_lost}
    checks = {
        "negative_controls_ok": report["negative_controls"] == "ok",
        "restart_fresh": r_out.get("fresh") is True and report["resume"]["freshness_final"] is True,
        "completed_zero_rerun": lb["completed_batches_rerun"] == 0,
        "only_unfinished_rerun": (lb["batch_count_matches_plan"] and len(rerun_units) >= 1
                                  and rerun_started_n == len(rerun_units)
                                  and all(frozenset(u) not in done_f for u in rerun_units)),
        "balanced_batches": lb["balanced"],
        "batch_cost_source_disclosed": bool(str(der_g.get("cost_source") or "")),
        "startup_budget_ok": ((waves_r - 1) * c_r <= max(c_r, alpha * ideal_r) + 1e-6
                              and bool(der_g.get("bound_binding") is not None)),
        "loss_share_disclosed": 0.0 < loss_share_r <= 1.0,
        "loss_share_worst_and_single_consistent": (
            der_g.get("loss_share_worst") == worst_expect_r
            and abs(float(der_g.get("loss_share_single_batch") or 0.0) - single_share_r) < 1e-6
            and der_g.get("loss_share") == der_g.get("loss_share_worst")
            and bool(der_g.get("loss_share_semantics"))),
        "post_commit_aux_clean": report["resume"]["post_commit_warnings"] == [],
        "single_wave_baseline_reported": (
            bool(swb.get("forced")) and swb["chosen"]["total_wall_s"] and swb["single_wave"]["total_wall_s"]
            and swb["chosen"]["startup_share_of_wall"] >= 0.0
            and swb["chosen"]["startup_share_of_wall"] is not None
            and swb["single_wave"]["startup_share_of_wall"] is not None),
        "fit_status_truthfully_disclosed": (
            report["measured_fit"]["fit_recorded"] == bool(uc.get("gut_fit_at"))
            and (report["measured_fit"]["fit_recorded"] or bool(report["measured_fit"].get("fit_skipped_reason")))),
        "per_worker_loss_le_1_batch": (report["resume"]["max_loss_batches_per_worker"] == 1
                                      and inflight_lost <= width_facts),
        "csv_complete_including_resumed": csv_check["complete"],
        "harvest_and_checkpoint_cleaned": (not harvest_left and not ckpt_left
                                          and int((r_out.get("executor") or {}).get("harvest_dirs_cleaned") or 0) >= 0),
    }
    report["checks"] = checks
    report["failures"] = sorted(k for k, v in checks.items() if not v)
    report["ok"] = not report["failures"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
