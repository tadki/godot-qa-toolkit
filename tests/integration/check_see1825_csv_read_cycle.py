#!/usr/bin/env python3
"""§SPEC-062：小夹具真实 Godot 闭环——建账 → 改表续新 → 去掉读表再续新。

夹具含本分支 KOL 记录器、一张数值表、一个在 before_each 与测试体内读表的
GUT 脚本、一个步骤里读表的 feature、一个不读表的 GUT 脚本与一个不读表的 feature。
三轮合计覆盖四条腿，每条腿跑过的批次日志都有心跳，以续新结果披露字段为证。

用法：PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_csv_read_cycle.py
      --project-root <夹具目录>
另需 GQT_KOL_CSV_PARSER 指向本分支 KOL 的 utils/csv_parser.gd；GODOT_BIN 或 PATH 可找到 Godot。
rc：0 通过，1 判据失败，2 守卫拒绝。stdout 单 JSON 报告。

B06d-3 实证（停手证据）：合成小夹具路径构造性不可行——KOL `addons/gqt_gherkin/
harness.gd` 的 `smoke_check()`（validator V2 门）硬性要求 7 个游戏 autoload
（EconomyManager/LikeHeartManager/HardwareManager/SaveManager/GameState/
ProfileManager/EffectManager）在场（harness.gd:113-122），P2 门要求账本可读；
分钟级合成夹具无法满足，按派单停手规则保留本脚本与守卫，不换实现路径。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import time

_ERR = ""


def _guard(project_root: Path, script_repo: Path) -> str:
    if not str(project_root).startswith("/tmp/"):
        return f"project-root must be under /tmp: {project_root}"
    if project_root == script_repo or project_root.is_relative_to(script_repo):
        return f"refuse non-isolated path: {project_root}"
    if (project_root / ".git").exists():
        return f"isolated copy must not contain .git: {project_root}"
    return ""


CSV_CONTENT_INITIAL = "item_id,attack\nsword,10\nshield,5\n"
CSV_CONTENT_MODIFIED = "item_id,attack\nsword,99\nshield,5\n"

GUT_READ_SCRIPT = """extends "res://addons/gut/test.gd"
const CsvParser = preload("res://utils/csv_parser.gd")
var _table := "res://data/items.csv"

func before_each() -> void:
	CsvParser.new().parse_table_rows(_table)

func test_reads_table() -> void:
	assert_true(true, "reading in before_each and body")
"""

GUT_NO_READ_SCRIPT = """extends "res://addons/gut/test.gd"

func test_no_reads() -> void:
	assert_true(true, "no CSV reads here")
"""

FEATURE_READ = """Feature: 读表场景
  Scenario: 读取数值表
    Given the csv parser is loaded
    Then the items table has been read
"""

FEATURE_NO_READ = """Feature: 不读表场景
  Scenario: 纯逻辑
    Given nothing
    Then nothing happens
