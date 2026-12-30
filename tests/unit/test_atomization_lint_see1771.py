"""SEE-1771 §SPEC-003 lint 用例：D1–D5 五条跨域边界门的真实树正门与
规则负对照。

D1 gutexec 只 import 标准库/包内/digest（依赖红线②，原「未守卫」）；
D2 中立叶零包内依赖（红线③，原「未守卫」）；D3 跨域 import 白名单
（收口后边集为基线，新增未登记即红、变多即红、消失成陈旧条目即红）；
D4 文件级全 AST 跨域 SCC 零容忍（P5 升级口径：模块级 + 函数内延迟
import 同查，任一跨域环判红、D3 白名单不豁免、单域历史环只单列）；
D5 mutation 包内 run_measurement 只许 map_generate.py 绑定（建图正门
单点，§SPEC-001）。

负对照全部用合成 AST（不落盘、不碰真实树）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info

import ast

from tests.unit.lint_rules_see1771 import (
    _CROSS_DOMAIN_BASELINE,
    _file_edges,
    cross_domain_offenders,
    cross_domain_scc_components,
    cross_domain_stale_entries,
    file_level_cycle_offenders,
    gutexec_boundary_offenders,
    map_trigger_offenders,
    module_level_cycle_offenders,
    neutral_leaf_offenders,
    private_name_cross_domain_offenders,
    single_domain_scc_report,
    src_files,
)


def _parse(rel: str, code: str):
    return rel, ast.parse(code)


# ───────────────────────── 正门（真实交付树） ─────────────────────────

def test_d1_real_tree_gutexec_boundary():
    files = src_files()
    assert any(rel == "src/godot_qa_toolkit/gutexec/_prewarm.py"
               for rel, _t in files)
    problems = gutexec_boundary_offenders(files)
    assert not problems, "D1 违规：\n" + "\n".join(problems)


def test_d2_real_tree_neutral_leaves():
    files = src_files()
    for leaf in ("src/godot_qa_toolkit/digest.py",
                 "src/godot_qa_toolkit/run_switches.py"):
        assert any(rel == leaf for rel, _t in files), leaf
    problems = neutral_leaf_offenders(files)
    assert not problems, "D2 违规：\n" + "\n".join(problems)


def test_d3_real_tree_whitelist_matches_exactly():
    files = src_files()
    new = cross_domain_offenders(files)
    stale = cross_domain_stale_entries(files)
    assert not new, "D3 新增跨域边：\n" + "\n".join(new)
    assert not stale, "D3 陈旧条目：\n" + "\n".join(stale)


def test_d4_real_tree_module_level_acyclic():
    files = src_files()
    assert any(rel == "src/godot_qa_toolkit/gutexec/__init__.py"
               for rel, _t in files)
    cycles = module_level_cycle_offenders(files)
    assert not cycles, "D4 模块级导入环：\n" + "\n".join(cycles)


def test_d5_real_tree_map_trigger_single_point():
    files = src_files()
    assert any(rel == ("src/godot_qa_toolkit/attrmap/map_generate.py")
               for rel, _t in files)
    problems = map_trigger_offenders(files)
    assert not problems, "D5 违规：\n" + "\n".join(problems)


# ─────────────────────── D1 负对照 ───────────────────────

def test_d1_negative_business_import_in_gutexec_lazy_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/gutexec/engine.py",
        "def f():\n    from ..mutation.orchestrator import run_measurement\n"
        "    return run_measurement\n")
    hits = gutexec_boundary_offenders([(rel, tree)])
    assert len(hits) == 1 and rel in hits[0] and "mutation" in hits[0]


def test_d1_negative_absolute_business_import_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/gutexec/types.py",
        "from godot_qa_toolkit.measurement import recipe\n")
    hits = gutexec_boundary_offenders([(rel, tree)])
    assert len(hits) == 1 and "godot_qa_toolkit.measurement" in hits[0]


def test_d1_positive_digest_and_pkg_internal_are_clean():
    ok = _parse(
        "src/godot_qa_toolkit/gutexec/_prewarm.py",
        "from ..digest import sha256_file\nfrom . import engine\n")
    ok2 = _parse(
        "src/godot_qa_toolkit/gutexec/resident.py",
        "def f():\n    from . import diagnostics as _diag\n"
        "    from .. import digest\n")
    assert gutexec_boundary_offenders([ok, ok2]) == []


# ─────────────────────── D2 负对照 ───────────────────────

def test_d2_negative_leaf_lazy_inpackage_import_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/run_switches.py",
        "def f():\n    from . import timing\n")
    hits = neutral_leaf_offenders([(rel, tree)])
    assert len(hits) == 1 and rel in hits[0]


def test_d2_negative_leaf_absolute_import_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/digest.py",
        "from godot_qa_toolkit import coverlink\n")
    assert len(neutral_leaf_offenders([(rel, tree)])) == 1


def test_d2_positive_nonleaf_file_is_clean():
    rel, tree = _parse(
        "src/godot_qa_toolkit/attrmap/map_source.py",
        "from ..timing import now\n")
    assert neutral_leaf_offenders([(rel, tree)]) == []


# ─────────────────────── D3 负对照 ───────────────────────

def test_d3_negative_new_unregistered_edge_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/gherkin/run.py",
        "def f():\n    from ..attrmap.map_source import load_map\n")
    hits = cross_domain_offenders([(rel, tree)])
    assert len(hits) == 1
    assert "gherkin/run.py -> attrmap.map_source" in hits[0]
    assert "未登记" in hits[0]


def test_d3_negative_statement_count_growth_is_red():
    rel = "src/godot_qa_toolkit/mutation/truth_select.py"
    fqn = "attrmap.map_source"
    base = _CROSS_DOMAIN_BASELINE[f"{rel}|{fqn}"]
    code = ("def f():\n"
            + "    from ..attrmap.map_source import load_map\n"
            * (base + 1))
    hits = cross_domain_offenders([(rel, ast.parse(code))])
    assert len(hits) == 1 and f"{base}->{base + 1}" in hits[0]


def test_d3_negative_module_level_edge_counts_same_as_lazy():
    rel, tree = _parse(
        "src/godot_qa_toolkit/gherkin/suite.py",
        "from ..risk.formula import crap_line_score\n")
    hits = cross_domain_offenders([(rel, tree)])
    assert len(hits) == 1 and "risk.formula" in hits[0]


def test_d3_hygiene_missing_edge_is_stale():
    rel = "src/godot_qa_toolkit/mutation/truth_select.py"
    fqn = "attrmap.map_source"
    hits = cross_domain_stale_entries([(rel, ast.parse("x = 1\n"))])
    assert any(f"{rel} -> {fqn}" in h for h in hits)


def test_d3_hygiene_count_shrink_is_stale():
    rel = "src/godot_qa_toolkit/mutation/truth_select.py"
    fqn = "attrmap.map_source"
    base = _CROSS_DOMAIN_BASELINE[f"{rel}|{fqn}"]
    stmt = "    from ..measurement.attribution import ATTRIBUTION_SCHEMA\n"
    code = ("def f():\n" + stmt * (base - 1)) if base > 1 else "x = 1\n"
    hits = cross_domain_stale_entries([(rel, ast.parse(code))])
    assert any(f"{rel} -> {fqn}" in h for h in hits)


def test_d3_baseline_is_nonempty_and_scope_is_domains():
    assert len(_CROSS_DOMAIN_BASELINE) >= 75  # pin: implementation-behavior: _CROSS_DOMAIN_BASELINE 白名单条目下限不少于 75 条防清空
    for key in _CROSS_DOMAIN_BASELINE:
        rel, fqn = key.split("|", 1)
        assert rel.startswith("src/godot_qa_toolkit/")
        assert fqn.split(".")[0] in ("mutation", "measurement", "gherkin",
                                     "coverage", "risk", "registry",
                                     "complexity", "arch", "attrmap")


# ─────────────────────── D4 负对照 ───────────────────────

def test_d4_negative_mutual_module_level_import_is_red():
    a = _parse(
        "src/godot_qa_toolkit/gutexec/aa_engine.py",
        "from . import bb_types\n")
    b = _parse(
        "src/godot_qa_toolkit/gutexec/bb_types.py",
        "from . import aa_engine\n")
    cycles = module_level_cycle_offenders([a, b])
    assert len(cycles) == 1
    assert "aa_engine" in cycles[0] and "bb_types" in cycles[0]


def test_d4_positive_lazy_only_back_reference_is_clean():
    a = _parse(
        "src/godot_qa_toolkit/gutexec/cc_engine.py",
        "from . import dd_types\n")
    b = _parse(
        "src/godot_qa_toolkit/gutexec/dd_types.py",
        "def f():\n    from . import cc_engine\n")
    assert module_level_cycle_offenders([a, b]) == []


def test_d4_positive_module_import_of_sibling_submodule_resolves_file():
    """``from . import engine`` 解析为 engine.py 文件边，不再把包 __init__
    误当环点（真实树 gutexec __init__→cold→engine 链不得报环）。"""
    init = _parse(
        "src/godot_qa_toolkit/gutexec/__init__.py",
        "from . import cold\n")
    cold = _parse(
        "src/godot_qa_toolkit/gutexec/cold.py",
        "from . import engine\n")
    engine = _parse(
        "src/godot_qa_toolkit/gutexec/engine.py", "x = 1\n")
    assert module_level_cycle_offenders([init, cold, engine]) == []


# ─────────────────────── D5 负对照 ───────────────────────

def test_d5_negative_direct_run_measurement_import_is_red():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/truth_select.py",
        "def f():\n    from ..measurement.orchestrator import"
        " run_measurement\n")
    hits = map_trigger_offenders([(rel, tree)])
    assert len(hits) == 1
    assert rel in hits[0] and "map_contract" in hits[0]


def test_d5_negative_aliased_and_absolute_forms_are_red():
    r1, t1 = _parse(
        "src/godot_qa_toolkit/mutation/runner.py",
        "def f():\n    from godot_qa_toolkit.measurement.orchestrator"
        " import run_measurement as rm\n")
    r2, t2 = _parse(
        "src/godot_qa_toolkit/mutation/verdict_source.py",
        "def f():\n    from ..measurement.orchestrator import"
        " (run_measurement,)\n")
    hits = map_trigger_offenders([(r1, t1), (r2, t2)])
    assert len(hits) == 2


def test_d5_positive_other_orchestrator_names_are_clean():
    rel, tree = _parse(
        "src/godot_qa_toolkit/mutation/runner.py",
        "def f():\n    from ..measurement.orchestrator import"
        " (acquire_lazy_baseline, fail_on_red_baseline)\n")
    assert map_trigger_offenders([(rel, tree)]) == []


def test_d5_positive_holder_module_itself_is_clean():
    rel = "src/godot_qa_toolkit/attrmap/map_generate.py"
    tree = ast.parse(
        "def f():\n    from ..measurement.orchestrator import"
        " run_measurement\n")
    assert map_trigger_offenders([(rel, tree)]) == []


def test_d5_non_mutation_scope_not_flagged():
    rel, tree = _parse(
        "src/godot_qa_toolkit/measurement/increment.py",
        "from ..mutation.truth_select import MutationSelectionError\n")
    assert map_trigger_offenders([(rel, tree)]) == []


# ─────────── MEDIUM-1 返修：D4 文件级全依赖图（含函数内延迟 import） ───────────

def test_d4_real_tree_file_level_acyclic():
    """D4（P5 升级口径）：真树文件级全 AST 依赖图跨域 SCC 零容忍——
    任一跨域环（域标签 ≥2，D3 白名单不豁免）判红；单域历史环只单列。"""
    cycles = file_level_cycle_offenders(src_files())
    assert not cycles, "D4 文件级环：\n" + "\n".join(cycles)


def test_d4_negative_lazy_mutual_import_is_red():
    """负例：函数内延迟互引（文件级环，模块级无环）必须判红——
    复现 HIGH-1 形态（measurement ↔ attrmap 经延迟 import 的文件环）。"""
    a = _parse(
        "src/godot_qa_toolkit/measurement/inc_x.py",
        "def f():\n    from ..attrmap.vs_x import features_disk_sha256\n")
    b = _parse(
        "src/godot_qa_toolkit/attrmap/vs_x.py",
        "def g():\n    from ..measurement.inc_x import run_thing\n")
    cycles = file_level_cycle_offenders([a, b])
    assert len(cycles) == 1
    assert "inc_x" in cycles[0] and "vs_x" in cycles[0]


def test_d4_negative_lazy_family_cycle_is_red():
    """负例：两节点延迟环（run_exit ↔ map_source 形态）。"""
    a = _parse(
        "src/godot_qa_toolkit/attrmap/map_s.py",
        "def f():\n    from ..measurement.run_e import check\n")
    b = _parse(
        "src/godot_qa_toolkit/measurement/run_e.py",
        "def g():\n    from ..attrmap.map_s import load\n")
    cycles = file_level_cycle_offenders([a, b])
    assert len(cycles) == 1


def test_d4_lazy_import_without_cycle_is_clean():
    """单向延迟依赖（attrmap → measurement 测量执行公开接口）不判。"""
    a = _parse(
        "src/godot_qa_toolkit/attrmap/map_gen.py",
        "def f():\n    from ..measurement.orchestrator import run_x\n")
    assert file_level_cycle_offenders([a]) == []


def test_d4_module_level_only_still_covered():
    """模块级静默环仍被 D4 模块级判据覆盖（双判据并存）。"""
    a = _parse(
        "src/godot_qa_toolkit/gutexec/aa_engine.py",
        "from . import bb_types\n")
    b = _parse(
        "src/godot_qa_toolkit/gutexec/bb_types.py",
        "from . import aa_engine\n")
    assert len(module_level_cycle_offenders([a, b])) == 1


# ─────────── MEDIUM-2 返修：D5 扫描域含 attrmap ───────────

def test_d5_negative_attrmap_nonholder_direct_call_is_red():
    """负例：attrmap 非持有模块（map_source）直绑 run_measurement 即红。"""
    rel, tree = _parse(
        "src/godot_qa_toolkit/attrmap/map_source.py",
        "def f():\n    from ..measurement.orchestrator import"
        " run_measurement\n")
    hits = map_trigger_offenders([(rel, tree)])
    assert len(hits) == 1 and rel in hits[0]


def test_d5_positive_attrmap_other_orchestrator_names_clean():
    rel, tree = _parse(
        "src/godot_qa_toolkit/attrmap/map_source.py",
        "def f():\n    from ..measurement.orchestrator import fail_x\n")
    assert map_trigger_offenders([(rel, tree)]) == []


# ─────────── 终审返修 M1：D3-M1 私有名跨域守卫 ───────────

def test_d3m1_real_tree_no_cross_domain_private_imports():
    """真树正例：转正后（orchestrator 两 helper 与 map_source
    tests_face_drift 均为具名公共面）跨域私有名 import 为 0。"""
    assert private_name_cross_domain_offenders(src_files()) == []


def test_d3m1_negative_private_name_is_red():
    """负例：跨域（mutation → measurement）绑定私有名即红——D3 白名单
    的 (源,目标) 语句计数不再豁免私有名。"""
    a = _parse(
        "src/godot_qa_toolkit/mutation/r_x.py",
        "def f():\n    from ..measurement.orchestrator import _lazy_impl\n")
    hits = private_name_cross_domain_offenders([a])
    assert len(hits) == 1 and "_lazy_impl" in hits[0]


def test_d3m1_public_name_and_same_domain_are_clean():
    """对照：同名去下划线（具名公共面）不判；同域私有消费不判。"""
    pub = _parse(
        "src/godot_qa_toolkit/mutation/r_x.py",
        "def f():\n    from ..measurement.orchestrator import lazy_impl\n")
    same = _parse(
        "src/godot_qa_toolkit/measurement/arms_a.py",
        "def g():\n    from .orchestrator import _internal\n")
    assert private_name_cross_domain_offenders([pub, same]) == []


# ─────────── tidy：L5 D5 守卫深度 / L6 模块级 level-2 / L7 家族清单 ───────────

def test_l5_d5_parent_module_form_is_red():
    """L5 负例：`from ..measurement import orchestrator` 父模块形态
    （属性调用 orchestrator.run_measurement）同样判红。"""
    rel, tree = _parse(
        "src/godot_qa_toolkit/attrmap/map_source.py",
        "def f():\n    from ..measurement import orchestrator\n")
    hits = map_trigger_offenders([(rel, tree)])
    assert len(hits) == 1 and "父模块" in hits[0]


def test_l5_d5_plain_import_form_is_red():
    """L5 负例：平导入 `import godot_qa_toolkit.measurement.orchestrator`
    与包形态 `from godot_qa_toolkit import measurement` 均判红。"""
    a = _parse(
        "src/godot_qa_toolkit/mutation/r_plain.py",
        "import godot_qa_toolkit.measurement.orchestrator\n")
    b = _parse(
        "src/godot_qa_toolkit/attrmap/map_source.py",
        "from godot_qa_toolkit import measurement\n")
    hits = map_trigger_offenders([a, b])
    assert len(hits) == 2


def test_l6_module_level_level2_cycle_is_red():
    """L6 负例：模块级 level-2 相对导入互引（延迟层同形态）——修复前
    解析出前导点 `.attrmap.vs_x` 漏边；修复后模块级判据同样判红。"""
    a = _parse(
        "src/godot_qa_toolkit/measurement/inc_y.py",
        "from ..attrmap.vs_y import z\n")
    b = _parse(
        "src/godot_qa_toolkit/attrmap/vs_y.py",
        "from ..measurement.inc_y import w\n")
    cycles = module_level_cycle_offenders([a, b])
    assert len(cycles) == 1
    assert "inc_y" in cycles[0] and "vs_y" in cycles[0]


def test_l7_toolchain_face_in_map_family():
    """L7 负例：measurement ↔ toolchain_face 文件级环进入判据域——
    家族清单补 toolchain_face.py 后不再漏。"""
    a = _parse(
        "src/godot_qa_toolkit/measurement/orch_x.py",
        "def f():\n    from ..toolchain_face import fresh_recipe_hash\n")
    b = _parse(
        "src/godot_qa_toolkit/toolchain_face.py",
        "def g():\n    from .measurement.orch_x import run\n")
    cycles = file_level_cycle_offenders([a, b])
    assert len(cycles) == 1


# ─────────── P5（§SPEC-005）：D4 全 AST 跨域 SCC 零容忍 ───────────

def test_p5_real_tree_zero_cross_domain_scc():
    """P5 真树正门：对**当前真实源码 AST**实算 D4 跨域 SCC 零容忍——
    零违规、跨域 SCC 集合为空（基于源码实算，不让源码新环绕过 JSON
    快照）；单域 SCC 只单列（不作尺寸门禁，具体成员数见
    single_domain_scc_report 运行时输出）。"""
    comps = cross_domain_scc_components(src_files())
    assert comps == [], f"真树存在跨域 SCC: {comps}"
    assert file_level_cycle_offenders(src_files()) == []
    # 单域分量只单列、不作为尺寸门禁（P5 补遗：当前具体成员数——
    # gherkin 4 / gutexec 2 / mutation 15+2——不写入等值断言，后续
    # 单域内部合法清理改变单域环尺寸不得误伤本测试）；仅做形式自洽
    # 检查（每条报告非空、括号内数字与成员列表长度一致）。
    import re as _re

    report = single_domain_scc_report(src_files())
    for r in report:
        assert r and ": " in r, r
        m = _re.match(r"^(.+?)\((\d+)\): (.+)$", r)
        assert m, r
        assert int(m.group(2)) == len(m.group(3).split(", ")), r


def test_p5_file_edges_consistent_with_graph_scan():
    """P5 对账：D4 判据的边集（lint._file_edges）与独立扫描器
    graph_scan.build_graph 的 (源, 目标) 边集在真树上完全一致——
    两者解析函数同源（graph_scan 直接 import lint_rules 的
    _from_targets/_import_names_targets），不得漏解析延迟或包级边。"""
    from tests.arch.see1771_scc.graph_scan import build_graph
    lint_edges = {(s, t) for s, ts in _file_edges(src_files()).items()
                  for t in ts}
    g = build_graph()
    scan_edges = {(e["source"], e["target"]) for e in g["edges"]}
    assert lint_edges == scan_edges, (
        f"D4 边集与 graph_scan 差异: "
        f"仅 lint={sorted(lint_edges - scan_edges)[:5]}, "
        f"仅 scan={sorted(scan_edges - lint_edges)[:5]}")


def test_p5_negative_synthetic_25_node_cross_domain_ring():
    """负例①：合成 25 节点首尾相接跨域环（measurement/attrmap 交替）→
    D4 判红非空。"""
    files = []
    n = 25
    for i in range(n):
        dom = "measurement" if i % 2 == 0 else "attrmap"
        nxt_dom = "measurement" if (i + 1) % n % 2 == 0 else "attrmap"
        stmt = (f"from ..{nxt_dom}.m{(i + 1) % n} import v\n"
                if nxt_dom != dom else f"from .m{(i + 1) % n} import v\n")
        files.append(_parse(
            f"src/godot_qa_toolkit/{dom}/m{i}.py", stmt))
    offenders = file_level_cycle_offenders(files)
    assert offenders, "25 节点跨域环未判红"


def test_p5_negative_lazy_only_cross_domain_ring():
    """负例②：仅由函数内延迟 import 形成的跨域环（模块级 import 层
    无环）→ D4 判红非空。"""
    a = _parse(
        "src/godot_qa_toolkit/measurement/lazy_a.py",
        "def f():\n    from ..attrmap.lazy_b import g\n")
    b = _parse(
        "src/godot_qa_toolkit/attrmap/lazy_b.py",
        "def g():\n    from ..measurement.lazy_a import f\n")
    offenders = file_level_cycle_offenders([a, b])
    assert offenders, "纯延迟 import 跨域环未判红"


def test_p5_negative_package_level_from_import_ring():
    """负例③：包级 `from ..<域> import <子模块>` from-import 形态构成的
    跨域环 → D4 判红非空。"""
    a = _parse(
        "src/godot_qa_toolkit/attrmap/pkg_a.py",
        "from ..mutation import runner_mod\n")
    b = _parse(
        "src/godot_qa_toolkit/mutation/runner_mod.py",
        "from ..attrmap import pkg_a\n")
    offenders = file_level_cycle_offenders([a, b])
    assert offenders, "包级 from-import 跨域环未判红"


def test_p5_negative_three_node_cross_domain_ring():
    """负例④：三节点跨域环（attrmap→coverage→mutation→attrmap）→
    D4 判红非空。"""
    files = [
        _parse("src/godot_qa_toolkit/attrmap/c_a.py",
               "from ..coverage.c_b import q\n"),
        _parse("src/godot_qa_toolkit/coverage/c_b.py",
               "from ..mutation.c_c import q\n"),
        _parse("src/godot_qa_toolkit/mutation/c_c.py",
               "from ..attrmap.c_a import q\n"),
    ]
    offenders = file_level_cycle_offenders(files)
    assert offenders, "三节点跨域环未判红"


def test_p5_negative_d3_whitelist_no_exemption(monkeypatch):
    """负例⑤：跨域环全部边均在（注入的）D3 白名单内时 D4 仍判红——
    D4 判据不读、不受 `_CROSS_DOMAIN_BASELINE` 豁免影响（注入临时
    白名单覆盖合成环两条边，不改仓内真实基线）。"""
    import tests.unit.lint_rules_see1771 as lr
    a = _parse("src/godot_qa_toolkit/attrmap/w_a.py",
               "from ..mutation.w_b import q\n")
    b = _parse("src/godot_qa_toolkit/mutation/w_b.py",
               "from ..attrmap.w_a import q\n")
    injected = {
        "src/godot_qa_toolkit/attrmap/w_a.py|mutation.w_b": 1,
        "src/godot_qa_toolkit/mutation/w_b.py|attrmap.w_a": 1,
    }
    monkeypatch.setattr(lr, "_CROSS_DOMAIN_BASELINE", injected)
    offenders = lr.file_level_cycle_offenders([a, b])
    assert offenders, "白名单覆盖的跨域环未判红——D4 被白名单豁免（违规）"


def test_p5_positive_same_domain_ring_is_exempt():
    """正例①：同一业务域包内 3 文件互相 import 成环 → D4 跨域判据
    放行（单域环只单列）。"""
    files = [
        _parse("src/godot_qa_toolkit/mutation/sd_a.py",
               "from .sd_b import q\n"),
        _parse("src/godot_qa_toolkit/mutation/sd_b.py",
               "from .sd_c import q\n"),
        _parse("src/godot_qa_toolkit/mutation/sd_c.py",
               "from .sd_a import q\n"),
    ]
    assert file_level_cycle_offenders(files) == []
    report = single_domain_scc_report(files)
    assert len(report) == 1 and "mutation/(3)" in report[0], report


def test_p5_positive_cross_domain_one_way_chain_is_exempt():
    """正例②：跨域单向公开核心边（A→B→C 多跳、无回接）不红。"""
    files = [
        _parse("src/godot_qa_toolkit/mutation/ow_a.py",
               "from ..attrmap.ow_b import q\n"),
        _parse("src/godot_qa_toolkit/attrmap/ow_b.py",
               "from ..measurement.ow_c import q\n"),
        _parse("src/godot_qa_toolkit/measurement/ow_c.py", "X = 1\n"),
    ]
    assert file_level_cycle_offenders(files) == []


# ─────────── §SPEC-011 D3-M1 扩展：根目录业务共用模块纳入（gutexec 与
# 入口层排除）───────────

def test_d3m1_domain_imports_root_shared_private_name_is_red():
    """① 业务域文件 import 根目录业务共用模块私有名 → 判红——目标经
    `_from_targets` 真实解析落 `map_decision.py`，不再因目标首段非域名
    而漏判。"""
    a = _parse(
        "src/godot_qa_toolkit/mutation/r_y.py",
        "def f():\n    from ..map_decision import _classify_content_entry\n")
    root = _parse("src/godot_qa_toolkit/map_decision.py", "X = 1\n")
    hits = private_name_cross_domain_offenders([a, root])
    assert len(hits) == 1 and "_classify_content_entry" in hits[0]


def test_d3m1_root_shared_imports_domain_private_name_is_red():
    """② 根目录业务共用模块 import 业务域私有名 → 判红。"""
    root = _parse(
        "src/godot_qa_toolkit/map_decision.py",
        "def f():\n    from .mutation.foo import _bar\n")
    dom = _parse("src/godot_qa_toolkit/mutation/foo.py", "X = 1\n")
    hits = private_name_cross_domain_offenders([root, dom])
    assert len(hits) == 1 and "_bar" in hits[0]


def test_d3m1_two_root_shared_modules_private_import_is_red():
    """③ 两个不同根目录业务共用模块之间 import `_private` → 判红。"""
    a = _parse(
        "src/godot_qa_toolkit/map_decision.py",
        "def f():\n    from .gdself import _walk\n")
    b = _parse("src/godot_qa_toolkit/gdself.py", "X = 1\n")
    hits = private_name_cross_domain_offenders([a, b])
    assert len(hits) == 1 and "_walk" in hits[0]


def test_d3m1_public_name_and_same_unit_are_clean():
    """④ 对照：根共用模块间具名（不带 `_`）与同单元自引用私有名不判。"""
    pub = _parse(
        "src/godot_qa_toolkit/map_decision.py",
        "def f():\n    from .gdself import walk\n")
    same = _parse(
        "src/godot_qa_toolkit/map_decision.py",
        "def g():\n    from .map_decision import _x\n")
    assert private_name_cross_domain_offenders([pub, same]) == []


def test_d3m1_gutexec_source_and_target_are_out_of_scope():
    """⑤ gutexec 作目标（他域 import 其私有名）与 gutexec/ 文件作源
    import 他域私有名 → D3-M1 均不判（归 SEE-1772 __all__ 公共面）。"""
    tgt = _parse(
        "src/godot_qa_toolkit/mutation/r_z.py",
        "def f():\n    from ..gutexec.parse import _parse_failing_tests\n")
    src = _parse(
        "src/godot_qa_toolkit/gutexec/parse.py",
        "def g():\n    from ..mutation.foo import _bar\n")
    foo = _parse("src/godot_qa_toolkit/mutation/foo.py", "X = 1\n")
    assert private_name_cross_domain_offenders([tgt, src, foo]) == []


def test_d3m1_entry_layer_source_is_out_of_scope():
    """⑥ 入口层文件作源 import 业务域私有名 → D3-M1 不判（归 L9 管辖）。"""
    e = _parse(
        "src/godot_qa_toolkit/cli_mutation.py",
        "def f():\n    from .map_decision import _classify_content_entry\n")
    root = _parse("src/godot_qa_toolkit/map_decision.py", "X = 1\n")
    assert private_name_cross_domain_offenders([e, root]) == []
