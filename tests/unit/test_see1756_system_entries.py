"""SEE-1756 B2/B8/§SPEC-033：等价账本系统条目（8 条，含空串规则与
StringName 静态类型扩展）。

判据：8 条系统条目各有正例与负例；空串规则另一边类型判不了时不剪；
剪掉的位点保留 stable id、后续位点 id 零位移；`GQT_MUTATION_EQUIVALENCE=0`
整体关闭；`GQT_MUTATION_EQUIV_PRUNE` 取任何值都不改变行为（B7）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.equivalent import (
    SYSTEM_ENTRIES,
    query_file,
    resolve_enabled,
)
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = '''extends Node

var name_s: String = "x"
var sn_member: StringName = &"a"
var arr_sn: Array[StringName] = []


func f(s: String, sn_param: StringName, untyped, count: int) -> void:
\tif s == "":
\t\tpass
\tif name_s != "":
\t\tpass
\tif untyped == "":
\t\tpass
\tif sn_member == sn_param:
\t\tpass
\tif arr_sn[0] == sn_member:
\t\tpass
\tif count == 0:
\t\tpass
\tvar z = 5 + 0
\tvar y = 7 - 0
\tvar w = "a" + "b"
\tvar v = "%d" % count
\tvar q = 1 if count == 1 else 1
'''

# 夹具行号按内容定位（避免手数行漂移）
_LINES = {text: i for i, text in enumerate(
    (ln for ln in SRC.splitlines()), start=1) if text.strip()}


def _line_of(fragment):
    hits = [i for i, ln in enumerate(SRC.splitlines(), start=1)
            if fragment in ln]
    assert len(hits) == 1, f"{fragment!r} 定位失败: {hits}"
    return hits[0]


LINE_EMPTY_EQ = _line_of('if s == "":')
LINE_EMPTY_NE = _line_of('if name_s != "":')
LINE_UNTYPED = _line_of('if untyped == "":')
LINE_SN_MEMBER = _line_of('if sn_member == sn_param:')
LINE_SN_ELEM = _line_of('if arr_sn[0] == sn_member:')
LINE_ZERO_ADD = _line_of('var z = 5 + 0')
LINE_ZERO_SUB = _line_of('var y = 7 - 0')
LINE_CONCAT = _line_of('var w = "a" + "b"')
LINE_FORMAT = _line_of('var v = "%d" % count')


def _run(src=SRC, **kw):
    _, _, tagged, scopes = build_manifest(src, "x.gd",
                                          _collect_mutations(src, "x.gd"))
    result = query_file("/p", src, tagged, scopes=scopes, **kw)
    return tagged, result


def _rule_of(info):
    return info.get("entry") or info.get("id")


def _ids_by_rule(result, rule):
    return {sid for sid, info in result.matches.items()
            if _rule_of(info) == rule}


class TestSystemEntriesMeta:
    def test_eight_system_entries_shipped(self):
        ids = {e.id for e in SYSTEM_ENTRIES}
        assert ids == {
            "EQ_ARITH_ZERO_ADD", "EQ_ARITH_ZERO_SUB", "EQ_ARMSWAP_SYMMETRIC",
            "EQ_AOR_STRING_CONCAT", "EQ_AOR_FORMAT_PERCENT",
            "EQ_ROR_NULL_ORDER", "EQ_ROR_STRINGNAME_ORDER",
            "EQ_ROR_OBJECT_ORDER", "EQ_EMPTY_STRING_ORDER"}
        for e in SYSTEM_ENTRIES:
            d = e.disclosure()
            assert d["source"] == "system"
            assert d["category"] == "language_semantics"
            assert d["registered_by"] == "gqt"
            assert d["guard_tests"], "系统条目 guard_tests 写钉住该规则的用例"


class TestEmptyStringOrder:
    def test_positive_typed_string_variants(self):
        """空串行：`==`→`<=` 与 `!=`→`>` 被剪（等价变体）。"""
        tagged, result = _run()
        hits = _ids_by_rule(result, "EQ_EMPTY_STRING_ORDER")
        pruned = {(m.line, m.mutated) for m in tagged
                  if m.stable_id in hits}
        assert (LINE_EMPTY_EQ, "<=") in pruned
        assert (LINE_EMPTY_NE, ">") in pruned

    def test_keep_variants_still_generated(self):
        """`==`→`>=`、`!=`→`<` 仍然生成（不在剪枝清单）。"""
        tagged, result = _run()
        for m in tagged:
            if m.line in (LINE_EMPTY_EQ, LINE_EMPTY_NE, LINE_UNTYPED) \
                    and m.original in ("==", "!=") \
                    and m.mutated in ("<", ">="):
                assert m.stable_id not in result.matches, \
                    f"line {m.line}: {m.original}→{m.mutated} 不应剪"

    def test_untyped_operand_not_pruned(self):
        """另一边类型判不了 → 空串规则不剪（§SPEC-012 反例）。"""
        tagged, result = _run()
        for m in tagged:
            if m.line == LINE_UNTYPED:
                assert m.stable_id not in result.matches


class TestStringNameOrderB8:
    def test_literal_member_param_elem_only_ordered_pruned(self):
        """StringName 字面量 / 类型变量 / 参数 / 属性 / Array[StringName]
        元素：只出对称变体（有序变体被剪）。"""
        tagged, result = _run()
        hits = _ids_by_rule(result, "EQ_ROR_STRINGNAME_ORDER")
        pruned_lines = {}
        for m in tagged:
            if m.stable_id in hits:
                pruned_lines.setdefault(m.line, set()).add(
                    (m.original, m.mutated))
        assert pruned_lines.get(LINE_SN_MEMBER), \
            "StringName 类型变量行应剪有序变体"
        assert pruned_lines.get(LINE_SN_ELEM), \
            "Array[StringName] 元素行应剪有序变体"
        for line in (LINE_SN_MEMBER, LINE_SN_ELEM):
            for _orig, mut in pruned_lines[line]:
                assert mut in ("<", "<=", ">", ">="), \
                    f"line {line}: 只剪有序变体（对称变体保留）"

    def test_untyped_not_pruned_by_stringname_rule(self):
        tagged, result = _run()
        sn_hits = _ids_by_rule(result, "EQ_ROR_STRINGNAME_ORDER")
        for m in tagged:
            if m.line in (LINE_UNTYPED, LINE_EMPTY_EQ):
                assert m.stable_id not in sn_hits

    def test_no_stringname_hit_outside_sn_operands(self):
        """String-vs-String（夹具中无此类比较）与其它比较不被本规则剪——
        B8 反例：类型判不了的一律照旧生成。"""
        tagged, result = _run()
        sn_hits = _ids_by_rule(result, "EQ_ROR_STRINGNAME_ORDER")
        allowed = {LINE_SN_MEMBER, LINE_SN_ELEM}
        for m in tagged:
            if m.stable_id in sn_hits:
                assert m.line in allowed


class TestLegacyRules:
    def test_zero_add_sub_pruned(self):
        tagged, result = _run()
        hits_add = _ids_by_rule(result, "EQ_ARITH_ZERO_ADD")
        hits_sub = _ids_by_rule(result, "EQ_ARITH_ZERO_SUB")
        by_id = {m.stable_id: m for m in tagged}
        assert hits_add and all(by_id[s].line == LINE_ZERO_ADD
                                for s in hits_add), "INT 5 + 0 的 +→− 应剪"
        assert hits_sub and all(by_id[s].line == LINE_ZERO_SUB
                                for s in hits_sub), "INT 7 − 0 的 −→+ 应剪"

    def test_string_concat_and_format_pruned(self):
        tagged, result = _run()
        concat = _ids_by_rule(result, "EQ_AOR_STRING_CONCAT")
        fmt = _ids_by_rule(result, "EQ_AOR_FORMAT_PERCENT")
        by_id = {m.stable_id: m for m in tagged}
        assert concat and all(by_id[s].line == LINE_CONCAT
                              for s in concat), "字符串拼接 + 全变体剪"
        assert fmt and all(by_id[s].line == LINE_FORMAT
                           for s in fmt), "格式串 % 全变体剪"

    def test_armswap_symmetric_pruned(self):
        tagged, result = _run()
        assert _ids_by_rule(result, "EQ_ARMSWAP_SYMMETRIC"), \
            "两臂相同的三元交换应剪"


class TestStableIdsAndSwitch:
    def test_pruned_sites_keep_ids_no_shift(self):
        tagged_on, _result_on = _run()
        tagged_off, _result_off = _run(enabled=False)
        assert [m.stable_id for m in tagged_on] == \
            [m.stable_id for m in tagged_off], "剪枝保留 stable id，无位移"

    def test_master_switch_off_disables_all(self):
        tagged, result = _run(enabled=False)
        assert result.matches == {}
        assert result.system_pruned["enabled"] is False

    def test_env_switch_gqt_mutation_equivalence(self, monkeypatch):
        monkeypatch.setenv("GQT_MUTATION_EQUIVALENCE", "0")
        assert resolve_enabled() is False
        monkeypatch.setenv("GQT_MUTATION_EQUIVALENCE", "1")
        assert resolve_enabled() is True
        monkeypatch.delenv("GQT_MUTATION_EQUIVALENCE")
        assert resolve_enabled() is True

    def test_old_prune_env_is_never_read(self, monkeypatch):
        for val in ("1", "0", "true", "garbage"):
            monkeypatch.setenv("GQT_MUTATION_EQUIV_PRUNE", val)
            tagged, result = _run()
            assert result.matches, \
                f"GQT_MUTATION_EQUIV_PRUNE={val} 不得改变行为（B7）"


class TestInferredStringType:
    def test_inferred_string_literal_variants_pruned(self):
        """L18：`var s := "ab"` 由字符串字面量推断 String——与空串比较的
        等价变体同样剪。"""
        src = ('extends RefCounted\n\nfunc f() -> bool:\n'
               '\tvar s := "ab"\n'
               '\tif s == "":\n\t\treturn true\n\treturn false\n')
        tagged, result = _run(src)
        hits = _ids_by_rule(result, "EQ_EMPTY_STRING_ORDER")
        assert hits, "推断 String 与空串比较应剪等价变体"

    def test_ctor_inferred_string_variants_pruned(self):
        """`var s := String()` / 显式 String() 构造推断同样成立。"""
        src = ('extends RefCounted\n\nfunc f() -> bool:\n'
               '\tvar s: String = String()\n'
               '\tif s == "":\n\t\treturn true\n\treturn false\n')
        tagged, result = _run(src)
        assert _ids_by_rule(result, "EQ_EMPTY_STRING_ORDER")


# ---------------------------------------------------------------------------
# B9/§SPEC-034（R7 口径修正）：Object 关系序只保对称变体——正向证明
# （引擎 Object 派生内置类白名单 / class_name 项目类）才剪；内置值类型
# （Vector/Rect/Transform/Color/RID/NodePath）、枚举与判不了的照旧生成。
# ---------------------------------------------------------------------------

SRC_B9 = '''class_name Box

const AFFINITY_PREVIEW_PREFIX := "aff:"

enum Mode { A, B }


func _stack_takes(other: Box, item: Box) -> bool:
\tif other == item:
\t\treturn false
\tif other != item:
\t\treturn true
\treturn false


func node_cmp(a: Node, b: Node) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_v2(a: Vector2, b: Vector2) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_v2i(a: Vector2i, b: Vector2i) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_v3(a: Vector3, b: Vector3) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_r2(a: Rect2, b: Rect2) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_t2(a: Transform2D, b: Transform2D) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_color(a: Color, b: Color) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_rid(a: RID, b: RID) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_nodepath(a: NodePath, b: NodePath) -> bool:
\tif a == b:
\t\treturn true
\treturn false


func cmp_mode(mode: Mode) -> bool:
\tif mode == Mode.A:
\t\treturn true
\treturn false


func preview(parts) -> String:
\treturn AFFINITY_PREVIEW_PREFIX + str(parts)


func unknown_cmp(a, b) -> bool:
\tif a == b:
\t\treturn true
\tif a != b:
\t\treturn false
\treturn true


func unknown_cat(a, b) -> String:
\treturn a + b
'''

# 不剪的内置值类型（R7 反例清单：有序分量比较合法 / 枚举=int / 拿不准
# 的 RID 一律按「不剪」——不缩小算子面）
_B9_VALUE_TYPES = (
    ("cmp_v2", "Vector2"), ("cmp_v2i", "Vector2i"), ("cmp_v3", "Vector3"),
    ("cmp_r2", "Rect2"), ("cmp_t2", "Transform2D"),
    ("cmp_color", "Color"), ("cmp_rid", "RID"),
    ("cmp_nodepath", "NodePath"),
)


def _b9_line_of(fragment, src_filter=None):
    lines = SRC_B9.splitlines()
    if src_filter is None:
        hits = [i for i, ln in enumerate(lines, start=1) if fragment in ln]
    else:
        f0 = next(i for i, ln in enumerate(lines, start=1)
                  if f"func {src_filter}(" in ln)
        end = next((i for i in range(f0 + 1, len(lines) + 1)
                    if lines[i - 1].startswith(("func ", "class "))),
                   len(lines) + 1)
        hits = [i for i in range(f0, end) if fragment in lines[i - 1]]
    assert len(hits) == 1, f"{fragment!r} 定位失败: {hits}"
    return hits[0]


def _b9_run(tmp_path: Path, src: str = SRC_B9):
    """B9 用例需要**真项目根**：Object 正向判定走 class_name 登记表
    （project_root 扫描），"/p" 这类假根登记为空 → 正例无法成立。"""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "box.gd").write_text(
        "class_name Box\nextends RefCounted\n", encoding="utf-8")
    (root / "x.gd").write_text(src, encoding="utf-8")
    _, _, tagged, scopes = build_manifest(src, "x.gd",
                                          _collect_mutations(src, "x.gd"))
    result = query_file(str(root), src, tagged, scopes=scopes)
    return tagged, result


class TestObjectOrderB9:
    def test_eq_ror_object_order(self, tmp_path: Path):
        """`other == item`（两侧静态类型为 class_name 项目类 Box，KOL
        `_stack_takes` 同形）：只保对称变体 `==→!=`；`<=`/`>=` 剪为
        EQ_ROR_OBJECT_ORDER。`!=` 位点对称的 `==` 保留、有序 `<`/`>` 剪。"""
        tagged, result = _b9_run(tmp_path)
        eq_line = _b9_line_of("if other == item:")
        ne_line = _b9_line_of("if other != item:")
        checked = 0
        for m in tagged:
            if m.kind != "ROR":
                continue
            if m.line == eq_line:
                checked += 1
                if m.mutated == "!=":
                    assert m.stable_id not in result.matches, m
                else:
                    assert m.stable_id in result.matches, m
                    assert _rule_of(result.matches[m.stable_id]) == \
                        "EQ_ROR_OBJECT_ORDER", m
            if m.line == ne_line:
                checked += 1
                if m.mutated == "==":
                    assert m.stable_id not in result.matches, m
                else:
                    assert m.stable_id in result.matches, m
                    assert _rule_of(result.matches[m.stable_id]) == \
                        "EQ_ROR_OBJECT_ORDER", m
        assert checked >= 5, f"ROR 变体覆盖不足: {checked}"

    def test_engine_object_class_pruned(self, tmp_path: Path):
        """引擎 Object 派生内置类（Node）同规则：有序变体剪。"""
        tagged, result = _b9_run(tmp_path)
        line = _b9_line_of("if a == b:", src_filter="node_cmp")
        for m in tagged:
            if m.kind == "ROR" and m.line == line:
                if m.mutated == "!=":
                    assert m.stable_id not in result.matches, m
                else:
                    assert m.stable_id in result.matches, m

    def test_value_types_and_enum_never_pruned(self, tmp_path: Path):
        """R7 反例（不缩小算子面）：Vector2/2i/3、Rect2、Transform2D、
        Color、RID、NodePath 的 `==` 位点三个变体全在；枚举（=int）
        同样全在。RID/拿不准的内置类型按「不剪」——黑名单口径会把
        它们误剪（R6 复核 HIGH 实证）。"""
        tagged, result = _b9_run(tmp_path)
        lines = [_b9_line_of(f"func {fn}(") + 1 for fn, _t in _B9_VALUE_TYPES]
        lines.append(_b9_line_of("if mode == Mode.A:"))
        for m in tagged:
            if m.kind == "ROR" and m.line in lines:
                assert m.stable_id not in result.matches, \
                    f"L{m.line} {m.original}→{m.mutated} 不应剪"

    def test_untyped_operands_still_generate_all(self, tmp_path: Path):
        """类型判不了 → 全表照旧生成（§SPEC-034 反例）。"""
        tagged, result = _b9_run(tmp_path)
        eq_line = _b9_line_of("if a == b:", src_filter="unknown_cmp")
        ne_line = _b9_line_of("if a != b:", src_filter="unknown_cmp")
        for m in tagged:
            if m.kind == "ROR" and m.line in (eq_line, ne_line):
                assert m.stable_id not in result.matches, m


class TestStringConstConcatB9:
    def test_const_string_name_concat_variants_pruned(self, tmp_path: Path):
        """String 常量名参与的拼接（KOL `AFFINITY_PREVIEW_PREFIX + …`
        同形）：`+` 的 `-`/`*`/`/` 变体剪为 EQ_AOR_STRING_CONCAT。"""
        tagged, result = _b9_run(tmp_path)
        concat_line = _b9_line_of("AFFINITY_PREVIEW_PREFIX +")
        aor = [m for m in tagged if m.line == concat_line and m.kind == "AOR"]
        assert aor, "拼接位点必须有 AOR 变体"
        for m in aor:
            assert m.stable_id in result.matches, (m.stable_id, m.mutated)
            assert _rule_of(result.matches[m.stable_id]) == \
                "EQ_AOR_STRING_CONCAT", m

    def test_untyped_concat_still_generates(self, tmp_path: Path):
        """类型判不了的 `+` → AOR 变体照旧生成（§SPEC-034 反例）。"""
        tagged, result = _b9_run(tmp_path)
        concat_line = _b9_line_of("return a + b")
        aor = [m for m in tagged if m.line == concat_line and m.kind == "AOR"]
        assert aor
        for m in aor:
            assert m.stable_id not in result.matches, (m.stable_id, m.mutated)
