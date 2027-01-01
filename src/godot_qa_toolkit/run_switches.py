"""SEE-1773 A3（§SPEC-001）：CLI 旗标 → 域开关的显式会话上下文。

历史通道是入口层把旗标写进 ``os.environ``、域消费点直接读环境变量——
参数流不经 argparse 不可静态审计，进程级恢复靠 ``main()`` 手工枚举
（SEE-1768 A3）。本模块把该黑板收口为单一持有者：入口层构造
:class:`RunSwitches` 并经 :func:`set_active_switches` 注入，域消费点经
``session_*`` 取值 helper 读取；None 字段（旗标未给）回退读环境变量，
保留用户从 shell 设置与测试注入的用户配置面，行为与改前逐位一致。

所有权与生命周期（SEE-1773 lint 规则2 的登记事实）：

- 持有者：本模块 ``_ACTIVE_SWITCHES``（唯一真身）。
- 写者：``cli_mutation.cmd_mutation``（入口门后 set，命令出口
  ``finally`` reset——等价旧「入口门写 env + 串行路径局部恢复 +
  ``main()`` 进程级恢复」的防跨命令泄漏语义）；``merging._chunk_worker``
  经 :func:`use_active_switches` 从分片 payload 装载（spawn/forkserver
  子进程不靠 fork 继承，任务结束恢复调用前态）。
- 读者：``mutation.runner_dryrun._check_baseline_requested``、
  ``mutation.truth_select._intolerant_tests_config``、
  ``measurement.orchestrator.fail_on_red_baseline``。
- ``GQT_GODOT_BIN`` 的覆盖值已改走 ``gutexec.godot_bin_slot`` 会话槽，
  派生子进程由 ``merge_into_env`` 并入各自 env 字典；
  ``GQT_ATTRIBUTION_MAP_MODE`` 仍为用户外部配置读取面。E1 写点零容忍
  后 ``cli.py`` 不再持有 ``_CLI_PROC_ENV_KEYS`` 进程级恢复枚举。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["RunSwitches", "set_active_switches", "get_active_switches",
           "use_active_switches", "session_check_baseline",
           "session_intolerant_tests", "session_fail_on_red_baseline"]


@dataclass(frozen=True)
class RunSwitches:
    """单次 mutation 运行的显式开关集（None = 旗标未给，域回退 env）。

    - ``check_baseline``：``--check-baseline``（dry-run 计划的基线健康
      前置是否执行）。
    - ``intolerant_tests``：``--intolerant-tests`` 声明文件路径（选面
      豁免不耐受用例）。
    - ``fail_on_red_baseline``：``--fail-on-red-baseline``（自动建图红
      证据拒绝安装）。
    """

    check_baseline: "bool | None" = None
    intolerant_tests: "str | None" = None
    fail_on_red_baseline: "bool | None" = None


# 会话槽：None = 当前无活动 run 的显式开关（域全量回退 env 用户配置面）。
# 只经 set_active_switches 重绑；get_active_switches 只读。
_ACTIVE_SWITCHES: "RunSwitches | None" = None


def set_active_switches(switches: "RunSwitches | None") -> None:
    """注入/复位当前 run 的显式开关（入口层 dispatch 派发点专用）。"""
    global _ACTIVE_SWITCHES
    _ACTIVE_SWITCHES = switches


def get_active_switches() -> "RunSwitches | None":
    """当前 run 的显式开关；无活动 run 时 None。"""
    return _ACTIVE_SWITCHES


def use_active_switches(switches: "RunSwitches | None"):
    """任务作用域装载/恢复上下文（worker 分片入口专用）：进入装载
    payload 携带的槽快照、退出恢复调用前态——池复用 worker 不跨任务
    泄漏（镜像 ``face_events.use_prepare_events`` 的既有模式）。"""
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        saved = _ACTIVE_SWITCHES
        set_active_switches(switches)
        try:
            yield _ACTIVE_SWITCHES
        finally:
            set_active_switches(saved)

    return _ctx()


def session_check_baseline() -> "bool | None":
    """``--check-baseline`` 显式值；未注入或旗标未给时 None。"""
    s = _ACTIVE_SWITCHES
    return None if s is None else s.check_baseline


def session_intolerant_tests() -> "str | None":
    """``--intolerant-tests`` 显式路径；未注入或旗标未给时 None。"""
    s = _ACTIVE_SWITCHES
    return None if s is None else s.intolerant_tests


def session_fail_on_red_baseline() -> "bool | None":
    """``--fail-on-red-baseline`` 显式值；未注入或旗标未给时 None。"""
    s = _ACTIVE_SWITCHES
    return None if s is None else s.fail_on_red_baseline


# SEE-1806：Gherkin 臂运行时开关单源（orchestrator 与账面读门共用）。
ENV_GHERKIN_DISABLED = "GQT_MEASUREMENT_GHERKIN_DISABLED"
ENV_ACCEPTANCE_DISABLED_RETIRED = "GQT_MEASUREMENT_ACCEPTANCE_DISABLED"
_GHERKIN_DISABLED_OFF = ("", "0", "false")


def retired_acceptance_disabled_set() -> bool:
    """退役旧开关是否被设置（存在即 fail-loud，含空串/空白）。"""
    import os as _os

    return ENV_ACCEPTANCE_DISABLED_RETIRED in _os.environ


def gherkin_arm_disabled_fact() -> bool:
    """Gherkin 臂当前是否停用（只读 env；不回查上次写回的臂状态）。"""
    import os as _os

    raw = _os.environ.get(ENV_GHERKIN_DISABLED, "0")
    return raw.strip() not in _GHERKIN_DISABLED_OFF


def retired_acceptance_disabled_message() -> str:
    """退役旧开关在场时的统一 fail-loud 文案（单源，两消费方共用）。"""
    return (f"{ENV_ACCEPTANCE_DISABLED_RETIRED} is retired — use "
            f"{ENV_GHERKIN_DISABLED}=1 to pause the gherkin arm "
            f"(fail-loud: the retired name is never ignored silently)")
