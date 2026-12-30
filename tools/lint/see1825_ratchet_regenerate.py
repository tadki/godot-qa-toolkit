#!/usr/bin/env python3
"""§SPEC-050 四条存量棘轮基线统一自动再生成入口。

用法：
  python3 tools/lint/see1825_ratchet_regenerate.py [--allow-increase] [--dry-run] [--only r1|r2|r3|r4]

默认只降/只删陈旧；--allow-increase 才允许写更大的值或新增键。
输出 JSON 报告；rc=0 全部只降或无变化，rc=1 存在被抑制的上升/新增，rc=2 重算失败。
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rewrite_py_dict(path, anchor, new_dict):
    text = path.read_text(encoding="utf-8")
    start = text.index(anchor)
    brace_start = text.index("{", start)
    depth = 0
    for i in range(brace_start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    lit = "{\n"
    for k in sorted(new_dict):
        lit += f'    "{k}": {new_dict[k]},\n'
    lit += "}"
    path.write_text(text[:brace_start] + lit + text[end:], encoding="utf-8")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            got = {k.value: v.value for k, v in zip(node.keys, node.values)
                   if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
            if got == new_dict:
                return
    raise RuntimeError(f"self-verify failed: {path}")


def _regen_r1():
    mod = _load("lint_rules_1772_r", ROOT / "tests/unit/lint_rules_see1772.py")
    pairs = mod.py_line_counts()
    limit = mod.FILE_LINE_LIMIT
    cur = {rel: n for rel, n in pairs if n >= limit}
    path = ROOT / "tests/unit/lint_rules_see1772.py"
    old = dict(mod._FILE_LENGTH_BASELINE)
    return old, cur, path, "_FILE_LENGTH_BASELINE = {"


def _regen_r2():
    mod = _load("lint_rules_1771_r", ROOT / "tests/unit/lint_rules_see1771.py")
    files = mod.src_files()
    cur = mod.cross_domain_counts(files)
    path = ROOT / "tests/unit/lint_rules_see1771.py"
    old = dict(mod._CROSS_DOMAIN_BASELINE)
    return old, cur, path, "_CROSS_DOMAIN_BASELINE: dict = {"


def _regen_r3():
    cap_path = ROOT / "tools/lint/see1819_cap.py"
    cap = _load("see1819_cap_r", cap_path)
    cur = cap._collect_counts()
    if cur is None:
        raise RuntimeError("pytest collection failed")
    path = ROOT / "tests/test_count_baseline_see1819.txt"
    old = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        parts = ln.strip().split(None, 1)
        if len(parts) == 2:
            old[parts[1]] = int(parts[0])
    return old, cur, path, None


def _regen_r4():
    seam = _load("seam_r", ROOT / "tests/unit/lint_rules_see1773_seam.py")
    files = seam.tests_files()
    cur = seam.seam_reference_counts(files)
    path = ROOT / "tests/unit/seam_baseline_see1773.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    old = doc.get("baseline", {})
    return old, cur, path, None


REGISTRARS = {"r1": _regen_r1, "r2": _regen_r2, "r3": _regen_r3, "r4": _regen_r4}


def merge(old, cur, allow_increase):
    removed, lowered, raised, suppressed = [], [], [], []
    merged = dict(old)
    for k in sorted(set(old) | set(cur)):
        cv = cur.get(k, 0)
        ov = old.get(k, 0)
        if k not in cur or cv == 0:
            if k in old:
                removed.append(k)
                merged.pop(k, None)
            continue
        if k not in old:
            if allow_increase:
                merged[k] = cv
                raised.append(k)
            else:
                suppressed.append(k)
            continue
        if cv <= ov:
            if cv < ov:
                lowered.append(k)
            merged[k] = cv
        else:
            if allow_increase:
                merged[k] = cv
                raised.append(k)
            else:
                suppressed.append(k)
    return merged, {"removed": removed, "lowered": lowered,
                    "raised": raised, "suppressed": suppressed}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--allow-increase", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", choices=["r1", "r2", "r3", "r4"], default=None)
    args = ap.parse_args(argv)

    keys = [args.only] if args.only else ["r1", "r2", "r3", "r4"]
    report: dict = {"mode": "allow-increase" if args.allow_increase else "default",
                    "dry_run": args.dry_run, "ratchets": {}}
    exit_code = 0

    for key in keys:
        try:
            old, cur, path, anchor = REGISTRARS[key]()
        except Exception as exc:
            report["ratchets"][key] = {"error": str(exc)}
            exit_code = 2
            continue
        merged, summary = merge(old, cur, args.allow_increase)
        if summary["raised"] or summary.get("suppressed"):
            if summary.get("suppressed") and not args.allow_increase:
                exit_code = max(exit_code, 1)
        if not args.dry_run:
            if key in ("r1", "r2") and anchor:
                _rewrite_py_dict(path, anchor, merged)
            elif key == "r3":
                lines = [f"{cap} {rel}" for rel, cap in sorted(merged.items(), key=lambda x: x[1])]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            elif key == "r4":
                path.write_text(json.dumps(
                    {"baseline": dict(sorted(merged.items()))},
                    ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report["ratchets"][key] = {
            "file": str(path), "old_n": len(old), "cur_n": len(cur),
            "new_n": len(merged), **summary}

    report["totals"] = {
        k: sum(r.get(k, 0) for r in report["ratchets"].values())
        for k in ("removed", "lowered", "raised", "suppressed")}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
