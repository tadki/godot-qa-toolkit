"""SEE-1756 §SPEC-031（Harden）——函数级位点测试组解析的直接用例。

对照表 §9.1「位点测试组解析——函数级」一行此前标「待 Harden 补」：
``planner._site_fn_granularity`` / ``planner._fn_group_of``（Tidy 第 2 轮
拆分产物）没有直接用例（读数覆盖率 4%）。本文件补上——全部为行为断言：
输入函数组注册表/选面元数据，断言每位点的测试组摘要与选面脚本。
"""

from godot_qa_toolkit.mutation import planner
from godot_qa_toolkit.mutation import truth_select as truth_select_mod
from godot_qa_toolkit.mutation.ops import Mutant
from godot_qa_toolkit.registry.functions import build_file_registry

SRC = (
    "extends RefCounted\n"
    "\n"
    "func alpha(a: int) -> int:\n"
    "\treturn a + 1\n"
    "\n"
    "func beta(b: int) -> int:\n"
    "\treturn b + 2\n"
)

ALPHA_FID = "res://calc.gd::alpha"
BETA_FID = "res://calc.gd::beta"


def _mutant(line: int, sid: str) -> Mutant:
    scope = "res://calc.gd::alpha" if "alpha" in sid else "res://calc.gd::beta"
    return Mutant(file="calc.gd", line=line, column=11, operator="AOR",
                  original="+", mutated="-", kind="AOR").with_scope(
        scope, 1, sid)


def _registry() -> dict:
    return build_file_registry(SRC, file_label="res://calc.gd")


class TestFnGroupOf:
    def test_line_inside_function_returns_its_fid(self):
        reg = _registry()
        assert planner._fn_group_of(reg, _mutant(4, "c.gd#func:alpha#1")) \
            == ALPHA_FID
        assert planner._fn_group_of(reg, _mutant(6, "c.gd#func:beta#1")) \
            == BETA_FID

    def test_line_outside_any_instrumentable_entry_returns_empty(self):
        reg = _registry()
        assert planner._fn_group_of(reg, _mutant(1, "c.gd#file#1")) == ""

    def test_entry_boundary_lines_inclusive(self):
        reg = _registry()
        assert planner._fn_group_of(reg, _mutant(3, "c.gd#func:alpha#2")) \
            == ALPHA_FID
        assert planner._fn_group_of(reg, _mutant(4, "c.gd#func:alpha#3")) \
            == ALPHA_FID

    def test_non_instrumentable_entry_is_skipped(self):
        reg = _registry()
        reg["entries"].insert(0, {
            "fid": "res://calc.gd::<top>", "kind": "top",
            "instrumentable": False, "start_line": 1, "end_line": 7,
        })
        assert planner._fn_group_of(reg, _mutant(4, "c.gd#func:alpha#1")) \
            == ALPHA_FID


class TestSiteGranularityFnGates:
    """入口门（site_granularity）：模式/映射源/映射路径三道前置。"""

    def test_non_mapping_source_yields_none(self, tmp_path):
        meta = {"source": "file_glob", "tests": [], "tests_glob": "res://t/",
                "mapping": {"path": str(tmp_path / "map.json")}}
        faces, selections, mapped, _instrumentable = planner.site_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC,
            [_mutant(4, "c.gd#func:alpha#1")], meta, select_mode="fn")
        assert faces is None and selections is None and mapped is None

    def test_missing_mapping_path_yields_none(self, tmp_path):
        meta = {"source": "runtime_mapping", "tests": [],
                "tests_glob": None, "mapping": {}}
        faces, selections, mapped, _instrumentable = planner.site_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC,
            [_mutant(4, "c.gd#func:alpha#1")], meta, select_mode="fn")
        assert faces is None and selections is None and mapped is None

    def test_unsupported_mode_yields_none(self, tmp_path):
        meta = {"source": "runtime_mapping", "tests": [],
                "tests_glob": None, "mapping": {"path": "m"}}
        faces, selections, mapped, _instrumentable = planner.site_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC,
            [_mutant(4, "c.gd#func:alpha#1")], meta, select_mode="full")
        assert faces is None and selections is None and mapped is None


