"""SEE-1717 §SPEC-022（类型感知算子）+ §SPEC-025（lambda 车道连坐披露）。

§SPEC-022：三类必然无效来源不再生成——String 拼接的 `+`→`-`/`*`/`/`、
格式串 `%`→算术、`==` 对 null 的大小关系变体；类型判定不了的位点照旧
生成；summary 过滤计数等于少生成的候选数。
§SPEC-025：gap 车道行带 `affected_functions` 与 `lambda_host_functions`；
无 gap 文件零键增量。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.risk.shadow import _shadow_negatives


def _arith_mutants(src: str) -> "tuple[list, dict]":
    # SEE-1756 B1：生成期过滤与 stats 计数退役——算子只管生成。
    mutants = _collect_mutations(src, "t.gd")
    return mutants, {}


def _ledger_rule_hits(src, rule):
    """B1 改钉：生成不再过滤——过滤语义由等价账本承接（同一批位点，
    账本按系统条目剪并披露）。"""
    from godot_qa_toolkit.mutation.equivalent import query_file
    _, _, tagged, _ = build_manifest(src, "t.gd", _collect_mutations(src, "t.gd"))
    result = query_file("/p", src, tagged)
    hits = [m for m in tagged
            if (result.matches.get(m.stable_id, {}).get("id")
                or result.matches.get(m.stable_id, {}).get("entry")) == rule]
    return tagged, result, hits


def test_string_concat_aor_filtered():
    src = 'extends RefCounted\n\n\nfunc f() -> String:\n\treturn "a" + "b"\n'
    mutants, stats = _arith_mutants(src)
    # SEE-1756 B1 改钉：算子只管生成——3 个变体照常产出
    assert len([m for m in mutants if m.operator == "+"]) == 3
    assert stats == {}
    tagged, result, hits = _ledger_rule_hits(src, "EQ_AOR_STRING_CONCAT")
    assert len(hits) == 3, "拼接 + 的全部变体由账本剪（EQ_AOR_STRING_CONCAT）"


def test_string_concat_one_sided_filtered():
    """单侧 String 字面量的拼接（`"n=" + str(n)`）同样剪——`or`
    语义的负对照（Harden §SPEC-009：只判双侧都为字面量的实现在此必红）。"""
    src = ('extends RefCounted\n\n\nfunc f(n: int) -> String:\n'
           '\treturn "n=" + str(n)\n')
    mutants, stats = _arith_mutants(src)
    assert len([m for m in mutants if m.operator == "+"]) == 3
    tagged, result, hits = _ledger_rule_hits(src, "EQ_AOR_STRING_CONCAT")
    assert len(hits) == 3


def test_format_percent_aor_filtered():
    src = ('extends RefCounted\n\n\nfunc f(n: int) -> String:\n'
           '\treturn "%d" % n\n')
    mutants, stats = _arith_mutants(src)
    assert len([m for m in mutants if m.operator == "%"]) == 3
    tagged, result, hits = _ledger_rule_hits(src, "EQ_AOR_FORMAT_PERCENT")
    assert len(hits) == 3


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
    # SEE-1756 B1 改钉：生成保全表，有序变体由账本剪
    eq_variants = sorted(m.mutated for m in mutants if m.operator == "==")
    assert eq_variants == ["!=", "<=", ">="]
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_NULL_ORDER")
    assert len(hits) == 2, "null 比较的有序变体由账本剪（EQ_ROR_NULL_ORDER）"


def test_null_inequality_ordered_variants_filtered():
    """S-9：`x != null` 的 `<`/`>` 变体与 `==` 的大小关系变体同属必然
    无效——null 比较的有序变体由账本剪。"""
    src = ("extends RefCounted\n\n\nfunc f(x) -> void:\n"
           "\tif x != null:\n\t\tpass\n")
    mutants, stats = _arith_mutants(src)
    ne_variants = sorted(m.mutated for m in mutants if m.operator == "!=")
    assert ne_variants == ["<", "==", ">"]
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_NULL_ORDER")
    assert len(hits) == 2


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


def test_stringname_equality_ordered_variants_filtered():
    """§SPEC-026（E15a，Owner 2026-12-10 裁决并入）：`==` 一侧是
    StringName 字面量（`&"x"`）时不生成关系变体——StringName 关系比较
    按内部驻留序而非内容序（Godot 4.6.2 实证），变异后行为逐会话不同，
    只保对称变体。"""
    src = ("extends RefCounted\n\n\nfunc f(x) -> bool:\n"
           '\tif x == &"roll":\n\t\treturn true\n\treturn false\n')
    mutants, stats = _arith_mutants(src)
    # SEE-1756 B1/B8 改钉：生成保全表；StringName 字面量由账本剪有序变体
    eq_variants = sorted(m.mutated for m in mutants if m.operator == "==")
    assert eq_variants == ["!=", "<=", ">="]
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_STRINGNAME_ORDER")
    assert len(hits) == 2, "StringName 字面量的有序变体由账本剪"


def test_stringname_inequality_ordered_variants_filtered():
    """§SPEC-026：`!=` 与 StringName 字面量比较同样只保 `==` 变体。"""
    src = ("extends RefCounted\n\n\nfunc f(x) -> bool:\n"
           "\tif x != &'ref':\n\t\treturn true\n\treturn false\n")
    mutants, stats = _arith_mutants(src)
    ne_variants = sorted(m.mutated for m in mutants if m.operator == "!=")
    assert ne_variants == ["<", "==", ">"]
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_STRINGNAME_ORDER")
    assert len(hits) == 2


def test_stringname_in_parens_filtered():
    """L-13：括号包裹的 StringName 字面量（`( &'ref' ) == x`）同样过滤
    关系变体——字面量落在 par_expr 节点里也曾照旧生成（E15a 不可靠
    评分在这一种写法上还在）。"""
    src = ("extends RefCounted\n\n\nfunc f(x) -> bool:\n"
           "\tif ( &'ref' ) == x:\n\t\treturn true\n\treturn false\n")
    mutants, stats = _arith_mutants(src)
    eq_variants = sorted(m.mutated for m in mutants if m.operator == "==")
    assert eq_variants == ["!=", "<=", ">="]
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_STRINGNAME_ORDER")
    assert len(hits) == 2, "括号包裹的 StringName 同样由账本剪（L-13/B8）"


def test_string_and_unknown_sites_keep_candidates():
    """§SPEC-026：String 字面量与类型未知位点的候选不变——过滤不外溢，
    关系变体照旧生成，无 StringName 过滤计数。"""
    src = ("extends RefCounted\n\n\nfunc f(x, y) -> bool:\n"
           '\tif x == "plain":\n\t\treturn true\n'
           "\tif y == 1:\n\t\treturn false\n\treturn true\n")
    mutants, stats = _arith_mutants(src)
    eq_variants = sorted(m.mutated for m in mutants if m.operator == "==")
    assert "!=" in eq_variants
    assert "<=" in eq_variants
    assert ">=" in eq_variants
    assert stats == {}
    tagged, result, hits = _ledger_rule_hits(src, "EQ_ROR_STRINGNAME_ORDER")
    assert hits == [], "String/未知类型位点的候选不外溢被剪（B8 反例）"
