"""SEE-1756 §SPEC-031（Harden）——equivalent 低覆盖路径的直接用例。

§SPEC-031 低覆盖清单（tidy2 拆分产物）：``_validate_entry_payload``、
``_operand_expr_text``、``stderr_disclose``。schema 校验经公开入口
``load_project_ledger`` 断言具名失败；表达式文本与 stderr 披露直接断言。
"""

import json

import pytest

from godot_qa_toolkit.mutation import equivalent


VALID_ENTRY = {
    "match": {"file": "res://src/hero.gd", "scope_id": "res://src/hero.gd::hp",
              "scope_hash": "abc", "site_index": 3, "line": 12, "column": 20,
              "kind": "ROR", "operator": "==", "original": "!=",
              "mutated": ">"},
    "category": "data_convention",
    "reason": "hp is clamped upstream by design",
    "premise": "clamp() runs before every comparison",
    "guard_tests": ["res://tests/test_hp_guard.gd"],
    "registered_by": "jerry",
    "date": "2026-12-17",
    "review_status": "accepted",
}


def _write_ledger(tmp_path, entry):
    doc = {"schema": equivalent.PROJECT_LEDGER_SCHEMA, "entries": [entry]}
    path = tmp_path / equivalent.PROJECT_LEDGER_NAME
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


class TestValidateEntryPayload:
    def test_valid_entry_loads(self, tmp_path):
        _write_ledger(tmp_path, dict(VALID_ENTRY))
        assert equivalent.load_project_ledger(str(tmp_path)) \
            == [dict(VALID_ENTRY)]

    def test_match_not_an_object_fails_loud(self, tmp_path):
        entry = dict(VALID_ENTRY, match="res://src/hero.gd")
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError, match="match"):
            equivalent.load_project_ledger(str(tmp_path))

    def test_match_missing_field_names_the_field(self, tmp_path):
        entry = json.loads(json.dumps(VALID_ENTRY))
        del entry["match"]["mutated"]
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError,
                           match="'mutated'"):
            equivalent.load_project_ledger(str(tmp_path))

    def test_empty_reason_fails_loud(self, tmp_path):
        entry = dict(VALID_ENTRY, reason="")
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError,
                           match="reason"):
            equivalent.load_project_ledger(str(tmp_path))

    def test_non_string_date_fails_loud(self, tmp_path):
        entry = dict(VALID_ENTRY, date=20261217)
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError, match="date"):
            equivalent.load_project_ledger(str(tmp_path))

    def test_guard_tests_with_non_string_fails_loud(self, tmp_path):
        entry = dict(VALID_ENTRY, guard_tests=["res://tests/a.gd", 3])
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError,
                           match="guard_tests"):
            equivalent.load_project_ledger(str(tmp_path))

    def test_guard_tests_not_a_list_fails_loud(self, tmp_path):
        entry = dict(VALID_ENTRY, guard_tests="res://tests/a.gd")
        _write_ledger(tmp_path, entry)
        with pytest.raises(equivalent.EquivalenceLedgerError,
                           match="guard_tests"):
            equivalent.load_project_ledger(str(tmp_path))


class _Node:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class TestOperandExprText:
    def test_name_token_takes_value(self):
        node = _Node(value="hardware_id")
        assert equivalent._operand_expr_text(node, "x = hardware_id",
                                             "NAME") == "hardware_id"

    def test_getattr_tree_slices_source_by_meta(self):
        node = _Node(data="getattr", value=None, meta=_Node(start_pos=4,
                                                            end_pos=26),
                     children=[])
        src = "x = reflection.hardware_id"
        assert equivalent._operand_expr_text(node, src, "DEFAULT") \
            == "reflection.hardware_id"

    def test_getattr_without_meta_joins_children(self):
        kid1 = _Node(value="reflection")
        kid2 = _Node(value="hardware_id")
        node = _Node(data="getattr", value=None, meta=None,
                     children=[kid1, kid2])
        assert equivalent._operand_expr_text(node, "x", "DEFAULT") \
            == "reflection.hardware_id"

    def test_non_name_non_getattr_yields_value_as_is(self):
        node = _Node(value=None, data="default", children=[])
        assert equivalent._operand_expr_text(node, "x", "NUMBER") is None


class TestStderrDisclose:
    def test_ledger_file_disclosed_once_with_count(self, tmp_path, capsys):
        _write_ledger(tmp_path, dict(VALID_ENTRY))
        equivalent.stderr_disclose(str(tmp_path))
        err = capsys.readouterr().err
        assert "1 entry" in err
        assert str(tmp_path / equivalent.PROJECT_LEDGER_NAME) in err

    def test_two_entries_pluralized(self, tmp_path, capsys):
        doc = {"schema": equivalent.PROJECT_LEDGER_SCHEMA,
               "entries": [dict(VALID_ENTRY), dict(VALID_ENTRY)]}
        (tmp_path / equivalent.PROJECT_LEDGER_NAME).write_text(
            json.dumps(doc), encoding="utf-8")
        equivalent.stderr_disclose(str(tmp_path))
        assert "2 entries" in capsys.readouterr().err

    def test_no_ledger_file_is_silent(self, tmp_path, capsys):
        equivalent.stderr_disclose(str(tmp_path))
        assert capsys.readouterr().err == ""

    def test_invalid_json_is_silent(self, tmp_path, capsys):
        (tmp_path / equivalent.PROJECT_LEDGER_NAME).write_text(
            "{not json", encoding="utf-8")
        equivalent.stderr_disclose(str(tmp_path))
        assert capsys.readouterr().err == ""
