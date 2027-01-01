"""SEE-1754 §SPEC-010：测试身份归一公共底座。

`equivalent._guard_variants`（宽松归一）与 `attrmap.map_view._red_entries`
（判定表守恒 + 脚本恢复，`verdict_source` 再导出同一函数）共用同一无依赖归一
helper；fail-loud 守恒语义在 `attrmap.map_view` 侧，equivalent 侧不失败。
"""


from __future__ import annotations

import pytest

from godot_qa_toolkit.attrmap import map_view as verdict_source_view
from godot_qa_toolkit import test_identity
from godot_qa_toolkit.mutation import equivalent


def test_normalize_base_strips_res_and_dot_slash():
    assert test_identity.normalize_base("res://tests/unit/foo.gd") == \
        "tests/unit/foo.gd"
    assert test_identity.normalize_base("./tests/unit/foo.gd") == \
        "tests/unit/foo.gd"
    assert test_identity.normalize_base("res://./tests/foo.gd") == \
        "tests/foo.gd"
    assert test_identity.normalize_base(" tests/foo.gd ") == "tests/foo.gd"


def test_identity_variants_two_key_forms():
    assert test_identity.identity_variants("res://tests/a.gd") == \
        ["res://tests/a.gd", "tests/a.gd"]
    assert test_identity.identity_variants("tests/a.gd") == \
        ["res://tests/a.gd", "tests/a.gd"]
    assert test_identity.identity_variants("   ") == ["res://"]


def test_basename_registry_maps_to_res_paths():
    reg = test_identity.basename_registry(["tests/unit/foo.gd",
                                           "tests/e2e/foo.gd"])
    # 同名碰撞首见优先（与既有 setdefault 语义一致）
    assert reg["foo.gd"] == "res://tests/unit/foo.gd"


def test_resolve_script_three_tier():
    reg = test_identity.basename_registry(["tests/unit/foo.gd"])
    # ① 表内完整路径优先
    assert test_identity.resolve_script("tests/x/foo.gd",
                                        "res://tests/x/foo.gd::t", reg) == \
        "res://tests/x/foo.gd"
    # ② 注册表 basename 反查
    assert test_identity.resolve_script("", "foo.gd::t", reg) == \
        "res://tests/unit/foo.gd"
    # ③ 身份段兜底 + res:// 补全
    assert test_identity.resolve_script("", "bar.gd::t", reg) == \
        "res://bar.gd"


def test_split_script_test():
    assert test_identity.split_script_test("res://tests/a.gd::test_x") == \
        ("res://tests/a.gd", "test_x")
    assert test_identity.split_script_test("res://tests/a.gd") == \
        ("res://tests/a.gd", "")


def test_equivalent_guard_variants_share_helper():
    for guard in ("res://tests/a.gd", "tests/a.gd", "./tests/a.gd"):
        assert equivalent._guard_variants(guard) == \
            test_identity.identity_variants(guard)


def test_red_entries_keeps_conservation_fail_loud():
    """判定表守恒（§SPEC-025）在 `attrmap.map_view._red_entries`：缺
    test_verdicts 具名 raise（`BaselineSourceError`），不当空红集放行。"""
    with pytest.raises(verdict_source_view.BaselineSourceError):
        verdict_source_view._red_entries({"tests_face": ["tests/a.gd"]})


def test_equivalent_guard_table_lenient_without_verdicts():
    """equivalent 侧宽松：判定事实 dict 缺 identities/reds 键不失败，得到空判定面。"""
    gv = equivalent._build_guard_verdicts({})
    assert gv.table == {} and gv.identities == set() and gv.reds == set()


def test_red_entries_script_resolution_uses_shared_helper():
    doc = {"tests_face": ["tests/unit/foo.gd"],
           "test_verdicts": {"foo.gd::test_red": {
               "verdict": "red", "classification": "new"}}}
    reds = verdict_source_view._red_entries(doc)
    assert reds["foo.gd::test_red"][1] == "res://tests/unit/foo.gd"
    assert reds["foo.gd::test_red"][2] == "test_red"
