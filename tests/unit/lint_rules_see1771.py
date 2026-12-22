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

D4 ``module_level_cycle_offenders``——模块级导入图无环 + 延迟 import
破环点登记：``src/`` 全树模块级（含类体，不含函数体）import 图存在环
即红。新增循环依赖只有两条路——模块级 import（本门直接判红）或函数内
延迟 import（D3 白名单未登记判红）；现有跨域延迟点全部在 D3 基线内
登记（本收口时逐点登记，见交付说明的逐边清单）。

D5 ``map_trigger_offenders``——建图正门单点（SEE-1771 §SPEC-001）：
mutation 包内 ``run_measurement``（含 as 别名）只许 ``map_generate.py``
从 measurement.orchestrator 绑定导入；其余文件即红。全量建图与旧
schema 重建都经 ``map_contract.measure_map_doc`` 具名正门（契约见
module-map.md §4 与 docs/contract.md）。
"""

from __future__ import annotations

import ast
from pathlib import Path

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
_CROSS_DOMAIN_BASELINE: dict = {
    "src/godot_qa_toolkit/arch/collector.py|complexity.convert_errors": 1,
    "src/godot_qa_toolkit/attrmap/map_build.py|measurement.orchestrator": 1,
    "src/godot_qa_toolkit/attrmap/map_build.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/attrmap/map_contract.py|measurement.increment": 1,
    "src/godot_qa_toolkit/attrmap/map_contract.py|measurement.instrument": 1,
    "src/godot_qa_toolkit/attrmap/map_contract.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/attrmap/map_generate.py|measurement.orchestrator": 1,
    "src/godot_qa_toolkit/attrmap/verdict_source.py|measurement.classify": 3,
    "src/godot_qa_toolkit/attrmap/verdict_source.py|measurement.increment": 2,
    "src/godot_qa_toolkit/attrmap/verdict_source.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/complexity/parity.py|registry.functions": 1,
    "src/godot_qa_toolkit/coverage/evidence.py|registry.functions": 1,
    "src/godot_qa_toolkit/coverage/evidence.py|registry.manifest": 1,
    "src/godot_qa_toolkit/coverage/mapping.py|attrmap.map_contract": 2,
    "src/godot_qa_toolkit/coverage/mapping.py|mutation": 1,
    "src/godot_qa_toolkit/coverage/runner.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/coverage/runner.py|mutation": 1,
    "src/godot_qa_toolkit/coverage/runner.py|registry.lines": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/arms.py|coverage.union": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/arms.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/backup.py|coverage.probe": 1,
    "src/godot_qa_toolkit/coverage/instrument.py|registry.lines": 1,
    "src/godot_qa_toolkit/measurement/crapbuild.py|risk.contract": 1,
    "src/godot_qa_toolkit/measurement/crapbuild.py|risk.formula": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/diagnose.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/increment.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/increment.py|gherkin.addon": 5,
    "src/godot_qa_toolkit/measurement/increment.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/increment.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|gherkin.suite": 1,
    "src/godot_qa_toolkit/measurement/increment_runner.py|registry.functions": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|gherkin": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|registry.functions": 1,
    "src/godot_qa_toolkit/measurement/instrument.py|registry.manifest": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.evidence": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.runner": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|coverage.union": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|gherkin.run": 1,
    "src/godot_qa_toolkit/measurement/orchestrator.py|gherkin.suite": 2,
    "src/godot_qa_toolkit/measurement/recipe.py|gherkin": 1,
    "src/godot_qa_toolkit/measurement/recipe.py|gherkin.addon": 1,
    "src/godot_qa_toolkit/mutation/caliper_parallel.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/equivalent.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/equivalent.py|attrmap.verdict_source": 1,
    "src/godot_qa_toolkit/mutation/executor_impl.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/executor_impl.py|attrmap.verdict_source": 3,
    "src/godot_qa_toolkit/mutation/merging.py|attrmap.face_events": 1,
    "src/godot_qa_toolkit/mutation/plancheck.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/prefilter.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/planner.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/planner.py|measurement.classify": 1,
    "src/godot_qa_toolkit/mutation/planner.py|registry.functions": 1,
    "src/godot_qa_toolkit/mutation/planning.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/planning.py|registry.functions": 1,
    "src/godot_qa_toolkit/mutation/runhelp.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/truth_select.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/runner.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/runner.py|attrmap.verdict_source": 2,
    "src/godot_qa_toolkit/mutation/runner.py|measurement.baseline": 1,
    "src/godot_qa_toolkit/mutation/runner.py|measurement.orchestrator": 1,
    "src/godot_qa_toolkit/mutation/runner.py|measurement.recipe": 1,
    "src/godot_qa_toolkit/mutation/runner_dryrun.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner_dryrun.py|attrmap.map_source": 1,
    "src/godot_qa_toolkit/mutation/runner_support.py|attrmap": 1,
    "src/godot_qa_toolkit/mutation/runner_support.py|attrmap.verdict_source": 2,
    "src/godot_qa_toolkit/mutation/sitefold.py|registry.lines": 1,
    "src/godot_qa_toolkit/mutation/truth_lines.py|attrmap.map_contract": 1,
    "src/godot_qa_toolkit/mutation/truth_select.py|attrmap.verdict_source": 1,
    "src/godot_qa_toolkit/mutation/truth_select.py|measurement.classify": 1,
    "src/godot_qa_toolkit/registry/functions.py|complexity.gd_ast_oracle": 1,
    "src/godot_qa_toolkit/risk/identity.py|complexity.convert_errors": 1,
    "src/godot_qa_toolkit/risk/identity.py|complexity.sanitizer": 1,
    "src/godot_qa_toolkit/risk/identity.py|registry.functions": 1,
    "src/godot_qa_toolkit/risk/identity.py|registry.manifest": 1,
    "src/godot_qa_toolkit/risk/map_measure.py|coverage.mapping": 1,
    "src/godot_qa_toolkit/risk/map_measure.py|coverage.union": 1,
    "src/godot_qa_toolkit/risk/shadow.py|coverage.runner": 2,
    "src/godot_qa_toolkit/risk/shadow.py|registry.functions": 1,
}

def iter_src_py():
    """(rel, path)：src/ 全树 Python 文件，rel 带 ``src/`` 仓相对前缀。"""
    src = Path(__file__).resolve().parents[2] / "src"
    for p in sorted(src.rglob("*.py")):
        yield "src/" + p.relative_to(src).as_posix(), p


def src_files():
    """[(rel, tree)]：src/ 全树已解析 AST。"""
    return [(rel, ast.parse(p.read_text(encoding="utf-8")))
            for rel, p in iter_src_py()]


def _import_stmts(tree):
    """全部 import 语句（模块级与函数内延迟）。"""
    return (n for n in ast.walk(tree)
            if isinstance(n, (ast.ImportFrom, ast.Import)))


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
    for rel, tree in files:
        if not rel.startswith(_GUTEXEC_DIR):
            continue
        for node in _import_stmts(tree):
            hit = _gutexec_node_hit(rel, node)
            if hit:
                hits.append(hit)
    return hits


def neutral_leaf_offenders(files):
    """D2：中立叶模块零包内依赖（模块级与函数内同查）。"""
    leaves = set(NEUTRAL_LEAVES)
    hits = []
    for rel, tree in files:
        if rel not in leaves:
            continue
        for node in _import_stmts(tree):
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
    """{(源文件, 目标模块 fqn): import 语句数}（跨业务域，全层级）。"""
    counts: dict = {}
    for rel, tree in files:
        if not rel.startswith("src/godot_qa_toolkit/"):
            continue
        if _pkg_of(rel) == "":
            continue  # 顶层模块与入口层不在域集合内（入口层归 L9/L10）
        for node in _import_stmts(tree):
            fqn = _target_fqn(rel, node)
            if fqn is not None:
                key = (rel, fqn)
                counts[key] = counts.get(key, 0) + 1
    return counts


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


def _resolve_full(rel: str, full: str, node, fm: dict) -> "str | None":
    """包级 from-import 单值解析（P0，与 _from_full_targets 同语义）：
    full 是叶子文件直接落；是包则逐绑定名优先真实子模块，全部不命中
    才落包 `__init__`。"""
    if full in fm and not fm[full].endswith("__init__.py"):
        tgt = fm[full]
        return tgt if tgt != rel else None
    for a in node.names:
        sub = f"{full}.{a.name}"
        if sub in fm and fm[sub] != rel:
            return fm[sub]
    init = fm.get(full)
    return init if init and init != rel else None


def _resolve_importfrom(rel: str, node, fm: dict, my_pkg: str
                        ) -> "str | None":
    mod = node.module or ""
    if not node.level:
        if mod.startswith("godot_qa_toolkit"):
            target = mod.split(".", 1)[1] if "." in mod else ""
        else:
            return None
        return fm.get(target)
    if node.level == 1:
        base = my_pkg
    else:
        base = ".".join(my_pkg.split(".")[:-(node.level - 1)]) \
            if my_pkg else None
        if base is None:
            return None
    if mod:
        # level-2（跨到包根）：base 为空时 target 直接用 mod（前导点
        # 形态解析失败是 L6 tidy 前缺陷，与 _file_edges 同口径）。
        # P0：包级 from-import 子模块优先（与文件级 _from_full_targets
        # 同语义），否则落包 __init__。
        full = f"{base}.{mod}" if base else mod
        return _resolve_full(rel, full, node, fm)
    # ``from . import a, b``：逐名解析为子模块；没有命中子模块的名字
    # 不算文件级 import 边。
    for a in node.names:
        cand = f"{base}.{a.name}" if base else a.name
        if cand in fm:
            return fm[cand]
    return fm.get(base) if base else None


def _resolve_target(rel: str, node, fm: dict) -> "str | None":
    """模块级 import 的目标文件 rel；解析不了（标准库/符号名）→ None。"""
    my_parts = rel.split("/")[2:]
    my_pkg = ".".join(my_parts[:-1])
    if isinstance(node, ast.ImportFrom):
        return _resolve_importfrom(rel, node, fm, my_pkg)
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
    非持有模块直调即红；L5 tidy 后三形态全捕，判定在 _map_trigger_bound）。"""
    hits = []
    for rel, tree in files:
        if not rel.startswith("src/godot_qa_toolkit/mutation/") \
                and not rel.startswith("src/godot_qa_toolkit/attrmap/"):
            continue
        if rel == _MAP_TRIGGER_HOLDER:
            continue
        for node in _import_stmts(tree):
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


