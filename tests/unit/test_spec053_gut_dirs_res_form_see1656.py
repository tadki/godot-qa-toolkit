"""SEE-1656 §SPEC-053（QA-R11 HIGH-1）：gutconfig dirs 形态归一。

- dirs 为裸形态（如 `"tests"`、`"tests/unit/"`）时，recipe 的
  `gut_face.dirs` 归一为完整 `res://` 路径——`-gdir` 的全部三处消费
  （增量重跑 `execute_rerun_scripts`、全量臂分片 `_arm_plans`、懒基线
  `gutconfig_face_args`）单源继承 → GUT 9.6.0 的脚本横幅跟随 `-gdir`
  形态 → 执行证据（脚本头）、失败对、地图身份一律 `res://`（决策 16）。
  「跑成了且通过」按 ran 处理、续新成功；「跑成了但失败」逐名记红；
  没跑成三形态照常作废、修好后自动重做成功。
- `res://` 形态（KOL）输入逐字节不变（决策 9）——归一对已带 `res://`
  的条目是恒等变换。
- 真机段用裸形态 gutconfig 的真实文件系统布局与真实 GUT 运行流（决策
  19）；filler 稀释重跑面比例，避免小夹具被全量回退遮蔽增量路径
  （QA-R11 L-A4）。
"""


from __future__ import annotations

import pytest

import json
from pathlib import Path

MAP_REL = ".qa-cache/attribution-map.json"
BARE_CONFIG = {
    "dirs": ["tests"],
    "include_subdirs": True,
    "prefix": "test_",
}


def _bare_project(tmp_path):
    """裸形态 gutconfig 的夹具项目（`map_contract_fixtures` 派生：install_
    recipe 写 res:// 配置后覆写为裸形态——全链合法、建图成功的真实布局）。"""
    import json as _json

    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path)
    cfg = proj / ".gutconfig.json"
    cfg.write_text(_json.dumps(BARE_CONFIG), encoding="utf-8")
    doc = _fresh_doc(proj)
    return proj, doc


def _injected_recipe(proj):
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    return inject_toolchain(proj, dict(recipe))


# ─────────────────── 归一单源：recipe gut_face.dirs ───────────────────

def test_spec053_recipe_normalizes_bare_dirs(tmp_path):
    """裸形态 dirs → recipe `gut_face.dirs` = 完整 `res://` 形态；
    `gutconfig_raw` 保留原文（hash 锚不变）。"""
    proj, _doc = _bare_project(tmp_path)
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    gut = recipe["gut_face"]
    assert gut["dirs"] == ["res://tests"], gut["dirs"]
    assert gut["gutconfig_raw"]["dirs"] == ["tests"], gut["gutconfig_raw"]


def test_spec053_recipe_res_form_identity(tmp_path):
    """`res://` 形态输入是恒等变换（KOL 形态逐字节不变，决策 9）：
    trailing slash 与多目录原样保留。"""
    import json as _json

    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project
    from godot_qa_toolkit.measurement.recipe import build_recipe

    proj = _make_project(tmp_path)
    (proj / ".gutconfig.json").write_text(_json.dumps({
        "dirs": ["res://tests/unit/", "res://tests/integration"],
        "include_subdirs": True, "prefix": "test_"}), encoding="utf-8")
    recipe, error = build_recipe(proj)
    assert error is None, error
    assert recipe["gut_face"]["dirs"] == \
        ["res://tests/unit/", "res://tests/integration"], \
        recipe["gut_face"]["dirs"]


# ─────────────── 三处 -gdir 消费点单源继承（res:// 出场） ───────────────

def test_spec053_rerun_args_carry_res_form(tmp_path):
    """增量重跑 `-gdir` 从 recipe 继承归一形态（`fc5c6e5`→`d7a47ce` 上
    是裸 `-gdir=tests` → 横幅相对形态 → 执行头空集 → 误判没跑成）。"""
    import godot_qa_toolkit.measurement.increment_runner as ir

    proj, _doc = _bare_project(tmp_path)
    recipe = _injected_recipe(proj)
    captured: list[list[str]] = []

    class _R:
        returncode = 0
        stdout = ""
        stderr = ""

    def _fake_run_one(root, args, timeout_s, env=None, gate_root=None):
        captured.append(list(args))
        return _R(), 0.0

    orig = ir._run_one_gut
    ir._run_one_gut = _fake_run_one
    try:
        ir.execute_rerun_scripts(
            proj, list(recipe["gut_face"]["dirs"]), ["test_a.gd"], 30,
            {}, False, "uuid-h1")
    finally:
        ir._run_one_gut = orig
    assert captured, captured
    assert any("-gdir=res://tests" in a for a in captured[0]), captured[0]


def test_spec053_gutconfig_face_args_res_form(tmp_path):
    """懒基线同面参数（`gutconfig_face_args`）继承归一形态——喂构建出
    的 recipe（归一单源在 recipe 层，消费点逐字继承）。"""
    from godot_qa_toolkit.measurement.orchestrator import \
        gutconfig_face_args

    proj, _doc = _bare_project(tmp_path)
    recipe = _injected_recipe(proj)
    args = gutconfig_face_args(recipe)
    assert args == ["-gdir=res://tests"], args


def test_spec053_arm_plans_res_form(tmp_path):
    """全量臂分片计划（`_arm_plans`）继承归一形态，计数照常工作。"""
    from godot_qa_toolkit.measurement.arms_stage import _arm_plans

    proj, _doc = _bare_project(tmp_path)
    recipe = _injected_recipe(proj)
    plans = _arm_plans(proj, recipe, None, 1)
    assert plans, plans
    assert plans[0]["args"] == ["-gdir=res://tests"], plans[0]["args"]
    assert plans[0]["collected"] >= 1, plans[0]


# ─────────────────── 真机端到端（裸形态全链，§SPEC-053 判据） ───────────────────






