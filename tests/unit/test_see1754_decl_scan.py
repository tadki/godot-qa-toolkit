"""SEE-1754 §SPEC-011：GDScript 声明事件扫描公共底座。

`decl_events`（事件流投影）与 `typed_introductions`（名字→类型集合投影）
共享一次规范扫描；同一缓存键下两个调用顺序都必须拿到自己的返回形态
（修前同键互踩：后调者拿到先调者的 list/dict）。
"""


from __future__ import annotations

import pytest

from godot_qa_toolkit.mutation import gdstatic

SRC = """
extends Node
class_name Robot

var label := "robot"
var hp: int = 3
const TAG = "core"

func setup(amount: int, name: String) -> void:
    var local := "x"
    const LIMIT := 10
    hp = amount

func loop(items: Array) -> void:
    for it in items:
        pass
"""


@pytest.fixture(autouse=True)
def _clean_scan_cache():
    gdstatic._scan_cache.clear()
    yield
    gdstatic._scan_cache.clear()


def _types(intros) -> dict:
    assert isinstance(intros, dict), (
        f"typed_introductions must return dict, got {type(intros).__name__}")
    return {k: set(v) for k, v in intros.items()}


def _events(events) -> list:
    assert isinstance(events, list), (
        f"decl_events must return list, got {type(events).__name__}")
    return list(events)


def test_events_first_then_intros_get_own_shapes():
    events = _events(gdstatic.decl_events(SRC))
    intros = _types(gdstatic.typed_introductions(SRC))
    assert ("label", "String") in [(e[1], e[2]) for e in events]
    assert intros["label"] == {"String"}
    assert intros["hp"] == {"int"}
    assert intros["amount"] == {"int"}


def test_intros_first_then_events_get_own_shapes():
    intros = _types(gdstatic.typed_introductions(SRC))
    events = _events(gdstatic.decl_events(SRC))
    assert intros["label"] == {"String"}
    assert ("label", "String") in [(e[1], e[2]) for e in events]


def test_shared_scan_populates_both_projections_with_one_store():
    """一次规范扫描：首个投影触发唯一的缓存写入，第二个投影零重扫。"""
    gdstatic.decl_events(SRC)
    stores = []
    original = gdstatic._scan_store

    def spy(key, value):
        stores.append(key)
        return original(key, value)

    gdstatic._scan_store = spy
    try:
        gdstatic.typed_introductions(SRC)
    finally:
        gdstatic._scan_store = original
    assert stores == [], (
        "typed_introductions must project from the shared scan's cache, "
        "not rescan")


def test_static_expr_type_both_orders_same_answer():
    """实际污染路径：`static_expr_type` 同源先走 line 路径（type_at）再走
    line=0 路径（static_type_of），两次都判对。"""
    src = 'var badge := "x"\n'
    with_line = gdstatic.static_expr_type(src, "badge", line=1)
    without_line = gdstatic.static_expr_type(src, "badge", line=0)
    assert with_line == "String"
    assert without_line == "String"
    # 反向顺序同理
    gdstatic._scan_cache.clear()
    assert gdstatic.static_expr_type(src, "badge", line=0) == "String"
    assert gdstatic.static_expr_type(src, "badge", line=1) == "String"


def test_scope_events_class_level_vs_local():
    events = gdstatic.decl_events(SRC)
    by_name = {e[1]: e for e in events}
    assert by_name["hp"][3] is None          # 类级：无函数名
    assert by_name["local"][3] == "setup"    # 函数局部
    assert by_name["LIMIT"][3] == "setup"
    assert by_name["it"][3] == "loop"        # for 循环变量


def test_untyped_param_marked_empty_string_type():
    intros = gdstatic.typed_introductions(
        "func f(a, b: int) -> void:\n    pass\n")
    assert intros["a"] == {""}
    assert intros["b"] == {"int"}
