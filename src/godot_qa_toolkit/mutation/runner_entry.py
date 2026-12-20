"""SEE-1772 §SPEC-007 I1：mutation runner 公开入口（运行时委托）。

既有测试在 runner._baseline_health_precondition 与
runner._LAST_GUT_DIAGNOSTICS 上打 patch；公开入口经运行时委托
（函数体每次调用读取 runner 模块当前属性）保住补丁缝。"""
from __future__ import annotations


def baseline_health_precondition(*args, **kwargs):
    """公开入口：基线健康前置校验（运行时委托，patch 缝保持）。"""
    from .runner import _baseline_health_precondition
    return _baseline_health_precondition(*args, **kwargs)


def get_last_gut_diagnostics() -> list:
    """公开入口：返回 runner 模块级诊断累积列表（同一可变对象）。"""
    from .runner import _LAST_GUT_DIAGNOSTICS
    return _LAST_GUT_DIAGNOSTICS
