#!/usr/bin/env python3
"""§SPEC-052 根级门：读仓测试缓存处置二选一、哨兵护栏、未登记机器发现与零手抄计数。

纯 Python 在 Bazel runfiles 内执行（零 bazel 子进程）：
1. 每个机器识别的读仓测试目标要么在规则 ``deps``/``data`` 里声明 ``cat_*`` 类别输入，
   要么带 ``external`` 标签（``audit_declarations`` 对二者之外的读仓目标判违规）；
2. 扫描入口哨兵护栏：共享扫描器源码含 ``require_tree_*`` 调用，且护栏函数自身负控必抛错；
3. 未登记读仓测试由机器检查发现（``synthetic_audit_selftest`` 无标记判红负控 + 台账负控）；
4. 生成器输出新鲜且声明表不含手抄整数计数、不以测试目标 label 为键。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
import sys


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _repo_root() -> Path:
    rf = os.environ.get("RUNFILES_DIR") or os.environ.get("TEST_SRCDIR")
    if rf and (Path(rf) / "_main").is_dir():
        return Path(rf) / "_main"
    return Path(__file__).resolve().parents[2]


def _lint_rules_files(root: Path) -> list[Path]:
    names = [
        "lint_rules_see1658_s8.py", "lint_rules_see1771.py", "lint_rules_see1772.py",
        "lint_rules_see1773.py", "lint_rules_see1773_seam.py", "lint_rules_see1796.py",
        "lint_rules_see1658.py",
    ]
    return [root / "tests/unit" / n for n in names]


def _has_guard_call(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            nm = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if nm in ("require_tree_sentinels", "require_tree_dir_has_sentinels"):
                return True
    return False


def _cat_specs_ast_facts(root: Path) -> dict:
    p = root / "bazel" / "repo_pkg_filegroups.bzl"
    tree = ast.parse(p.read_text(encoding="utf-8"))
    ints = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, int)]
    keys = []
    for n in tree.body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "CAT_SPECS":
            keys = [e.value for e in n.value.keys if isinstance(e, ast.Constant)]
    label_like = [k for k in keys if ":" in k or k.startswith("//") or "test_" in k]
    return {"int_literals": len(ints), "label_like_keys": label_like, "keys": keys}


def evaluate(root: Path) -> dict:
    aud = _load(root / "tools/lint/scan_input_decl_audit.py", "gate_scan_input_decl_audit")
    gen = _load(root / "tools/lint/gen_repo_filegroups.py", "gate_gen_repo_filegroups")
    lg = _load(root / "tests/support/lint_tree_guard.py", "gate_lint_tree_guard")

    audit = aud.audit_declarations(root)
    route_counts = {"category_input": 0, "external": 0, "other": 0}  # pin: implementation-behavior: route_counts 汇总三类路由计数初始值均为 0 项
    external_labels = []
    for e in audit["checked"]:
        r = e["route"]
        route_counts[r if r in route_counts else "other"] += 1
        if r == "external":
            external_labels.append(e["target"])

    sentinel_files_ok = all(p.is_file() and _has_guard_call(p) for p in _lint_rules_files(root))
    probe_list = ["placeholder_item"]
    pos_ok = lg.require_tree_sentinels(probe_list, ["placeholder_item"]) is probe_list
    neg_raised = False
    try:
        lg.require_tree_sentinels([], ["sentinel_that_must_exist.py"])
    except AssertionError:
        neg_raised = True
    anc = aud.synthetic_audit_selftest()
    lnc = aud.ledger_negative_selftest()
    stale = gen.check_stale(root)
    facts = _cat_specs_ast_facts(root)

    checks = {
        "audit_zero_violations": audit["ok"] and not audit["violations"],
        "two_routes_only": route_counts["other"] == 0 and
                           route_counts["category_input"] + route_counts["external"] == len(audit["checked"]),
        "sentinel_guards_wired_and_discriminating": sentinel_files_ok and pos_ok and neg_raised,
        "unregistered_reader_machine_red": anc["ok"] and anc["unmarked_red"],
        "ledger_consistency_selftests_red": lnc["ok"],
        "generator_fresh_in_runfiles": stale == [],
        "no_hand_counts_in_declarations": facts["int_literals"] == 0 and not facts["label_like_keys"],
    }
    return {"ok": all(checks.values()), "checks": checks, "route_counts": route_counts,
            "external_targets": sorted(external_labels), "stale": stale[:5],
            "audit_violations_sample": audit["violations"][:5], "cat_keys": sorted(facts["keys"])}


def main() -> int:
    root = _repo_root()
    rep = evaluate(root)
    print("SCAN_INPUTS_DECLARED_REPORT " + json.dumps(rep, ensure_ascii=False))
    if not rep["ok"]:
        print("SCAN_INPUTS_DECLARED_FAIL " + json.dumps(rep["checks"], ensure_ascii=False))
        return 1
    print("SCAN_INPUTS_DECLARED_PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
