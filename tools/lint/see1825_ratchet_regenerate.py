#!/usr/bin/env python3
"""§SPEC-050 / §SPEC-059 四条存量棘轮基线统一再生成入口。

文档命令（直接照写即可运行，不需要手动设 PYTHONPATH）：

    python3 tools/lint/see1825_ratchet_regenerate.py --dry-run
    python3 tools/lint/see1825_ratchet_regenerate.py --only r3
    python3 tools/lint/see1825_ratchet_regenerate.py --allow-increase

四条基线：
- r1 / ``r1_file_length``  L3 文件行数基线 ``_FILE_LENGTH_BASELINE``
  （tests/unit/lint_rules_see1772.py）
- r2 / ``r2_cross_domain`` D3 跨域 import 基线 ``_CROSS_DOMAIN_BASELINE``
  （tests/unit/lint_rules_see1771.py，键 ``源文件|目标模块``）
- r3 / ``r3_test_count``    每文件 pytest 收集条数基线
  （tests/test_count_baseline_see1819.txt，行 ``<cap> <relpath>``）
- r4 / ``r4_seam``          E4a 补丁缝私有引用基线
  （tests/unit/seam_baseline_see1773.json）

纯树目标 ``compute_expected`` 是树状态的纯函数（与当前基线文件里的旧值无关）；
``plan_merge`` 默认只降/只摘陈旧，``--allow-increase`` 才写新增与上升。
审计只读比对调用 ``compute_expected`` 与 ``read_current``，不写任何文件。
"""
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
from pathlib import Path
import sys
import traceback

# 用 absolute() 而非 resolve()：Bazel runfiles 下 resolve 会跳到源检出目录
REPO_ROOT = Path(__file__).absolute().parents[2]

GENERATOR_REL = "tools/lint/see1825_ratchet_regenerate.py"
DOC_CMD = f"python3 {GENERATOR_REL}"

# canonical 长名键 + 短别名 r1..r4 兼容
BASELINE_KEYS = ("r1_file_length", "r2_cross_domain",
                 "r3_test_count", "r4_seam")
_SHORT_TO_KEY = {
    "r1": "r1_file_length",
    "r2": "r2_cross_domain",
    "r3": "r3_test_count",
    "r4": "r4_seam",
}
_KEY_TO_SHORT = {v: k for k, v in _SHORT_TO_KEY.items()}

R1_FILE = "tests/unit/lint_rules_see1772.py"
R1_VAR = "_FILE_LENGTH_BASELINE"
R2_FILE = "tests/unit/lint_rules_see1771.py"
R2_VAR = "_CROSS_DOMAIN_BASELINE"
R3_FILE = "tests/test_count_baseline_see1819.txt"
R4_FILE = "tests/unit/seam_baseline_see1773.json"


def normalize_key(key: str) -> str:
    if key in BASELINE_KEYS:
        return key
    if key in _SHORT_TO_KEY:
        return _SHORT_TO_KEY[key]
    raise ValueError(f"unknown ratchet key: {key!r}")


def short_code(key: str) -> str:
    return _KEY_TO_SHORT[normalize_key(key)]


def regenerate_command(key: str, allow_increase: bool = False) -> str:
    cmd = f"{DOC_CMD} --only {short_code(key)}"
    if allow_increase:
        cmd += " --allow-increase"
    return cmd


def _bootstrap_imports():
    """把仓库根放进 sys.path，保证 import tests.* 不依赖外部环境变量。"""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))


def _load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _str_int_map(d: dict) -> dict:
    """把任何键统一成字符串（tuple 键用 | 连接），杜绝混键排序 TypeError。"""
    out = {}
    for k, v in d.items():
        if isinstance(k, tuple):
            sk = "|".join(str(x) for x in k)
        else:
            sk = str(k)
        out[sk] = int(v)
    return out


# ── 树重算（纯树状态 → 目标基线） ─────────────────────────────────────

def _expected_r1(root: Path) -> dict:
    _bootstrap_imports()
    from tests.unit.lint_rules_see1772 import py_line_counts, FILE_LINE_LIMIT
    return _str_int_map({rel: n for rel, n in py_line_counts()
                         if n >= FILE_LINE_LIMIT})


def _expected_r2(root: Path) -> dict:
    _bootstrap_imports()
    from tests.unit.lint_rules_see1771 import cross_domain_counts, src_files
    raw = cross_domain_counts(src_files())
    return _str_int_map({f"{rel}|{fqn}": n for (rel, fqn), n in raw.items()
                         if n > 0})


