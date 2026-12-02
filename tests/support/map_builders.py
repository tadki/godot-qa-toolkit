"""真建图 helper（自 test_c3r23_same_name_increment_see1648 迁出，
S4：测试模块不得互相 import；A1：无引擎时具名失败，不 skip）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.real_godot import (
    engine_import_project,
    gut_addon_src,
    require_real_godot,
)

A_IDENT = "res://tests/a/test_green.gd::test_sign_positive"
B_IDENT = "res://tests/b/test_green.gd::test_sign_positive"
FORMS_TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "see1550_forms"


def build_map(root: Path, monkeypatch) -> dict:
    """真实建图一次（契约 refresh → create），返回地图文档。

    调用方需先在 root 备好 GUT addon 与生产/测试文件、.gutconfig。
    引擎拉起走 tests/support 单点（A5/S5）；导入 env 每次独立 HOME
    根（A4/③，SEE-1684）。"""
    real_godot = require_real_godot()
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    engine_import_project(root, godot_bin=real_godot, timeout=550)
    from godot_qa_toolkit.mutation.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True
    map_file = root / ".qa-cache" / "attribution-map.json"
    return json.loads(map_file.read_text(encoding="utf-8"))


# 历史名字（部分调用方以 `_v1.build_map` 形式使用）。
_build_map = build_map


def _build_same_name_project(tmp_path: Path) -> Path:
    """真实 Godot 项目：tests/a 与 tests/b 同 basename 同名测试，a/ 绿、
    b/ 红（断言反转），生产 calc_sign.gd；另加 30 个 filler 产品文件 +
    各自触达的测试——把 rerun 面稀释到 5% 阈值以下，增量腿必须真实走
    incremental（否则 rerun_surface_too_large_fallback 的全量回退会把
    V1 的增量路径掩盖成全量、缺陷不显现）。"""
    import shutil
    import sys as _sys

    gut_src = gut_addon_src()
    assert gut_src is not None, "real GUT addon unavailable"
    root = tmp_path / "proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")
    _sys.path.insert(0, str(Path(__file__).parent))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

    install_recipe(root)
    ensure_addon_metadata(root)
    include = [{"kind": "file", "value": "calc_sign.gd"}]
    (root / "calc_sign.gd").write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n", encoding="utf-8")
    (root / "tests" / "a").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "b").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "fill").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "a" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign_positive():\n\tassert_eq(C.new().sign(5), 1)\n",
        encoding="utf-8")
    (root / "tests" / "b" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign_positive():\n\tassert_eq(C.new().sign(5), -1)\n",
        encoding="utf-8")
    for i in range(30):
        name = f"calc_{i:02d}"
        (root / f"{name}.gd").write_text(
            f"extends RefCounted\nfunc add(a: int) -> int:\n"
            f"\treturn a + {i}\n", encoding="utf-8")
        include.append({"kind": "file", "value": f"{name}.gd"})
        (root / "tests" / "fill" / f"test_{name}.gd").write_text(
            f'extends GutTest\nconst C = preload("res://{name}.gd")\n'
            f"func test_add_{i:02d}():\n"
            f"\tassert_eq(C.new().add(1), {i + 1})\n", encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": include}}),
        encoding="utf-8")
    return root
