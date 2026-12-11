"""SEE-1738 §SPEC-002 —— 真机回归：非空的报错面在一次真实的增量续新
之后，原有的预期报错条目仍在。

真 GUT：用例里声明一条已处理的报错（空引用调用 → GUT tracker 记录后置
handled），全量建图后 `arms.gut_full.gut_errors` 非空；随后在**声明那条
报错的测试脚本**末尾追加一个无关测试（改测试选面 → 该脚本被真实重跑 →
增量续新）——续新后报错面仍是字典、原有的预期报错条目仍在、图里没有
`gut_errors: null`。

这是回归护栏（`d31b282` 已成立的部分不回退）：本腿 sink 在场时记录进面，
两侧树都应绿。真机取证纪律沿用 SEE-1733 ①f：项目真拷贝在 pytest tmp
（/tmp）下、HOME/XDG/TMPDIR 经 `engine_subprocess_env` 单源隔离、源仓
只读；conftest 的快车道默认（归属映射关 / 判定基线回 cold / 零自动导入）
对本用例显式恢复生产默认。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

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
    "\treturn float(row[\"mult\"])\n")

NORMAL_TEST_GD = (
    "extends GutTest\n"
    "\n"
    "func test_missing_q3_yields_zero_without_crash() -> void:\n"
    "\tvar pricer = load(\"res://src/pricing.gd\").new()\n"
    "\tvar v = pricer.price({\"q2\": {\"mult\": 2.0}})\n"
    "\tassert_eq(float(v), 0.0)\n")

# 声明的已处理报错：正确实现下也稳定触发（`push_error` 被 tracker 的
# `_log_error` 捕获），置 handled 后不把测试判红——全量建图报错面非空。
DECLARED_ERROR_TEST_GD = (
    "extends GutTest\n"
    "\n"
    "func test_declared_handled_error() -> void:\n"
    "\tvar et = load(\"res://addons/gut/utils.gd\").get_error_tracker()\n"
    "\tpush_error(\"declared handled error\")\n"
    "\tfor tid in et.errors.items.keys():\n"
    "\t\tfor e in et.errors.items[tid]:\n"
    "\t\t\te.handled = true\n"
    "\tassert_true(true)\n")

# 续新触发器：追加在**声明报错的脚本**末尾——改测试选面 → 该脚本被真实
# 重跑（报错在 `test_declared_handled_error` 内，行号不变、归一化稳定）。
APPENDED_TEST_GD = (
    "\n"
    "func test_appended_unrelated() -> void:\n"
    "\tvar pricer = load(\"res://src/pricing.gd\").new()\n"
    "\tassert_eq(pricer.price({\"q3\": {\"mult\": 2.0}}), 2.0)\n")

DECLARED_SCRIPT = "res://tests/test_declared_error.gd"


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut",
                    dirs_exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        f"config/name=\"{root.name}\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        json.dumps({"dirs": ["res://tests"], "include_subdirs": True,
                    "should_exit": True}) + "\n", encoding="utf-8")
    # recipe 的严格单根要求 gqt_gherkin 面在场（最小桩过 recipe 校验，
    # 本用例只消费 GUT 臂）。
    gk = root / "addons" / "gqt_gherkin"
    (gk / "features").mkdir(parents=True)
    (gk / "features" / "probe.feature").write_text(
        "Feature: probe\n  Scenario: trivial\n    Given nothing\n",
        encoding="utf-8")
    (gk / "harness.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "pricing.gd").write_text(PRICING_GD, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_pricing.gd").write_text(NORMAL_TEST_GD,
                                                    encoding="utf-8")
    (root / "tests" / "test_declared_error.gd").write_text(
        DECLARED_ERROR_TEST_GD, encoding="utf-8")
    return root


def _map_gut_errors(root: Path) -> tuple:
    doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                     .read_text(encoding="utf-8"))
    arm = (doc.get("arms") or {}).get("gut_full") or {}
    return ("gut_errors" in arm, arm.get("gut_errors", "<absent>"))


@pytest.mark.real_godot
def test_increment_renewal_keeps_expected_error_entries(tmp_path,
                                                        monkeypatch):
    root = _make_project(tmp_path)
    env = _isolated_env(tmp_path)
    godot_bin = env["GQT_GODOT_BIN"]
    engine_import_project(root, godot_bin=godot_bin, env=env)
    _apply_env(monkeypatch, env)
    # conftest 快车道默认 → 恢复生产默认。
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(truth_select.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    from godot_qa_toolkit.cli import main

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["measure", "map-update", "--project-root", str(root),
              "--timeout", "240"])
    present, value = _map_gut_errors(root)
    assert present and isinstance(value, dict) and value, \
        f"全量建图后的报错面必须是非空字典：present={present} value={value!r}"
    declared = [ident for ident in value
                if "test_declared_handled_error" in ident]
    assert declared, f"全量建图必须记到声明的已处理报错：{sorted(value)}"
    ident = declared[0]
    before_keys = list(value[ident])
    assert before_keys, f"声明报错的身份必须有归一化键：{ident} -> {value[ident]!r}"

    # 在声明报错的同一脚本末尾追加无关测试 → 测试选面变 → 该脚本被重跑。
    script = root / "tests" / "test_declared_error.gd"
    script.write_text(script.read_text(encoding="utf-8") + APPENDED_TEST_GD,
                      encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["measure", "map-update", "--project-root", str(root),
              "--timeout", "240"])
    present2, value2 = _map_gut_errors(root)
    assert present2 and isinstance(value2, dict), \
        f"增量续新后报错面必须是字典（不得为 null/键缺席）：{value2!r}"
    # R-9：钉住第二次 map-update 真的续新成功（修前没跑成时地图原样
    # 不动、用例照样绿）。该夹具下 rc=1 来自 gherkin 桩臂的既定披露
    # （invalid_arm=gherkin），要钉的是报告里的 mode/map_updated，
    # 不是退出码。
    payload2 = json.loads(buf.getvalue())
    summary2 = payload2.get("summary") or {}
    assert summary2.get("mode") == "increment", \
        f"第二次 map-update 必须走增量续新（R-9，summary.mode）：{summary2}"
    assert summary2.get("map_updated") is True, \
        f"增量续新必须真的更新了地图（summary.map_updated）：{summary2}"
    assert summary2.get("already_fresh") is False, \
        f"本次必须有真实动作（already_fresh=false）：{summary2}"
    assert ident in value2, (
        "续新后原有的预期报错身份必须仍在："
        f"{ident} not in {sorted(value2)}")
    assert value2[ident] == before_keys, (
        "续新后原有的预期报错条目必须仍在（重跑脚本重新产出同一归一化"
        f"键）：before={before_keys!r} after={value2[ident]!r}")
