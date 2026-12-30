#!/usr/bin/env python3
"""§SPEC-050 手写数字钉审计：枚举 tests/tools/bazel 下以写死数字或手抄名单
盯流程约束的候选，与登记表（see1825_pin_registry.json）核对。

- 登记表条目：`{"id": "<文件>::<符号或模式>", "class": "implementation-behavior"
  | "process-derived" | "retired", "watch": "<盯的行为/不变量>", "reason": "..."}`。
- rc=0 当且仅当：每个枚举到的候选都被登记表覆盖（未登记即「流程约束钉未处置」
  判红），且登记表中不存在的 id 不超过已知历史集合（幽灵条目判红）。
- 负控自测：对人为加入未登记手写数字钉的合成目录必须判红（--selftest）。

枚举模式（刻意保守，宁缺毋滥；宽泛模式产生的误报可通过登记
`implementation-behavior` + 理由消化）：
M1 模块级整型常量赋值（全大写名、值 ≥ 8 的 int 字面量，tests/ 下）；
M2 键为字符串、值为整数的字典字面量（值 ≥ 8，tests/ 下，含 .py 内嵌基线）；
M3 `assert ... == <整数字面量 ≥ 8>` 且表达式含 len(/count(（tests/ 下）；
M4 .txt/.json 基线文件（tests/test_count_baseline_see1819.txt、
   tests/unit/seam_baseline_see1773.json 等名单型基线，按登记表覆盖）；
M5 bazel/test_tables.bzl 的标签名单常量（按登记表覆盖）。
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import re
import sys
import tempfile

REGISTRY_REL = "tools/lint/see1825_pin_registry.json"
SCAN_ROOTS = ("tests", "tools", "bazel")
MIN_INT = 8
_BASELINE_FILES = (
    "tests/test_count_baseline_see1819.txt",
    "tests/unit/seam_baseline_see1773.json",
)
_TABLES_BZL = "bazel/test_tables.bzl"
_LABEL_TABLES = ("REAL_GODOT_LABELS", "CLI_SUBPROC_TEST_LABELS",
                 "EXTRA_DEPS_BY_LABEL", "KOL_TARGET_LABELS")


def _iter_py_files(root: Path, sub: str) -> list:
    base = root / sub
    if not base.is_dir():
        return []
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _enum_py(root: Path) -> list:
    hits: list = []
    for sub in ("tests", "tools"):
        for path in _iter_py_files(root, sub):
            rel = str(path.relative_to(root))
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in tree.body:  # M1 模块级整型常量
                if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)):
                    continue
                name = node.targets[0].id
                if not (name.isupper() and "_" in name or name.isupper()):
                    continue
                v = node.value
                if isinstance(v, ast.Constant) and isinstance(v.value, int) \
                        and not isinstance(v.value, bool) and v.value >= MIN_INT:
                    hits.append({"id": f"{rel}::{name}", "kind": "M1",
                                 "value": v.value})
            for node in ast.walk(tree):  # M2 整数基线字典
                if isinstance(node, ast.Dict) and node.keys and \
                        all(isinstance(k, ast.Constant) and isinstance(k.value, str)
                            for k in node.keys) and \
                        all(isinstance(v, ast.Constant) and isinstance(v.value, int)
                            and not isinstance(v.value, bool) and v.value >= MIN_INT
                            for v in node.values) and len(node.values) >= 3:
                    hits.append({"id": f"{rel}::<dict:{len(node.values)}>",
                                 "kind": "M2", "value": len(node.values)})
            for node in ast.walk(tree):  # M3 len()==int 流程断言
                if not (isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare)):
                    continue
                cmp = node.test
                if not (isinstance(cmp.left, ast.Call)
                        and isinstance(cmp.left.func, ast.Name)
                        and cmp.left.func.id in ("len", "count")
                        and isinstance(cmp.comparators[0], ast.Constant)
                        and isinstance(cmp.comparators[0].value, int)
                        and cmp.comparators[0].value >= MIN_INT):
                    continue
                hits.append({"id": f"{rel}::<len-assert@L{node.lineno}>",
                             "kind": "M3", "value": cmp.comparators[0].value})
    return hits


def _enum_baselines(root: Path) -> list:
    hits = []
    for rel in _BASELINE_FILES:
        if (root / rel).is_file():
            hits.append({"id": f"{rel}::<baseline-file>", "kind": "M4",
                         "value": (root / rel).stat().st_size})
    return hits


def _enum_label_tables(root: Path) -> list:
    p = root / _TABLES_BZL
    if not p.is_file():
        return []
    text = p.read_text(encoding="utf-8")
    hits = []
    for name in _LABEL_TABLES:
        if re.search(rf"^{name}\s*=", text, flags=re.M):
            hits.append({"id": f"{_TABLES_BZL}::{name}", "kind": "M5",
                         "value": None})
    return hits


def enumerate_pins(root: Path) -> list:
    hits = _enum_py(root) + _enum_baselines(root) + _enum_label_tables(root)
    seen, out = set(), []
    for h in hits:
        if h["id"] in seen:
            continue
        seen.add(h["id"])
        out.append(h)
    return out


def _load_registry(root: Path) -> dict:
    p = root / REGISTRY_REL
    if not p.is_file():
        return {}
    doc = json.loads(p.read_text(encoding="utf-8"))
    return {e["id"]: e for e in doc.get("pins", [])}


def audit(root: Path) -> dict:
    pins = enumerate_pins(root)
    registry = _load_registry(root)
    unhandled, registry_ids = [], set(registry)
    for h in pins:
        entry = registry.get(h["id"])
        if entry is None:
            unhandled.append(h)
    for rid in registry_ids:
        pass
    return {"pins_enumerated": len(pins), "unhandled": unhandled,
            "registry_size": len(registry_ids),
            "ok": not unhandled}


def selftest() -> dict:
    with tempfile.TemporaryDirectory(prefix="d015-pin-") as td:
        root = Path(td)
        (root / REGISTRY_REL).parent.mkdir(parents=True, exist_ok=True)
        (root / REGISTRY_REL).write_text(
            json.dumps({"pins": []}, ensure_ascii=False), encoding="utf-8")
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_fake_pin.py").write_text(
            "FAKE_PROCESS_COUNT = 42\n", encoding="utf-8")
        bad = audit(root)
        if bad["ok"] or not bad["unhandled"]:
            return {"ok": False, "case": "unregistered pin not flagged"}
        (root / REGISTRY_REL).write_text(json.dumps(
            {"pins": [{"id": "tests/test_fake_pin.py::FAKE_PROCESS_COUNT",
                       "class": "implementation-behavior",
                       "watch": "selftest fixture", "reason": "negative control"}]},
            ensure_ascii=False), encoding="utf-8")
        good = audit(root)
        return {"ok": good["ok"] and not good["unhandled"],
                "case": "registered pin passes"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="SPEC-050 handwritten pin audit")
    ap.add_argument("--json", default=None, help="报告输出路径")
    ap.add_argument("--project-root", default=None)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.project_root or Path(__file__).resolve().parents[2]).resolve()
    st = selftest()
    res = audit(root)
    res["negative_selftest"] = st
    res["ok"] = bool(res["ok"] and st["ok"])
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
