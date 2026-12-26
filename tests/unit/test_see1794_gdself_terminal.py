"""SEE-1804 §SPEC-004：闭包终端 = GUT 可执行测试；点开头目录不入索引。

实施计划 2.6/2.7：
- 终端判据由「``res://tests/`` 前缀」改为「``is_gut_executed``」（单源
  ``gutexec.face``，与 ``map_decision._gut_selection`` 同源）：helper 与
  mock 不再是终端、可穿透；GUT 会执行的测试仍是终端；
- 没配 ``.gutconfig.json`` 时沿用零配置默认判据（``tests/`` 树
  ``test_`` 前缀）；``tests.exclude`` 排除的目录可穿透；
- ``.gqt-scope.json`` 结构非法时 ``build_index`` 抛 ``ScopeError``；
- 点开头目录（含嵌套）不进 gdself 索引（只在索引层，不动 gdscan 枚举）。
"""


from __future__ import annotations


from pathlib import Path

import pytest

from godot_qa_toolkit.gdself import build_index, query_consumers
from godot_qa_toolkit.measurement.classify import ScopeError


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _toy(tmp_path: Path, gutconfig: "str | None" = None,
         scope: "str | None" = None) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "helpers").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text("[application]\n", encoding="utf-8")
    _write(root, "systems/gem.gd", "extends RefCounted\n")
    _write(root, "tests/helpers/gem_helper.gd",
           'const GEM := preload("res://systems/gem.gd")\n')
    _write(root, "tests/unit/test_gem.gd",
           'const H = preload("res://tests/helpers/gem_helper.gd")\n')
    if gutconfig is not None:
        (root / ".gutconfig.json").write_text(gutconfig, encoding="utf-8")
    if scope is not None:
        (root / ".gqt-scope.json").write_text(scope, encoding="utf-8")
    return root


# ---- 默认判据（无 gutconfig）下的 helper 穿透 --------------------------------


class TestHelperChainPenetrable:
    def test_helper_chain_reaches_executable_test(self, tmp_path):
        root = _toy(tmp_path)
        out = query_consumers(str(root), "res://systems/gem.gd",
                              root / "tests")
        by = {c["res"]: c for c in out["consumers"]}
        assert by["res://tests/helpers/gem_helper.gd"]["depth"] == 1
        assert by["res://tests/unit/test_gem.gd"]["depth"] == 2

    def test_executable_test_is_still_terminal(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_wrap.gd",
               'const T = preload("res://tests/unit/test_gem.gd")\n')
        out = query_consumers(str(root), "res://systems/gem.gd",
                              root / "tests", max_depth=3)
        assert {c["res"] for c in out["consumers"]} == \
            {"res://tests/helpers/gem_helper.gd",
             "res://tests/unit/test_gem.gd"}

    def test_missing_gutconfig_default_criterion_fields(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/helpers/orphan_helper.gd", "extends RefCounted\n")
        _write(root, "tests/unit/test_any.gd",
               'const H = preload("res://tests/helpers/orphan_helper.gd")\n')
        idx = build_index(str(root))
        assert idx["files"]["res://tests/unit/test_any.gd"]["gut_test"] is True
        assert idx["files"]["res://tests/helpers/orphan_helper.gd"][
            "gut_test"] is False
        out = query_consumers(str(root),
                              "res://tests/helpers/orphan_helper.gd",
                              root / "tests")
        assert [c["res"] for c in out["consumers"]] == \
            ["res://tests/unit/test_any.gd"]


# ---- gutconfig 面判据下的终端语义 --------------------------------------------


class TestGutconfigFaceTerminal:
    def test_executable_outside_tests_dir_is_terminal(self, tmp_path):
        root = _toy(
            tmp_path,
            gutconfig='{"dirs": ["suites"], "include_subdirs": true}')
        _write(root, "suites/test_suite.gd",
               'const GEM := preload("res://systems/gem.gd")\n')
        _write(root, "suites/suite_util.gd",
               'const S = preload("res://suites/test_suite.gd")\n')
        out = query_consumers(str(root), "res://systems/gem.gd",
                              root / "tests")
        assert {c["res"] for c in out["consumers"]} == \
            {"res://tests/helpers/gem_helper.gd",
             "res://tests/unit/test_gem.gd",
             "res://suites/test_suite.gd"}

    def test_test_prefixed_outside_gut_dirs_is_penetrable(self, tmp_path):
        root = _toy(tmp_path, gutconfig='{"dirs": ["suites"]}')
        _write(root, "suites/keeper.gd", "extends RefCounted\n")
        _write(root, "tests/unit/test_stray.gd",
               'var k = preload("res://suites/keeper.gd")\n')
        _write(root, "tests/unit/probe.gd",
               'const S = preload("res://tests/unit/test_stray.gd")\n')
        out = query_consumers(str(root), "res://suites/keeper.gd",
                              root / "tests")
        by = {c["res"]: c for c in out["consumers"]}
        assert by["res://tests/unit/test_stray.gd"]["depth"] == 1
        assert by["res://tests/unit/probe.gd"]["depth"] == 2

    def test_tests_exclude_dir_is_penetrable(self, tmp_path):
        scope = ('{"production": {"include":'
                 ' [{"kind": "dir", "value": "systems"}]},'
                 ' "tests": {"exclude": [{"kind": "dir",'
                 ' "value": "tests/bench",'
                 ' "reason": "manual bench fixtures"}]}}')
        root = _toy(
            tmp_path,
            gutconfig='{"dirs": ["tests"], "include_subdirs": true}',
            scope=scope)
        _write(root, "tests/bench/test_benchy.gd",
               'const G = preload("res://systems/gem.gd")\n')
        _write(root, "tests/bench/bench_util.gd",
               'const B = preload("res://tests/bench/test_benchy.gd")\n')
        out = query_consumers(str(root), "res://systems/gem.gd",
                              root / "tests")
        assert {c["res"] for c in out["consumers"]} == \
            {"res://tests/helpers/gem_helper.gd",
             "res://tests/unit/test_gem.gd",
             "res://tests/bench/test_benchy.gd",
             "res://tests/bench/bench_util.gd"}
        by = {c["res"]: c for c in out["consumers"]}
        assert by["res://tests/bench/test_benchy.gd"]["depth"] == 1
        assert by["res://tests/bench/bench_util.gd"]["depth"] == 2

    def test_invalid_scope_file_raises_scope_error(self, tmp_path):
        root = _toy(tmp_path)
        (root / ".gqt-scope.json").write_text(
            '{"production": {"include": []}}', encoding="utf-8")
        with pytest.raises(ScopeError):
            build_index(str(root))


# ---- 点开头目录排除 -----------------------------------------------------------


class TestDotDirExclusion:
    def test_dot_dirs_with_nesting_not_indexed(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, ".dev/tools/gen.gd",
               'const G = preload("res://systems/gem.gd")\n')
        _write(root, ".dev/nested/deep.gd", "extends RefCounted\n")
        index = build_index(str(root))
        assert not any(k.startswith("res://.dev/") for k in index["files"])
        out = query_consumers(str(root), "res://systems/gem.gd",
                              root / "tests")
        assert "res://.dev/tools/gen.gd" not in \
            {c["res"] for c in out["consumers"]}
