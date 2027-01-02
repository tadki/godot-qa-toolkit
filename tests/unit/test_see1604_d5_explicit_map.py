"""SEE-1604 D5：显式 `--attribution-map` 只读透传。

缺陷（QA D5）：陈旧显式映射在 mode=auto 下被 `_resolve_renew` 原地改写
（os.replace 直写 override 路径）并触发行全链 GUT，违反"只读透传绝不重建"。
判据：显式陈旧映射 → 具名 fail-loud（explicit_map_stale），零续新、文件字节不变。
"""


from __future__ import annotations


from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from godot_qa_toolkit.mutation import truth_select
from tests.unit.attribution_fixtures import write_map

TARGET = "func add(a, b):\n\treturn a + b\n"


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tpass\n")
    (proj / "calc.gd").write_text(TARGET)
    return proj


def test_stale_map_enters_renewal(tmp_path, monkeypatch):
    """§SPEC-029（Owner 裁决）：地图过期同走 prepare 阶梯（续新被调用；
    续新拒绝时仍具名 stale 且产物字节不变）。C3-R20 迁移（定案 20）：
    显式 `--attribution-map` 入口退役——地图唯一、在默认位置过期。"""
    monkeypatch.setenv(ams.ENV_MODE, "auto")
    proj = _project(tmp_path)
    # B08-1 等价适配：账本供面（账本 heads.json 字节为「产物不变」核对
    # 对象）；目标漂移 → file_sha256 绑定失配 → stale。
    map_path = write_map(proj, {"calc.gd": ["test_hit.gd::test_ok"]})
    # 目标文件漂移 → 映射过期（file_sha256 绑定失配）
    (proj / "calc.gd").write_text(TARGET + "\n# drift\n")
    before = (Path(map_path) / "heads.json").read_bytes()
    # SEE-1771 r5：stale 显式 map 不再原地续新改写——具名 stale 终态
    # （唯一续新链 = attrmap refresh 阶梯）
    with pytest.raises(ams.MutationSelectionError) as ei:
        truth_select.resolve_selection(proj, str(proj / "calc.gd"))
    assert "stale" in str(ei.value) or "drift" in str(ei.value)
    assert "auto_update_still_stale" in ei.value.reason
    # 桩拒绝续新 → 既有产物字节不变（provenance 保护语义不变）
    assert (Path(map_path) / "heads.json").read_bytes() == before
