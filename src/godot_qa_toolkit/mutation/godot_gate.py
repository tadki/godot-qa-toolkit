"""跨进程 godot 并发闸兼容别名（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec.engine``（§2 并发闸段；函数体逐字节一致）。
本模块经 ``sys.modules`` 指向同一模块对象——``godot_qa_toolkit.mutation.godot_gate.*``
与 ``gutexec.engine.*`` 是同一命名空间，闸的模块全局补丁面（``fcntl``、
``os.cpu_count``、``GlobalGodotGate`` 方法补丁）落在同一字典上，逐条继续
命中权威对象，不做顶层直接绑定短路。
"""

from __future__ import annotations

import sys as _sys

from ..gutexec import engine as _engine

_sys.modules[__name__] = _engine
