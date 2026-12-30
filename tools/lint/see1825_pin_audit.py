#!/usr/bin/env python3
"""§SPEC-050 / §SPEC-059 手写数字钉审计（就地注解版，无集中登记表）。

登记约定（写在钉自己的源码行尾，不设任何集中登记文件）：

    <钉所在的那一行源码>  # pin: <类别>: <这一条钉自己的理由>

- 类别只有两种：`implementation-behavior`（实现行为钉：固定输入期望值、有出处的阈值）；
  `process-ratchet`（仅限四条生成器棘轮基线）。
- 审计怎么认：按行号把被枚举的钉与该行的 `# pin:` 注解一一配对（按列顺序消费该行注解）。
  1) 枚举到但该行没有未消费注解 → 「未登记」红（同文件第二个同类钉同样算一条，绝不合并）。
  2) 理由 <12 字、是枚举类型名/占位词、或不含本文件标识符/数字 → 「理由无效」红。
  3) 去掉标识符、数字、标点后句干相同且被 >3 条共用 → 判红（句尾拼标识无效）。
  4) 注解写在非钉行或同一条注解没被任何钉消费 → 孤儿注解（幽灵/退役残留登记）判红。
  5) 四条棘轮基线锚点必须标 `process-ratchet`，其余钉标 `process-ratchet` 判类别错误。
  6) 审计以只读方式调用生成器重算四条基线并与基线文件逐项比对，不一致判红并给出重算命令。

全量盘点清单由审计直接输出（`inventory` 字段、`--inventory-md` 或自动随 `--json` 落盘的
`.inventory.md`），含每条钉的位置、类别、理由，不另写手抄台账。
"""
from __future__ import annotations

import argparse
import ast
import builtins
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import tokenize

ALLOWED_CLASSES = ("implementation-behavior", "process-ratchet")
MIN_INT = 8  # pin: implementation-behavior: MIN_INT 审计枚举小整数门槛 8 避免枚举布尔零一
SCAN_SUBS = ("tests", "tools", "bazel")

TABLE_REL_FILES = ("bazel/test_tables.bzl", "bazel/defs.bzl")

# 四条棘轮基线的「锚点」：写在装载/定义它们的那一行源码（新增/删除只动这一处）
RATCHET_ANCHORS = {
    "r1_file_length": ("tests/unit/lint_rules_see1772.py", "_FILE_LENGTH_BASELINE"),
    "r2_cross_domain": ("tests/unit/lint_rules_see1771.py", "_CROSS_DOMAIN_BASELINE"),
    "r3_test_count": ("tools/lint/see1819_cap_rule.py", "BASELINE_RELPATH"),
    "r4_seam": ("tests/unit/lint_rules_see1773_seam.py", "_BASELINE_JSON"),
}
_ANCHOR_LOOKUP = {(rel, name): k for k, (rel, name) in RATCHET_ANCHORS.items()}
_RATCHET_DICT_ANCHORS = {
    (RATCHET_ANCHORS["r1_file_length"][0], "_FILE_LENGTH_BASELINE"),
    (RATCHET_ANCHORS["r2_cross_domain"][0], "_CROSS_DOMAIN_BASELINE"),
}

ANNOTATION_RE = re.compile(r"#\s*pin:\s*([A-Za-z0-9_-]+)\s*:\s*([^#]*)")

KEYWORDS = frozenset(__import__("keyword").kwlist)
BUILTIN_NAMES = frozenset(dir(builtins))

PLACEHOLDER_COMPACT = frozenset({
    "implementationbehavior", "processratchet", "const", "dict", "lenassert",
    "baseline", "labeltable", "m1", "m2", "m3", "m4", "m5",
    "钉", "计数", "计数钉", "常量", "常量钉", "断言", "字典", "基线",
    "占位", "占位符", "placeholder", "tbd", "pin",
})
PLACEHOLDER_RESIDUE_CJK = frozenset({
    "钉", "计数", "计数钉", "常量", "常量钉", "断言", "字典", "基线",
    "占位", "占位符", "个数", "数值", "值", "阈值", "长度", "数量", "参数",
})


# ── 工具：正则、句干、标识符集合 ─────────────────────────────────────

