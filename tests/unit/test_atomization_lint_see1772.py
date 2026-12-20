"""SEE-1772 规范沉淀 lint 用例：L1 ``__all__`` 私有名门 + L2 静态扫描
原语单源门 + L3 文件长度门。

正门：交付树上 src/ 全部 ``__all__`` 无下划线私有名；mutation 包内静态
扫描原语只在 ``mutation/gdscan.py`` 定义（plancheck 三条具名豁免恰好命中
一次）；src/ 与 tests/ 全树无新增超线、无基线内变长、无陈旧基线条目，
基线 == 当前真实超线集合。负对照：私有名回潮、四族同义原语在其它
mutation 文件重定义、陈旧豁免条目、新增超线、基线内变长、陈旧基线条目
各判红并点名。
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


# ─────────────────────── L3 文件长度门（§SPEC-005） ──────────────────────
#
# 单文件 <800 行：存量超线以 (file, 行数) 基线登记；新增超线、基线内
# 变长、陈旧基线条目各判红。函数长度不做 lint、不以行数为由拆函数
# （Owner 2026-12-20 裁决），函数复杂度由既有 CRAP 检查承担。

from tests.unit.lint_rules_see1772 import (  # noqa: E402
    _FILE_LENGTH_BASELINE,
    FILE_LINE_LIMIT,
    file_length_baseline_hygiene,
    file_length_offenders,
    file_length_offenders_all,
    py_line_counts,
)


def test_l3_real_tree_gate_with_baseline():
    """交付树正门：基线恰好覆盖当前真实超线集合，零违规、零陈旧条目。"""
    pairs = py_line_counts()
    assert FILE_LINE_LIMIT == 800
    assert _FILE_LENGTH_BASELINE, "基线不得为空（存量超线文件必须登记）"
    problems = file_length_offenders_all(pairs)
    assert not problems, "L3 违规：\n" + "\n".join(problems)


def test_l3_baseline_equals_current_over_limit_set():
    """基线 == 当前真实超线集合：不得以基线掩盖新增超线文件。"""
    over = {rel for rel, n in py_line_counts() if n >= FILE_LINE_LIMIT}
    assert over == set(_FILE_LENGTH_BASELINE)


def test_l3_negative_under_limit_file_clean():
    assert file_length_offenders([("src/godot_qa_toolkit/x/newmod.py", 799)]) \
        == []


def test_l3_positive_new_over_limit_at_boundary_named():
    hits = file_length_offenders([("src/godot_qa_toolkit/x/newmod.py", 800)])
    assert len(hits) == 1, hits
    assert "newmod.py" in hits[0] and "800" in hits[0] and "新增" in hits[0]


def test_l3_positive_baseline_growth_named():
    rel = "src/godot_qa_toolkit/cli.py"
    base = _FILE_LENGTH_BASELINE[rel]
    hits = file_length_offenders([(rel, base + 1)])
    assert len(hits) == 1, hits
    assert rel in hits[0] and "变长" in hits[0]


def test_l3_negative_baseline_at_recorded_count_clean():
    pairs = [(rel, n) for rel, n in _FILE_LENGTH_BASELINE.items()]
    assert file_length_offenders(pairs) == []


def test_l3_negative_baseline_shrink_but_still_over_limit_clean():
    rel = "src/godot_qa_toolkit/cli.py"
    assert file_length_offenders(
        [(rel, _FILE_LENGTH_BASELINE[rel] - 1)]) == []


def test_l3_hygiene_stale_entry_dropped_below_limit():
    rel = "src/godot_qa_toolkit/cli.py"
    problems = file_length_baseline_hygiene([(rel, FILE_LINE_LIMIT - 1)])
    stale = [p for p in problems if rel in p]
    assert len(stale) == 1, problems
    assert "摘除" in stale[0] and "降回线内" in stale[0]


def test_l3_hygiene_deleted_file_named():
    pairs = [(rel, n) for rel, n in _FILE_LENGTH_BASELINE.items()
             if rel != "src/godot_qa_toolkit/cli.py"]
    problems = file_length_baseline_hygiene(pairs)
    assert len(problems) == 1, problems
    assert "cli.py" in problems[0] and "不存在" in problems[0]


def test_l3_offenders_all_includes_both_violation_and_hygiene():
    pairs = [("src/x/newmod.py", 800),
             ("src/godot_qa_toolkit/cli.py", FILE_LINE_LIMIT - 1)]
    problems = file_length_offenders_all(pairs)
    assert sum("newmod.py" in p for p in problems) == 1
    assert sum("cli.py" in p and "摘除" in p for p in problems) == 1
