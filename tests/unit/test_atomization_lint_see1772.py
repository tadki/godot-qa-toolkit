"""SEE-1772 规范沉淀 lint 用例：L1 ``__all__`` 私有名门 + L2 静态扫描
原语单源门。

正门：交付树上 src/ 全部 ``__all__`` 无下划线私有名；mutation 包内静态
扫描原语只在 ``mutation/gdscan.py`` 定义（plancheck 三条具名豁免恰好命中
一次）。负对照：私有名回潮、四族同义原语在其它 mutation 文件重定义、
陈旧豁免条目各判红并点名。
"""

from __future__ import annotations

import ast

from tests.unit.lint_rules_see1772 import (
    _L2_EXEMPT,
    _L2_SHARED_MODULE,
    exemption_hygiene,
    mutation_src_files,
    offenders,
    private_export_offenders,
    scan_primitive_offenders,
    src_files,
)


def _parse(rel: str, code: str):
    return rel, ast.parse(code)


# ───────────────────────── 正门（真实交付树） ─────────────────────────

def test_l1_src_all_private_free():
    files = src_files()
    assert any(rel == "src/godot_qa_toolkit/gutexec/__init__.py"
               for rel, _t in files)
    problems = private_export_offenders(files)
    assert not problems, "L1 违规：\n" + "\n".join(problems)


def test_l2_mutation_single_source_gate():
    files = mutation_src_files()
    assert any(rel == _L2_SHARED_MODULE for rel, _t in files)
    problems = offenders(files)
    assert not problems, "L2 违规：\n" + "\n".join(problems)


# ─────────────────────── L1 负对照（正例违规） ───────────────────────

def test_l1_negative_private_name_in_all_list_form():
    rel, tree = _parse("src/godot_qa_toolkit/x/newmod.py",
                       '__all__ = ["public_one", "_private_helper"]\n')
    hits = private_export_offenders([(rel, tree)])
    assert len(hits) == 1, hits
    assert "'_private_helper'" in hits[0], hits
    assert rel in hits[0], hits


def test_l1_negative_private_name_in_all_annassign_and_augassign():
    rel1, tree1 = _parse(
        "src/godot_qa_toolkit/x/ann.py",
        '__all__: list[str] = ["_secret"]\n')
    assert len(private_export_offenders([(rel1, tree1)])) == 1
    rel2, tree2 = _parse(
        "src/godot_qa_toolkit/x/aug.py",
        '__all__ = ["ok"]\n__all__ += ["_more_secret"]\n')
    assert len(private_export_offenders([(rel2, tree2)])) == 1
    assert "'_more_secret'" in private_export_offenders([(rel2, tree2)])[0]


def test_l1_positive_public_only_all_is_clean():
    rel, tree = _parse("src/godot_qa_toolkit/x/clean.py",
                       '__all__ = ["public_one", "PublicTwo"]\n')
    assert private_export_offenders([(rel, tree)]) == []


# ─────────────────────── L2 负对照（正例违规） ───────────────────────

def test_l2_negative_autoload_regex_redefinition_named():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/newmod.py",
        'import re\n'
        '_ENTRY = re.compile(r\'^(\\w+)\\s*=\\s*"\\*?(res://[^"]+)"\')\n')
    hits = scan_primitive_offenders([(rel, tree)])
    assert len(hits) == 1, hits
    assert "_ENTRY" in hits[0] and "autoload" in hits[0], hits


def test_l2_negative_preload_load_regex_redefinition_named():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/other.py",
        "import re\n"
        '_REF = re.compile(r\'\\b(?:preload|load)\\s*\\(\\s*"([^"]+)"\\s*\\)\')\n')
    hits = scan_primitive_offenders([(rel, tree)])
    assert len(hits) == 1, hits
    assert "preload/load" in hits[0], hits


def test_l2_negative_class_name_regex_redefinition_named():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/other.py",
        "import re\n"
        '_DECL = re.compile(r"^\\s*class_name\\s+(\\w+)", re.MULTILINE)\n')
    hits = scan_primitive_offenders([(rel, tree)])
    assert len(hits) == 1, hits
    assert "class_name" in hits[0], hits