def _skeleton(reason: str) -> str:
    s = re.sub(r"[A-Za-z0-9_]+", "", reason)
    return re.sub(r"[\W_]+", "", s)


def _file_identifiers(rel: str, source: str) -> set:
    ids = set()
    if rel.endswith(".py"):
        try:
            tree = ast.parse(source)
        except SyntaxError:
            tree = None
        if tree is not None:
            for n in ast.walk(tree):
                if isinstance(n, ast.Name):
                    ids.add(n.id)
                elif isinstance(n, ast.Attribute):
                    ids.add(n.attr)
                elif isinstance(n, ast.arg):
                    ids.add(n.arg)
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    ids.add(n.name)
    else:
        ids.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", source))
    return {i for i in ids if len(i) >= 3 and i not in KEYWORDS and i not in BUILTIN_NAMES}


def _file_numbers(source: str) -> set:
    return set(re.findall(r"\b\d+\b", source))


def validate_reason(reason: str, file_ids: set, file_nums: set) -> list:
    problems = []
    r = reason.strip()
    if len(r) < 12:
        problems.append("too_short")
    compact = re.sub(r"[^0-9A-Za-z一-鿿]", "", r).lower()
    if compact in PLACEHOLDER_COMPACT:
        problems.append("enum_or_placeholder")
    else:
        res_cjk = re.sub(r"[^一-鿿]", "", re.sub(r"[A-Za-z0-9_]+", "", r))
        if res_cjk and res_cjk in PLACEHOLDER_RESIDUE_CJK:
            problems.append("enum_or_placeholder")
    ids = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", r))
    nums = set(re.findall(r"\d+", r))
    if not (ids & file_ids) and not (nums & file_nums):
        problems.append("no_file_identifier_or_number")
    return problems


# ── 注解提取（Python 用 tokenize 精确找注释 token，避免字符串里误判） ──

def _extract_annotations_py(text: str) -> dict:
    """返回 {行号: [(category, reason), ...]}（按出现列序）。"""
    out = {}
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type != tokenize.COMMENT:
                continue
            txt = tok.string
            for m in ANNOTATION_RE.finditer(txt):
                out.setdefault(tok.start[0], []).append(
                    (m.group(1), m.group(2).strip()))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return _extract_annotations_lines(text)
    return out


def _extract_annotations_lines(text: str) -> dict:
    out = {}
    for i, ln in enumerate(text.splitlines(), 1):
        pos = ln.find("#")
        if pos < 0:
            continue
        for m in ANNOTATION_RE.finditer(ln[pos:]):
            out.setdefault(i, []).append((m.group(1), m.group(2).strip()))
    return out


# ── 枚举（按节点出现，绝不按签名去重） ───────────────────────────────

def _iter_source_files(root: Path) -> list:
    files = []
    for sub in SCAN_SUBS:
        base = root / sub
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if "__pycache__" in p.parts or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if p.suffix == ".py":
                files.append((rel, p))
            elif p.suffix == ".bzl" and sub == "bazel":
                files.append((rel, p))
    return files