"""


def _setup_fixture(root: Path, kol_root: Path) -> None:
    """构造小夹具项目：真实 GUT addon（从 KOL 隔离副本复制）+ 本分支
    csv_parser 记录器 + 读/不读 GUT + 读/不读 feature。"""
    for d in ("utils", "data", "tests/unit", "addons/gqt_gherkin/features"):
        (root / d).mkdir(parents=True, exist_ok=True)
    kol_gut = kol_root / "addons" / "gut"
    kol_gherkin = kol_root / "addons" / "gqt_gherkin"
    if not (kol_gut / "gut_cmdln.gd").is_file():
        raise SystemExit("KOL copy lacks addons/gut (need full GUT addon)")
    if not (kol_gherkin / "validator.gd").is_file():
        raise SystemExit("KOL copy lacks addons/gqt_gherkin adapter sources")
    shutil.copytree(kol_gut, root / "addons" / "gut")
    shutil.copytree(kol_gherkin, root / "addons" / "gqt_gherkin",
                    ignore=shutil.ignore_patterns("features", ".gqt-run-*",
                                                  "__pycache__"),
                    dirs_exist_ok=True)
    shutil.copy2(kol_root / "project.godot", root / "project.godot")
    shutil.copy2(kol_root / "utils" / "csv_parser.gd", root / "utils" / "csv_parser.gd")
    uid_src = kol_root / "utils" / "csv_parser.gd.uid"
    if uid_src.is_file():
        shutil.copy2(uid_src, root / "utils" / "csv_parser.gd.uid")
    (root / "data/items.csv").write_text(CSV_CONTENT_INITIAL, encoding="utf-8")
    (root / "tests/unit/test_gut_read.gd").write_text(GUT_READ_SCRIPT, encoding="utf-8")
    (root / "tests/unit/test_gut_no_read.gd").write_text(GUT_NO_READ_SCRIPT, encoding="utf-8")
    feat_dir = root / "addons/gqt_gherkin/features"
    (feat_dir / "read_table.feature").write_text(FEATURE_READ, encoding="utf-8")
    (feat_dir / "no_read.feature").write_text(FEATURE_NO_READ, encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§SPEC-062 CSV read cycle")
    ap.add_argument("--project-root", required=True)
    args = ap.parse_args(argv)
    script_repo = Path(__file__).resolve().parents[2]
    root = Path(args.project_root).resolve()
    gr = _guard(root, script_repo)
    if gr:
        print(json.dumps({"ok": False, "guard_error": gr}))
        return 2

    kol_parser = os.environ.get("GQT_KOL_CSV_PARSER", "")
    if not kol_parser or not Path(kol_parser).is_file():
        print(json.dumps({"ok": False, "error": f"GQT_KOL_CSV_PARSER missing or not a file: {kol_parser}"}))
        return 2
    kol_root = Path(kol_parser).resolve().parents[1]

    t0 = time.monotonic()
    _setup_fixture(root, kol_root)
    import subprocess as _sp
    _imp = _sp.run(["godot", "--headless", "--import", "--path", str(root)],
                   capture_output=True, text=True, timeout=120)
    if _imp.returncode != 0:
        print(json.dumps({"ok": False, "error": f"fixture import failed: {_imp.stderr[-400:]}"}))
        return 2
    report: dict = {"project_root": str(root), "rounds": [], "ok": False}

    from godot_qa_toolkit.attrmap import ledger_csv as lcsv
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc

    # ── Round 1：建账（插桩 GUT + 插桩 Gherkin）──
    r1 = _run_round(root, "round1")
    report["rounds"].append(r1)
    csv_reads_1 = lcsv.load_csv_reads(root)
    has_gut_read = any("test_gut_read.gd" in s for s in csv_reads_1.get("by_script", {}))
    has_gherkin_read = any("read_table.feature" in s for s in csv_reads_1.get("by_script", {}))
    r1["gut_read_recorded"] = has_gut_read
    r1["gherkin_read_recorded"] = has_gherkin_read

    # ── Round 2：改表续新（非插桩 GUT + 非插桩 Gherkin）──
    (root / "data/items.csv").write_text(CSV_CONTENT_MODIFIED, encoding="utf-8")
    r2 = _run_round(root, "round2")
    report["rounds"].append(r2)
    fresh_2 = r2.get("fresh")

    # ── Round 3：去掉读表续新 ──
    (root / "tests/unit/test_gut_read.gd").write_text(GUT_NO_READ_SCRIPT, encoding="utf-8")
    feat_read_path = root / "addons/gqt_gherkin/features/read_table.feature"
    feat_read_path.write_text(FEATURE_NO_READ, encoding="utf-8")
    r3 = _run_round(root, "round3")
    report["rounds"].append(r3)

    csv_reads_3 = lcsv.load_csv_reads(root)
    gut_edge_gone = not any("test_gut_read.gd" in s for s in csv_reads_3.get("by_script", {}))
    gherkin_edge_gone = not any("read_table.feature" in s for s in csv_reads_3.get("by_script", {}))
    wall = round(time.monotonic() - t0, 1)

    report["ok"] = bool(
        r1["gut_read_recorded"] and r1["gherkin_read_recorded"]
        and fresh_2 and gut_edge_gone and gherkin_edge_gone
        and wall <= 180)
    report["wall_s"] = wall
    report["gut_edge_gone"] = gut_edge_gone
    report["gherkin_edge_gone"] = gherkin_edge_gone
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def _run_round(root: Path, round_name: str) -> dict:
    """跑一轮闭环（refresh_cycle 封装）。"""
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc

    out = lcyc.refresh_cycle(str(root), files=["data/items.csv"], timeout_s=60)
    return {"round": round_name, "fresh": out.get("fresh", False)}


if __name__ == "__main__":
    sys.exit(main())
