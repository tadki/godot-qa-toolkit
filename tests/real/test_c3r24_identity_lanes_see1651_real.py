"""真机车道：由 tests/unit/test_c3r24_identity_lanes_see1651.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json
import os

import pytest

from tests.support import map_builders as _v1

A_IDENT = _v1.A_IDENT
B_IDENT = _v1.B_IDENT
TEST_NAME = "test_sign_positive"
LEGACY_IDENT = f"test_green.gd::{TEST_NAME}"


@pytest.mark.real_godot
def test_matrix_delete_same_name_a_real_godot(tmp_path, monkeypatch):
    """②真机：建图 → 删 a/ → refresh 增量 → 被删身份剔除、幸存者判定
    与边逐位不变、dropped 记完整路径、skip-red 只命中真红。"""
    root = _v1._build_same_name_project(tmp_path / "case-a")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    before = json.loads(map_file.read_text(encoding="utf-8"))
    os.remove(root / "tests" / "a" / "test_green.gd")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("dropped_scripts") == ["tests/a/test_green.gd"], inc
    table_before = before.get("test_verdicts") or {}
    table = doc.get("test_verdicts") or {}
    assert A_IDENT not in table, sorted(table)
    # 幸存者逐位不变
    assert table.get(B_IDENT) == table_before.get(B_IDENT), \
        (table_before.get(B_IDENT), table.get(B_IDENT))
    t2l_before = ((before.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    t2l = ((doc.get("arms") or {}).get("gut_full") or {}) \
        .get("test_to_lines") or {}
    assert A_IDENT not in t2l, sorted(t2l)
    assert t2l.get(B_IDENT) == t2l_before.get(B_IDENT), B_IDENT
    # map 源 skip-red 只命中真红（b 的既有失败），零假 kill
    from godot_qa_toolkit.attrmap.verdict_source import map_baseline_snapshots

    baselines, _failures = map_baseline_snapshots(
        ["calc_sign.gd"], str(root), None)
    snap = baselines[None]
    assert snap.get("red_pairs") == \
        [("res://tests/b/test_green.gd", TEST_NAME)], snap.get("red_pairs")
    # 续新后入口直接可用：status 判新鲜
    from godot_qa_toolkit.attrmap.map_contract import status

    st = status(str(root), ["calc_sign.gd"])
    assert st.get("fresh") is True, st.get("factors")
@pytest.mark.real_godot
def test_matrix_delete_same_name_b_real_godot(tmp_path, monkeypatch):
    """②另一侧：删 b/ → 同口径成立（a 幸存者保留绿判定）。"""
    root = _v1._build_same_name_project(tmp_path / "case-b")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    before = json.loads(map_file.read_text(encoding="utf-8"))
    os.remove(root / "tests" / "b" / "test_green.gd")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("dropped_scripts") == ["tests/b/test_green.gd"], inc
    table_before = before.get("test_verdicts") or {}
    table = doc.get("test_verdicts") or {}
    assert B_IDENT not in table, sorted(table)
    assert table.get(A_IDENT) == table_before.get(A_IDENT), \
        (table_before.get(A_IDENT), table.get(A_IDENT))
    snap = None
    from godot_qa_toolkit.attrmap.verdict_source import map_baseline_snapshots

    baselines, _failures = map_baseline_snapshots(
        ["calc_sign.gd"], str(root), None)
    snap = baselines[None]
    assert snap.get("red_pairs") == [], snap.get("red_pairs")
@pytest.mark.real_godot
def test_matrix_normal_delete_real_godot(tmp_path, monkeypatch):
    """③真机：普通删除（无同名，filler 脚本）→ 增量成功、被删身份
    剔除、其余身份判定保留（N1 修复前 validate_refresh 会把普通删除
    误判 refresh_lost_identities 拒绝续新）。"""
    root = _v1._build_same_name_project(tmp_path / "case-c")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    before = json.loads(map_file.read_text(encoding="utf-8"))
    victim = "res://tests/fill/test_calc_00.gd::test_add_00"
    assert victim in (before.get("test_verdicts") or {}), \
        sorted((before.get("test_verdicts") or {}))[:8]
    os.remove(root / "tests" / "fill" / "test_calc_00.gd")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("dropped_scripts") == ["tests/fill/test_calc_00.gd"], inc
    table = doc.get("test_verdicts") or {}
    assert victim not in table, sorted(table)
    assert table.get(A_IDENT, {}).get("verdict") == "green", table.get(A_IDENT)
    assert table.get(B_IDENT, {}).get("verdict") == "red", table.get(B_IDENT)
@pytest.mark.real_godot
def test_matrix_add_same_name_real_godot(tmp_path, monkeypatch):
    """④真机：新增同名脚本 → 增量 → 三个身份都在、无重复形态。"""
    root = _v1._build_same_name_project(tmp_path / "case-d")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    (root / "tests" / "c").mkdir(parents=True)
    (root / "tests" / "c" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign_positive():\n\tassert_eq(C.new().sign(5), 1)\n",
        encoding="utf-8")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    table = doc.get("test_verdicts") or {}
    c_ident = "res://tests/c/test_green.gd::test_sign_positive"
    assert table.get(c_ident, {}).get("verdict") == "green", table.get(c_ident)
    assert table.get(A_IDENT, {}).get("verdict") == "green", table.get(A_IDENT)
    assert table.get(B_IDENT, {}).get("verdict") == "red", table.get(B_IDENT)
    # 无重复形态：旧 basename 形态键不得出现
    assert LEGACY_IDENT not in table, sorted(table)
@pytest.mark.real_godot
def test_matrix_truncation_turning_red_real_godot(tmp_path, monkeypatch):
    """⑥真机：a/ 本轮转红且输出超 4000 字符（a 的 res:// 头落在截断
    窗口外）→ 判定仍红、不继承旧绿；b/ 既有红保持。"""
    root = _v1._build_same_name_project(tmp_path / "case-e")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    (root / "tests" / "a" / "test_green.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign_positive():\n"
        "\tfor i in range(300):\n"
        '\t\tprint("padding %04d ' + "x" * 80 + '" % i)\n'
        "\tassert_eq(C.new().sign(5), -1)\n",
        encoding="utf-8")
    from godot_qa_toolkit.attrmap.map_contract import refresh

    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("rerun_scripts") == ["test_green.gd"], inc
    table = doc.get("test_verdicts") or {}
    assert table.get(A_IDENT, {}).get("verdict") == "red", \
        table.get(A_IDENT)
    assert table.get(B_IDENT, {}).get("verdict") == "red", \
        table.get(B_IDENT)
    assert table.get(B_IDENT, {}).get("classification") == "pre_existing", \
        table.get(B_IDENT)
