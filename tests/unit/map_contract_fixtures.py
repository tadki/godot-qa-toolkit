"""map-contract / `refresh` 面的共享测试夹具工厂（SEE-1654 tidy-R8 抽取）。

`_make_project` / `_fresh_doc` / `_write_map` 原为
`test_c3r19_map_contract_fixes_see1645.py` 的模块内定义，供 c3r19 与
C3-R32 三个测试文件共用；身份、指纹、配方一律由真实产物派生（决策
19）。臂输入（`arms.gut_full` / `arms_state.gut_full` 块）是**手写最小
形状**、非真实产物派生（L-H2 如实声明：决策 19 只约束身份/指纹/配方
面；需要真实臂形态的测试自行取真实建图产物）。消费方经包路径导入
（`from tests.unit.map_contract_fixtures import ...`），不再
`sys.path` hack。
"""


from __future__ import annotations

import hashlib
import json
from pathlib import Path

from tests.unit.attribution_fixtures import (
    _feature_sha_of,
    install_recipe,
)
from tests.unit.gherkin_fixtures import ensure_addon_metadata


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_project(tmp_path: Path) -> Path:
    """最小合法 gqt 项目形状（.gutconfig + addon 元数据 + demo.feature
    + 一生产文件 + 一测试文件）。返回项目根。"""
    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    install_recipe(proj)
    ensure_addon_metadata(proj)
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text("extends GutTest\n",
                                                       encoding="utf-8")
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    return proj


def _fresh_doc(proj: Path) -> dict:
    """契约认可的"新鲜"地图文档：schema/臂/pristine/report_hash/内容面
    /tests_face/判定表/feature 指纹全部与树一致。"""
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash

    recipe, error = build_recipe(proj)
    assert error is None, error
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": inject_toolchain(proj,
                                                dict(recipe))["recipe_hash"],
        "recipe_hash_pristine": _fresh_recipe_hash(str(proj)),
        "project_root": str(proj),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": _sha256(proj / "prod.gd")},
        "target_files": ["prod.gd"],
        "tests_face": {"tests/unit/test_a.gd":
                       _sha256(proj / "tests" / "unit" / "test_a.gd")},
        "instrumentable_lines": {"prod.gd": [1, 2]},
        "arms": {"gut_full": {
            "test_to_lines": {}, "script_to_lines": {}, "tests": 0,
            "scripts": 0, "files": 0, "pairs": 0, "function_pairs": 0,
            "test_to_functions": {}, "script_to_functions": {},
            # 基线边（file 边）：无边的生产文件在增量分类里判 prod_new
            # （不猜失效面 → 具名全量回退），有边才走 prod_changed 增量。
            "file_to_tests": {"prod.gd":
                              ["tests/unit/test_a.gd::test_a"]},
            "file_to_scripts": {}, "line_pairs": 0,
            "script_line_pairs": 0, "line_to_tests": {}}},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 0, "probes_fired": 5,
                                    "vacuous": False}},
        "test_verdicts": {},
        "notes": [],
        "feature_sha256": _feature_sha_of(proj),
    }


def _write_map(proj: Path, doc: dict) -> Path:
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    return map_file


def write_map_with_ledger(proj, doc: dict):
    """B08-3a 测试供面：旧 JSON 照写（测试读文件断言不受影响）+ 同步种账本。

    账本判新鲜不再读旧 JSON，种账本让旧夹具在切源后仍从新鲜基线起步。"""
    out = _write_map(proj, doc)
    from tests.support.ledger_seed import seed_from_doc
    seed_from_doc(proj, doc)
    return out
