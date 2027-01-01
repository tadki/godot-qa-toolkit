"""SEE-1771 §SPEC-003 规范沉淀：跨域边界 D1–D5 五条静态 lint 规则。

沿用 ``lint_rules_see1772``（L1–L10）与 ``lint_rules_see1773``（E1–E4）
形态：规则实现在 ``lint_rules_*`` 模块、用例在
``test_atomization_lint_see1771``，随 pytest 全量执行（ci-pytest 快车道）。
D = 跨域依赖边界（domain boundary）；业务域集合与 module-map.md 第 2.1
节矩阵一致（mutation/measurement/gherkin/coverage/risk/registry/
complexity/arch）。

D1 ``gutexec_boundary_offenders``——依赖红线②（module-map.md §3 红线表
第 2 行）：``gutexec/`` 只许 import 标准库与 ``digest``。此前「未守卫」；
实测唯一包内依赖是 ``_prewarm.py`` 的 ``sha256_file``（白名单语义即此）。
模块级与函数内延迟 import 同查。

D2 ``neutral_leaf_offenders``——依赖红线③：八个中立叶模块零包内依赖
（module-map.md §3.1 清单）。模块级与函数内同查；叶上新增任何包内
import 即红，摘叶须同一提交改 module-map.md §3.1 与本清单。

D3 ``cross_domain_import_offenders`` / ``cross_domain_stale_entries``
——跨域 import 白名单：以本收口后的边集为基线（见
``_CROSS_DOMAIN_BASELINE``，按 (源文件, 目标模块) 钉语句数）。业务域
之间新增未登记的 import（模块级或延迟）或已登记边语句数变多即红
（须先登记基线再落代码，豁免与基线增删与代码同一提交）；已登记边从
真实树消失为陈旧条目，由 stale 门判红（只摘不增）。

D4 ``file_level_cycle_offenders``——文件级**全 AST**（模块级 + 类体 +
函数内延迟 import）跨域 SCC 零容忍（SEE-1782 P5 升级口径）：对
``src/`` 全树做文件级 Tarjan，任一非平凡分量域标签 ≥2 即红；
D3 白名单不豁免本门；单域历史环（mutation/gherkin/gutexec）只单列
报告、不判红。

D5 ``map_trigger_offenders``——建图正门单点（SEE-1771 §SPEC-001）：
mutation 包内 ``run_measurement``（含 as 别名）只许 ``map_generate.py``
从 measurement.orchestrator 绑定导入；其余文件即红。全量建图与旧
schema 重建都经 ``attrmap/map_generate.py`` 的 ``measure_map_doc``
具名正门（契约见 module-map.md §4 与 docs/contract.md）。
"""


from __future__ import annotations

import ast
from pathlib import Path

from tests.support.lint_tree_guard import require_tree_sentinels
from tests.unit import lint_parse_cache as _CACHE

DOMAINS = ("mutation", "measurement", "gherkin", "coverage", "risk",
           "registry", "complexity", "arch", "attrmap")

_GUTEXEC_DIR = "src/godot_qa_toolkit/gutexec/"

# 红线③中立叶清单（module-map.md §3.1，与矩阵同源维护）。
NEUTRAL_LEAVES = (
    "src/godot_qa_toolkit/digest.py",
    "src/godot_qa_toolkit/gd_ast_utils.py",
    "src/godot_qa_toolkit/scanwalk.py",
    "src/godot_qa_toolkit/source_io.py",
    "src/godot_qa_toolkit/fileops.py",
    "src/godot_qa_toolkit/grammar_override.py",
    "src/godot_qa_toolkit/gdtoolkit_compat.py",
    "src/godot_qa_toolkit/run_switches.py",
    "src/godot_qa_toolkit/stagetiming.py",
)

# 建图触发单点（D5）。
_MAP_TRIGGER_HOLDER = "src/godot_qa_toolkit/attrmap/map_generate.py"

