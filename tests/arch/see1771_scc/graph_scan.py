"""SEE-1771 §SPEC-005 P0：文件级依赖图扫描器（可独立重放的证据源）。

复用 D4 判据（tests/unit/lint_rules_see1771.py）P0 修正后的解析构件：
全 AST（模块级 + 函数内延迟 import）、包级 from-import 子模块优先、
子模块缺失才落包 `__init__`、level-1/2 相对导入、绝对导入、as 别名。

输出机器可读图 JSON（nodes / edges + 语句级 evidence / 计数），供
`replay_scc.py` 用同一 Tarjan 重放。只读扫描，不改产品行为。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

REPO = Path(__file__).parents[3]

from tests.unit.lint_rules_see1771 import (  # noqa: E402
    _file_map, _from_targets,
    _import_names_targets, src_files,
)
from tests.unit import lint_parse_cache as _CACHE  # noqa: E402

GRAPH_SCHEMA = "see1771-scc-graph/1"


def _resolved_statements(rel: str, my_pkg: str, nodes, fm: dict):
    """单文件 → [(import 语句节点, 解析目标文件列表)]（统一解析；
    nodes 为共享 import 节点索引表，免整树重走）。"""
    out = []
    for node in nodes:
        targets: list = []
        if isinstance(node, ast.ImportFrom):
            targets = _from_targets(rel, node, fm)
        elif isinstance(node, ast.Import):
            targets = _import_names_targets(rel, node, fm)
        if targets:
            out.append((node, targets))
    return out


def domain_of(rel: str) -> str:
    """gqt 功能域标签：包目录（``attrmap/``）或顶层文件名。"""
    parts = rel.split("/")
    if len(parts) > 3:
        return f"{parts[2]}/"
    return parts[-1]


def build_graph(files=None) -> dict:
    """扫描真树 → 图 JSON。边 = (源文件, 目标文件)；同一 import 语句
    解析出多条边时语句证据按 (源文件, 行号) 全局去重（语句计数口径 =
    支撑图内边的去重语句总数，对齐 §SPEC-005 基线 314）。同一 files
    列表（含 files=None 时解析得到的共享列表）重复调用共享派生结果。"""
    if files is None:
        files = src_files()
    return _CACHE.derived("see1771_scc.build_graph", files,
                          lambda: _build_graph(files))


def _build_graph(files) -> dict:
    fm = _file_map(files)
    file_rels = {rel for rel, _t in files}
    edge_stmts: dict = {}
    stmt_index: dict = {}
    for (rel, _tree), nodes in zip(files, _CACHE.import_node_lists(files)):
        if rel not in fm.values():
            continue
        my_parts = rel.split("/")[2:]
        my_pkg = ".".join(my_parts[:-1])
        for node, targets in _resolved_statements(rel, my_pkg, nodes, fm):
            key = (rel, getattr(node, "lineno", 0))
            stmt_index.setdefault(key, {
                "file": rel, "line": getattr(node, "lineno", 0),
                "statement": ast.unparse(node),
            })
            for tgt in targets:
                edge_stmts.setdefault((rel, tgt), set()).add(key)
    nodes = sorted(file_rels)
    graph_edges = []
    used_stmts = set()
    for (src_rel, dst_rel) in sorted(edge_stmts):
        keys = sorted(edge_stmts[(src_rel, dst_rel)])
        used_stmts.update(keys)
        graph_edges.append({
            "source": src_rel,
            "target": dst_rel,
            "source_domain": domain_of(src_rel),
            "target_domain": domain_of(dst_rel),
            "evidence": [stmt_index[k] for k in keys],
        })
    return {
        "schema": GRAPH_SCHEMA,
        "anchor": "src/godot_qa_toolkit/attrmap/map_contract.py",
        "node_count": len(nodes),
        "edge_count": len(graph_edges),
        "import_statement_count": len(used_stmts),
        "nodes": [{"path": n, "domain": domain_of(n)} for n in nodes],
        "edges": graph_edges,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, help="输出图 JSON 路径")
    args = ap.parse_args()
    graph = build_graph()
    Path(args.out).write_text(
        json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"graph: nodes={graph['node_count']} edges={graph['edge_count']} "
          f"stmts={graph['import_statement_count']} -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
