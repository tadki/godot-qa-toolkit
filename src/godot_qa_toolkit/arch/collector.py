"""Pure Core 架构守卫 collector（SEE-1426 P1，§SPEC-1426-01/02）。

gdtoolkit AST 静态检查，沿 complexity collector/gate 模式：collector 只产出
结构化违规事实（file/line/rule/message），判定留给 gate。规则 v1：
- core/extends-whitelist：顶层 extends 只允许白名单基类（RefCounted/
  Resource 等纯数据/纯逻辑），继承 Node 系即违规（Pure Core 与场景树解耦）。
- no-engine-api：禁引用引擎单例/场景树入口——Node/SceneTree/Engine/Input/
  get_tree/get_node 等裸标识符或调用。
- no-bare-global-random：禁裸全局随机（randi/randf/randfn 及 range 版本、
  randomize）——Pure Core 必须显式注入 RandomNumberGenerator 或种子。

行号取自 lark Token（gdtoolkit 的 tree Meta 为 empty，token.line 是唯一
可靠行号源——本机实测）。规则 id 开放枚举（contract §7 加法演进）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from gdtoolkit.parser import parser
from lark.exceptions import LarkError

from godot_qa_toolkit.complexity.convert_errors import convert_and_validate

RULE_EXTENDS = "core/extends-whitelist"
RULE_ENGINE = "no-engine-api"
RULE_RANDOM = "no-bare-global-random"

# core/ 下允许的 extends 白名单：RefCounted 与 Resource 系纯数据/纯逻辑基类。
# 名单开放枚举：后续按定案修订追加（contract §7 加法）。
CORE_EXTENDS_WHITELIST = frozenset({
    "RefCounted", "Resource", "Object",
    "JSON", "AStar2D", "AStar3D", "AStarGrid2D",
    "Curve", "Curve2D", "Curve3D", "Gradient",
})

# 禁引用的引擎全局/单例与场景树入口（裸标识符或调用 callee 均算）。
FORBIDDEN_ENGINE_IDENTIFIERS = frozenset({
    "Node", "Node2D", "Node3D", "SceneTree", "Engine", "Input",
    "Viewport", "CanvasItem", "get_tree", "get_node", "get_viewport",
    "add_child", "remove_child", "queue_free", "is_inside_tree",
})

# 裸全局随机函数：Pure Core 必须显式 RNG/Seed 注入，任何直接引用即违规。
# §SPEC-1426-26：seed() 全局种子函数同样收录（开放枚举加法演进）。
BARE_GLOBAL_RANDOM = frozenset({
    "randi", "randf", "randfn", "randi_range", "randf_range", "randomize",
    "seed",
})


@dataclass(frozen=True)
class ArchViolation:
    file: str
    line: int
    rule: str
    message: str


def collect_file(path: str | Path) -> tuple[list[ArchViolation], str | None]:
    """Collect one .gd file. Returns (violations, error) — error 非空表示
    无法解析（结构性失败，gate 计 failure，不静默跳过）。"""
    p = Path(path)
    try:
        src = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [], f"unreadable: {e}"
    try:
        tree = parser.parse(src)
    except LarkError as e:
        # SEE-1769 §SPEC-009: gdtoolkit parse failures share the named
        # convert_error classification with complexity/parity; a real read
        # failure stays unreadable above.
        _, diag = convert_and_validate(src, str(p))
        if diag is not None:
            return [], diag
        return [], f"convert_error: GDScript parse failed for {p}: " \
                   f"{type(e).__name__}: {e}"
    except OSError as e:
        return [], f"unreadable: {e}"

    violations: list[ArchViolation] = []
    # 基类 token 每文件只遍历一次（登记项：原先 extends 与 tokens 两检查
    # 各遍历一次同棵树）；id(tok) 身份排除保留——按值判等会让「同名 token
    # 的其他出现位」逃过 no-engine-api，非零行为等价。
    base_tokens = _extends_base_tokens(tree)
    violations.extend(_check_extends(tree, p, base_tokens))
    violations.extend(_check_tokens(tree, p, base_tokens))
    violations.extend(_check_seed_calls(tree, p))
    return violations, None


def _extends_base_tokens(tree) -> list:  # noqa: ANN001 — lark Tree
    """整棵树里所有 extends 基类 token（SEE-1667 A-BUG-02：两行写法的
    extends_stmt 在顶层与 class_def 内嵌两种位置；同行写法是
    classname_extends_stmt，整棵树没有 extends_stmt）。基类 token =
    extends_stmt 首个带行号 token；同行写法取 `extends` 后第一个 token。"""
    bases: list = []

    def _walk(node) -> None:  # noqa: ANN001
        if not hasattr(node, "children"):
            return
        data = getattr(node, "data", "")
        if data == "extends_stmt":
            for tok in node.scan_values(lambda v: hasattr(v, "line")):
                bases.append(tok)
                break
        elif data == "classname_extends_stmt":
            toks = [t for t in node.scan_values(lambda v: hasattr(v, "line"))]
            for i, tok in enumerate(toks):
                if str(tok.value) == "extends" and i + 1 < len(toks):
                    bases.append(toks[i + 1])
                    break
        for child in node.children:
            if hasattr(child, "data"):
                _walk(child)

    _walk(tree)
    return bases


def _check_extends(tree, p: Path,
                   base_tokens: list) -> list[ArchViolation]:  # noqa: ANN001 — lark Tree
    """extends 基类 = extends 子树里的第一个 NAME token（gdtoolkit 把
    基类名编码为 token，Meta 无行号——继承 token 自带 line）。"""
    out: list[ArchViolation] = []
    for tok in base_tokens:
        base = str(tok.value)
        if base not in CORE_EXTENDS_WHITELIST:
            out.append(ArchViolation(
                file=str(p), line=int(tok.line), rule=RULE_EXTENDS,
                message=f"extends {base} is not in the Pure Core whitelist",
            ))
    return out


def _check_tokens(tree, p: Path,
                  base_tokens: list) -> list[ArchViolation]:  # noqa: ANN001
    out: list[ArchViolation] = []
    tokens = _file_tokens(tree)
    # SEE-1667 A-BUG-02：extends 基类 token 由 extends 规则独占——
    # 同一基类不再被 no-engine-api 重复计数（id(tok) 身份排除，理由见
    # collect_file 内注）。
    extends_base_ids = {id(t) for t in base_tokens}
    # 显式 RandomNumberGenerator 在场 = 注入语义成立，成员形式的随机
    # 调用放行（裸全局形式仍拦截）。
    has_explicit_rng = any(str(t.value) == "RandomNumberGenerator" for t in tokens)
    for idx, tok in enumerate(tokens):
        name = str(tok.value)
        prev = str(tokens[idx - 1].value) if idx > 0 else ""
        member_call = prev == "."
        if name in BARE_GLOBAL_RANDOM and name != "seed":
            if has_explicit_rng and member_call:
                continue
            out.append(ArchViolation(
                file=str(p), line=int(tok.line), rule=RULE_RANDOM,
                message=f"bare global random {name} — inject an explicit RNG/seed",
            ))
        elif name in FORBIDDEN_ENGINE_IDENTIFIERS and id(tok) not in extends_base_ids:
            out.append(ArchViolation(
                file=str(p), line=int(tok.line), rule=RULE_ENGINE,
                message=f"forbidden engine reference {name!r} in Pure Core",
            ))
    return out


def _check_seed_calls(tree, p: Path) -> list[ArchViolation]:  # noqa: ANN001
    """DEF-4 seed 收窄：只拦 standalone_call 调用形态（seed(42)/seed(v)）。

    gdtoolkit AST 的括号不是树内 token，"后随 (" 判定不可靠——调用形态
    经 standalone_call 节点判定：seed 作为裸调用 callee 才违规；参数名
    /RHS/成员赋值（rng.seed = seed）等显式 Seed 注入合法形态不误杀。
    """
    out: list[ArchViolation] = []

    def _walk(node) -> None:  # noqa: ANN001
        if not hasattr(node, "children"):
            return
        if getattr(node, "data", "") == "standalone_call":
            for tok in node.scan_values(lambda v: hasattr(v, "line")):
                if str(tok.value) == "seed":
                    out.append(ArchViolation(
                        file=str(p), line=int(tok.line), rule=RULE_RANDOM,
                        message="bare global random seed — inject an explicit "
                                "RNG/seed instead of the global seed() call",
                    ))
                break  # 只看 callee 首 token
        for child in node.children:
            if hasattr(child, "data"):
                _walk(child)

    _walk(tree)
    return out


def _file_tokens(tree) -> list:  # noqa: ANN001
    return [t for t in tree.scan_values(lambda v: hasattr(v, "line"))]


def collect_paths_with_stats(
        paths: list[str | Path]) -> tuple[list[ArchViolation], list[dict],
                                          int, list[str]]:
    """收集目录/文件集 + 扫描规模审计（SEE-1769 §SPEC-004）。
    返回 (violations, unparseable, scanned_files, empty_paths)。"""
    violations: list[ArchViolation] = []
    unparseable: list[dict] = []
    scanned_files = 0
    empty_paths: list[str] = []
    for root in paths:
        p = Path(root)
        # SEE-1667 A-BUG-09：扫描面与 complexity/parity 同源（scanwalk
        # 剪枝隐藏目录与依赖目录）；复核返工 R1：不可读目录按不可读
        # 文件同纪律进 unparseable 记账（计入 gate 判定）。
        from godot_qa_toolkit.scanwalk import iter_files
        if p.is_dir():
            files, unreadable = iter_files(p, (".gd",))
            for d, reason in unreadable:
                unparseable.append({"file": str(d),
                                    "reason": reason})
            if not files:
                empty_paths.append(str(root))
            scanned_files += len(files)
        else:
            files = [p]
            if p.exists() or p.is_symlink():
                scanned_files += 1
        for f in files:
            v, error = collect_file(f)
            if error is not None:
                unparseable.append({"file": str(f), "reason": error})
            violations.extend(v)
    return violations, unparseable, scanned_files, empty_paths


def collect_paths(paths: list[str | Path]
                  ) -> tuple[list[ArchViolation], list[dict]]:
    """收集目录/文件集。返回 (violations, unparseable)。"""
    violations, unparseable, _scanned, _empty = collect_paths_with_stats(paths)
    return violations, unparseable
