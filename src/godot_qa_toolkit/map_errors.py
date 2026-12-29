"""地图契约错误类型兼容门面（SEE-1771 r5 中立契约叶；SEE-1821 CF1 抽取）。

SEE-1821 CF1：错误类型与 ``carry_failure_attrs`` 的定义原样迁至
``map_error_types``（纯类型/helper 定义迁移，零行为变化），本模块仅做
兼容再导出以保持既有公开导入路径与同一类对象。内部消费方改从
``godot_qa_toolkit.map_error_types`` 导入，避免 ``map_errors.py`` 成为
所有地图/测量/变更域测试的公共依赖探针。"""

from __future__ import annotations

from godot_qa_toolkit.map_error_types import (
    BaselineSourceError,
    MapContractError,
    MapLockWaitTimeoutError,
    carry_failure_attrs,
)

__all__ = [
    "BaselineSourceError",
    "MapContractError",
    "MapLockWaitTimeoutError",
    "carry_failure_attrs",
]
