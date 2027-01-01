"""SEE-1836-s3 目标56：哨兵二进制覆盖传播真机演练（Bazel real_godot）。

PATH 之外的哨兵包装脚本（记录 argv 后转调真引擎）分别在
``--godot-bin`` 与相对路径 ``GQT_GODOT_BIN`` 两通道下跑 GUT 臂与
Gherkin 腿，用哨兵调用记录证明覆盖值在真实派生链上生效，产出小夹具
报告 JSON（TEST_TMPDIR/sentinel-report.json）。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from tests.support.real_godot import (
    engine_import_project, require_gut_addon_src, require_real_godot)

_LOOP_GD = (
    "extends RefCounted\n"
    "\n"
    "func settle(n: int) -> int:\n"
    "\tvar m := n\n"
    "\twhile m > 0:\n"
    "\t\tm -= 1\n"
    "\treturn m\n")

_LOOP_TEST_GD = (
    "extends GutTest\n"
    "\n"
    "func test_settle_reaches_zero() -> void:\n"
    "\tvar p = load(\"res://src/loop.gd\").new()\n"
    "\tassert_eq(p.settle(3), 0)\n")

# 通过型 Gherkin 夹具（与 tests/real see1654 成功腿同款空实现 harness）
_PASSING_HARNESS_GD = (
    "extends RefCounted\n"
    "\n\n"
    "func smoke_check() -> bool:\n"
    "\treturn true\n"
    "\n\n"
    "func reset() -> void:\n"
    "\tpass\n"
    "\n\n"
    "func init_case(_case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func run_step(_step: Dictionary, _case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func check_expectations(_case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func query_state(_slot: String) -> String:\n"
    "\treturn \"\"\n"
)
_PASSING_FEATURE = (
    "Feature: F\n"
    "  Scenario Outline: s\n"
    "    Then hp is <left>\n"
    "    # types: <hp>:int, <left>:numeric\n"
    "    Examples:\n"
    "      | hp | left |\n"
    "      | 7  | 7    |\n"
)


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut",
                    dirs_exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        f"config/name=\"{root.name}\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests"], "include_subdirs": True,
         "should_exit": True}) + "\n", encoding="utf-8")
    # Gherkin 腿最小合法夹具（schema/harness/validator/plugin + 通过型
    # feature——harness 空实现即绿，与 tests/real see1654 成功腿同款）
    from tests.unit.attribution_fixtures import install_recipe
    install_recipe(root)
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        _PASSING_HARNESS_GD, encoding="utf-8")
    (root / "addons" / "gqt_gherkin" / "features" / "demo.feature").write_text(
        _PASSING_FEATURE, encoding="utf-8")
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "loop.gd").write_text(_LOOP_GD, encoding="utf-8")
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "test_loop.gd").write_text(_LOOP_TEST_GD,
                                                 encoding="utf-8")
    return root


def _make_sentinel(tmp_path: Path, real: str) -> "tuple[Path, Path]":
    """PATH 外哨兵：记录 argv 后转调真引擎（真引擎来自
    @godot_engine runfiles 经 GQT_GODOT_BIN，沙箱内自带）。"""
    argv_log = tmp_path / "sentinel-argv.log"
    sentinel = tmp_path / "sentinel" / "godot"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> \"{argv_log}\"\n"
        f"exec \"{real}\" \"$@\"\n", encoding="utf-8")
    sentinel.chmod(0o755)
    return sentinel, argv_log


def _argv_count(log: Path) -> int:
    if not log.is_file():
        return 0
    return len([ln for ln in log.read_text(encoding="utf-8").splitlines()
                if ln.strip()])


def _run_cli(monkeypatch, argv: "list[str]") -> "tuple[int, str]":
    from godot_qa_toolkit.cli import main
    import contextlib
    import io
    monkeypatch.setattr(sys, "argv", ["gqt"] + argv)
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, buf.getvalue()[-600:]


@pytest.mark.real_godot
def test_sentinel_covers_both_channels_both_arms(tmp_path, monkeypatch,
                                                 record_property):
    """--godot-bin 与相对路径 GQT_GODOT_BIN 两通道 × GUT/Gherkin 两臂：
    哨兵调用记录证明覆盖值在真实派生链生效。"""
    root = _make_project(tmp_path)
    real = require_real_godot()
    engine_import_project(root, godot_bin=real,
                          env={"GQT_GODOT_BIN": real})
    sentinel, argv_log = _make_sentinel(tmp_path, real)
    report: dict = {"channels": []}

    # ── 通道 A：--godot-bin 指向哨兵（绝对路径） ──
    # 按臂断言：每臂「调用前计数 → 跑该臂 → 计数增长」——合计增长发现
    # 不了单臂漏传播（另一臂拉高合计、漏传播臂回退沙箱 env 的真引擎
    # 依旧 exit 0），只有逐臂计数能钉住。
    n0 = _argv_count(argv_log)
    rc_gut, out_gut = _run_cli(monkeypatch, [
        "gut", "run", "--project-root", str(root), "--jobs", "1",
        "--godot-bin", str(sentinel)])
    n_gut = _argv_count(argv_log)
    report_gut_calls = n_gut - n0
    rc_cmp, out_cmp = _run_cli(monkeypatch, [
        "gherkin", "compile",
        str(root / "addons" / "gqt_gherkin" / "features" / "demo.feature"),
        "--project-root", str(root), "--write"])
    assert rc_cmp == 0, f"gherkin compile 必须 exit 0: {out_cmp}"
    n1 = _argv_count(argv_log)
    rc_ghk, out_ghk = _run_cli(monkeypatch, [
        "gherkin", "run", "--project-root", str(root), "--key", "demo",
        "--godot-bin", str(sentinel)])
    n2 = _argv_count(argv_log)
    report_ghk_calls = n2 - n1
    report["channels"].append({
        "channel": "--godot-bin", "sentinel": str(sentinel),
        "gut_argv_calls": report_gut_calls,
        "gherkin_argv_calls": report_ghk_calls,
        "rc_gut": rc_gut, "rc_gherkin": rc_ghk})
    assert rc_gut == 0, f"GUT 臂（--godot-bin 哨兵）必须 exit 0: {out_gut}"
    assert rc_ghk == 0, f"Gherkin 腿（--godot-bin 哨兵）必须 exit 0: {out_ghk}"
    assert report_gut_calls > 0, \
        "GUT 臂哨兵调用必须增长（--godot-bin 通道真实拉起）"
    assert report_ghk_calls > 0, \
        "Gherkin 腿哨兵调用必须增长（--godot-bin 通道真实拉起）"

    # ── 通道 B：相对路径 GQT_GODOT_BIN（入口解析门按项目根入槽） ──
    rel = "sent-rel/bin/godot"
    (root / "sent-rel" / "bin").mkdir(parents=True)
    shutil.copy(sentinel, root / rel)
    os.chmod(root / rel, 0o755)
    monkeypatch.setenv("GQT_GODOT_BIN", rel)
    from godot_qa_toolkit.gutexec import godot_bin_slot
    godot_bin_slot.reset_godot_bin()

    # 公开 seam spy：入口门经 set_godot_bin 注入解析后的绝对路径——
    # 直接观察生产 CLI（cli.main）内部的解析结果，不走私有门函数。
    seen: dict = {}
    _orig_set = godot_bin_slot.set_godot_bin

    def _spy_set(value):
        seen["resolved"] = value
        _orig_set(value)

    monkeypatch.setattr(godot_bin_slot, "set_godot_bin", _spy_set)

    n2 = _argv_count(argv_log)
    rc_gut_b, out_gut_b = _run_cli(monkeypatch, [
        "gut", "run", "--project-root", str(root), "--jobs", "1"])
    n_gut_b = _argv_count(argv_log)
    report_gut_calls_b = n_gut_b - n2
    rc_ghk_b, out_ghk_b = _run_cli(monkeypatch, [
        "gherkin", "run", "--project-root", str(root), "--key", "demo"])
    n3 = _argv_count(argv_log)
    report_ghk_calls_b = n3 - n_gut_b
    resolved = seen.get("resolved")
    assert resolved == str(root / rel), \
        f"入口门必须把相对路径解析为哨兵绝对路径: {resolved}"
    godot_bin_slot.reset_godot_bin()
    report["channels"].append({
        "channel": "relative GQT_GODOT_BIN",
        "resolved": resolved,
        "gut_argv_calls": report_gut_calls_b,
        "gherkin_argv_calls": report_ghk_calls_b,
        "rc_gut": rc_gut_b, "rc_gherkin": rc_ghk_b})
    assert rc_gut_b == 0, f"GUT 臂（相对 env 哨兵）必须 exit 0: {out_gut_b}"
    assert rc_ghk_b == 0, \
        f"Gherkin 腿（相对 env 哨兵）必须 exit 0: {out_ghk_b}"
    assert report_gut_calls_b > 0, \
        "GUT 臂哨兵调用必须增长（相对 env 通道真实拉起）"
    assert report_ghk_calls_b > 0, \
        "Gherkin 腿哨兵调用必须增长（相对 env 通道真实拉起）"

    report["argv_total"] = n3
    # 报告以 junit property 落 test.xml（bazel testlogs 保留 test.xml；
    # 通过用例的 tmp 产物会被 retention 清掉，property 是可靠出口）。
    record_property("sentinel_report", json.dumps(report,
                                                  ensure_ascii=False))
