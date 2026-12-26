"""SEE-1772 lint 写法覆盖（§SPEC-007 收口）：L9 入口层私有名门的导入
写法矩阵与 L4/L5 形态判别用例。

L9 覆盖矩阵（绝对与相对、含别名与无别名、多级点链）：
- ``import godot_qa_toolkit.mutation.runner``（无别名，绑定
  ``godot_qa_toolkit``）之后的整链/括号包链访问私有名；
- ``import godot_qa_toolkit.mutation as mut`` / ``from godot_qa_toolkit
  import mutation as m`` 之后的 ``m.runner._x`` 点链；
- 相对写法 ``from . import <域> [as m]``（入口层模块都在包顶层）之后
  的点链；
- 误报反例：无别名 import 不绑定中间段（同名的无关变量
  ``runner`` / ``mutation`` 不判）；包名按整体匹配（
  ``godot_qa_toolkit_extra`` 不判）。
L4/L5 补别名与语句形态的判别用例（变异检验的判据面）。

本文件从蓝图钉测试文件（test_see1772_cli_split_pins.py）分出：lint
用例不进蓝图钉文件，且 lint_rules_see1772.py /
test_atomization_lint_see1772.py 已近 800 行上限（§SPEC-005）。
"""


from __future__ import annotations

from tests.unit.lint_rules_see1772 import (
    entry_private_import_offenders,
    envelope_write_exit_offenders,
    static_module_boundary_offenders,
)


# ───────────── L9 点链报红（经任意导入写法绑定业务域后） ─────────────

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


def test_l9_relative_from_dot_import_alias_chain_is_red(tmp_path):
    """相对写法：``from . import mutation as m`` 后 ``m.runner._x``。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from . import mutation as m\n\n\ndef h():\n"
        "    return m.runner._baseline_health_precondition('', 600)\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_relative_from_dot_import_no_alias_chain_is_red(tmp_path):
    """相对写法：``from . import mutation``（无别名）后点链访问私有名。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from . import mutation\n\n\ndef h():\n"
        "    return mutation.runner._LAST_GUT_DIAGNOSTICS\n",
        encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


def test_l9_relative_module_import_chain_is_red(tmp_path):
    """相对模块形态：``from .mutation import runner as zz`` 后 ``zz._x``。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from .mutation import runner as zz\n\n\ndef h():\n"
        "    return zz._LAST_GUT_DIAGNOSTICS\n", encoding="utf-8")
    hits = entry_private_import_offenders([(rel, p)])
    assert len(hits) >= 1, hits


# ───────────── L9 误报反例（只认 import 实际绑定的名字） ─────────────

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


def test_l9_fp_unbound_runner_name_is_clean(tmp_path):
    """无别名 ``import godot_qa_toolkit.mutation.runner`` 只绑定
    ``godot_qa_toolkit``：同名无关变量 ``runner`` 不是域别名，不判。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation.runner\n\n\ndef f(runner):\n"
        "    return runner._last()\n", encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


def test_l9_fp_unbound_mutation_name_is_clean(tmp_path):
    """无别名 import 的中间段 ``mutation`` 不是绑定名：同名无关变量不判。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "import godot_qa_toolkit.mutation.runner\n\n\ndef f(mutation):\n"
        "    return mutation._last()\n", encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


def test_l9_fp_similar_package_name_is_clean(tmp_path):
    """包名按整体匹配：``godot_qa_toolkit_extra`` 不是本包，不判。"""
    rel = "src/godot_qa_toolkit/cli_mutation.py"
    p = tmp_path / "cli_mutation.py"
    p.write_text(
        "from godot_qa_toolkit_extra import mutation\n\n\ndef h():\n"
        "    return mutation._last()\n", encoding="utf-8")
    assert entry_private_import_offenders([(rel, p)]) == []


# ───────────── L4 别名与直写形态判别（§SPEC-007 收口口径） ────────────

def test_l4_json_dump_to_stdout_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_coverage.py"
    p = tmp_path / "cli_measure_coverage.py"
    p.write_text("import json\nimport sys\n\n\ndef h():\n"
                 "    json.dump({}, sys.stdout)\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1 and "json.dump" in hits[0]


def test_l4_sys_stdout_write_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_coverage.py"
    p = tmp_path / "cli_measure_coverage.py"
    p.write_text("import sys\n\n\ndef h():\n"
                 "    sys.stdout.write('x')\n"
                 "    sys.stdout.writelines(['x'])\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 2 and all("sys.stdout." in x for x in hits)


def test_l4_json_alias_dumps_print_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_coverage.py"
    p = tmp_path / "cli_measure_coverage.py"
    p.write_text("import json as _j\n\n\ndef h():\n"
                 "    print(_j.dumps({'a': 1}))\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1 and "print(json.dumps" in hits[0]


def test_l4_sys_alias_stdout_write_is_red(tmp_path):
    rel = "src/godot_qa_toolkit/cli_measure_coverage.py"
    p = tmp_path / "cli_measure_coverage.py"
    p.write_text("import sys as _s\n\n\ndef h():\n"
                 "    _s.stdout.write('x')\n", encoding="utf-8")
    hits = envelope_write_exit_offenders([(rel, p)])
    assert len(hits) == 1 and "sys.stdout.write" in hits[0]


# ───────────── L5 白名单域与标准库的语句形态反例 ──────────────────────

def test_l5_import_allowed_domain_and_stdlib_from_are_clean(tmp_path):
    """白名单域（arch）的 import 语句形态与标准库 from-import 都不判。"""
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text(
        "import godot_qa_toolkit.arch.gate as gate\n"
        "from json import loads\n\n\ndef h():\n"
        "    return gate.run_arch_gate, loads\n", encoding="utf-8")
    assert static_module_boundary_offenders(rel, p) == []


def test_l5_import_forbidden_reason_is_red(tmp_path):
    """import 语句形态的禁入域违规必须按「禁入」分类（与白名单外区分）。"""
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("import godot_qa_toolkit.gutexec.engine\n\n\ndef h():\n"
                 "    return godot_qa_toolkit.gutexec.engine\n",
                 encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert len(hits) == 1 and "禁入" in hits[0], hits


def test_l5_from_import_forbidden_reason_is_red(tmp_path):
    """from-import 形态的禁入域违规同样按「禁入」分类。"""
    rel = "src/godot_qa_toolkit/cli_measure_static.py"
    p = tmp_path / "cli_measure_static.py"
    p.write_text("def h():\n    from .gutexec.engine import spawn_godot\n"
                 "    return spawn_godot\n", encoding="utf-8")
    hits = static_module_boundary_offenders(rel, p)
    assert len(hits) == 1 and "禁入" in hits[0], hits