def enumerate_pins(root: Path) -> list:
    """枚举全部候选，每个物理钉一条（含位置 line、kind、symbol 与所在行号）。"""
    pins = []
    for rel, p in _iter_source_files(root):
        if p.suffix == ".bzl":
            if rel not in TABLE_REL_FILES:
                # bazel/ 下其它 .bzl 的顶层大写名单同样枚举
                pass
            text = p.read_text(encoding="utf-8")
            # 生成器产出且由 check_stale 保鲜的文件不算手抄名单（如 CAT_SPECS、派生的 REAL_GODOT_LABELS）
            if text.startswith("# GENERATED by tools/lint/gen_repo_filegroups.py"):
                continue
            for i, ln in enumerate(text.splitlines(), 1):
                if ln.lstrip().startswith("#"):
                    continue
                m = re.match(r"^([A-Z][A-Z0-9_]*)\s*=\s*(\[|\{)", ln)
                if m:
                    pins.append({
                        "position": f"{rel}:{i}", "file": rel, "line": i,
                        "kind": "label-table", "symbol": m.group(1),
                        "label_table": True,
                    })
            continue

        text = p.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)):
                continue
            name = node.targets[0].id
            if name.isupper() and isinstance(node.value, ast.Constant) \
                    and type(node.value.value) is int and node.value.value >= MIN_INT:
                if (rel, name) in _ANCHOR_LOOKUP:
                    # 棘轮锚点统一由下方专门枚举（保证 process-ratchet 分类核验）
                    continue
                pins.append({
                    "position": f"{rel}:{node.lineno}", "file": rel,
                    "line": node.lineno, "kind": "const", "symbol": name,
                })
        # 棘轮锚点：在这四个文件里按变量名精确锚定
        for node in tree.body:
            target_name = None
            if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], ast.Name):
                target_name = node.targets[0].id
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target_name = node.target.id
            if target_name and (rel, target_name) in _ANCHOR_LOOKUP:
                pins.append({
                    "position": f"{rel}:{node.lineno}", "file": rel,
                    "line": node.lineno, "kind": "ratchet-baseline",
                    "symbol": target_name,
                    "ratchet_key": _ANCHOR_LOOKUP[(rel, target_name)],
                })

        for node in ast.walk(tree):
            if isinstance(node, ast.Dict) and len(node.keys) >= 3 \
                    and all(isinstance(k, ast.Constant) and isinstance(k.value, str)
                            for k in node.keys) \
                    and all(isinstance(v, ast.Constant) and type(v.value) is int
                            for v in node.values):
                # 只跳过棘轮锚点赋值对应的那个 dict
                skip = False
                for anchor_rel, anchor_name in _RATCHET_DICT_ANCHORS:
                    if anchor_rel == rel and _is_assign_dict_at(tree, node, anchor_name):
                        skip = True
                        break
                if skip:
                    continue
                first_key = node.keys[0].value
                pins.append({
                    "position": f"{rel}:{node.lineno}", "file": rel,
                    "line": node.lineno, "kind": "dict",
                    "symbol": f"dict({first_key},..)",
                })
            elif isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare):
                t = node.test
                if isinstance(t.left, ast.Call) and isinstance(t.left.func, ast.Name) \
                        and t.left.func.id in ("len", "count") and t.comparators \
                        and isinstance(t.comparators[0], ast.Constant) \
                        and type(t.comparators[0].value) is int \
                        and t.comparators[0].value >= MIN_INT:
                    pins.append({
                        "position": f"{rel}:{node.lineno}", "file": rel,
                        "line": node.lineno, "kind": "len-assert",
                        "symbol": f"{t.left.func.id}()=={t.comparators[0].value}",
                    })
    return pins


