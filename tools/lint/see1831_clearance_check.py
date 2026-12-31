#!/usr/bin/env python3
"""SEE-1831 §SPEC-008 起点清零核对脚本（只读、零子进程）。

用法：``python3 tools/lint/see1831_clearance_check.py``

对当前树计算清零范围（动态闭包谓词：符号 ∈ 69358a5d 原始定义名集合，
目标模块 ∈ 当前树承接模块；opaque/unattributed/instance 三档不在范围，
登记接缝名在分类期已免判），输出范围内现存键与处数。范围内仍有键退出
码 1，清零完成退出码 0（§SPEC-008 收官判据；门首交付时输出起点范围
真实非零的键数）。"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT))

from tests.unit.lint_rules_see1773 import src_files  # noqa: E402
from tests.unit.lint_rules_see1773_seam import tests_files  # noqa: E402
from tests.unit.lint_rules_see1831 import (  # noqa: E402
    clearance_offenders, patch_gate_events)


def clearance_report(files_t=None, files_s=None) -> dict:
    """清零报告（自检直接调用）：现存范围内键、键数、处数。"""
    if files_t is None:
        files_t = tests_files()
    if files_s is None:
        files_s = src_files()
    events = patch_gate_events(files_t, files_s)
    return clearance_offenders(events)


def run(argv) -> int:
    rep = clearance_report()
    print(f"清零范围现存键: {rep['remaining_keys']}"
          f"（处数 {rep['remaining_events']}）")
    for k in sorted(rep["remaining"]):
        print(f"  {k.replace('|', ' :: ')} x{rep['remaining'][k]}")
    if rep["remaining_keys"]:
        print("clearance: NOT CLEARED（范围内仍有键，退出码 1）",
              file=sys.stderr)
        return 1
    print("clearance: CLEARED")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv))
