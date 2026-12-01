"""gutexec 接口类型（SEE-1679 M3 零行为抽取的新 API 面）。

``RunRequest`` / ``RunResult`` / ``Selection`` / ``LegResult`` 是执行层的
标准输入输出形态（计划定案：输入含工作区、选面、超时、环境、插桩钩子、
隔离；输出含状态、退出码、通过失败数、失败用例名、输出、耗时、通道、
执行账）。M3 只交付类型与 ``cold.run_once`` 的投影；选面投影到常驻 req、
插桩钩子拒绝常驻的路由规则与 ``run_legs`` 统一入口按定案归 M7 调用点
迁移（等价门在第二个消费者出现前不下沉）。

错误族沿用搬移前的具名异常（同一类对象，非新层级）：
- ``BinaryConfigError``（engine）——二进制配置/不可启动；
- ``IsolationProvisionError``（engine）——一次性 user:// 目录建不出；
- ``SlotProvisionError``（workspace）——影子槽制备/导入缓存缺失。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .engine import BinaryConfigError, IsolationProvisionError  # noqa: F401
from .parse import GUT_SCRIPT_RES_PATH
from .workspace import SlotProvisionError  # noqa: F401


@dataclass
class Selection:
    """执行选面（冷 argv 与常驻 req 的共同投影源）。

    - ``tests_glob=None``：full 审计面（冷通道恒递归收集）；
    - ``tests_glob`` 以 ``.gd`` 结尾：单脚本精确（``-gselect``）；
    - 其余：显式目录面（冷通道按项目 `.gutconfig.json` 决定递归）；
    - ``scripts``：精确脚本清单（常驻 req 的 ``tests_scripts`` 面；冷通道
      不消费，M7 调用点迁移时启用）。
    """

    tests_glob: str | None = None
    scripts: tuple[str, ...] = ()


@dataclass
class RunRequest:
    """一次 GUT 执行请求（冷通道形态）。

    ``spawn`` / ``command`` / ``project_path`` / ``gate`` 是接缝注入口：
    缺省取 ``engine`` 的权威对象；唯一 M3 消费者（``runner._run_gut_on_project``
    的 3 参外壳）传入其模块命名空间在调用时读到的绑定，使旧命名空间动态
    补丁（``runner.spawn_godot`` 等）继续命中。
    """

    project_root: str
    timeout_s: int = 600
    selection: Selection = field(default_factory=Selection)
    env_extra: dict | None = None
    script: str = GUT_SCRIPT_RES_PATH
    gate_root: str | None = None
    spawn: Callable | None = None
    command: Callable | None = None
    project_path: Callable | None = None
    gate: type | None = None


@dataclass
class RunResult:
    """一次 GUT 执行的结果（冷通道投影；与搬移前返回形态信息等价）。

    ``rc`` / ``tail`` 与旧 ``_run_gut_on_project`` 的 ``(rc, tail)`` 逐位
    一致；``elapsed_s`` / ``transport`` 是新增披露字段（不改既有消费面）。
    """

    rc: int
    tail: str
    elapsed_s: float = 0.0
    transport: str = "cold"


@dataclass
class LegResult:
    """常驻会话单腿结果的结构化投影（M3 仅类型落位）。

    权威字段集见 ``mutation.worker_session.WorkerLegResult``（M3 零行为：
    常驻会话本体物理迁至 ``gutexec.resident.WorkerSession``，其 leg 结果
    类型即权威；本投影类型供统一入口消费，M7 启用）。
    """

    leg: int
    ok: bool = False
    fatal: bool = False
    fatal_reason: str = ""
    pass_count: int = 0
    fail_count: int = 0
    tests_ran: int | None = None
