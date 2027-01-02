"""RP-G1～G3 跑法收敛 AST 规则（纯标准库，零生产 import）。

输入为 `(rel, ast_tree)` 列表；`allowlist` 为 `{(rel, symbol): expected_count}`
精确过渡豁免表。业务文件 = `src/godot_qa_toolkit/` 下除 `gutexec/` 与
`runplan/` 之外的模块（跑法调度在 `runplan`、执行机制在 `gutexec`）。
"""

from __future__ import annotations

import ast

BUSINESS_PREFIX = "src/godot_qa_toolkit/"
EXEMPT_DIRS = ("src/godot_qa_toolkit/gutexec/", "src/godot_qa_toolkit/runplan/")

G1_CALLS = frozenset({
    "run_once", "_run_one_gut", "_spawn_headless_once",
    "open_session", "run_legs", "run_leg",
})
G2_CALLS = frozenset({"ThreadPoolExecutor", "ProcessPoolExecutor"})
G2_PERF = frozenset({"thread_fanout", "plain_thread_pool"})
G3_FLAGS = ("-gdir=", "-gtest=", "-gselect=")


def is_business(rel: str) -> bool:
    return rel.startswith(BUSINESS_PREFIX) and not rel.startswith(EXEMPT_DIRS)


def _aliases(tree: ast.AST) -> dict[str, str]:
    """from X import name as alias / import X.Y as alias / name = X.attr。"""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            for a in node.names:
                if a.name != "*":
                    out[a.asname or a.name] = f"{base}.{a.name}" if base else a.name
        elif isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute):
            src = ast.unparse(node.value)
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = src
    return out


def _resolve_name(node: ast.AST, aliases: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    return ast.unparse(node)


def _iter_hits(files, rule: str) -> list[str]:
    hits: list[str] = []
    for rel, tree in files:
        if not is_business(rel):
            continue
        aliases = _aliases(tree)
        for node in ast.walk(tree):
            if rule == "G1" and isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name):
                    resolved = aliases.get(fn.id, fn.id)
                    if resolved.rsplit(".", 1)[-1] in G1_CALLS:
                        hits.append(f"{rel}:{node.lineno}:{resolved}")
                elif isinstance(fn, ast.Attribute) and fn.attr in G1_CALLS:
                    fqn = _resolve_name(fn.value, aliases)
                    if "WorkerSession" in fqn or fn.attr in G1_CALLS - {"run_leg"} \
                            or "cold" in fqn or "exec_slot" in fqn:
                        hits.append(f"{rel}:{node.lineno}:{fqn}.{fn.attr}")
            elif rule == "G2" and isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Name) and fn.id in G2_CALLS:
                    hits.append(f"{rel}:{node.lineno}:{fn.id}")
                elif isinstance(fn, ast.Attribute) and fn.attr in G2_PERF:
                    fqn = _resolve_name(fn.value, aliases)
                    hits.append(f"{rel}:{node.lineno}:{fqn}.{fn.attr}")
            elif rule == "G3":
                if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and any(f in node.value for f in G3_FLAGS):
                    hits.append(f"{rel}:{node.lineno}:argv_literal")
                elif isinstance(node, ast.JoinedStr) and node.values \
                        and isinstance(node.values[0], ast.Constant) \
                        and isinstance(node.values[0].value, str) \
                        and any(f in node.values[0].value for f in G3_FLAGS):
                    hits.append(f"{rel}:{node.lineno}:argv_fstring")
                elif isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "raw_gut_args":
                            hits.append(f"{rel}:{node.lineno}:raw_gut_args")
    return sorted(hits)


def rp_g1_call_offenders(files, allowlist=None) -> list[str]:
    return _check("G1", _iter_hits(files, "G1"), allowlist or {})


def rp_g2_pool_offenders(files, allowlist=None) -> list[str]:
    return _check("G2", _iter_hits(files, "G2"), allowlist or {})


def rp_g3_argv_offenders(files, allowlist=None) -> list[str]:
    return _check("G3", _iter_hits(files, "G3"), allowlist or {})


def _check(rule: str, hits: list[str], allowlist: dict) -> list[str]:
    counts: dict[tuple[str, str], int] = {}
    for h in hits:
        rel, _ln, symbol = h.rsplit(":", 2)
        key = (rule, rel, symbol)
        counts[key] = counts.get(key, 0) + 1
    problems: list[str] = []
    for (r, rel, sym), n in sorted(counts.items()):
        bound = allowlist.get((rel, f"{r}:{sym}"))
        if bound is None:
            problems.append(f"{rule} 非白名单命中 {rel}::{sym} x{n}")
        elif n > bound:
            problems.append(f"{rule} 豁免上升 {rel}::{sym} {bound}→{n}")
    for (rel, key), bound in sorted(allowlist.items()):
        if not key.startswith(rule + ":"):
            continue
        cur = counts.get((rule, rel, key.split(":", 1)[1]), 0)
        if cur != bound:
            problems.append(f"{rule} 豁免精确计数不符 {rel}::{key} 期望{bound} 实得{cur}")
    return problems
