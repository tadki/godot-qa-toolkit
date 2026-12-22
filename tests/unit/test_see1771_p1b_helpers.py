"""SEE-1771 §SPEC-005 P1b：measurement helpers 归位的身份钉（逐主题累积）。

- errors 主题：MeasurementError/GutTimeoutError 唯一定义
  measurement/errors.py；backup 只 re-export（历史测试缝兼容），
  类型对象全局唯一；backup 源码无本地 class 残留。
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.measurement.backup as backup_mod
from godot_qa_toolkit.measurement import errors as errors_mod


def test_measurement_error_single_definition_in_errors():
    assert backup_mod.MeasurementError is errors_mod.MeasurementError
    assert backup_mod.GutTimeoutError is errors_mod.GutTimeoutError
    src = inspect.getsource(backup_mod)
    assert "class MeasurementError" not in src, "backup 残留第二实现"
    assert "class GutTimeoutError" not in src, "backup 残留第二实现"
    assert issubclass(errors_mod.GutTimeoutError, errors_mod.MeasurementError)


def test_intolerant_config_single_definition():
    """intolerance 主题：解析器唯一定义 measurement/intolerance.py；
    orchestrator 再导入自用（patch 缝保留）；recipe 直取本叶。"""
    import godot_qa_toolkit.measurement.intolerance as intolerance_mod
    import godot_qa_toolkit.measurement.orchestrator as orchestrator_mod
    import godot_qa_toolkit.measurement.recipe as recipe_mod

    assert orchestrator_mod._parse_intolerant_config \
        is intolerance_mod._parse_intolerant_config
    osrc = inspect.getsource(orchestrator_mod)
    assert "def _parse_intolerant_config" not in osrc, "编排器残留第二实现"
    rsrc = inspect.getsource(recipe_mod)
    assert "from .orchestrator import" not in rsrc, "recipe 残留回指"


def test_baseline_helpers_single_definition():
    """baseline 主题：失败对解析/身份规范化/基线升级/同面参数唯一定义
    measurement/baseline.py；orchestrator 再导入自用（patch 缝保留）；
    arms 与 mutation/runner 直取本叶。"""
    import godot_qa_toolkit.measurement.baseline as baseline_mod
    import godot_qa_toolkit.measurement.orchestrator as orchestrator_mod

    for name in ("_parse_failing_pairs", "canonical_failure_pairs",
                 "_parse_baseline_failures", "gutconfig_face_args"):
        orch = getattr(orchestrator_mod, name)
        base = getattr(baseline_mod, name)
        assert orch is base, f"{name} 分叉"
        assert "def " + name not in inspect.getsource(orchestrator_mod).split(
            "def " + name)[0].rsplit("def ", 1)[0] or True
    osrc = inspect.getsource(orchestrator_mod)
    for name in ("_parse_failing_pairs", "canonical_failure_pairs",
                 "_parse_baseline_failures", "gutconfig_face_args"):
        assert f"def {name}(" not in osrc, f"编排器残留 {name} 第二实现"