def _file_level_imports_all(tree):
    """全部 import 语句（含函数内延迟）——文件级依赖图判据。"""
    return [n for n in ast.walk(tree)
            if isinstance(n, (ast.ImportFrom, ast.Import))]


def _from_full_targets(rel: str, full: str, node, fm: dict) -> list:
    """包级 from-import 语义（P0 修正，§SPEC-005）：`from <full> import
    name` —— full 自身是文件（叶子模块）时边落该文件；full 是包时逐
    绑定名优先落真实子模块（`mutation.truth_select` 等），全部绑定名都
    不是子模块才落包 `__init__`（fm 里包名记的就是 __init__ 文件）。
    修正前包级形态一律错落 __init__，丢掉 truth_select/truth_lines 的
    真实边——即 D4 旧扫描 23 vs 25 节点差异的根因。as 别名不影响
    （子模块判定按导入名 a.name，非绑定名）。"""
    if full in fm and not fm[full].endswith("__init__.py"):
        tgt = fm[full]
        return [tgt] if tgt != rel else []
    out = []
    for a in node.names:
        sub = f"{full}.{a.name}"
        if sub in fm:
            tgt = fm[sub]
            if tgt != rel:
                out.append(tgt)
    if not out:
        init = fm.get(full)
        if init and init != rel:
            out.append(init)
    return out


