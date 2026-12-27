"""SEE-1813 §SPEC-021（DEF-11）：GUT 插件本体不进记录输入超集。

`collect_record_inputs` 的 helper BFS 对 ``addons/gut/`` 下的 .gd 与资源
不收集、不穿透；测试脚本自身、真正的项目 helper/mock、项目自有
``addons/`` 下的 helper 照旧在。框架身份归 GUT 臂环境子键（配方哈希
``addons/gut/plugin.cfg`` / ``version.cfg``），与「生产 .gd 不进 helper
BFS」同类收紧；与旧图新鲜度口径一致：本地改 GUT 源码不动版本号，两边
都不会过期。去掉排除即红（负控见 SEE-1813 派单）。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_key as lk

from tests.unit.test_see1794_ledger_projection import _proj

IDENT = "res://tests/unit/test_a.gd::test_a"


def _proj_with_gut(tmp_path: Path) -> Path:
    proj = _proj(tmp_path)
    gut = proj / "addons" / "gut"
    (gut / "images").mkdir(parents=True, exist_ok=True)
    # 非 gut_test 的插件 helper（旧口径会被 BFS 收集为 helper）
    (gut / "autofree.gd").write_text(
        "extends RefCounted\nvar x := preload(\"res://helpers/deep.gd\")\n",
        encoding="utf-8")
    # gut_test 终端文件
    (gut / "test_internal.gd").write_text(
        "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
        encoding="utf-8")
    # 插件资源（非 .gd）
    (gut / "images" / "icon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    # 穿透目标：gut helper 引用的项目 helper（旧口径经 gut 文件下钻收集）
    (proj / "helpers").mkdir(exist_ok=True)
    (proj / "helpers" / "deep.gd").write_text(
        "extends RefCounted\n", encoding="utf-8")
    # 项目自有 addon helper（非 gut：照旧是输入）
    (proj / "addons" / "myharness").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "myharness" / "h.gd").write_text(
        "extends RefCounted\n", encoding="utf-8")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n"
        "const G := preload(\"res://addons/gut/autofree.gd\")\n"
        "const H := preload(\"res://addons/myharness/h.gd\")\n"
        "const I := preload(\"res://addons/gut/images/icon.png\")\n"
        "func test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _inputs(proj: Path) -> "set[str]":
    ins = lk.collect_record_inputs(str(proj), IDENT, "test", {})
    return {k for k in ins if not k.startswith("\x00")}


def test_gut_addon_files_excluded_from_inputs(tmp_path):
    proj = _proj_with_gut(tmp_path)
    ins = _inputs(proj)
    # GUT 插件本体：.gd（含 gut_test 文件）与资源都不进输入
    assert "addons/gut/autofree.gd" not in ins
    assert "addons/gut/test_internal.gd" not in ins
    assert "addons/gut/images/icon.png" not in ins
    # 不穿透：gut helper 引用的项目 helper 不经它下钻
    assert "helpers/deep.gd" not in ins
    # 照旧在：测试脚本自身、直接项目 helper、项目自有 addons helper
    assert "tests/unit/test_a.gd" in ins
    assert "addons/myharness/h.gd" in ins


def test_record_input_change_logic_unaffected_by_gut_tree(tmp_path):
    """GUT 树内容变化不改变记录输入超集（框架身份归环境子键面）。"""
    proj = _proj_with_gut(tmp_path)
    ins1 = lk.collect_record_inputs(str(proj), IDENT, "test", {})
    (proj / "addons" / "gut" / "autofree.gd").write_text(
        "extends RefCounted\nvar y := 2\n", encoding="utf-8")
    ins2 = lk.collect_record_inputs(str(proj), IDENT, "test", {})
    assert ins1 == ins2, "GUT 源变化不得改变记录输入超集"
