"""measurement 错误类型中立叶（SEE-1771 §SPEC-005 P1b）。

`MeasurementError` / `GutTimeoutError` 原定义在 measurement/backup.py
（backup 是 sink 备份实现模块，却长期承担错误类型定义）——错误类型
提为本独立叶后，backup 只 re-export（历史测试缝兼容），其余消费方
直取本模块；类型对象全局唯一（身份钉
tests/unit/test_see1771_p1b_helpers.py）。
"""


class MeasurementError(Exception):
    """measurement 编排入参/前置违例（recipe 非法、目标缺失、GUT 缺失）。"""


class GutTimeoutError(MeasurementError):
    """单次 GUT 拉起超时（§SPEC-047：与拉起失败/执行异常是两种语义——
    超时按名排除、命令成功；其余「没跑成」= 续新作废）。"""
