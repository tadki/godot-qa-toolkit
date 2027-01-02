"""§SPEC-072④：审计三盲区判别单测（合成源码串/合成树，进程内，零子进程）。

①存在性读可见：未声明的存在性读判红、精确声明判绿、tmp_path 不误报；
②伪根不再出现：常量列表与零参扫描函数的循环变量按取值来源归类，
真读根文件的目标 root_all 不变；
③过声明：未登记判红、台账登记后判绿。
"""  # gazelle:include_dep //:cat_tools_all_info,//:cat_src_all_info
import ast

from tools.lint.scan_input_decl_audit import (
    RepoReadVisitor,
    _module_const_string_lists,
    audit_declarations,
    cat_dep_label,
    required_categories_for_source,
)


def _cat_dep(text_src: str, rel: str = "tests/unit/test_z.py") -> set:
    req, _f, _s = required_categories_for_source(text_src, rel, set())
    return req


def test_existence_read_requires_category():
    src = ("from pathlib import Path\n"
           "REPO = Path(__file__).parents[2]\n"
           "def test_a():\n"
           "    assert (REPO / 'src').exists()\n")
    assert _cat_dep(src) == {"src_all"}


def test_ospath_and_listdir_recognized():
    src = ("from pathlib import Path\n"
           "import os\n"
           "REPO = Path(__file__).parents[2]\n"
           "def test_a():\n"
           "    assert os.path.isfile(str(REPO / 'pyproject.toml'))\n"
           "    assert os.listdir(str(REPO / 'docs'))\n")
    assert _cat_dep(src) == {"root_all", "docs_all"}


def test_const_list_loop_join_no_pseudo_root():
    src = ("from pathlib import Path\n"
           "REPO = Path(__file__).parents[2]\n"
           "TOPS = ['src', 'docs']\n"
           "def test_a():\n"
           "    for t in TOPS:\n"
           "        assert len((REPO / t / 'x.txt').read_text(encoding='utf-8')) > 0\n")
    req = _cat_dep(src)
    assert req == {"src_all", "docs_all"}
    assert "root_all" not in req


def test_zero_arg_scanner_fn_iter_no_pseudo_root():
    src = ("from pathlib import Path\n"
           "REPO = Path(__file__).parents[2]\n"
           "def _marked():\n"
           "    return [p for p in (REPO / 'tests').rglob('*.py')]\n"
           "def test_a():\n"
           "    for rel in _marked():\n"
           "        assert (REPO / rel).read_text(encoding='utf-8')\n")
    req = _cat_dep(src)
    assert "tests_all" in req
    assert "root_all" not in req


def test_genuine_root_file_read_keeps_root_all():
    src = ("from pathlib import Path\n"
           "REPO = Path(__file__).parents[2]\n"
           "def test_a():\n"
           "    assert (REPO / 'pyproject.toml').read_text(encoding='utf-8')\n")
    assert "root_all" in _cat_dep(src)


def test_tmp_path_existence_not_flagged():
    src = ("from pathlib import Path\n"
           "def test_a(tmp_path):\n"
           "    assert (tmp_path / 'x').exists()\n")
    assert _cat_dep(src) == set()


def test_real_over_allowances_parse_and_cover():
    import importlib.util
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    allow = audit_declarations(repo)["checked"]
    overs = {e["target"]: [c for c in e["declared_cats"] if c not in e["required_cats"]]
             for e in allow}
    spec = importlib.util.spec_from_file_location(
        "ovl", str(repo / "tools/lint/see1825_over_decl_ledger.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.OVER_ALLOWANCES, "过声明保留台账为空"
    for lbl, over in overs.items():
        if over:
            assert set(over) <= set(mod.OVER_ALLOWANCES.get(lbl) or []), f"{lbl} 过声明未登记: {over}"


def _synthetic_tree(tmp_path, test_src, declared_label=None):
    (tmp_path / "src" / "godot_qa_toolkit").mkdir(parents=True)
    (tmp_path / "src" / "godot_qa_toolkit" / "digest.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "bazel").mkdir()
    (tmp_path / "bazel" / "repo_pkg_filegroups.bzl").write_text(
        'CAT_SPECS = {"src_all": {"labels": []}, "docs_all": {"labels": []}, "all": {"labels": []}}\n',
        encoding="utf-8")
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "unit" / "test_z.py").write_text(test_src, encoding="utf-8")
    dep = f'["{cat_dep_label(declared_label)}"]' if declared_label else "[]"
    (tmp_path / "tests" / "unit" / "BUILD.bazel").write_text(
        f'py_test(name="test_z", srcs=["test_z.py"], deps={dep})\n', encoding="utf-8")
    return "//tests/unit:test_z"


SRC_EXISTS = ("from pathlib import Path\n"
              "REPO = Path(__file__).parents[2]\n"
              "# gazelle:include_dep {dep}\n"
              "def test_a():\n"
              "    assert (REPO / 'src').exists()\n")


def test_undeclared_existence_read_red(tmp_path):
    label = _synthetic_tree(tmp_path, SRC_EXISTS.format(dep=""))
    r = audit_declarations(tmp_path, over_allowances={})
    assert not r["ok"]
    v = next(e for e in r["violations"] if e["target"] == label)
    assert any("under_declared" in x for x in v["reasons"])


def test_precise_existence_declaration_green(tmp_path):
    label = _synthetic_tree(tmp_path, SRC_EXISTS.format(dep="//:cat_src_all_info"), "src_all")
    r = audit_declarations(tmp_path, over_allowances={})
    assert r["ok"], r["violations"]


def test_over_declared_uncovered_red(tmp_path):
    src = SRC_EXISTS.format(dep="//:cat_src_all_info,//:cat_docs_all_info")
    label = _synthetic_tree(tmp_path, src, "src_all")
    rule = tmp_path / "tests" / "unit" / "BUILD.bazel"
    rule.write_text(rule.read_text(encoding="utf-8").replace(
        f'["{cat_dep_label("src_all")}"]',
        f'["{cat_dep_label("src_all")}", "{cat_dep_label("docs_all")}"]'), encoding="utf-8")
    r = audit_declarations(tmp_path, over_allowances={})
    assert not r["ok"]
    v = next(e for e in r["violations"] if e["target"] == label)
    assert any("over_declared" in x for x in v["reasons"])


def test_over_declared_covered_by_ledger_green(tmp_path):
    src = SRC_EXISTS.format(dep="//:cat_src_all_info,//:cat_docs_all_info")
    label = _synthetic_tree(tmp_path, src, "src_all")
    rule = tmp_path / "tests" / "unit" / "BUILD.bazel"
    rule.write_text(rule.read_text(encoding="utf-8").replace(
        f'["{cat_dep_label("src_all")}"]',
        f'["{cat_dep_label("src_all")}", "{cat_dep_label("docs_all")}"]'), encoding="utf-8")
    r = audit_declarations(tmp_path, over_allowances={label: ["docs_all"]})
    assert r["ok"], r["violations"]
