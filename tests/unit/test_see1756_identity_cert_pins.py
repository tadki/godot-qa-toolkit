"""SEE-1756 §SPEC-031（Harden）——identity 低覆盖路径与位点身份比较钉。

§SPEC-031 低覆盖清单（tidy2 拆分产物）：``_minus_boundaries_binary``、
``_call_targets``；外加 ``ops.site_fields_equal`` 缺属性即抛
``AttributeError`` 的钉（tidy2 微修后的严格取值口径：不确定就不签）。
"""

import pytest

from godot_qa_toolkit.mutation import identity
from godot_qa_toolkit.mutation.ops import site_fields_equal


class TestMinusBoundariesBinary:
    def test_identifier_chars_on_both_sides_is_binary(self):
        assert identity._minus_boundaries_binary("a-b", 1) is True
        assert identity._minus_boundaries_binary("hp-1", 2) is True

    def test_underscore_counts_as_identifier_char(self):
        assert identity._minus_boundaries_binary("a_b-c", 3) is True
        assert identity._minus_boundaries_binary("a-_b", 1) is True

    def test_space_before_is_unary(self):
        assert identity._minus_boundaries_binary("return -b", 7) is False

    def test_space_after_is_unary(self):
        assert identity._minus_boundaries_binary("a - b", 2) is False

    def test_open_paren_before_is_unary(self):
        assert identity._minus_boundaries_binary("(-b)", 1) is False

    def test_start_of_text_is_unary(self):
        assert identity._minus_boundaries_binary("-b", 0) is False

    def test_end_of_text_is_not_binary(self):
        assert identity._minus_boundaries_binary("a-", 1) is False

    def test_digit_after_is_binary(self):
        assert identity._minus_boundaries_binary("n-2", 1) is True


class TestCallTargets:
    def test_collects_plain_call_names(self):
        targets = identity._call_targets("\thelper(1)\n\tother()")
        assert targets == {"helper", "other"}

    def test_definition_lines_count_as_conservative_superset(self):
        """闭包游走按 `name(` 保守超集收集：func 定义行上的名字也在内
        （宁可多留，不减够不着的函数——不确定不收窄）。"""
        assert "go" in identity._call_targets("func go():\n\tpass")

    def test_keywords_are_excluded(self):
        targets = identity._call_targets("if (x):\n\twhile (y):\n\t\tpass")
        assert "if" not in targets and "while" not in targets

    def test_language_builtins_are_excluded(self):
        targets = identity._call_targets("preload(res://a.gd)\ncall(\"f\")\n"
                                         "str(3)")
        assert targets == set()

    def test_no_calls_yields_empty(self):
        assert identity._call_targets("var x = 1\n") == set()

    def test_names_inside_strings_still_match_form(self):
        targets = identity._call_targets("var s = \"hook(\"\nhook()")
        assert targets == {"hook"}


class TestSiteFieldsEqualStrict:
    def _mapping(self):
        return {"column": 11, "kind": "ROR", "operator": "==",
                "original": "!=", "mutated": ">"}

    def test_equal_fields_match(self):
        mutant = type("M", (), self._mapping())()
        assert site_fields_equal(self._mapping(), mutant,
                                 ("column", "kind", "operator",
                                  "original", "mutated")) is True

    def test_mismatched_field_does_not_match(self):
        mutant = type("M", (), dict(self._mapping(), kind="AOR"))()
        assert site_fields_equal(self._mapping(), mutant,
                                 ("column", "kind")) is False

    def test_missing_mutant_attribute_raises(self):
        """钉（tidy2 微修口径）：位点属性侧缺属性即抛 AttributeError——
        本比较是按 id 复用前的签名闸，不确定就不签（拿 None 去比会
        把缺属性漂移错签成相符）。"""
        mapping = self._mapping()
        mutant = type("M", (), {"column": 11, "kind": "ROR",
                                "original": "!=", "mutated": ">"})()
        with pytest.raises(AttributeError):
            site_fields_equal(mapping, mutant,
                              ("column", "kind", "operator",
                               "original", "mutated"))
