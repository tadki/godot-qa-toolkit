"""SEE-1754 §SPEC-018：普通目录 ``--tests`` 的可枚举选面与击杀沿用。

目录输入与包含同一批脚本的显式 ``.gd`` 清单使用同一排序稳定测试集合与
证书校验——face 摘要同键、选面可枚举，已杀位点经 resume 沿用，不再仅因
目录形态全部 ``killer_not_selected`` 重跑。空目录 / 非测试文件 / 不存在
路径行为明确；无法证明等价时保守重跑（fail-safe），禁止假沿用。
"""


from __future__ import annotations


from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import diffengine, planner
from godot_qa_toolkit.mutation.ops import Mutant


@pytest.fixture
def dir_proj(tmp_path) -> Path:
    root = tmp_path / "proj"
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_a.gd").write_text("extends GutTest\n")
    (root / "tests" / "unit" / "test_b.gd").write_text("extends GutTest\n")
    (root / "tests" / "unit" / "helper.gd").write_text("extends Node\n")
    return root


def test_directory_enumerates_sorted_stable_scripts(dir_proj):
    """目录 glob → GUT 同语义排序脚本清单（非测试 helper 不进面）。"""
    scripts = planner.selection_scripts_for_gate(
        str(dir_proj), "res://tests/unit/", None)
    assert scripts == ["res://tests/unit/test_a.gd",
                       "res://tests/unit/test_b.gd"]


def test_face_digest_directory_equals_explicit_list(dir_proj):
    """同一批脚本：目录形态与显式清单同 face 摘要（跨形态沿用前提）。"""
    explicit = ["res://tests/unit/test_b.gd", "res://tests/unit/test_a.gd"]
    d = planner.store_face_digest("res://tests/unit/", None,
                                  project_root=str(dir_proj))
    e = planner.store_face_digest(None, explicit)
    assert d == e, f"目录摘要 {d!r} ≠ 显式清单摘要 {e!r}"
    assert d.startswith("scripts:")


def test_directory_run_reuses_explicit_run_kills(dir_proj):
    """显式清单击杀 → 目录重跑：face 同键 + 击杀测试在选面 → 沿用（非
    killer_not_selected）。"""
    prior = {
        "verdict": "killed",
        "face_digest": planner.store_face_digest(
            None, ["res://tests/unit/test_a.gd"]),
        "killed_by": [{"script_path": "res://tests/unit/test_a.gd"}],
        "line": 3, "column": 11, "kind": "AOR", "original": "+", "mutated": "-",
        "operator": "AOR", "scope_hash": "sh1",
    }
    face = planner.store_face_digest("res://tests/unit/", None,
                                     project_root=str(dir_proj))
    old_manifest = {"header_hash": "h", "scopes": {"calc.gd::f": "sh1"},
                    "scene_hash": "sc"}
    gate = diffengine.plan_diff(
        "h", {"calc.gd::f": "sh1"}, old_manifest, _mutants(),
        {prior_sid(_mutants()): prior}, scene_hash="sc",
        cert_validator=lambda kb: True, face_digest=face,
        selection_scripts=planner.selection_scripts_for_gate(
            str(dir_proj), "res://tests/unit/", None),
        face_complete=False)
    assert "killer_not_selected" not in gate.triggers.values()
    assert list(gate.reused) == [prior_sid(_mutants())]


def test_explicit_run_reuses_directory_run_kills(dir_proj):
    """目录击杀 → 显式清单重跑：反向沿用同样成立。"""
    face = planner.store_face_digest("res://tests/unit/", None,
                                     project_root=str(dir_proj))
    prior = {
        "verdict": "killed", "face_digest": face,
        "killed_by": [{"script_path": "res://tests/unit/test_b.gd"}],
        "line": 3, "column": 11, "kind": "AOR", "original": "+", "mutated": "-",
        "operator": "AOR", "scope_hash": "sh1",
    }
    old_manifest = {"header_hash": "h", "scopes": {"calc.gd::f": "sh1"},
                    "scene_hash": "sc"}
    gate = diffengine.plan_diff(
        "h", {"calc.gd::f": "sh1"}, old_manifest, _mutants(),
        {prior_sid(_mutants()): prior}, scene_hash="sc",
        cert_validator=lambda kb: True,
        face_digest=planner.store_face_digest(
            None, ["res://tests/unit/test_a.gd",
                   "res://tests/unit/test_b.gd"]),
        selection_scripts=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
        face_complete=False)
    assert "killer_not_selected" not in gate.triggers.values()
    assert list(gate.reused) == [prior_sid(_mutants())]


