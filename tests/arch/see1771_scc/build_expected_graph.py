"""SEE-1771 §SPEC-005 P0：预期图构造器（P1–P5 全部完成后的目标图）。

输入：
- current_graph.json（P0 修正解析器扫出的当前真树全图）；
- edge_dispositions.json（Archi 路线 85/85 逐边处置的机器可读表）；
- NEW_MODULE_EDGES（plan P1–P3 文本声明的新模块出边，内置常量）。

输出 expected_graph.json：完整预期图输入（节点 = 当前 25 目标节点 +
新模块；边 = 当前图按处置映射后的边集 + 新模块出边）。重放判据：
`replay_scc.py --graph expected_graph.json --require-clean` → 跨域
SCC = 0，只允许 mutation/gherkin/gutexec 单域历史分量。

处置动作语义（edge_dispositions.json 的 action 字段）：
- keep            边原样保留（同域内部 / 公开单向 / 公开叶边）；
- retarget:T      旧边替换为 source→T（T = 新家模块路径）；
- drop            旧边删除（部分条目伴随新增边，见 NEW_MODULE_EDGES
                   或 ADDED_EDGES）；
- keep+add:T      旧边保留，另加 source→T（同域正向边保留 + 改道面）。

用法：
    python3 tests/arch/see1771_scc/build_expected_graph.py \
        --dispositions tests/arch/see1771_scc/edge_dispositions.json \
        --out tests/arch/see1771_scc/expected_graph.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

P = "src/godot_qa_toolkit/"

# 新模块（plan P1–P3 引入）→ 出边声明（plan 文本点名的依赖；只列
# 有明确文字依据的边，不臆测）。
NEW_MODULES = {
    f"{P}attrmap/map_status.py": [
        f"{P}attrmap/map_fresh.py", f"{P}map_decision.py",
        f"{P}attrmap/map_view.py", f"{P}attrmap/map_source.py",
        f"{P}measurement/toolchain.py", f"{P}measurement/recipe.py",
        f"{P}map_plan.py", f"{P}map_facts.py",
    ],
    f"{P}attrmap/map_fresh.py": [
        f"{P}attrmap/map_errors.py", f"{P}attrmap/map_source.py",
        f"{P}map_facts.py",
    ],
    f"{P}attrmap/map_view.py": [f"{P}test_identity.py"],
    f"{P}attrmap/map_read.py": [
        f"{P}attrmap/map_status.py", f"{P}attrmap/map_view.py",
    ],
    f"{P}map_decision.py": [
        f"{P}map_plan.py", f"{P}map_facts.py",
        f"{P}measurement/classify.py", f"{P}gdself.py",
        f"{P}gherkin/addon.py",
    ],
    f"{P}measurement/toolchain.py": [f"{P}measurement/recipe.py"],
    f"{P}measurement/errors.py": [],
    f"{P}measurement/intolerance.py": [],
    f"{P}measurement/baseline.py": [
        f"{P}measurement/shadowio.py", f"{P}coverage/runner.py",
    ],
    f"{P}coverage/model.py": [],
    f"{P}coverage/probe.py": [],
}

# 处置动作 → (删旧边?, 加边列表)。动作关键词取自处置表加粗段。
ACTION_RULES = [
    ("改道 · map_status", "retarget", [f"{P}attrmap/map_status.py"]),
    ("改道 · map_decision", "retarget", [f"{P}map_decision.py"]),
    ("改道 · toolchain", "retarget", [f"{P}measurement/toolchain.py"]),
    ("改道 · coverage/probe", "retarget", [f"{P}coverage/probe.py"]),
    ("改道 · map_read", "retarget", [f"{P}attrmap/map_read.py"]),
    ("改道 · map_fresh", "retarget", [f"{P}attrmap/map_fresh.py"]),
    ("改道 · errors/intolerance", "drop",
     [f"{P}measurement/errors.py", f"{P}measurement/intolerance.py"]),
    ("改道 · shadowio", "drop", []),
    ("改道 · coverage/sink", "drop", []),
    ("改道 · coverage primitives", "drop", []),
    ("删除旧边", "drop", []),
    ("拆分 · CLI prepare + view", "drop", [f"{P}attrmap/map_read.py"]),
    ("拆分 · read/prepare", "keep+add",
     [f"{P}attrmap/map_fresh.py", f"{P}attrmap/map_view.py"]),
    ("拆分 · measurement helpers/baseline", "retarget",
     [f"{P}measurement/baseline.py"]),
    ("拆分 · toolchain + 保留同域", "keep+add",
     [f"{P}measurement/toolchain.py"]),
    ("拆分 · evidence + 保留公开执行", "keep", []),
]


def classify(action: str):
    for key, kind, targets in ACTION_RULES:
        if action.startswith(key):
            return kind, targets
    if action.startswith("保留"):
        return "keep", []
    raise ValueError(f"未知处置动作: {action!r}")


def _synthetic_edge(src: str, dst: str, via: str) -> dict:
    return {"source": src, "target": dst,
            "source_domain": _domain(src), "target_domain": _domain(dst),
            "evidence": [], "via": via}


def _apply_one(edges: dict, d: dict) -> dict:
    """单条处置 → 边集变更（P0 拆分）。"""
    key = (d["source"], d["target"])
    if key not in edges:
        raise SystemExit(f"处置边不在当前图中: #{d['id']} {key}")
    kind, targets = classify(d["action"])
    if kind in ("drop", "retarget"):
        del edges[key]
    for target in targets:
        edges[(d["source"], target)] = _synthetic_edge(
            d["source"], target, f"disposition#{d['id']}")
    return {"id": d["id"], "action": d["action"], "kind": kind,
            "targets": targets}


def build(current_path: str, dispositions_path: str, out_path: str) -> dict:
    from replay_scc import tarjan_scc
    current = json.loads(Path(current_path).read_text(encoding="utf-8"))
    disp = json.loads(Path(dispositions_path).read_text(encoding="utf-8"))
    all_nodes = [n["path"] for n in current["nodes"]]
    adj = {}
    for e in current["edges"]:
        adj.setdefault(e["source"], set()).add(e["target"])
    comps = tarjan_scc(all_nodes, adj)
    cross = [c for c in comps
             if len({_domain(n) for n in c}) > 1]
    assert len(cross) == 1 and len(cross[0]) == 25, \
        f"当前图跨域 SCC 预期恰一个 25 节点分量，实测 {[len(c) for c in cross]}"
    target_nodes = cross[0]
    edges = {}
    for e in current["edges"]:
        edges[(e["source"], e["target"])] = e
    applied = []
    for d in disp["dispositions"]:
        applied.append(_apply_one(edges, d))
    for src, outs in NEW_MODULES.items():
        for dst in outs:
            edges[(src, dst)] = _synthetic_edge(src, dst,
                                                "new-module-declaration")
    nodes = sorted(set(all_nodes) | set(NEW_MODULES))
    out = {
        "schema": "see1771-scc-graph/1",
        "role": "expected-graph",
        "note": ("§SPEC-005 P1–P5 全部完成后的预期图输入（当前图 + "
                 "85/85 逐边处置 + plan 声明的新模块出边）。重放判据："
                 "跨域 SCC = 0，单域历史分量仅 mutation/gherkin/gutexec。"),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": [{"path": n, "domain": _domain(n)} for n in nodes],
        "edges": [edges[k] for k in sorted(edges)],
        "applied_dispositions": applied,
    }
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    print(f"expected graph: nodes={out['node_count']} "
          f"edges={out['edge_count']} -> {out_path}")
    return out


def _domain(rel: str) -> str:
    parts = rel.split("/")
    return f"{parts[2]}/" if len(parts) > 3 else parts[-1]


def parse_plan(plan_md_path: str) -> dict:
    """Archi 路线文档逐边处置表（## 4 节）→ 机器可读 dispositions。"""
    text = Path(plan_md_path).read_text(encoding="utf-8")
    section = text.split("## 4. 逐边处置清单", 1)[1]
    section = section.split("## 5.", 1)[0]
    rows = re.findall(
        r"^(\d+)\. `([^`]+)` → `([^`]+)`\s*\n\s*符号：[^\n]*\n\s*\*\*([^*]+)\*\*（([^）]*)）",
        section, re.M)
    dispositions = []
    for num, src, dst, action, phase in rows:
        short = action.split("（")[0].strip()
        kind = short.split("·")[0].strip()
        detail = short.split("·", 1)[1].strip() if "·" in short else ""
        if kind == "保留":
            act = short
        else:
            act = f"{kind} · {detail}"
        dispositions.append({
            "id": int(num), "source": f"{P}{src}",
            "target": f"{P}{dst}", "action": act, "phase": phase.strip(),
        })
    return {"schema": "see1771-edge-dispositions/1",
            "source": "see1771-scc-plan.md §4（85/85）",
            "count": len(dispositions),
            "dispositions": dispositions}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--current",
                    default=str(HERE / "current_graph.json"))
    ap.add_argument("--dispositions",
                    default=str(HERE / "edge_dispositions.json"))
    ap.add_argument("--plan-md", default=None,
                    help="重新解析 plan md 生成 dispositions（可选）")
    ap.add_argument("--out", default=str(HERE / "expected_graph.json"))
    args = ap.parse_args()
    if args.plan_md:
        parsed = parse_plan(args.plan_md)
        Path(args.dispositions).write_text(
            json.dumps(parsed, ensure_ascii=False, indent=1),
            encoding="utf-8")
        print(f"dispositions parsed: {parsed['count']} edges")
    build(args.current, args.dispositions, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
