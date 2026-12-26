"""SEE-1772 §SPEC-007 I1：mutation runner 公开入口（运行时委托）。

既有测试在 runner._baseline_health_precondition 上打 patch；公开入口
经运行时委托（函数体每次调用读取 runner 模块当前属性）保住补丁缝。
（runner._LAST_GUT_DIAGNOSTICS 的公开门面 get_last_gut_diagnostics 已随
SEE-1773 收尾小修删除——零消费方，G-R12 出口改走持有者 take_merged。）"""
from __future__ import annotations


def baseline_health_precondition(*args, **kwargs):
    """公开入口：基线健康前置校验（运行时委托，patch 缝保持）。"""
    from godot_qa_toolkit.mutation.runner import _baseline_health_precondition
    return _baseline_health_precondition(*args, **kwargs)
