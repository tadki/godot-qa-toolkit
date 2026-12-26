"""SEE-1756 §SPEC-031（Harden）——gdstatic 低覆盖路径的直接用例。

§SPEC-031 低覆盖清单（tidy2 拆分产物）：``_resolve_decl_type``、
``_member_type``、``_iterable_element_type``、``_script_intros``。
全部为行为断言：给定声明事件/脚本/工程，断言解析出的类型。
"""


from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import gdstatic


class TestResolveDeclType:
    # 事件形如 (line, name, type, func)；func=None 为类级声明。
    def test_same_function_nearest_decl_before_use_wins(self):
        events = [(2, "x", "int", "f"), (4, "x", "String", "f")]
        assert gdstatic._resolve_decl_type(events, "f", 5) == "String"
        assert gdstatic._resolve_decl_type(events, "f", 3) == "int"

    def test_decl_after_use_line_falls_to_unique_decl_conservatively(self):
        """同函数声明在使用行之后 → 局部候选为空 → 跨函数唯一声明的
        保守回退仍按该声明判（旧口径：不猜多义）。"""
        events = [(7, "x", "String", "f")]
        assert gdstatic._resolve_decl_type(events, "f", 5) == "String"

    def test_class_level_decl_is_fallback(self):
        events = [(1, "x", "float", None), (4, "x", "String", "other_fn")]
        assert gdstatic._resolve_decl_type(events, "f", 5) == "float"

    def test_cross_function_unique_decl_conservative_fallback(self):
        events = [(2, "x", "bool", "a"), (9, "x", "bool", "b")]
        assert gdstatic._resolve_decl_type(events, "f", 5) == "bool"

    def test_inconsistent_cross_function_decls_yield_none(self):
        events = [(2, "x", "bool", "a"), (9, "x", "String", "b")]
        assert gdstatic._resolve_decl_type(events, "f", 5) is None

    def test_no_events_yields_none(self):
        assert gdstatic._resolve_decl_type([], "f", 5) is None


BOX_GD = "class_name Box\n\nvar label: StringName\nvar count := 0\n"
USER_GD = (
    "extends RefCounted\n"
    "\n"
    "var arr: Array[StringName] = []\n"
    "\n"
    "func pick(x: int) -> StringName:\n"
    "\tfor item in arr:\n"
    "\t\tprint(item)\n"
    "\treturn &\"\"\n"
)


class TestMemberType:
    @pytest.fixture()
    def project(self, tmp_path):
        (tmp_path / "box.gd").write_text(BOX_GD, encoding="utf-8")
        return str(tmp_path)

    def test_member_annotation_type_resolved(self, project):
        assert gdstatic._member_type(project, "Box", "label", 0) \
            == "StringName"

    def test_untyped_member_returns_none(self, project):
        assert gdstatic._member_type(project, "Box", "count", 0) is None

    def test_unknown_class_returns_none(self, project):
        assert gdstatic._member_type(project, "NoSuchClass", "label", 0) \
            is None

    def test_unknown_member_returns_none(self, project):
        assert gdstatic._member_type(project, "Box", "ghost", 0) is None


class TestIterableElementType:
    def test_array_stringname_element_is_stringname(self, tmp_path):
        src = "var arr: Array[StringName] = []\nfor item in arr:\n\tpass\n"
        assert gdstatic._iterable_element_type("arr", src, str(tmp_path),
                                               0) == "StringName"

    def test_array_string_element_is_string(self, tmp_path):
        src = "var names: Array[String] = []\nfor n in names:\n\tpass\n"
        assert gdstatic._iterable_element_type("names", src, str(tmp_path),
                                               0) == "String"

    def test_untyped_iterable_yields_empty(self, tmp_path):
        src = "var stuff = []\nfor s in stuff:\n\tpass\n"
        assert gdstatic._iterable_element_type("stuff", src, str(tmp_path),
                                               0) == ""

    def test_depth_exhausted_yields_empty(self, tmp_path):
        src = "var arr: Array[StringName] = []\n"
        limit = gdstatic._MAX_RESOLVE_DEPTH
        assert gdstatic._iterable_element_type("arr", src, str(tmp_path),
                                               limit) == ""


class TestScriptIntros:
    def test_typed_introductions_read_from_script(self, tmp_path):
        script = tmp_path / "box.gd"
        script.write_text(BOX_GD, encoding="utf-8")
        intros = gdstatic._script_intros(str(script), str(tmp_path), 0)
        assert intros.get("label") == {"StringName"}

    def test_unreadable_script_yields_empty(self, tmp_path):
        intros = gdstatic._script_intros(str(tmp_path / "missing.gd"),
                                         str(tmp_path), 0)
        assert intros == {}

    def test_intros_cover_member_variable(self, tmp_path, monkeypatch):
        script = tmp_path / "box.gd"
        script.write_text("class_name Box\nvar arr: Array[String] = []\n",
                          encoding="utf-8")
        intros = gdstatic._script_intros(str(script), str(tmp_path), 0)
        assert intros.get("arr") == {"Array[String]"}


def test_member_type_drives_dotted_static_expr_type(tmp_path, monkeypatch):
    """端到端：项目类成员经 _member_type 解析（B8/R7 链路的行为面）。"""
    monkeypatch.setattr(gdstatic, "_class_script_maps", {})
    (tmp_path / "box.gd").write_text(BOX_GD, encoding="utf-8")
    src = "var box: Box\nfunc go() -> void:\n\tprint(box.label)\n"
    assert gdstatic.static_expr_type(src, "box.label", str(tmp_path)) \
        == "StringName"
