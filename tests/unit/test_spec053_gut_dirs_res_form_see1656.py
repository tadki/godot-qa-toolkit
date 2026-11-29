"""SEE-1656 §SPEC-053（QA-R11 HIGH-1）：gutconfig dirs 形态归一。

- dirs 为裸形态（如 `"tests"`、`"tests/unit/"`）时，recipe 的
  `gut_face.dirs` 归一为完整 `res://` 路径——`-gdir` 的全部三处消费
  （增量重跑 `execute_rerun_scripts`、全量臂分片 `_arm_plans`、懒基线
  `_gutconfig_face_args`）单源继承 → GUT 9.6.0 的脚本横幅跟随 `-gdir`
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

import hashlib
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
    from godot_qa_toolkit.measurement.increment import _inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    return _inject_toolchain(proj, dict(recipe))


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
    """懒基线同面参数（`_gutconfig_face_args`）继承归一形态——喂构建出
    的 recipe（归一单源在 recipe 层，消费点逐字继承）。"""
    from godot_qa_toolkit.measurement.orchestrator import \
        _gutconfig_face_args

    proj, _doc = _bare_project(tmp_path)
    recipe = _injected_recipe(proj)
    args = _gutconfig_face_args(recipe)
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

def _real_godot_bin() -> "str | None":
    import os
    import shutil
    import subprocess as _sp

    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot")
    if not cand or not Path(cand).is_file():
        return None
    try:
        r = _sp.run([str(cand), "--version"], capture_output=True,
                    text=True, timeout=60)
    except (OSError, _sp.TimeoutExpired):
        return None
    if "stub" in (r.stdout or ""):
        return None
    return str(cand)


def _real_bare_project(tmp_path: Path):
    """真实 Godot 项目：裸形态 gutconfig（`"tests"`）+ filler 对（生产文件
    + 触达测试）稀释重跑面比例——known 分母来自真实归属边（QA-R11
    L-A4：小夹具面会经比例门遮蔽增量路径，真机取证必须绕开）。"""
    import shutil
    import sys

    root = tmp_path / "h1-proj"
    root.mkdir()
    gut_src = None
    for cand in ("/mnt/d/GodotProjects/king-of-likes/addons/gut",
                 str(Path.home() / "tools" / "KingOfLikes-Godot" / "addons"
                     / "gut")):
        p = Path(cand) if cand else None
        if p is not None and (p / "gut_cmdln.gd").is_file():
            gut_src = p
            break
    if gut_src is None:
        import pytest

        pytest.skip("real GUT addon unavailable")
    shutil.copytree(gut_src, root / "addons" / "gut")
    sys.path.insert(0, str(Path(__file__).parent))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

    install_recipe(root)
    ensure_addon_metadata(root)
    (root / ".gutconfig.json").write_text(json.dumps(BARE_CONFIG),
                                          encoding="utf-8")
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="h1-fixture"\n',
        encoding="utf-8")
    (root / "prod.gd").write_text(
        "extends RefCounted\n\n\nfunc value() -> int:\n\treturn 1\n",
        encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_prod.gd").write_text(
        'extends GutTest\n\nconst P = preload("res://prod.gd")\n\n\n'
        "func test_value():\n\tassert_eq(P.new().value(), 1)\n",
        encoding="utf-8")
    (root / "tests" / "fill").mkdir(parents=True, exist_ok=True)
    (root / "fill_prod").mkdir(parents=True, exist_ok=True)
    for i in range(30):
        (root / "fill_prod" / f"fill_prod_{i:02d}.gd").write_text(
            f"extends RefCounted\n\n\nfunc v() -> int:\n\treturn {i}\n",
            encoding="utf-8")
        (root / "tests" / "fill" / f"test_fill_{i:02d}.gd").write_text(
            f'extends GutTest\n\nconst F{i} = preload("res://fill_prod/'
            f'fill_prod_{i:02d}.gd")\n\n\nfunc test_fill():\n'
            f"\tassert_eq(F{i}.new().v(), {i})\n", encoding="utf-8")
    return root


def test_spec053_bare_dirs_end_to_end_real_godot(tmp_path, monkeypatch):
    """真机全链（裸形态 gutconfig，决策 19）：全量建图身份 `res://` 形态；
    修改测试（跑成且通过）→ 续新成功 mode=incremental、判定 green；
    改成失败 → 逐名记红（失败对带完整 `res://` 脚本段）；改成语法错
    （没跑成）→ 具名作废、地图字节不变；修好 → 下一次自动重做成功。
    `d7a47ce` 上第一段续新即被误判没跑成作废（本测为红）。"""
    import subprocess as sp

    real_godot = _real_godot_bin()
    if real_godot is None:
        import pytest

        pytest.skip("real godot binary unavailable")
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    proj = _real_bare_project(tmp_path)
    sp.run([real_godot, "--headless", "--import", "--path", str(proj)],
           capture_output=True, timeout=550)
    from godot_qa_toolkit.mutation.map_contract import refresh

    out = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    map_file = proj / MAP_REL
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    t2l = ((doc.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    prod_ident = "res://tests/unit/test_prod.gd::test_value"
    assert prod_ident in t2l, sorted(t2l)[:8]
    assert doc["test_verdicts"].get(prod_ident, {}).get("verdict") == \
        "green", doc["test_verdicts"].get(prod_ident)

    # ① 跑成了且通过：续新成功、mode=incremental、判定 green
    victim = proj / "tests" / "unit" / "test_prod.gd"
    keep = victim.read_text(encoding="utf-8")
    victim.write_text(keep + "\n# touched: rerun passes\n",
                      encoding="utf-8")
    out2 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out2.get("fresh") is True, out2
    doc2 = json.loads(map_file.read_text(encoding="utf-8"))
    inc2 = doc2.get("increment") or {}
    assert inc2.get("mode") == "incremental", inc2
    assert inc2.get("rerun_scripts") == ["test_prod.gd"], inc2
    assert doc2["test_verdicts"].get(prod_ident, {}).get("verdict") == \
        "green", doc2["test_verdicts"].get(prod_ident)

    # ② 跑成了但失败：逐名记红、失败对带完整 res:// 脚本段
    victim.write_text(
        'extends GutTest\n\nconst P = preload("res://prod.gd")\n\n\n'
        "func test_value():\n\tassert_eq(P.new().value(), 2)\n",
        encoding="utf-8")
    out3 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out3.get("fresh") is True, out3
    doc3 = json.loads(map_file.read_text(encoding="utf-8"))
    entry = doc3["test_verdicts"].get(prod_ident) or {}
    assert entry.get("verdict") == "red", entry
    assert entry.get("script") == \
        "res://tests/unit/test_prod.gd", entry

    # ③ 没跑成（Parse error 零执行证据）：具名作废、地图字节不变
    before_bytes = map_file.read_bytes()
    victim.write_text(keep + "\nfunc broken(:\n", encoding="utf-8")
    from godot_qa_toolkit.measurement.increment import IncrementError
    from godot_qa_toolkit.mutation.map_contract import MapContractError, \
        refresh as _refresh
    from godot_qa_toolkit.mutation.verdict_source import BaselineSourceError

    with __import__("pytest").raises((MapContractError, BaselineSourceError,
                                      IncrementError)) as ei:
        _refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert "zero_execution_evidence" in str(ei.value), ei.value
    assert map_file.read_bytes() == before_bytes, "map bytes changed"

    # ④ 修好 → 下一次自动重做成功
    victim.write_text(keep, encoding="utf-8")
    out5 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out5.get("fresh") is True, out5
    doc5 = json.loads(map_file.read_text(encoding="utf-8"))
    assert doc5["test_verdicts"].get(prod_ident, {}).get("verdict") == \
        "green", doc5["test_verdicts"].get(prod_ident)
