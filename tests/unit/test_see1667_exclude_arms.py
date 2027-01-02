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
from godot_qa_toolkit.measurement.orchestrator import gutconfig_face_args, \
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
    face = gutconfig_face_args(recipe)
    assert face == ["-gdir=res://tests"]
    assert [p["args"] for p in plans] == [face]


def test_recipe_input_not_mutated():
    recipe = _recipe(["res://tests", "res://tests/performance"], EXCL)
    gut_dirs_after_exclusions(recipe)
    gutconfig_face_args(recipe)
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
    assert gutconfig_face_args(recipe) == []


def test_entry_matching_rule_strips_slashes():
    dirs = gut_dirs_after_exclusions(_recipe(
        ["res://tests", "res://tests/performance/"],
        [{"scope": "gut_dir", "entry": "res://tests/performance",
          "reason": "r"}]))
    assert dirs == ["res://tests"]


def test_gut_face_fully_excluded_guard_raises_measurement_error():
    """复核返工目标7：全排除检查前置到 execute_arms 顶部，且异常类型
    收窄为 MeasurementError（不再裸 Exception）。"""
    import pytest

    from godot_qa_toolkit.measurement.arms import \
        guard_gut_face_not_fully_excluded
    from godot_qa_toolkit.measurement.backup import MeasurementError

    recipe = {"gut_face": {"dirs": ["res://tests/performance"]},
              "exclusions": [{"scope": "gut_dir",
                              "entry": "res://tests/performance",
                              "reason": "r"}]}
    with pytest.raises(MeasurementError) as ei:
        guard_gut_face_not_fully_excluded(recipe)
    assert "tests/performance" in str(ei.value)
    # 非全排除不拦
    guard_gut_face_not_fully_excluded(
        {"gut_face": {"dirs": ["res://tests", "res://tests/performance"]},
         "exclusions": [{"scope": "gut_dir",
                         "entry": "res://tests/performance", "reason": "r"}]})

    from godot_qa_toolkit.measurement.arms import guard_gut_face_not_fully_excluded as _g_guard
    from godot_qa_toolkit.measurement.backup import MeasurementError as _MError
    import pytest as _pytest_g
    _r_g = {'gut_face': {'dirs': ['res://tests/a']}, 'exclusions': [{'scope': 'gut_dir', 'entry': 'res://tests/a', 'reason': 'r'}, {'scope': 'gut_test', 'entry': 'res://tests/b::test_x', 'reason': 'r2'}]}
    with _pytest_g.raises(_MError) as _ei_g:
        _g_guard(_r_g)
    assert "exclusions=['res://tests/a']" in str(_ei_g.value), str(_ei_g.value)
    assert 'res://tests/b::test_x' not in str(_ei_g.value), str(_ei_g.value)


def test_execute_arms_guard_fires_before_any_arm(monkeypatch):
    """复核返工目标7：serial 与 --arms-parallel 两种形态下，全排除的
    具名失败都发生在任何臂启动之前（臂 runner 未被调用）。"""
    import pytest

    from godot_qa_toolkit.measurement import arms as arms_mod
    from godot_qa_toolkit.measurement.backup import MeasurementError

    started: list[str] = []

    def _leg(req):
        started.append("gut_leg")
        from tests.support.gut_leg_fake import make_leg_result
        return make_leg_result(0, "Run Summary\n")

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    recipe = {"gut_face": {"dirs": ["res://tests/performance"]},
              "exclusions": [{"scope": "gut_dir",
                              "entry": "res://tests/performance",
                              "reason": "r"}]}
    for parallel in (False, True):
        started.clear()
        with pytest.raises(MeasurementError):
            arms_mod.execute_arms(
                root=None, recipe=recipe, arms_parallel=parallel,
                gherkin_keys=None, gherkin_shards=1, gherkin_adaptive=False,
                arm_kwargs={})
        assert started == [], \
            f"arms must not start (parallel={parallel}): {started}"
