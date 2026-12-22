"""SEE-1771 §SPEC-005 P0：同一 Tarjan 实现的 SCC 重放器。

输入 graph_scan 产出的图 JSON（或路线 r2/r2.1 预期图输入），
输出全部非平凡 SCC（按是否跨域标注）。当前图重放 = 目标 25 节点跨域
分量在案；预期图重放 = 跨域 SCC 必须为 0、只允许 mutation/gherkin/
gutexec 单域历史分量。

用法：
    python3 tests/arch/see1771_scc/replay_scc.py --graph <graph.json>
    python3 tests/arch/see1771_scc/replay_scc.py --graph <graph.json> \
        --require-clean   # 断言跨域 SCC=0（预期图门）
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ALLOWED_SINGLE_DOMAIN = ("mutation/", "gherkin/", "gutexec/")


def tarjan_scc(nodes: list, edges: dict) -> list:
    """Tarjan 强连通分量（迭代式，防深递归）；返回分量列表（大小>1
    或含自环的分量）。与 tests/unit/lint_rules_see1771 的 DFS 环判据
    同语义：边集 = 有向邻接。"""
    index_counter = [0]
    stack, on_stack = [], set()
    index, lowlink = {}, {}
    result = []

    for root in sorted(nodes):
        if root in index:
            continue
        work = [(root, iter(sorted(edges.get(root, ()))))]
        index[root] = lowlink[root] = index_counter[0]
        index_counter[0] += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = lowlink[w] = index_counter[0]
                    index_counter[0] += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(edges.get(w, ())))))
                    advanced = True
                    break
                if w in on_stack:
                    lowlink[v] = min(lowlink[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[v])
            if lowlink[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1 or v in edges.get(v, ()):
                    result.append(sorted(comp))
    return result


def replay(graph_path: str, require_clean: bool = False) -> int:
    graph = json.loads(Path(graph_path).read_text(encoding="utf-8"))
    raw_nodes = graph["nodes"]
    nodes = ([n["path"] for n in raw_nodes]
             if raw_nodes and isinstance(raw_nodes[0], dict)
             else list(raw_nodes))
    edges: dict = {}
    for e in graph["edges"]:
        edges.setdefault(e["source"], set()).add(e["target"])
    comps = tarjan_scc(nodes, edges)
    cross, single = [], []
    for comp in comps:
        domains = sorted({n.split("/")[2] if len(n.split("/")) > 3
                          else n.split("/")[-1] for n in comp})
        (cross if len(domains) > 1 else single).append(
            {"size": len(comp), "domains": domains, "nodes": comp})
    report = {
        "graph": graph_path,
        "schema": graph.get("schema"),
        "node_count": len(nodes),
        "edge_count": len(graph["edges"]),
        "import_statement_count": graph.get("import_statement_count"),
        "cross_domain_sccs": sorted(cross, key=lambda c: -c["size"]),
        "single_domain_sccs": sorted(single, key=lambda c: -c["size"]),
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if require_clean:
        bad = [c for c in report["cross_domain_sccs"]
               if not all(d in ALLOWED_SINGLE_DOMAIN for d in c["domains"])]
        if report["cross_domain_sccs"]:
            print("FAIL: 跨域 SCC 非空", file=sys.stderr)
            return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graph", required=True, help="图 JSON 路径")
    ap.add_argument("--require-clean", action="store_true",
                    help="断言跨域 SCC = 0（预期图门）")
    args = ap.parse_args()
    return replay(args.graph, args.require_clean)


if __name__ == "__main__":
    raise SystemExit(main())
