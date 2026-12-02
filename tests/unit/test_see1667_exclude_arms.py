"""SEE-1667 §SPEC-004（B-BUG-003）：`--exclude gut_dir` 对插桩臂生效。

懒基线面与插桩臂分片共用同一消费侧过滤出处（recipe JSON 与哈希不变，
gut_face.dirs 原样保留）；被排除目录的测试不出现在任何臂的执行面；
排除后 GUT 面为空时在起 GUT 之前具名失败；条目匹配规则沿用现状
（strip('/') 后整串相等）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.arms_stage import _arm_plans
from godot_qa_toolkit.measurement.orchestrator import _gutconfig_face_args, \
    gut_dirs_after_exclusions


def _recipe(dirs, exclusions):
    return {"gut_face": {"dirs": list(dirs)}, "exclusions": list(exclusions)}


EXCL = [{"scope": "gut_dir", "entry": "res://tests/performance",
         "reason": "perf-tests-excluded-from-measurement-face"}]


def test_shared_filter_drops_excluded_dir():
    dirs = gut_dirs_after_exclusions(_recipe(
        ["res://tests", "res://tests/performance"], EXCL))
    assert dirs == ["res://tests"]


def test_arm_plans_exclude_excluded_dir(tmp_path):
    (tmp_path / "tests").mkdir()
    recipe = _recipe(["res://tests", "res://tests/performance"], EXCL)
    plans = _arm_plans(Path(tmp_path), recipe, None, 2)
    joined = str([p["args"] for p in plans])
    assert "tests/performance" not in joined
    assert any("res://tests" in str(p["args"]) for p in plans)


def test_face_args_and_arm_plans_same_source(tmp_path):
    (tmp_path / "tests").mkdir()
    recipe = _recipe(["res://tests", "res://tests/performance"], EXCL)
    plans = _arm_plans(Path(tmp_path), recipe, None, 2)
    face = _gutconfig_face_args(recipe)
    assert face == ["-gdir=res://tests"]
    assert [p["args"] for p in plans] == [face]


def test_recipe_input_not_mutated():
    recipe = _recipe(["res://tests", "res://tests/performance"], EXCL)
    gut_dirs_after_exclusions(recipe)
    _gutconfig_face_args(recipe)
    assert recipe["gut_face"]["dirs"] == ["res://tests",
                                          "res://tests/performance"]
    assert len(recipe["exclusions"]) == 1


def test_empty_face_after_exclusions_named_failure(tmp_path):
    """全排除的具名失败已前置到 execute_arms 顶部（复核返工目标7：任何
    臂启动 GUT 之前；并行形态同样成立——排序钉见 chunk_store_r2）；
    _arm_plans 只做消费侧过滤不再抛。"""
    (tmp_path / "tests").mkdir()
    recipe = _recipe(["res://tests/performance"], EXCL)
    plans = _arm_plans(Path(tmp_path), recipe, None, 2)
    assert all("tests/performance" not in str(p["args"]) for p in plans)
    from godot_qa_toolkit.measurement.arms import \
        guard_gut_face_not_fully_excluded
    from godot_qa_toolkit.measurement.backup import MeasurementError
    with pytest.raises(MeasurementError) as ei:
        guard_gut_face_not_fully_excluded(recipe)
    assert "tests/performance" in str(ei.value)


def test_no_dirs_no_exclusions_legacy_behavior():
    recipe = _recipe([], [])
    assert gut_dirs_after_exclusions(recipe) == []
    assert _gutconfig_face_args(recipe) == []


def test_entry_matching_rule_strips_slashes():
    dirs = gut_dirs_after_exclusions(_recipe(
        ["res://tests", "res://tests/performance/"],
        [{"scope": "gut_dir", "entry": "res://tests/performance",
          "reason": "r"}]))
    assert dirs == ["res://tests"]
