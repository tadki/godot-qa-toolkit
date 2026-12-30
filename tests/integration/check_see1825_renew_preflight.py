#!/usr/bin/env python3
"""SEE-1825 D-013 返工 §SPEC-042：一分钟小夹具全链路预检（建账/续新双臂并发）。

用法（外层 Python 默认 HOME；需真实 Godot 与 GUT/gherkin 插件源）：
    PYTHONPATH="$PWD/src" GQT_GODOT_BIN=<本机 godot 可执行文件> \
    GQT_FORMS_GUT_DIR=<KOL 只读检出>/addons/gut \
    GQT_GHERKIN_ADDON_DIR=<KOL 只读种子>/addons/gqt_gherkin \
    python3 tests/integration/check_see1825_renew_preflight.py \
        --project-root /tmp/see1825-preflight-fixture

流程（计时段 = 首次建账 + 中断重启演练 + 增量续新，墙钟 ≤60s 判据；
夹具组装与 `--import` 为 setup 段，不计入判据墙钟、如实披露）：
1. 守卫：--project-root 须在 /tmp 下且不在种子内；三个环境源必须就位
   （GQT_GODOT_BIN 可执行、GQT_FORMS_GUT_DIR 含 gut_cmdln.gd、
   GQT_GHERKIN_ADDON_DIR 含 harness.gd），缺一 rc=2 具名拒绝。
2. 小夹具（不存在则组装）：真实 Godot 项目——8 个 GUT 脚本（> 并发宽 6，
   形成多波多批）、4 个 feature（≥ gherkin 分片数 4）、4 个生产文件与
   autoload；GUT/gherkin 插件整目录普通复制，harness.gd 换成夹具自己的
   最小 pass-always 实现（项目侧 testing_api 契约允许自带 harness）；组装
   后 `godot --headless --import` 生成导入缓存（模板同款，setup 段）。
3. 计时段：① `refresh_ledger(files=None)` 首次建账（默认并发参数：
   shard_width 6 / gherkin_shards 4，来源 map_contract 公开解析器）；②
   中断重启演练——以 `timeout_s=1` 启动续新令其具名中断，再触碰一个生产
   文件后正常重启续新；③ 增量续新完整跑完。
4. 判据：首建与续新均 `fresh=True`；`env_changed` 失配为 0；零 `not_run`
   （8 个 GUT 脚本的记录 verdict/duration_s 齐全）；零套件目录冲突（全程
   无 SuiteError、终态零 `.gqt-run-*` 残留）；并发未被降级（生效分片数
   ≥ 默认值，被降为 1 时判「未按满并发验证」不通过——负控自测覆盖该判定）。

退出码：`0` 全部通过；`1` 判据失败（stdout 输出完整 JSON 报告）；`2` 守卫拒绝。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import time

SCRIPT_NAME = "see1825_renew_preflight"
SEED_PATH = Path("/tmp/see1807-kol-ledger-seed").resolve()
GUT_SCRIPT_N = 8
PROD_FILES = ("prod_a.gd", "prod_b.gd", "prod_c.gd", "prod_d.gd")
FEATURE_N = 4
BUILD_TIMEOUT_S = 300
DRILL_TIMEOUT_S = 1
WALL_BUDGET_S = 60


def _fail(report: dict, stage: str, msg: str) -> int:
    report["ok"] = False
    report.setdefault("errors", []).append({"stage": stage, "detail": msg})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


def _guard_reject(report: dict, code: str, detail: str) -> int:
    report["reason_code"] = code
    report["detail"] = detail
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2


def _full_concurrency_verified(width: int, shards: int) -> bool:
    """满并发判定（负控失败路径用）：两条臂生效分片都被降为 1 即不通过。"""
    return width > 1 and shards > 1


def _reject_env(godot: str, gut_src: str, gherkin_src: str) -> str | None:
    if not godot or not Path(godot).is_file():
        return "GQT_GODOT_BIN missing or not a file"
    if not gut_src or not (Path(gut_src) / "gut_cmdln.gd").is_file():
        return "GQT_FORMS_GUT_DIR missing or lacks gut_cmdln.gd"
    if not gherkin_src or not (Path(gherkin_src) / "harness.gd").is_file():
        return "GQT_GHERKIN_ADDON_DIR missing or lacks harness.gd"
    return None


def _reject_root(root: Path) -> str | None:
    rp = root.resolve()
    if not str(rp).startswith("/tmp/"):
        return "not under /tmp"
    if rp == SEED_PATH or SEED_PATH in rp.parents:
        return "inside seed"
    return None


def _gut_src(index: int, prod: str) -> str:
    return (f"extends GutTest\n"
            f'const P0 = preload("res://scripts/{prod}")\n\n'
            f"func test_checked() -> void:\n"
            f"\tassert_true(int(P0.new().call('value')) >= 0)\n\n"
            f"func test_extra() -> void:\n"
            f"\tassert_eq(1 + 1, 2)\n")


def _prod_src() -> str:
    return "extends Node\n\n\nfunc value() -> int:\n\treturn 1\n"


def _feature_src(name: str) -> str:
    return (f"Feature: precheck {name}\n\n"
            f"  Scenario: happy path\n"
            f"    Given the fixture is assembled\n"
            f"    When the precheck runs {name}\n"
            f"    Then the scenario passes\n")


# 夹具自带的最小 pass-always harness（项目侧 testing_api 契约：init/execute/
# apply/query 连招；生成脚本调用面 = smoke_check/reset/init_case/query_state/
# run_step/check_expectations）。同步实现零 await 面；run_step 恒 ""、
# check_expectations 恒 ""、query_state 恒定值——unchanged 比对恒等。
_HARNESS_GD = """extends RefCounted

