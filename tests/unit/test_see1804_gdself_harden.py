"""SEE-1804 §SPEC-008 硬化钉子（变异存活收敛）。

只断言公开外部行为；每个用例对应冻结位点清单 mutation-sites.json 中一个
首轮存活的变异体（M02/M05/M25/M34/M35/M36/M37/M42/M45）：
- % 字面量只走动态目录，不进 lits（故不入 query_targets 目标列表）；
- 通道二单引号实参照旧记录（user:// 兼容形）；
- query_targets 目标列表按 res 排序（混排索引内/外目标可分辨）；
- 字符串内转义引号不提前闭合区间（后续 res 字面量不丢）；
- 三引号文档串含内嵌引号时不破坏后续 load 的动态分类；
- EOF 未闭合串（含尾随转义）不致索引崩溃，区间保位；
- 点文件不是目录段，照常入索引；
- 零配置判据只认 tests/ 树（tests/ 外的 test_ 前缀脚本可穿透）；
- const 来源计入 per_source 的 S4（S3 不因 const 增计）。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.gdself import (
    build_index,
    query_consumers,
    query_targets,
)
from godot_qa_toolkit.mutation.gdself_stats import collect_stats


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _toy(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text("[application]\n", encoding="utf-8")
    _write(root, "systems/wand.gd", "extends RefCounted\n")
    return root


def _hits(out: dict) -> set[str]:
    return {c["res"] for c in out["consumers"]}


# ---- M02：% 字面量只走动态目录，不入 lits/query_targets ----------------------


class TestPercentLiteralNeverListed:
    def test_percent_literal_never_listed_as_target(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_dyn2.gd",
               'var p = load("res://systems/wand_%s.gd" % kind)\n')
        index = build_index(str(root))
        out = query_targets(str(root), "res://tests/unit/test_dyn2.gd",
                            index=index)
        assert "res://systems/wand_%s.gd" not in \
            [t["res"] for t in out["targets"]]
        idx_lits = index["files"]["res://tests/unit/test_dyn2.gd"]["lits"]
        assert "res://systems/wand_%s.gd" not in idx_lits


# ---- M05：通道二单引号实参（user:// 兼容形）照旧记录 -------------------------


class TestSingleQuotedNonResRecorded:
    def test_single_quoted_user_literal_recorded(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_sq_user.gd",
               "var f = load('user://save.cfg')\n")
        index = build_index(str(root))
        lits = index["files"]["res://tests/unit/test_sq_user.gd"]["lits"]
        assert "user://save.cfg" in lits


# ---- M25：混排索引内/外目标仍按 res 排序 ------------------------------------


class TestTargetsSortedMixed:
    def test_targets_sorted_mixed_indexed_unindexed(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_mix.gd",
               'var a = "res://systems/wand.gd"\n'
               'var b = "res://data/alpha.csv"\n')
        index = build_index(str(root))
        out = query_targets(str(root), "res://tests/unit/test_mix.gd",
                            index=index)
        res_list = [t["res"] for t in out["targets"]]
        assert res_list == ["res://data/alpha.csv", "res://systems/wand.gd"]


# ---- M34：字符串内转义引号不提前闭合区间 ------------------------------------


class TestEscapedQuoteSpans:
    def test_escaped_quote_inside_string_keeps_next_literal(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_esc.gd",
               'var q = "a\\"b"\n'
               'var p = "res://systems/wand.gd"\n')
        out = query_consumers(str(root), "res://systems/wand.gd",
                              root / "tests")
        assert "res://tests/unit/test_esc.gd" in _hits(out)


# ---- M35：三引号文档串含内嵌引号不破坏后续动态分类 ---------------------------


class TestDocstringInnerQuote:
    def test_docstring_inner_quote_keeps_dynamic_load(self, tmp_path):
        root = _toy(tmp_path)
        (root / "dd").mkdir()
        _write(root, "dd/one.gd", "extends RefCounted\n")
        _write(root, "tests/unit/test_doc.gd",
               '"""\nnote " quoted\n"""\n'
               'var p = load("res://dd/%s.gd" % kind)\n')
        out = query_consumers(str(root), "res://dd/one.gd", root / "tests")
        assert "res://tests/unit/test_doc.gd" in _hits(out)
        src = next(c for c in out["consumers"]
                   if c["res"] == "res://tests/unit/test_doc.gd")
        assert src["sources"] == ["dynamic"]


# ---- M36：EOF 未闭合串（尾随转义）区间保位，索引不崩 -------------------------


class TestUnterminatedStringTolerated:
    def test_unterminated_string_builds_index_and_queries(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_unterm.gd", 'var s = "abc\\')
        _write(root, "tests/unit/test_ok.gd",
               'var p = "res://systems/wand.gd"\n')
        index = build_index(str(root))
        assert index["files"]["res://tests/unit/test_unterm.gd"]["kind"] == \
            "gd"
        out = query_consumers(str(root), "res://systems/wand.gd",
                              root / "tests")
        assert "res://tests/unit/test_ok.gd" in _hits(out)


# ---- M37：点文件不是目录段，照常入索引 --------------------------------------


class TestDotFileStillIndexed:
    def test_dot_file_still_indexed_only_dirs_excluded(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/.hidden.gd", "extends RefCounted\n")
        index = build_index(str(root))
        assert "res://systems/.hidden.gd" in index["files"]
        assert index["files"]["res://systems/.hidden.gd"]["kind"] == "gd"


# ---- M42：零配置判据只认 tests/ 树，tests/ 外 test_ 前缀可穿透 ---------------


class TestZeroConfigPrefixOutsideTestsPenetrable:
    def test_zero_config_test_prefix_outside_tests_penetrable(
            self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tools/test_stray2.gd",
               'var w = "res://systems/wand.gd"\n')
        _write(root, "tests/unit/test_wand.gd",
               'const S2 = preload("res://tools/test_stray2.gd")\n')
        index = build_index(str(root))
        assert index["files"]["res://tools/test_stray2.gd"]["gut_test"] is \
            False
        out = query_consumers(str(root), "res://systems/wand.gd",
                              root / "tests")
        assert "res://tools/test_stray2.gd" in _hits(out)
        assert "res://tests/unit/test_wand.gd" in _hits(out)


# ---- M45：const 来源计入 per_source 的 S4，S3 不因 const 增计 ----------------


class TestConstSourceCountsUnderS4:
    def test_const_source_counts_under_s4(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/factory.gd",
               'const WAND_PATH := "res://systems/wand.gd"\n'
               "func _r():\n"
               "\treturn load(WAND_PATH)\n")
        _write(root, "tests/unit/test_dummy.gd", "extends RefCounted\n")
        stats = collect_stats(str(root))
        per_source = stats["scope_full_tree"]["per_source_any_hit"]
        assert per_source == {"S1": 0, "S2": 0, "S3": 0, "S4": 1,  # pin: implementation-behavior: per_source 常量来源在 S4 类计数 1 其余全 0
                              "dynamic": 0}
