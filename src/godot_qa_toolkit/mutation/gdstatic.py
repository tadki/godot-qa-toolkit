"""SEE-1756：GDScript 静态类型判定的共享窄面（C2 证书接收者类型 / B8
等价账本空串与 StringName 规则的操作数类型）。

判定域 = 同文件声明（成员 var/const、函数参数、局部 var/const），不跨
文件解析——跨文件成员类型需要完整的类解析面，超出本窄面；判不了返回
None，调用方一律保守（不剪不签）。同名多个声明类型不一致 = 判不了
（避免 shadow 误判，保守方向）。
"""

from __future__ import annotations

import re

_TYPED_DECL_RE = re.compile(
    r"^\s*(?:var|const)\s+([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w.]*)")
# 不带类型注解的引入（含 `var x :=` 推断形态——推断类型本窄面不解，按未知）
_UNTYPED_DECL_RE = re.compile(r"^\s*(?:var|const)\s+([A-Za-z_]\w*)\s*(?::=|=|$)")
# 参数段里的 `name: T`（逐参数抓，逗号分隔；默认值 `= …` 不影响类型段）
_PARAM_TYPED_RE = re.compile(r"([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w.]*)")
_FUNC_SIG_RE = re.compile(r"^\s*(?:static\s+)?func\s+\w+\s*\(([^)]*)\)")


def typed_introductions(src: str) -> "dict[str, set[str]]":
    """名字 → 该文件内全部引入的注解类型集合（""= 无注解引入）。"""
    out: "dict[str, set[str]]" = {}
    for line in src.splitlines():
        m = _TYPED_DECL_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add(m.group(2))
            continue
        m = _UNTYPED_DECL_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add("")
            continue
        sig = _FUNC_SIG_RE.match(line)
        if sig:
            for pm in _PARAM_TYPED_RE.finditer(sig.group(1)):
                out.setdefault(pm.group(1), set()).add(pm.group(2))
            # 无类型的参数不在 _PARAM_TYPED_RE 里——把参数名逐个找出来
            # 标记未注解：剥掉已匹配的类型段后按逗号切。
            residue = _PARAM_TYPED_RE.sub("", sig.group(1))
            for seg in residue.split(","):
                name = seg.strip().split(":=")[0].split("=")[0].strip()
                if re.fullmatch(r"[A-Za-z_]\w*", name):
                    out.setdefault(name, set()).add("")
    return out


def static_type_of(src: str, name: str) -> "str | None":
    """名字的静态注解类型；同文件全部引入一致才返回，否则 None。"""
    intros = typed_introductions(src).get(name)
    if not intros or len(intros) != 1:
        return None
    t = next(iter(intros))
    return t or None
