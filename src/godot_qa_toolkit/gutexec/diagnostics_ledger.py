"""SEE-1773 A5（§SPEC-001）：GUT 诊断累积面的单一持有者。

历史形态是三域各持一套模块级 ``LEDGER``（gherkin/mutate_runner、
mutation/runner_support、measurement/shadowio），跨域靠手写吸收协议
（遍历对方条目、not-in 并入、清空对方，SEE-1768 A5）。本模块把累积面
上收为唯一真身 ``_LEDGER``：三域经 :func:`record` / :func:`snapshot` /
:func:`take` / :func:`clear` 显式接口读写；条目形与去重语义与改前逐位
一致（``{source, level, text, script?}``，条目级 dict 等值去重——三域
既有 ``if d not in ledger: append`` 的单源化）。

所有权与读写者（SEE-1773 lint E3 的登记事实）：

- 持有者：本模块 ``_LEDGER``（唯一累积面真身）。
- 写者（record）：``gherkin.mutate_runner``（drain/冷轮）、
  ``mutation.runner_support``（冷壳/常驻腿/吸收点）、
  ``measurement.shadowio``（建图/量测腿）、``mutation.executor_impl``
  （并行传输键回灌）。
- 读者（snapshot）：``mutation.run_lifecycle``（run 投影，不清）、
  ``measurement.orchestrator``（report 出口，G-R8 不清）、
  ``mutation.runner_entry`` 公开门面。
- 取走即清（take）：各命令落键点（落键后清）、``merging`` 传输、
  ``note_shadowio_leg_diagnostics`` 吸收点。
- 从零（clear）：各 run 入口（G-R6 当次从零）。

三域原模块级名字保留为**退役兼容别名**（绑定同一 list 对象，只增不改
真身重绑），承载既有测试的直接操作面（append/clear/等值断言）与 L9
lint 的形态矩阵；新代码一律走本模块接口。
"""

from __future__ import annotations

__all__ = ["record", "snapshot", "take", "clear", "LEDGER"]

# 唯一累积面真身（条目形 {source, level, text, script?}，见
# gutexec/parse.py 的 _gut_diag 单源）。只经本模块函数就地修改，
# 永不重绑——退役兼容别名依赖对象身份恒定。
_LEDGER: "list[dict]" = []

# 公开只读形态的同一真身（退役兼容别名导入用；不要对它重新赋值）。
LEDGER = _LEDGER


def record(entries) -> None:
    """条目级去重并入当次累积面（空/None 零操作）。"""
    for d in entries or []:
        if d not in _LEDGER:
            _LEDGER.append(d)


def snapshot() -> "list[dict]":
    """当次累积条目副本（投影/出口取走不清——G-R8 出口留存语义）。"""
    return list(_LEDGER)


def take() -> "list[dict]":
    """取走全部条目并清空累积面（落键后清/吸收/传输语义单源）。"""
    out = list(_LEDGER)
    _LEDGER.clear()
    return out


def clear() -> None:
    """累积面从零（run 入口，G-R6 当次从零）。"""
    _LEDGER.clear()