def _collect_test_counts(root: Path) -> dict:
    """r3 收集条数：子进程跑 pytest --collect-only（自动带 src 到 PYTHONPATH）。

    用子进程而非进程内 pytest.main：避免收集输出污染本脚本的 JSON stdout，
    也避免在 Bazel 沙箱/已运行的 pytest 进程里嵌套收集。
    """
    import re
    import subprocess

    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["SEE1819_CAP_REPORT_ONLY"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "--collect-only", "-q",
         "-m", "not real_godot", "-p", "no:cacheprovider",
         "-o", "addopts=--import-mode=importlib --strict-markers"],
        cwd=str(root), env=env, capture_output=True, text=True, timeout=600,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"r3 pytest collection failed rc={proc.returncode}: "
            + proc.stderr[-600:] + " " + proc.stdout[-600:])
    counts: dict = {}
    for line in proc.stdout.splitlines():
        m = re.match(r"^(tests/[^\s:]+?\.py)::", line.strip())
        if m:
            rel = m.group(1)
            counts[rel] = counts.get(rel, 0) + 1
    return counts


def _expected_r3(root: Path) -> dict:
    cur = _collect_test_counts(root)
    cap = 18
    _bootstrap_imports()
    rule = _load_py_module(
        "see1819_cap_rule_for_regen",
        REPO_ROOT / "tools/lint/see1819_cap_rule.py")
    cap = rule.CAP
    return _str_int_map({rel: n for rel, n in cur.items() if n > cap})


def _expected_r4(root: Path) -> dict:
    _bootstrap_imports()
    from tests.unit.lint_rules_see1773_seam import (
        seam_reference_counts, tests_files)
    counts = seam_reference_counts(tests_files())
    # seam_reference_counts 的键是 (test_rel, src_fqn, symbol) 三元组，基线是拼接串
    out = {}
    for k, v in counts.items():
        sk = k if isinstance(k, str) else "|".join(k)
        if v > 0:
            out[sk] = v
    return _str_int_map(out)


_EXPECTED_FNS = {
    "r1_file_length": _expected_r1,
    "r2_cross_domain": _expected_r2,
    "r3_test_count": _expected_r3,
    "r4_seam": _expected_r4,
}


def compute_expected(key: str, root: Path | None = None) -> dict:
    root = Path(root) if root is not None else REPO_ROOT
    return _EXPECTED_FNS[normalize_key(key)](root)


def compute_expected_baselines(root: Path | None = None,
                               keys: list | tuple | None = None) -> dict:
    root = Path(root) if root is not None else REPO_ROOT
    sel = [normalize_key(k) for k in keys] if keys else list(BASELINE_KEYS)
    return {k: compute_expected(k, root) for k in sel}


# ── 当前基线读取（只读文件，AST/文本解析，不 import 执行模块） ─────────

def _read_py_dict_literal(path: Path, var_name: str) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == var_name and node.value is not None:
            return _str_int_map(ast.literal_eval(node.value))
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id == var_name:
            return _str_int_map(ast.literal_eval(node.value))
    raise ValueError(f"{path}: 未找到 {var_name} 字典字面量")


def read_current(key: str, root: Path | None = None) -> dict:
    root = Path(root) if root is not None else REPO_ROOT
    nk = normalize_key(key)
    if nk == "r1_file_length":
        return _read_py_dict_literal(root / R1_FILE, R1_VAR)
    if nk == "r2_cross_domain":
        return _read_py_dict_literal(root / R2_FILE, R2_VAR)
    if nk == "r3_test_count":
        out = {}
        for raw in (root / R3_FILE).read_text(encoding="utf-8").splitlines():
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split(None, 1)
            out[str(parts[1].strip())] = int(parts[0])
        return _str_int_map(out)
    if nk == "r4_seam":
        doc = json.loads((root / R4_FILE).read_text(encoding="utf-8"))
        return _str_int_map(doc.get("baseline", {}))
    raise ValueError(nk)


def read_current_baselines(root: Path | None = None,
                           keys: list | tuple | None = None) -> dict:
    root = Path(root) if root is not None else REPO_ROOT
    sel = [normalize_key(k) for k in keys] if keys else list(BASELINE_KEYS)
    return {k: read_current(k, root) for k in sel}


# ── 合并策略 ─────────────────────────────────────────────────────────

def plan_merge(old: dict, expected: dict, allow_increase: bool = False) -> dict:
    """默认只降/只摘陈旧；allow_increase=True 时才写新增与上升。

    注：D3 门语义是严格相等（值变少即陈旧），R4/E4a 同样下降也红；
    这三类棘轮的「降」已由默认合并完成，若存在被抑制的上升则须显式 --allow-increase。
    """
    old_n = _str_int_map(old)
    exp_n = _str_int_map(expected)
    merged = {}
    removed, lowered, raised, suppressed_new, suppressed_up = [], [], [], [], []
    for k in sorted(set(old_n) | set(exp_n)):
        in_old, in_new = k in old_n, k in exp_n
        if not in_new:
            removed.append(k)
            continue
        cv, ov = exp_n[k], old_n.get(k)
        if not in_old:
            if allow_increase:
                merged[k] = cv
                raised.append(k)
            else:
                suppressed_new.append(k)
            continue
        if cv < ov:
            merged[k] = cv
            lowered.append(k)
        elif cv == ov:
            merged[k] = cv
        else:
            if allow_increase:
                merged[k] = cv
                raised.append(k)
            else:
                merged[k] = ov
                suppressed_up.append(k)
    summary = {
        "old_entries": len(old_n),
        "expected_entries": len(exp_n),
        "merged_entries": len(merged),
        "removed": removed,
        "lowered": lowered,
        "raised": raised,
        "suppressed_new": suppressed_new,
        "suppressed_up": suppressed_up,
        "would_change": merged != old_n,
    }
    return {"merged": merged, "summary": summary}


