#!/usr/bin/env python3
"""目录类别文件包生成器（§SPEC-047 / Owner「生成器自动建文件 + 范围按类别」）。

类别由顶级目录结构机械决定（零手抄文件/标签清单）：
- 每个含 ``BUILD.bazel`` 的包生成一个 ``# keep`` ``filegroup(name="pkg_files",
  srcs=glob(["**"], exclude=...))``（包内任何类型的新文件与 ``BUILD.bazel`` 自动在内）。
- 生成 ``bazel/repo_pkg_filegroups.bzl`` 的 ``CAT_SPECS`` 字典：
  - ``<顶级目录>_all``：该目录类别（有包目录聚合成 ``pkg_files`` 标签列表，无包子目录
    用根包内 ``glob(["<dir>/**"])``）；``src`` 目录 = ``src_all``，``tests`` 目录 = ``tests_all``。
  - ``root_all``：根包直属文件列表（如 pyproject.toml、README.md、BUILD.bazel 等，
    由 ``os.listdir`` 机器生成）。
  - ``all``：全仓整包（仅跨类别确实都需要时声明）。
- ``check_stale(root)`` 纯静态语义校验（零子进程、Bazel 沙箱可跑）。
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import pprint
import sys

OUT_BZL_REL = "bazel/repo_pkg_filegroups.bzl"

EXCLUDES = [
    "**/__pycache__/**", "**/*.pyc", ".git/**", ".qa-cache/**", ".grepai/**",
    ".pytest_cache/**", ".dev/**", ".coverage*", "bazel-*", "third_party/**",
]
SKIP_DIRS = {".git", "__pycache__", ".qa-cache", ".grepai", ".pytest_cache", ".dev"}


def _pkg_block() -> str:
    ex = "".join(f'            "{e}",\n' for e in EXCLUDES)
    return (
        '# keep\nfilegroup(\n    name = "pkg_files",\n'
        '    srcs = glob(\n        ["**"],\n        allow_empty = True,\n'
        '        exclude = [\n' + ex + '        ],\n'
        '    ),\n    visibility = ["//:__subpackages__"],\n)\n'
    )


def _pkg_rule_ok(text: str) -> bool:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False
    for node in tree.body:
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
            continue
        call = node.value
        if (call.func.id if isinstance(call.func, ast.Name) else "") != "filegroup":
            continue
        kws = {kw.arg: kw.value for kw in call.keywords if kw.arg}
        nm = kws.get("name")
        if not (isinstance(nm, ast.Constant) and nm.value == "pkg_files"):
            continue
        sn = kws.get("srcs")
        if not (isinstance(sn, ast.Call) and isinstance(sn.func, ast.Name) and sn.func.id == "glob"):
            continue
        if not sn.args or not isinstance(sn.args[0], ast.List):
            continue
        pats = [e.value for e in sn.args[0].elts if isinstance(e, ast.Constant)]
        ex = []
        for kw in sn.keywords:
            if kw.arg == "exclude" and isinstance(kw.value, ast.List):
                ex = [e.value for e in kw.value.elts if isinstance(e, ast.Constant)]
        if pats == ["**"] and all(x in ex for x in EXCLUDES):
            return True
    return False


def _strip_pkg_py(text: str) -> str:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return text
    lines = text.splitlines(keepends=True)
    for node in reversed(tree.body):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            kws = {kw.arg: kw.value for kw in node.value.keywords if kw.arg}
            nm = kws.get("name")
            if isinstance(nm, ast.Constant) and nm.value == "pkg_py":
                lo = node.lineno - 1
                if lo > 0 and lines[lo - 1].strip() == "# keep":
                    lo -= 1
                hi = node.end_lineno
                while hi < len(lines) and lines[hi].strip() == "":
                    hi += 1
                del lines[lo:hi]
    return "".join(lines)


def find_packages(root: Path) -> list[str]:
    root = Path(root).resolve()
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel = os.path.relpath(dirpath, str(root)).replace("\\", "/")
        base = os.path.basename(dirpath)
        if base in SKIP_DIRS or base.startswith("bazel-"):
            dirnames[:] = []
            continue
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("bazel-"))
        if "BUILD.bazel" in filenames:
            out.append("" if rel == "." else rel)
    return sorted(set(out))


def _root_file_labels(root: Path) -> list[str]:
    out = []
    for fn in sorted(os.listdir(root)):
        p = root / fn
        if not p.is_file() or fn.endswith(".pyc") or fn in (".coverage",) or fn.startswith(".coverage"):
            continue
        if fn.startswith(".git"):
            continue
        out.append(f"//:{fn}")
    return sorted(out)


def expected_cat_specs(root: Path) -> dict:
    root = Path(root).resolve()
    nonroot = [p for p in find_packages(root) if p]
    top_dirs: set[str] = {".github"}
    for entry in os.listdir(root):
        p = root / entry
        if p.is_dir() and entry not in SKIP_DIRS and not entry.startswith("bazel") and entry != "third_party":
            top_dirs.add(entry)
    specs: dict[str, dict] = {}
    for t in sorted(top_dirs):
        labs = sorted({f"//{pkg}:pkg_files" for pkg in nonroot if pkg.split("/")[0] == t})
        if labs:
            specs[f"{t}_all"] = {"labels": labs}
        else:
            specs[f"{t}_all"] = {"globs": [f"{t}/**"]}
    specs["root_all"] = {"labels": _root_file_labels(root)}
    all_labs = sorted({f"//{pkg}:pkg_files" for pkg in nonroot} | {":pkg_files"})
    specs["all"] = {"labels": all_labs}
    return {k: specs[k] for k in sorted(specs)}


def _bzl_text(specs: dict) -> str:
    body = pprint.pformat(specs, sort_dicts=True, width=100)
    return (
        "# GENERATED by tools/lint/gen_repo_filegroups.py — DO NOT EDIT BY HAND.\n"
        "# Regenerate: python3 tools/lint/gen_repo_filegroups.py or bazel run //tools/lint:gen_repo_filegroups\n"
        f"CAT_SPECS = {body}\n"
    )


def _parse_bzl_cats(text: str) -> dict | None:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "CAT_SPECS":
            return ast.literal_eval(node.value)
    return None


def check_stale(root) -> list[str]:
    root = Path(root).resolve()
    stale: list[str] = []
    for pkg in find_packages(root):
        bpath = root / pkg / "BUILD.bazel"
        try:
            txt = bpath.read_text(encoding="utf-8")
        except OSError:
            stale.append(f"missing BUILD: {pkg}")
            continue
        if not _pkg_rule_ok(txt) or "pkg_py" in txt:
            stale.append(f"pkg_files/pkg_py rule state outdated: {bpath.relative_to(root)}")
    bz = root / OUT_BZL_REL
    cur = _parse_bzl_cats(bz.read_text(encoding="utf-8")) if bz.is_file() else None
    if cur != expected_cat_specs(root):
        stale.append(f"{OUT_BZL_REL} CAT_SPECS stale (run gen_repo_filegroups.py)")
    return stale


def generate(root) -> dict:
    root = Path(root).resolve()
    changed_builds = 0
    for pkg in find_packages(root):
        bpath = root / pkg / "BUILD.bazel"
        txt = bpath.read_text(encoding="utf-8")
        cleaned = _strip_pkg_py(txt)
        if not _pkg_rule_ok(cleaned):
            cleaned = cleaned.rstrip() + "\n\n" + _pkg_block()
        if cleaned != txt:
            bpath.write_text(cleaned, encoding="utf-8")
            changed_builds += 1
    bz = root / OUT_BZL_REL
    want_text = _bzl_text(expected_cat_specs(root))
    bz_changed = (not bz.is_file()) or bz.read_text(encoding="utf-8") != want_text
    if bz_changed:
        bz.parent.mkdir(parents=True, exist_ok=True)
        bz.write_text(want_text, encoding="utf-8")
    return {"changed_builds": changed_builds, "bzl_changed": bz_changed,
            "stale_after": check_stale(root)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Generate directory category repo file groups")
    ap.add_argument("--repo-root", default=None)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.repo_root or Path(__file__).resolve().parents[2]).resolve()
    if args.check:
        stale = check_stale(root)
        print(f"repo_filegroups_check stale={len(stale)} {'PASS' if not stale else 'FAIL'}")
        for s in stale:
            print("  " + s)
        return 0 if not stale else 1
    info = generate(root)
    print(f"repo_filegroups_gen changed_builds={info['changed_builds']} "
          f"bzl_changed={info['bzl_changed']} stale_after={len(info['stale_after'])}")
    return 0 if not info["stale_after"] else 1


if __name__ == "__main__":
    sys.exit(main())
