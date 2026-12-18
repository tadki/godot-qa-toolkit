# §SPEC-029/D：命令起点在包导入之前取点（单一单调读）——解释器/包导入
# 时间计入 CLI 相位；cli.cmd_mutation 直接引用本值，不在函数内再取。
import time

COMMAND_STARTED_MONOTONIC = time.monotonic()