# D3 白名单基线：SEE-1771 收口交付头（§SPEC-001/002 落地后）真实树
# 全量枚举。键 ``源文件|目标模块``（目标为包时即包名），值 = import
# 语句数（from-import 一句多条名字仍计 1）。
# D-013 第②步新增（Owner 2026-12-30 裁决规则 4 按新语义改基线）：
# GherkinBatchSuiteAdapter 在 measurement 内复用 gherkin 域既有套件编译/
# 创建/清理函数（gherkin 顶层 3 条）与预检/校验器函数（gherkin.addon 1 条），
# 与 increment_runner 既有 gherkin 跨域依赖同性质。
_CROSS_DOMAIN_BASELINE: dict = {  # pin: process-ratchet: cross_domain_counts 重算跨域 import 白名单基线只读比对
    "src/godot_qa_toolkit/arch/collector.py|complexity.convert_errors": 1,
    "src/godot_qa_toolkit/attrmap/ledger_cycle.py|measurement": 2,
    # B06e-1：续新实测规划职责从 ledger_cycle 整块拆到 measured_plan（同域边随迁）
    "src/godot_qa_toolkit/attrmap/measured_plan.py|measurement": 1,
    "src/godot_qa_toolkit/attrmap/measured_plan.py|measurement.renew_runtime": 1,
    "src/godot_qa_toolkit/attrmap/map_status.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/attrmap/map_status.py|measurement.toolchain": 1,
    "src/godot_qa_toolkit/complexity/parity.py|registry.functions": 1,
    "src/godot_qa_toolkit/coverage/evidence.py|registry.functions": 1,
    "src/godot_qa_toolkit/coverage/evidence.py|registry.manifest": 1,
    "src/godot_qa_toolkit/coverage/instrument.py|registry.lines": 1,
    "src/godot_qa_toolkit/coverage/runner.py|registry.lines": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.union": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/backup.py|coverage.probe": 1,
    "src/godot_qa_toolkit/measurement/baseline.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/crapbuild.py|risk.contract": 1,
    "src/godot_qa_toolkit/measurement/crapbuild.py|risk.formula": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/increment_baseline.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/increment_rerun.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/increment_rerun.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/increment_rerun.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/increment_rerun.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|registry.functions": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|registry.functions": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|registry.manifest": 1,
    "src/godot_qa_toolkit/measurement/ledger_gherkin_leg.py|gherkin": 3,
    "src/godot_qa_toolkit/measurement/ledger_gherkin_leg.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.union": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|gherkin.suite": 2,
    "src/godot_qa_toolkit/measurement/recipe.py|gherkin": 1,
    "src/godot_qa_toolkit/measurement/recipe.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/toolchain.py|gherkin": 1,
    "src/godot_qa_toolkit/mutation/caliper_parallel.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/equivalent.py|attrmap.map_read": 1,
    "src/godot_qa_toolkit/mutation/equivalent.py|attrmap.verdict_source": 1,
    "src/godot_qa_toolkit/mutation/executor_impl.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/executor_impl.py|attrmap.verdict_source": 3,
    "src/godot_qa_toolkit/mutation/merging.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/plancheck.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/planner.py|measurement.classify": 1,
    "src/godot_qa_toolkit/mutation/planner.py|registry.functions": 1,
    "src/godot_qa_toolkit/mutation/planning.py|registry.functions": 1,
    "src/godot_qa_toolkit/mutation/planning_lines.py|attrmap.map_read": 1,
    "src/godot_qa_toolkit/mutation/planning_lines.py|registry.functions": 1,
    "src/godot_qa_toolkit/mutation/prefilter.py|attrmap.map_read": 1,
    "src/godot_qa_toolkit/mutation/runhelp.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/runner.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner_batch.py|attrmap.verdict_source": 1,
    "src/godot_qa_toolkit/mutation/runner_batch.py|measurement.baseline": 1,
    "src/godot_qa_toolkit/mutation/runner_batch.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/mutation/runner_dryrun.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner_dryrun.py|attrmap.map_status": 1,
    "src/godot_qa_toolkit/mutation/runner_plan.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/runner_plan.py|attrmap.verdict_source": 1,
    "src/godot_qa_toolkit/mutation/runner_support.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner_support.py|attrmap.verdict_source": 2,
    "src/godot_qa_toolkit/mutation/sitefold.py|registry.lines": 1,
    "src/godot_qa_toolkit/mutation/truth_select.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/truth_select.py|measurement.classify": 1,
    "src/godot_qa_toolkit/registry/functions.py|complexity.gd_ast_oracle": 1,
    "src/godot_qa_toolkit/risk/identity.py|complexity.convert_errors": 1,
    "src/godot_qa_toolkit/risk/identity.py|complexity.sanitizer": 1,
    "src/godot_qa_toolkit/risk/identity.py|registry.functions": 1,
    "src/godot_qa_toolkit/risk/identity.py|registry.manifest": 1,
    "src/godot_qa_toolkit/risk/map_measure.py|attrmap": 1,
    "src/godot_qa_toolkit/risk/map_measure.py|coverage.union": 1,
    "src/godot_qa_toolkit/risk/shadow.py|coverage.runner": 2,
    "src/godot_qa_toolkit/risk/shadow.py|registry.functions": 1,
}

