#!/usr/bin/env python3
"""§SPEC-062：小夹具真实 Godot 闭环——建账 → 改表续新 → 去读表再续新。

夹具按 §SPEC-042 `check_see1825_renew_preflight.py` 同款做法：自带最小
harness（smoke_check 恒真 + 一个读表的 run_step）、自写 project.godot，只从
KOL 环境源拿 GUT 与 gqt_gherkin 插件文件与记录器；每次在新目录搭建。
三轮覆盖四条腿：①首建（插桩 GUT + 插桩 Gherkin）②改表续新（CSV-only 变更
→ 非插桩两腿）③去读表续新（插桩/非插桩按选测）。每轮披露执行计划收割保留
目录下的腿日志心跳证据；判据含「选测集不含生成脚本」与「记录仍带该表」。

用法：
PYTHONPATH="$PWD/src" GQT_GODOT_BIN=<godot> \
GQT_FORMS_GUT_DIR=<KOL 检出>/addons/gut \
GQT_GHERKIN_ADDON_DIR=<KOL 种子>/addons/gqt_gherkin \
GQT_KOL_CSV_PARSER=<KOL 检出>/utils/csv_parser.gd \
python3 tests/integration/check_see1825_csv_read_cycle.py --project-root /tmp/see1825-csv-cycle-fixture

rc：0 通过，1 判据失败，2 守卫/环境拒绝。stdout 单 JSON 报告。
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

CSV_REL = "data/items.csv"
CSV_INITIAL = "item_id,attack\nsword,10\nshield,5\n"
CSV_MODIFIED = "item_id,attack\nsword,99\nshield,5\n"
GUT_READ_REL = "tests/unit/test_gut_read.gd"
FEAT_READ_STEM = "f01_read_table"
FEAT_NO_READ_STEM = "f02_no_read"

_GUT_READ_SRC = (
    'extends GutTest\n'
    'const CsvParser = preload("res://utils/csv_parser.gd")\n\n'
    "func before_each() -> void:\n"
    '\tCsvParser.new().parse_rows("res://data/items.csv")\n\n'
    "func test_reads_table() -> void:\n"
    '\tCsvParser.new().parse_rows("res://data/items.csv")\n'
    "\tassert_true(true, \"table read in body\")\n")

_GUT_NO_READ_SRC = (
    "extends GutTest\n\n"
    "func test_no_reads() -> void:\n"
    "\tassert_eq(1 + 1, 2)\n")

# Round 3 去读表形态：保持方法名/场景名不变（账本身份稳定），只移除读表
# 行为——去读后续新时旧读表边按心跳+零读清空（§SPEC-061③）。
_GUT_READ_SRC_NOREAD = (
    'extends GutTest\n'
    'const CsvParser = preload("res://utils/csv_parser.gd")\n\n'
    "func test_reads_table() -> void:\n"
    "\tassert_true(true, \"no table read anymore\")\n")

_FEAT_READ_SRC = (
    "Feature: read table cycle\n\n"
    "  Scenario: reads the items table\n"
    "    Given the fixture is assembled\n"
    "    When the items table is read\n"
    "    Then the scenario passes\n")

_FEAT_NO_READ_SRC = (
    "Feature: no read cycle\n\n"
    "  Scenario: pure scenario\n"
    "    Given the fixture is assembled\n"
    "    When nothing else happens\n"
    "    Then the scenario passes\n")

# Round 3 的读表 feature 去读形态：场景名保持不变（身份稳定），When 文本
# 改为不触发 harness 读表。
_FEAT_READ_SRC_NOREAD = (
    "Feature: read table cycle\n\n"
    "  Scenario: reads the items table\n"
    "    Given the fixture is assembled\n"
    "    When nothing else happens\n"
    "    Then the scenario passes\n")

_PROD_SRC = "extends Node\n\n\nfunc value() -> int:\n\treturn 1\n"

_HARNESS_GD = """extends RefCounted

# 夹具自带最小 pass-always harness + 读表步骤（§SPEC-062）：When 文本含
# "items table is read" 时经 KOL 记录器读表——读表 feature 真实读、
# 不读 feature 零读，四条腿的心跳与读表证据由此分形。
const CSV_PARSER = preload("res://utils/csv_parser.gd")

