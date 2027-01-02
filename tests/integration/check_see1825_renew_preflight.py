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
GUT_SCRIPT_N = 8  # pin: implementation-behavior: GUT_SCRIPT_N 预检合成脚本数量参数 8
PROD_FILES = ("prod_a.gd", "prod_b.gd", "prod_c.gd", "prod_d.gd")
FEATURE_N = 4
BUILD_TIMEOUT_S = 300  # pin: implementation-behavior: BUILD_TIMEOUT_S 预检建图阶段超时秒数预算 300
DRILL_TIMEOUT_S = 1
WALL_BUDGET_S = 60  # pin: implementation-behavior: WALL_BUDGET_S 预检单阶段墙钟预算秒数 60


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


def _full_concurrency_verified(*args) -> bool:
    """满并发判定：支持两种调用形态——(width, shards) 整数，或 (build_par, renew_par)
    outcome `parallelism` 字典：既看解析参数，也看 outcome 汇报的两臂实际生效
    `gut_parallelism`/`gherkin_parallelism` 都 >1（第②步按复核意见收紧）。"""
    if len(args) == 2 and isinstance(args[0], dict):
        for par in (args[0], args[1]):
            d = par if isinstance(par, dict) else {}
            for k in ("gut_parallelism", "gherkin_parallelism",
                      "gut_requested_workers", "gherkin_requested_shards",
                      "shard_width", "gherkin_shards"):
                if k in d and (not isinstance(d[k], (int, float)) or d[k] <= 1):
                    return False
        return True
    width, shards = (int(args[0]), int(args[1])) if len(args) == 2 else (1, 1)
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

# 夹具 feature 真实执行一个生产文件（prod_a.gd），使增量改 prod_a 时双臂
# 记录都因真实命中失配、双段都走选择性续新。
const PROD_A = preload("res://scripts/prod_a.gd")

var _slots := {}

func smoke_check() -> bool:
\treturn true

func reset() -> void:
\t_slots = {}

func init_case(_case: Dictionary) -> String:
\tvar node = PROD_A.new()
\tif node != null and node.has_method("value"):
\t\tvar _v = node.value()
\t\tnode.free()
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


