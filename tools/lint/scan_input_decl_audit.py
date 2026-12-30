"""§SPEC-047 目录类别统一声明机器审计与纯对照判定（纯静态/纯函数，沙箱可跑）。

类别约定（Owner 2026-12-30 最新指令：范围按目录类别，由结构自动决定）：
- 类别键为顶级目录类别 ``src_all``（src 目录这一类）、``tests_all``（tests 目录这一类）、
  ``docs_all``、``tools_all`` 等，加 ``root_all``（根包直属文件）、``all``（整仓，仅跨类都读才挂）；
- 读仓测试在自身 ``.py`` 顶部声明 ``# gazelle:include_dep //:cat_<类别>_info``；
  Gazelle 自动生成目标 ``deps``。
- 本模块提供：
  1. ``required_categories_for_source``：从 AST 字面路径/扫描目录 + 1 层被加载的
     ``tests/integration`` 检查脚本扫描根推导所需目录类别集（目录类别语义）；
  2. ``audit_declarations``：核对 ``.py`` 声明不遗漏 AST 所需类别、不过度挂 ``all``、
     类别键合法、且 BUILD ``deps`` 已由 Gazelle 同步；
  3. ``synthetic_audit_selftest`` 多态合成负控、``eval_red_probe`` 纯判定及其负控。
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import tempfile

_MARKER_RE = re.compile(r"#\s*gazelle:include_dep\s+([^\s#]+)")
KNOWN_ROOT_TOPS = ("src", "tests", "docs", "tools", "scripts", "features",
                   "benchmarks", "bazel", "evidence", ".github")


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
    if top in ("", ".") or top.startswith(".") and top != ".github":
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

    def __init__(self, file_rel: str):
        self.file_rel = file_rel.replace("\\", "/")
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
            if l and isinstance(node.right, ast.Constant) and isinstance(node.right.value, str):
                p = _norm_rel(os.path.join(l[1], node.right.value))
                return ("dir", p) if not os.path.splitext(p)[1] else ("file", p)
        return None

    def visit_FunctionDef(self, node):  # noqa: N802
        saved = dict(self.env)
        for a in node.args.args + node.args.kwonlyargs:
            self.env.pop(a.arg, None)
        for stmt in node.body:
            self.visit(stmt)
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
            if nm in ("src_files", "iter_src_py", "src_module_set"):
                self.scans.add("src")
            elif nm == "py_line_counts":
                self.scans.add("src")
                self.scans.add("tests")
            elif nm in ("tests_files", "_iter_test_py", "iter_test_py"):
                self.scans.add("tests")
        base = self._val(node.func.value) if isinstance(node.func, ast.Attribute) else None
        if nm in ("rglob", "glob") and base:
            d = self._dir_of(base)
            if d is not None and (d == "" or not os.path.splitext(os.path.basename(d))[1]):
                self.scans.add(d)
        elif nm in ("read_text", "read_bytes") and base and base[1]:
            if base[0] == "file" or os.path.splitext(base[1])[1]:
                self.files.add(base[1])
        elif nm in ("read_text", "read_bytes") and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.BinOp):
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
        if nm == "walk" and node.args:
            av = self._val(node.args[0])
            if av and av[0] == "dir":
                self.scans.add(av[1])
        if nm == "spec_from_file_location" and len(node.args) >= 2:
            av = self._val(node.args[1])
            if av and av[1]:
                self.files.add(av[1])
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
                # cwd 只是子进程工作目录，不是被扫描目录，不据 cwd 推导整仓 all
        self.generic_visit(node)


def required_categories_for_source(text: str, file_rel: str,
                                   valid_cats: set[str] | None = None,
                                   repo_root: Path | None = None) -> tuple[set[str], list[str], list[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(), [], []
    v = RepoReadVisitor(file_rel)
    v.visit(tree)
    files = sorted(f for f in v.files if f and not f.startswith("/") and f != file_rel)
    scans = sorted(s for s in v.scans if s is not None and not s.startswith("/"))
    # 1 层展开测试按路径调起的 integration checker 脚本的内部扫描目录
    scripts = [f for f in files if f.startswith("tests/integration/") and f.endswith(".py")
               and not os.path.basename(f).startswith("test_")]
    if repo_root is not None:
        for srel in scripts[:4]:
            sp = Path(repo_root) / srel
            if sp.is_file():
                try:
                    sv = RepoReadVisitor(srel)
                    sv.visit(ast.parse(sp.read_text(encoding="utf-8")))
                    for sd in sv.scans:
                        if not sd.startswith("/"):
                            scans.append(sd)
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
        # spec_from_file_location 动态加载的仓内模块自身常 import godot_qa_toolkit.*，需 src 类别 runfiles
        cats.add(category_for_scan("src", valid))
    return cats, files[:12], scans[:12]


def _build_deps_map(root: Path) -> dict[str, set[str]]:
    deps: dict[str, set[str]] = {}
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
            fname = call.func.id if isinstance(call.func, ast.Name) else (
                call.func.attr if isinstance(call.func, ast.Attribute) else "")
            if fname not in ("py_test", "pytest_test"):
                continue
            kws = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            nm = kws.get("name")
            if not (isinstance(nm, ast.Constant) and isinstance(nm.value, str)):
                continue
            label = f"//{pkg}:{nm.value}" if pkg else f"//:{nm.value}"
            vals: set[str] = set()
            dn = kws.get("deps")
            if isinstance(dn, ast.List):
                for e in dn.elts:
                    if isinstance(e, ast.Constant) and isinstance(e.value, str):
                        v = e.value
                        vals.add(v if v.startswith("//") else (f"//{pkg}:{v[1:]}" if v.startswith(":") and pkg else v))
            deps[label] = vals
    return deps


def _test_files(root: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames
                             if d != "__pycache__" and not d.startswith(".") and not d.startswith("bazel-"))
        for fn in filenames:
            if fn.startswith("test_") and fn.endswith(".py"):
                out.append(os.path.relpath(os.path.join(dirpath, fn), str(root)).replace("\\", "/"))
    return sorted(out)


def audit_declarations(repo_root, project_root=None) -> dict:
    root = Path(project_root or repo_root).resolve()
    deps_map = _build_deps_map(root)
    cat_keys = _valid_cats(root)
    targets = set(deps_map)
    checked, violations = [], []
    for rel in _test_files(root):
        pkg_dir = os.path.dirname(rel).replace("\\", "/")
        label = f"//{pkg_dir}:{Path(rel).stem}"
        if label not in targets:
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        req, sample_f, sample_s = required_categories_for_source(text, rel, cat_keys, root)
        declared = declared_cats(text)
        dep_labels = {cat_dep_label(c) for c in declared}
        build_deps = deps_map.get(label, set())
        reasons = []
        missing = req - declared
        if missing:
            reasons.append(f"under_declared_categories={sorted(missing)}")
        if "all" in declared and "all" not in req:
            reasons.append("unjustified_whole_repo_all_category (no root-wide scan detected)")
        bad_keys = sorted(c for c in declared if cat_keys and c not in cat_keys)
        if bad_keys:
            reasons.append(f"unknown_category_keys={bad_keys}")
        if not (dep_labels <= build_deps):
            reasons.append("declared_cat_deps_missing_in_BUILD_deps (run bazel run //:gazelle)")
        entry = {"target": label, "file": rel, "required_cats": sorted(req),
                 "declared_cats": sorted(declared),
                 "sample_reads": (sample_f + sample_s)[:8], "reasons": reasons}
        if req or declared:
            checked.append(entry)
        if reasons:
            violations.append(entry)
    return {"ok": not violations, "checked_count": len(checked),
            "violations": violations, "checked": checked}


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
            'CAT_SPECS = {"src_all": {"labels": []}, "all": {"labels": []}}\n', encoding="utf-8")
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
        ok = (not r1["ok"]) and (not r2["ok"]) and r3["ok"] and (not r4["ok"])
        return {"unmarked_red": not r1["ok"], "unsynced_deps_red": not r2["ok"],
                "exact_category_green": r3["ok"], "overbroad_all_red": not r4["ok"], "ok": ok}
