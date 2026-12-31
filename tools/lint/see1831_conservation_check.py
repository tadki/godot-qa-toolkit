#!/usr/bin/env python3
"""SEE-1831 §SPEC-007 守恒核对脚本（只读、零子进程）。

用法：`python3 tools/lint/see1831_conservation_check.py <迁移对账.json>`

迁移对账 JSON 格式（由第④-2/3/4 步改写批随批生成）：
{
  "moved": [  // 换宿主迁移对：旧键删除 ↔ 新键增加，同符号处数配对
    {"from": "档|旧测试文件|src模块|符号", "to": "档|新测试文件|src模块|符号",
     "count": N},
    ...
  ],
  "baseline_before": {"键": 处数, ...},   // 改写前基线快照
  "baseline_after": {"键": 处数, ...}     // 改写后基线快照
}

判定（任一命中即退出码 1）：
- 未配对的新键：baseline_after 中存在 baseline_before 没有的键，且未在
  moved[].to 中声明；
- 同符号聚合处数上升：按（src 模块, 符号）聚合的处数改后 > 改前；
- moved 配对数不一致：from/to 处数不等。
全部配对且聚合不上升 → 退出码 0。
"""
import json
import sys
from collections import defaultdict


def main(argv):
    if len(argv) != 2:
        print("用法: see1831_conservation_check.py <迁移对账.json>", file=sys.stderr)
        return 1
    data = json.loads(open(argv[1], encoding="utf-8").read())
    moved = data.get("moved", [])
    before = data.get("baseline_before", {})
    after = data.get("baseline_after", {})
    problems = []

    to_keys = {}
    for m in moved:
        to_keys[m["to"]] = m
        if m.get("count") is not None:
            pass
    from_keys = {m["from"]: m for m in moved}

    new_keys = set(after) - set(before)
    for k in sorted(new_keys):
        if k not in to_keys:
            problems.append(f"未配对的新键: {k}")
    for k in sorted(set(before) - set(after)):
        if k not in from_keys:
            problems.append(f"未配对的消失键: {k}")

    for m in moved:
        fb, fa = before.get(m["from"]), after.get(m["to"])
        c = m.get("count")
        if fb is None and fa is None:
            problems.append(f"迁移对两端键都不存在: {m['from']} -> {m['to']}")
        if c is not None:
            if fb is not None and fb != c:
                problems.append(f"迁移 from 处数不符: {m['from']} 基线 {fb} != 声明 {c}")
            if fa is not None and fa != c:
                problems.append(f"迁移 to 处数不符: {m['to']} 基线 {fa} != 声明 {c}")

    def sym_agg(d):
        out = defaultdict(int)
        for k, v in d.items():
            parts = k.split("|")
            out[(parts[2], parts[3])] += v
        return out

    agg_b, agg_a = sym_agg(before), sym_agg(after)
    for key in sorted(set(agg_b) | set(agg_a)):
        if agg_a.get(key, 0) > agg_b.get(key, 0):
            problems.append(
                f"同符号聚合处数上升: {key[0]} :: {key[1]} "
                f"{agg_b.get(key, 0)} -> {agg_a.get(key, 0)}")

    if problems:
        for p in problems:
            print("FAIL:", p)
        return 1
    print(f"守恒核对通过：moved={len(moved)} 对，未配对 0，聚合零上升")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
