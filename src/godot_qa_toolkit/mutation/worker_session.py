"""per-slot 常驻 worker 会话兼容面（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec.resident``（``WorkerSession`` /
``WorkerLegResult`` / ``_SessionState`` / 宿主 GD 常量；函数体逐字节
一致）。本模块按名再导出全部旧命名空间成员——``mutation.worker_session.*``
的既有 import 与消费点（worker_channel / 测试断言面 ``WORKER_HOST_GD``）
不变。

patch seam 纪律不变：``time`` / ``subprocess`` / ``GlobalGodotGate`` 的
测试补丁钉在 ``mutation.worker_channel.*`` 命名空间，``resident`` 经
``_wc.<name>`` 惰性代理解析该命名空间（无静态 import 边，不做顶层直接
绑定短路）；``worker_channel.WorkerSession`` 的 15 处类级补丁经
worker_channel 自身的按名绑定照常生效。
"""

from __future__ import annotations

from ..gutexec.resident import (  # noqa: F401 — 同名转发（零行为抽取）
    HOST_SCRIPT_NAME,
    WORKER_DIRNAME,
    WORKER_HOST_GD,
    WorkerLegResult,
    WorkerSession,
    _LazyWorkerChannel,
    _SessionState,
    _wc,
    _bail_info_of,
    _dict_or_none,
    _int_or_none,
    _project_include_subdirs,
)
