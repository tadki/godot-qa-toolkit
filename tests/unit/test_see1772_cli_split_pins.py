"""SEE-1772 §SPEC-001 cli.py 拆分：符号落位钉与对外面保留钉。

- ``CLI_SPLIT_MAP`` 是拆分的机器可读蓝图（符号 → 定义模块）；本钉逐项
  断言每个符号在新定义模块可取到，作为 patch 点迁移的对照表。
- cli.py 保留入口面（main / build_parser / 全部 cmd_*）与全部移动符号
  的同名再导出：测试对 cli 符号的直接调用/导入面不变，patch 点迁到
  定义模块后经由定义模块命名空间生效。
- 对外命令面零变化由既有契约测试（信封形态、退出码、--help 无清理）
  继续钉住；本钉只补拆分引入的新拓扑。
"""

from __future__ import annotations

import importlib

import pytest
from pathlib import Path
import ast

# 符号 → 定义模块（拆分蓝图；patch 点迁移以此表为准）
CLI_SPLIT_MAP = {
    "cli_envelope": [
        "_emit_godot_unavailable", "_emit", "emit_error", "_error_envelope",
        "_usage_exit", "read_json_document", "write_json_report",
    ],
    "cli_preflight": [
        "_godot_bin_ready", "_apply_godot_bin_or_contract",
        "_resolve_project_root_or_contract",
        "_bootstrap_import_or_contract",
    ],
    "cli_mutation_targets": [
        "_FILE_LINES_RE", "MutationTargetsUnavailable",
        "_git_diff_changed_names", "_scope_universe_or_fail",
        "_git_diff_targets", "_normalize_mutation_targets",
        "_dry_run_no_targets_plan", "_mutation_target_hint",
    ],
    "cli_gherkin": ["_gherkin_compile", "_gherkin_domain_precheck",
                    "_gherkin_import_cache_gate", "cmd_gherkin"],
    "cli_mutation": [
        "_p1_map_source_auto", "_p1_gate_continues", "_p1_gate_notice",
        "_p1_prepare_gate", "_plan_gate_mutation",
        "_plan_only_baseline_health", "_mutation_numeric_arg_error",
        "_mutation_single_target_check", "_mapping_face_gate",
        "_prepare_mapping_face", "_prepare_map_fresh",
        "_map_source_prepare_early", "_mutation_entry_gates",
        "_mutation_failure_envelope", "_mutation_intolerant_disclosure",
        "_MUTATION_PREPARE_OUTCOMES", "_project_last_outcome",
        "_project_mutation_parallelism", "_selection_error_payload",
        "cmd_mutation",
    ],
    "cli_mutation_run": [
        "_kill_bail_flag", "_baseline_break_config",
        "_warn_mutation_timeout", "_parsed_select_lines",
        "_reuse_coverage_flag", "_dispatch_mutation",
        "_run_mutation_serial", "_run_mutation_serial_body",
    ],
    "cli_measure_risk": [
        "_risk_targets_outside_map_universe", "_load_performance_input",
        "_risk_core_tests_error", "_risk_target_paths",
        "_risk_universe_precheck", "_measure_risk_map_warmup",
        "_risk_map_warmup", "_risk_report_persist", "_risk_gen_error_gate",
        "cmd_measure_risk",
    ],
    "cli_measure_static": [
        "cmd_measure_arch", "cmd_measure_complexity", "cmd_measure_parity",
        "cmd_measure_registry_diff", "cmd_measure_scope",
    ],
    "cli_measure_coverage": ["_lark_unexpected_input",
                             "cmd_measure_coverage"],
    "cli_measure_map": [
        "cmd_measure_map_update", "_map_update_invalid_payload",
        "_project_map_parallelism", "_map_update_success_summary",
    ],
    "cli_measure_run": [
        "_measure_timeout_arg_error", "_measure_causal_arg_error",
        "_attribution_args",
        "_attribution_usable", "_acceptance_paused_single_arm",
        "_all_arms_valid", "_dual_arm_uncertified", "union_certified",
        "_measure_run_summary", "_load_baseline_failures",
        "_load_run_recipe", "_run_measurement_or_emit",
        "_write_measurement_report", "_disclose_dual_arm_unmeasurable",
        "_measure_run_targets", "_measure_run_inputs",
        "_measure_run_launch_ready", "cmd_measure_run",
        "_diagnose_summary", "_diagnose_gate", "cmd_measure_diagnose",
        "_gd_targets_under_roots", "cmd_measure_suite",
    ],
}

