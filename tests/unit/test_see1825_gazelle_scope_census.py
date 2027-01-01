"""§SPEC-055 覆盖外测试方式普查与范围内等价改造判别测试（含停点 A 遗留 CAT_SPECS 注解豁免）。"""
from __future__ import annotations  # gazelle:include_dep //:cat_bazel_all_info,//:cat_tools_all_info,//:cat_tests_all_info,//:cat_src_all_info

import ast
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _load(rel: str, name: str):
    p = REPO / rel
    spec = importlib.util.spec_from_file_location(name, str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load("tools/lint/gen_repo_filegroups.py", "d016_gen_mod")
PA = _load("tools/lint/see1825_pin_audit.py", "d016_pa_mod")
LINT = _load("tools/lint/gazelle_scope_lint.py", "d016_lint_mod")
CENSUS = _load("tools/lint/gazelle_scope_census.py", "d016_census_mod")
AUD = _load("tools/lint/scan_input_decl_audit.py", "d016_aud_mod")


def _make_fixture_tree(tmp_path: Path) -> Path:
    root = tmp_path / "fx"
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "bazel").mkdir(parents=True)
    (root / "tests" / "unit" / "test_real_a.py").write_text(
        "import pytest\n\npytestmark = pytest.mark.real_godot\n\ndef test_ok():\n    assert True\n",
        encoding="utf-8")
    (root / "tests" / "unit" / "test_unit_b.py").write_text(
        "def test_unit():\n    assert True\n", encoding="utf-8")
    (root / "tests" / "unit" / "BUILD.bazel").write_text(
        'pytest_test(name="test_real_a", srcs=["test_real_a.py"])\n'
        'pytest_test(name="test_unit_b", srcs=["test_unit_b.py"])\n',
        encoding="utf-8")
    (root / "bazel" / "test_tables.bzl").write_text("REAL_GODOT_LABELS = []\n", encoding="utf-8")
    return root


def test_generated_bzl_files_not_enumerated_as_hand_label_tables():
    # 真实仓库中 bazel/repo_pkg_filegroups.bzl 由生成器产出且有 check_stale 保鲜门，不应作为手抄名单钉枚举
    # SPEC-078 (b)：合并后 test_tables.bzl 为手抄登记表（master 口径），该条断言摘除。
    pin_ids = [p["position"] for p in PA.enumerate_pins(REPO) if p["kind"] == "label-table"]
    bzl_files_with_pin = {pos.split(":")[0] for pos in pin_ids}
    assert "bazel/repo_pkg_filegroups.bzl" not in bzl_files_with_pin


def test_generate_writes_derived_real_labels_and_rerun_keeps_pin_audit_green(tmp_path):
    root = _make_fixture_tree(tmp_path)
    info = GEN.generate(root)
    assert info["stale_after"] == [], info
    assert GEN.check_stale(root) == []

    tb_text = (root / "bazel/test_tables.bzl").read_text(encoding="utf-8")
    assert "GENERATED" in tb_text and "DO NOT EDIT" in tb_text
    tree = ast.parse(tb_text)
    assigns = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)}
    assert set(assigns) == {"REAL_GODOT_LABELS"}
    assert assigns["REAL_GODOT_LABELS"] == ["//tests/unit:test_real_a"]

    # 生成文件本身不含 # pin: 注解，重跑生成器后钉审计与 check_stale 仍然全绿
    assert "# pin:" not in tb_text
    rp_text = (root / "bazel/repo_pkg_filegroups.bzl").read_text(encoding="utf-8")
    assert "# pin:" not in rp_text
    r1 = PA.audit(root, check_baselines=False)
    assert r1["ok"] is True, r1["violations"]

    info2 = GEN.generate(root)
    assert info2["bzl_changed"] is False and GEN.check_stale(root) == []
    r2 = PA.audit(root, check_baselines=False)
    assert r2["ok"] is True, r2["violations"]

    # 手改生成的真机名单 → check_stale 必判过期
    (root / "bazel/test_tables.bzl").write_text(
        tb_text.replace("//tests/unit:test_real_a", "//tests/unit:fake_hand_added"),
        encoding="utf-8")
    assert GEN.check_stale(root) != []


def test_real_godot_add_and_remove_needs_no_list_edit(tmp_path):
    root = _make_fixture_tree(tmp_path)
    GEN.generate(root)

    def labels_now():
        tree = ast.parse((root / "bazel/test_tables.bzl").read_text(encoding="utf-8"))
        for n in tree.body:
            if isinstance(n, ast.Assign) and n.targets[0].id == "REAL_GODOT_LABELS":
                return set(ast.literal_eval(n.value))
        return set()

    assert labels_now() == {"//tests/unit:test_real_a"}
    # 新增一个带真机标记的测试（只加测试文件与 BUILD 规则，不碰任何名单）
    (root / "tests" / "unit" / "test_real_c.py").write_text(
        "import pytest\n\n@pytest.mark.real_godot\ndef test_c():\n    assert True\n",
        encoding="utf-8")
    (root / "tests" / "unit" / "BUILD.bazel").write_text(
        (root / "tests" / "unit" / "BUILD.bazel").read_text(encoding="utf-8")
        + 'pytest_test(name="test_real_c", srcs=["test_real_c.py"])\n',
        encoding="utf-8")
    assert GEN.check_stale(root) != [], "新增标记测试后忘跑生成器应判过期"
    GEN.generate(root)
    assert GEN.check_stale(root) == []
    assert labels_now() == {"//tests/unit:test_real_a", "//tests/unit:test_real_c"}

    # 删除该真机测试，名单自动收缩
    (root / "tests" / "unit" / "test_real_c.py").unlink()
    (root / "tests" / "unit" / "BUILD.bazel").write_text(
        (root / "tests" / "unit" / "BUILD.bazel").read_text(encoding="utf-8")
        .replace('pytest_test(name="test_real_c", srcs=["test_real_c.py"])\n', ""),
        encoding="utf-8")
    GEN.generate(root)
    assert GEN.check_stale(root) == []
    assert labels_now() == {"//tests/unit:test_real_a"}


def test_census_covers_seven_categories_with_three_in_scope_ways():
    res = CENSUS.evaluate_census(REPO)
    assert res["ok"] is True, {k: v for k, v in res.items() if k != "ok"}
    assert res["categories_present_exact"] is True
    assert res["in_scope_ways_valid"] is True
    assert res["category_texts_complete"] is True
    assert set(res["category_checks"]) == set(CENSUS.REQUIRED_CATEGORY_KEYS)
    assert all(res["category_checks"].values())
    used_ways = {v["in_scope_way"] for v in CENSUS.CATEGORIES.values()}
    assert used_ways <= set(CENSUS.IN_SCOPE_WAYS) and used_ways


def test_central_hand_tables_cleared_or_reasoned_only():
    # 退役表从 test_tables.bzl 与宏中彻底消失
    ttxt = (REPO / "bazel/test_tables.bzl").read_text(encoding="utf-8")
    dtxt = (REPO / "bazel/defs.bzl").read_text(encoding="utf-8")
    ttree = ast.parse(ttxt)
    assigned = {n.targets[0].id for n in ttree.body if isinstance(n, ast.Assign)}
    assert "CLI_SUBPROC_TEST_LABELS" not in assigned and "EXTRA_DEPS_BY_LABEL" not in assigned
    assert "CLI_SUBPROC_TEST_LABELS" not in dtxt and "EXTRA_DEPS_BY_LABEL" not in dtxt
    assert "_extra_for" not in dtxt
    # 豁免保留表与生成表均有机器核验
    res = CENSUS.evaluate_census(REPO)
    assert all(v["ok"] for v in res["table_checks"].values()), res["table_checks"]
    assert res["hand_table_violations"] == []
    assert CENSUS.TABLE_DISPOSITIONS["KOL_TARGET_LABELS"]["disposition"] == "retained_with_reason"
    kreason = CENSUS.TABLE_DISPOSITIONS["KOL_TARGET_LABELS"]["reason"]
    assert "kol_targets_see1819" in kreason and "机器" in kreason


def test_census_and_lint_negative_selftests_red(tmp_path):
    nt = CENSUS.census_negative_selftest(tmp_path / "c_nt")
    assert nt["ok"] is True and nt["injected_red"] and nt["removed_green"]
    st = LINT.negative_selftest()
    assert st["ok"] is True, st
    assert st["positive_clean_fixture_green"] and st["keep_with_reason_green"]


def test_out_of_scope_lint_green_on_real_repo():
    rep = LINT.evaluate(REPO)
    assert rep["ok"] is True, {k: v[:3] for k, v in rep["violations"].items() if v}
    assert all(rep["checks"].values())


def test_root_out_of_scope_gate_target_wired():
    rm = AUD._build_rule_map(REPO)
    assert "//:gazelle_out_of_scope_lint_test" in rm
    r = rm["//:gazelle_out_of_scope_lint_test"]
    assert any(d.startswith("//:cat_") for d in r["data"])
    assert "fast" in r["tags"]