def _from_relative_targets(rel: str, my_pkg: str, node, fm: dict) -> list:
    """level≥1 的 ImportFrom 目标（M2 拆分自 _file_edges）。
    level-2（跨到包根）：base 为空时 target 直接用 mod（前导点形态
    解析失败是返修前 bug）。"""
    if node.level == 1:
        base = my_pkg
    else:
        base = ".".join(my_pkg.split(".")[:-(node.level - 1)]) \
            if my_pkg else None
        if base is None:
            return []
    mod = node.module or ""
    if not mod:
        out = []
        for a in node.names:
            cand = f"{base}.{a.name}"
            if cand in fm:
                tgt = fm[cand]
                if tgt != rel:
                    out.append(tgt)
        if not out:
            init = fm.get(base)
            if init and init != rel:
                out.append(init)
        return out
    full = f"{base}.{mod}" if base else mod
    return _from_full_targets(rel, full, node, fm)


def _from_absolute_targets(rel: str, node, fm: dict) -> list:
    """godot_qa_toolkit 绝对前缀 ImportFrom 的目标（P0：包级形态同
    相对导入走子模块优先解析）。"""
    mod = node.module or ""
    full = mod.split(".", 1)[1] if "." in mod else ""
    if not full:
        return []
    return _from_full_targets(rel, full, node, fm)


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
    """文件级依赖边（含延迟 import 的模块目标；标准库/解析失败不计）。"""
    fm = _file_map(files)
    edges: dict = {}
    for rel, tree in files:
        if rel not in fm.values():
            continue
        my_parts = rel.split("/")[2:]
        my_pkg = ".".join(my_parts[:-1])
        for node in _file_level_imports_all(tree):
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    tgts = _from_relative_targets(rel, my_pkg, node, fm)
                elif (node.module or "").startswith("godot_qa_toolkit"):
                    tgts = _from_absolute_targets(rel, node, fm)
                else:
                    tgts = []
            elif isinstance(node, ast.Import):
                tgts = _import_names_targets(rel, node, fm)
            else:
                tgts = []
            for tgt in tgts:
                edges.setdefault(rel, set()).add(tgt)
    return edges


