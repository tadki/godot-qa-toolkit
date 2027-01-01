"""SEE-1756 §SPEC-031（Harden）——函数级位点测试组解析的直接用例。

对照表 §9.1「位点测试组解析——函数级」一行此前标「待 Harden 补」：
``planner._site_fn_granularity`` / ``planner._fn_group_of``（Tidy 第 2 轮
拆分产物）没有直接用例（读数覆盖率 4%）。本文件补上——全部为行为断言：
输入函数组注册表/选面元数据，断言每位点的测试组摘要与选面脚本。
"""

import pytest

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
        """窄修 F1 恢复：monkeypatch 缝 = 公开函数
        `truth_select.resolve_function_selection`（E4a 计数 0）；断言每位
        点测试组摘要/选面脚本 + 被调 fid 清单（原语义逐字恢复）。"""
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
        called_fids: list[str] = []
        real_resolve = truth_select_mod.resolve_function_selection

        def counting_resolve(project_root, target_file, fid, **kw):
            called_fids.append(fid)
            return real_resolve(project_root, target_file, fid, **kw)

        monkeypatch.setattr(truth_select_mod,
                            "resolve_function_selection", counting_resolve)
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
        assert sorted(called_fids) == [ALPHA_FID, BETA_FID]

    def test_empty_tests_result_drops_site(self, tmp_path, monkeypatch):
        """窄修 F1 恢复：resolve_function_selection 返回 tests=[]（fn 无
        函数面 → file_fallback 空）→ 位点缺席。"""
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
        """窄修 F1 恢复：resolve_function_selection 抛
        MutationSelectionError → 按无测试处理（位点缺席，不向上抛）。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "tests" / "test_a.gd").write_text("extends GutTest\n",
                                                  encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        line_facts_map(
            proj, {"res://tests/test_a.gd::ta": {"calc.gd": [4]}},
            instrumentable={"calc.gd": [4]})

        def raising_resolve(*a, **k):
            raise truth_select_mod.MutationSelectionError(
                "ambiguous_test_names", "['test_a.gd']")

        monkeypatch.setattr(truth_select_mod,
                            "resolve_function_selection", raising_resolve)
        faces, selections, _mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), [_mutant(4, "c.gd#func:alpha#1")])
        assert faces is None and selections is None

    def test_same_function_resolved_once_and_shared(
            self, tmp_path, monkeypatch):
        """窄修 F1 恢复：fn_cache 共享判别锚 = 公开
        `resolve_function_selection` 调用次数（同函数两 mutant 恰 1 次；
        删 fn_cache 即红）。"""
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
        calls: list[str] = []
        real_resolve = truth_select_mod.resolve_function_selection

        def counting_resolve(project_root, target_file, fid, **kw):
            calls.append(fid)
            return real_resolve(project_root, target_file, fid, **kw)

        monkeypatch.setattr(truth_select_mod,
                            "resolve_function_selection", counting_resolve)
        mutants = [_mutant(3, "c.gd#func:alpha#1"),
                   _mutant(4, "c.gd#func:alpha#2")]
        faces, selections, _mapped = planner._site_fn_granularity(
            str(proj), proj / "calc.gd", SRC, "res://calc.gd",
            self._meta(proj), mutants)
        assert faces["c.gd#func:alpha#1"] == faces["c.gd#func:alpha#2"]
        assert calls == [ALPHA_FID]

    def test_fn_without_face_falls_back_to_file_selection(
            self, tmp_path):
        """窄修 F1 端到端判别①（真实账本种子）：目标函数无函数面但文件级
        选面非空 → resolve_function_selection 返回 file_fallback
        （tests=文件级选面）且 site_granularity fn 模式不再漏该位点。"""
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests" / "unit").mkdir(parents=True)
        (proj / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        # 行事实只种 line 3（alpha 函数体）但函数面为空（probe 记录无
        # functions）→ fn 级未命中；文件级选面由行事实给出 test_a。
        line_facts_map(
            proj, {"res://tests/unit/test_a.gd::ta": {"calc.gd": [3]}},
            instrumentable={"calc.gd": [3, 4, 6]})
        sel = truth_select_mod.resolve_function_selection(
            str(proj), str(proj / "calc.gd"), ALPHA_FID)
        assert sel["source"] == "file_fallback"
        assert sel["reason"] == "function_not_in_mapping"
        assert sel["tests"] == ["res://tests/unit/test_a.gd"]
        # site_granularity fn 模式（公开入口）：位点保留（文件级回退测试
        # 集）——selection_meta 用真实 resolve_selection 信封。
        file_sel = truth_select_mod.resolve_selection(
            str(proj), str(proj / "calc.gd"))
        assert file_sel["source"] == "runtime_mapping"
        meta = {"source": "runtime_mapping",
                "tests": file_sel["tests"],
                "tests_glob": file_sel["tests_glob"],
                "mapping": file_sel["mapping"]}
        faces, selections, _mapped, _inst = planner.site_granularity(
            str(proj), proj / "calc.gd", SRC,
            [_mutant(3, "c.gd#func:alpha#1")], meta, select_mode="fn")
        assert faces is not None and selections is not None
        assert selections["c.gd#func:alpha#1"] == \
            ["res://tests/unit/test_a.gd"]

    def test_ambiguous_scripts_fail_loud_and_site_drops(self, tmp_path):
        """窄修 G1（真实账本种子）：同名两目录测试脚本同测某函数 →
        resolve_function_selection 抛 MutationSelectionError（不误选部分
        脚本）；site_granularity 对该函数按无测试处理（歧义路径真正到达，
        非空回退恒真）。函数面种子 = `build_file_registry` 公开算出的 fid
        （仓相对口径，与 site_granularity 建注册表的 file_label 一致——
        首交误用 `res://` 前缀常量致对不上，Atlas G1 指正）。"""
        from godot_qa_toolkit.registry.functions import build_file_registry \
            as _bfr
        from tests.unit.attribution_fixtures import line_facts_map

        proj = tmp_path / "proj"
        (proj / "tests" / "unit").mkdir(parents=True)
        (proj / "tests" / "other").mkdir(parents=True)
        (proj / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        (proj / "tests" / "other" / "test_a.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        (proj / "calc.gd").write_text(SRC, encoding="utf-8")
        registry = _bfr(SRC, file_label="calc.gd")
        fid_alpha = next(e["fid"] for e in registry["entries"]
                         if e.get("instrumentable")
                         and e.get("kind") != "top"
                         and "alpha" in str(e.get("fid")))
        line_facts_map(
            proj, {"res://tests/unit/test_a.gd::ta": {"calc.gd": [4]},
                   "res://tests/other/test_a.gd::tb": {"calc.gd": [4]}},
            instrumentable={"calc.gd": [4]},
            functions={"res://tests/unit/test_a.gd::ta": [fid_alpha],
                       "res://tests/other/test_a.gd::tb": [fid_alpha]})
        with pytest.raises(
                truth_select_mod.MutationSelectionError) as ei:
            truth_select_mod.resolve_function_selection(
                str(proj), str(proj / "calc.gd"), fid_alpha)
        assert ei.value.reason == "ambiguous_test_names"
        # 窄修 G1：补 facts 路径断言（site_granularity 走的就是这条路径）。
        # 信封手工组装（同名两目录脚本在本场景文件级也歧义、resolve_selection
        # 先 fail-loud，真实链路 fn 级歧义仅在文件级无碰撞时到达——信封形态
        # 与 site_granularity 入参一致即可验 fn 级判定）。
        file_sel = {"source": "runtime_mapping", "zero_ref": False,
                    "tests": [], "tests_glob": None,
                    "mapping": {"path": str(
                        proj / ".qa-cache" / "ledger-v1")}}
        with pytest.raises(
                truth_select_mod.MutationSelectionError) as ei2:
            truth_select_mod.resolve_function_selection(
                str(proj), str(proj / "calc.gd"), fid_alpha,
                file_selection=file_sel,
                facts=truth_select_mod.selection_facts(
                    str(proj), "calc.gd"))
        assert ei2.value.reason == "ambiguous_test_names"
        faces, selections, _mapped, _inst = planner.site_granularity(
            str(proj), proj / "calc.gd", SRC,
            [_mutant(4, "c.gd#func:alpha#1")], self._meta(proj),
            select_mode="fn")
        assert faces is None and selections is None
