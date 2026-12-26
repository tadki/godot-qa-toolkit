# §SPEC-029/D：命令起点在包导入之前取点（单一单调读）——解释器/包导入
# 时间计入 CLI 相位；cli.cmd_mutation 直接引用本值，不在函数内再取。
import time

COMMAND_STARTED_MONOTONIC = time.monotonic()

# SEE-1769 §SPEC-003 D-003：运行时语法覆盖层——任何 gqt 模块被导入都先
# 跑包 init，CLI / 库直调 / pytest 直调 / fork 与 spawn 全部装上（新模块
# 按构造绕不过）；gdtoolkit 缺席即跳过，最小 CI 契约不变。
from godot_qa_toolkit import grammar_override as _grammar_override

_grammar_override.install()
