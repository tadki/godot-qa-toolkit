"""SEE-1773 A3（§SPEC-001）：CLI 旗标 → 域开关的显式会话上下文。

历史通道是入口层把旗标写进 ``os.environ``、域消费点直接读环境变量——
参数流不经 argparse 不可静态审计，进程级恢复靠 ``main()`` 手工枚举
（SEE-1768 A3）。本模块把该黑板收口为单一持有者：入口层构造
:class:`RunSwitches` 并经 :func:`set_active_switches` 注入，域消费点经
``session_*`` 取值 helper 读取；None 字段（旗标未给）回退读环境变量，
保留用户从 shell 设置与测试注入的用户配置面，行为与改前逐位一致。

所有权与生命周期（SEE-1773 lint 规则2 的登记事实）：

- 持有者：本模块 ``_ACTIVE_SWITCHES``（唯一真身）。
- 写者：``cli_mutation_run._dispatch_mutation``（run 派发点 set，
  ``finally`` reset——等价旧串行路径局部恢复 + ``main()`` 进程级恢复的
  防跨命令泄漏语义）。
- 读者：``mutation.runner_dryrun._check_baseline_requested``、
  ``mutation.truth_select._intolerant_tests_config``、
  ``measurement.orchestrator.fail_on_red_baseline``。
- ``GQT_GODOT_BIN``（gutexec 解析链写回）与 ``GQT_ATTRIBUTION_MAP_MODE``
  （用户配置、cli 仅防御性恢复）不经本模块，继续走
  ``cli._CLI_PROC_ENV_KEYS`` 进程级恢复枚举。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["RunSwitches", "set_active_switches", "get_active_switches",
           "session_check_baseline", "session_intolerant_tests",
           "session_fail_on_red_baseline"]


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