def test_l2_negative_exclusion_set_redefinition_named():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/other.py",
        '_SKIP = {".git", ".qa-cache", ".godot"}\n')
    hits = scan_primitive_offenders([(rel, tree)])
    assert len(hits) == 1, hits
    assert "排除集" in hits[0], hits


def test_l2_negative_exclusion_set_two_members_still_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/other.py",
        '_SKIP = frozenset({".git", ".qa-cache"})\n')
    hits = scan_primitive_offenders([(rel, tree)])
    assert len(hits) == 1, hits


def test_l2_positive_unrelated_definitions_are_clean():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/other.py",
        "import re\n"
        "_EXT = re.compile(r'path\\s*=\\s*\"(res://[^\"]+)\"')\n"  # ext_resource 非四族
        "_ONE = {\".qa-cache\"}\n"  # 单成员非同义族
        "_TYPES = frozenset({\"String\", \"int\"})\n")
    assert scan_primitive_offenders([(rel, tree)]) == []


def test_l2_positive_shared_module_itself_is_exempt():
    rel, tree = _parse(
        _L2_SHARED_MODULE,
        'import re\n'
        'CLASS_NAME_DECL_RE = re.compile(r"^\\s*class_name\\s+(\\w+)", re.M)\n'
        'EXCLUDED_SCAN_DIRS = frozenset({".git", ".qa-cache", ".godot"})\n')
    assert scan_primitive_offenders([(rel, tree)]) == []


# ─────────────────────── 豁免条目行为 ───────────────────────

def test_l2_exempt_plancheck_entries_pass_but_counted():
    rel = "src/godot_qa_toolkit/mutation/plancheck.py"
    tree = ast.parse(
        "import re\n"
        "_SKIP_DIRS = {\"addons\", \".git\", \".godot\", \".qa-cache\"}\n"
        "_PRELOAD_RE = re.compile(\n"
        "    r'\\b(?:preload|load)\\(\\s*\"res://([^\"]+)\"\\s*\\)')\n"
        "_AUTOLOAD_RE = re.compile(r'^(\\w+)=\"\\*?res://([^\"]+)\"', re.M)\n")
    assert scan_primitive_offenders([(rel, tree)]) == []
    assert exemption_hygiene([(rel, tree)]) == []


def test_l2_hygiene_stale_exempt_entry_turns_red():
    rel = "src/godot_qa_toolkit/mutation/plancheck.py"
    tree = ast.parse("import re\n_OTHER = re.compile(r'abc')\n")
    problems = exemption_hygiene([(rel, tree)])
    assert len(problems) == len(_L2_EXEMPT), problems
    assert all("条目陈旧" in p for p in problems)


def test_l2_hygiene_extra_hit_turns_red():
    rel = "src/godot_qa_toolkit/mutation/plancheck.py"
    tree = ast.parse(
        "import re\n"
        "_SKIP_DIRS = {\"addons\", \".git\", \".godot\", \".qa-cache\"}\n"
        "_PRELOAD_RE = re.compile(\n"
        "    r'\\b(?:preload|load)\\(\\s*\"res://([^\"]+)\"\\s*\\)')\n"
        "_AUTOLOAD_RE = re.compile(r'^(\\w+)=\"\\*?res://([^\"]+)\"', re.M)\n"
        "_PRELOAD_RE2 = re.compile(\n"
        "    r'\\b(?:preload|load)\\(\\s*\"res://([^\"]+)\"\\s*\\)')\n")
    # _PRELOAD_RE2 不在豁免内 → 违规；豁免条目仍各命中一次 → 卫生干净
    assert scan_primitive_offenders([(rel, tree)]) != []
    assert all("_PRELOAD_RE2" in p for p in scan_primitive_offenders(
        [(rel, tree)]))
    assert exemption_hygiene([(rel, tree)]) == []


def test_l2_non_mutation_scope_not_flagged():
    """扫描域是 mutation 包内：包外同义定义（跨域收敛归 SEE-1771）不判。"""
    rel, tree = _parse(
        "src/godot_qa_toolkit/scanwalk.py",
        '_DEPENDENCY_DIRS = frozenset({"node_modules"})\n')
    assert scan_primitive_offenders([(rel, tree)]) == []
