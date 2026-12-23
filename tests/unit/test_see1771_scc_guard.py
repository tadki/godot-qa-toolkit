"""SEE-1771 §SPEC-005 P0：文件级解析与跨域 SCC 的对抗用例。

覆盖 Atlas 点名的六类形态：包级 `from ..mutation import truth_select`
（含 as 别名/绝对/子模块缺失回退 `__init__`）、两/三节点环、函数内
延迟环、合成 25 节点环、单域历史环、单向公开边。

真树的零跨域 SCC 断言自 P5（§SPEC-005 D4 全 AST 跨域 SCC 零容忍）
起正式合入 `tests/unit/test_atomization_lint_see1771.py`（对真实源码
AST 实算，基于源码而非 JSON 快照）；本文件保留全部合成 AST/合成图
解析与 SCC 对抗用例，并已在 P5 更新口径消除「另启用」未来时残留。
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


# ────────── 现扫真树约束（§SPEC-008：图快照 JSON 退役，守卫直查
# graph_scan.build_graph() 现扫真树/真实源码，不再读任何图纸文件）──────────

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _scan_graph():
    return build_graph()


def test_current_tree_contains_decision_module_with_facts_identity():
    """现扫真树必含 map_decision 节点与 map_decision→map_facts 直连边
    ——决策常量与 feature 身份解析归中立决策面，feature 身份直接消费
    map_facts 单源（gherkin_feature_of）。"""
    g = _scan_graph()
    nodes = {n["path"] for n in g["nodes"]}
    assert f"{P}map_decision.py" in nodes, "决策面节点缺失"
    edges = {(e["source"], e["target"]) for e in g["edges"]}
    assert (f"{P}map_decision.py", f"{P}map_facts.py") in edges, \
        "feature 身份必须直连 map_facts 单源"


def test_current_tree_decision_module_never_touches_executors():
    """负例钉：决策闭包（map_decision）不得引用 measurement 执行模块
    （increment/attribution/orchestrator）或 attrmap——真树出边回接即红。"""
    g = _scan_graph()
    banned_prefixes = (
        f"{P}measurement/increment.py", f"{P}measurement/attribution.py",
        f"{P}measurement/orchestrator.py", f"{P}attrmap/",
    )
    bad = [(e["source"], e["target"]) for e in g["edges"]
           if e["source"] == f"{P}map_decision.py"
           and e["target"].startswith(banned_prefixes)]
    assert not bad, f"决策面回接执行模块：{bad}"


def test_current_tree_replays_clean_via_shared_tarjan():
    """现扫真树用同一 Tarjan 重放：所有分量域标签数量 == 1
    （真树跨域 SCC = 0，P0 硬门禁的可执行形态）。"""
    from tests.arch.see1771_scc.replay_scc import tarjan_scc
    g = _scan_graph()
    nodes = sorted(n["path"] for n in g["nodes"])
    adj = {}
    for e in g["edges"]:
        adj.setdefault(e["source"], set()).add(e["target"])
    for c in tarjan_scc(nodes, adj):
        assert len({domain_of(n) for n in c}) == 1, \
            f"真树出现跨域分量: {c}"


# ─────────────── §SPEC-005 目标1：纯名形态解析与环负例 ───────────────

def test_top_level_from_dot_import_plain_name_resolves():
    """顶层文件 `from . import gdscan` → gdscan.py（不再错落顶层
    __init__ 或漏边）。"""
    files = [
        (f"{P}__init__.py", _p("")),
        (f"{P}gdscan.py", _p("X = 1\n")),
        (f"{P}gdself.py", _p("from . import gdscan\n")),
    ]
    assert (f"{P}gdself.py", f"{P}gdscan.py") in _edges(files)


def test_subpackage_from_dotdot_import_plain_name_resolves():
    """一级子包 `from .. import gdscan` → gdscan.py。"""
    files = [
        (f"{P}__init__.py", _p("")),
        (f"{P}gdscan.py", _p("X = 1\n")),
        (f"{P}mutation/channel_router.py", _p("from .. import gdscan\n")),
    ]
    assert (f"{P}mutation/channel_router.py", f"{P}gdscan.py") in _edges(files)


def test_package_init_from_dot_import_names_resolves():
    """包 `__init__` 的 `from . import grammar_override` 出边（修正前
    干脆不出边）。"""
    files = [
        (f"{P}grammar_override.py", _p("X = 1\n")),
        (f"{P}__init__.py", _p("from . import grammar_override\n")),
    ]
    assert (f"{P}__init__.py", f"{P}grammar_override.py") in _edges(files)


def test_plain_name_not_submodule_falls_back_to_package_init():
    """非子模块名 → 落包 `__init__`；同语句逐名独立：子模块名与普通名
    各自出边（不再全队只出一条）。"""
    files = [
        (f"{P}__init__.py", _p("")),
        (f"{P}gdscan.py", _p("X = 1\n")),
        (f"{P}mutation/__init__.py", _p("HELPER = 1\n")),
        (f"{P}mutation/consumer.py",
         _p("from . import truth_select, HELPER_ALIAS\n")),
        (f"{P}mutation/truth_select.py", _p("Y = 1\n")),
    ]
    got = _edges(files)
    assert (f"{P}mutation/consumer.py", f"{P}mutation/truth_select.py") in got
    assert (f"{P}mutation/consumer.py", f"{P}mutation/__init__.py") in got


def test_self_import_and_over_top_level_have_no_edge():
    """解析到自身不出边；越顶相对层级（level 超深）不出边。"""
    files = [
        (f"{P}gdscan.py", _p("from . import gdscan\n")),
        (f"{P}mutation/x.py", _p("from ... import gdscan\n")),
        (f"{P}__init__.py", _p("")),
    ]
    assert _edges(files) == set()


def test_plain_name_ring_is_red_in_file_level_d4():
    """D4 文件级负例：纯名 `from . import` 形态构成的两节点环必须判红
    （旧解析对此形态不出边 → 漏判）。"""
    files = [
        (f"{P}__init__.py", _p("")),
        (f"{P}measurement/aa.py", _p("from .. import bb\n")),
        (f"{P}bb.py", _p("X = 1\n")),
        (f"{P}measurement/bb.py", _p("from .. import aa\n")),
        (f"{P}aa.py", _p("Y = 1\n")),
    ]
    g = build_graph(files=files)
    pairs = {(e["source"], e["target"]) for e in g["edges"]}
    assert (f"{P}measurement/aa.py", f"{P}bb.py") in pairs
    assert (f"{P}measurement/bb.py", f"{P}aa.py") in pairs


def test_plain_name_cross_domain_ring_is_red():
    """D4 文件级负例（跨域）：`from . import x` 纯名形态构成的
    measurement→地图域 环判红（旧解析漏此形态的环）。"""
    from tests.unit.lint_rules_see1771 import file_level_cycle_offenders
    files = [
        (f"{P}__init__.py", _p("")),
        (f"{P}map_facts.py", _p("from .measurement import aa\n")),
        (f"{P}measurement/__init__.py", _p("")),
        (f"{P}measurement/aa.py", _p("from .. import map_facts\n")),
    ]
    hits = file_level_cycle_offenders(files)
    assert hits, "纯名/包级跨域环未判红——D4 对该形态漏判"
    assert any("aa.py" in h and "map_facts.py" in h for h in hits)


# ────────── QA M-1（SEE-1782 r2.8）防回归钉：扫描器节点账直钉真实源码
# （§SPEC-008 起守卫不再经图纸 JSON，直接核对现扫结果本身）──────────────

def test_current_tree_nodes_match_real_tree_and_edges():
    """扫描器节点账直钉真实源码：`build_graph()` 节点路径集与
    `src/godot_qa_toolkit` 下实际 `.py` 相对仓路径集合**完全相等**
    （既抓扫描器造出的幻影节点也抓漏登的真树文件）、无重复节点，
    且所有边的 `source`/`target` 均落在真实节点集合内（零悬空端点）。"""
    real = {str(p.relative_to(_REPO_ROOT))
            for p in (_REPO_ROOT / "src" / "godot_qa_toolkit").rglob("*.py")}
    g = _scan_graph()
    scan_nodes = [n["path"] for n in g["nodes"]]
    scan_set = set(scan_nodes)
    assert scan_set == real, (
        f"扫描器节点账与真实树不一致: "
        f"幻影={sorted(scan_set - real)}, "
        f"漏登={sorted(real - scan_set)}")
    assert len(scan_nodes) == len(scan_set), "扫描器存在重复节点"
    dangling = [endpoint for e in g["edges"]
                for endpoint in (e["source"], e["target"])
                if endpoint not in scan_set]
    assert not dangling, f"存在悬空边端点: {sorted(set(dangling))}"
