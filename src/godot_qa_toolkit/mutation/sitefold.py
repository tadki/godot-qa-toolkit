"""SEE-1691 §SPEC-001 — 续行位点消费侧折叠（语句起始行归属）。

GQT 行级覆盖按语句起始行记录（块入口探针命中后展开 block_map），变异位点
却可落在语句内部任意 token（多行字典 / 调用参数 / 布尔条件的续行）——位点
行在 line_to_tests / script_to_lines 查不到，默认路径恒判 uncovered
（SEE-1683 实测 69 个）。Owner 定案（D-003）：消费侧折叠，不做语句覆盖
展开——插桩、Attribution Map schema、行事实与 CRAP 覆盖口径不变。

折叠目标与插桩的可执行语句面**同一真源**（registry.lines 的
EXECUTABLE_NODE_NAMES / paren_depths / class_def 剪枝）：只有插桩会为其
产出行事实的语句才参与折叠，保证折叠后的行在映射中可查。无法归属到任何
可执行语句 span 的行由调用方按既有 no_mapped 语义具名处理（本模块返回
unattributable 清单，不静默判 covered、不静默丢弃）。
"""

from __future__ import annotations

import bisect
import sys
from functools import lru_cache
from pathlib import Path

from gdtoolkit.parser import parser as gdtoolkit_parser

from godot_qa_toolkit.registry.lines import (EXECUTABLE_NODE_NAMES, node_line,
                              paren_depths, tree_depth_walk)


@lru_cache(maxsize=8)
def statement_spans(src: str) -> tuple[tuple[int, int], ...]:
    """可执行语句 (起始行, 结束行) 有序 span 集（解析一次，进程内缓存）。

    收集规则与 coverage 插桩的可执行行面同源（registry.lines 单一真源）：
    EXECUTABLE_NODE_NAMES、起始行括号深度 0、class_def 体剪枝。结束行由
    lark meta.end_pos 经行偏移换算（ops._line_offsets 同一口径）。"""
    tree = gdtoolkit_parser.parse(src, gather_metadata=True)
    offsets = [0]
    for line in src.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    depths = paren_depths(src)
    spans: set[tuple[int, int]] = set()

    def visit(node, _depth=0):
        if getattr(node, "data", None) not in EXECUTABLE_NODE_NAMES:
            return
        meta = getattr(node, "meta", None)
        if meta is None or meta.empty:
            return
        start = node_line(node)
        if not start or start > len(depths) or depths[start - 1] != 0:
            return
        end_pos = getattr(meta, "end_pos", None)
        # end_pos 指向语句末字符（含）之后的偏移；落在行首换行处时归前一行
        end = bisect.bisect_left(offsets, end_pos) if isinstance(
            end_pos, int) and 0 <= end_pos <= offsets[-1] else start
        spans.add((start, max(start, min(end, len(depths)))))

    tree_depth_walk(tree, visit,
                    prune=lambda n: getattr(n, "data", None) == "class_def")
    return tuple(sorted(spans))


def fold_lines(src: str, lines) -> tuple[dict[int, int], list[int]]:
    """请求行 → 语句起始行折叠（消费侧单点；语句起始行恒等）。

    返回 (folded, unattributable)：folded 只含归属成功的行（含恒等项）；
    不在任何可执行语句 span 内的行进 unattributable——调用方按既有
    no_mapped / D3 锚语义具名处理，绝不静默判 covered。
    """
    spans = statement_spans(src)
    start_lines = {s for s, _ in spans}
    folded: dict[int, int] = {}
    unattributable: list[int] = []
    for ln in sorted({int(l) for l in lines}):
        if ln in start_lines:
            folded[ln] = ln
            continue
        # 最内层包含 span = start < ln <= end 中 start 最大者（span 按起
        # 始行有序且可嵌套，内层语句的起始行必然更大）
        best: int | None = None
        for s, e in spans:
            if s < ln <= e and (best is None or s > best):
                best = s
        if best is None:
            unattributable.append(ln)
        else:
            folded[ln] = best
    return folded, unattributable


def fold_for_file(root: str, rel: str, lines,
                  src: "str | None" = None) -> tuple[dict[int, int],
                                                     list[int]]:
    """按项目内相对路径折叠（调用方无现成源码文本时读盘；读不到 → 恒等
    折叠——语义退化为折叠前行为，选面按既有 no-mapped 链路具名，不吞错）。
    """
    if src is None:
        try:
            src = (Path(root) / rel).read_text(encoding="utf-8")
        except OSError as e:
            print(f"sitefold: cannot read {root}/{rel} ({e}) — folding "
                  f"degrades to identity (selection keeps no-mapped "
                  f"semantics)", file=sys.stderr)
            want = sorted({int(l) for l in lines})
            return {l: l for l in want}, []
    return fold_lines(src, lines)
