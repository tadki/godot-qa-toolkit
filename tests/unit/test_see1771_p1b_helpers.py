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
