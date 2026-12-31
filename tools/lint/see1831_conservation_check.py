#!/usr/bin/env python3
"""SEE-1831 §SPEC-007/008 守恒核对脚本（只读、零子进程）。

用法：``python3 tools/lint/see1831_conservation_check.py <对账输入.json>``

输入 JSON：改写批（第④-2/3/4 步）随批生成——

.. code-block:: json

    {
      "baseline_before": {"档|测试文件|src模块|符号": 处数, ...},
      "baseline_after":  {"...": 处数, ...},
      "moved": [{"from": "旧键", "to": "新键", "count": 处数}, ...]
    }

只判两条（定稿方案 §2.5）：未配对的新键（迁移声明之外出现新键）；同
（档, src 模块, 符号）聚合处数上升。补丁减少不算失败。任一命中退出码 1。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict


def conservation_problems(before, after, moved) -> "list[str]":
    """两条守恒判据（纯函数；自检直接调用）。"""
    problems: list = []
    moved_to: dict = defaultdict(int)
    moved_from: dict = defaultdict(int)
    for m in moved:
        moved_to[m["to"]] += int(m.get("count", 0))
        moved_from[m["from"]] += int(m.get("count", 0))
    adjusted: dict = {}
    for k, n in after.items():
        rest = n - moved_to.get(k, 0)
        if rest < 0:
            problems.append(
                f"迁移对声明不当：{k} 声明迁入 {moved_to[k]} 处，"
                f"超过该键实际处数 {n}")
        elif rest > 0:
            adjusted[k] = rest
    for k in sorted(adjusted):
        if k not in before:
            problems.append(
                f"未配对的新键（迁移声明外新增）: {k} x{adjusted[k]}")
    agg_b: dict = defaultdict(int)
    agg_a: dict = defaultdict(int)
    for k, n in before.items():
        tier, _rel, mod, sym = k.split("|", 3)
        agg_b[(tier, mod, sym)] += n
    for k, n in adjusted.items():
        tier, _rel, mod, sym = k.split("|", 3)
        agg_a[(tier, mod, sym)] += n
    for agg in sorted(set(agg_a) | set(agg_b)):
        if agg_a[agg] > agg_b[agg]:
            problems.append(
                f"同符号聚合上升: {' :: '.join(agg)} "
                f"{agg_b[agg]}→{agg_a[agg]}")
    return problems


def run(argv) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    with open(argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    problems = conservation_problems(data["baseline_before"],
                                     data["baseline_after"],
                                     data.get("moved", []))
    if problems:
        for p in problems:
            print(p, file=sys.stderr)
        print(f"conservation: FAIL ({len(problems)})", file=sys.stderr)
        return 1
    print("conservation: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv))
