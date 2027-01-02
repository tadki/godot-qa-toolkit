"""SEE-1738 CR-H2 / CR-H3 —— 常驻宿主每腿独立与冷通道证据门（真机用例）。

CR-H2：GUT 的报错跟踪器是进程级单例、GUT 从不清空；常驻宿主一个进程顺序跑
多条腿，前面位点的报错会让后面位点的测试被 GUT 自己判失败
（`should_test_fail_from_errors`），失败名差集因此假击杀。修法：腿起点清空
跟踪器（§SPEC-029(c) 保留项），GUT 判定只看本腿产生的报错。

CR-H3：冷通道目录选面的运行证据门必须先剥 ANSI 色码——GUT 的测试行带颜色
前缀、全绿时只打「N/N passed.」，未剥色时真实跑过的腿会被当成没有运行流。

夹具（最小工程，真 GUT）：`src/pricing.gd` 的 `price` 行（L5）变异后测试报错，
`unused_flag` 行（L10）的变异测试**执行不到**该位点、本该存活。

真机取证纪律：项目真拷贝在 pytest tmp（/tmp）下、HOME/XDG/TMPDIR 经
`engine_subprocess_env` 单源隔离、源仓只读；conftest 的快车道默认显式恢复生产默认。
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
    engine_import_project, require_gut_addon_src)
from tests.support.real_forms import (  # noqa: E402
    apply_env as _apply_env, isolated_env as _isolated_env)

PRICING_GD = (
    "extends RefCounted\n"
    "\n"
    "func price(tiers: Dictionary) -> float:\n"
    "\tvar row = tiers.get(\"q3\")\n"
    "\tif row == null or row.is_empty():\n"
    "\t\treturn 0.0\n"
    "\treturn float(row[\"mult\"])\n"
    "\n"
    "func unused_flag(a: int) -> bool:\n"
    "\treturn a == 0\n")

# 未处理变体（CR-H2）：报错不 handled → 前面腿的测试因报错失败；未修时同一 test_id
# 的累积报错让后面腿再判失败。
TEST_UNHANDLED = (
    "extends GutTest\n"
    "\n"
    "func test_missing_q3_yields_zero() -> void:\n"
    "\tvar pricer = load(\"res://src/pricing.gd\").new()\n"
    "\tvar v = pricer.price({\"q2\": {\"mult\": 2.0}})\n"
    "\tassert_eq(float(v), 0.0)\n")

def _make_project(tmp_path: Path, test_src: str) -> Path:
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
    (root / "src" / "pricing.gd").write_text(PRICING_GD, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_pricing.gd").write_text(test_src,
                                                    encoding="utf-8")
    return root


def _run_worker_mutation(root: Path, monkeypatch, tmp_path: Path,
                         tests_glob: str = "res://tests/test_pricing.gd",
                         cold: bool = False) -> tuple:
    env = _isolated_env(tmp_path)
    engine_import_project(root, godot_bin=env["GQT_GODOT_BIN"], env=env)
    _apply_env(monkeypatch, env)
    # conftest 快车道默认 → 恢复生产默认（归属映射 auto / 自动导入开 /
    # 判定基线默认），worker 路由随之生效。
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(ams.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    monkeypatch.delenv("GQT_MUTATION_WORKER", raising=False)
    # 最小夹具无 Gherkin addon 声明（schema/validator 缺席，臂必 invalid）；
    # 账本读门不豁免 invalid 臂的盘上 feature，故显式停用该臂对齐账本契约。
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    if cold:
        # CR-H3 冷通道形态：显式关断 worker 路由。
        monkeypatch.setenv("GQT_MUTATION_WORKER", "0")
    from godot_qa_toolkit.cli import main
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = main(["mutation", "src/pricing.gd",
                   "--project-root", str(root),
                   "--tests", tests_glob,
                   "--jobs", "1", "--timeout", "120"])
    return rc, json.loads(buf.getvalue()), err.getvalue()


def _assert_only_covered_sites_killed(payload: dict) -> None:
    s = payload.get("summary") or {}
    wc = s.get("worker_channel") or {}
    assert wc.get("route") == "worker", (
        "本用例必须走 worker 常驻通道（一个宿主顺序跑多条腿），"
        f"实际 route={wc.get('route')!r}")
    assert s.get("mutants") == 7, s
    assert s.get("killed") == 2, (
        f"只有 L5 的两条报错腿该被杀：{s.get('killed')}")
    assert s.get("survived") == 5, (
        "L10 五条「测试执行不到位点」的位点必须存活（修前被前面腿的报错假杀，"
        f"survived=0）：{s.get('survived')}")
    survs = [f for f in (payload.get("failures") or [])
             if f.get("verdict") == "survived"]
    assert len(survs) == 5, payload.get("failures")
    assert all(int(f.get("line") or 0) == 10 for f in survs), \
        f"存活的必须是 L10 位点，实际：{[f.get('line') for f in survs]}"


@pytest.mark.real_godot
def test_worker_leg_unhandled_error_does_not_leak(tmp_path, monkeypatch):
    """CR-H2：前面腿未处理的报错不得让后面腿的同一条测试再判失败。"""
    root = _make_project(tmp_path, TEST_UNHANDLED)
    _rc, payload, _err = _run_worker_mutation(root, monkeypatch, tmp_path)
    _assert_only_covered_sites_killed(payload)


@pytest.mark.real_godot
def test_cold_dir_selection_all_green_sites_survive(tmp_path, monkeypatch):
    """CR-H3（冷通道、目录选面）：测试全过的腿不得因 ANSI 色码被当成
    「没有运行流」判 run_error——GUT 的测试行带颜色前缀、全绿时只打
    「N/N passed.」。修前读数（基点/`3915663`/`a597efb` 同）：测试全过的
    腿全 `run_error: no GUT run stream evidence`（本夹具 7 条位点里 5 条
    run_error、2 条报错腿被杀）；修后 L10 五条测试执行不到位点的位点如实
    survived、只有 L5 两条报错腿被杀。"""
    root = _make_project(tmp_path, TEST_UNHANDLED)
    _rc, payload, _err = _run_worker_mutation(
        root, monkeypatch, tmp_path, tests_glob="res://tests/", cold=True)
    s = payload.get("summary") or {}
    assert s.get("run_errors", 0) == 0, (
        "测试确实跑过的腿不得判 run_error（证据门必须先剥 ANSI 再匹配）："
        f"run_errors={s.get('run_errors')}")
    assert s.get("killed") == 2 and s.get("survived") == 5, s
    survs = [f for f in (payload.get("failures") or [])
             if f.get("verdict") == "survived"]
    assert len(survs) == 5, payload.get("failures")
    assert all(int(f.get("line") or 0) == 10 for f in survs), \
        f"存活的必须是 L10 位点：{[f.get('line') for f in survs]}"
