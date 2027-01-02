#!/usr/bin/env python3
"""§SPEC-047/052/053/054 读仓测试类别声明机器审计与「必要且等价」台账核验（纯静态，沙箱可跑）。

类别约定（Owner 2026-12-30 评论 01a2c56e-4aca-7d8d-a6a0-04ea6507e204 原话「就按官方推荐的两种方式，你裁决用哪一种都可以」、评论 01a2c57d-ccf4-7e93-8aa5-f2bbc4e58c2d 原话「原则一定要守住，就是必要且等价」；按目录划分类别、哨兵文件机制、默认声明全加 `external` 兜底与机器审计门均为 Leader 据此授权作出的裁决）：
- 类别键为 ``src_all``（src 目录这一类）、``tests_all``（tests 目录这一类）、
  ``docs_all``、``tools_all``、``bazel_all`` 等目录类别，加 ``root_all``（根包直属文件）
  与 ``all``（整仓，仅静态扫描根遍历才允许）；
- 读仓测试在 ``.py`` 真实单行 import 行尾写注释 ``# gazelle:include_dep //:cat_<类别>_info``，
  Gazelle 自动写目标 ``deps``；禁改文件或手写根门可在自身规则 ``# keep`` ``data`` 挂 ``cat_*_info``；
- 每个机器识别的读仓测试必须二选一：声明类别输入（规则 ``deps``/``data`` 含 ``//:cat_``）或带 ``external`` 标签。
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import tempfile

_MARKER_RE = re.compile(r"#\s*gazelle:include_dep\s+([^\s#]+)")
KNOWN_ROOT_TOPS = ("src", "tests", "docs", "tools", "scripts", "features",
                   "benchmarks", "bazel", "evidence", ".github")
_DEFAULT_DATA = {"//:gqt_pyproject"}


def cat_dep_label(cat: str) -> str:
    return f"//:cat_{cat}_info"


def declared_cats(text: str) -> set[str]:
    import io
    import tokenize
    out: set[str] = set()
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        toks = []
    for tok in toks:
        if tok.type != tokenize.COMMENT:
            continue
        for m in _MARKER_RE.finditer(tok.string):
            for item in m.group(1).split(","):
                item = item.strip()
                if item.startswith("//:cat_") and item.endswith("_info"):
                    out.add(item[len("//:cat_"):-len("_info")])
    return out


def _valid_cats(root: Path) -> set[str]:
    p = Path(root) / "bazel" / "repo_pkg_filegroups.bzl"
    if not p.is_file():
        return set()
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "CAT_SPECS":
            return set(ast.literal_eval(node.value).keys())
    return set()


def _cat_key_for_top(top: str, valid: set[str]) -> str:
    if top in ("", ".") or (top.startswith(".") and top != ".github"):
        return "root_all"
    k = f"{top}_all"
    if valid:
        return k if k in valid else "tests_all"
    return k if top in KNOWN_ROOT_TOPS else "tests_all"


def category_for_file(rel: str, valid: set[str] | None = None) -> str:
    if not rel or "/" not in rel:
        return "root_all"
    return _cat_key_for_top(rel.split("/")[0], valid or set())


def category_for_scan(root_dir: str, valid: set[str] | None = None) -> str:
    if root_dir in ("", "."):
        return "all"
    return _cat_key_for_top(root_dir.split("/")[0], valid or set())


def _attr_or_func_name(node) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _updir(d: str, n: int) -> str:
    parts = [p for p in d.split("/") if p]
    keep = max(0, len(parts) - max(0, n))
    return "/".join(parts[:keep])


def _norm_rel(p: str) -> str:
    p = os.path.normpath(p).replace("\\", "/")
    return "" if p == "." else p


class RepoReadVisitor(ast.NodeVisitor):
    """带函数作用域隔离的 AST 读仓行为提取器（输出字面文件与扫描目录根）。"""

    def __init__(self, file_rel: str, const_lists: "dict[str, list] | None" = None):
        self.file_rel = file_rel.replace("\\", "/")
        self.const_lists = const_lists or {}
        self.fn_dirs: dict = {}
        self.env: dict[str, tuple] = {}
        self.files: set[str] = set()
        self.scans: set[str] = set()
        self.read_dirs: set[str] = set()
        self.uses_spec_from = False

    def _dir_of(self, val):
        if not val:
            return None
        kind, p = val
        return p if kind == "dir" else os.path.dirname(p).replace("\\", "/")

    def _val(self, node):
        if isinstance(node, ast.Name):
            return self.env.get(node.id)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            s = node.value.replace("\\", "/").rstrip("/")
            for pre in KNOWN_ROOT_TOPS:
                if s == pre or s.startswith(pre + "/"):
                    return ("dir", s)
            if "/" not in s and s.endswith((".toml", ".md", ".bazel")):
                return ("file", s)
            return None
        if isinstance(node, ast.Call):
            nm = _attr_or_func_name(node.func)
            if nm == "Path" and node.args:
                a0 = node.args[0]
                if isinstance(a0, ast.Name) and a0.id == "__file__":
                    return ("file", self.file_rel)
                return self._val(a0)
            if nm == "resolve" and isinstance(node.func, ast.Attribute):
                return self._val(node.func.value)
            if nm == "str" and node.args:
                return self._val(node.args[0])
            if not node.args and not node.keywords and nm in self.fn_dirs:
                return ("dir", self.fn_dirs[nm])
            return None
        if isinstance(node, ast.Attribute):
            v = self._val(node.value)
            if node.attr == "parent" and v:
                if v[0] == "file":
                    return ("dir", os.path.dirname(v[1]).replace("\\", "/"))
                return ("dir", _updir(v[1], 1))
            return None
        if isinstance(node, ast.Subscript):
            v = node.value
            if isinstance(v, ast.Attribute) and v.attr == "parents":
                base = self._val(v.value)
                idx = node.slice.value if isinstance(node.slice, ast.Constant) else None
                if isinstance(idx, int) and base is not None:
                    return ("dir", _updir(self._dir_of(base), idx))
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            l = self._val(node.left)
            if l:
                r = node.right
                if isinstance(r, ast.Constant) and isinstance(r.value, str):
                    p = _norm_rel(os.path.join(l[1], r.value))
                    return ("dir", p) if not os.path.splitext(p)[1] else ("file", p)
                rv = self._val(r)
                if rv and rv[1]:
                    p = _norm_rel(os.path.join(l[1], rv[1]))
                    return ("dir", p) if not os.path.splitext(p)[1] else ("file", p)
        return None

    def visit_FunctionDef(self, node):  # noqa: N802
        saved = dict(self.env)
        for a in node.args.args + node.args.kwonlyargs:
            self.env.pop(a.arg, None)
        for stmt in node.body:
            self.visit(stmt)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Call) and _attr_or_func_name(sub.func) in ("rglob", "glob"):
                base = self._val(sub.func.value) if isinstance(sub.func, ast.Attribute) else None
                if base and base[0] == "dir":
                    self.fn_dirs[node.name] = base[1]
                    break
        self.env = saved

    def visit_AsyncFunctionDef(self, node):  # noqa: N802
        self.visit_FunctionDef(node)

    def visit_Assign(self, node):  # noqa: N802
        val = self._val(node.value)
        for t in node.targets:
            if isinstance(t, ast.Name):
                if val is None:
                    self.env.pop(t.id, None)
                else:
                    self.env[t.id] = val
        self.generic_visit(node)

    def visit_AnnAssign(self, node):  # noqa: N802
        if isinstance(node.target, ast.Name) and node.value is not None:
            val = self._val(node.value)
            if val is None:
                self.env.pop(node.target.id, None)
            else:
                self.env[node.target.id] = val
        self.generic_visit(node)

    def visit_For(self, node):  # noqa: N802
        saved = dict(self.env)
        vals = []
        if isinstance(node.target, ast.Name) and isinstance(node.iter, (ast.List, ast.Tuple)):
            vals = [self._val(e) for e in node.iter.elts]
            vals = [v for v in vals if v is not None]
        elif (isinstance(node.target, ast.Name) and isinstance(node.iter, ast.Call)
              and _attr_or_func_name(node.iter.func) in ("rglob", "glob")):
            base = self._val(node.iter.func.value) if isinstance(node.iter.func, ast.Attribute) else None
            if base and base[0] == "dir":
                vals = [("dir", base[1])]
        elif (isinstance(node.target, ast.Name) and isinstance(node.iter, ast.Call)
              and _attr_or_func_name(node.iter.func) in self.fn_dirs):
            vals = [("dir", self.fn_dirs[_attr_or_func_name(node.iter.func)])]
        elif (isinstance(node.target, ast.Name) and isinstance(node.iter, ast.Name)
              and node.iter.id in self.const_lists):
            # §SPEC-072②：拼接路径里的循环变量按其取值来源（模块级常量
            # 字符串列表）归入实际子目录类别，不再落进伪根。
            vals = [self._val(ast.Constant(value=s)) for s in self.const_lists[node.iter.id]]
            vals = [v for v in vals if v is not None]
        for v in vals:
            self.env[node.target.id] = v
            for stmt in node.body:
                self.visit(stmt)
        self.env = saved
        if not vals:
            for stmt in node.body:
                self.visit(stmt)
        for stmt in node.orelse:
            self.visit(stmt)

    def visit_Call(self, node):  # noqa: N802
        nm = _attr_or_func_name(node.func)
        if not node.args:
            if nm in ("src_files", "iter_src_py", "src_module_set", "py_line_counts"):
                self.scans.add("src")
            if nm in ("tests_files", "_iter_test_py", "iter_test_py", "py_line_counts"):
                self.scans.add("tests")
        base = self._val(node.func.value) if isinstance(node.func, ast.Attribute) else None
        if nm in ("rglob", "glob") and base:
            d = self._dir_of(base)
            if d is not None and (d == "" or not os.path.splitext(os.path.basename(d))[1]):
                self.scans.add(d)
        elif nm in ("read_text", "read_bytes") and base and base[1]:
            if base[0] == "file" or os.path.splitext(base[1])[1]:
                self.files.add(base[1])
            else:
                self.read_dirs.add(base[1])
        elif nm in ("read_text", "read_bytes") and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.BinOp):
            # §SPEC-072②：全路径可解析时按拼接结果归类，不再落到左值伪根。
            fv = self._val(node.func.value)
            if fv and fv[0] == "dir":
                self.read_dirs.add(fv[1])
            else:
                dv = self._val(node.func.value.left)
                if dv and dv[0] == "dir":
                    self.read_dirs.add(dv[1])
        elif nm == "open" and node.args:
            av = self._val(node.args[0])
            if av and av[1]:
                self.files.add(av[1])
            elif isinstance(node.args[0], ast.BinOp):
                dv = self._val(node.args[0].left)
                if dv and dv[0] == "dir":
                    self.read_dirs.add(dv[1])
        if nm == "spec_from_file_location":
            self.uses_spec_from = True
            if len(node.args) >= 2:
                av = self._val(node.args[1])
                if av and av[1]:
                    self.files.add(av[1])
        if nm == "walk" and node.args:
            av = self._val(node.args[0])
            if av and av[0] == "dir":
                self.scans.add(av[1])
        # §SPEC-072①：存在性读可见——按对象归入文件类别或目录类别
        if nm in ("exists", "is_file", "is_dir", "is_symlink", "iterdir") and base and base[1]:
            if base[0] == "file" or os.path.splitext(base[1])[1]:
                self.files.add(base[1])
            else:
                self.read_dirs.add(base[1])
        if (not base) and node.args and nm in ("exists", "isfile", "isdir", "islink",
                                               "access", "stat", "listdir", "scandir"):
            av = self._val(node.args[0])
            if av and av[1]:
                if av[0] == "file" or os.path.splitext(av[1])[1]:
                    self.files.add(av[1])
                else:
                    self.read_dirs.add(av[1])
        if nm in ("run", "Popen", "check_output") and node.args and isinstance(node.args[0], ast.List):
            for elt in node.args[0].elts:
                av = self._val(elt)
                if av and av[1] and os.path.splitext(av[1])[1]:
                    self.files.add(av[1])
            strs = [e.value for e in node.args[0].elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if "grep" in strs:
                for s in strs:
                    sr = s.rstrip("/")
                    if sr and sr.split("/")[0] in KNOWN_ROOT_TOPS:
                        self.scans.add(sr)
        self.generic_visit(node)


def _module_const_string_lists(tree) -> dict:
    """模块级 ``NAME = ["a", "b", ...]`` 纯字符串字面量列表（供 §SPEC-072②
    循环变量按取值来源归类）。"""
    out: dict = {}
    for node in getattr(tree, "body", []):
        if not (isinstance(node, ast.Assign) and isinstance(node.value, (ast.List, ast.Tuple))):
            continue
        vals = [e.value for e in node.value.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        if not vals or len(vals) != len(node.value.elts):
            continue
        for t in node.targets:
            if isinstance(t, ast.Name):
                out[t.id] = vals
    return out


def required_categories_for_source(text: str, file_rel: str,
                                   valid_cats: set[str] | None = None,
                                   repo_root: Path | None = None) -> tuple[set[str], list[str], list[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(), [], []
    v = RepoReadVisitor(file_rel, _module_const_string_lists(tree))
    v.visit(tree)
    files = sorted(f for f in v.files if f and not f.startswith("/") and f != file_rel)
    scans = sorted(s for s in v.scans if s is not None and not s.startswith("/"))
    scripts = [f for f in files if f.startswith("tests/integration/") and f.endswith(".py")
               and not os.path.basename(f).startswith("test_")]
    if repo_root is not None:
        for srel in scripts[:4]:
            sp = Path(repo_root) / srel
            if sp.is_file():
                try:
                    sv = RepoReadVisitor(srel)
                    sv.visit(ast.parse(sp.read_text(encoding="utf-8")))
                    scans.extend(sd for sd in sv.scans if not sd.startswith("/"))
                except (SyntaxError, OSError):
                    pass
    scans = sorted(set(scans))
    if not files and not scans and not v.read_dirs and not v.uses_spec_from:
        return set(), [], []
    valid = valid_cats or set()
    cats = {category_for_file(f, valid) for f in files}
    cats |= {category_for_scan(s, valid) for s in scans}
    for rd in v.read_dirs:
        if rd in ("", "."):
            cats.add("root_all")
        else:
            cats.add(_cat_key_for_top(rd.split("/")[0], valid))
    if v.uses_spec_from:
        cats.add(category_for_scan("src", valid))
    return cats, files[:12], scans[:12]


def _norm_label(val: str, pkg: str) -> str:
    if val.startswith("//") or val.startswith("@"):
        return val
    if val.startswith(":"):
        return f"//{pkg}:{val[1:]}" if pkg else f"//:{val[1:]}"
    return f"//{pkg}:{val}" if pkg else f"//:{val}"


def _build_rule_map(root: Path) -> dict[str, dict]:
    """静态读取全部 BUILD 文件里的 py_test/pytest_test 规则（deps/data/tags/srcs，零 bazel 子进程）。"""
    out: dict[str, dict] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames
                             if d != "__pycache__" and not d.startswith(".") and not d.startswith("bazel-"))
        if "BUILD.bazel" not in filenames:
            continue
        pkg = os.path.relpath(dirpath, str(root)).replace("\\", "/")
        pkg = "" if pkg == "." else pkg
        try:
            tree = ast.parse((Path(dirpath) / "BUILD.bazel").read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in tree.body:
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
                continue
            call = node.value
            fname = _attr_or_func_name(call.func)
            if fname not in ("py_test", "pytest_test"):
                continue
            kws = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            nm = kws.get("name")
            if not (isinstance(nm, ast.Constant) and isinstance(nm.value, str)):
                continue
            label = f"//{pkg}:{nm.value}" if pkg else f"//:{nm.value}"
            info = {"deps": set(), "data": set(), "tags": set(), "srcs": [], "file": None, "pkg": pkg}
            for attr in ("deps", "data"):
                n = kws.get(attr)
                if isinstance(n, ast.List):
                    for e in n.elts:
                        if isinstance(e, ast.Constant) and isinstance(e.value, str):
                            info[attr].add(_norm_label(e.value, pkg))
            tn = kws.get("tags")
            if isinstance(tn, ast.List):
                info["tags"] = {e.value for e in tn.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
            sn = kws.get("srcs")
            if isinstance(sn, ast.List):
                info["srcs"] = [e.value for e in sn.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                if info["srcs"] and info["srcs"][0].endswith(".py"):
                    s0 = info["srcs"][0]
                    info["file"] = f"{pkg}/{s0}" if pkg and not s0.startswith("/") else s0.lstrip("/")
            out[label] = info
    return out


def _cat_labels_in_rule(rule: dict) -> set[str]:
    return {x for x in (rule["deps"] | rule["data"])
            if x.startswith("//:cat_") and (x.endswith("_info") or x.endswith("_files"))}


def _real_godot_labels(root: Path) -> set[str]:
    p = Path(root) / "bazel" / "test_tables.bzl"
    if not p.is_file():
        return set()
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "REAL_GODOT_LABELS":
            try:
                return set(ast.literal_eval(node.value))
            except (ValueError, SyntaxError):
                return set()
    return set()


def load_over_allowances() -> dict:
    """§SPEC-072③：过声明保留台账（生成物 ``see1825_over_decl_ledger.py``）。
    文件缺失或损坏时返回空表（严格口径：过声明一律判红）。"""
    p = Path(__file__).resolve().parent / "see1825_over_decl_ledger.py"
    try:
        tree = ast.parse(p.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "OVER_ALLOWANCES":
            try:
                val = ast.literal_eval(node.value)
                return val if isinstance(val, dict) else {}
            except (ValueError, SyntaxError):
                return {}
    return {}


def audit_declarations(repo_root, project_root=None, over_allowances=None) -> dict:
    root = Path(project_root or repo_root).resolve()
    allow = load_over_allowances() if over_allowances is None else dict(over_allowances)
    rules = _build_rule_map(root)
    cat_keys = _valid_cats(root)
    real_labels = _real_godot_labels(root)
    checked, violations = [], []
    for label, rule in sorted(rules.items()):
        rel = rule["file"]
        is_macro_pytest = "py_test" not in rule["srcs"] and rule["srcs"] == []
        text = ""
        if rel and (root / rel).is_file():
            try:
                text = (root / rel).read_text(encoding="utf-8")
            except OSError:
                text = ""
        req, sample_f, sample_s = required_categories_for_source(text, rel or "", cat_keys, root) if text else (set(), [], [])
        declared = declared_cats(text) if text else set()
        rule_cats = _cat_labels_in_rule(rule)
        extra_data = {d for d in rule["data"] if d not in _DEFAULT_DATA and not d.startswith("//:cat_")}
        is_external = "external" in rule["tags"]
        is_reader = bool(req or declared or rule_cats or extra_data)
        if not is_reader:
            continue
        build_deps = rule["deps"]
        dep_labels = {cat_dep_label(c) for c in declared}
        reasons = []
        if not is_external:
            missing = req - declared if Path(rel or "").name.startswith("test_") else set()
            if missing:
                reasons.append(f"under_declared_categories={sorted(missing)}")
            over = sorted(declared - req) if Path(rel or "").name.startswith("test_") else []
            if over and not set(over) <= set(allow.get(label) or []):
                reasons.append(f"over_declared_categories={over} (§SPEC-072③ 收窄为精确类别，或进必要且等价台账写明保留理由)")
            if not rule_cats:
                reasons.append("neither_category_input_nor_external_tag (§SPEC-052 二选一不满足)")
            if not (dep_labels <= build_deps):
                reasons.append("declared_cat_deps_missing_in_BUILD_deps (run bazel run //:gazelle)")
        if "all" in declared and "all" not in req:
            reasons.append("unjustified_whole_repo_all_category (no root-wide scan detected)")
        bad_keys = sorted(c for c in declared if cat_keys and c not in cat_keys)
        if bad_keys:
            reasons.append(f"unknown_category_keys={bad_keys}")
        is_real_godot = (label in real_labels) or ("real_godot" in rule["tags"])
        entry = {"target": label, "file": rel or "BUILD.bazel",
                 "required_cats": sorted(req), "declared_cats": sorted(declared),
                 "build_cat_labels": sorted(rule_cats), "real_godot": is_real_godot,
                 "route": "external" if is_external else ("category_input" if rule_cats else "explicit_data"),
                 "sample_reads": (sample_f + sample_s)[:8], "reasons": reasons}
        checked.append(entry)
        if reasons:
            violations.append(entry)
    return {"ok": not violations, "checked_count": len(checked),
            "violations": violations, "checked": checked}


def _ledger_diff(rows: dict[str, list[str]], expected: set[str]) -> dict:
    seen = set(rows)
    not_in = sorted(expected - seen)
    extra = sorted(seen - expected)
    incomplete = sorted(lbl for lbl, cells in rows.items() if len(cells) < 5 or any(not c for c in cells[1:5]))
    return {"not_in_ledger": not_in, "in_ledger_but_not_actual": extra, "incomplete_rows": incomplete}


def _parse_markdown_ledger(text: str) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for ln in text.splitlines():
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip().strip("`").strip() for c in s.strip("|").split("|")]
        if cells and cells[0].startswith("//"):
            rows[cells[0]] = cells
    return rows


def ledger_negative_selftest() -> dict:
    expected = {"//tests/unit:test_a", "//tests/unit:test_b"}
    base = {lbl: [lbl, "防什么", "必要", "无等价", "src_all"] for lbl in expected}
    c1 = _ledger_diff({k: v for k, v in base.items() if k.endswith("test_a")}, expected)
    c2 = dict(base)
    c2["//tests/unit:test_ghost"] = ["//tests/unit:test_ghost", "防什么", "必要", "无等价", "src_all"]
    d2 = _ledger_diff(c2, expected)
    d3 = _ledger_diff(base, expected)
    c4 = dict(base)
    c4["//tests/unit:test_a"] = ["//tests/unit:test_a", "", "必要", "无等价", "src_all"]
    d4 = _ledger_diff(c4, expected)
    return {"missing_detected": c1["not_in_ledger"] == ["//tests/unit:test_b"],
            "phantom_detected": d2["in_ledger_but_not_actual"] == ["//tests/unit:test_ghost"],
            "incomplete_detected": d4["incomplete_rows"] == ["//tests/unit:test_a"],
            "exact_clean": not (d3["not_in_ledger"] or d3["in_ledger_but_not_actual"] or d3["incomplete_rows"]),
            "ok": bool(c1["not_in_ledger"] and d2["in_ledger_but_not_actual"] and d4["incomplete_rows"]
                       and not (d3["not_in_ledger"] or d3["in_ledger_but_not_actual"] or d3["incomplete_rows"]))}


def verify_ledger(repo_root, ledger_path) -> dict:
    root = Path(repo_root).resolve()
    text = Path(ledger_path).read_text(encoding="utf-8")
    rows = _parse_markdown_ledger(text)
    audit = audit_declarations(root)
    expected = {e["target"] for e in audit["checked"]}
    diff = _ledger_diff(rows, expected)
    lnc = ledger_negative_selftest()
    anc = synthetic_audit_selftest()
    nc_ok = bool(lnc["ok"] and anc["ok"])
    # §SPEC-072③：过声明必须在保留台账（see1825_over_decl_ledger）写明
    # 保留类别，未登记的过声明判红。
    allow = load_over_allowances()
    over_uncovered = []
    for e in audit["checked"]:
        over = [c for c in e["declared_cats"] if c not in e["required_cats"]]
        if over and not set(over) <= set(allow.get(e["target"]) or []):
            over_uncovered.append({"target": e["target"], "over": over})
    ok = (not diff["not_in_ledger"] and not diff["in_ledger_but_not_actual"]
          and not diff["incomplete_rows"] and nc_ok and audit["ok"]
          and not over_uncovered)
    return {"ok": ok, "expected_count": len(expected), "ledger_count": len(rows),
            **diff, "audit_ok": audit["ok"], "audit_violations_count": len(audit["violations"]),
            "over_declared_uncovered": over_uncovered,
            "negative_controls": {"ledger": lnc, "audit": anc, "ok": nc_ok}}


def eval_red_probe(bazel_rc: int, out_text: str, out_label: str,
                   mtime_before: int | None, mtime_after: int | None,
                   log_exists_after: bool) -> dict:
    reasons = []
    line = None
    for ln in out_text.splitlines():
        s = ln.strip()
        if s.startswith(out_label + " ") and ("PASSED" in s or "FAILED" in s or "NO STATUS" in s):
            line = s
            break
    if line is None:
        return {"ok": False, "is_failed": False, "is_cached": False, "mtime_advanced": False,
                "reasons": ["no_test_result_line (bazel 构建/分析错误不算测试实跑变红)"], "line": None}
    is_failed = "FAILED" in line
    is_cached = "cached" in line.lower() or "remote cache hit" in line.lower()
    mtime_adv = bool(log_exists_after and (mtime_before is None or mtime_after > mtime_before))
    if bazel_rc == 0 or not is_failed:
        reasons.append(f"not_red (bazel_rc={bazel_rc}, line={line})")
    if is_cached:
        reasons.append(f"cached_result_not_allowed ({line})")
    if not mtime_adv:
        reasons.append(f"test_log_mtime_not_advanced (before={mtime_before}, after={mtime_after})")
    return {"ok": not reasons, "is_failed": is_failed, "is_cached": is_cached,
            "mtime_advanced": mtime_adv, "reasons": reasons, "line": line}


def pure_negative_selftest() -> dict:
    l = "//tests/unit:test_demo"
    fresh_fail = f"{l} FAILED in 1.2s"
    checks = [
        ("passing_after_violation_rejected", not eval_red_probe(0, f"{l} PASSED in 1.0s", l, 100, 200, True)["ok"]),
        ("cached_failed_rejected", not eval_red_probe(1, f"{l} (cached) FAILED in 0.1s", l, 100, 200, True)["ok"]),
        ("unchanged_log_mtime_rejected", not eval_red_probe(1, fresh_fail, l, 100, 100, True)["ok"]),
        ("fresh_noncached_failed_accepted", eval_red_probe(1, fresh_fail, l, 100, 200, True)["ok"]),
        ("analysis_error_rejected",
         not eval_red_probe(1, "ERROR: No test targets were found", l, 100, 200, False)["ok"]),
    ]
    return {"ok": all(v for _, v in checks), "cases": {k: v for k, v in checks}}


def synthetic_audit_selftest() -> dict:
    with tempfile.TemporaryDirectory(prefix="d014-cat-self-") as td:
        root = Path(td)
        (root / "src" / "godot_qa_toolkit").mkdir(parents=True)
        (root / "src" / "godot_qa_toolkit" / "digest.py").write_text("x = 1\n", encoding="utf-8")
        (root / "bazel").mkdir(exist_ok=True)
        (root / "bazel" / "repo_pkg_filegroups.bzl").write_text(
            'CAT_SPECS = {"src_all": {"labels": []}, "docs_all": {"labels": []}, "all": {"labels": []}}\n',
            encoding="utf-8")
        (root / "tests" / "unit").mkdir(parents=True)
        body = ("from pathlib import Path\n"
                "def test_x():\n"
                "    p = Path(__file__).resolve().parents[2]\n"
                "    assert list((p / 'src').rglob('*.py'))\n")
        tf = root / "tests" / "unit" / "test_c.py"
        bf = root / "tests" / "unit" / "BUILD.bazel"
        tf.write_text(body, encoding="utf-8")
        bf.write_text('py_test(name="test_c", srcs=["test_c.py"], deps=[])\n', encoding="utf-8")
        r1 = audit_declarations(root)
        tf.write_text(f"# gazelle:include_dep {cat_dep_label('src_all')}\n" + body, encoding="utf-8")
        r2 = audit_declarations(root)
        bf.write_text(f'py_test(name="test_c", srcs=["test_c.py"], deps=["{cat_dep_label("src_all")}"])\n',
                      encoding="utf-8")
        r3 = audit_declarations(root)
        tf.write_text(f"# gazelle:include_dep {cat_dep_label('all')}\n" + body, encoding="utf-8")
        bf.write_text(f'py_test(name="test_c", srcs=["test_c.py"], deps=["{cat_dep_label("all")}"])\n',
                      encoding="utf-8")
        r4 = audit_declarations(root)
        # §SPEC-072④ 反例三连：存在性读未声明判红；过声明未登记判红；
        # 过声明被保留台账覆盖判绿。
        body_e = ("from pathlib import Path\n"
                  "REPO = Path(__file__).parents[2]\n"
                  "# gazelle:include_dep {dep}\n"
                  "def test_c():\n"
                  "    assert (REPO / 'src').exists()\n")
        tf.write_text(body_e.format(dep=""), encoding="utf-8")
        r5 = audit_declarations(root)
        both = f'["{cat_dep_label("src_all")}", "{cat_dep_label("docs_all")}"]'
        tf.write_text(body_e.format(dep=f"{cat_dep_label('src_all')},{cat_dep_label('docs_all')}"),
                      encoding="utf-8")
        bf.write_text(f'py_test(name="test_c", srcs=["test_c.py"], deps={both})\n', encoding="utf-8")
        r6 = audit_declarations(root)
        r7 = audit_declarations(root, over_allowances={"//tests/unit:test_c": ["docs_all"]})
        ok = ((not r1["ok"]) and (not r2["ok"]) and r3["ok"] and (not r4["ok"])
              and (not r5["ok"]) and (not r6["ok"]) and r7["ok"])
        return {"unmarked_red": not r1["ok"], "unsynced_deps_red": not r2["ok"],
                "exact_category_green": r3["ok"], "overbroad_all_red": not r4["ok"],
                "undeclared_existence_red": not r5["ok"],
                "over_declared_uncovered_red": not r6["ok"],
                "over_declared_ledgered_green": r7["ok"], "ok": ok}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Repo-reading category declaration audit and ledger check")
    ap.add_argument("--project-root", default=None)
    ap.add_argument("--ledger", default=None, help="必要且等价台账 Markdown 路径")
    args = ap.parse_args(argv)
    root = Path(args.project_root or Path(__file__).resolve().parents[2]).resolve()
    if args.ledger:
        res = verify_ledger(root, args.ledger)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1
    res = audit_declarations(root)
    print(json.dumps({k: v for k, v in res.items() if k != "checked"}, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
