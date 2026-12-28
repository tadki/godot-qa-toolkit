"""真机车道：由 tests/unit/test_spec053_gut_dirs_res_form_see1656.py 搬入的真机用例。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    engine_import_project,
    require_gut_addon_src,
    require_real_godot,
)

MAP_REL = ".qa-cache/attribution-map.json"
BARE_CONFIG = {
    "dirs": ["tests"],
    "include_subdirs": True,
    "prefix": "test_",
}


def _real_bare_project(tmp_path: Path):
    """真实 Godot 项目：裸形态 gutconfig（`"tests"`）+ filler 对（生产文件
    + 触达测试）稀释重跑面比例——known 分母来自真实归属边（QA-R11
    L-A4：小夹具面会经比例门遮蔽增量路径，真机取证必须绕开）。"""
    import shutil

    root = tmp_path / "h1-proj"
    root.mkdir()
    gut_src = require_gut_addon_src()
    shutil.copytree(gut_src, root / "addons" / "gut")
    # tests/unit 已由 conftest.py:15 放上 sys.path（L-X：去掉冗余 insert）
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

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
@pytest.mark.real_godot
def test_spec053_bare_dirs_end_to_end_real_godot(tmp_path, monkeypatch):
    """真机全链（裸形态 gutconfig，决策 19）：全量建图身份 `res://` 形态；
    修改测试（跑成且通过）→ 续新成功 mode=incremental、判定 green；
    改成失败 → 逐名记红（失败对带完整 `res://` 脚本段）；改成语法错
    （没跑成）→ 具名作废、地图字节不变；修好 → 下一次自动重做成功。
    `d7a47ce` 上第一段续新即被误判没跑成作废（本测为红）。"""
    real_godot = require_real_godot()
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    proj = _real_bare_project(tmp_path)
    # 引擎拉起走 tests/support 单点（A5/S5）；导入 env 每次独立 HOME
    # 根（A4/③，SEE-1684）
    engine_import_project(proj, godot_bin=real_godot, timeout=550)
    from godot_qa_toolkit.attrmap.map_contract import refresh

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
    from godot_qa_toolkit.map_errors import MapContractError
    from godot_qa_toolkit.attrmap.map_contract import \
        refresh as _refresh
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError

    import pytest

    with pytest.raises((MapContractError, BaselineSourceError,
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