CLI_ENTRY_FACE = ["main", "build_parser", "cmd_gherkin", "cmd_mutation",
                  "cmd_measure_arch", "cmd_measure_complexity",
                  "cmd_measure_risk", "cmd_measure_parity",
                  "cmd_measure_registry_diff", "cmd_measure_scope",
                  "cmd_measure_suite", "cmd_measure_coverage",
                  "cmd_measure_map_update", "cmd_measure_run",
                  "cmd_measure_diagnose", "cmd_doctor", "cmd_gut_run",
                  "gutrun_jobs_type"]

CLI_REEXPORT_SYMBOLS = sorted(
    sym for syms in CLI_SPLIT_MAP.values() for sym in syms)


@pytest.mark.parametrize("module_name,symbols",
                         sorted(CLI_SPLIT_MAP.items()),
                         ids=[m for m, _ in sorted(CLI_SPLIT_MAP.items())])
def test_moved_symbols_defined_at_new_modules(module_name, symbols):
    mod = importlib.import_module(f"godot_qa_toolkit.{module_name}")
    for sym in symbols:
        assert hasattr(mod, sym), f"{module_name}.{sym} 缺失（拆分落位错）"


def test_cli_entry_face_intact():
    """入口面保留：main/build_parser/全部 cmd_* 仍从 godot_qa_toolkit.cli
    可取（对外命令面零变化的导入面钉）。"""
    cli = importlib.import_module("godot_qa_toolkit.cli")
    for sym in CLI_ENTRY_FACE:
        assert hasattr(cli, sym), f"cli.{sym} 缺失（入口面破损）"


def test_cli_reexports_moved_symbols():
    """cli 再导出全部移动符号：既有测试对 cli 符号的直接调用/导入面
    不变（patch 点另迁定义模块，见各测试文件的 patch 迁移）。"""
    cli = importlib.import_module("godot_qa_toolkit.cli")
    for sym in CLI_REEXPORT_SYMBOLS:
        assert hasattr(cli, sym), f"cli.{sym} 再导出缺失"


