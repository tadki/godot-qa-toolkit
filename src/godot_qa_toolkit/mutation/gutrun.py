"""GUT 输出判定原语兼容面（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec.parse``（函数体逐字节一致）。本模块按名再导出
全部旧命名空间成员——``mutation.gutrun.*`` 的既有 import 与消费点
（runner / runhelp / worker_channel / gherkin.run / gherkin.suite /
gherkin.mutate_runner / measurement.increment）不变。该模块面无可补丁的
模块全局（测试补丁清单为零行），按名转发即可维持调用链。
"""

from __future__ import annotations

from ..gutexec.parse import (  # noqa: F401 — 同名转发（零行为抽取）
    GUT_SCRIPT_RES_PATH,
    _GODOT_LAUNCH_ERROR_MARKERS,
    _GUT_RUN_EVIDENCE,
    _looks_like_godot_launch_failure,
    _parse_failing_tests,
    executed_script_headers,
    parse_failures_with_scripts,
    script_evidence,
)
