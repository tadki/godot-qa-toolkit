"""引擎启动原语兼容别名（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec.engine``（二进制解析链、spawn、user:// 隔离、
并发闸、一次性隔离环境；函数体逐字节一致）。本模块经 ``sys.modules``
指向同一模块对象——``godot_qa_toolkit.mutation.inject.*`` 与
``gutexec.engine.*`` 是同一命名空间，既有 import 与 monkeypatch 补丁链
（``wslpath_win`` / ``_win_path`` / ``_resolved_godot_path`` /
``_BINARY_KIND_CACHE`` / ``subprocess`` / ``detect_binary_kind`` /
``godot_command`` / ``spawn_godot`` / ``mutant_env`` 等模块全局补丁）落在
同一字典上，逐条继续命中权威对象，不做顶层直接绑定短路。
"""

from __future__ import annotations

import sys as _sys

from ..gutexec import engine as _engine

_sys.modules[__name__] = _engine