def test_no_symbol_dropped_from_split_map():
    """拆分蓝图覆盖完整：cli.py 中定义的全部可移动顶层符号都有归属
    （防止抽取遗漏把符号留在 cli.py 而蓝图没登记——蓝图与实体的双向钉）。"""
    import ast
    from pathlib import Path

    cli_src = Path(__file__).resolve().parents[2] \
        / "src" / "godot_qa_toolkit" / "cli.py"
    tree = ast.parse(cli_src.read_text(encoding="utf-8"))
    mapped = set(CLI_REEXPORT_SYMBOLS)
    stay = {"_add_godot_bin_arg", "_CLI_PROC_ENV_KEYS", "_drift_tool_name",
            "main", "build_parser"}
    top_names = {n.name for n in tree.body
                 if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    top_names |= {t.id for n in tree.body if isinstance(n, ast.Assign)
                  for t in n.targets if isinstance(t, ast.Name)}
    # AnnAssign（带注解赋值，如 `_MUTATION_PREPARE_OUTCOMES: list = []`）
    # 同样是顶层符号——复核 HIGH 修正：只收集 Assign 会漏掉这类定义。
    top_names |= {n.target.id for n in tree.body
                  if isinstance(n, ast.AnnAssign)
                  and isinstance(n.target, ast.Name)}
    unmapped = top_names - mapped - stay
    assert not unmapped, f"cli.py 顶层符号未入拆分蓝图: {sorted(unmapped)}"


def test_legacy_cli_imports_still_work():
    """复核 HIGH 回归钉：拆分前 `from godot_qa_toolkit.cli import X` 成功
    的符号（含 AnnAssign 定义的模块级可变状态），拆分后经再导出面必须
    继续可用，且与定义模块共享同一对象（可变状态身份不分裂）。"""
    cli = importlib.import_module("godot_qa_toolkit.cli")
    from godot_qa_toolkit.cli import _MUTATION_PREPARE_OUTCOMES  # noqa: F401

    mutation = importlib.import_module("godot_qa_toolkit.cli_mutation")
    assert cli._MUTATION_PREPARE_OUTCOMES \
        is mutation._MUTATION_PREPARE_OUTCOMES


def test_error_envelope_canonical_shape():
    """信封单源钉：_error_envelope 的键序与键集（stdout 键序契约）。"""
    from godot_qa_toolkit.cli_envelope import _error_envelope
    assert _error_envelope("t", "m") == {
        "tool": "t", "ok": False,
        "summary": {"error": "m"},
        "failures": [{"reason": "m"}]}
    assert list(_error_envelope("t", "m")) == \
        ["tool", "ok", "summary", "failures"]


def test_cli_split_map_no_duplicate_keys():
    """蓝图键不得重复——重复键会静默覆盖前一份，导致符号缺失。"""
    from pathlib import Path
    import ast as _ast
    src = Path(__file__).resolve().parents[2] / "tests" / "unit" /         "test_see1772_cli_split_pins.py"
    tree = _ast.parse(src.read_text(encoding="utf-8"))
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Dict):
            keys = []
            for k in node.keys:
                if isinstance(k, _ast.Constant) and isinstance(k.value, str):
                    keys.append(k.value)
                elif k is None:
                    keys.append("**")
            dups = [k for k in keys if keys.count(k) > 1 and k.startswith("cli")]
            assert not dups, f"蓝图重复键: {sorted(set(dups))}"


def test_blueprint_equals_facade_reexports():
    """蓝图生效名单与 cli.py 从家族模块再导出的名字集合完全相等。"""
    import ast as _ast

    cli_src = Path(__file__).resolve().parents[2] / "src"         / "godot_qa_toolkit" / "cli.py"
    tree = _ast.parse(cli_src.read_text(encoding="utf-8"))
    # 收集 cli.py 顶层 ImportFrom（level>=1, module 匹配 cli_*）导入的名字
    imported = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level >= 1:
            mod = (node.module or "").split(".")[-1]
            if mod.startswith("cli_"):
                for a in node.names:
                    imported.add(a.asname or a.name)
    mapped = set()
    for syms in CLI_SPLIT_MAP.values():
        mapped |= set(syms)
    # cli.py 自身定义的入口名 + gutrun/doctor 的再导出不在此列
    entry_names = {"main", "build_parser", "cmd_doctor", "cmd_gut_run",
                   "gutrun_jobs_type"}
    diff_imported = imported - mapped - entry_names
    diff_mapped = mapped - imported
    assert not diff_imported,         f"cli.py 再导出但蓝图未登记: {sorted(diff_imported)}"
    assert not diff_mapped,         f"蓝图登记但 cli.py 未再导出: {sorted(diff_mapped)}"

from tests.unit.lint_rules_see1772 import (  # noqa: E402
    entry_private_import_offenders,
)


def test_l9_point_chain_m_runner_private_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit import mutation as m\n\n\ndef h():\n"
        "    return m.runner._baseline_health_precondition('', 600)\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_point_chain_mut_runner_private_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation as mut\n\n\ndef h():\n"
        "    return mut.runner._LAST_GUT_DIAGNOSTICS\n", encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_point_chain_deep_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit import mutation as m\n\n\ndef h():\n"
        "    return m.runner.sub._deep_private\n", encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_positive_public_name_not_flagged(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit import mutation as m\n\n\ndef h():\n"
        "    return m.runner.public_fn()\n", encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


def test_l9_positive_entry_layer_module_not_flagged(tmp_path):
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text("from .cli_envelope import _emit\n\n\ndef h():\n"
                 "    return _emit({})\n", encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []
