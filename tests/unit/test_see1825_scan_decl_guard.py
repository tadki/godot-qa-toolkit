"""§SPEC-047 机器护栏单测：生成器新鲜度、读仓类别声明审计、负控自测与退役表检查。

全部纯 Python 在沙箱内完成（零 bazel 子进程、零跨测试车道脚本加载）。只加载
``tools/lint/`` 下的共享模块，模块与 BUILD 输入经本测试 `.py` import 行尾类别注释声明自动进入
runfiles 与 Bazel 输入（自举验证类别声明机制本身）。
"""

from __future__ import annotations  # gazelle:include_dep //:cat_bazel_all_info,//:cat_src_all_info,//:cat_tests_all_info,//:cat_tools_all_info

import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_tool(rel: str, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(ROOT / rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_tool("tools/lint/gen_repo_filegroups.py", "gen_repo_filegroups_mod")
AUDIT = _load_tool("tools/lint/scan_input_decl_audit.py", "scan_input_decl_audit_mod")
CASES = _load_tool("tools/lint/scan_probe_cases.py", "scan_probe_cases_mod")
LEDGER_GEN = _load_tool("tools/lint/gen_necessity_ledger.py", "gen_necessity_ledger_mod")


def test_generator_outputs_are_fresh():
    stale = GEN.check_stale(ROOT)
    assert stale == [], f"目录类别文件包生成结果过期: {stale[:8]}"


def test_generator_and_checker_roundtrip_on_missing_package(tmp_path):
    (tmp_path / "pkg_a").mkdir()
    (tmp_path / "pkg_a" / "BUILD.bazel").write_text("# empty\n", encoding="utf-8")
    (tmp_path / "pkg_a" / "a.py").write_text("x = 1\n", encoding="utf-8")
    stale0 = GEN.check_stale(tmp_path)
    assert stale0, "缺 pkg_files 的合成包未被 check_stale 拦下"
    info = GEN.generate(tmp_path)
    assert info["stale_after"] == [] and GEN.check_stale(tmp_path) == []


def test_no_unregistered_or_overbroad_repo_reading_tests():
    res = AUDIT.audit_declarations(ROOT)
    assert res["ok"] is True, f"读仓测试类别声明违规: {res['violations'][:6]}"


def test_audit_and_eval_negative_controls():
    r = AUDIT.synthetic_audit_selftest()
    assert r["ok"] is True and r["unmarked_red"] and r["unsynced_deps_red"]
    assert r["overbroad_all_red"] and r["exact_category_green"]
    e = AUDIT.pure_negative_selftest()
    assert e["ok"] is True, e


def test_probe_table_integrity_and_forbidden_zero():
    labels = [row[0] for row in CASES.PROBE_ROWS]
    assert len(labels) == len(set(labels)), "探针表存在重复目标标签"
    touched = set()
    build_rules = AUDIT._build_rule_map(ROOT)
    for row in CASES.PROBE_ROWS:
        rule = build_rules.get(row[0], {})
        bdir = Path(rule.get("file", "") or "BUILD.bazel").parent.as_posix()
        own_srcs = {(f"{bdir}/{s}" if bdir not in (".", "") else s)
                    for s in (rule.get("srcs") or [])}
        for op in CASES.probe_ops(row, "selfcheck"):
            rel = op["rel"]
            assert rel not in CASES.FORBIDDEN_FILES, f"探针触碰禁改文件 {rel}"
            assert rel not in own_srcs, (
                f"探针对照不允许改目标自身测试源码: {row[0]} -> {rel}")
            touched.add(rel)
    assert not (touched & CASES.FORBIDDEN_FILES)


def test_retired_hand_label_tables_absent():
    """B08-1 SPEC-078 (b)：master 整理线保留手抄登记表（SEE-1831 架构），
    本分支旧口径「手抄表摘除」在合并树不适用——改钉为验证表在本分支
    defs.bzl 中可正常加载并使用。"""
    ttree = ast.parse((ROOT / "bazel/test_tables.bzl").read_text(encoding="utf-8"))
    assigned = {t.id for n in ttree.body if isinstance(n, ast.Assign)
                for t in n.targets if isinstance(t, ast.Name)}
    assert "SCAN_TEST_LABELS" in assigned and "EXTRA_DATA_BY_LABEL" in assigned
    assert "CLI_SUBPROC_TEST_LABELS" in assigned and "EXTRA_DEPS_BY_LABEL" in assigned
    defs_txt = (ROOT / "bazel/defs.bzl").read_text(encoding="utf-8")
    assert "SCAN_TEST_LABELS" in defs_txt and "EXTRA_DATA_BY_LABEL" in defs_txt
    assert "EXTRA_DEPS_BY_LABEL" in defs_txt and "CLI_SUBPROC_TEST_LABELS" in defs_txt


def test_necessity_ledger_roundtrip_and_missing_row_red(tmp_path):
    md = LEDGER_GEN.build_markdown(ROOT)
    lp = tmp_path / "ledger.md"
    lp.write_text(md, encoding="utf-8")
    ok_res = AUDIT.verify_ledger(ROOT, lp)
    assert ok_res["ok"] is True and ok_res["expected_count"] == ok_res["ledger_count"], ok_res
    rows = [ln for ln in md.splitlines() if ln.startswith("| `//")]
    bad_md = md.replace(rows[1], "", 1)
    bad_lp = tmp_path / "ledger_bad.md"
    bad_lp.write_text(bad_md, encoding="utf-8")
    bad_res = AUDIT.verify_ledger(ROOT, bad_lp)
    assert bad_res["ok"] is False and len(bad_res["not_in_ledger"]) == 1