# ── 写回 ─────────────────────────────────────────────────────────────

def _rewrite_py_dict(path: Path, var_name: str, new_dict: dict) -> None:
    """重写 .py 里的字典字面量；把字面量内部注释上移到赋值行上方以免丢失裁决记录。"""
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, encoding="utf-8") if False else ast.parse(text)
    lines = text.splitlines(keepends=True)
    target_node = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == var_name:
            target_node = node
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == var_name:
            target_node = node
    if target_node is None or not isinstance(target_node.value, ast.Dict):
        raise ValueError(f"{path}: 顶层未找到 dict {var_name}")

    start_line = target_node.lineno - 1
    end_line = target_node.end_lineno  # exclusive index after last line
    inner_comments = []
    for ln in lines[start_line + 1:end_line - 1]:
        s = ln.strip()
        if s.startswith("#"):
            inner_comments.append(s)

    prefix = "_CROSS_DOMAIN_BASELINE: dict = {" if var_name == R2_VAR else f"{var_name} = {{"
    block_lines = [prefix + "\n"]
    for k in sorted(new_dict):
        block_lines.append(f"    {json.dumps(k, ensure_ascii=False)}: {int(new_dict[k])},\n")
    block_lines.append("}\n")

    moved = [c + "\n" for c in inner_comments]
    new_lines = lines[:start_line] + moved + block_lines + lines[end_line:]
    path.write_text("".join(new_lines), encoding="utf-8")


def _write_baseline(key: str, root: Path, merged: dict) -> None:
    nk = normalize_key(key)
    if nk == "r1_file_length":
        _rewrite_py_dict(root / R1_FILE, R1_VAR, merged)
    elif nk == "r2_cross_domain":
        _rewrite_py_dict(root / R2_FILE, R2_VAR, merged)
    elif nk == "r3_test_count":
        lines = [f"{int(v)} {k}" for k, v in sorted(merged.items())]
        (root / R3_FILE).write_text("\n".join(lines) + ("\n" if lines else ""),
                                    encoding="utf-8")
    elif nk == "r4_seam":
        doc = {"baseline": {k: int(v) for k, v in sorted(merged.items())}}
        (root / R4_FILE).write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    got = read_current(nk, root)
    if got != merged:
        raise RuntimeError(f"写回自校验失败: {key} 回读与目标不一致")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="四条存量棘轮基线统一再生成")
    ap.add_argument("--allow-increase", action="store_true",
                    help="允许写新增键与更大值（默认只降/只摘陈旧）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只输出结构化 diff 报告，不写任何文件，rc=0（计算失败 rc=2）")
    ap.add_argument("--only", default=None,
                    help="只跑指定棘轮（r1/r2/r3/r4 或完整键名）")
    ap.add_argument("--project-root", default=None)
    args = ap.parse_args(argv)

    root = Path(args.project_root).absolute() if args.project_root else REPO_ROOT
    keys = [normalize_key(args.only)] if args.only else list(BASELINE_KEYS)

    report = {
        "mode": "allow-increase" if args.allow_increase else "default",
        "dry_run": args.dry_run,
        "project_root": str(root),
        "ratchets": {},
        "error": None,
    }
    had_suppressed = False
    exit_rc = 0

    for nk in keys:
        sc = short_code(nk)
        entry = {"key": nk, "file": "", "error": None}
        try:
            exp = compute_expected(nk, root)
            cur = read_current(nk, root)
            plan = plan_merge(cur, exp, allow_increase=args.allow_increase)
            merged, summary = plan["merged"], plan["summary"]
            entry.update(summary)
            entry["file"] = {
                "r1_file_length": R1_FILE,
                "r2_cross_domain": R2_FILE,
                "r3_test_count": R3_FILE,
                "r4_seam": R4_FILE,
            }[nk]
            entry["regenerate_command"] = regenerate_command(nk, args.allow_increase)
            if (summary["suppressed_new"] or summary["suppressed_up"]) and not args.allow_increase:
                had_suppressed = True
            if not args.dry_run and merged != cur:
                _write_baseline(nk, root, merged)
                after = read_current(nk, root)
                if after == exp:
                    entry["post_write_matches_expected"] = True
                else:
                    entry["post_write_matches_expected"] = False
        except Exception as exc:  # noqa: BLE001 - 报错原文必须保留
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["traceback"] = traceback.format_exc()
            exit_rc = 2
            print(entry["traceback"], file=sys.stderr)
        report["ratchets"][sc] = entry

    report["had_suppressed_changes"] = had_suppressed
    if exit_rc == 0 and not args.dry_run and had_suppressed:
        exit_rc = 1
    report["exit_code"] = exit_rc
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return exit_rc


if __name__ == "__main__":
    sys.exit(main())