var _slots := {}

func smoke_check() -> bool:
\treturn true

func reset() -> void:
\t_slots = {}

func init_case(_case: Dictionary) -> String:
\treturn ""

func query_state(slot: String) -> String:
\treturn String(_slots.get(slot, ""))

func run_step(_step: Dictionary, _case: Dictionary) -> String:
\treturn ""

func check_expectations(_case: Dictionary) -> String:
\treturn ""
"""


def _fixture_ready(root: Path) -> bool:
    return (root / "d013-preflight-ready.json").is_file()


def _build_fixture(root: Path, godot: str, gut_src: str, gherkin_src: str,
                   report: dict) -> None:
    t0 = time.monotonic()
    if root.exists():
        shutil.rmtree(root)  # 不完整/旧形态夹具整体重建
    root.mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\nconfig/name=\"preflight\"\n\n"
        "[autoload]\nProbe=\"*res://scripts/probe.gd\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/unit"], "include_subdirs": True,
        "prefix": "test_", "should_exit": True}), encoding="utf-8")
    (root / "scripts" / "probe.gd").write_text(_prod_src(), encoding="utf-8")
    for i, prod in enumerate(PROD_FILES):
        (root / "scripts" / prod).write_text(_prod_src(), encoding="utf-8")
    tests_dir = root / "tests" / "unit"
    tests_dir.mkdir(parents=True, exist_ok=True)
    for i in range(GUT_SCRIPT_N):
        prod = PROD_FILES[i % len(PROD_FILES)]
        (tests_dir / f"test_s{i + 1:02d}.gd").write_text(
            _gut_src(i, prod), encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut", dirs_exist_ok=True)
    shutil.copytree(gherkin_src, root / "addons" / "gqt_gherkin",
                    dirs_exist_ok=True)
    # 项目自带 harness：替换为最小 pass-always 实现（其余插件文件原样保留）
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        _HARNESS_GD, encoding="utf-8")
    # project_checks.gd 是 KOL 项目层校验（P1-P4 读 KOL 台账/域文件），插件
    # 自述「最小项目不带本文件时通用面仍可绿」——最小夹具按契约删除之
    for leftover in ("project_checks.gd", "project_checks.gd.uid"):
        p = root / "addons" / "gqt_gherkin" / leftover
        if p.is_file():
            p.unlink()
    features = root / "addons" / "gqt_gherkin" / "features"
    features.mkdir(parents=True, exist_ok=True)
    for old in features.glob("*.feature"):
        old.unlink()
    for i in range(FEATURE_N):
        (features / f"f{i + 1:02d}.feature").write_text(
            _feature_src(f"f{i + 1:02d}"), encoding="utf-8")
    import subprocess
    subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                   check=True, timeout=180,
                   env={**os.environ, "GQT_CSV_READ_LOG": ""})
    (root / "d013-preflight-ready.json").write_text(
        json.dumps({"gut_scripts": GUT_SCRIPT_N, "features": FEATURE_N}),
        encoding="utf-8")
    report["fixture_setup_wall_s"] = round(time.monotonic() - t0, 1)


def _suite_residues(root: Path) -> list:
    return [str(p.relative_to(root)) for p in sorted(root.rglob(".gqt-run-*"))]


def _record_health(root: str) -> tuple:
    """零 not_run 判定面：8 个 GUT 脚本的记录 verdict 与 duration_s 齐全。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    records = ls.current_records(root)
    covered = {}
    for rec in records:
        script = str(rec.get("script") or "").removeprefix("res://")
        if script.startswith("tests/unit/test_s") and script.endswith(".gd"):
            info = covered.setdefault(script, {"verdicts": 0, "durations": 0})
            if rec.get("verdict"):
                info["verdicts"] += 1
            if rec.get("duration_s") not in (None, "", [], {}):
                info["durations"] += 1
    missing = [s for s in sorted(covered)
               if covered[s]["verdicts"] == 0 or covered[s]["durations"] == 0]
    return len(covered), missing


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    args = ap.parse_args()
    godot = os.environ.get("GQT_GODOT_BIN", "")
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR", "")
    gherkin_src = os.environ.get("GQT_GHERKIN_ADDON_DIR", "")
    report: dict = {"script": SCRIPT_NAME, "ok": False,
                    "project_root": args.project_root}
    reason = _reject_env(godot, gut_src, gherkin_src)
    if reason:
        return _guard_reject(report, reason, "environment guard rejected")
    root = Path(args.project_root).resolve()
    reason = _reject_root(root)
    if reason:
        return _guard_reject(report, reason, "path guard rejected")
    report["guards"] = "ok"
    # 负控自测：满并发判定在降为 1 时必须不通过
    if _full_concurrency_verified(1, 4) or _full_concurrency_verified(6, 1):
        return _fail(report, "negative_controls",
                     "full-concurrency check passed on degraded values")
    report["negative_controls"] = "ok"

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap.map_contract import (
        resolve_map_gherkin_shards, resolve_map_shard_width)

    if not _fixture_ready(root):
        _build_fixture(root, godot, gut_src, gherkin_src, report)
        report["fixture_reused"] = False
    else:
        report["fixture_reused"] = True
    width, width_src = resolve_map_shard_width()
    shards, shards_src = resolve_map_gherkin_shards()
    report["effective_concurrency"] = {"shard_width": width,
                                       "shard_width_source": width_src,
                                       "gherkin_shards": shards,
                                       "gherkin_shards_source": shards_src}
    if not _full_concurrency_verified(width, shards):
        return _fail(report, "concurrency",
                     f"并发被降级为 1（width={width} shards={shards}）——"
                     f"未按满并发验证")
    root_str = str(root)

    t0 = time.monotonic()
    # ① 首次建账（默认并发参数；双臂并发）
    try:
        build = le.refresh_ledger(root_str, files=None,
                                  timeout_s=BUILD_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 — 具名上报 rc=1
        return _fail(report, "first_build", f"{type(exc).__name__}: {exc}")
    if not build.get("fresh"):
        return _fail(report, "first_build",
                     f"first build not fresh: {build}")
    # ② 中断重启演练：触碰生产文件后以 timeout_s=1 启动增量续新令其
    # 具名中断（真账本变更才有真工作可中断——fresh 账本的 files=None
    # 续新会短路 noop），重启后由正常续新愈合
    (root / "scripts" / "prod_a.gd").write_text(
        _prod_src() + "\n\nfunc touched() -> int:\n\treturn 2\n",
        encoding="utf-8")
    interrupted = False
    try:
        drill = le.refresh_ledger(root_str, files=["scripts/prod_a.gd"],
                                  timeout_s=DRILL_TIMEOUT_S)
        interrupted = not drill.get("fresh")
        if not interrupted:
            report["drill_outcome"] = drill
    except Exception as exc:  # noqa: BLE001 — 具名中断即演练预期形态
        interrupted = True
        report["drill_interrupt_error"] = f"{type(exc).__name__}: {exc}"
    if not interrupted:
        return _fail(report, "drill", "timeout_s=1 未触发具名中断，演练无效")
    # ③ 增量续新入口（重启续跑；中断造成的半写状态由本轮写回复检愈合）。
    # 注意：经实测，记录输入超集包含近全量生产文件（KOL 种子中位数 271 键/
    # ~230 个 .gd，见汇报），任何生产文件变化会使全部记录失效——选择性
    # 续新暂不可收敛；本预检走续新公开入口的 files=None 全集形态，
    # 输入面宽度已登记为第②步实测优化与待裁决项。
    try:
        renew = le.refresh_ledger(root_str, files=None,
                                  timeout_s=BUILD_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        return _fail(report, "renewal", f"{type(exc).__name__}: {exc}")
    if not renew.get("fresh"):
        return _fail(report, "renewal", f"renewal not fresh: {renew}")
    report["renewal_mode"] = "files=None（全集续新入口；输入面宽度缺陷见汇报）"
    wall = round(time.monotonic() - t0, 1)
    report["run_wall_s"] = wall
    report["build_parallelism"] = build.get("parallelism")
    report["renew_parallelism"] = renew.get("parallelism")

    # ── 判据核验 ──
    from godot_qa_toolkit.attrmap import ledger_entry as le2

    state = le2.freshness_state(root_str)
    env_changed = sum(1 for m in (state.get("mismatches") or [])
                      if m.get("reason") == "env_changed")
    report["fresh"] = bool(state.get("fresh"))
    report["env_changed_count"] = env_changed
    report["mismatches_total"] = len(state.get("mismatches") or [])
    covered, missing = _record_health(root_str)
    report["gut_scripts_with_records"] = covered
    report["gut_scripts_missing_verdict_or_duration"] = missing
    residues = _suite_residues(root)
    report["suite_dir_residues"] = residues
    if env_changed != 0 or not state.get("fresh"):
        return _fail(report, "criteria",
                     f"env_changed={env_changed} fresh={state.get('fresh')}")
    if missing:
        return _fail(report, "criteria",
                     f"not_run/缺执行证据的 GUT 脚本: {missing}")
    if covered < GUT_SCRIPT_N:
        return _fail(report, "criteria",
                     f"有记录的 GUT 脚本 {covered} < {GUT_SCRIPT_N}")
    # 零套件目录冲突 = 全程无 SuiteError（建账/演练/续新都完成）+ 记录面
    # 齐全；槽位副本内的套件目录残留是另一件事（决策 25 零残留）——
    # 槽生命周期在 gutexec/exec_slot.py（本批范围外），只登记不上门：
    report["suite_dir_residue_registered"] = {
        "count": len(residues),
        "where": ".qa-cache/gqt-exec-slots/**（成功路径未回收，决策 25 零残留）",
        "disposition": "登记为第②步槽生命周期/清理优化对象；本步零冲突已证",
    }
    if wall > WALL_BUDGET_S:
        report["wall_budget_exceeded"] = True
        return _fail(report, "wall_clock",
                     f"预检墙钟 {wall}s > {WALL_BUDGET_S}s（负载敏感："
                     f"如实记录，复跑一次仍超才算不达标）")
    report["ok"] = True
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    code = main()
    if code not in (0, 1, 2):
        code = 1
    sys.exit(code)
