"""文档大小动态上限 lint 自检（规则实现见仓库根 doc_size_lint.py）。

样本一律在 tmp_path 合成目录或字符串里；测试内零子进程（直接调函数）。
"""
from pathlib import Path
import importlib.util

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "doc_size_lint_root_script", _ROOT / "doc_size_lint.py")
dsl = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dsl)


@pytest.fixture(scope="module")
def _real_rep():
    """真实树测量缓存一次（避免每条用例重复 tokenize 全 src）。"""
    return dsl.evaluate(_ROOT)


def test_doc_size_real_tree_green_and_main(_real_rep, capsys):
    """真实树正门：判据退出码 0、四量输出齐全，带扫描域在场守卫。"""
    rep = _real_rep
    assert rep["py_files"] >= 180, f"扫描域失效：src .py 数 {rep['py_files']}"
    assert rep["current_files"] >= 60, \
        f"扫描域失效：现状文件数 {rep['current_files']}"
    assert rep["P"] > 1_500_000 and rep["T"] > 500_000
    assert rep["unclassified"] == [], rep["unclassified"]
    assert rep["T"] <= rep["limit"] and rep["exit_code"] == 0, rep
    # 钉住本步交付树实测读数，证明 Bazel 沙箱与主机读到同一棵完整树
    # （第⑤-2 步文档篇改写后，定稿系数时同步更新这两个数）。
    assert (rep["P"], rep["T"], rep["py_files"], rep["current_files"]) == (
        1982766, 1070764, 210, 77), rep
    rc = dsl.main(["--root", str(_ROOT)])
    out = capsys.readouterr().out
    assert rc == 0
    for token in ("P（纯代码字节）", "r（比例系数）", "上限", "T（现状类文档字节）",
                  "判定: PASS"):
        assert token in out, f"缺输出项 {token}: {out}"


_P_CASES = [
    ("plain", "a = 1\n", 5),
    ("indent_and_trailing_comment",
     "    x = 1  # note\n\n# 整行注释\ny = 2\n", 14),
    ("hash_in_string_not_comment", "s = 'a # b' # tail\n", 11),
    ("module_docstring_lines", '"""\ndoc\nbody\n"""\nx = 1\n', 5),
    ("class_def_docstring",
     'class C:\n    """doc\n    line2"""\n    v = 3\n', 17),
    ("block_head_after_colon", "if True:\n    'head str'\nx = 2\n", 13),
    ("semicolon_string", "x = 1; 'after semi'\ny = 2\n", 5),
    ("assign_str_kept", 's = "abc"\n', 9),
    ("trailing_ws_only_lines", "x = 1   \t\n   \t\n", 5),
]


def test_doc_size_p_rule_table():
    """P 精确计数规则表驱动逐例手算断言（合并一条收集）。"""
    for case, src, expected in _P_CASES:
        got = dsl.code_size_of_bytes(src.encode("utf-8"))
        assert got == expected, f"{case}: 期望 {expected}，实得 {got}"


_LOC_CASES = [
    ("README.md", "current"),
    ("CLAUDE.md", "current"),
    ("docs/contract.md", "current"),
    (".dev/docs/guide.md", "current"),
    ("docs/templates/snippet.sh", "current"),
    ("docs/README.rst", "current"),
    ("docs/adr/0001-x.md", "growth"),
    ("docs/archive/old.md", "growth"),
    (".dev/acceptance/see1/v.md", "growth"),
    ("evidence/run1/r.md", "growth"),
    ("tests/unit/recordings/rec.md", "growth"),
    ("src/notes.md", "unclassified"),
    ("tests/unit/helper.md", "unclassified"),
    (".claude/local.md", "unclassified"),
    ("root_other.md", "unclassified"),
    ("docs/README.txt", "current"),
]


def test_doc_size_location_class_table(tmp_path):
    """位置归类正反例表：growth 免计免报；current 按位置全文件计 T；非归类 .md 报。"""
    for rel, _kind in _LOC_CASES:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
    t, uncl, n_cur = dsl.measure_docs(tmp_path)
    expected_cur = sorted(rel for rel, k in _LOC_CASES if k == "current")
    expected_uncl = sorted([".claude/local.md", "src/notes.md",
                            "tests/unit/helper.md", "root_other.md"])
    assert t == len(expected_cur) and n_cur == len(expected_cur), (t, expected_cur)
    assert uncl == expected_uncl, uncl


