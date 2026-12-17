"""SEE-1756 §SPEC-031（Harden）——函数级位点测试组解析的直接用例。

对照表 §9.1「位点测试组解析——函数级」一行此前标「待 Harden 补」：
``planner._site_fn_granularity`` / ``planner._fn_group_of``（Tidy 第 2 轮
拆分产物）没有直接用例（读数覆盖率 4%）。本文件补上——全部为行为断言：
输入函数组注册表/选面元数据，断言每位点的测试组摘要与选面脚本。
"""

from godot_qa_toolkit.mutation import planner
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
        calls = []

        def fake_resolve(project_root, target_file, fid, file_selection=None):
            calls.append(fid)
            tests = {ALPHA_FID: ["res://tests/test_a.gd"],
                     BETA_FID: ["res://tests/test_b.gd"]}.get(fid, [])
            return {"source": "runtime_mapping", "tests": list(tests)}

        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.truth_select.resolve_function_selection",
            fake_resolve)
        mutants = [_mutant(4, "c.gd#func:alpha#1"),
                   _mutant(6, "c.gd#func:beta#1")]
        faces, selections, mapped = planner._site_fn_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC, "res://calc.gd",
            self._meta(tmp_path), mutants)
        assert faces is not None and selections is not None
        assert mapped is None
        assert faces["c.gd#func:alpha#1"] == planner.store_face_digest(
            None, ["res://tests/test_a.gd"])
        assert faces["c.gd#func:beta#1"] == planner.store_face_digest(
            None, ["res://tests/test_b.gd"])
        assert selections["c.gd#func:alpha#1"] == ["res://tests/test_a.gd"]
        assert selections["c.gd#func:beta#1"] == ["res://tests/test_b.gd"]
        assert sorted(calls) == sorted([ALPHA_FID, BETA_FID])

    def test_function_without_mapped_tests_is_absent(
            self, tmp_path, monkeypatch):
        def fake_resolve(project_root, target_file, fid, file_selection=None):
            return {"source": "runtime_mapping", "tests": []}

        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.truth_select.resolve_function_selection",
            fake_resolve)
        faces, selections, _mapped = planner._site_fn_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC, "res://calc.gd",
            self._meta(tmp_path), [_mutant(4, "c.gd#func:alpha#1")])
        assert faces is None and selections is None

    def test_selection_error_treated_as_no_tests(self, tmp_path,
                                                 monkeypatch):
        from godot_qa_toolkit.mutation.truth_select import MutationSelectionError

        def fake_resolve(project_root, target_file, fid, file_selection=None):
            raise MutationSelectionError("ambiguous_test_names", "[]")

        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.truth_select.resolve_function_selection",
            fake_resolve)
        faces, selections, _mapped = planner._site_fn_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC, "res://calc.gd",
            self._meta(tmp_path), [_mutant(4, "c.gd#func:alpha#1")])
        assert faces is None and selections is None

    def test_same_function_resolved_once_and_shared(
            self, tmp_path, monkeypatch):
        calls = []

        def fake_resolve(project_root, target_file, fid, file_selection=None):
            calls.append(fid)
            return {"source": "runtime_mapping",
                    "tests": ["res://tests/test_a.gd"]}

        monkeypatch.setattr(
            "godot_qa_toolkit.mutation.truth_select.resolve_function_selection",
            fake_resolve)
        mutants = [_mutant(3, "c.gd#func:alpha#1"),
                   _mutant(4, "c.gd#func:alpha#2")]
        faces, selections, _mapped = planner._site_fn_granularity(
            str(tmp_path), tmp_path / "calc.gd", SRC, "res://calc.gd",
            self._meta(tmp_path), mutants)
        assert faces["c.gd#func:alpha#1"] == faces["c.gd#func:alpha#2"]
        assert calls == [ALPHA_FID]
