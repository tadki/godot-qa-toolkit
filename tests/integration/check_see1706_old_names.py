"""SEE-1706 §SPEC-006 ① 清点脚本：旧位置转发模块的引用面必须为 0。

清点两类引用（AST 精确，不吃 docstring 的沿革说明）：

1. **导入语句**：`import` / `from ... import` 指向六个旧模块
   （``mutation.inject`` / ``mutation.godot_gate`` / ``mutation.gutrun`` /
   ``mutation.prewarm_proof`` / ``mutation.worker_session`` /
   ``gherkin.isolation``）——相对导入按所在包的绝对名解析；
2. **补丁目标字符串**：字符串字面量里带旧模块路径且其后带属性名
   （``monkeypatch.setattr("...mutation.inject.spawn_godot", ...)`` 这类）。

用法::

    python3 tests/integration/check_see1706_old_names.py --out refs.json
    python3 tests/integration/check_see1706_old_names.py            # 人读摘要

退出码：0 = 旧名引用为 0 且六个转发模块路径不存在；1 = 仍有引用或模块仍在。
（本脚本不进 pytest，也不接 CI——形状扫描器与真机门是另外两件事。）
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
SCAN_ROOTS = ("src", "tests", "benchmarks")

OLD_MODULES = (
    "godot_qa_toolkit.mutation.inject",
    "godot_qa_toolkit.mutation.godot_gate",
    "godot_qa_toolkit.mutation.gutrun",
    "godot_qa_toolkit.mutation.prewarm_proof",
    "godot_qa_toolkit.mutation.worker_session",
    "godot_qa_toolkit.gherkin.isolation",
)
OLD_SHORT = {
    "godot_qa_toolkit.mutation.inject": "mutation.inject",
    "godot_qa_toolkit.mutation.godot_gate": "mutation.godot_gate",
    "godot_qa_toolkit.mutation.gutrun": "mutation.gutrun",
    "godot_qa_toolkit.mutation.prewarm_proof": "mutation.prewarm_proof",
    "godot_qa_toolkit.mutation.worker_session": "mutation.worker_session",
    "godot_qa_toolkit.gherkin.isolation": "gherkin.isolation",
}

# 补丁目标字符串：旧模块路径 + 属性名（避免命中纯沿革说明里的裸模块名）
_PATCH_TARGET = re.compile(
    r"(?:godot_qa_toolkit\.)?"
    r"(?:mutation|gherkin)\."
    r"(?:inject|godot_gate|gutrun|prewarm_proof|worker_session|isolation)"
    r"\.[A-Za-z_]")
# 子进程脚本字符串里的导入（空格分隔形态：`from X import inject`）
_SCRIPT_IMPORT = re.compile(
    r"from\s+(?:godot_qa_toolkit\.(?:mutation|gherkin)|\.\.?(?:mutation|gherkin))"
    r"\s+import\s+(?:inject|godot_gate|gutrun|prewarm_proof|worker_session"
    r"|isolation)\b")


def _module_name(path: Path) -> str:
    """文件 → 绝对模块名（按 src/ 下的包路径；tests/ 下无包则用相对名）。"""
    try:
        rel = path.resolve().relative_to(SRC.resolve())
    except ValueError:
        rel = None
    if rel is not None:
        parts = list(rel.with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)
    try:
        rel = path.resolve().relative_to(REPO.resolve())
    except ValueError:
        return path.stem
    return ".".join(rel.with_suffix("").parts)


def _package_of(path: Path) -> str:
    """文件所在包的绝对名（相对导入的解析基准）。"""
    name = _module_name(path)
    return name.rsplit(".", 1)[0] if "." in name else name


def _resolve_relative(level: int, module: str | None, package: str) -> str:
    """相对导入 → 绝对模块名（level=1 = 所在包，level=2 = 上一级）。"""
    parts = package.split(".") if package else []
    if level > 1:
        parts = parts[:len(parts) - (level - 1)]
    tail = module.split(".") if module else []
    return ".".join([p for p in parts if p] + tail)


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """模块/类/函数的 docstring 节点 id（沿革说明不算引用）。"""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                out.add(id(body[0].value))
    return out


def _hits_in_file(path: Path) -> list[dict]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        return [{"file": str(path.relative_to(REPO)), "line": 0,
                 "kind": "parse_error", "text": f"{type(exc).__name__}: {exc}"}]
    package = _package_of(path)
    docstrings = _docstring_nodes(tree)
    hits: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for old in OLD_MODULES:
                    if alias.name == old or alias.name.startswith(old + "."):
                        hits.append({"file": str(path.relative_to(REPO)),
                                     "line": node.lineno, "kind": "import",
                                     "text": alias.name,
                                     "module": OLD_SHORT[old]})
        elif isinstance(node, ast.ImportFrom):
            base = (node.module or "")
            absolute = (_resolve_relative(node.level, base, package)
                        if node.level else base)
            for old in OLD_MODULES:
                if absolute == old or absolute.startswith(old + "."):
                    names = ", ".join(a.name for a in node.names)
                    hits.append({"file": str(path.relative_to(REPO)),
                                 "line": node.lineno, "kind": "import_from",
                                 "text": f"{'.' * node.level}{base} -> {names}",
                                 "module": OLD_SHORT[old]})
            # 引用藏在被导入的**名字**里：`from <包> import <旧模块名>`
            for alias in node.names:
                candidate = f"{absolute}.{alias.name}" if absolute \
                    else alias.name
                if candidate in OLD_MODULES:
                    hits.append({"file": str(path.relative_to(REPO)),
                                 "line": node.lineno, "kind": "import_module",
                                 "text": f"{'.' * node.level}{base} -> "
                                        f"{alias.name}",
                                 "module": OLD_SHORT[candidate]})
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docstrings:
                continue
            if _PATCH_TARGET.search(node.value) or _SCRIPT_IMPORT.search(
                    node.value):
                hits.append({"file": str(path.relative_to(REPO)),
                             "line": node.lineno, "kind": "patch_target",
                             "text": node.value,
                             "module": _module_of_target(node.value)})
    return hits


_NAME_TO_MODULE = {
    "inject": "mutation.inject",
    "godot_gate": "mutation.godot_gate",
    "gutrun": "mutation.gutrun",
    "prewarm_proof": "mutation.prewarm_proof",
    "worker_session": "mutation.worker_session",
    "isolation": "gherkin.isolation",
}


def _module_of_target(text: str) -> str:
    match = re.search(
        r"(?:godot_qa_toolkit\.)?"
        r"(?:mutation|gherkin)\."
        r"(?:inject|godot_gate|gutrun|prewarm_proof|worker_session|isolation)",
        text)
    if match:
        return match.group(0)
    script = re.search(r"import\s+(inject|godot_gate|gutrun|prewarm_proof"
                       r"|worker_session|isolation)\b", text)
    if script:
        return _NAME_TO_MODULE.get(script.group(1), "?")
    return "?"


def collect() -> dict:
    """扫描三棵目录 → 清点结果（旧名引用逐条 + 转发模块是否还在）。"""
    hits: list[dict] = []
    for root_name in SCAN_ROOTS:
        root = REPO / root_name
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.py")):
            if ".git" in path.parts or ".venv" in path.parts:
                continue
            hits.extend(_hits_in_file(path))
    modules_present = [m for m in OLD_MODULES
                       if (SRC / Path(*m.split("."))).with_suffix(".py").is_file()]
    per_module: dict[str, int] = {}
    for hit in hits:
        per_module[hit["module"]] = per_module.get(hit["module"], 0) + 1
    return {
        "repo_root": str(REPO),
        "scanned_roots": list(SCAN_ROOTS),
        "old_name_reference_count": len(hits),
        "per_module": per_module,
        "files_touched": sorted({h["file"] for h in hits}),
        "hits": hits,
        "forwarding_modules_present": modules_present,
        "forwarding_module_count": len(modules_present),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=None, help="write the JSON report here")
    args = ap.parse_args(argv)
    report = collect()
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                  encoding="utf-8")
    print(f"old-name references: {report['old_name_reference_count']}")
    for module, count in sorted(report["per_module"].items()):
        print(f"  {module}: {count}")
    print(f"files touched: {len(report['files_touched'])}")
    print(f"forwarding modules still present: "
          f"{report['forwarding_module_count']} "
          f"{report['forwarding_modules_present']}")
    if report["old_name_reference_count"] or report["forwarding_module_count"]:
        print("FAIL: old names must be 0 and the six forwarding modules gone")
        return 1
    print("OK: old-name references 0 and the six forwarding modules deleted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
