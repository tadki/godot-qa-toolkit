"""E1 prewarm 导入预热证明兼容别名（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec._prewarm``（公开能力经 ``gutexec.workspace``
再导出；函数体逐字节一致）。本模块经 ``sys.modules`` 指向同一模块对象——
``godot_qa_toolkit.mutation.prewarm_proof.*`` 与 ``gutexec._prewarm.*``
是同一命名空间，预热流的模块全局补丁面（``subprocess`` / ``_run_import``
/ ``_engine_identity`` / ``os`` / ``fcntl`` / ``_locked_flow`` /
``_PrewarmLock.acquire`` 等）落在同一字典上，逐条继续命中权威对象，
不做顶层直接绑定短路。
"""

from __future__ import annotations

import sys as _sys

from ..gutexec import _prewarm as _prewarm_module

_sys.modules[__name__] = _prewarm_module
