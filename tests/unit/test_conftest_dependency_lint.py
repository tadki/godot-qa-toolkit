"""SEE-1821 CF1 判据⑤：根 conftest 公共依赖背包防回归 lint。

用纯 Python AST 检查根 ``tests/conftest.py``（含函数体等全部位置的
import 与动态 import）：禁 ``import *``、业务/BDD 包 import（含
``import_module``/``__import__`` 字面量）必须过窄白名单，非字面量动态
import 判违规，且静态传递闭包在 ``src/godot_qa_toolkit/`` 下不得超上限。
"""

from __future__ import annotations

import ast
from collections import deque
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).parents[2]
ROOT_CONFTEST_PATHS = ("tests/conftest.py",)

# 根 conftest 仅剩 _perf_budget_isolated / pin_perf_cores 两个夹具需要
# perf.sample_snapshot / reset_snapshot_cache；按精确模块路径放行。
ALLOWED_ROOT_CONFTEST_IMPORTS = frozenset({
    "godot_qa_toolkit.gutexec.perf",
})

# 实测静态 src 闭包 N=8（perf/_perf_ledger/_perf_model/_perf_probe/
# _perf_run/_perf_entry/engine/_launch_ledger）+ 2 余量，且严于 ≤15 上限。
MAX_SRC_CLOSURE_FILES = 10


def _module_name(rel: str) -> str | None:
    p = PurePosixPath(rel)
    parts = p.parts
    if not parts or parts[0] not in ("src", "tests"):
        return None
    stem_parts = parts[1:] if parts[0] == "src" else parts
    if not stem_parts:
        return None
    if p.name == "__init__.py":
        mid = list(stem_parts[:-1])
    else:
        last = stem_parts[-1]
        if not last.endswith(".py"):
            return None
        mid = list(stem_parts[:-1]) + [last[:-3]]
    if not mid:
        return None
    return ".".join(mid)


def _package_parts_for(rel: str) -> list[str]:
    mod = _module_name(rel)
    if mod is None:
        return []
    parts = mod.split(".")
    if PurePosixPath(rel).name == "__init__.py":
        return parts
    return parts[:-1]


def _index_sources(sources: dict[str, str]) -> dict[str, str]:
    index: dict[str, str] = {}
    for rel in sorted(sources):
        if not rel.endswith(".py"):
            continue
        mod = _module_name(rel)
        if mod is not None:
            index[mod] = rel
    return index


def _resolve_import_from_base(rel: str, node: ast.ImportFrom) -> str | None:
    # 相对 ImportFrom 换算：按受检文件所在包的绝对路径回退 level-1 层。
    # 根 tests/conftest.py 的包路径是 tests（tests/__init__.py 在位），
    # 故 level=1 的 `from .bdd.plugin import X` 解析为 tests.bdd.plugin。
    if node.level:
        pkg = _package_parts_for(rel)
        drop = node.level - 1
        if drop > len(pkg):
            return None
        base_parts = list(pkg[: len(pkg) - drop]) if drop else list(pkg)
        if node.module:
            base_parts.extend(node.module.split("."))
        return ".".join(base_parts) or None
    return node.module or None


