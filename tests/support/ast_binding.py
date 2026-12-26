"""§SPEC-012 测试辅助：全类 ``self.<helper>(...)`` 实参绑定 AST 自检。

纯静态检查（秒级、零 IO、零子进程）：staticmethod 无隐式接收者，
classmethod/实例方法首参被隐式吸收；默认值可缺省（位置与 keyword-only
均计入）；vararg/``**kwargs`` 放开上限；
``*``/``**`` splat 调用无法静态判定，跳过。供
``tests/unit/test_see1806_test_marker.py`` 快车道守护调用，防「真机
辅助纯逻辑缺陷快车道全绿漏检」（QA HIGH 根因形状：普通方法缺接收者
形参却被 ``self.m(x)`` 调用）。"""

from __future__ import annotations

import ast


def _extra_arg_profile(args: ast.arguments) -> "tuple[list[str], int, bool]":
    """keyword-only 形参名/必填数，以及是否接受变长实参。"""
    names = [p.arg for p in args.kwonlyargs]
    required = sum(1 for d in args.kw_defaults if d is None)
    return names, required, bool(args.vararg or args.kwarg)


def _method_profiles(cls: ast.ClassDef) -> dict:
    """类体方法 → {名: (窗口形参（含 kw-only）, 必填数, 接受变长)}。"""
    prof: dict = {}
    for f in cls.body:
        if not isinstance(f, ast.FunctionDef):
            continue
        a = f.args
        pos = [p.arg for p in a.posonlyargs + a.args]
        decs = {d.id for d in f.decorator_list if isinstance(d, ast.Name)}
        win = pos if "staticmethod" in decs else pos[1:]
        kw, req_kw, var = _extra_arg_profile(a)
        required = len(win) - min(len(a.defaults), len(win)) + req_kw
        prof[f.name] = (win + kw, required, var)
    return prof


def _is_self_helper_call(node: ast.AST, prof: dict) -> bool:
    return (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
            and node.func.attr in prof)


def _call_binding_offender(node: ast.Call, prof: dict,
                           cls_name: str) -> list:
    if (node.args and isinstance(node.args[-1], ast.Starred)) \
            or any(k.arg is None for k in node.keywords):
        return []
    win, req, vararg = prof[node.func.attr]
    total = len(node.args) + len(node.keywords)
    where = f"{cls_name}.{node.func.attr}@L{node.lineno}"
    out = []
    if not vararg and total > len(win):
        out.append(f"{where}: {total} 实参 > 形参 {len(win)}")
    if total < req:
        out.append(f"{where}: 实参不足（需 {req}）")
    return out


def binding_offenders(src: str,
                      cls_name: str = "TestSpec009TestMarker") -> list:
    """全类 ``self.<helper>(...)`` 实参绑定核对；返回违例文案列表
    （空 = 全部调用点与目标方法签名匹配）。"""
    cls = next(n for n in ast.parse(src).body
               if isinstance(n, ast.ClassDef) and n.name == cls_name)
    prof = _method_profiles(cls)
    out: list = []
    for node in ast.walk(cls):
        if _is_self_helper_call(node, prof):
            out += _call_binding_offender(node, prof, cls_name)
    return out
