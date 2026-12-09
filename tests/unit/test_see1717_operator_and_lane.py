"""SEE-1717 §SPEC-022（类型感知算子）+ §SPEC-025（lambda 车道连坐披露）。

§SPEC-022：三类必然无效来源不再生成——String 拼接的 `+`→`-`/`*`/`/`、
格式串 `%`→算术、`==` 对 null 的大小关系变体；类型判定不了的位点照旧
生成；summary 过滤计数等于少生成的候选数。
§SPEC-025：gap 车道行带 `affected_functions` 与 `lambda_host_functions`；
无 gap 文件零键增量。
"""

from __future__ import annotations

from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.risk.shadow import _shadow_negatives


def _arith_mutants(src: str) -> "tuple[list, dict]":
    stats: dict = {}
    mutants = _collect_mutations(src, "t.gd", stats=stats)
    return mutants, stats


def test_string_concat_aor_filtered():
    src = 'extends RefCounted\n\n\nfunc f() -> String:\n\treturn "a" + "b"\n'
    mutants, stats = _arith_mutants(src)
    assert [m for m in mutants if m.operator == "+"] == []
    assert stats.get("aor_string_concat") == 3


def test_format_percent_aor_filtered():
    src = ('extends RefCounted\n\n\nfunc f(n: int) -> String:\n'
           '\treturn "%d" % n\n')
    mutants, stats = _arith_mutants(src)
    assert [m for m in mutants if m.operator == "%"] == []
    assert stats.get("aor_format_percent") == 3


def test_numeric_arith_unchanged():
    src = "extends RefCounted\n\n\nfunc f() -> int:\n\treturn 1 + 2\n"
    mutants, stats = _arith_mutants(src)
    plus = [m for m in mutants if m.operator == "+"]
    assert len(plus) == 3
    assert stats == {}


def test_unknown_type_arith_unchanged():
    src = ("extends RefCounted\n\n\nfunc f(a, b):\n\treturn a + b\n")
    mutants, stats = _arith_mutants(src)
    assert len([m for m in mutants if m.operator == "+"]) == 3
    assert stats == {}


def test_null_equality_ordered_variants_filtered():
    src = ("extends RefCounted\n\n\nfunc f(x) -> void:\n"
           "\tif x == null:\n\t\tpass\n")
    mutants, stats = _arith_mutants(src)
    eq_variants = sorted(m.mutated for m in mutants if m.operator == "==")
    assert eq_variants == ["!="], "null 比较只保 != 变体"
    assert stats.get("ror_null_order") == 2


def test_null_inequality_ordered_variants_filtered():
    """S-9：`x != null` 的 `<`/`>` 变体与 `==` 的大小关系变体同属必然
    无效——null 比较只保 `==` 变体。"""
    src = ("extends RefCounted\n\n\nfunc f(x) -> void:\n"
           "\tif x != null:\n\t\tpass\n")
    mutants, stats = _arith_mutants(src)
    ne_variants = sorted(m.mutated for m in mutants if m.operator == "!=")
    assert ne_variants == ["=="], "null 比较只保 == 变体"
    assert stats.get("ror_null_order") == 2


def test_lane_negatives_carry_collateral_counts():
    lam = ("extends RefCounted\n\n\nfunc host() -> void:\n"
           "\tvar cb := func() -> void:\n\t\tpass\n\tcb.call()\n"
           "\n\nfunc plain() -> int:\n\treturn 1\n")
    rows = _shadow_negatives({"x.gd": lam})
    row = rows[0]
    assert row["gap_lane"]
    assert row["affected_functions"] >= 2
    assert row["lambda_host_functions"] >= 1


def test_no_gap_files_zero_key_increment():
    assert _shadow_negatives({}) == []