def _import_func_names(tree: ast.AST) -> set[str]:
    """收集 import_module 的裸调用绑定名（含 from importlib import ... as 别名）。"""
    names = {"import_module", "__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for alias in node.names:
                if alias.name == "import_module":
                    names.add(alias.asname or alias.name)
    return names


def _is_dynamic_call(func: ast.expr, bare_names: set[str]) -> bool:
    if isinstance(func, ast.Attribute):
        return func.attr in ("import_module", "__import__")
    return isinstance(func, ast.Name) and func.id in bare_names


def _is_literal_tuple_loop_var(tree: ast.AST, call: ast.Call, arg: ast.expr) -> bool:
    # 存量例外：_see1819_clear_lru_caches 内 `for modname in (<字面量元组>)`
    # 的循环变量只在闭集字面量内取值做 cache_clear，非外部变量拼接；不产闭包边。
    # 仅匹配包住 call 的最内层同名循环，且循环体内无重赋值、同名绑定或嵌套 def/lambda。
    if not isinstance(arg, ast.Name):
        return False
    loops = [n for n in ast.walk(tree) if isinstance(n, ast.For)
             and isinstance(n.target, ast.Name) and n.target.id == arg.id
             and any(c is call for s in n.body for c in ast.walk(s))]
    if not loops:
        return False
    node = min(loops, key=lambda n: sum(1 for _ in ast.walk(n)))
    if not (isinstance(node.iter, (ast.Tuple, ast.List)) and node.iter.elts and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value
            for e in node.iter.elts)):
        return False
    body_nodes = [c for s in node.body for c in ast.walk(s)]
    if any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) for n in body_nodes):
        return False
    if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == arg.id and n is not node.target
           for n in body_nodes):
        return False
    return not any(
        (isinstance(n, ast.ExceptHandler) and n.name == arg.id)
        or (isinstance(n, (ast.Import, ast.ImportFrom)) and any(
            (a.asname or a.name.split(".")[0]) == arg.id for a in n.names))
        for n in body_nodes
    )


def _iter_imports(rel: str, source: str):
    tree = ast.parse(source, filename=rel)
    bare_names = _import_func_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = _resolve_import_from_base(rel, node)
            yield ("from", base, [a.name for a in node.names], node.lineno)
        elif isinstance(node, ast.Import):
            yield ("import", "", [a.name for a in node.names], node.lineno)
        elif isinstance(node, ast.Call) and _is_dynamic_call(node.func, bare_names):
            if (node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str) and node.args[0].value):
                yield ("dyn", "", [node.args[0].value], node.lineno)
            elif not _is_literal_tuple_loop_var(tree, node, node.args[0] if node.args else node.func):
                yield ("dyn_nonliteral", "", [], node.lineno)


def _is_guarded_module(mod: str) -> bool:
    return (
        mod == "godot_qa_toolkit"
        or mod.startswith("godot_qa_toolkit.")
        or mod == "tests.bdd"
        or mod.startswith("tests.bdd.")
    )


def _referenced_modules(
    kind: str, base: str | None, names: list[str], index: dict[str, str]
) -> list[str]:
    if kind in ("import", "dyn"):
        return list(names)
    if not base:
        return []
    if "*" in names:
        return [base]
    out: list[str] = []
    for name in names:
        cand = f"{base}.{name}"
        target = cand if cand in index else base
        if target not in out:
            out.append(target)
    return out


def _lint_import_rules(
    rel: str,
    source: str,
    index: dict[str, str],
    allowed: frozenset[str],
) -> list[str]:
    violations: list[str] = []
    for kind, base, names, lineno in _iter_imports(rel, source):
        if kind == "dyn_nonliteral":
            violations.append(f"D: {rel}:{lineno} 根 conftest 禁止非字面量动态 import")
            continue
        if kind == "from" and "*" in names:
            violations.append(f"A: {rel}:{lineno} 禁止 import *")
        for mod in _referenced_modules(kind, base, names, index):
            if _is_guarded_module(mod) and mod not in allowed:
                violations.append(f"B: {rel}:{lineno} 非白名单 import {mod}")
    return violations


def _local_targets(
    kind: str, base: str | None, names: list[str], index: dict[str, str]
) -> list[str]:
    if kind in ("import", "dyn"):
        return [n for n in names if n in index]
    if not base:
        return []
    out: list[str] = []
    if "*" in names:
        if base in index:
            out.append(base)
        return out
    for name in names:
        cand = f"{base}.{name}"
        if cand in index:
            target = cand
        elif base in index:
            target = base
        else:
            continue
        if target not in out:
            out.append(target)
    return out


