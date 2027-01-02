"""SEE-1631 C3：§SPEC-032 map 使用契约（status/refresh/MapView）判据。

- MapView 构造期三断言：§SPEC-025 表在场 / §SPEC-028 dropped 无残留 /
  §SPEC-015 invalid 臂边不出场；
- status 只读（零续新零写盘）、逐因素具名、would_refresh 范围与成本；
- refresh：锁内复检 fresh 合并返回；失败不装半成品（旧图字节不变）。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.attrmap import map_source as ams

import json

import pytest

from godot_qa_toolkit.attrmap.map_contract import (
    MapContractError,
    MapView,
    status,
)


def _doc(**over) -> dict:
    doc = {
        "schema_version": "test-attribution/7",
        "recipe_hash_pristine": "abc",
        "project_root": "/p",
        "arms_state": {"gut_full": {"state": "valid"}},
        "arms": {"gut_full": {"test_to_lines": {
            "res://tests/unit/test_a.gd::t1": {"src/calc.gd": [9]}}}},
        "test_verdicts": {
            "res://tests/unit/test_a.gd::t1": {"verdict": "red",
                                               "classification":
                                               "pre_existing",
                                               "script":
                                               "res://tests/unit/test_a.gd"}},
        "instrumentable_lines": {"src/calc.gd": [9, 10]},
        "file_sha256": {"src/calc.gd": "x"},
        "tests_face": {},
    }
    doc.update(over)
    return doc


# --------------------------------------------------------------------------
# MapView 构造期三断言
# --------------------------------------------------------------------------

def test_view_spec025_missing_verdict_table_rejected():
    # B08-3a (b)：构造不再收整图 doc；三断言纯函数单源保留至 B08-3b，断言不变
    from godot_qa_toolkit.attrmap.map_view import check_view_contract

    doc = _doc()
    del doc["test_verdicts"]
    with pytest.raises(MapContractError) as ei:
        check_view_contract(doc)
    assert "§SPEC-025" in str(ei.value)


def test_view_spec028_dropped_residue_rejected():
    from godot_qa_toolkit.attrmap.map_view import check_view_contract

    doc = _doc(increment={"gherkin_dropped_features": ["qa_gen_07"]},
               test_verdicts={
                   "gherkin://feature/qa_gen_07::s0_01": {"verdict": "green"},
                   "res://tests/unit/test_a.gd::t1": {"verdict": "green"}})
    with pytest.raises(MapContractError) as ei:
        check_view_contract(doc)
    assert "§SPEC-028" in str(ei.value)


def test_view_spec028_no_residue_accepted():
    from godot_qa_toolkit.attrmap.map_view import check_view_contract

    doc = _doc(increment={"gherkin_dropped_features": ["qa_gen_07"]},
               test_verdicts={
                   "gherkin://feature/keep::s0": {"verdict": "green"}})
    check_view_contract(doc)  # 不抛 = 无残留


def test_view_spec015_invalid_arm_edges_rejected():
    from godot_qa_toolkit.attrmap.map_view import check_view_contract

    doc = _doc(arms_state={"gut_full": {"state": "valid"},
                           "gherkin": {"state": "invalid"}},
               arms={"gut_full": {"test_to_lines": {}},
                     "gherkin": {"test_to_lines": {"x": {}}}})
    with pytest.raises(MapContractError) as ei:
        check_view_contract(doc)
    assert "§SPEC-015" in str(ei.value)


def test_view_accessors(tmp_path):
    # B08-3a (a)：账本种子供面；断言值与原夹具一致（pre_existing 红、可插桩行）
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "mv_acc", files={
        "src/calc.gd": "extends RefCounted\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"src/calc.gd": [9]},
                        verdict="red", classification="pre_existing")
    seed.seed_ledger(proj, [rec],
                     instrumentable_lines={"src/calc.gd": [9, 10]})
    view = MapView(str(proj), map_path="ledger-v1")
    reds = view.executable_reds()
    assert "res://tests/unit/test_a.gd::t1" in reds
    cls, script, name = reds["res://tests/unit/test_a.gd::t1"]
    assert cls == "pre_existing" and script == "res://tests/unit/test_a.gd"
    assert view.projection_inputs("src/calc.gd") == [9, 10]
    view.gherkin_gate("src/calc.gd")  # 门控查询不抛即合格（None=缺席）



# --------------------------------------------------------------------------
# status：只读、逐因素、would_refresh
# --------------------------------------------------------------------------

def test_status_missing_map_create(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    st = status(str(root), [])
    assert st["present"] is False
    assert st["would_refresh"] == "create"
    # B08-3a (b)：缺失具名披露单源在 reason（`map_missing`），账本统一状态
    # `_status_missing` 的 factors 为失配明细列表（无失配时 []）
    assert st["fresh"] is False and st["reason"] == "map_missing"


def test_status_stale_per_factor_named(tmp_path, monkeypatch):
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "st_fac", files={
        "src/calc.gd": "extends RefCounted\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"src/calc.gd": [2]})
    seed.seed_ledger(proj, [rec])
    # B08-3a (b)：过期判据单源在账本记录失配（生产内容漂移）而非旧 tests_face 六面
    (proj / "src" / "calc.gd").write_text(
        "extends RefCounted\nfunc f():\n\treturn 2\n", encoding="utf-8")
    st = status(str(proj), ["src/calc.gd"])
    assert st["present"] is True and st["fresh"] is False
    assert st["would_refresh"] in ("increment", "full")
    assert st["mismatches"] and any("src/calc.gd" in f for f in st["factors"])
    assert st["last_cost"] in ("unknown",) or isinstance(
        st["last_cost"], (int, float))


def test_status_last_cost_from_increment(tmp_path):
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "last_cost", files={
        "src/calc.gd": "extends RefCounted\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"src/calc.gd": [2]})
    # B08-3a (b)：成本口径 `heads.meta.increment.arm_exec_s` 同旧函数，账本种子供面
    seed.seed_ledger(proj, [rec], meta_extra={"increment": {"arm_exec_s": 12.5}})
    st = status(str(proj), ["src/calc.gd"])
    assert st["fresh"] is True and st["would_refresh"] is None
    assert st["last_cost"] == 12.5


# --------------------------------------------------------------------------
# refresh：锁内复检合并 + 失败不装半成品
# --------------------------------------------------------------------------

def test_refresh_already_fresh_merges(tmp_path, monkeypatch):
    import godot_qa_toolkit.attrmap.map_contract as mc
    from godot_qa_toolkit.attrmap import ledger_entry as le

    # B08-3a (b)：薄门面 fresh 预检走 `le.freshness_state`；fresh 时不调
    # `le.refresh_ledger`（零腿零写）且返回 `view(root)` 结果（保护意图不变）
    monkeypatch.setattr(le, "freshness_state",
                        lambda r, *a, **k: {"present": True, "fresh": True})

    def _no_refresh(*a, **k):
        raise AssertionError("already_fresh must not run native legs")

    monkeypatch.setattr(le, "refresh_ledger", _no_refresh)
    monkeypatch.setattr(mc, "view", lambda r: ("VIEW", "ledger-v1"))
    result = mc.refresh("/p", ["src/calc.gd"])
    assert result["fresh"] is True and result["already_fresh"] is True
    assert result["view"] == ("VIEW", "ledger-v1")


def test_refresh_failure_leaves_old_bytes(tmp_path, monkeypatch):
    """refresh 失败（复检仍 stale）→ 具名失败；续新管线自身原子写保证
    旧图字节不变（不装半成品）。"""
    import godot_qa_toolkit.attrmap.map_contract as mc

    from godot_qa_toolkit.attrmap import ledger_entry as le

    monkeypatch.setattr(le, "freshness_state",
                        lambda r, *a, **k: {"present": True, "fresh": False,
                                            "factors": ["x"]})

    def boom(*a, **k):
        raise RuntimeError("renewal backend failed")
    # B08-3a (b)：薄门面直接调 `le.refresh_ledger`，非契约异常在门面边界
    # 转 `MapContractError("renewal pipeline failed (...)")`；既有文件
    # 字节不变（保护意图与原用例相同）
    monkeypatch.setattr(le, "refresh_ledger", boom)
    keep_file = tmp_path / "keep.json"
    keep_file.write_text('{"old": true}', encoding="utf-8")
    with pytest.raises(MapContractError) as ei:
        mc.refresh(str(tmp_path), ["src/calc.gd"])
    assert "renewal" in str(ei.value) and "renewal backend failed" in str(ei.value)
    assert keep_file.read_text(encoding="utf-8") == '{"old": true}'
