#!/usr/bin/env python3
"""§SPEC-064⑦：小夹具真实 Godot——建账 → 改名一个测试后续新 → 再删掉它后续新。

夹具按 §SPEC-062 同款做法（自带最小 harness、自写 project.godot，只从 KOL
环境源拿 GUT/gqt_gherkin 插件文件），纯 GUT 臂。三轮判定：
- R1 首建：method_heads 含 test_keep 与 test_old
- R2 改名 test_old→test_renamed 续新一次：fresh、records_state fresh、旧
  身份 `::test_old` 不在 heads、`::test_renamed` 在、`removed_identities`
  披露含 `::test_old`
- R3 删除 test_renamed 续新一次：fresh、records_state fresh、
  `::test_renamed` 不在 heads、`removed_identities` 披露含 `::test_renamed`

用法（环境源同 §SPEC-062 脚本）：
PYTHONPATH="$PWD/src" GQT_GODOT_BIN=<godot> \
GQT_FORMS_GUT_DIR=<KOL>/addons/gut GQT_GHERKIN_ADDON_DIR=<KOL>/addons/gqt_gherkin \
GQT_KOL_CSV_PARSER=<KOL>/utils/csv_parser.gd \
python3 tests/integration/check_see1825_identity_renew.py --project-root /tmp/s064-fixture

rc：0 通过，1 判据失败，2 守卫拒绝。stdout 单 JSON 报告。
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

SCRIPT_REL = "tests/unit/test_main.gd"
SA = "res://tests/unit/test_main.gd"

_SRC_V1 = (
    "extends GutTest\n\n"
    "func test_keep() -> void:\n"
    "\tassert_true(true)\n\n"
    "func test_old() -> void:\n"
    "\tassert_true(true)\n")
_SRC_RENAMED = (
    "extends GutTest\n\n"
    "func test_keep() -> void:\n"
    "\tassert_true(true)\n\n"
    "func test_renamed() -> void:\n"
    "\tassert_true(true)\n")
_SRC_DELETED = (
    "extends GutTest\n\n"
    "func test_keep() -> void:\n"
    "\tassert_true(true)\n")

_HARNESS_GD = """extends RefCounted

func smoke_check() -> bool:
\treturn true

func reset() -> void:
\tpass

func init_case(_case: Dictionary) -> String:
\treturn ""

func query_state(slot: String) -> String:
\treturn ""

func run_step(_step: Dictionary, _case: Dictionary) -> String:
\treturn ""

func check_expectations(_case: Dictionary) -> String:
\treturn ""
"""

_PROD = "extends Node\n\n\nfunc value() -> int:\n\treturn 1\n"


def _build_fixture(root: Path, godot: str, gut_src: str, gh_src: str) -> None:
    if root.exists():
        shutil.rmtree(root)
    (root / "scripts").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\nconfig/name=\"id-renew\"\n\n"
        "[autoload]\nProbe=\"*res://scripts/probe.gd\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/unit"], "include_subdirs": True,
        "prefix": "test_", "should_exit": True}), encoding="utf-8")
    (root / "scripts" / "probe.gd").write_text(_PROD, encoding="utf-8")
    (root / SCRIPT_REL).write_text(_SRC_V1, encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut", dirs_exist_ok=True)
    shutil.copytree(gh_src, root / "addons" / "gqt_gherkin", dirs_exist_ok=True)
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        _HARNESS_GD, encoding="utf-8")
    for leftover in ("project_checks.gd", "project_checks.gd.uid"):
        p = root / "addons" / "gqt_gherkin" / leftover
        if p.is_file():
            p.unlink()
    # 纯 GUT 夹具：清空 features 避免触发无关 Gherkin 套件（删 feature 不入判据）
    features = root / "addons" / "gqt_gherkin" / "features"
    features.mkdir(parents=True, exist_ok=True)
    for old in features.glob("*.feature"):
        old.unlink()
    subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                   check=True, timeout=180, capture_output=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§SPEC-064 identity renewal cycle")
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
    godot = os.environ.get("GQT_GODOT_BIN", "")
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR", "")
    gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR", "")
    err = ""
    if not godot or not Path(godot).is_file():
        err = "GQT_GODOT_BIN missing or not a file"
    elif not gut_src or not (Path(gut_src) / "gut_cmdln.gd").is_file():
        err = "GQT_FORMS_GUT_DIR missing gut_cmdln.gd"
    elif not gh_src or not (Path(gh_src) / "harness.gd").is_file():
        err = "GQT_GHERKIN_ADDON_DIR missing harness.gd"
    if err:
        print(json.dumps({"ok": False, "rc": 2, "error": err}))
        return 2

    t0 = time.monotonic()
    _build_fixture(root, godot, gut_src, gh_src)
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
    from godot_qa_toolkit.attrmap.ledger_gate import records_state

    rs = str(root)
    r1 = lcyc.refresh_cycle(rs, timeout_s=args.timeout_s)
    h1 = set(ls.read_heads(rs)["method_heads"])
    (root / SCRIPT_REL).write_text(_SRC_RENAMED, encoding="utf-8")
    r2 = lcyc.refresh_cycle(rs, files=[SCRIPT_REL], timeout_s=args.timeout_s)
    h2 = set(ls.read_heads(rs)["method_heads"])
    (root / SCRIPT_REL).write_text(_SRC_DELETED, encoding="utf-8")
    r3 = lcyc.refresh_cycle(rs, files=[SCRIPT_REL], timeout_s=args.timeout_s)
    h3 = set(ls.read_heads(rs)["method_heads"])

    rounds = [
        {"round": 1, "fresh": bool(r1.get("fresh")),
         "has_keep": f"{SA}::test_keep" in h1,
         "has_old": f"{SA}::test_old" in h1,
         "removed_identities": []},
        {"round": 2, "fresh": bool(r2.get("fresh")),
         "records_state_fresh": bool(records_state(rs).get("fresh")),
         "old_gone": f"{SA}::test_old" not in h2,
         "new_present": f"{SA}::test_renamed" in h2,
         "keep_present": f"{SA}::test_keep" in h2,
         "removed_identities": r2.get("executor", {}).get("removed_identities", []),
         "discloses_old": f"{SA}::test_old" in r2.get("executor", {}).get("removed_identities", [])},
        {"round": 3, "fresh": bool(r3.get("fresh")),
         "records_state_fresh": bool(records_state(rs).get("fresh")),
         "deleted_gone": f"{SA}::test_renamed" not in h3,
         "keep_present": f"{SA}::test_keep" in h3,
         "removed_identities": r3.get("executor", {}).get("removed_identities", []),
         "discloses_deleted": f"{SA}::test_renamed" in r3.get("executor", {}).get("removed_identities", [])},
    ]
    ok = (rounds[0]["fresh"] and rounds[0]["has_keep"] and rounds[0]["has_old"]
          and rounds[1]["fresh"] and rounds[1]["records_state_fresh"]
          and rounds[1]["old_gone"] and rounds[1]["new_present"]
          and rounds[1]["keep_present"] and rounds[1]["discloses_old"]
          and rounds[2]["fresh"] and rounds[2]["records_state_fresh"]
          and rounds[2]["deleted_gone"] and rounds[2]["keep_present"]
          and rounds[2]["discloses_deleted"])
    report = {"ok": ok, "project_root": rs, "rounds": rounds,
              "wall_s": round(time.monotonic() - t0, 1)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