def src_closure_count(
    sources: dict[str, str],
    root_paths: tuple[str, ...] = ROOT_CONFTEST_PATHS,
) -> int:
    """从根 conftest 出发静态 BFS，返回可达 src/godot_qa_toolkit 文件数。"""
    index = _index_sources(sources)
    visited: set[str] = set()
    queue: deque[str] = deque()
    for rel in root_paths:
        if rel in sources and rel not in visited:
            visited.add(rel)
            queue.append(rel)
    while queue:
        rel = queue.popleft()
        for kind, base, names, _lineno in _iter_imports(rel, sources[rel]):
            for mod in _local_targets(kind, base, names, index):
                tgt = index[mod]
                if tgt not in visited:
                    visited.add(tgt)
                    queue.append(tgt)
    return sum(
        1
        for rel in visited
        if rel.startswith("src/godot_qa_toolkit/") and rel.endswith(".py")
    )


def lint_conftest_dependency(
    sources: dict[str, str],
    root_paths: tuple[str, ...] = ROOT_CONFTEST_PATHS,
    allowed: frozenset[str] = ALLOWED_ROOT_CONFTEST_IMPORTS,
    max_src_closure: int = MAX_SRC_CLOSURE_FILES,
) -> list[str]:
    index = _index_sources(sources)
    violations: list[str] = []
    for rel in root_paths:
        source = sources.get(rel)
        if source is None:
            violations.append(f"B: 缺少受检根文件 {rel}")
            continue
        violations.extend(_lint_import_rules(rel, source, index, allowed))
    closure = src_closure_count(sources, root_paths)
    if closure > max_src_closure:
        violations.append(
            f"C: 根 conftest 静态 src 闭包 {closure} 文件 > 上限 {max_src_closure}"
        )
    return violations


