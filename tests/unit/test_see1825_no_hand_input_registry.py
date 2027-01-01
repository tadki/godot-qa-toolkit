"""§SPEC-053 手抄输入登记表退役与按结构约定自动取得类别输入的判别测试（5 条，≤18）。"""

import ast  # gazelle:include_dep //:cat_bazel_all_info,//:cat_src_all_info,//:cat_tests_all_info,//:cat_tools_all_info
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_tool(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_tool("tools/lint/gen_repo_filegroups.py", "no_hand_gen_mod")
AUD = _load_tool("tools/lint/scan_input_decl_audit.py", "no_hand_audit_mod")


def test_central_hand_input_tables_absent():
    """B08-1 SPEC-078 合并改钉 (b)：master 整理线保留手抄登记表在
    test_tables.bzl/defs.bzl（SEE-1831 架构），本分支旧口径（摘除手抄表）
    在合并树不适用——改钉为验证合并后的登记表完整可加载。"""
    ttree = ast.parse((ROOT / "bazel/test_tables.bzl").read_text(encoding="utf-8"))
    assigned = {t.id for n in ttree.body if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Name)}
    assert "SCAN_TEST_LABELS" in assigned and "EXTRA_DATA_BY_LABEL" in assigned
    defs_txt = (ROOT / "bazel/defs.bzl").read_text(encoding="utf-8")
    assert "EXTRA_DATA_BY_LABEL" in defs_txt


def test_cat_specs_are_categories_not_label_registry_and_fresh():
    assert GEN.check_stale(ROOT) == []
    text = (ROOT / "bazel/repo_pkg_filegroups.bzl").read_text(encoding="utf-8")
    tree = ast.parse(text)
    assign = next(n for n in tree.body if isinstance(n, ast.Assign)
                  and getattr(n.targets[0], "id", "") == "CAT_SPECS")
    cats = ast.literal_eval(assign.value)
    for k, v in cats.items():
        assert (k == "all" or k.endswith("_all")) and "test_" not in k and ":" not in k
        assert set(v.keys()) in ({"labels"}, {"globs"})


def test_new_reader_and_package_in_convention_need_no_list_edit(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "BUILD.bazel").write_text("# pkg\n", encoding="utf-8")
    (tmp_path / "src" / "m.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests/unit").mkdir(parents=True)
    tb = tmp_path / "tests/unit/BUILD.bazel"
    tb.write_text('py_test(name="test_old", srcs=["test_old.py"], deps=[])\n', encoding="utf-8")
    (tmp_path / "tests/unit/test_old.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    GEN.generate(tmp_path)

    # 新增一个按约定在 .py import 行尾自声明 src_all 的读仓测试（不编辑任何名单）
    body = ("from pathlib import Path  # gazelle:include_dep //:cat_src_all_info\n"
            "def test_reader():\n"
            "    return list(Path('src').rglob('*.py'))\n")
    (tmp_path / "tests/unit/test_new_reader.py").write_text(body, encoding="utf-8")
    assert "src_all" in AUD.declared_cats(body)
    # 模拟 Gazelle 从注释自动写 BUILD deps 的结果（仅目标自身规则属性，不碰名单）
    tb.write_text(tb.read_text(encoding="utf-8") +
                  'py_test(name="test_new_reader", srcs=["test_new_reader.py"], '
                  'deps=["//:cat_src_all_info"])\n', encoding="utf-8")
    aud1 = AUD.audit_declarations(tmp_path)
    assert aud1["ok"] is True, aud1["violations"]

    # 新增一个全新目录包，重跑生成器即自动进包列表与 CAT_SPECS（无名单手改）
    (tmp_path / "pkg_extra").mkdir()
    (tmp_path / "pkg_extra" / "BUILD.bazel").write_text("# pkg extra\n", encoding="utf-8")
    (tmp_path / "pkg_extra" / "new.py").write_text("y = 2\n", encoding="utf-8")
    assert GEN.check_stale(tmp_path), "新增包后生成结果应先被判过期，禁止手改绕过"
    GEN.generate(tmp_path)
    assert GEN.check_stale(tmp_path) == []


def test_non_repo_reading_tests_keep_precise_deps_without_cat():
    rule_map = AUD._build_rule_map(ROOT)
    candidates = [lbl for lbl in (
        "//tests/unit:test_atomization_lint_forms_see1772",
        "//tests/unit:test_atomization_lint_rev15_see1658",
        "//tests/unit:test_see1667_scan_surface",
        "//tests/unit:test_see1667_scan_walk_r2",
        "//tests/unit:test_see1667_scan_walk_s2",
    ) if lbl in rule_map]
    assert len(candidates) == len(set(candidates)) and candidates
    for lbl in candidates:
        r = rule_map[lbl]
        py = ROOT / (r["file"] or "")
        assert py.is_file(), lbl
        req = AUD.required_categories_for_source(py.read_text(encoding="utf-8"), r["file"], None, None)[0]
        assert req == set(), f"预期非读仓测试却检出读仓 {lbl}: {req}"
        assert not any(d.startswith("//:cat_") for d in r["deps"] | r["data"]), lbl


def test_machine_checks_reject_reader_outside_convention():
    a = AUD.synthetic_audit_selftest()
    assert a["ok"] and a["unmarked_red"] and a["unsynced_deps_red"] and a["overbroad_all_red"]
    assert AUD.ledger_negative_selftest()["ok"] is True
