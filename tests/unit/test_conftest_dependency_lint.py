"""SEE-1821 CF1 判据⑤：根 conftest 公共依赖背包防回归 lint。

用纯 Python AST 检查根 ``tests/conftest.py``（含函数体等全部位置的
import）：禁 ``import *``、业务/BDD 包 import 必须过窄白名单、且从根
conftest 出发的静态传递闭包在 ``src/godot_qa_toolkit/`` 下不得超上限。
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


def _iter_imports(rel: str, source: str):
    tree = ast.parse(source, filename=rel)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = _resolve_import_from_base(rel, node)
            yield ("from", base, [a.name for a in node.names], node.lineno)
        elif isinstance(node, ast.Import):
            yield ("import", "", [a.name for a in node.names], node.lineno)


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
    if kind == "import":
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
        if kind == "from" and "*" in names:
            violations.append(f"A: {rel}:{lineno} 禁止 import *")
        for mod in _referenced_modules(kind, base, names, index):
            if _is_guarded_module(mod) and mod not in allowed:
                violations.append(f"B: {rel}:{lineno} 非白名单 import {mod}")
    return violations


def _local_targets(
    kind: str, base: str | None, names: list[str], index: dict[str, str]
) -> list[str]:
    if kind == "import":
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
