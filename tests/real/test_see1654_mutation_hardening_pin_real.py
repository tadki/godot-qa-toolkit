"""真机车道：由 tests/unit/test_see1654_mutation_hardening_pin.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json
import shutil
from pathlib import Path

import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    engine_import_project,
    gut_addon_src as _gut_addon_src,
    require_real_godot,
)


FORMS_TEMPLATE = Path(__file__).parents[1] / "fixtures" / \
    "see1550_forms"
def _real_build_arm(tmp_path, monkeypatch):
    """真实建图（决策 19）：最小真实项目 → 真实 Godot import → 真实
    `refresh` → 返回 (root, arm, doc)。身份与行事实全部来自真实建图
    产物；无真机/无 GUT addon 时具名失败，不 skip。引擎拉起走
    tests/support 单点（A5/S5），导入 env 每次独立 HOME 根（A4/③）。"""
    gut_src = _gut_addon_src()
    assert gut_src is not None, "real GUT addon unavailable"
    godot = require_real_godot()
    monkeypatch.setenv("GQT_GODOT_BIN", godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "m8proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")

    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    install_recipe(root)
    ensure_addon_metadata(root)
    (root / "calc_sign.gd").write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n", encoding="utf-8")
    (root / "tests" / "a").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "a" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign_positive():\n"
        "\tassert_eq(C.new().sign(5), 1)\n", encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [
            {"kind": "dir", "value": "forms"},
            {"kind": "file", "value": "calc_sign.gd"}]}}),
        encoding="utf-8")
    engine_import_project(root, godot_bin=godot, timeout=550)
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                     .read_text(encoding="utf-8"))
    return root, doc["arms"]["gut_full"], doc
@pytest.mark.real_godot
def test_line_fact_touchers_both_lanes_basename_form(tmp_path,
                                                     monkeypatch):
    """`_line_fact_touchers`：test 车道身份与 script 车道都按重跑面
    basename 口径出触达者。夹具 = 真实建图产物（决策 19，见模块
    docstring 的命名空间说明）；script 车道按升级过渡/遗留形态在真实
    产物上补一行真实宇宙成员（主流真实建图该车道为空）。红锚
    `f09d5f0`（script 车道回写完整 `res://` 身份未归一）。"""
    from godot_qa_toolkit.map_decision import _line_fact_touchers

    root, arm, _doc = _real_build_arm(tmp_path, monkeypatch)
    ident, by_rel = next((k, v) for k, v in
                         (arm.get("test_to_lines") or {}).items() if v)
    rel = sorted(by_rel)[0]
    # test 车道（纯真实建图产物）：左 = 真实身份脚本段 basename，
    # 右 = 同一 rel 的触达集
    touch = _line_fact_touchers(arm, rel)
    assert Path(ident.partition("::")[0]).name in touch, (ident, touch)
    # script 车道（升级过渡/遗留形态，真实宇宙成员）：键 = 真实建图
    # 宇宙内真实存在的脚本 res:// 完整路径（遗留形态不归一），右 =
    # 同一 rel；产品口径按 basename 归一
    script_res = "res://tests/test_forms.gd"
    assert (root / "tests" / "test_forms.gd").is_file(), script_res
    aug = dict(arm)
    aug["script_to_lines"] = {script_res: {rel: [1]}}
    touch_aug = _line_fact_touchers(aug, rel)
    assert Path(script_res).name in touch_aug, touch_aug
    assert Path(script_res).name not in touch, touch
