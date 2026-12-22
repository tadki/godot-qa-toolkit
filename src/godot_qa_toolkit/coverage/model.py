"""coverage 低层类型中立叶（SEE-1771 §SPEC-005 P1a）。

`ExecutableLine` / `BranchItem` / `BranchSet` 原定义在 coverage/runner.py
（且 runner 从 registry.lines 导入同名类型后被本地定义遮蔽——同名双
实现）。instrument（插桩生成器）经 `_rt()` 运行时回指 runner 取类型，
是 P1a 要拆除的回指边。类型提为本中立叶后，runner/instrument/消费方
全部引用同一对象（身份钉见 tests/unit/test_see1771_p1a_model_probe.py）。

`registry/lines.py` 的同名 `ExecutableLine`（antlr 树采集器自有定义）
不在本项范围——其采集管线与本叶分属不同来源树，仅 instrument/runner
的插桩消费面统一到本叶。

零依赖（dataclass 以外无 import）——D2 中立叶判据适用。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ExecutableLine:
    line: int
    node: str  # node.data（行所属结构，便于诊断）


@dataclass(frozen=True)
class BranchItem:
    line: int | None  # 分支体首条可执行语句行（映射到行探针 id）


@dataclass(frozen=True)
class BranchSet:
    total: int
    items: tuple[BranchItem, ...] = ()