def load_repo_sources(root: Path = REPO_ROOT) -> dict[str, str]:
    sources: dict[str, str] = {}
    for base in ("src", "tests"):
        base_dir = root / base
        if not base_dir.is_dir():
            continue
        for p in sorted(base_dir.rglob("*.py")):
            sources[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return sources


def test_real_root_conftest_passes_lint() -> None:
    sources = load_repo_sources()
    assert lint_conftest_dependency(sources) == []
    assert src_closure_count(sources) <= MAX_SRC_CLOSURE_FILES


def test_rejects_top_level_non_whitelisted_import() -> None:
    sources = {
        "tests/conftest.py": "from godot_qa_toolkit.attrmap import map_source\n",
    }
    violations = lint_conftest_dependency(sources)
    assert any(
        v.startswith("B:") and "godot_qa_toolkit.attrmap" in v
        for v in violations
    )


def test_rejects_function_local_non_whitelisted_import() -> None:
    sources = {
        "tests/conftest.py": (
            "def _hidden():\n"
            "    import godot_qa_toolkit.mutation.planner\n"
        ),
    }
    violations = lint_conftest_dependency(sources)
    assert any(
        v.startswith("B:") and "godot_qa_toolkit.mutation.planner" in v
        for v in violations
    )


def test_rejects_star_import() -> None:
    sources = {"tests/conftest.py": "from tests.bdd.plugin import *\n"}
    violations = lint_conftest_dependency(sources)
    assert any(v.startswith("A:") and "import *" in v for v in violations)


def test_rejects_relative_import_to_bdd_plugin() -> None:
    sources = {"tests/conftest.py": "from .bdd.plugin import config\n"}
    violations = lint_conftest_dependency(sources)
    assert any(
        v.startswith("B:") and "tests.bdd.plugin" in v for v in violations
    )


def test_whitelisted_light_import_allowed() -> None:
    sources = {
        "tests/conftest.py": "from godot_qa_toolkit.gutexec import perf\n",
        "src/godot_qa_toolkit/gutexec/perf.py": "import os\n",
    }
    assert lint_conftest_dependency(sources) == []
    assert src_closure_count(sources) == 1


def test_rejects_static_closure_over_limit() -> None:
    sources = {
        "tests/conftest.py": "from godot_qa_toolkit import a0\n",
    }
    chain_len = MAX_SRC_CLOSURE_FILES + 1
    for i in range(chain_len):
        if i + 1 < chain_len:
            body = f"from godot_qa_toolkit import a{i + 1}\n"
        else:
            body = "import os\n"
        sources[f"src/godot_qa_toolkit/a{i}.py"] = body
    violations = lint_conftest_dependency(
        sources, allowed=frozenset({"godot_qa_toolkit"})
    )
    assert any(
        v.startswith("C:") and str(chain_len) in v for v in violations
    )


def test_whitelist_and_closure_cap_stay_narrow() -> None:
    assert ALLOWED_ROOT_CONFTEST_IMPORTS <= {"godot_qa_toolkit.gutexec.perf"}
    assert MAX_SRC_CLOSURE_FILES <= 15


def test_dynamic_import_rules_and_closure() -> None:
    for src in (
        'import importlib\nimportlib.import_module("godot_qa_toolkit.attrmap.map_source")\n',
        'from importlib import import_module\nimport_module("tests.bdd.plugin")\n',
        '__import__("godot_qa_toolkit.mutation.planner")\n',
        'def f():\n    import importlib\n    importlib.import_module("godot_qa_toolkit.attrmap.map_source")\n',
        'from importlib import import_module as im\nim("tests.bdd.plugin")\n',
    ):
        assert any(v.startswith("B:") for v in lint_conftest_dependency({"tests/conftest.py": src})), src
    for src in (
        "import importlib\nimportlib.import_module(name_var)\n",
        "from importlib import import_module\nimport_module()\n",
        '__import__("tests.bdd." + "plugin")\n',
        '__import__(f"{mod}")\n',
    ):
        assert any(v.startswith("D:") for v in lint_conftest_dependency({"tests/conftest.py": src})), src
    # 动态字面量拉入 src 模块文件与包 __init__ 均计入闭包。
    chain = {
        "tests/conftest.py": ('import importlib\n'
                              'importlib.import_module("godot_qa_toolkit.pkg.a")\n'
                              'importlib.import_module("godot_qa_toolkit.pkg")\n'),
        "src/godot_qa_toolkit/pkg/__init__.py": "",
        "src/godot_qa_toolkit/pkg/a.py": "from godot_qa_toolkit.pkg import b\n",
        "src/godot_qa_toolkit/pkg/b.py": 'import importlib\nimportlib.import_module("godot_qa_toolkit.pkg.c")\n',
        "src/godot_qa_toolkit/pkg/c.py": "import os\n",
    }
    assert src_closure_count(chain) == 4
    allowed = {
        "tests/conftest.py": ('import importlib\n'
                              'importlib.import_module("godot_qa_toolkit.gutexec.perf")\n'
                              'importlib.import_module("json")\n'),
        "src/godot_qa_toolkit/gutexec/perf.py": "import os\n",
    }
    assert lint_conftest_dependency(allowed) == []
    assert src_closure_count(allowed) == 1
    for bad_loop in (
        'import importlib\nfor modname in ("json",):\n    modname = "godot_qa_toolkit.attrmap.map_source"\n    importlib.import_module(modname)\n',
        'import importlib\nfor modname in ("json",):\n    modname = name_from_outside\n    importlib.import_module(modname)\n',
        'import importlib\nfor modname in ("json",):\n    for modname in ("json2",):\n        pass\n    importlib.import_module(modname)\n',
        'import importlib\nfor modname in ("json",):\n    with open("p") as modname:\n        importlib.import_module(modname)\n',
        'import importlib\nfor modname in ("json",):\n    def f(modname=modname):\n        return importlib.import_module(modname)\n',
    ):
        v = lint_conftest_dependency({"tests/conftest.py": bad_loop})
        assert any(x.startswith("D:") for x in v), (bad_loop, v)
    stock_loop = (
        "import importlib\n"
        "def _clear():\n"
        "    for modname in (\"godot_qa_toolkit.attrmap.map_source\", \"os\"):\n"
        "        try:\n"
        "            mod = importlib.import_module(modname)\n"
        "        except Exception:\n"
        "            pass\n"
    )
    stock_v = lint_conftest_dependency({"tests/conftest.py": stock_loop})
    assert not any(x.startswith("D:") for x in stock_v), stock_v