class TestSiteFnGranularity:
    def _meta(self, tmp_path):
        return {"source": "runtime_mapping",
                "tests": [],
                "tests_glob": None,
                "mapping": {"path": str(tmp_path / "map.json")}}

    def test_faces_and_selections_follow_function_groups(
            self, tmp_path, monkeypatch):
        """B08-1 等价适配：数据源改账本事实包（真实种子 + functions 面），
        断言不变（_site_fn_granularity 现经 selection_facts +
        function_tests 纯推导；fn_cache 共享语义由下一用例钉）。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "tests" / "test_b.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        line_facts_map(
            proj,
            {"res://tests/test_a.gd::ta": {"calc.gd": [4]},
             "res://tests/test_b.gd::tb": {"calc.gd": [6]}},
            instrumentable={"calc.gd": [4, 6]},
            functions={"res://tests/test_a.gd::ta": [ALPHA_FID],
                       "res://tests/test_b.gd::tb": [BETA_FID]})
        mutants = [_mutant(4, "c.gd#func:alpha#1"),
                   _mutant(6, "c.gd#func:beta#1")]
        faces, selections, mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), mutants)
        assert faces is not None and selections is not None
        assert mapped is None
        assert faces["c.gd#func:alpha#1"] == planner.store_face_digest(
            None, ["res://tests/test_a.gd"])
        assert faces["c.gd#func:beta#1"] == planner.store_face_digest(
            None, ["res://tests/test_b.gd"])
        assert selections["c.gd#func:alpha#1"] == ["res://tests/test_a.gd"]
        assert selections["c.gd#func:beta#1"] == ["res://tests/test_b.gd"]

    def test_function_without_mapped_tests_is_absent(
            self, tmp_path, monkeypatch):
        """B08-1 等价适配：fn 无函数面 → 位点缺席（真实种子，函数面空）。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        line_facts_map(
            proj, {"res://tests/test_a.gd::ta": {"calc.gd": [4]}},
            instrumentable={"calc.gd": [4]})
        faces, selections, _mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), [_mutant(4, "c.gd#func:alpha#1")])
        assert faces is None and selections is None

    def test_selection_error_treated_as_no_tests(self, tmp_path,
                                                 monkeypatch):
        """B08-1 等价适配：歧义失配经事实包注入（ambiguous_test_names →
        位点缺席不抛）。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        line_facts_map(
            proj, {"res://tests/test_a.gd::ta": {"calc.gd": [4]}},
            instrumentable={"calc.gd": [4]})
        real_facts = truth_select_mod.selection_facts

        def ambiguous_facts(root, rel):
            facts = real_facts(root, rel)
            facts["test_functions"]["res://tests/test_a.gd::ta"] = \
                ["dup::a", "dup::b"]
            facts["mismatches"] = [{"identity": "x", "kind": "tests_face",
                                    "reason": "dup"}]
            facts["fresh"] = False
            return facts

        monkeypatch.setattr("godot_qa_toolkit.mutation.truth_select"
                            ".selection_facts", ambiguous_facts)
        faces, selections, _mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), [_mutant(4, "c.gd#func:alpha#1")])
        assert faces is None and selections is None

    def test_same_function_resolved_once_and_shared(
            self, tmp_path, monkeypatch):
        """B08-1 等价适配：共享语义改由「事实包单次装载」承载——计数锚
        = `selection_facts` 调用 1 次（两 mutant 同函数，fn_cache 共享）。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        line_facts_map(
            proj,
            {"res://tests/test_a.gd::ta": {"calc.gd": [3, 4]}},
            instrumentable={"calc.gd": [3, 4]},
            functions={"res://tests/test_a.gd::ta": [ALPHA_FID]})
        calls = []
        real_facts = truth_select_mod.selection_facts

        def counting_facts(root, rel):
            calls.append(rel)
            return real_facts(root, rel)

        monkeypatch.setattr("godot_qa_toolkit.mutation.truth_select"
                            ".selection_facts", counting_facts)
        mutants = [_mutant(3, "c.gd#func:alpha#1"),
                   _mutant(4, "c.gd#func:alpha#2")]
        faces, selections, _mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), mutants)
        assert faces["c.gd#func:alpha#1"] == faces["c.gd#func:alpha#2"]
        assert calls == ["res://calc.gd"]