def _is_assign_dict_at(tree: ast.Module, target_node: ast.Dict, var_name: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id == var_name and node.value is target_node:
            return True
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == var_name and node.value is target_node:
            return True
    return False


# ── 基线重算器加载（延迟加载，避免不必要导入） ──────────────────────

def _load_regen():
    path = Path(__file__).absolute().parent / "see1825_ratchet_regenerate.py"
    spec = importlib.util.spec_from_file_location("see1825_ratchet_regen_for_audit", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── 审计 ─────────────────────────────────────────────────────────────

def audit(root: Path, check_baselines: bool = True, kinds: list | None = None,
          expected_baselines: dict | None = None, baseline_keys: list | None = None) -> dict:
    root = Path(root)
    violations = {
        "unregistered": [],
        "invalid_reason": [],
        "shared_reason": [],
        "wrong_class": [],
        "orphan_annotations": [],
        "baseline_generator_mismatch": [],
    }

    # 逐文件收注解（键：文件绝对路径 → {行号: [(cat, reason), ...]}），与钉行号匹配
    file_texts = {}
    anns_by_file = {}
    for rel, p in _iter_source_files(root):
        text = p.read_text(encoding="utf-8")
        file_texts[rel] = text
        anns_by_file[str(p)] = _extract_annotations_py(text) if p.suffix == ".py" \
            else _extract_annotations_lines(text)

    pins = enumerate_pins(root)
    all_pins_by_line: dict = {}
    for p0 in pins:
        all_pins_by_line.setdefault((p0["file"], p0["line"]), []).append(p0)
    if kinds is not None:
        pins = [p for p in pins if p["kind"] in set(kinds)]

    inventory = []
    consumed_by_file = {}  # str(path) -> {line: 消费条数}
    skeleton_groups = {}

    for pin in pins:
        p = root / pin["file"]
        key = str(p)
        text = file_texts.get(pin["file"]) or (p.read_text(encoding="utf-8") if p.is_file() else "")
        fids = _file_identifiers(pin["file"], text)
        fnums = _file_numbers(text)
        used = consumed_by_file.setdefault(key, {})
        idx = used.get(pin["line"], 0)
        line_anns = anns_by_file.get(key, {}).get(pin["line"], [])
        category, reason = None, None
        if idx < len(line_anns):
            category, reason = line_anns[idx]
            used[pin["line"]] = idx + 1
            registered = True
        else:
            registered = False

        position = pin["position"]
        if not registered:
            violations["unregistered"].append({"position": position, "kind": pin["kind"]})
        else:
            cls_expected = "process-ratchet" if pin["kind"] == "ratchet-baseline" else "implementation-behavior"
            if category not in ALLOWED_CLASSES or category != cls_expected:
                violations["wrong_class"].append(
                    {"position": position, "class": category, "expected": cls_expected})
            problems = validate_reason(reason, fids, fnums)
            if problems:
                violations["invalid_reason"].append(
                    {"position": position, "reason": reason, "problems": problems})
            sk = _skeleton(reason)
            if sk:
                skeleton_groups.setdefault(sk, []).append(position)

        inventory.append({
            "position": position, "kind": pin["kind"], "symbol": pin["symbol"],
            "category": category, "reason": reason, "registered": registered,
        })

    for sk, positions in sorted(skeleton_groups.items()):
        if len(positions) > 3:
            violations["shared_reason"].append({"skeleton": sk, "positions": positions})

    # 孤儿/退役残留注解：超出该行全量钉总数的注解（或整行无钉却有注解）
    for rel, text in file_texts.items():
        p = root / rel
        amap = anns_by_file.get(str(p), {})
        for line_no, items in amap.items():
            n_pins_on_line = len(all_pins_by_line.get((rel, line_no), []))
            leftovers = items[n_pins_on_line:] if n_pins_on_line < len(items) else []
            for cat, rs in leftovers:
                violations["orphan_annotations"].append(
                    {"position": f"{rel}:{line_no}", "class": cat, "reason": rs})

    # 只读比对基线与生成器重算结果
    if check_baselines:
        regen = None
        if expected_baselines is None:
            regen = _load_regen()
        keys = baseline_keys if baseline_keys is not None else list(regen.BASELINE_KEYS if regen else RATCHET_ANCHORS.keys())
        for key in keys:
            try:
                if expected_baselines is not None:
                    expected = expected_baselines[key]
                    cmd = f"python3 tools/lint/see1825_ratchet_regenerate.py"
                else:
                    expected = regen.compute_expected(key, root)
                    cmd = regen.regenerate_command(key)
                current = (regen or _load_regen()).read_current(key, root)
                if current != expected:
                    diff_keys = sorted(set(current) ^ set(expected))
                    changed = sorted(k for k in set(current) & set(expected)
                                     if current[k] != expected[k])
                    violations["baseline_generator_mismatch"].append({
                        "baseline": key,
                        "only_in_file": diff_keys[:5],
                        "value_differs": changed[:5],
                        "only_in_file_count": len(diff_keys),
                        "value_differs_count": len(changed),
                        "command": cmd,
                        "detail": f"{key} 基线文件与生成器计算不一致，运行: {cmd}",
                    })
            except Exception as exc:  # noqa: BLE001
                violations["baseline_generator_mismatch"].append({
                    "baseline": key,
                    "command": f"python3 tools/lint/see1825_ratchet_regenerate.py",
                    "detail": f"比对失败 {type(exc).__name__}: {exc}",
                })

    result = {
        "ok": not any(violations.values()),
        "pins_enumerated": len(pins),
        "registered_count": sum(1 for i in inventory if i["registered"]),
        "unregistered_count": len(violations["unregistered"]),
        "violations": violations,
        "inventory": inventory,
        # Spec 原文中文键（§SPEC-059 机器命令要求为 0）
        "未登记": len(violations["unregistered"]),
        "理由无效": len(violations["invalid_reason"]),
        "基线与生成器不一致": len(violations["baseline_generator_mismatch"]),
        "理由共用超限": len(violations["shared_reason"]),
        "类别错误": len(violations["wrong_class"]),
        "孤儿或退役残留登记": len(violations["orphan_annotations"]),
    }
    # §SPEC-050 原口径兼容字段（停点 A 非试点未注解钉会反映为未登记数）
    result["流程约束钉未处置"] = len(violations["unregistered"])
    return result


# ── 盘点清单渲染（只从审计结果生成） ─────────────────────────────────

def render_inventory_md(res: dict) -> str:
    lines = [
        "| 位置 | 标识 | 类别 | 理由 |",
        "| --- | --- | --- | --- |",
    ]
    for item in res["inventory"]:
        cat = item["category"] or "未登记"
        reason = (item["reason"] or "（未登记）").replace("|", "\\|")
        lines.append(f"| `{item['position']}` | `{item['symbol']}` | {cat} | {reason} |")
    return "\n".join(lines) + "\n"


# ── 负控自测（对人为构造的副本判红，Spec 050 原要求） ────────────────

def selftest() -> dict:
    cases = {}

    def _run(src: str, extra_files=None):
        with tempfile.TemporaryDirectory(prefix="pin-audit-nt-") as td:
            root = Path(td)
            (root / "tests").mkdir(parents=True, exist_ok=True)
            (root / "tests" / "test_x.py").write_text(src, encoding="utf-8")
            for rel, txt in (extra_files or {}).items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(txt, encoding="utf-8")
            return audit(root, check_baselines=False)

    good = ("WINDOW_LIMIT = 20  # pin: implementation-behavior: WINDOW_LIMIT 对应窗口容量上限\n")
    r = _run(good)
    cases["NT0_positive_baseline_green"] = r["ok"]

    r1 = _run("WINDOW_LIMIT = 20\n")
    cases["NT1_unregistered_pin_red"] = (not r1["ok"] and r1["未登记"] == 1)

    r2 = _run(good + "OTHER_LIMIT = 21\n")
    cases["NT2_added_unregistered_second_const_red"] = (
        not r2["ok"] and r2["未登记"] == 1)

    r3 = _run("WINDOW_LIMIT = 20  # pin: implementation-behavior: WINDOW_LIMIT 计数\n")
    cases["NT3_placeholder_reason_red"] = not r3["ok"] and r3["理由无效"] >= 1

    r4 = _run("x = 1  # pin: implementation-behavior: 非钉行残留的一条孤立注解说明\n")
    cases["NT4_orphan_annotation_red"] = not r4["ok"] and len(r4["violations"]["orphan_annotations"]) == 1

    r5 = _run("WINDOW_LIMIT = 20  # pin: implementation-behavior: WINDOW_LIMIT 上限阈值\n"
              "ANOTHER_LIMIT = 22  # pin: process-ratchet: ANOTHER_LIMIT 误标棘轮类别测试\n")
    cases["NT5_wrong_class_red"] = not r5["ok"] and len(r5["violations"]["wrong_class"]) == 1

    cases["ok"] = all(cases.values())
    return cases


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§SPEC-050/059 手写数字钉就地注解审计")
    ap.add_argument("--json", default=None, help="审计报告 JSON 输出路径")
    ap.add_argument("--inventory-md", default=None,
                    help="盘点清单 Markdown 输出路径（不传则随 --json 同名 .inventory.md 落盘）")
    ap.add_argument("--project-root", default=None)
    ap.add_argument("--kinds", default=None,
                    help="只审计指定类型逗号分隔（const,label-table,len-assert,dict,ratchet-baseline）；不传为全部")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        st_only = selftest()
        print(json.dumps(st_only, ensure_ascii=False, indent=2))
        return 0 if st_only["ok"] else 1

    root = Path(args.project_root).absolute() if args.project_root else Path(__file__).absolute().parents[2]
    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()] if args.kinds is not None else None
    res = audit(root, check_baselines=True, kinds=kinds)
    st = selftest()
    res["negative_selftest"] = st
    res["ok"] = bool(res["ok"] and st["ok"])
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        md_path = Path(args.inventory_md) if args.inventory_md else out.with_suffix(".inventory.md")
        md_path.write_text(render_inventory_md(res), encoding="utf-8")
    print(text)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
