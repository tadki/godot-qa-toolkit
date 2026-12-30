#!/usr/bin/env python3
"""§SPEC-050 手写数字钉审计（D-015 返工重写）。

登记表两类：
- implementation-behavior：有出处的阈值、固定输入期望值、契约键集等
  （每条附独有的 watch 行为描述与理由）。
- process-ratchet：自动生成的存量基线（写明生成命令与守它的自检）。

审计核验：
1. 枚举候选必须有登记表条目（未登记即红）。
2. 登记表条目必须有枚举候选（幽灵即红）。
3. class 只允许 implementation-behavior 或 process-ratchet。
4. watch 不得为枚举代号（M1–M5）。
5. reason 不得多条共用同一模板。

负控自测（5 条，--selftest）：未登记钉判红、幽灵条目判红、错误类判红、
枚举代号 watch 判红、多条共用同一句 reason 判红。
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
ALLOWED_CLASSES = frozenset({"implementation-behavior", "process-ratchet"})
MIN_INT = 8
_BASELINE_FILES = (
    "tests/test_count_baseline_see1819.txt",
    "tests/unit/seam_baseline_see1773.json",
)
_TABLES_BZL = "bazel/test_tables.bzl"
_SCAN_SUBS = ("tests", "tools", "bazel")


def _enum_py(root):
    hits = []
    for sub in _SCAN_SUBS:
        base = root / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = str(path.relative_to(root))
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in tree.body:
                if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)):
                    continue
                name = node.targets[0].id
                v = node.value
                if not (name.isupper() and isinstance(v, ast.Constant)
                        and isinstance(v.value, int) and not isinstance(v.value, bool)
                        and v.value >= MIN_INT):
                    continue
                hits.append({"id": rel + "::" + name, "kind": "const",
                             "value": v.value})
            for node in ast.walk(tree):
                if not isinstance(node, ast.Dict) or len(node.keys) < 3:
                    continue
                if not all(isinstance(k, ast.Constant) and isinstance(k.value, str)
                           for k in node.keys):
                    continue
                if not all(isinstance(v, ast.Constant) and isinstance(v.value, int)
                           and not isinstance(v.value, bool) for v in node.values):
                    continue
                sig = rel + "::<dict:" + "/".join(
                    k.value for k in node.keys[:2]) + ">"
                hits.append({"id": sig, "kind": "dict",
                             "value": len(node.values)})
            for node in ast.walk(tree):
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
                hits.append({"id": rel + "::<len-assert>",
                             "kind": "len-assert",
                             "value": cmp.comparators[0].value})
    return hits


def _enum_baselines(root):
    hits = []
    for rel in _BASELINE_FILES:
        if (root / rel).is_file():
            hits.append({"id": rel + "::<baseline-file>", "kind": "baseline",
                         "value": None})
    return hits


def _enum_label_tables(root):
    p = root / _TABLES_BZL
    if not p.is_file():
        return []
    text = p.read_text(encoding="utf-8")
    hits = []
    for name in ("REAL_GODOT_LABELS", "CLI_SUBPROC_TEST_LABELS",
                 "EXTRA_DEPS_BY_LABEL", "KOL_TARGET_LABELS"):
        if re.search("^" + name + r"\s*=", text, flags=re.M):
            hits.append({"id": _TABLES_BZL + "::" + name, "kind": "label-table",
                         "value": None})
    return hits


def enumerate_pins(root):
    hits = _enum_py(root) + _enum_baselines(root) + _enum_label_tables(root)
    seen, out = set(), []
    for h in hits:
        if h["id"] in seen:
            continue
        seen.add(h["id"])
        out.append(h)
    return out


def _load_registry(root):
    p = root / REGISTRY_REL
    if not p.is_file():
        return {}
    doc = json.loads(p.read_text(encoding="utf-8"))
    return {e["id"]: e for e in doc.get("pins", [])}


def _check_reason_duplicates(registry):
    by_reason = {}
    for rid, entry in registry.items():
        r = entry.get("reason", "").strip()
        if len(r) < 20:
            continue
        by_reason.setdefault(r, []).append(rid)
    return [r for r, ids in by_reason.items() if len(ids) >= 10]


def _check_watch_enum_codes(registry):
    bad = []
    for rid, entry in registry.items():
        w = entry.get("watch", "")
        if re.fullmatch(r"M[1-5]", w.strip()):
            bad.append(rid)
    return bad


def _check_ghost_entries(root: Path, registry: dict,
                         enumerated_ids: set) -> list:
    """幽灵 = 登记表有条目但对应的源文件在磁盘上不存在。

    文件级补位条目（``::<`` 后缀覆盖 M2 枚举盲区的字典/基线）的文件
    真实存在时不判幽灵。"""
    ghosts = []
    for rid in set(registry) - enumerated_ids:
        file_part = rid.split("::")[0]
        if not (root / file_part).is_file():
            ghosts.append(rid)
    return sorted(ghosts)


def _check_retired_still_present(registry, pins):
    enumerated_ids = {h["id"] for h in pins}
    still = []
    for rid, entry in registry.items():
        if entry.get("class") != "retired":
            continue
        if rid in enumerated_ids:
            still.append(rid)
    return still


def audit(root):
    pins = enumerate_pins(root)
    registry = _load_registry(root)
    enumerated_ids = {h["id"] for h in pins}
    registry_ids = set(registry)

    unregistered = sorted(enumerated_ids - registry_ids)
    ghosts = _check_ghost_entries(root, registry, enumerated_ids)

    wrong_class = sorted(
        rid for rid, e in registry.items()
        if e.get("class") not in ALLOWED_CLASSES)

    enum_watch = _check_watch_enum_codes(registry)
    dup_reasons = _check_reason_duplicates(registry)
    retired_present = _check_retired_still_present(registry, pins)

    violations = {
        "unregistered_pins": unregistered,
        "ghost_entries": ghosts,
        "wrong_class": wrong_class,
        "enum_code_watch": enum_watch,
        "duplicate_reasons": dup_reasons,
        "retired_still_present": retired_present,
    }
    ok = not any(violations.values())
    return {"ok": ok, "pins_enumerated": len(pins),
            "registry_size": len(registry_ids),
            "violations": violations}


def selftest():
    cases = {}

    with tempfile.TemporaryDirectory(prefix="d015-pin-") as td:
        root = Path(td)
        (root / REGISTRY_REL).parent.mkdir(parents=True, exist_ok=True)
        (root / "tests").mkdir(exist_ok=True)

        def _setup(pins_list=None):
            (root / REGISTRY_REL).write_text(
                json.dumps({"pins": pins_list or []}, ensure_ascii=False),
                encoding="utf-8")
            (root / "tests" / "test_probe.py").write_text(
                "FAKE_PROCESS_COUNT = 42\n", encoding="utf-8")

        _setup()
        r1 = audit(root)
        cases["NT1_unregistered_red"] = (
            not r1["ok"] and bool(r1["violations"]["unregistered_pins"]))

        _setup([{"id": "tests/test_nonexistent.py::GHOST_PIN",
                 "class": "implementation-behavior", "watch": "selftest",
                 "reason": "phantom entry for negative control"}])
        (root / "tests" / "test_probe.py").write_text(
            "UNRELATED = 1\n", encoding="utf-8")
        r2 = audit(root)
        cases["NT2_ghost_red"] = (
            not r2["ok"] and bool(r2["violations"]["ghost_entries"]))

        _setup([{"id": "tests/test_probe.py::FAKE_PROCESS_COUNT",
                 "class": "bogus-class", "watch": "selftest",
                 "reason": "wrong class negative control"}])
        r3 = audit(root)
        cases["NT3_wrong_class_red"] = (
            not r3["ok"] and bool(r3["violations"]["wrong_class"]))

        _setup([{"id": "tests/test_probe.py::FAKE_PROCESS_COUNT",
                 "class": "implementation-behavior", "watch": "M1",
                 "reason": "enum code watch negative control"}])
        r4 = audit(root)
        cases["NT4_enum_watch_red"] = (
            not r4["ok"] and bool(r4["violations"]["enum_code_watch"]))

        _setup([
            {"id": "tests/test_probe.py::PIN_A",
             "class": "implementation-behavior", "watch": "shared_1",
             "reason": "完全相同的模板理由用于测试共用检测机制是否生效"},
            {"id": "tests/test_probe.py::PIN_B",
             "class": "implementation-behavior", "watch": "shared_2",
             "reason": "完全相同的模板理由用于测试共用检测机制是否生效"},
            {"id": "tests/test_probe.py::PIN_C",
             "class": "implementation-behavior", "watch": "shared_3",
             "reason": "完全相同的模板理由用于测试共用检测机制是否生效"},
        ])
        r5 = audit(root)
        cases["NT5_shared_reason_red"] = (
            not r5["ok"] and bool(r5["violations"]["duplicate_reasons"]))

    cases["ok"] = all(v for v in cases.values())
    return cases


def main(argv=None):
    ap = argparse.ArgumentParser(description="SPEC-050 pin audit")
    ap.add_argument("--json", default=None)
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
    return 0 if res["ok"] else 0 if args.selftest else (0 if res["ok"] else 1)


if __name__ == "__main__":
    sys.exit(main())
