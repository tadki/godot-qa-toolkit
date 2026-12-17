"""SEE-1756：GDScript 静态类型判定的共享窄面（C2 证书接收者类型 / B8
等价账本空串与 StringName 规则的操作数类型）。

判定域：
- 同文件声明（成员 var/const、函数参数、局部 var/const、for 循环变量）；
- `var x := "字面量"` / `var x = "字面量"` 由字符串字面量推断 String；
- 跨文件成员（B8 补层）：base 的声明类型是项目类（`class_name` 注册）时，
  去那个脚本读成员注解——`reflection.hardware_id`、`for a in
  reflection.affinity_types`（`affinity_types: Array[StringName]` →
  循环变量 StringName）。

判不了返回 None，调用方一律保守（不剪不签）。同名多个声明类型不一致 =
判不了（避免 shadow 误判，保守方向）。
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

_TYPED_DECL_RE = re.compile(
    r"^\s*(?:@[A-Za-z_][\w.]*\s+)*(?:var|const)\s+([A-Za-z_]\w*)\s*:\s*"
    r"([A-Za-z_][\w.]*(?:\[[^\]]+\])?)")
# 不带类型注解的引入：`var x = expr` / `var x := expr`（推断窄面只认
# 字符串字面量与 `X.new()` 构造形态，其余按未知）。
_UNTYPED_DECL_RE = re.compile(
    r"^\s*(?:@[A-Za-z_][\w.]*\s+)*(?:var|const)\s+([A-Za-z_]\w*)\s*"
    r"(?::=|=)\s*(.+)$")
_BARE_DECL_RE = re.compile(
    r"^\s*(?:@[A-Za-z_][\w.]*\s+)*(?:var|const)\s+([A-Za-z_]\w*)\s*$")
_STRING_LIT_RE = re.compile(r"^(?:'[^']*'|\"[^\"]*\")$")
_CTOR_INFER_RE = re.compile(r"^([A-Za-z_]\w*)\.new\(\)$")
# 参数段里的 `name: T`（逐参数抓，逗号分隔；默认值 `= …` 不影响类型段）
_PARAM_TYPED_RE = re.compile(
    r"([A-Za-z_]\w*)\s*:\s*([A-Za-z_][\w.]*(?:\[[^\]]+\])?)")
_FUNC_SIG_RE = re.compile(r"^\s*(?:static\s+)?func\s+\w+\s*\(([^)]*)\)")
_FOR_RE = re.compile(r"^\s*for\s+([A-Za-z_]\w*)\s+in\s+(.+):\s*(#.*)?$")
_CLASS_NAME_RE = re.compile(r"^\s*class_name\s+([A-Za-z_]\w*)", re.M)
# const 空串：`const K := ""` / `const K = ''` / `const K: String = ""`
_CONST_EMPTY_DECL_RE = re.compile(
    r"^\s*const\s+([A-Za-z_]\w*)\s*(?::\s*[A-Za-z_][\w.\[\]]*)?\s*"
    r"(?::=|=)\s*(['\"])\2\s*(?:#.*)?$")

# 内建标量/引擎核心类型：成员查找不再进项目类解析。
_BUILTIN_TYPES = frozenset({
    "String", "StringName", "int", "float", "bool", "Array", "Dictionary",
    "Node", "Node2D", "Node3D", "Control", "Object", "Variant", "void",
    "PackedStringArray", "PackedInt32Array", "PackedFloat32Array",
    "Resource", "RefCounted", "PackedScene", "Signal", "Callable",
})

# for 循环变量的类型推断深度上限（跨文件成员链防环）。
_MAX_RESOLVE_DEPTH = 3

_class_script_maps: "dict[str, dict[str, str]]" = {}
_member_script_intros: "dict[str, dict]" = {}
# R6：全文件扫描结果按内容哈希记忆化——账本对每个比较操作数都走
# `type_at`/`static_type_of`，大文件（KOL item_container 700+ 行、323
# 位点）上每次全量重扫 + 跨文件 FOR 元素级联 = 分钟级卡死（§SPEC-034
# 判据文件 dry-run 实证）；key = 文本 sha1 + root + depth，深度参与
# key（递归结果随深度不同）。上限防长驻进程无限增长。
_scan_cache: "dict[tuple, object]" = {}
_SCAN_CACHE_LIMIT = 512


def _scan_key(src: str, project_root: "str | None", depth: int) -> tuple:
    return (hashlib.sha1(src.encode("utf-8", errors="replace")).hexdigest(),
            str(project_root), depth)


def _scan_cached(key: tuple) -> "object | None":
    return _scan_cache.get(key)


def _scan_store(key: tuple, value: object) -> object:
    if len(_scan_cache) >= _SCAN_CACHE_LIMIT:
        _scan_cache.clear()
    _scan_cache[key] = value
    return value


def decl_events(src: str, project_root: "str | None" = None,
                depth: int = 0) -> "list[tuple[int, str, str, str | None]]":
    """声明事件流：(行号, 名字, 类型, 所在函数名或 None=类级)。

    供作用域感知解析（`type_at`）：函数局部声明只在同函数内可见，
    类级声明（函数外的 var/const）全文件可见。结果按内容记忆化——
    调用方不得改写返回列表。"""
    key = _scan_key(src, project_root, depth)
    cached = _scan_cached(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    out: "list[tuple[int, str, str, str | None]]" = []
    cur_func: "str | None" = None
    for line_no, line in enumerate(src.splitlines(), 1):
        sig = _FUNC_SIG_RE.match(line)
        if sig:
            cur_func = sig.group(0).split("(")[0].split()[-1]
            # 函数签名里的类型化参数也是声明事件（作用域 = 本函数）
            for pm in _PARAM_TYPED_RE.finditer(sig.group(1)):
                out.append((line_no, pm.group(1), pm.group(2), cur_func))
            residue = _PARAM_TYPED_RE.sub("", sig.group(1))
            for seg in residue.split(","):
                name = seg.strip().split(":=")[0].split("=")[0].strip()
                if re.fullmatch(r"[A-Za-z_]\w*", name):
                    out.append((line_no, name, "", cur_func))
            continue
        m = _TYPED_DECL_RE.match(line)
        if m:
            out.append((line_no, m.group(1), m.group(2), cur_func))
            continue
        m = _UNTYPED_DECL_RE.match(line)
        if m:
            out.append((line_no, m.group(1),
                        _infer_init_type(m.group(2).strip(), src,
                                         project_root, depth), cur_func))
            continue
        m = _BARE_DECL_RE.match(line)
        if m:
            out.append((line_no, m.group(1), "", cur_func))
            continue
        m = _FOR_RE.match(line)
        if m:
            out.append((line_no, m.group(1),
                        _iterable_element_type(m.group(2).strip(), src,
                                               project_root, depth),
                        cur_func))
            continue
    return _scan_store(key, out)


def type_at(src: str, name: str, line: int,
            project_root: "str | None" = None,
            depth: int = 0) -> "str | None":
    """名字在使用行处的静态类型（作用域感知）。

    规则：取**该名字在 `line` 之前（含当行）、同一函数作用域内**最近的
    声明；同函数无声明时回退类级声明（函数外 var/const）；类级也无 →
    若名字在全文件只有一个声明（跨函数），按该声明判（保守沿用旧口径）；
    多个不一致声明 → None。"""
    events = [e for e in decl_events(src, project_root, depth)
              if e[1] == name]
    if not events:
        return None
    # 使用行所在函数：找 line 之前最近的 func 声明名
    func_of_use = _func_of_use_before(src, line)
    return _resolve_decl_type(events, func_of_use, line)


def _resolve_decl_type(events, func_of_use: "str | None",
                       line: int) -> "str | None":
    """声明选型（type_at 机械抽取，回退顺序不变）：同函数作用域内
    使用行前最近 → 类级声明 → 跨函数唯一声明（保守沿用旧口径）；
    多个不一致声明 → None。"""
    local = [e for e in events if e[3] == func_of_use and e[0] <= line]
    if not local:
        class_level = [e for e in events if e[3] is None]
        local = class_level
    if not local:
        pass  # 跨函数唯一声明的保守回退
    if local:
        chosen = max(local, key=lambda e: e[0])
        return chosen[2] or None
    types = {t for _ln, _n, t, _f in events}
    if len(types) == 1:
        t = next(iter(types))
        return t or None
    return None


def typed_introductions(src: str, project_root: "str | None" = None,
                        depth: int = 0) -> "dict[str, set[str]]":
    """名字 → 该文件内全部引入的类型集合（""= 无注解引入）。
    结果按内容记忆化——调用方不得改写返回字典。"""
    key = _scan_key(src, project_root, depth)
    cached = _scan_cached(key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    out: "dict[str, set[str]]" = {}
    for line in src.splitlines():
        m = _TYPED_DECL_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add(m.group(2))
            continue
        m = _UNTYPED_DECL_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add(
                _infer_init_type(m.group(2).strip(), src, project_root,
                                 depth))
            continue
        m = _BARE_DECL_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add("")
            continue
        m = _FOR_RE.match(line)
        if m:
            out.setdefault(m.group(1), set()).add(
                _iterable_element_type(m.group(2).strip(), src, project_root,
                                       depth))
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
    return _scan_store(key, out)


def _infer_init_type(init: str, src: str, project_root: "str | None",
                     depth: int) -> str:
    """未注解初始化器的推断窄面：字符串字面量 → String；
    `X.new()` → X；其余未知。"""
    if _STRING_LIT_RE.match(init):
        return "String"
    m = _CTOR_INFER_RE.match(init)
    if m and depth < _MAX_RESOLVE_DEPTH:
        ctor = m.group(1)
        if _is_project_class(ctor, project_root):
            return ctor
    return ""


def _iterable_element_type(iterable: str, src: str,
                           project_root: "str | None", depth: int) -> str:
    """for 可迭代对象的元素类型窄面：`identifier` / `a.b` 链 → 若解析为
    Array[StringName] → StringName；其余未知。"""
    if depth >= _MAX_RESOLVE_DEPTH:
        return ""
    t = static_expr_type(src, iterable, project_root, depth + 1)
    if t and t.startswith("Array["):
        return t[len("Array["):].rstrip("]")
    return ""


def static_type_of(src: str, name: str,
                   project_root: "str | None" = None,
                   depth: int = 0) -> "str | None":
    """名字的静态类型；同文件全部引入一致才返回，否则 None。"""
    intros = typed_introductions(src, project_root, depth).get(name)
    if not intros or len(intros) != 1:
        return None
    t = next(iter(intros))
    return t or None


def static_expr_type(src: str, expr: str,
                     project_root: "str | None" = None,
                     depth: int = 0, line: int = 0) -> "str | None":
    """点分表达式（`reflection.hardware_id`）在使用行处的静态类型：
    首段标识符按作用域感知解析（`type_at`）；后续段在 base 类型是项目类
    （class_name 注册）时去那个脚本读成员注解。判不了 → None。"""
    if depth > _MAX_RESOLVE_DEPTH:
        return None
    parts = [p.strip() for p in expr.split(".")]
    if not parts or not all(re.fullmatch(r"[A-Za-z_]\w*", p) for p in parts):
        return None
    t = (type_at(src, parts[0], line, project_root, depth)
         if line else static_type_of(src, parts[0], project_root, depth))
    if t is None:
        return None
    for member in parts[1:]:
        if t in _BUILTIN_TYPES or t.startswith("Array["):
            return None
        member_t = _member_type(project_root, t, member, depth)
        if member_t is None:
            return None
        t = member_t
    return t


def _member_type(project_root: "str | None", class_name: str,
                 member: str, depth: int) -> "str | None":
    """项目类成员的注解类型：class_name → 脚本路径 → 该文件声明域。"""
    scripts = class_script_map(project_root)
    script = scripts.get(class_name)
    if not script:
        return None
    intros = _script_intros(script, project_root, depth)
    found = intros.get(member)
    if not found or len(found) != 1:
        return None
    t = next(iter(found))
    return t or None


def _script_intros(script_path: str, project_root: "str | None",
                   depth: int) -> dict:
    cached = _member_script_intros.get(script_path)
    if cached is not None:
        return cached
    try:
        text = Path(script_path).read_text(encoding="utf-8",
                                           errors="replace")
    except OSError:
        text = ""
    intros = typed_introductions(text, project_root, depth + 1)
    _member_script_intros[script_path] = intros
    return intros


def _is_project_class(type_name: str,
                      project_root: "str | None") -> bool:
    if not project_root:
        return False
    return type_name in class_script_map(project_root)


def class_script_map(project_root: "str | None") -> "dict[str, str]":
    """项目 class_name 注册表：{类名: 脚本绝对路径}（进程内缓存）。"""
    if not project_root:
        return {}
    key = str(Path(project_root).resolve())
    cached = _class_script_maps.get(key)
    if cached is not None:
        return cached
    out: "dict[str, str]" = {}
    root = Path(key)
    skip = {".godot", ".git", ".qa-cache"}
    for p in root.rglob("*.gd"):
        if skip & set(p.parts):
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = _CLASS_NAME_RE.search(text)
        if m:
            out.setdefault(m.group(1), str(p))
    _class_script_maps[key] = out
    return out


def is_static_empty_string(src: str, name: str, line: int) -> bool:
    """名字在使用行处是否静态确定为空串字面量值（B2 空串序的 const
    窄面）：仅认 `const` 且初始化器恰为 `""`/`''`。同名任何其他声明
    （var/参数/for/非空 const）存在即拒（shadow → 判不了，保守）；
    函数局部 const 按作用域取使用行前最近的；类级 const 全文件可见。"""
    const_events, other_decls = _scan_empty_string_decls(src, name)
    if not const_events or other_decls:
        return False
    func_of_use = _func_of_use_before(src, line)
    if any(f == func_of_use and ln <= line for ln, f in const_events):
        return True
    return any(f is None for ln, f in const_events)


def _func_of_use_before(src: str, line: int) -> "str | None":
    """使用行所在函数（type_at / is_static_empty_string 共用抽取）：
    找 line 之前最近的 func 声明名（切片口径 `[:line-1]` 不变）。"""
    func_of_use: "str | None" = None
    for ln in src.splitlines()[:max(line - 1, 0)]:
        sig = _FUNC_SIG_RE.match(ln)
        if sig:
            func_of_use = sig.group(0).split("(")[0].split()[-1]
    return func_of_use


def _scan_empty_string_decls(src: str,
                             name: str) -> "tuple[list, int]":
    """扫描（is_static_empty_string 机械抽取，判定条件不变）：收集同名
    `const` 空串声明 (行号, 所在函数)；同名任何其他声明（类型化参数、
    未类型化参数、for 循环变量、非空 const / 可变 var / 无初始化声明）
    计入 shadow 数。"""
    const_events: "list[tuple[int, str | None]]" = []
    other_decls = 0
    cur_func: "str | None" = None
    for ln, text in enumerate(src.splitlines(), 1):
        sig = _FUNC_SIG_RE.match(text)
        if sig:
            cur_func = sig.group(0).split("(")[0].split()[-1]
            for pm in _PARAM_TYPED_RE.finditer(sig.group(1)):
                if pm.group(1) == name:
                    other_decls += 1
            residue = _PARAM_TYPED_RE.sub("", sig.group(1))
            for seg in residue.split(","):
                if seg.strip().split(":=")[0].split("=")[0].strip() == name:
                    other_decls += 1
            continue
        m = _FOR_RE.match(text)
        if m and m.group(1) == name:
            other_decls += 1
            continue
        m = _CONST_EMPTY_DECL_RE.match(text)
        if m and m.group(1) == name:
            const_events.append((ln, cur_func))
            continue
        for var_re in (_TYPED_DECL_RE, _UNTYPED_DECL_RE, _BARE_DECL_RE):
            vm = var_re.match(text)
            if vm and vm.group(1) == name:
                # 非空值的 const / 可变 var / 无初始化声明都算 shadow
                other_decls += 1
                break
    return const_events, other_decls


def disclose_env_value(env_name: str, raw: str, off_values: "frozenset",
                       on_values: "frozenset") -> bool:
    """既有环境变量约定：显式 off 值 → 关；显式 on 值 / 未设 → 开；
    非法取值 stderr 具名披露一次并按缺省（开）处理。"""
    known = off_values | on_values
    if raw != "" and raw not in known:
        print(f"env {env_name}={raw!r} is not a recognized value — "
              "treating as default (on)", file=sys.stderr)
    return raw not in off_values