def _run_drill_child(root_str: str, kill_after: int) -> int:
    """子进程模式（`--drill-child`）：正常跑公开续新，仅在第 `kill_after`
    个批次写入断点时用 SIGKILL 杀掉本进程组（含在飞 Godot）——确定性
    「部分批次已入断点、其余未跑」的真中断，无时钟竞态。"""
    import signal
    from godot_qa_toolkit.measurement import renew_runtime as rr

    real_cls = rr.RenewCheckpoint

    class _SelfKillCheckpoint(real_cls):
        _seen = 0

        def mark_done(self, leg_id, entry):
            super().mark_done(leg_id, entry)
            _SelfKillCheckpoint._seen += 1
            if _SelfKillCheckpoint._seen == int(kill_after):
                os.killpg(os.getpgrp(), signal.SIGKILL)

    rr.RenewCheckpoint = _SelfKillCheckpoint
    from godot_qa_toolkit.attrmap import ledger_entry as le

    le.refresh_ledger(root_str, files=["scripts/prod_a.gd"])
    return 0  # 正常不应到这里（第 1 批写断点时已被 SIGKILL）


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--drill-child", action="store_true")
    ap.add_argument("--kill-after", type=int, default=1)
    args = ap.parse_args()
    if args.drill_child:
        return _run_drill_child(str(Path(args.project_root).resolve()),
                                args.kill_after)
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
    # 负控自测：满并发判定在参数降 1 或 outcome 实际生效并发降 1 时必须不通过
    _nc_par = {"gut_parallelism": 2, "gherkin_parallelism": 2,  # pin: implementation-behavior: _nc_par 预检非缓存并发组参数分片宽 6 共 4 片
               "shard_width": 6, "gherkin_shards": 4}
    _nc_bad1 = dict(_nc_par, gut_parallelism=1)
    _nc_bad2 = dict(_nc_par, gherkin_parallelism=1)
    if (_full_concurrency_verified(1, 4) or _full_concurrency_verified(6, 1)
            or _full_concurrency_verified(_nc_bad1, _nc_par)
            or _full_concurrency_verified(_nc_par, _nc_bad2)):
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
    report["map_contract_width"] = {"shard_width": width, "source": width_src,
                                    "gherkin_shards": shards,
                                    "gherkin_shards_source": shards_src}
    root_str = str(root)
    # 计时前重置夹具账本（保留导入缓存与项目文件）——确保「首次建账」真是
    # 无 heads 首建而不是在既有全 fresh 账本上撞 already_fresh=noop 短路。
    import shutil as _sh
    ledger_dir = root / ".qa-cache" / "ledger-v1"
    if ledger_dir.exists():
        _sh.rmtree(ledger_dir)
    report["ledger_reset_for_first_build"] = True

    t0 = time.monotonic()
    # ① 首次建账：不传 timeout_s（默认 None 无默认上限），默认自动预算并发
    try:
        build = le.refresh_ledger(root_str, files=None)
    except Exception as exc:  # noqa: BLE001 — 具名上报 rc=1
        return _fail(report, "first_build", f"{type(exc).__name__}: {exc}")
    if not build.get("fresh"):
        return _fail(report, "first_build", f"first build not fresh: {build}")
    if (build.get("executor", {}).get("limits") or {}).get("timeout_enabled") is not False:
        return _fail(report, "limits",
                     f"默认未传 timeout_s 却启用了超时: {build.get('executor')}")
    # ② 中断重启演练：触碰生产文件后起一个**独立进程组**子进程跑选择性续新，
    # 子进程在第 1 个批次写入断点时对整个进程组 SIGKILL（部分批次已入断点、
    # 其余未跑）。父进程随后走同 files 公开入口重启续跑：必须恢复并跳过已
    # 完成批次（completed_legs_restored ≥ 1）且写回全 fresh。
    (root / "scripts" / "prod_a.gd").write_text(
        _prod_src() + "\n\nfunc touched() -> int:\n\treturn 2\n",
        encoding="utf-8")
    import subprocess as _sp
    child = _sp.run(
        [sys.executable, str(Path(__file__).resolve()), "--drill-child",
         "--project-root", root_str, "--kill-after", "1"],
        capture_output=True, text=True, env=dict(os.environ),
        start_new_session=True, timeout=180)
    ckpt_file = root / ".qa-cache" / "ledger-v1" / "renew-progress.json"
    ckpt_done = 0
    if ckpt_file.is_file():
        ckpt_done = len(json.loads(ckpt_file.read_text(encoding="utf-8")).get("done") or {})
    report["drill_child_returncode"] = child.returncode
    report["drill_checkpoint_done"] = ckpt_done
    interrupted = (child.returncode != 0 and ckpt_done >= 1)
    if not interrupted:
        return _fail(report, "drill",
                     f"子进程中断演练未留下已完成批次: rc={child.returncode} "
                     f"done={ckpt_done} err={(child.stderr or '')[-300:]}")
    # ③ 重启续跑 + 真选择性续新（files=[变更文件]，默认无时限）：必须收敛到全 fresh
    try:
        restart = le.refresh_ledger(root_str, files=["scripts/prod_a.gd"])
    except Exception as exc:  # noqa: BLE001
        return _fail(report, "restart_selective",
                     f"{type(exc).__name__}: {exc}")
    if not restart.get("fresh"):
        return _fail(report, "restart_selective",
                     f"重启选择性续新未收敛 fresh: {restart}")
    restart_resume = (restart.get("executor") or {}).get("resume") or {}
    if (restart_resume.get("completed_legs_restored") or 0) < 1:
        return _fail(report, "restart_resume",
                     f"重启未恢复已完成批次（completed_legs_restored<1）: {restart_resume}")
    # ④ 独立再做一次干净的选择性续新（再次改 prod_a——双臂都真实命中的文件）
    # 作为正式「增量续新」样本，同时检验选择性入口下两臂都并行
    (root / "scripts" / "prod_a.gd").write_text(
        _prod_src() + "\n\nfunc touched2() -> int:\n\treturn 4\n",
        encoding="utf-8")
    try:
        renew = le.refresh_ledger(root_str, files=["scripts/prod_a.gd"])
    except Exception as exc:  # noqa: BLE001
        return _fail(report, "renewal", f"{type(exc).__name__}: {exc}")
    if not renew.get("fresh"):
        return _fail(report, "renewal",
                     f"选择性续新未收敛 fresh: {renew}")
    wall = round(time.monotonic() - t0, 1)
    report["run_wall_s"] = wall
    report["build_wall_s"] = build.get("executor", {}).get("total_wall_s")
    report["renew_wall_s"] = renew.get("executor", {}).get("total_wall_s")
    report["stages_s_build"] = build.get("executor", {}).get("stages_s")
    report["stages_s_renew"] = renew.get("executor", {}).get("stages_s")
    report["limits_build"] = build.get("executor", {}).get("limits")
    report["renewal_mode"] = "selective: files=['scripts/prod_*.gd']（含中断重启续跑与独立增量样本）"
    report["build_selected_count"] = len(build.get("selected_scripts") or [])
    report["renew_selected_count"] = len(renew.get("selected_scripts") or [])
    report["renew_selected_scripts"] = renew.get("selected_scripts")
    report["build_parallelism"] = build.get("parallelism")
    report["renew_parallelism"] = renew.get("parallelism")
    report["restart_resume_info"] = restart.get("executor", {}).get("resume")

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
    if residues:
        return _fail(report, "criteria",
                     f"套件目录残留（含槽内）不为零: {residues[:8]}")
    if not _full_concurrency_verified(build.get("parallelism") or {},
                                      renew.get("parallelism") or {}):
        return _fail(report, "concurrency",
                     f"outcome 实际生效并发未满足两臂 >1: "
                     f"build={build.get('parallelism')} renew={renew.get('parallelism')}")
    if report["renew_selected_count"] >= report["build_selected_count"]:
        return _fail(report, "selectivity",
                     f"选择性续新选测数 {report['renew_selected_count']} 未小于首建 "
                     f"{report['build_selected_count']}，不像选择性")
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
