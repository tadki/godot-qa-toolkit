"""真机车道：由 tests/unit/test_spec052_test_lane_see1656.py 搬入的真机用例。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    engine_import_project,
    require_gut_addon_src,
    require_real_godot,
)

MAP_REL = ".qa-cache/attribution-map.json"


def _real_project(tmp_path: Path):
    """真实 Godot 项目（含 addons/gut、mock）——真机段用（决策 19：
    基线取自真实建图产物）。"""
    import shutil
    import sys
    from pathlib import Path

    root = tmp_path / "r1-proj"
    root.mkdir()
    gut_src = require_gut_addon_src()
    shutil.copytree(gut_src, root / "addons" / "gut")
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    install_recipe(root)
    ensure_addon_metadata(root)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="r1-fixture"\n',
        encoding="utf-8")
    (root / "prod.gd").write_text(
        "extends RefCounted\n\n\nfunc value() -> int:\n\treturn 1\n",
        encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_prod.gd").write_text(
        'extends GutTest\n\nconst P = preload("res://prod.gd")\n\n\n'
        "func test_value():\n\tassert_eq(P.new().value(), 1)\n",
        encoding="utf-8")
    (root / "tests" / "unit" / "mocks").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "mocks" / "mock_thing.gd").write_text(
        "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 1\n",
        encoding="utf-8")
    return root
@pytest.mark.real_godot
def test_spec052_modified_mock_end_to_end_real_godot(tmp_path, monkeypatch):
    """真机端到端（真实建图产物，决策 19）：建图（face 含 mock）→ 修改
    mock → 续新成功、`increment.mode=incremental`、重跑面不含 mock、绑定
    前进；删除 mock → 绑定按完整路径剔除、地图新鲜。`fc5c6e5` 上修改
    mock 的续新被 §SPEC-047 作废（本测为红）。"""
    real_godot = require_real_godot()
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    proj = _real_project(tmp_path)
    # 引擎拉起走 tests/support 单点（A5/S5）；导入 env 每次独立 HOME
    # 根（A4/③，SEE-1684）
    engine_import_project(proj, godot_bin=real_godot, timeout=550)
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    map_file = proj / MAP_REL
    mock_rel = "tests/unit/mocks/mock_thing.gd"

    (proj / mock_rel).write_text(
        "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 9\n",
        encoding="utf-8")
    out2 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out2.get("fresh") is True, out2
    doc2 = json.loads(map_file.read_text(encoding="utf-8"))
    inc2 = doc2.get("increment") or {}
    assert inc2.get("mode") == "incremental", inc2
    assert "mock_thing.gd" not in (inc2.get("rerun_scripts") or []), inc2
    assert doc2["tests_face"].get(mock_rel) == hashlib.sha256(
        (proj / mock_rel).read_bytes()).hexdigest(), doc2["tests_face"]

    (proj / mock_rel).unlink()
    out3 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out3.get("fresh") is True, out3
    doc3 = json.loads(map_file.read_text(encoding="utf-8"))
    assert mock_rel not in (doc3.get("tests_face") or {}), \
        doc3.get("tests_face")
