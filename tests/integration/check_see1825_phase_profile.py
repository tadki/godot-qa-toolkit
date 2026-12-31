#!/usr/bin/env python3
"""§SPEC-070：全量建账与选择性续新的分段细分剖析（先量，不改变被剖析路径行为）。

机器命令（外层默认 HOME；KOL 场景的 --project-root 为基底普通非硬链复制件）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_phase_profile.py \
      --project-root <复制件目录> --scenario <full、gut、feature、small 之一> --report <JSON 路径>

rc：0 通过；1 判据失败；2 守卫拒绝。stdout 输出单 JSON 摘要。

口径（ADR：先量后压）：
- 三段（templates、instrument_and_slot_prep、harvest_writeback）与 selection、
  freshness_recheck 的段墙钟一律取 `refresh_ledger` 原计时器（outcome.executor.stages_s），
  剖析器只在进程内给模块级/类级缝隙挂计时包装，不改变任何路径行为；
- 每段拆到可归因子步骤，串行段子步骤和须覆盖段墙钟的九成以上（并发段取峰值），
  覆盖率 >1.1 判为疑似重复计时（§SPEC-070⑥ 负控）；
- `total_wall_s` 未计入的状态装载与选测在 pre_cycle 单列，外层墙钟另测，不许漏计；
- 报告含「三段合计」与「非执行开销合计」（选测+模板+插桩与槽准备+收割写回+复检五段）；
- 负控自测：进程内用合成 doubled 子步骤走聚合纯函数，必须判红，否则 rc=1；
- 场景：full=去掉账本目录全量建账；gut=改一个账本引用的 GUT 脚本入选 20～40 个的
  生产文件（报告写明所选文件与入选数）；feature=改一个 `.feature`；small=自建分钟级
  小夹具跑全量（先跑通它再申请上 KOL）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_HERE.parent))

import check_see1825_renew_preflight as pf  # noqa: E402
from tests.support import phase_profile as pp  # noqa: E402

SCRIPT_NAME = "see1825_phase_profile"
SEED = Path("/tmp/see1807-kol-ledger-seed")
BASELINE = Path("/tmp/see1807-d013-new-baseline")
FPR = "2d20e993360ee6e5ba90cb42c92ec610e48b0d9ba3ab4326c6fc08097cb4440d"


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
    keep = ("script", "ok", "stage", "error", "scenario", "project_root", "root_mode",
            "commit", "outer_wall_s", "total_wall_s", "pre_cycle_s", "sums",
            "substeps", "loads", "negative_control", "chosen", "walls_s", "checks")
    return {k: report[k] for k in keep if k in report}


def _guard(root: Path) -> str:
    if ".git" in root.parts or (root / ".git").exists():
        return f"project_root must be a plain copy without .git: {root}"
    if "godot-qa-toolkit" in str(root):
        return "project_root must not be the gqt repo itself"
    for prot in (SEED, BASELINE):
        if root == prot or prot in root.parents or root in prot.parents:
            return (f"project_root must not be or contain the protected path {prot} "
                    "(seed/baseline are permanently read-only)")
    if root.exists():
        hl = subprocess.run(["find", str(root), "-type", "f", "-links", "+1"],
                            capture_output=True, text=True)
        n = len(hl.stdout.splitlines())
        if n:
            return f"copy contains {n} hardlinked files"
    return ""


def _machine_load() -> dict:
    out = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        load1 = os.getloadavg()[0]
        out["load1"] = round(load1, 2)
    except OSError:
        pass
    try:
        top = subprocess.run(["ps", "-eo", "pcpu,comm", "--sort=-pcpu"],
                             capture_output=True, text=True, timeout=20)
        procs = [ln.split()[0:2] for ln in top.stdout.splitlines()[1:6] if ln.strip()]
        out["top_cpu"] = [{"pcpu": p[0], "comm": p[1]} for p in procs]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return out


class Hooks:
    """进程内计时包装注册器：只包模块级/类级缝隙，run 后恢复原函数。"""

    def __init__(self):
        self.records = []
        self._saved = []

    def wrap(self, obj, attr, phase, sub):
        orig = getattr(obj, attr)

        def wrapped(*a, **k):
            t0 = time.monotonic()
            r = orig(*a, **k)
            self.records.append({"phase": phase, "sub": sub,
                                 "duration_s": round(time.monotonic() - t0, 4)})
            return r

        wrapped.__name__ = attr
        setattr(obj, attr, wrapped)
        self._saved.append((obj, attr, orig))

    def wrap_class_methods(self, module, attr, phase):
        import inspect

        for _name, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__ or attr not in vars(cls):
                continue
            orig = vars(cls)[attr]
            sub = cls.__name__ + "." + attr

            def wrapped(self_, *a, __orig=orig, __phase=phase, __sub=sub, **k):
                t0 = time.monotonic()
                r = __orig(self_, *a, **k)
                self.records.append({"phase": __phase, "sub": __sub,
                                     "duration_s": round(time.monotonic() - t0, 4)})
                return r

            setattr(cls, attr, wrapped)
            self._saved.append((cls, attr, orig))

    def install(self):
        from godot_qa_toolkit.attrmap import ledger_cycle as lc
        from godot_qa_toolkit.attrmap import ledger_gate as lg
        from godot_qa_toolkit.attrmap import ledger_writeback as lwb
        from godot_qa_toolkit.measurement import renew_exec
        from godot_qa_toolkit.measurement import ledger_gut_leg, ledger_gherkin_leg

        self.wrap(lc, "_load_state", "pre_cycle", "state._load_state")
        self.wrap(lc, "_compute_selection", "selection", "_compute_selection")
        self.wrap(lc, "_make_checkpoint", "cycle", "_make_checkpoint")
        self.wrap(lc, "_records_state", "freshness_recheck", "_records_state")
        self.wrap(lc, "_write_and_commit", "harvest_writeback", "_write_and_commit_container")
        self.wrap(lc, "_csv_harvest_plan", "harvest_writeback", "csv_harvest_plan")
        self.wrap(lwb, "ingest_probe_facts", "harvest_writeback", "ingest_probe_facts")
        self.wrap(renew_exec, "shared_templates_once", "templates", "shared_templates_once")
        self.wrap(renew_exec, "exec_cycle_legs", "arms", "exec_cycle_legs")
        self.wrap(renew_exec, "update_measured_costs", "post", "update_measured_costs")
        self.wrap(renew_exec, "cleanup_harvest_dirs", "post", "cleanup_harvest_dirs")
        self.wrap_class_methods(ledger_gut_leg, "prepare_wave", "instrument_and_slot_prep")
        self.wrap_class_methods(ledger_gherkin_leg, "prepare_wave", "instrument_and_slot_prep")

    def restore(self):
        for obj, attr, orig in self._saved:
            try:
                setattr(obj, attr, orig)
            except (AttributeError, TypeError):
                pass
        self._saved.clear()

    def phase_sub(self, phase, sub):
        return [r["duration_s"] for r in self.records
                if r["phase"] == phase and r["sub"] == sub]

    def non_container(self, phase):
        return [r for r in self.records
                if r["phase"] == phase and r["sub"] != "_write_and_commit_container"]


def _pick_gut_target(root: Path) -> tuple:
    from godot_qa_toolkit.attrmap import ledger_store as ls

    recs = ls.current_records(str(root))
    counts = {}
    for rec in (recs or {}).values():
        if not isinstance(rec, dict) or str(rec.get("arm") or "") != "gut":
            continue
        for rel in (rec.get("input_files") or {}):
            if rel.startswith("systems/") and rel.endswith(".gd"):
                counts[rel] = counts.get(rel, 0) + 1
    in_range = {k: v for k, v in counts.items() if 20 <= v <= 40}
    if in_range:
        rel = sorted(in_range, key=lambda k: (-in_range[k], k))[0]
        return rel, in_range[rel], sorted(counts)
    if counts:
        rel = sorted(counts, key=lambda k: (-counts[k], k))[0]
        return rel, counts[rel], sorted(counts)
    return "", 0, []


def _pick_feature_target(root: Path) -> str:
    from godot_qa_toolkit.attrmap import ledger_store as ls

    recs = ls.current_records(str(root))
    feats = set()
    for rec in (recs or {}).values():
        if not isinstance(rec, dict):
            continue
        rel = rec.get("feature_path")
        if rel and str(rel).endswith(".feature") and (root / rel).is_file():
            feats.add(str(rel))
    return sorted(feats)[0] if feats else ""


def _records_summary(root: Path) -> dict:
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    st = lg.records_state(str(root))
    kinds = {}
    for mm in st.get("mismatches") or []:
        k = str(mm.get("kind") or "unknown")
        kinds[k] = int(kinds.get(k, 0)) + 1
    return {"fresh": bool(st.get("fresh")), "mismatch_count": len(st.get("mismatches") or []),
            "missing_count": len(st.get("missing") or []), "mismatch_kinds": kinds}


def _negctl_selftest() -> bool:
    doubled = [_sub0("ingest", 0.8), _sub0("ingest", 0.8), _sub0("csv", 0.2)]
    agg = pp.aggregate_substeps(doubled, 1.0)
    return agg["ok"] is False and "double counting" in agg["reason"]


def _sub0(name, dur):
    return {"name": name, "duration_s": dur}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--scenario", required=True, choices=("full", "gut", "feature", "small"))
    ap.add_argument("--report", required=True)
    ap.add_argument("--keep-root", action="store_true")
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "scenario": args.scenario}
    report["_report_path"] = str(Path(args.report).resolve())

    if not _negctl_selftest():
        return _fail(report, "negative_control",
                     "negctl selftest: doubled substep was not flagged — aggregator broken", rc=1)
    report["negative_control"] = {"ran": True, "flagged": True}

    root = Path(args.project_root).resolve()
    if args.scenario == "small":
        godot = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or ""
        gut_src = os.environ.get("GQT_FORMS_GUT_DIR") or ""
        gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR") or ""
        missing = [n for n, v in (("GQT_GODOT_BIN", godot), ("GQT_FORMS_GUT_DIR", gut_src),
                                  ("GQT_GHERKIN_ADDON_DIR", gh_src)) if not v or not Path(v).exists()]
        if missing:
            return _fail(report, "fixture", f"small fixture needs env sources, missing: {missing}", rc=2)
        if args.keep_root:
            small_root = root
        else:
            small_root = Path("/tmp/b06e2_profile_small")
            if small_root.exists():
                shutil.rmtree(small_root)
        pf._build_fixture(small_root, godot, gut_src, gh_src,
                          report.setdefault("fixture", {}))
        root = small_root
        report["root_mode"] = "small-auto-built"
    else:
        report["root_mode"] = "existing-copy"
        gerr = _guard(root)
        if gerr:
            return _fail(report, "guard", gerr, rc=2)
    report["project_root"] = str(root)

    try:
        commit = subprocess.run(["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
                                capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        commit = ""
    report["commit"] = commit
    report["machine_load"] = _machine_load()

    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import ledger_cycle as lc
    from godot_qa_toolkit.attrmap import ledger_store as ls

    files = None
    chosen = {}
    if args.scenario == "full" or args.scenario == "small":
        ledger_dir = root / ".qa-cache" / "ledger-v1"
        if ledger_dir.exists():
            shutil.rmtree(ledger_dir)
        report["pre_action"] = "removed ledger dir for full first build"
    elif args.scenario == "gut":
        rel, cnt, allc = _pick_gut_target(root)
        if not rel:
            return _fail(report, "pick_target", "no systems/*.gd referenced by ledger records")
        p = root / rel
        p.write_text(p.read_text(encoding="utf-8") + "\n# b06e2 profile touch\n", encoding="utf-8")
        files = [rel]
        chosen = {"file": rel, "selected_gut_scripts": cnt,
                  "in_range_20_40": bool(20 <= cnt <= 40), "top_counts": allc[:8]}
    elif args.scenario == "feature":
        rel = _pick_feature_target(root)
        if not rel:
            return _fail(report, "pick_target", "no .feature found in ledger records")
        p = root / rel
        p.write_text(p.read_text(encoding="utf-8") + "\n# b06e2 profile touch\n", encoding="utf-8")
        files = [rel]
        chosen = {"file": rel}

    report["chosen"] = chosen
    hooks = Hooks()
    hooks.install()
    t0 = time.monotonic()
    err = ""
    out = None
    try:
        out = le.refresh_ledger(str(root), files=files, timeout_s=None, renew_budget_s=None)
    except Exception as exc:  # noqa: BLE001 — 剖析脚本具名上报负载失败
        err = f"refresh_ledger failed: {type(exc).__name__}: {exc}"
    hooks.restore()
    outer_wall = round(time.monotonic() - t0, 3)
    report["walls_s"] = {"outer_wall_s": outer_wall}
    if err or out is None:
        return _fail(report, "refresh_ledger", err or "refresh returned None")
    ex = out.get("executor") or {}
    stages = ex.get("stages_s") or {}
    report["total_wall_s"] = ex.get("total_wall_s")
    report["stages_s"] = stages
    known = set(stages) | {"total_wall_s"}
    report["pre_cycle_s"] = round(outer_wall - float(ex.get("total_wall_s") or 0.0), 3)
    report["untracked_wall_note"] = ("outer_wall - total_wall_s covers state load, selection, "
                                     "export/merge and other pre/post bookkeeping")
    report["pre_cycle_hooks_s"] = {
        "state._load_state": round(sum(hooks.phase_sub("pre_cycle", "state._load_state")), 4),
        "_compute_selection": round(sum(hooks.phase_sub("selection", "_compute_selection")), 4),
    }
    loads = _records_summary(root)
    report["loads"] = loads

    wl = {"selected_scripts": len(out.get("selected_scripts") or []),
          "instrumented_files": len(out.get("instrumented_files") or []),
          "scripts": len(out.get("selected_scripts") or []),
          "features": (1 if args.scenario == "feature" else 0),
          "inst_files": len(out.get("instrumented_files") or []),
          "records": loads["mismatch_count"]}
    sub = {}
    sub["selection"] = pp.aggregate_substeps(
        [{"name": "_compute_selection", "duration_s": sum(hooks.phase_sub("selection", "_compute_selection")),
          "workload": {"files": len(files) if files is not None else 0,
                       "selected_scripts": wl["selected_scripts"]}}],
        float(stages.get("selection") or 0.0))
    sub["templates"] = pp.aggregate_substeps(
        [{"name": "shared_templates_once",
          "duration_s": sum(hooks.phase_sub("templates", "shared_templates_once")),
          "workload": {"inst_files": wl["inst_files"]}}],
        float(stages.get("templates") or 0.0))
    prep_items = [{"name": r["sub"], "duration_s": r["duration_s"],
                   "workload": {"inst_files": wl["inst_files"], "features": wl["features"]}}
                  for r in hooks.records if r["phase"] == "instrument_and_slot_prep"]
    sub["instrument_and_slot_prep"] = pp.aggregate_concurrent_substeps(
        prep_items, float(stages.get("instrument_and_slot_prep") or 0.0))
    wb_items = [{"name": r["sub"], "duration_s": r["duration_s"],
                 "workload": {"scripts": wl["scripts"], "features": wl["features"],
                              "inst_files": wl["inst_files"], "records": wl["records"]}}
                for r in hooks.records if r["phase"] == "harvest_writeback"
                and r["sub"] != "_write_and_commit_container"]
    sub["harvest_writeback"] = pp.aggregate_substeps(
        wb_items, float(stages.get("harvest_writeback") or 0.0))
    sub["freshness_recheck"] = pp.aggregate_substeps(
        [{"name": "_records_state", "duration_s": sum(hooks.phase_sub("freshness_recheck", "_records_state")),
          "workload": {}}],
        float(stages.get("freshness_recheck") or 0.0))
    report["substeps"] = sub
    report["sums"] = pp.sums_for_report(stages)
    report["checks"] = {
        "profile_not_change_behavior": loads["fresh"] and loads["missing_count"] == 0,
        "stages_from_original_timers": bool(stages),
        "outer_covers_total": report["walls_s"]["outer_wall_s"] >= float(ex.get("total_wall_s") or 0.0),
    }
    report["failures"] = pp.validate_profile_report(report)
    report["ok"] = not report["failures"]
    Path(report["_report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
