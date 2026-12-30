"""SEE-1738 §SPEC-023 —— 卡住判定与击杀口径（真机用例，冷直驱形态）。

Owner 2026-12-12 裁决：基线测试通过的位点，变异体下两次未被判成瞬时的
卡住就是被改坏了，判击杀（计入 killed 与击杀率、满足 ok），理由具名
「变异体导致不终止」；报告给出单列计数、位点清单与卡住登记表。

夹具（最小工程，真 GUT）：`src/loop.gd` 的 `settle` 循环条件 `m > 0 and
m != 100`——`and→or` 变异后 `m != 100` 恒真、m 一路递减为负、循环永不
终止（宿主等待到点报 host_hung）；同轮复核再次卡住 → 判击杀。

修前读数（`c896783` 导出树）：该位点落 `timeout` 档（`timeout` 计数 1、
不判击杀）；交付头：`nontermination_killed=1`、位点在 `nontermination_sites`、
`hang_events` 登记表在场（通道 cold、progress、等待上限与来源、结局）。
真机取证纪律：项目真拷贝在 pytest tmp（/tmp）下、HOME/XDG/TMPDIR 经
`engine_subprocess_env` 单源隔离、源仓只读；conftest 快车道默认显式恢复
生产默认；宿主等待上限经 `GQT_MUTATION_HOST_WAIT_MS` 压到 15 秒以控制
用例时长（登记表的 wait_cap_ms/来源如实记录该形态）。
"""


from __future__ import annotations

import contextlib  # gazelle:include_dep //:cli_subproc_py_info
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


from tests.support.real_godot import (  # noqa: E402
    engine_import_project, engine_subprocess_env, require_gut_addon_src,
    require_real_godot)

LOOP_GD = (
    "extends RefCounted\n"
    "\n"
    "func settle(n: int) -> int:\n"
    "\tvar m := n\n"
    "\twhile m > 0 and m != 100:\n"
    "\t\tm -= 1\n"
    "\t\tawait Engine.get_main_loop().process_frame\n"
    "\treturn m\n")

LOOP_TEST_GD = (
    "extends GutTest\n"
    "\n"
    "func test_settle_reaches_zero() -> void:\n"
    "\tvar p = load(\"res://src/loop.gd\").new()\n"
    "\tassert_eq(await p.settle(3), 0)\n")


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
    gk = root / "addons" / "gqt_gherkin"
    (gk / "features").mkdir(parents=True)
    (gk / "features" / "probe.feature").write_text(
        "Feature: probe\n  Scenario: trivial\n    Given nothing\n",
        encoding="utf-8")
    (gk / "harness.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "loop.gd").write_text(LOOP_GD, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_loop.gd").write_text(LOOP_TEST_GD,
                                                 encoding="utf-8")
    return root


@pytest.mark.real_godot
def test_double_hang_kills_with_registry(tmp_path, monkeypatch):
    """§SPEC-023(a)/(c)：同一位点两次未被判成瞬时的卡住 → 判击杀，
    理由具名；报告单列计数、位点清单与卡住登记表。"""
    root = _make_project(tmp_path)
    env = engine_subprocess_env(home_root=str(tmp_path / "isol"),
                                godot_bin=require_real_godot())
    engine_import_project(root, godot_bin=env["GQT_GODOT_BIN"], env=env)
    for key in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                "TMPDIR", "GQT_GODOT_BIN"):
        if key in env:
            monkeypatch.setenv(key, env[key])
    # conftest 快车道默认 → 恢复生产默认；冷直驱 + 宿主等待压到 15 秒。
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(ams.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    monkeypatch.delenv("GQT_MUTATION_WORKER", raising=False)
    # 最小夹具无 Gherkin addon 声明（schema/validator 缺席，臂必 invalid）；
    # 账本读门不豁免 invalid 臂的盘上 feature，故显式停用该臂对齐账本契约。
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    monkeypatch.setenv("GQT_MUTATION_HOST_WAIT_MS", "15000")
    from godot_qa_toolkit.cli import main
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = main(["mutation", "src/loop.gd", "--project-root", str(root),
                   "--tests", "res://tests/test_loop.gd", "--jobs", "1",
                   "--timeout", "60"])
    payload = json.loads(buf.getvalue())
    s = payload.get("summary") or {}
    assert s.get("nontermination_killed", 0) >= 1, (
        f"两次卡住的位点必须判击杀（修前落 timeout 档）：{s}")
    assert s.get("timeout", 0) == 0, (
        "卡住不再落 timeout 档（两次未被判成瞬时即击杀）")
    sites = s.get("nontermination_sites") or []
    assert sites, "位点清单必须在场"
    events = s.get("hang_events") or []
    assert len(events) >= 2, f"卡住登记表必须记到两次卡住：{events}"
    for ev in events:
        assert ev.get("channel") == "cold"
        assert ev.get("selection") in ("scripts", "dir")
        assert ev.get("run"), "登记行带运行号"
        assert ev.get("site") and ev.get("ordinal") and ev.get("at")
        assert ev.get("wait_cap_ms") == 15000, ev
        assert ev.get("wait_source") == "env", ev
        assert ev.get("waited_ms"), ev
    confirmed = [ev for ev in events if ev.get("outcome") == "confirmed"]
    assert confirmed, f"判击杀后登记行的结局为 confirmed：{events}"
    assert "non-termination" in json.dumps(payload), (
        "理由具名「变异体导致不终止」；"
        f"stderr 尾：{err.getvalue()[-300:]}")
