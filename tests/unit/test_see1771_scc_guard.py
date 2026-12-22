"""SEE-1771 §SPEC-005 P0：文件级解析与跨域 SCC 的对抗用例。

覆盖 Atlas 点名的六类形态：包级 `from ..mutation import truth_select`
（含 as 别名/绝对/子模块缺失回退 `__init__`）、两/三节点环、函数内
延迟环、合成 25 节点环、单域历史环、单向公开边。

真树的零跨域 SCC 断言**不在本文件**——历史分量（D-002）未拆解前不
提前合入零容忍；P5 按路线另启用。本文件只用合成 AST 与合成图。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).parent.parent))

from tests.arch.see1771_scc.graph_scan import build_graph, domain_of  # noqa: E402
from tests.arch.see1771_scc.replay_scc import tarjan_scc  # noqa: E402

P = "src/godot_qa_toolkit/"


def _p(code: str):
    return ast.parse(code)


def _edges(files):
    g = build_graph(files=files)
    return {(e["source"], e["target"]) for e in g["edges"]}


def _comps(files):
    g = build_graph(files=files)
    nodes = [n["path"] for n in g["nodes"]]
    adj = {}
    for e in g["edges"]:
        adj.setdefault(e["source"], set()).add(e["target"])
    out = []
    for c in tarjan_scc(nodes, adj):
        domains = {domain_of(n) for n in c}
        out.append((len(c), domains))
    return out


# ─────────────── 解析：包级 from-import 子模块优先 ───────────────

def test_package_level_from_import_resolves_to_submodule():
    """`from ..mutation import truth_select` → 边落 truth_select.py，
    不再错落 mutation/__init__.py（23 vs 25 差异根因）。"""
    files = [
        (f"{P}mutation/__init__.py", _p("")),
        (f"{P}mutation/truth_select.py", _p("X = 1\n")),
        (f"{P}measurement/consumer.py",
         _p("def f():\n    from ..mutation import truth_select\n")),
    ]
    assert (f"{P}measurement/consumer.py",
            f"{P}mutation/truth_select.py") in _edges(files)
    assert (f"{P}measurement/consumer.py",
            f"{P}mutation/__init__.py") not in _edges(files)


def test_package_level_alias_and_absolute_forms():
    """as 别名与绝对前缀形态同样落真实子模块。"""
    files = [
        (f"{P}mutation/__init__.py", _p("")),
        (f"{P}mutation/truth_select.py", _p("X = 1\n")),
        (f"{P}coverage/mapping.py",
         _p("from ..mutation import truth_select as truth\n")),
        (f"{P}coverage/runner.py",
         _p("def f():\n"
            "    from godot_qa_toolkit.mutation import truth_select as _t\n")),
    ]
    got = _edges(files)
    assert (f"{P}coverage/mapping.py", f"{P}mutation/truth_select.py") in got
    assert (f"{P}coverage/runner.py", f"{P}mutation/truth_select.py") in got


def test_package_level_falls_back_to_init_only_without_submodule():
    """绑定名不是任何子模块 → 才落包 `__init__`（既有缓存缝语义）。"""
    files = [
        (f"{P}mutation/__init__.py", _p("THING = 1\n")),
        (f"{P}mutation/truth_select.py", _p("X = 1\n")),
        (f"{P}measurement/consumer.py",
         _p("def f():\n    from ..mutation import THING\n")),
    ]
    got = _edges(files)
    assert (f"{P}measurement/consumer.py",
            f"{P}mutation/__init__.py") in got
    assert (f"{P}measurement/consumer.py",
            f"{P}mutation/truth_select.py") not in got


def test_leaf_module_from_import_lands_on_file():
    """叶子模块（非包）的 from-import 边落该文件（不误判为包）。"""
    files = [
        (f"{P}toolchain_face.py", _p("def h():\n    return 1\n")),
        (f"{P}attrmap/map_source.py",
         _p("def f():\n    from ..toolchain_face import h\n")),
    ]
    assert (f"{P}attrmap/map_source.py", f"{P}toolchain_face.py") \
        in _edges(files)


# ─────────────── SCC 对抗：环形态矩阵 ───────────────

def _two_node_cross_ring(lazy: bool = False):
    a = ("def f():\n    from ..attrmap.y import z\n" if lazy
         else "from ..attrmap.y import z\n")
    b = ("def g():\n    from ..measurement.x import w\n" if lazy
         else "from ..measurement.x import w\n")
    return [
        (f"{P}measurement/x.py", _p(a)),
        (f"{P}attrmap/y.py", _p(b)),
    ]


def test_two_node_cross_domain_ring_detected():
    comps = _comps(_two_node_cross_ring(lazy=False))
    assert (2, {"measurement/", "attrmap/"}) in comps


def test_two_node_lazy_ring_detected():
    """函数内延迟 import 环同判（全 AST 判据）。"""
    comps = _comps(_two_node_cross_ring(lazy=True))
    assert (2, {"measurement/", "attrmap/"}) in comps


def test_three_node_cross_domain_ring_detected():
    files = [
        (f"{P}measurement/x.py", _p("from ..attrmap.y import z\n")),
        (f"{P}attrmap/y.py", _p("from ..coverage.z import w\n")),
        (f"{P}coverage/z.py", _p("from ..measurement.x import q\n")),
    ]
    assert (3, {"measurement/", "attrmap/", "coverage/"}) in _comps(files)


def test_synthetic_25_node_ring_detected():
    """合成 25 节点首尾相接环 → 恰一个 size-25 跨域分量。"""
    files = []
    n = 25
    for i in range(n):
        dom = "measurement" if i % 2 == 0 else "attrmap"
        nxt = (i + 1) % n
        nxt_dom = "measurement" if nxt % 2 == 0 else "attrmap"
        stmt = (f"from ..{nxt_dom}.m{nxt} import v\n" if nxt_dom != dom
                else f"from .m{nxt} import v\n")
        files.append((f"{P}{dom}/m{i}.py", _p(stmt)))
    comps = _comps(files)
    assert (25, {"measurement/", "attrmap/"}) in comps


def test_single_domain_ring_is_not_cross_domain():
    """单域历史环（mutation 内两文件互指）→ 分量在案但不跨域。"""
    files = [
        (f"{P}mutation/p.py", _p("from .q import b\n")),
        (f"{P}mutation/q.py", _p("from .p import a\n")),
    ]
    assert (2, {"mutation/"}) in _comps(files)


def test_one_way_public_edge_has_no_ring():
    """单向公开核心边（attrmap → measurement）不产生分量。"""
    files = [
        (f"{P}attrmap/map_generate.py",
         _p("from ..measurement.orchestrator import run_measurement\n")),
        (f"{P}measurement/orchestrator.py", _p("def run_measurement():\n"
                                               "    return 1\n")),
    ]
    assert _comps(files) == []


# ─────────────── P0 预期图约束（Atlas 复核 MEDIUM 项）──────────────

def _expected_graph():
    here = Path(__file__).parent.parent / "arch" / "see1771_scc"
    import json
    return json.loads(
        (here / "expected_graph.json").read_text(encoding="utf-8"))


def _expected_nodes(g):
    nodes = g["nodes"]
    return {n["path"] if isinstance(n, dict) else n for n in nodes}


def test_expected_graph_contains_decision_module_with_facts_identity():
    """预期图必含 map_decision 节点与 map_decision→map_facts 边——
    决策常量与 feature 身份解析归中立决策面，feature 身份直接消费
    map_facts 单源（gherkin_feature_of）。"""
    g = _expected_graph()
    nodes = _expected_nodes(g)
    assert f"{P}map_decision.py" in nodes, "决策面节点缺失"
    edges = {(e["source"], e["target"]) for e in g["edges"]}
    assert (f"{P}map_decision.py", f"{P}map_facts.py") in edges, \
        "feature 身份必须直连 map_facts 单源"


def test_expected_graph_decision_module_never_touches_executors():
    """负例钉：决策闭包（map_decision）不得引用 measurement 执行模块
    （increment/attribution/orchestrator）或 attrmap——回接即预期图
    失效，P2 实施时本断言随预期图重生成保持。"""
    g = _expected_graph()
    banned_prefixes = (
        f"{P}measurement/increment.py", f"{P}measurement/attribution.py",
        f"{P}measurement/orchestrator.py", f"{P}attrmap/",
    )
    bad = [(e["source"], e["target"]) for e in g["edges"]
           if e["source"] == f"{P}map_decision.py"
           and e["target"].startswith(banned_prefixes)]
    assert not bad, f"决策面回接执行模块：{bad}"


def test_expected_graph_replays_clean_via_shared_tarjan():
    """预期图用同一 Tarjan 重放：跨域 SCC = 0（P0 硬门禁的可执行形态，
    P5 全树零容忍仍须 Revy 另实测）。"""
    import json
    from tests.arch.see1771_scc.replay_scc import tarjan_scc
    g = _expected_graph()
    nodes = sorted(_expected_nodes(g))
    adj = {}
    for e in g["edges"]:
        adj.setdefault(e["source"], set()).add(e["target"])
    for c in tarjan_scc(nodes, adj):
        assert len({domain_of(n) for n in c}) == 1, \
            f"预期图出现跨域分量: {c}"
