"""SEE-1831 §SPEC-007 补丁面门的 src 侧职责块（由 lint_rules_see1831 拆出）。

沿内聚边界归集「src 模块命名空间构建 + 基于它的两条 src 侧判定」：
- src 顶层符号表 ``src_namespace``（kind=def/class/assign/import_src/import_ext）
  与其路径/导入绑定辅助；
- src 侧按值导入小规则 ``src_seam_import_offenders``（接缝名不得被别的模块
  按值导入、既有按值导入处只减不增）；
- 起点清零范围归集 ``bearer_modules`` / ``clearance_scope`` /
  ``clearance_offenders``（承接模块闭包 × 原始定义名集合）。

不依赖补丁事件分类机器，也不进入 ``patch_gate_events`` 的内联热环；全部
公开名字由 ``lint_rules_see1831`` 重导出以保持既有调用方兼容。
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from tests.unit import lint_parse_cache as _CACHE
from tests.unit.lint_rules_see1773 import src_files as _default_src_files
from tests.unit.lint_rules_see1831_classify import (
    _SRC_PREFIX,
    _INSTANCE_TIER,
    _NARROW_TIERS,
)

_SRC_BASELINE_JSON = Path(__file__).parent / "see1831_src_seam_import_baseline.json"
_ZERO_SCOPE_JSON = Path(__file__).parent / "see1831_zero_scope_names.json"


# 接缝登记表：登记名只在定义模块免判（W20）；改表＝改架构承诺，同提交
# 补正反例并更新 docs/contract.md §3.2（初值＝交付口径第 4 条五名字）。
_SEAM_REGISTRY = {
    "godot_qa_toolkit.gutexec.engine": frozenset({
        "spawn_godot", "run_godot", "spawn_resident_worker",
        "spawn_worker_engine"}),
    "godot_qa_toolkit.gutexec.cold": frozenset({"run_once"}),
}


def _src_files_no_gc():
    """共享 src_files() 包装：冷解析期间暂停自动 GC（显式 freeze_once 仍照旧
    执行），免去全树 AST 分配触发的自动代际扫描；缓存命中时代价可忽略。"""
    import gc
    was = gc.isenabled()
    if was:
        gc.disable()
    try:
        return _default_src_files()
    finally:
        if was:
            gc.enable()


def load_src_seam_baseline() -> "dict[str, int]":
    data = json.loads(_SRC_BASELINE_JSON.read_text(encoding="utf-8"))
    return data["baseline"]


def load_zero_scope_names() -> dict:
    return json.loads(_ZERO_SCOPE_JSON.read_text(encoding="utf-8"))


def _tail_module(rel: str) -> str:
    """src 仓相对路径 → 模块全名（__init__.py 归包名本身）。"""
    tail = rel[len(f"src/{_SRC_PREFIX}/"):-3]
    if tail.endswith("/__init__"):
        tail = tail[:-len("/__init__")]
    return _SRC_PREFIX + ("." + tail.replace("/", ".") if tail else "")


def _bind_import_kinds(stmt, table, mset, mod) -> None:
    if isinstance(stmt, ast.Import):
        for a in stmt.names:
            if a.name in mset:
                table[a.asname or a.name.split(".")[0]] = "import_src"
            else:
                table[a.asname or a.name.split(".")[0]] = "import_ext"
    elif isinstance(stmt, ast.ImportFrom):
        level = getattr(stmt, "level", 0) or 0
        base = stmt.module or ""
        if level:
            pkg = mod.split(".")
            pkg = pkg[:len(pkg) - (level - 1)] if level > 1 else pkg
            base = ".".join(pkg) + "." + base if base else ".".join(pkg)
        for a in stmt.names:
            full = f"{base}.{a.name}" if base else a.name
            if full in mset:
                table[a.asname or a.name] = "import_src"
            elif base.startswith(_SRC_PREFIX):
                table[a.asname or a.name] = "import_src"
            else:
                table[a.asname or a.name] = "import_ext"


def _top_level_binders(stmt, depth, mset):
    """顶层绑定语句；条件块（try/if）向下一至三层收集（延迟导入门面）。"""
    if depth <= 0:
        return []
    if isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Assign,
                         ast.AnnAssign, ast.FunctionDef,
                         ast.AsyncFunctionDef, ast.ClassDef)):
        return [stmt]
    out: list = []
    if isinstance(stmt, (ast.Try, ast.If)):
        for s in list(stmt.body) + list(getattr(stmt, "orelse", [])) \
                + list(getattr(stmt, "finalbody", [])):
            out.extend(_top_level_binders(s, depth - 1, mset))
        for h in getattr(stmt, "handlers", []):
            for s in h.body:
                out.extend(_top_level_binders(s, depth - 1, mset))
    return out


def src_namespace(files_s):
    """derived：({模块路径: {名字: 种类}})。种类 def/class/assign/
    import_src/import_ext——符号存在性与档位归类（defined_public /
    reexported / 标准库出口不判）的唯一数据源；只遍历缓存 AST 的顶层
    body，不重新解析文本（交付口径第 9 条）。"""
    def compute():
        mset: set = set()
        ns: dict = {}
        for rel, tree in files_s:
            if not rel.startswith(f"src/{_SRC_PREFIX}/"):
                continue
            mod = _tail_module(rel)
            mset.add(mod)
            table: dict = {}
            for st in getattr(tree, "body", []):
                # 快路径：直接 binder 免函数调用；只有 Try/If 需要递归
                # 下钻（延迟导出门面）。
                if st.__class__ in (ast.Try, ast.If):
                    binders = _top_level_binders(st, 3, mset)
                elif isinstance(st, (ast.Import, ast.ImportFrom, ast.Assign,
                                     ast.AnnAssign, ast.FunctionDef,
                                     ast.AsyncFunctionDef, ast.ClassDef)):
                    binders = (st,)
                else:
                    binders = ()
                for b in binders:
                    if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        table[b.name] = "def"
                    elif isinstance(b, ast.ClassDef):
                        table[b.name] = "class"
                    elif isinstance(b, (ast.Import, ast.ImportFrom)):
                        _bind_import_kinds(b, table, mset, mod)
                    elif isinstance(b, (ast.Assign, ast.AnnAssign)):
                        targets = b.targets if isinstance(b, ast.Assign) \
                            else [b.target]
                        for t in targets:
                            if isinstance(t, ast.Name) \
                                    and not t.id.startswith("__"):
                                table[t.id] = "assign"
            ns[mod] = table
        return mset, ns

    return _CACHE.derived("see1831.src_ns", files_s, compute)


def _resolve_from_module(importer_mod, node, mset):
    """ImportFrom 的来源模块（含相对导入）；不是确定模块时返回 None。"""
    level = getattr(node, "level", 0) or 0
    base = node.module or ""
    if level == 0:
        return base or None
    if not importer_mod:
        return None
    pkg = importer_mod.split(".")
    pkg = pkg[:len(pkg) - (level - 1)] if level > 1 else pkg
    if base:
        cand = ".".join(pkg) + "." + base
        while cand not in mset and "." in cand:
            cand = cand.rsplit(".", 1)[0]
        return cand if cand in mset else None
    while ".".join(pkg) not in mset and len(pkg) > 1:
        pkg = pkg[:-1]
    joined = ".".join(pkg)
    return joined if joined in mset else None


def src_seam_by_value_imports(files_s) -> "dict[str, int]":
    """登记接缝名的按值导入处（src 侧基线唯一数据源，交付口径第 6 条）。

    预筛：文件文本不含任一登记接缝名则整文件跳过（接缝名是按值导入的
    必要标识符，标识符级严格超集），绝大多数 src 文件免 walk。"""
    def compute():
        mset, _ns = src_namespace(files_s)
        seam_names = {n for names in _SEAM_REGISTRY.values() for n in names}
        counts: dict = {}
        for rel, tree in files_s:
            if not rel.startswith(f"src/{_SRC_PREFIX}/"):
                continue
            text = _CACHE.tree_text(tree)
            if text is not None and not any(n in text for n in seam_names):
                continue
            importer = _tail_module(rel)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                target = _resolve_from_module(importer, node, mset)
                if target is None:
                    continue
                for name in _SEAM_REGISTRY.get(target, ()):
                    for a in node.names:
                        if a.name == name:
                            key = f"{importer}|{target}|{name}"
                            counts[key] = counts.get(key, 0) + 1
        return counts

    return _CACHE.derived("see1831.src_seam_by_value_imports", files_s, compute)


def src_seam_import_offenders(files_s=None,
                              baseline=None) -> "list[str]":
    """门首提交后登记的接缝名不得被别的模块按值导入；既有按值导入处进
    只减不增基线（规则代码从 JSON 读取，不在代码里另写集合）。"""
    if files_s is None:
        files_s = _src_files_no_gc()
    if baseline is None:
        baseline = load_src_seam_baseline()
    counts = src_seam_by_value_imports(files_s)
    problems: list = []
    for key in sorted(counts):
        n = counts[key]
        b = baseline.get(key)
        if b is None:
            problems.append(
                f"{key.replace('|', ' :: ')}: 接缝名被按值导入且未登记"
                "（src 侧小规则）—— 改为模块属性访问，或经 Leader 复核登记")
        elif n > b:
            problems.append(
                f"{key.replace('|', ' :: ')}: 按值导入 {b}→{n} 处上升"
                "（src 侧基线只减不增）")
    for key in sorted(set(baseline) - set(counts)):
        problems.append(
            f"{key.replace('|', ' :: ')}: src 侧基线条目已无对应按值导入"
            "（陈旧）—— 从 see1831_src_seam_import_baseline.json 摘除")
    return problems


def bearer_modules(files_s=None, origin_names=None) -> "set[str]":
    """承接模块：当前 src 树顶层含有任一原始定义名（def/class）的模块
    （动态闭包，方案 §2.6；不绑模块名）。"""
    if files_s is None:
        files_s = _src_files_no_gc()
    if origin_names is None:
        origin_names = set(load_zero_scope_names()["names"])
    _, ns = src_namespace(files_s)
    bearers: set = set()
    for mod, table in ns.items():
        for name, kind in table.items():
            if kind in ("def", "class") and name in origin_names:
                bearers.add(mod)
                break
    return bearers


def clearance_scope(events, origin_names, bearers) -> "dict[str, int]":
    """动态闭包谓词：非 opaque/unattributed/instance 档、符号 ∈ 原始定
    义名集合、目标模块 ∈ 承接模块的键（登记名在分类期已免判，天然不在
    事件里；opaque/归属未明/实例三档不在清零范围，交付口径第 5 条）。"""
    scope: dict = {}
    for key, n in events.items():
        tier, _rel, mod, sym = key.split("|", 3)
        if tier in _NARROW_TIERS or tier == _INSTANCE_TIER:
            continue
        if sym in origin_names and mod in bearers:
            scope[key] = n
    return scope


def clearance_offenders(events, origin_names=None, bearers=None) -> dict:
    """清零核对：范围内现存键（第④批逐批缩减到空即 §SPEC-008 完成）。"""
    if origin_names is None:
        origin_names = set(load_zero_scope_names()["names"])
    if bearers is None:
        bearers = bearer_modules(files_s=_src_files_no_gc(),
                                 origin_names=origin_names)
    scope = clearance_scope(events, origin_names, bearers)
    return {"remaining": scope, "remaining_keys": len(scope),
            "remaining_events": sum(scope.values())}