def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).parents[2] / "src"
    items = [("src/" + p.relative_to(src).as_posix(), p)
             for p in sorted(src.rglob("*.py"))]
    require_tree_sentinels(items, [
        "src/godot_qa_toolkit/digest.py",
        "src/godot_qa_toolkit/gutexec/engine.py",
    ])
    yield from items


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST（进程内解析一次共享，
    SEE-1831 §SPEC-004；同一列表对象供各规则共享派生缓存）。"""
    return _CACHE.derived_tree(
        "src_files", iter_src_py,
        lambda: [(rel, _CACHE.parse_file(p)) for rel, p in iter_src_py()])


def _pkg_of(rel: str) -> str:
    """src 相对包名：``src/godot_qa_toolkit/mutation/x.py`` → ``mutation``。"""
    parts = rel.split("/")
    return parts[2] if len(parts) > 3 else ""


def _strip_pkg_prefix(mod: str) -> str:
    if mod.startswith("godot_qa_toolkit."):
        return mod.split(".", 1)[1]
    return mod


def _is_cross(mod: str, pkg: str) -> bool:
    seg = mod.split(".")[0] if mod else ""
    return bool(seg) and seg in DOMAINS and seg != pkg


def _target_fqn_fromfrom(rel: str, node) -> "str | None":
    pkg = _pkg_of(rel)
    if node.level == 2:
        if not node.module:
            return None
        seg = node.module.split(".")[0]
        return node.module if seg in DOMAINS and seg != pkg else None
    if node.level not in (0, 1):
        return None
    mod = _strip_pkg_prefix(node.module or "")
    if node.level == 1:
        return None  # 同包
    return mod if _is_cross(mod, pkg) else None


def _target_fqn(rel: str, node) -> "str | None":
    """import 语句的目标模块 fqn（不含 ``godot_qa_toolkit.`` 前缀）；
    跨出所在业务域包时返回，否则 None。"""
    if isinstance(node, ast.ImportFrom):
        return _target_fqn_fromfrom(rel, node)
    if isinstance(node, ast.Import):
        pkg = _pkg_of(rel)
        out = None
        for a in node.names:
            mod = a.name
            if mod.startswith("godot_qa_toolkit."):
                mod = mod.split(".", 1)[1]
                if _is_cross(mod, pkg):
                    out = mod
        return out
    return None


def _gutexec_relative_ok(node) -> "str | None":
    """相对 import（level>=2）违规返回描述，digest/包内互引返回 None。"""
    seg = (node.module or "").split(".")[0]
    names = {a.name for a in node.names}
    if seg == "digest" or (not node.module and names <= {"digest"}):
        return None
    return (f"相对 import -> "
            f"{node.module or ','.join(sorted(names))}")


def _gutexec_absolute_ok(node) -> "str | None":
    """绝对 import 违规返回描述（只许 godot_qa_toolkit.digest）。"""
    mod = node.module or ""
    if mod == "godot_qa_toolkit":
        names = {a.name for a in node.names}
        if not names <= {"digest"}:
            return (f"绝对 import -> {node.module}"
                    f"{{{','.join(sorted(names))}}}")
        return None
    if mod.startswith("godot_qa_toolkit."):
        if mod.split(".", 1)[1].split(".")[0] != "digest":
            return f"绝对 import -> {mod}"
    return None


def _gutexec_node_hit(rel: str, node) -> "str | None":
    if isinstance(node, ast.ImportFrom):
        if node.level == 1:
            return None  # gutexec 包内子模块互引不越线
        if node.level >= 2:
            bad = _gutexec_relative_ok(node)
            return f"{rel}:{node.lineno} {bad}" if bad else None
        bad = _gutexec_absolute_ok(node)
        return f"{rel}:{node.lineno} {bad}" if bad else None
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.name.startswith("godot_qa_toolkit"):
                return f"{rel}:{node.lineno} 绝对 import -> {a.name}"
    return None


def gutexec_boundary_offenders(files):
    """D1：gutexec/ 内 import 只许标准库、包内子模块互引与 ``digest``。"""
    hits = []
    for (rel, tree), nodes in zip(files, _CACHE.import_node_lists(files)):
        if not rel.startswith(_GUTEXEC_DIR):
            continue
        for node in nodes:
            hit = _gutexec_node_hit(rel, node)
            if hit:
                hits.append(hit)
    return hits


def neutral_leaf_offenders(files):
    """D2：中立叶模块零包内依赖（模块级与函数内同查）。"""
    leaves = set(NEUTRAL_LEAVES)
    hits = []
    for (rel, tree), nodes in zip(files, _CACHE.import_node_lists(files)):
        if rel not in leaves:
            continue
        for node in nodes:
            bad = False
            if isinstance(node, ast.ImportFrom) and (
                    node.level >= 1 or (node.module or "").startswith(
                        "godot_qa_toolkit")):
                bad = True
            elif isinstance(node, ast.Import):
                bad = any(a.name.startswith("godot_qa_toolkit")
                          for a in node.names)
            if bad:
                hits.append(f"{rel}:{node.lineno} 中立叶出现包内 import")
    return hits


def cross_domain_counts(files) -> dict:
    """{(源文件, 目标模块 fqn): import 语句数}（跨业务域，全层级；
    同一 files 列表重复调用共享派生结果）。"""

    def compute() -> dict:
        counts: dict = {}
        for (rel, _tree), nodes in zip(
                files, _CACHE.import_node_lists(files)):
            if not rel.startswith("src/godot_qa_toolkit/"):
                continue
            if _pkg_of(rel) == "":
                continue  # 顶层模块与入口层不在域集合内（入口层归 L9/L10）
            for node in nodes:
                fqn = _target_fqn(rel, node)
                if fqn is not None:
                    key = (rel, fqn)
                    counts[key] = counts.get(key, 0) + 1
        return counts

    return _CACHE.derived("see1771.cross_domain_counts", files, compute)


def cross_domain_offenders(files):
    """D3 新增/变多：未登记边或语句数超过登记值。"""
    counts = cross_domain_counts(files)
    hits = []
    for (rel, fqn), n in sorted(counts.items()):
        base = _CROSS_DOMAIN_BASELINE.get(f"{rel}|{fqn}")
        if base is None:
            hits.append(f"{rel} -> {fqn}: 新增跨域 import x{n}（D3）—— "
                        "未登记白名单基线")
        elif n > base:
            hits.append(f"{rel} -> {fqn}: 跨域 import {base}->{n}（D3）—— "
                        "超过登记语句数")
    return hits


def cross_domain_stale_entries(files):
    """D3 陈旧条目：基线内边已从真实树消失或语句数变少。"""
    counts = cross_domain_counts(files)
    stale = []
    for key, base in sorted(_CROSS_DOMAIN_BASELINE.items()):
        rel, fqn = key.split("|", 1)
        n = counts.get((rel, fqn), 0)
        if n < base:
            stale.append(f"{rel} -> {fqn}: 登记 {base} 实测 {n}（D3 陈旧"
                         "）—— 摘除基线条目并同步 module-map.md")
    return stale


def _module_level_imports(tree):
    """模块级 import 语句（Module 顶层与类体；不含函数体）。"""
    stmts = []

    def walk_body(body):
        for st in body:
            if isinstance(st, (ast.ImportFrom, ast.Import)):
                stmts.append(st)
            elif isinstance(st, ast.ClassDef):
                walk_body(st.body)

    walk_body(tree.body)
    return stmts


def _file_map(files) -> dict:
    """模块 fqn → rel（``__init__.py`` 记包名）。"""
    fm = {}
    for rel, _t in files:
        if not rel.startswith("src/godot_qa_toolkit/"):
            continue
        parts = rel.split("/")[2:]
        if parts[-1] == "__init__.py":
            fm[".".join(parts[:-1])] = rel
        else:
            fm[".".join(parts)[:-3]] = rel
    return fm


def _resolve_importfrom(rel: str, node, fm: dict) -> "str | None":
    """模块级判据的 ImportFrom 解析：与文件级 `_from_targets` 同语义
    （逐名独立→首个命中的文件；顶层包基纯名/包级/延迟同口径）。"""
    targets = _from_targets(rel, node, fm)
    return targets[0] if targets else None


def _resolve_target(rel: str, node, fm: dict) -> "str | None":
    """模块级 import 的目标文件 rel；解析不了（标准库/符号名）→ None。"""
    if isinstance(node, ast.ImportFrom):
        return _resolve_importfrom(rel, node, fm)
    if isinstance(node, ast.Import):
        out = None
        for a in node.names:
            if a.name.startswith("godot_qa_toolkit"):
                target = a.name.split(".", 1)[1]
                if target in fm:
                    out = fm[target]
        return out
    return None


def module_level_cycle_offenders(files):
    """D4：模块级导入图环检测（返回环路径描述列表）。"""
    fm = _file_map(files)
    edges: dict = {}
    for rel, tree in files:
        if rel not in fm.values():
            continue
        for node in _module_level_imports(tree):
            tgt = _resolve_target(rel, node, fm)
            if tgt and tgt != rel:
                edges.setdefault(rel, set()).add(tgt)
    color = {}
    cycles = []

    def dfs(u, stack):
        color[u] = 1
        stack.append(u)
        for v in sorted(edges.get(u, ())):
            if color.get(v, 0) == 1:
                i = stack.index(v)
                cycles.append(" -> ".join(stack[i:] + [v]))
            elif color.get(v, 0) == 0:
                dfs(v, stack)
        stack.pop()
        color[u] = 2

    for rel in sorted(edges):
        if color.get(rel, 0) == 0:
            dfs(rel, [])
    return cycles


def _frommod_bound(node) -> "str | None":
    """ImportFrom 侧形态判定（(a) 全名直绑 / (b) 父模块形态）。"""
    mod = node.module or ""
    if mod.startswith("godot_qa_toolkit."):
        mod = mod.split(".", 1)[1]
    elif mod == "godot_qa_toolkit":
        mod = ""
    names = [a.name for a in node.names]
    if mod == "measurement.orchestrator" \
            and ("run_measurement" in names or "*" in names):
        return "measurement.orchestrator"
    if mod == "measurement" and "orchestrator" in names:
        return "measurement.orchestrator（父模块形态）"
    if not mod and "measurement" in names:
        return "measurement（包形态）"
    return None


def _map_trigger_bound(node) -> "str | None":
    """L5（tidy）：单条 import 语句的可绑定 ``run_measurement`` 形态
    判定——三种形态全捕：
    (a) from measurement.orchestrator import run_measurement；
    (b) from measurement import orchestrator（父模块形态，属性调用
        orchestrator.run_measurement）；
    (c) import godot_qa_toolkit.measurement[.orchestrator]（平导入 +
        属性调用）。命中返回披露名，未命中 None。"""
    if isinstance(node, ast.ImportFrom):
        return _frommod_bound(node)
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.name.endswith(".measurement.orchestrator") \
                    or a.name.endswith(".measurement"):
                return a.name
    return None


def map_trigger_offenders(files):
    """D5：mutation 与 attrmap 包内 ``run_measurement`` 只许
    attrmap/map_generate.py 绑定（r5 返修：attrmap 自身纳入同一单点守卫，
    非持有模块直调即红；L5 tidy 后三形态全捕，判定在 _map_trigger_bound）。
    子串预筛：源文本无 ``measurement`` 的文件不可能命中，直接跳过
    （预筛只对共享解析树生效，合成树照常全查）。"""
    hits = []
    for (rel, tree), nodes in zip(files, _CACHE.import_node_lists(files)):
        if not rel.startswith("src/godot_qa_toolkit/mutation/") \
                and not rel.startswith("src/godot_qa_toolkit/attrmap/"):
            continue
        if rel == _MAP_TRIGGER_HOLDER:
            continue
        text = _CACHE.tree_text(tree)
        if text is not None and "measurement" not in text:
            continue
        for node in nodes:
            bound = _map_trigger_bound(node)
            if bound is not None:
                hits.append(f"{rel}:{node.lineno} 绑定 {bound}"
                            f"（D5）—— 建图触发只经 map_contract 具名正门")
    return hits


# r5 返修（MEDIUM-1）：地图域家族前缀（文件级环判据的「地图域侧」）
MAP_DOMAIN_PREFIXES = ("src/godot_qa_toolkit/attrmap/",
                       "src/godot_qa_toolkit/map_facts.py",
                       "src/godot_qa_toolkit/toolchain_face.py",
                       "src/godot_qa_toolkit/coverlink.py",
                       "src/godot_qa_toolkit/map_plan.py",
                       "src/godot_qa_toolkit/map_errors.py",
                       "src/godot_qa_toolkit/test_identity.py")


def _is_map_domain(rel: str) -> bool:
    return rel.startswith(MAP_DOMAIN_PREFIXES)


def _fm_key(dotted: str) -> str:
    """含 godot_qa_toolkit 前缀的全名 → fm 键（剥前缀；顶层包 = ""）。"""
    if dotted == "godot_qa_toolkit":
        return ""
    if dotted.startswith("godot_qa_toolkit."):
        return dotted.split(".", 1)[1]
    return dotted


def _from_targets(rel: str, node, fm: dict) -> list:
    """统一 ImportFrom 解析（§SPEC-005 目标1 补正，与独立扫描器同语义）：
    包级 from-import 逐绑定名独立解析——candidate=base.name 命中真实子
    模块即落其文件，否则落 base 包 `__init__`（fm 里包名键即 __init__）；
    base 为顶层包（fm 键 ""）同样适用（`from . import gdscan` /
    `from .. import gdscan` / 包 `__init__` 的 `from . import x` 从此不再
    错落顶层 __init__ 或漏边）；解析到自身不出边、越顶相对层级不出边。
    level-1/2 相对、绝对、as 别名（按导入名）全覆盖；模块级与函数内
    延迟调用同一函数。"""
    parts = rel.split("/")[2:]
    pkg_parts = ["godot_qa_toolkit", *parts[:-1]]
    if node.level:
        keep = len(pkg_parts) - (node.level - 1)
        if keep < 1:
            return []
        base_parts = pkg_parts[:keep]
        if node.module:
            base_parts = base_parts + node.module.split(".")
        base = ".".join(base_parts)
    else:
        mod = node.module or ""
        if not mod.startswith("godot_qa_toolkit"):
            return []
        base = mod
    base_key = _fm_key(base)
    out = []
    for a in node.names:
        cand_key = f"{base_key}.{a.name}" if base_key else a.name
        tgt = fm[cand_key] if cand_key in fm else fm.get(base_key)
        if tgt and tgt != rel and tgt not in out:
            out.append(tgt)
    return out


def _import_names_targets(rel: str, node, fm: dict) -> list:
    """`import a.b` 形态的目标（M2 拆分）。"""
    out = []
    for a in node.names:
        if a.name.startswith("godot_qa_toolkit"):
            target = a.name.split(".", 1)[1]
            tgt = fm.get(target)
            if tgt and tgt != rel:
                out.append(tgt)
    return out


def _file_edges(files) -> dict:
    """文件级依赖边（含延迟 import 的模块目标；标准库/解析失败不计；
    同一 files 列表重复调用共享派生结果）。"""

    def compute() -> dict:
        fm = _file_map(files)
        edges: dict = {}
        for (rel, _tree), nodes in zip(
                files, _CACHE.import_node_lists(files)):
            if rel not in fm.values():
                continue
            for node in nodes:
                if isinstance(node, ast.ImportFrom):
                    tgts = _from_targets(rel, node, fm)
                elif isinstance(node, ast.Import):
                    tgts = _import_names_targets(rel, node, fm)
                else:
                    tgts = []
                for tgt in tgts:
                    edges.setdefault(rel, set()).add(tgt)
        return edges

    return _CACHE.derived("see1771.file_edges", files, compute)


def _domain_label(rel: str) -> str:
    """功能域标签——与 tests/arch/see1771_scc/graph_scan.domain_of 同口径
    （P5 D4 升级）：包目录（``attrmap/``）或顶层共享文件名。"""
    parts = rel.split("/")
    if len(parts) > 3:
        return f"{parts[2]}/"
    return parts[-1]


def _tarjan_scc(edges: dict) -> "list[list[str]]":
    """迭代式 Tarjan 强连通分量（P5 D4 升级）。语义与
    tests/arch/see1771_scc/replay_scc.tarjan_scc 一致；本判据内置同语义
    实现——lint_rules_see1771 被单测直接 import，不引入对 arch 扫描器
    的模块依赖（保持测试加载方向干净）。"""
    index_counter = [0]
    stack = []
    on_stack = set()
    index = {}
    lowlink = {}
    result = []
    for root in sorted(edges):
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
                lowlink[work[-1][0]] = min(lowlink[work[-1][0]], lowlink[v])
            if lowlink[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                result.append(sorted(comp))
    return result


def _nontrivial(comp, edges):
    """非平凡分量：≥2 节点，或单节点自环。"""
    return len(comp) >= 2 or comp[0] in edges.get(comp[0], ())


def file_level_cycle_offenders(files):
    """D4（P5 升级，§SPEC-005）：全 AST 文件级依赖图（覆盖模块级与
    函数内延迟 import，解析口径与 tests/arch/see1771_scc/graph_scan
    同源——from-import 逐绑定名解析到子模块真实文件）上的**跨域 SCC
    零容忍**：任一强连通分量（Tarjan 严格强连通，≥2 节点或自环）包含
    ≥2 个功能域标签即判红，每分量输出含成员文件的可定位违规。

    - **D3 白名单不构成豁免**：本判据不读、不受 `_CROSS_DOMAIN_BASELINE`
      影响（负例实测：环边全部落在（注入的）白名单内仍判红）。
    - **单域 SCC 不判红、只单列**：全部节点同属一个功能域的分量（如
      mutation 历史分量）由 `single_domain_scc_report` 单列，不在本判据
      返回；不得为放行而缩小扫描文件集或加文件白名单。
    - 域标签口径与 graph_scan.domain_of / replay_scc 一致（包目录如
      ``mutation/``，顶层共享文件取文件名）。"""
    edges = _file_edges(files)
    offenders = []
    for comp in _tarjan_scc(edges):
        if not _nontrivial(comp, edges):
            continue
        domains = {_domain_label(n) for n in comp}
        if len(domains) >= 2:
            offenders.append(
                "跨域 SCC（D4 零容忍）: 域标签=" + ",".join(sorted(domains))
                + " | 成员: " + " -> ".join(comp))
    return offenders


def single_domain_scc_report(files):
    """D4（P5）单域 SCC 单列报告：全部节点同属一个功能域的非平凡分量
    列表（每项 ``域标签(成员数): 成员``）——D4 跨域零容忍下只单列不判
    红，单列报告供查看/对账，不作为尺寸门禁。"""
    edges = _file_edges(files)
    report = []
    for comp in _tarjan_scc(edges):
        if not _nontrivial(comp, edges):
            continue
        domains = {_domain_label(n) for n in comp}
        if len(domains) < 2:
            report.append(f"{next(iter(domains))}({len(comp)}): "
                          + ", ".join(comp))
    return sorted(report)


def cross_domain_scc_components(files):
    """D4（P5）跨域 SCC 分量明细（供真树正门测试断言集合为空与调试）：
    返回 [(sorted 成员, sorted 域标签)] 列表。"""
    edges = _file_edges(files)
    out = []
    for comp in _tarjan_scc(edges):
        if not _nontrivial(comp, edges):
            continue
        domains = {_domain_label(n) for n in comp}
        if len(domains) >= 2:
            out.append((comp, sorted(domains)))
    return out


def _entry_layer_file(rel: str) -> bool:
    """入口层文件（D3-M1 不作源判定，归 L9 管辖）：根目录
    ``__init__.py`` / ``cli.py`` / ``cli_*.py`` / ``gutrun.py``。"""
    parts = rel.split("/")
    if len(parts) != 3 or parts[:2] != ["src", "godot_qa_toolkit"]:
        return False
    base = parts[2]
    return base == "__init__.py" or base == "cli.py" \
        or base.startswith("cli_") or base == "gutrun.py"


def _unit_of_rel(rel: str) -> str:
    """D3-M1 单元归属（基于真实目标文件路径）：目录文件归其顶层目录
    单元，根目录 ``.py`` 归其自身模块单元。"""
    parts = rel.split("/")
    return parts[2] if len(parts) > 3 else rel


def _is_private_name(name: str) -> bool:
    """单下划线前缀非 dunder（``__all__`` 等不是私有实现面）。"""
    return name.startswith("_") and not name.startswith("__")


def private_name_cross_domain_offenders(files):
    """D3-M1（终审返修；§SPEC-011 扩展）：跨单元 import 私有名（单
    下划线前缀非 dunder）即红。单元归属基于真实解析——目标 ``.py``
    文件由 `_from_targets` 按真实文件映射解析（合成样本无映射时回退
    `_target_fqn` 字符串口径），目录文件归其顶层目录单元、根目录
    ``.py`` 归自身模块单元；覆盖四类跨单元组合：9 业务域目录之间、
    业务域目录 → 根目录业务共用模块、根目录业务共用模块 → 业务域
    目录、不同根目录业务共用模块之间；同单元内部 import（含同包私有
    名）不判。gutexec 不进本判定（源文件与目标单元均排除——其
    ``parse._*`` 宽分布归 SEE-1772 ``__all__`` 公共面管辖）；入口层
    文件（根 ``__init__.py`` / ``cli.py`` / ``cli_*.py`` /
    ``gutrun.py``）作为源不判（归 L9 管辖）。D3 白名单只按 (源文件,
    目标模块) 计语句数、不区分绑定名，私有名借此全绿（runner 曾借道
    消费 orchestrator 私有 helper）；本判据按导入名钉。"""
    fm = _file_map(files)
    hits = []
    for (rel, tree), nodes in zip(files, _CACHE.import_node_lists(files)):
        if not rel.startswith("src/godot_qa_toolkit/"):
            continue
        if _entry_layer_file(rel):
            continue
        if _unit_of_rel(rel) == "gutexec":
            continue
        src_unit = _unit_of_rel(rel)
        for node in nodes:
            if not isinstance(node, ast.ImportFrom):
                continue
            tgts = _from_targets(rel, node, fm)
            if tgts:
                units = {_unit_of_rel(t) for t in tgts}
            else:
                fqn = _target_fqn(rel, node)
                if fqn is None:
                    continue
                seg = fqn.split(".")[0]
                units = {seg if seg in DOMAINS else fqn}
            if "gutexec" in units:
                continue
            if not any(u != src_unit for u in units):
                continue
            for a in node.names:
                if _is_private_name(a.name):
                    tgt_show = sorted(units)[0]
                    hits.append(
                        f"{rel} -> {tgt_show}.{a.name}: 跨域私有名 import"
                        "（D3-M1）——转正具名公共接口后再消费")
    return hits
