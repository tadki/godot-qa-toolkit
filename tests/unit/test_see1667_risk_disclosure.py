"""SEE-1667 §SPEC-006 披露与原因部分（B-BUG-012）：risk negatives 行不再
静默。

GDScript 4 惯用法（属性 setter、纯数据类、纯信号类）在资格谓词下系统性
不合格且 gap_lane=null——修前 negatives 行 `gap_lane:null, reason:null`
零披露（B-055：scored=0 静默 ok=true 的披露缺口）。修后按形态给出车道
与原因；资格判定本身不变（setter/纯数据/信号类不转为可评分）；既有
三车道（lambda/inner/var-def）行为不变。
"""


from __future__ import annotations

from godot_qa_toolkit.risk.shadow import _shadow_negatives

SETTER_SRC = """\
class_name Wallet
extends RefCounted

var coins: int = 0:
	set(value):
		coins = maxi(value, 0)

func add(n: int) -> void:
	coins += n
"""

SIGNAL_SRC = """\
class_name EventBus
extends RefCounted

signal coins_changed(delta: int)
signal wallet_reset
"""

DATA_SRC = """\
class_name ItemDef
extends Resource

var id: String = ""
var label: String = ""
var price: int = 0
"""

LAMBDA_SRC = """\
func apply(f: Callable) -> int:
	var g = func(x): return x * 2
	return g.call(1)
"""


def _rows(sources):
    return _shadow_negatives(dict(sources))


def test_setter_file_gets_lane_and_reason():
    (row,) = _rows([("res://autoload/wallet.gd", SETTER_SRC)])
    assert row["eligible"] is False
    assert row["gap_lane"] == "unowned_property_accessor"
    # 披露必须点名访问器形态本身（而非 census 兜底的通用文案）——
    # setter 文件的 set/get 块是修前零披露的直接原因。
    assert "property accessor blocks" in row["reason"]


def test_fallback_lane_reason_both_nonempty():
    """兜底契约：形态识别都不命中（有函数、census 无 unowned 行）时，
    gap_lane 与 reason 仍双非空（不再静默）。"""
    from godot_qa_toolkit.risk.identity import negative_disclosure

    profile = {"functions": [{"name": "f"}], "census": {"unowned": 0}}
    lane, reason = negative_disclosure(profile, "func f():\n\tpass\n")
    assert lane
    assert reason


def test_signal_only_file_gets_lane_and_reason():
    (row,) = _rows([("res://autoload/event_bus.gd", SIGNAL_SRC)])
    assert row["eligible"] is False
    assert row["gap_lane"] == "no_instrumentable_functions"
    assert "signal" in row["reason"].lower()


def test_pure_data_file_gets_lane_and_reason():
    (row,) = _rows([("res://data/item_def.gd", DATA_SRC)])
    assert row["eligible"] is False
    assert row["gap_lane"] == "no_instrumentable_functions"
    assert row["reason"], "reason must be non-null"


def test_lambda_lane_kept_with_explanatory_reason():
    (row,) = _rows([("res://logic/lambda.gd", LAMBDA_SRC)])
    assert row["gap_lane"] == "lambda_decision_gap"
    assert row["reason"], "reason must be non-null"
    assert "lambda" in row["reason"].lower()


def test_all_negative_rows_disclosed():
    rows = _rows([
        ("res://autoload/wallet.gd", SETTER_SRC),
        ("res://autoload/event_bus.gd", SIGNAL_SRC),
        ("res://data/item_def.gd", DATA_SRC),
    ])
    for row in rows:
        assert row["gap_lane"], f"gap_lane must be non-null: {row}"
        assert row["reason"], f"reason must be non-null: {row}"