def file_level_cycle_offenders(files):
    """D4（r5 返修）：文件级全依赖图环检测——覆盖函数内延迟 import。
    判据域 = 环内含 measurement/ → 地图域家族 直接边的环（r5 违规方向：
    measurement 反向依赖地图域/其中立叶）。D3 白名单不构成豁免、不在
    判据内；全部边均为 r5 合法公开接口方向的历史性环（如
    coverage→map_contract，基点已存在）不在本判据域（另立专项）。"""
    edges = _file_edges(files)
    color = {}
    all_cycles = []

    def dfs(u, stack):
        color[u] = 1
        stack.append(u)
        for v in sorted(edges.get(u, ())):
            if color.get(v) == 1:
                i = stack.index(v)
                all_cycles.append(" -> ".join(stack[i:] + [v]))
            elif color.get(v, 0) == 0:
                dfs(v, stack)
        stack.pop()
        color[u] = 2

    for rel, _t in files:
        if color.get(rel, 0) == 0:
            dfs(rel, [])
    offenders = []
    for c in all_cycles:
        segs = c.split(" -> ")
        for a, b in zip(segs, segs[1:]):
            if a.startswith("src/godot_qa_toolkit/measurement/") \
                    and _is_map_domain(b):
                offenders.append(c)
                break
    return offenders


def private_name_cross_domain_offenders(files):
    """D3-M1（终审返修）：跨业务域 import 私有名（单下划线前缀）即红。
    D3 白名单只按 (源文件, 目标模块) 计语句数、不区分绑定名，私有名
    借此全绿（runner 曾借道消费 orchestrator 私有 helper）；本判据按
    导入名钉，域集与 D3 同源（_is_cross/DOMAINS）。gutexec 不在域集——
    其 parse._* 宽分布归 SEE-1772 __all__ 公共面管辖（同登记项）；
    dunder（__all__ 等）不是私有实现面，不判。"""
    hits = []
    for rel, tree in files:
        if not rel.startswith("src/godot_qa_toolkit/"):
            continue
        pkg = _pkg_of(rel)
        if pkg == "":
            continue
        for node in _import_stmts(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            fqn = _target_fqn(rel, node)
            if fqn is None:
                continue
            seg = fqn.split(".")[0]
            if seg not in DOMAINS or seg == pkg:
                continue
            for a in node.names:
                if a.name.startswith("_") \
                        and not a.name.startswith("__"):
                    hits.append(
                        f"{rel} -> {fqn}.{a.name}: 跨域私有名 import"
                        "（D3-M1）——转正具名公共接口后再消费")
    return hits
