"""SEE-1772 规范沉淀 lint 用例：L1–L10 十条门的真实树正门与规则负对照。

L1 ``__all__`` 私有名门、L2 静态扫描原语单源门、L3 文件长度门
（§SPEC-005）；L4–L8 cli 家族边界契约（信封单写出口、静态命令不拉起
Godot、兄弟导入形态、入口纯度、驻留清单，§SPEC-006）；L9 入口层不得
导入业务域私有名、L10 业务域不得导入入口层（§SPEC-007）。L9 的导入
写法矩阵与 L4/L5 的语句形态判别在 ``test_atomization_lint_forms_see1772.py``
（本文件接近 800 行上限后按用途分出）；拆分蓝图与再导出/驻留钉点在
``test_see1772_cli_split_pins.py``（不属 lint 用例）。

正门：交付树上 src/ 全部 ``__all__`` 无下划线私有名；mutation 包内静态
扫描原语只在 ``mutation/gdscan.py`` 定义（plancheck 三条具名豁免恰好命中
一次）；src/ 与 tests/ 全树无新增超线、无基线内变长、无陈旧基线条目，
基线 == 当前真实超线集合；cli 家族只有 cli_envelope 写 stdout、
cli_measure_static 不拉起 Godot、兄弟导入模块级只走模块属性且无环、
cli.py 只含入口名与再导出、两个共享模块驻留名字钉死、入口层零业务域
私有名导入、业务域零入口层导入。负对照：私有名回潮、四族同义原语在
其它 mutation 文件重定义、陈旧豁免条目、新增超线、基线内变长、陈旧
基线条目，以及 L4–L10 各自的违规写法，各判红并点名。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info,//:cat_tests_all_info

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


_SYN_BASELINE = {"src/x/base.py": 900}


def test_l3_positive_baseline_growth_named():
    hits = file_length_offenders([("src/x/base.py", 901)],
                                 baseline=_SYN_BASELINE)
    assert len(hits) == 1, hits
    assert "src/x/base.py" in hits[0] and "变长" in hits[0]


def test_l3_negative_baseline_at_recorded_count_clean():
    pairs = [(rel, n) for rel, n in _FILE_LENGTH_BASELINE.items()]
    assert file_length_offenders(pairs) == []


def test_l3_negative_baseline_shrink_but_still_over_limit_clean():
    assert file_length_offenders([("src/x/base.py", 899)],
                                 baseline=_SYN_BASELINE) == []


def test_l3_hygiene_stale_entry_dropped_below_limit():
    problems = file_length_baseline_hygiene(
        [("src/x/base.py", FILE_LINE_LIMIT - 1)], baseline=_SYN_BASELINE)
    assert len(problems) == 1, problems
    assert "src/x/base.py" in problems[0] and "摘除" in problems[0]
    assert "降回线内" in problems[0]


def test_l3_hygiene_deleted_file_named():
    problems = file_length_baseline_hygiene([], baseline=_SYN_BASELINE)
    assert len(problems) == 1, problems
    assert "src/x/base.py" in problems[0] and "不存在" in problems[0]


def test_l3_offenders_all_includes_both_violation_and_hygiene():
    pairs = [("src/x/newmod.py", 800), ("src/x/base.py", FILE_LINE_LIMIT - 1)]
    problems = file_length_offenders_all(pairs, baseline=_SYN_BASELINE)
    assert sum("newmod.py" in p for p in problems) == 1
    assert sum("src/x/base.py" in p and "摘除" in p for p in problems) == 1


# ───────────── L4–L8 cli 家族边界契约（§SPEC-006 定稿 4.3） ──────────────


from pathlib import Path  # noqa: E402

from tests.unit.lint_rules_see1772 import (  # noqa: E402
    boundary_offenders,
    entry_purity_offenders,
    envelope_write_exit_offenders,
    residency_offenders,
    sibling_import_offenders,
    static_module_boundary_offenders,
)


def test_l4_real_tree_single_write_exit():
    """正门：家族内只有 cli_envelope 直接写 stdout。"""
    files = [(rel, Path(__file__).parents[2] / "src"
              / "godot_qa_toolkit" / rel.split("/")[-1])
             for rel, _ in []] or None
    # 真树跑法
    from tests.unit.lint_rules_see1772 import cli_family_files
    problems = envelope_write_exit_offenders(cli_family_files())
    assert not problems, "L4 违规：\n" + "\n".join(problems)


def test_l4_negative_print_json_dumps_in_handler_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text('import json\n\n\ndef h():\n    print(json.dumps({}))\n',
                 encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1 and "print(json.dumps" in hits[0]


def test_l4_positive_stderr_print_is_clean(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text('import sys\n\n\ndef h():\n    print("hint", file=sys.stderr)\n',
                 encoding="utf-8")
    assert envelope_write_exit_offenders([(rel, p)]) == []


def test_l5_positive_static_module_clean(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text(
        "import argparse\n\nfrom . import cli_preflight\n\n\n"
        "def h(args):\n"
        "    from .complexity.gate import measure_complexity\n"
        "    from .measurement.classify import discover_scope\n"
        "    rc = cli_preflight._resolve_project_root_or_contract('m', args)\n"
        "    return rc\n", encoding="utf-8")
    assert static_module_boundary_offenders(rel, p) == []


def test_l5_negative_gutexec_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("def h():\n    from .gutexec.engine import spawn_godot\n"
                 "    return spawn_godot\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("gutexec" in x for x in hits), hits


def test_l5_negative_preflight_non_whitelisted_use_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("def h(args):\n"
                 "    return cli_preflight._godot_bin_ready(args)\n",
                 encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("_godot_bin_ready" in x for x in hits), hits


def test_l5_negative_domain_outside_whitelist_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("def h():\n    from .measurement.orchestrator import x\n"
                 "    return x\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("measurement.orchestrator" in x for x in hits), hits


def test_l6_real_tree_module_attr_form_and_acyclic():
    from tests.unit.lint_rules_see1772 import cli_family_files
    problems = sibling_import_offenders(cli_family_files())
    assert not problems, "L6 违规：\n" + "\n".join(problems)


def test_l6_negative_from_import_name_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text("from .cli_envelope import _emit\n\n\ndef h():\n"
                 "    return _emit({})\n", encoding="utf-8")
    hits = sibling_import_offenders([(rel, p)])
    assert any("from .cli_envelope import _emit" in x for x in hits), hits


def test_l6_negative_import_cli_itself_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text("from godot_qa_toolkit.cli import main\n\n\ndef h():\n"
                 "    return main([])\n", encoding="utf-8")
    hits = sibling_import_offenders([(rel, p)])
    assert any("导入 cli 本身" in x for x in hits), hits


def test_l6_negative_cycle_is_red(tmp_path):
    a = tmp_path / "cli_a.py"
    b = tmp_path / "cli_b.py"
    a.write_text("from . import cli_b\n\n\ndef h():\n    return 1\n",
                 encoding="utf-8")
    b.write_text("from . import cli_a\n\n\ndef g():\n    return 2\n",
                 encoding="utf-8")
    rel_a = "src/godot_qa_toolkit/cli_a.py"
    rel_b = "src/godot_qa_toolkit/cli_b.py"
    hits = sibling_import_offenders([(rel_a, a), (rel_b, b)])
    assert any("成环" in x for x in hits), hits


def test_l7_real_tree_entry_purity():
    cli = Path(__file__).parents[2] / "src" / "godot_qa_toolkit" \
        / "cli.py"
    assert entry_purity_offenders("src/godot_qa_toolkit/cli.py", cli) == []


def test_l7_negative_extra_top_level_def_is_red(tmp_path):
    p = tmp_path / "cli.py"
    p.write_text("def main():\n    return 0\n\n\ndef helper_x():\n"
                 "    return 1\n", encoding="utf-8")
    hits = entry_purity_offenders("src/godot_qa_toolkit/cli.py", p)
    assert len(hits) == 1 and "helper_x" in hits[0]


def test_l8_real_tree_residency_pinned():
    from tests.unit.lint_rules_see1772 import cli_family_files
    problems = residency_offenders(cli_family_files())
    assert not problems, "L8 违规：\n" + "\n".join(problems)


def test_l8_negative_extra_resident_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_envelope.py"
    p = tmp_path / "cli_envelope.py"
    p.write_text('def _emit(result):\n    return 0\n\n\ndef stray():\n'
                 '    return 1\n', encoding="utf-8")
    hits = residency_offenders([(rel, p)])
    assert any("stray" in x for x in hits), hits


def test_l8_boundary_offenders_real_tree_all_green():
    assert boundary_offenders() == []


# ───────────── L9 入口层不得导入业务域私有名（§SPEC-007 I1） ─────────────

from tests.unit.lint_rules_see1772 import (  # noqa: E402
    cli_family_files,
    entry_private_import_offenders,
)


def test_l9_real_tree_zero_private_imports():
    """正门：入口层（cli.py + cli_*.py + gutrun.py）零业务域私有名导入
    （I1 处置后基线为空）。"""
    from pathlib import Path as _P
    files = cli_family_files() + [
        ("src/godot_qa_toolkit/gutrun.py",
         _P(__file__).parents[2] / "src" / "godot_qa_toolkit"
         / "gutrun.py")]
    problems = entry_private_import_offenders(files)
    assert not problems, "L9 违规：\n" + "\n".join(problems)


def test_l9_negative_private_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_risk.py"
    p = tmp_path / "cli_measure_risk.py"
    p.write_text("from .mutation.truth_select import _outside_production_universe\n",
                 encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) == 1 and "_outside_production_universe" in hits[0]


def test_l9_positive_public_import_is_clean(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_risk.py"
    p = tmp_path / "cli_measure_risk.py"
    p.write_text("from .mutation.truth_select import outside_production_universe\n",
                 encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


def test_l9_positive_stdlib_and_non_business_clean(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_run.py"
    p = tmp_path / "cli_measure_run.py"
    p.write_text("import json\nfrom pathlib import Path\n"
                 "from .measurement.classify import discover_scope\n",
                 encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


# ───────────── L10 业务域不得导入入口层（§SPEC-007 I12） ─────────────

from tests.unit.lint_rules_see1772 import (  # noqa: E402
    iter_src_py,
    layering_offenders,
)


def test_l10_real_tree_zero_domain_to_entry_imports():
    """正门：业务域包内零入口层导入（I12 处置后基线为空）。"""
    problems = layering_offenders(iter_src_py())
    assert not problems, "L10 违规：\n" + "\n".join(problems)


def test_l10_negative_relative_cli_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/mutation/newmod.py"
    p = tmp_path / "newmod.py"
    p.write_text("from .cli import _emit\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1, hits
    assert "入口层 cli（L1）" in hits[0] and "L10" in hits[0], hits


def test_l10_negative_relative_cli_family_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/mutation/other.py"
    p = tmp_path / "other.py"
    p.write_text("from .cli_envelope import emit_error\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "cli_envelope" in hits[0], hits


def test_l10_negative_relative_from_import_module_form_is_red(tmp_path):
    """`from .. import cli_envelope`（I12 违规原形）：module 为空的
    from-import 按别名首段判，不漏。"""
    rel = "src/godot_qa_toolkit/mutation/target_derivation.py"
    p = tmp_path / "target_derivation.py"
    p.write_text("from .. import cli_envelope\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "cli_envelope" in hits[0], hits


def test_l10_negative_absolute_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/gherkin/runner.py"
    p = tmp_path / "runner.py"
    p.write_text("from godot_qa_toolkit.cli import main\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "godot_qa_toolkit.cli" in hits[0], hits


def test_l10_negative_absolute_import_statement_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/risk/model.py"
    p = tmp_path / "model.py"
    p.write_text("import godot_qa_toolkit.cli\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "godot_qa_toolkit.cli" in hits[0], hits


def test_l10_negative_lazy_function_level_import_is_red(tmp_path):
    """判定不分模块级/函数内——延迟导入同样违反依赖方向。"""
    rel = "src/godot_qa_toolkit/coverage/instrument.py"
    p = tmp_path / "instrument.py"
    p.write_text("def h():\n    from .cli_preflight import _godot_bin_ready\n"
                 "    return _godot_bin_ready\n", encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "cli_preflight" in hits[0], hits


def test_l10_positive_domain_to_domain_import_clean(tmp_path):
    rel = "src/godot_qa_toolkit/mutation/plancheck.py"
    p = tmp_path / "plancheck.py"
    p.write_text("from .measurement.classify import gd_universe\n"
                 "import subprocess\n", encoding="utf-8")
    assert layering_offenders([(rel, p)]) == []


def test_l10_entry_layer_files_not_scanned(tmp_path):
    """扫描域是业务域包：入口层（cli.py / gutrun.py / 顶层 cli_*）不在
    域内，不判（gutrun.py 是入口层，导入家族是既有形态）。"""
    cases = [
        ("src/godot_qa_toolkit/gutrun.py",
         "from .cli_mutation import cmd_mutation\n"),
        ("src/godot_qa_toolkit/cli.py",
         "from .cli_mutation_targets import _git_diff_targets\n"),
    ]
    for rel, code in cases:
        p = tmp_path / rel.split("/")[-1]
        p.write_text(code, encoding="utf-8")
        assert layering_offenders([(rel, p)]) == [], rel


# ───────────── plan 阻断信封键序钉（§SPEC-006 HIGH1） ────────────────────

def test_plan_blocked_with_results_key_order():
    """带 results 时键序必须为 tool/ok/summary/results/failures（旧 executor
    逐字同序）。"""
    from godot_qa_toolkit.mutation.plancheck import build_plan_blocked_payload
    plan = {"problems": [], "elapsed_s": 0}
    results = [{"file": "a.gd", "ok": False, "summary": {}, }]
    payload = build_plan_blocked_payload(plan, results=results)
    assert list(payload.keys()) == ["tool", "ok", "summary", "results",
                                    "failures"], list(payload.keys())


def test_plan_blocked_without_results_key_order():
    """不带 results 时键序为 tool/ok/summary/failures。"""
    from godot_qa_toolkit.mutation.plancheck import build_plan_blocked_payload
    plan = {"problems": [], "elapsed_s": 0}
    payload = build_plan_blocked_payload(plan)
    assert list(payload.keys()) == ["tool", "ok", "summary", "failures"]


# ───────────── L4/L5/L9 写法缺口正负例（§SPEC-007 收尾） ────────────────

def test_l4_from_sys_import_stdout_write_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text("from sys import stdout\n\n\ndef h():\n"
                 "    stdout.write('{}')\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1 and "stdout.write" in hits[0]


def test_l4_from_json_import_dumps_print_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text("from json import dumps\n\n\ndef h():\n"
                 "    print(dumps({'ok': True}))\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1, hits


def test_l4_positive_stderr_print_still_clean(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text("import sys\n\n\ndef h():\n"
                 "    print('hint', file=sys.stderr)\n", encoding="utf-8")
    assert envelope_write_exit_offenders([(rel, p)]) == []


def test_l5_import_absolute_gutexec_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.gutexec.engine\n\n\ndef h():\n"
                 "    return godot_qa_toolkit.gutexec.engine\n",
                 encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("gutexec" in x for x in hits), hits


def test_l5_import_absolute_with_alias_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.coverage.runner as cr\n\n\ndef h():\n"
                 "    return cr\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("coverage" in x for x in hits), hits


def test_l9_import_absolute_runner_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation.runner as zz\n\n\ndef h():\n"
        "    return zz._baseline_health_precondition('', 600)\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_from_absolute_import_runner_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit.mutation import runner as zz\n\n\ndef h():\n"
        "    return zz._LAST_GUT_DIAGNOSTICS\n", encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_from_absolute_import_private_fn_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit.mutation.runner import _baseline_health_precondition\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l5_import_statement_risk_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.risk\n\n\ndef h():\n"
                 "    return godot_qa_toolkit.risk\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("risk" in x for x in hits), hits


def test_l5_import_statement_gherkin_run_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.gherkin.run as gr\n\n\ndef h():\n"
                 "    return gr\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("gherkin" in x for x in hits), hits


def test_l5_import_statement_measurement_recipe_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.measurement.recipe as rec\n\n\ndef h():\n"
                 "    return rec\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert any("measurement" in x for x in hits), hits


def test_l4_stderr_print_not_flagged(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text(
        "import json\nimport sys\n\n\ndef h():\n"
        "    print(json.dumps({'ok': True}), file=sys.stderr)\n",
        encoding="utf-8")
    assert envelope_write_exit_offenders([(rel, p)]) == []


def test_l4_from_sys_import_stdout_as_s_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text("from sys import stdout as s\n\n\ndef h():\n"
                 "    s.write('{}')\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1, hits


def test_l4_from_json_import_dumps_as_d_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_gherkin.py"
    p = tmp_path / "cli_gherkin.py"
    p.write_text("from json import dumps as d\n\n\ndef h():\n"
                 "    print(d({'ok': True}))\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1, hits


def test_l9_import_gqt_mutation_runner_no_alias_full_chain_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation.runner\n\n\ndef h():\n"
        "    return godot_qa_toolkit.mutation.runner._baseline_health_precondition('', 600)\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_relative_level2_import_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from .. import mutation as m\n\n\ndef h():\n"
        "    return m.runner._LAST_GUT_DIAGNOSTICS\n", encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_paren_wrapped_chain_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation.runner\n\n\ndef h():\n"
        "    return (godot_qa_toolkit.mutation.runner)._LAST_GUT_DIAGNOSTICS\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


# ─────────── §SPEC-011 D-008：L9/L10 扫描域补入 attrmap ───────────

def test_l9_attrmap_private_import_from_entry_is_red(tmp_path):
    """L9 负例（attrmap 入集）：入口文件 import attrmap 私有名判红。"""
    rel = "src/godot_qa_toolkit/cli_measure_map.py"
    p = tmp_path / "cli_measure_map.py"
    p.write_text("from .attrmap.map_source import _load_map_doc\n",
                 encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) == 1 and "_load_map_doc" in hits[0]


def test_l9_attrmap_public_import_is_clean(tmp_path):
    """L9 对照（attrmap 入集）：同名公开 `load_map` 不判。"""
    rel = "src/godot_qa_toolkit/cli_measure_map.py"
    p = tmp_path / "cli_measure_map.py"
    p.write_text("from .attrmap.map_source import load_map\n",
                 encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


def test_l10_attrmap_domain_importing_entry_is_red(tmp_path):
    """L10 负例（attrmap 入集）：attrmap 目录源文件 import 入口层判红。"""
    rel = "src/godot_qa_toolkit/attrmap/newmod.py"
    p = tmp_path / "newmod.py"
    p.write_text("from ..cli_mutation import cmd_mutation\n",
                 encoding="utf-8")
    hits = layering_offenders([(rel, p)])
    assert len(hits) == 1 and "cli_mutation" in hits[0]


def test_l10_attrmap_non_entry_import_is_clean(tmp_path):
    """L10 对照（attrmap 入集）：同目录非入口层 import 不判。"""
    rel = "src/godot_qa_toolkit/attrmap/newmod.py"
    p = tmp_path / "newmod.py"
    p.write_text("from .map_source import load_map\n", encoding="utf-8")
    assert layering_offenders([(rel, p)]) == []