def test_unknown_glob_stays_conservative(dir_proj):
    """选面枚举不出来的形态（不存在路径等）→ killer_not_selected 保守
    重跑（不放宽 fail-safe）。"""
    prior = {
        "verdict": "killed", "face_digest": "scripts:x",
        "killed_by": [{"script_path": "res://tests/unit/test_a.gd"}],
        "line": 3, "column": 11, "kind": "AOR", "original": "+", "mutated": "-",
        "operator": "AOR", "scope_hash": "sh1",
    }
    old_manifest = {"header_hash": "h", "scopes": {"calc.gd::f": "sh1"},
                    "scene_hash": "sc"}
    gate = diffengine.plan_diff(
        "h", {"calc.gd::f": "sh1"}, old_manifest, _mutants(),
        {prior_sid(_mutants()): prior}, scene_hash="sc",
        cert_validator=lambda kb: True,
        face_digest=planner.store_face_digest("res://tests/nowhere/", None,
                                              project_root=str(dir_proj)),
        selection_scripts=planner.selection_scripts_for_gate(
            str(dir_proj), "res://tests/nowhere/", None),
        face_complete=False)
    assert "killer_not_selected" in gate.triggers.values()


def test_empty_directory_enumerates_empty_conservative(tmp_path):
    """空目录：枚举为空清单（face 已知但无脚本）——已杀位点保守重跑。"""
    root = tmp_path / "proj2"
    (root / "tests" / "empty").mkdir(parents=True)
    scripts = planner.selection_scripts_for_gate(
        str(root), "res://tests/empty", None)
    assert scripts == []


# ---------------------------------------------------------------------------
# §SPEC-030 H1：`.gutconfig.json` 从项目根读取（GUT 同语义）
# ---------------------------------------------------------------------------

def test_root_gutconfig_include_subdirs_enumerates_nested(tmp_path):
    """根配置 include_subdirs=true：目录选面枚举嵌套脚本（H1——旧实现
    把 --tests 目录当配置根，根配置落空漏 217 个脚本）。"""
    root = tmp_path / "proj3"
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_a.gd").write_text("extends GutTest\n")
    (root / "tests" / "unit" / "nested").mkdir()
    (root / "tests" / "unit" / "nested" / "test_n.gd").write_text(
        "extends GutTest\n")
    (root / "tests" / "unit" / "helper.gd").write_text("extends Node\n")
    (root / ".gutconfig.json").write_text(
        '{"include_subdirs": true}', encoding="utf-8")
    scripts = planner.selection_scripts_for_gate(
        str(root), "res://tests/unit/", None)
    assert scripts == ["res://tests/unit/nested/test_n.gd",
                       "res://tests/unit/test_a.gd"]
    # 目录与显式完整清单同键（face 摘要一致——沿用前提）
    d = planner.store_face_digest("res://tests/unit/", None,
                                  project_root=str(root))
    x = planner.store_face_digest(
        None, ["res://tests/unit/nested/test_n.gd",
               "res://tests/unit/test_a.gd"])
    assert d == x


def test_root_gutconfig_prefix_and_exclude_honored(tmp_path):
    """根配置自定义 prefix 与 tests.exclude 与 GUT 同语义。两者各自判别：
    prefix 丢 → test_b 混入；tests.exclude（.gqt-scope.json dir 条目）
    丢 → 整个被排除的选面目录重新收录（check_a 复现）。"""
    root = tmp_path / "proj4"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "check_a.gd").write_text("extends GutTest\n")
    (root / "tests" / "test_b.gd").write_text("extends GutTest\n")
    (root / ".gutconfig.json").write_text('{"prefix": "check_"}',
                                          encoding="utf-8")
    (root / ".gqt-scope.json").write_text(
        '{"production": {"include": [{"kind": "dir", '
        '"value": "res://scripts", "reason": "game scripts"}]}, '
        '"tests": {"exclude": [{"kind": "dir", "value": "res://tests", '
        '"reason": "tests relocated"}]}}', encoding="utf-8")
    scripts = planner.selection_scripts_for_gate(
        str(root), "res://tests/", None)
    assert scripts == []


def prior_sid(mutants) -> str:
    return mutants[0].stable_id


def _mutants() -> list:
    return [Mutant(file="calc.gd", line=3, column=11, operator="AOR",
                   original="+", mutated="-", kind="AOR"
                   ).with_scope("calc.gd::f", 1, "calc.gd#f#1")]