def _write_tree(root: Path, code_body: str, docs: dict):
    p = root / "src/godot_qa_toolkit/m.py"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(code_body, encoding="utf-8")
    for rel, content in docs.items():
        q = root / rel
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text(content, encoding="utf-8")


def test_doc_size_synthetic_within_and_at_limit(tmp_path, capsys):
    """正例（T<L 与压线 T==L）零命中，CLI 与函数退出码 0。"""
    # 'a = 1\n' → P=5；ratio_wan=10000 → L=P=5。文档 'ab'(2) + 'cde'(3) = 5。
    _write_tree(tmp_path, "a = 1\n", {"README.md": "ab", "docs/a.md": "cde"})
    rep = dsl.evaluate(tmp_path, ratio_wan=10000)
    assert (rep["P"], rep["limit"], rep["T"]) == (5, 5, 5), rep
    assert rep["exit_code"] == 0 and rep["excess"] == 0 and rep["pass"]
    assert dsl.main(["--root", str(tmp_path)], ratio_wan=10000) == 0
    capsys.readouterr()
    (tmp_path / "docs/a.md").write_text("c", encoding="utf-8")
    rep2 = dsl.evaluate(tmp_path, ratio_wan=10000)
    assert rep2["exit_code"] == 0 and rep2["T"] == 3 and rep2["limit"] == 5
    assert dsl.main(["--root", str(tmp_path)], ratio_wan=10000) == 0
    capsys.readouterr()


def test_doc_size_synthetic_exceed_names_amount_and_growth_exempt(tmp_path, capsys):
    """反例：超限退出码 1 并给超出量；增长类超大文档不计 T 不触发。"""
    _write_tree(tmp_path, "a = 1\n", {"README.md": "ab", "docs/a.md": "cde",
                                      "docs/adr/0001-big.md": "z" * 5000,
                                      ".dev/acceptance/v/big.md": "z" * 5000,
                                      "evidence/big.md": "z" * 5000})
    rep = dsl.evaluate(tmp_path, ratio_wan=8000)  # L=(8000*5)//10000=4，T=5 → 超 1
    assert (rep["P"], rep["limit"], rep["T"], rep["excess"]) == (5, 4, 5, 1), rep
    assert rep["exit_code"] == 1 and not rep["pass"]
    assert rep["unclassified"] == []
    assert dsl.main(["--root", str(tmp_path)], ratio_wan=8000) == 1
    out = capsys.readouterr().out
    assert "超出量 = 1 字节" in out and "判定: FAIL" in out


def test_doc_size_synthetic_unclassified_fails_and_names(tmp_path, capsys):
    """反例：未归类位置退出码 1 并逐路径点名。"""
    _write_tree(tmp_path, "a = 1\n", {"README.md": "ab", "misc/extra.md": "hi",
                                      "tests/unit/helper.md": "hi2"})
    rep = dsl.evaluate(tmp_path, ratio_wan=10000)
    assert rep["exit_code"] == 1 and not rep["pass"] and rep["excess"] == 0
    assert rep["unclassified"] == ["misc/extra.md", "tests/unit/helper.md"]
    assert dsl.main(["--root", str(tmp_path)], ratio_wan=10000) == 1
    out = capsys.readouterr().out
    assert "misc/extra.md" in out and "tests/unit/helper.md" in out


def test_doc_size_ratio_constant_is_provisional_ceil(_real_rep):
    """R_WAN 为交付头实测 T/P 只入不舍到万分位（压线起步，待文档篇后定稿）。"""
    assert isinstance(dsl.RATIO_WAN, int) and 1000 < dsl.RATIO_WAN < 9999
    t, p = _real_rep["T"], _real_rep["P"]
    expected_rw = (t * 10000 + p - 1) // p
    assert dsl.RATIO_WAN == expected_rw, (dsl.RATIO_WAN, expected_rw, t, p)
    assert _real_rep["T"] <= _real_rep["limit"], "压线系数须保证当前树在限内"
