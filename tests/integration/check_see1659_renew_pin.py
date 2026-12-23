"""SEE-1659 hardener：`resolve_selection` 生产调用面 renew 显式 False 结构钉
（Final Review @`c39caf3` 提给硬化轮的钉点）。

背景（truth_select.py `resolve_selection` 的 `renew: bool = True` 旧续新腿）：
生产入口全部显式 `renew=False`（续新只在 prepare，§SPEC-035/S2），但
`tests/integration/check_see1654_structure.py` 的 S4 只拒绝「传 True」——
**漏传**（依赖 `renew=True` 默认值）照样 PASS，新调用方漏传即绕过决策表
（旧续新腿 `resolve_selection→_resolve_renew→_auto_increment→
_increment_apply` 生产不可达的唯一入口）。本钉补上漏传缺口：

- R1：src 内每个 `resolve_selection` 调用必须显式传 `renew=False` 字面量；
  唯一豁免是「包装函数把**本函数自己的** `allow_renew` 形参原样转传」
  （runhelp.py / planning.py 的两个中继包装——显式参数的唯一入口）。
- R2：src 内每个 runhelp/planning 包装（`_auto_scan_tests_glob` /
  `_auto_scan_tests_glob_meta` / `_resolve_auto_glob`）调用必须显式传
  `allow_renew=False` 字面量；同一形参转传豁免。

最后一行 `RENEW-PIN PASS` 且 exit 0 才算通过。红绿咬合：`ddc3bc6` 上绿；
把任一生产调用点的 `renew=False` / `allow_renew=False` 删掉（漏传）或改
True，本钉即红。常驻调用方：`tests/unit/test_see1659_hardener_pins.py`。

用法：
    python3 tests/integration/check_see1659_renew_pin.py [--src <目录>]
"""
import argparse
import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SRC = REPO_ROOT / "src" / "godot_qa_toolkit"

WRAPPERS = {"_auto_scan_tests_glob", "_auto_scan_tests_glob_meta",
            "_resolve_auto_glob"}


def _func_params(fn: ast.FunctionDef) -> set[str]:
    out = set()
    for a in getattr(fn.args, "posonlyargs", []) + fn.args.args + \
            fn.args.kwonlyargs:
        out.add(a.arg)
    if fn.args.vararg:
        out.add(fn.args.vararg.arg)
    if fn.args.kwarg:
        out.add(fn.args.kwarg.arg)
    return out


def _iter_calls_with_scope(tree: ast.Module):
    """(call 节点, 所在函数参数名集) —— 模块级调用的参数集为空。"""
    scopes: list[set[str]] = [set()]

    def visit(node: ast.AST, params: set[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, _func_params(child))
            else:
                if isinstance(child, ast.Call):
                    yield_body.append((child, params))
                visit(child, params)

    yield_body: list = []
    visit(tree, set())
    return yield_body


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(DEFAULT_SRC),
                    help="godot_qa_toolkit 包目录（默认仓库 src/）")
    args = ap.parse_args()
    src_root = Path(args.src).resolve()
    files = sorted(src_root.rglob("*.py"))
    trees: dict[str, ast.Module] = {}
    alias: dict[tuple[str, str], str] = {}
    for p in files:
        rel = str(p.relative_to(src_root))
        trees[rel] = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(trees[rel]):
            if isinstance(n, ast.ImportFrom):
                for a in n.names:
                    alias[(rel, a.asname or a.name)] = a.name

    def call_name(rel: str, node: ast.Call) -> "str | None":
        fn = node.func
        nm = fn.id if isinstance(fn, ast.Name) else \
            fn.attr if isinstance(fn, ast.Attribute) else None
        return alias.get((rel, nm), nm)

    def kw_value(node: ast.Call, name: str):
        for k in node.keywords:
            if k.arg == name:
                return k.value
        return None

    def explicit_false_or_param_relay(v, params: set[str], param: str) -> bool:
        if isinstance(v, ast.Constant) and v.value is False:
            return True
        return isinstance(v, ast.Name) and v.id == param and param in params

    # SEE-1771 r5 §SPEC-002：renew 形参已从 resolve_selection 签名结构性
    # 移除——判据升级为「签名零 renew 形参 + 全部调用面零 renew 关键字」。
    r0_hits: list[str] = []
    r1_hits: list[str] = []
    r2_hits: list[str] = []
    for rel, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name == "resolve_selection":
                params = {a.arg for a in
                          getattr(node.args, "posonlyargs", [])
                          + node.args.args + node.args.kwonlyargs}
                if "renew" in params:
                    r0_hits.append(f"{rel}:{node.lineno}")
    for rel, tree in trees.items():
        for node, params in _iter_calls_with_scope(tree):
            nm = call_name(rel, node)
            if nm == "resolve_selection" or nm in WRAPPERS:
                for k in node.keywords:
                    if k.arg in ("renew", "allow_renew"):
                        (r1_hits if nm == "resolve_selection"
                         else r2_hits).append(f"{rel}:{node.lineno}")

    for row, hits in (("R0 resolve_selection signature has no renew", r0_hits),
                      ("R1 resolve_selection calls pass no renew kw", r1_hits),
                      ("R2 wrapper calls pass no allow_renew kw", r2_hits)):
        print(f"{row:48s} {'PASS' if not hits else 'FAIL'}")
    print("R0 hits:", r0_hits or [])
    print("R1 hits:", r1_hits or [])
    print("R2 hits:", r2_hits or [])
    ok = not r0_hits and not r1_hits and not r2_hits
    print("RENEW-PIN", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