var _slots := {}

func smoke_check() -> bool:
\treturn true

func reset() -> void:
\t_slots = {}

func init_case(_case: Dictionary) -> String:
\treturn ""

func query_state(slot: String) -> String:
\treturn String(_slots.get(slot, ""))

func run_step(step: Dictionary, _case: Dictionary) -> String:
\tif String(step.get("text", "")).contains("items table is read"):
\t\tCSV_PARSER.new().parse_rows("res://data/items.csv")
\treturn ""

func check_expectations(_case: Dictionary) -> String:
\treturn ""
"""


def _reject_env(godot: str, gut_src: str, gherkin_src: str, kol_parser: str) -> str:
    if not godot or not Path(godot).is_file():
        return "GQT_GODOT_BIN missing or not a file"
    if not gut_src or not (Path(gut_src) / "gut_cmdln.gd").is_file():
        return "GQT_FORMS_GUT_DIR missing or lacks gut_cmdln.gd"
    if not gherkin_src or not (Path(gherkin_src) / "harness.gd").is_file():
        return "GQT_GHERKIN_ADDON_DIR missing or lacks harness.gd"
    if not kol_parser or not Path(kol_parser).is_file():
        return "GQT_KOL_CSV_PARSER missing or not a file"
    return ""


def _build_fixture(root: Path, godot: str, gut_src: str, gherkin_src: str,
                   kol_parser: str) -> None:
    if root.exists():
        shutil.rmtree(root)
    (root / "scripts").mkdir(parents=True)
    (root / "utils").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\nconfig/name=\"csv-cycle\"\n\n"
        "[autoload]\nProbe=\"*res://scripts/probe.gd\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/unit"], "include_subdirs": True,
        "prefix": "test_", "should_exit": True}), encoding="utf-8")
    (root / "scripts" / "probe.gd").write_text(_PROD_SRC, encoding="utf-8")
    (root / "scripts" / "prod.gd").write_text(_PROD_SRC, encoding="utf-8")
    shutil.copy2(kol_parser, root / "utils" / "csv_parser.gd")
    uid_src = Path(str(kol_parser) + ".uid")
    if uid_src.is_file():
        shutil.copy2(uid_src, root / "utils" / "csv_parser.gd.uid")
    (root / CSV_REL).write_text(CSV_INITIAL, encoding="utf-8")
    (root / GUT_READ_REL).write_text(_GUT_READ_SRC, encoding="utf-8")
    (root / "tests" / "unit" / "test_gut_no_read.gd").write_text(
        _GUT_NO_READ_SRC, encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut", dirs_exist_ok=True)
    shutil.copytree(gherkin_src, root / "addons" / "gqt_gherkin",
                    dirs_exist_ok=True)
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        _HARNESS_GD, encoding="utf-8")
    for leftover in ("project_checks.gd", "project_checks.gd.uid"):
        p = root / "addons" / "gqt_gherkin" / leftover
        if p.is_file():
            p.unlink()
    features = root / "addons" / "gqt_gherkin" / "features"
    features.mkdir(parents=True, exist_ok=True)
    for old in features.glob("*.feature"):
        old.unlink()
    (features / f"{FEAT_READ_STEM}.feature").write_text(_FEAT_READ_SRC,
                                                        encoding="utf-8")
    (features / f"{FEAT_NO_READ_STEM}.feature").write_text(_FEAT_NO_READ_SRC,
                                                           encoding="utf-8")
    subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                   check=True, timeout=180, capture_output=True,
                   env={**os.environ, "GQT_CSV_READ_LOG": ""})


def _heartbeat_disclosure(root: Path, since: float) -> dict:
    """执行计划收割保留目录下的腿日志心跳证据（运行中扫描——提交成功后
    收割目录按 §SPEC-048 契约被清理，故由观察线程在轮次执行期间采样）。"""
    harvest = root / ".qa-cache" / "runplan-harvest"
    legs_total, legs_hb, missing = 0, 0, []
    if harvest.is_dir():
        for p in sorted(harvest.rglob("*.csv_reads.jsonl")):
            try:
                if p.stat().st_mtime < since:
                    continue
            except OSError:
                continue
            legs_total += 1
            hb = False
            for raw in p.read_text(encoding="utf-8").splitlines():
                s = raw.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue
                if isinstance(obj, dict) and "heartbeat" in obj:
                    hb = True
                    break
            if hb:
                legs_hb += 1
            else:
                missing.append(str(p.relative_to(root)))
    return {"leg_logs_this_round": legs_total, "legs_with_heartbeat": legs_hb,
            "legs_without_heartbeat": missing}


def _run_round_observed(root: Path, fn) -> tuple:
    """跑一轮并在执行期间持续采样收割目录（线程观察），返回 (outcome, 披露)。"""
    import threading
    t0 = time.time()
    seen: dict = {}
    stop = threading.Event()

    def _sample():
        harvest = root / ".qa-cache" / "runplan-harvest"
        while not stop.is_set():
            if harvest.is_dir():
                for p in harvest.rglob("*.csv_reads.jsonl"):
                    try:
                        key = str(p)
                        if key in seen or p.stat().st_mtime < t0:
                            continue
                        hb = False
                        for raw in p.read_text(encoding="utf-8").splitlines():
                            s = raw.strip()
                            if not s:
                                continue
                            try:
                                obj = json.loads(s)
                            except ValueError:
                                continue
                            if isinstance(obj, dict) and "heartbeat" in obj:
                                hb = True
                                break
                        seen[key] = hb
                    except OSError:
                        pass
            stop.wait(0.3)

    th = threading.Thread(target=_sample, daemon=True)
    th.start()
    try:
        out = fn()
    finally:
        stop.set()
        th.join(timeout=2)
    legs_total = len(seen)
    legs_hb = sum(1 for hb in seen.values() if hb)
    disclosure = {"leg_logs_this_round": legs_total,
                  "legs_with_heartbeat": legs_hb,
                  "legs_without_heartbeat": sorted(
                      k for k, hb in seen.items() if not hb)}
    return out, disclosure


def _select_no_generated_scripts(root: str, csv_rel: str) -> tuple:
    from godot_qa_toolkit.attrmap.ledger_select import select_tests_for_changes
    sel = select_tests_for_changes(root, [csv_rel])
    scripts = [str(s) for s in sel.get("scripts", ())]
    bad = [s for s in scripts if "gherkin/generated/test_" in s]
    return scripts, bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§SPEC-062 CSV read cycle")
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--timeout-s", type=int, default=180)
    args = ap.parse_args(argv)
    script_repo = Path(__file__).resolve().parents[2]
    root = Path(args.project_root).resolve()
    if not str(root).startswith("/tmp/") or root == script_repo \
            or root.is_relative_to(script_repo) or (root / ".git").exists():
        print(json.dumps({"ok": False, "rc": 2,
                          "error": f"guard: refuse non-isolated root {root}"}))
        return 2
    env_reject = _reject_env(os.environ.get("GQT_GODOT_BIN", ""),
                             os.environ.get("GQT_FORMS_GUT_DIR", ""),
                             os.environ.get("GQT_GHERKIN_ADDON_DIR", ""),
                             os.environ.get("GQT_KOL_CSV_PARSER", ""))
    if env_reject:
        print(json.dumps({"ok": False, "rc": 2, "error": env_reject}))
        return 2

    t0 = time.monotonic()
    _build_fixture(root, os.environ["GQT_GODOT_BIN"],
                   os.environ["GQT_FORMS_GUT_DIR"],
                   os.environ["GQT_GHERKIN_ADDON_DIR"],
                   os.environ["GQT_KOL_CSV_PARSER"])
    report: dict = {"project_root": str(root), "rounds": [], "ok": False}

    from godot_qa_toolkit.attrmap import ledger_csv as lcsv
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
    from godot_qa_toolkit.attrmap.ledger_gate import records_state
    from godot_qa_toolkit.attrmap import ledger_store as ls

    csv_root = str(root)

    # ── Round 1：首建（插桩 GUT + 插桩 Gherkin）──
    out1, hb1 = _run_round_observed(
        root, lambda: lcyc.refresh_cycle(csv_root, timeout_s=args.timeout_s))
    doc1 = lcsv.load_csv_reads(csv_root)["by_script"]
    gut_edge = doc1.get("tests/unit/test_gut_read.gd", {}).get(CSV_REL)
    feat_edge = doc1.get(f"addons/gqt_gherkin/features/{FEAT_READ_STEM}.feature",
                         {}).get(CSV_REL)
    r1 = {"round": 1, "fresh": bool(out1.get("fresh")),
          "gut_read_edge_recorded": bool(gut_edge),
          "gherkin_read_edge_recorded": bool(feat_edge),
          "heartbeat": hb1}
    report["rounds"].append(r1)

    # ── Round 2：改表续新（CSV-only → 非插桩两腿）──
    (root / CSV_REL).write_text(CSV_MODIFIED, encoding="utf-8")
    sel_scripts, sel_generated = _select_no_generated_scripts(csv_root, CSV_REL)
    out2, hb2 = _run_round_observed(
        root, lambda: lcyc.refresh_cycle(csv_root, files=[CSV_REL],
                                         timeout_s=args.timeout_s))
    # 「记录仍带该表」：读表 feature 的记录输入（input_files）仍含该 CSV
    feat_rel = f"addons/gqt_gherkin/features/{FEAT_READ_STEM}.feature"
    feat_rels_still = any(
        CSV_REL in (rec.get("input_files") or {})
        for rec in ls.current_records(csv_root)
        if str(rec.get("feature_path") or "") == feat_rel
        or str(rec.get("script") or "").removeprefix("res://") == feat_rel)
    r2 = {"round": 2, "fresh": bool(out2.get("fresh")),
          "selection_no_generated_scripts": not sel_generated,
          "selection_scripts_n": len(sel_scripts),
          "read_feature_record_still_carries_table": bool(feat_rels_still),
          "heartbeat": hb2}
    report["rounds"].append(r2)

    # ── Round 3：去读表再续新（同名去读：身份稳定，只移除读表行为）──
    (root / GUT_READ_REL).write_text(_GUT_READ_SRC_NOREAD, encoding="utf-8")
    (root / "addons" / "gqt_gherkin" / "features"
     / f"{FEAT_READ_STEM}.feature").write_text(_FEAT_READ_SRC_NOREAD,
                                               encoding="utf-8")
    out3, hb3 = _run_round_observed(
        root, lambda: lcyc.refresh_cycle(
            csv_root, files=[GUT_READ_REL, feat_rel],
            timeout_s=args.timeout_s))
    doc3 = lcsv.load_csv_reads(csv_root)["by_script"]
    gut_edge_gone = not doc3.get("tests/unit/test_gut_read.gd", {}).get(CSV_REL,
                                                                        {}).get("row_keys")
    feat_edge_gone = not doc3.get(
        f"addons/gqt_gherkin/features/{FEAT_READ_STEM}.feature",
        {}).get(CSV_REL, {}).get("row_keys")
    state3 = records_state(csv_root)
    r3 = {"round": 3, "fresh": bool(out3.get("fresh")),
          "records_state_fresh": bool(state3.get("fresh")),
          "gut_old_edge_cleared": bool(gut_edge_gone),
          "gherkin_old_edge_cleared": bool(feat_edge_gone),
          "heartbeat": hb3}
    report["rounds"].append(r3)

    wall = round(time.monotonic() - t0, 1)
    report["wall_s"] = wall
    all_hb = all(r["heartbeat"]["legs_with_heartbeat"] ==
                 r["heartbeat"]["leg_logs_this_round"]
                 and r["heartbeat"]["leg_logs_this_round"] > 0
                 for r in report["rounds"])
    report["ok"] = bool(
        r1["fresh"] and r1["gut_read_edge_recorded"]
        and r1["gherkin_read_edge_recorded"]
        and r2["fresh"] and r2["selection_no_generated_scripts"]
        and r2["read_feature_record_still_carries_table"]
        and r3["fresh"] and r3["records_state_fresh"]
        and r3["gut_old_edge_cleared"] and r3["gherkin_old_edge_cleared"]
        and all_hb and wall <= 180)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
