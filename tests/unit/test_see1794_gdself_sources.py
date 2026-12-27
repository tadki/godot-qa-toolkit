"""SEE-1804 §SPEC-001：字符串路径源与常量路径展开。

索引源扩展语义（实施计划 2.1/2.2）：
- 注释之外、以 ``res://`` 开头、不含 ``%`` 的全部字符串字面量入路径表
  （单双引号都认；普通变量/字典值/FileAccess 实参等任意上下文）；
- 列 0 ``const 名字 = 单个字符串字面量`` 建常量表，``load(常量名)``
  解析到真实路径，来源标 ``const``（与 ``path`` 并存）；
- 注释里的路径、字符串中段出现的 ``res://`` 不入索引；含 ``%`` 的
  load 直参仍是动态目录兜底；load 实参是未声明常量名时不产生路径。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.gdself import (
    build_index,
    query_consumers,
)


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _toy(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "project.godot").write_text("[application]\n", encoding="utf-8")
    for name in ("alpha", "beta", "gamma", "delta", "epsilon", "zeta",
                 "eta", "theta"):
        _write(root, f"systems/{name}.gd", "extends RefCounted\n")
    return root


def _hits(out: dict) -> set[str]:
    return {c["res"] for c in out["consumers"]}


def _consumer_sources(out: dict, res: str) -> list:
    return next(c["sources"] for c in out["consumers"] if c["res"] == res)


# ---- 通道一：注释外的 res:// 完整字符串字面量 --------------------------------


class TestResStringLiteralsAnyContext:
    def test_plain_var_assignment_is_a_path_source(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_plain.gd",
               'var where = "res://systems/alpha.gd"\n')
        out = query_consumers(str(root), "res://systems/alpha.gd",
                              root / "tests")
        assert "res://tests/unit/test_plain.gd" in _hits(out)
        assert _consumer_sources(
            out, "res://tests/unit/test_plain.gd") == ["path"]

    def test_dict_value_and_fileaccess_arg_are_path_sources(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_misc.gd",
               'var table = {"a": "res://systems/beta.gd"}\n'
               "func _r():\n"
               '\treturn FileAccess.open("res://systems/gamma.gd",'
               " FileAccess.READ)\n")
        for target in ("res://systems/beta.gd", "res://systems/gamma.gd"):
            out = query_consumers(str(root), target, root / "tests")
            assert "res://tests/unit/test_misc.gd" in _hits(out)

    def test_single_quoted_literal_is_a_path_source(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_sq.gd",
               "var where = 'res://systems/delta.gd'\n")
        out = query_consumers(str(root), "res://systems/delta.gd",
                              root / "tests")
        assert "res://tests/unit/test_sq.gd" in _hits(out)

    def test_comment_path_not_indexed(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_cmt.gd",
               '# var p = "res://systems/epsilon.gd"\n'
               '# load("res://systems/epsilon.gd")\n')
        out = query_consumers(str(root), "res://systems/epsilon.gd",
                              root / "tests")
        assert "res://tests/unit/test_cmt.gd" not in _hits(out)
        idx = build_index(str(root))
        assert idx["files"]["res://tests/unit/test_cmt.gd"]["lits"] == []

    def test_res_mid_string_not_indexed(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_mid.gd",
               'var doc = "see res://systems/zeta.gd for details"\n')
        out = query_consumers(str(root), "res://systems/zeta.gd",
                              root / "tests")
        assert "res://tests/unit/test_mid.gd" not in _hits(out)

    def test_dir_form_literal_recorded_but_matches_no_file(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "tests/unit/test_dir.gd",
               'var base = "res://systems/"\n')
        out = query_consumers(str(root), "res://systems/alpha.gd",
                              root / "tests")
        assert "res://tests/unit/test_dir.gd" not in _hits(out)
        idx = build_index(str(root))
        assert "res://systems/" in \
            idx["files"]["res://tests/unit/test_dir.gd"]["lits"]


# ---- 通道二：常量表展开 ------------------------------------------------------


class TestConstTableExpansion:
    def test_load_const_resolves_with_const_and_path_sources(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/loader.gd",
               'const ALPHA_SCRIPT := "res://systems/alpha.gd"\n'
               "func _mk():\n\treturn load(ALPHA_SCRIPT).new()\n")
        out = query_consumers(str(root), "res://systems/alpha.gd",
                              root / "tests")
        assert "res://systems/loader.gd" in _hits(out)
        assert _consumer_sources(
            out, "res://systems/loader.gd") == ["const", "path"]

    def test_typed_const_string_decl_also_expands(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/typed.gd",
               'const BETA_SCRIPT: String = "res://systems/beta.gd"\n'
               "func _mk():\n\treturn load(BETA_SCRIPT).new()\n")
        out = query_consumers(str(root), "res://systems/beta.gd",
                              root / "tests")
        assert "res://systems/typed.gd" in _hits(out)
        assert _consumer_sources(
            out, "res://systems/typed.gd") == ["const", "path"]

    def test_const_decl_alone_is_only_a_path_source(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/decl.gd",
               'const GAMMA_SCRIPT := "res://systems/gamma.gd"\n')
        out = query_consumers(str(root), "res://systems/gamma.gd",
                              root / "tests")
        assert "res://systems/decl.gd" in _hits(out)
        assert _consumer_sources(
            out, "res://systems/decl.gd") == ["path"]

    def test_load_unknown_bare_name_yields_no_path(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/lost.gd",
               "func _mk():\n\treturn load(NOT_A_CONST_HERE).new()\n")
        out = query_consumers(str(root), "res://systems/theta.gd",
                              root / "tests")
        assert "res://systems/lost.gd" not in _hits(out)
        assert out["consumers"] == []
        assert out["unresolved"]["reason"] == "no_tests"

    def test_indented_const_load_has_no_const_source(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/inner.gd",
               "func _mk():\n"
               '\tconst LOCAL := "res://systems/eta.gd"\n'
               "\treturn load(LOCAL)\n")
        out = query_consumers(str(root), "res://systems/eta.gd",
                              root / "tests")
        # 列 0 常量表只收列 0 声明：缩进常量解析不出 const 来源标记，
        # 但其 RHS 字符串本身仍是普通路径字面量（通道一）
        assert _consumer_sources(out, "res://systems/inner.gd") == ["path"]

    def test_single_quoted_const_decl_expands_like_double(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/sq_const.gd",
               "const DELTA_SCRIPT := 'res://systems/delta.gd'\n"
               "func _mk():\n\treturn load(DELTA_SCRIPT).new()\n")
        out = query_consumers(str(root), "res://systems/delta.gd",
                              root / "tests")
        assert "res://systems/sq_const.gd" in _hits(out)
        # LOW-1（SEE-1804 审查登记）：findall 未参与分组是空串不是 None，
        # 单引号常量此前被解析成空串——既缺 const 来源，又把空串混入 lits
        assert _consumer_sources(
            out, "res://systems/sq_const.gd") == ["const", "path"]
        idx = build_index(str(root))
        assert "" not in idx["files"]["res://systems/sq_const.gd"]["lits"]


# ---- 动态目录兜底不回归 ------------------------------------------------------


class TestDynamicFallbackStillWorks:
    def test_percent_load_arg_still_dynamic_dir(self, tmp_path):
        root = _toy(tmp_path)
        _write(root, "systems/fx_loader.gd",
               'func _mk(id):\n'
               '\treturn load("res://systems/%s.gd" % id)\n')
        out = query_consumers(str(root), "res://systems/eta.gd",
                              root / "tests")
        assert "res://systems/fx_loader.gd" in _hits(out)
        assert _consumer_sources(
            out, "res://systems/fx_loader.gd") == ["dynamic"]
        idx = build_index(str(root))
        assert idx["files"]["res://systems/fx_loader.gd"]["dyn_dirs"] == \
            ["res://systems/"]
