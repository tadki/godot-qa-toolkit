"""集中环境读取模块（§SPEC-005）：``src/`` 内唯一读取环境变量的模块。

所有环境变量读取都经本模块三个原语取实时值：按调用惰性读取，不缓存、
不做 import 期快照——``monkeypatch.setenv`` 与外部 ``setenv`` 即时生效。
本模块只读环境、从不写环境；除标准库 ``os`` 外零依赖，供各业务域与执行层
共同引用而不引入依赖环。
"""
from __future__ import annotations

import os


def env_get(key: str, default=None):
    """读环境变量当前值（语义同 ``os.environ.get(key, default)``）。"""
    return os.environ.get(key, default)


def env_has(key: str) -> bool:
    """环境变量当前是否存在（语义同 ``key in os.environ``）。"""
    return key in os.environ


def env_snapshot() -> dict:
    """当前进程环境整表的新副本（语义同 ``dict(os.environ)``）。"""
    return dict(os.environ)

_RETIRED_ENV = "GQT_MEASUREMENT_ACCEPTANCE_DISABLED"
_GH_DISABLED_ENV = "GQT_MEASUREMENT_GHERKIN_DISABLED"
_GHERKIN_DISABLED_OFF = ("", "0", "false")


def retired_acceptance_disabled_set() -> bool:
    """退役旧开关是否被设置（存在即 fail-loud，含空串/空白）。"""
    return env_has(_RETIRED_ENV)


def gherkin_arm_disabled_fact() -> bool:
    """Gherkin 臂当前是否停用（只读环境；不回查上次写回的臂状态）。"""
    raw = env_get(_GH_DISABLED_ENV, "0")
    return raw.strip() not in _GHERKIN_DISABLED_OFF
