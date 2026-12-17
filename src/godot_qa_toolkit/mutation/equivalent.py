"""SEE-1756 B1–B7 —— 等价账本：一本账、一个询问入口。

结构（Owner 2026-12-16 定案）：
- **系统条目**（``SYSTEM_ENTRIES``）：随 gqt 发布、项目只读、按模式匹配。
  迁入原算子生成期过滤 4 条（AOR 字符串拼接 / 格式串 %、ROR null 序、
  ROR StringName 序）与原预剪枝 3 条（INT ±0、三元同臂），新增空串序
  1 条（B2）与 StringName 静态类型扩展（B8：字面量之外，类型可判定为
  StringName 的变量/参数/属性与 Array[StringName] 元素同样只保对称变体）。
- **项目条目**：写在项目根 ``.gqt-equivalents.json``，固定路径、可以没有、
  schema 不合法具名失败（fail-loud，零位点执行）、工具不改写它。
  位点签名全部相符且 scope_hash 未变才生效；``data_convention`` 类必填
  守护测试，守护测试缺失 / 基线红 / 拿不到新鲜判定表 → 登记不生效、
  位点照跑、报告具名（B5/B6）。
- **总开关**：env ``GQT_MUTATION_EQUIVALENCE``，缺省开，``0`` 整体关闭
  （审计面）。旧 ``GQT_MUTATION_EQUIV_PRUNE`` 不再读取（B7）。

询问入口唯一：``query_file``——位点生成并标定 id 之后、排运行计划之前，
每个文件问一次。其它地方（算子 / 差分复用 / 报告）不再判等价。
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .gdstatic import static_expr_type, static_type_of
from .ops import _line_offsets, _token_pos, site_fields_equal

ENV_EQUIVALENCE = "GQT_MUTATION_EQUIVALENCE"
PROJECT_LEDGER_NAME = ".gqt-equivalents.json"
PROJECT_LEDGER_SCHEMA = "gqt-equivalents/1"

CATEGORIES = ("language_semantics", "value_range", "data_convention",
              "static_undecidable")
REVIEW_STATUSES = ("pending", "accepted", "rejected")

# 位点身份签名五项（与差分复用 FULL_SIGNATURE_KEYS 四项的差别在
# operator：账本匹配含 operator；比较实现共用 ops.site_fields_equal）。
_SITE_MATCH_KEYS = ("column", "kind", "operator", "original", "mutated")

# B2/B8：迁入 + 新增的系统条目（模式匹配，全部静态可判定）。
EQ_ARITH_ZERO_ADD = "EQ_ARITH_ZERO_ADD"
EQ_ARITH_ZERO_SUB = "EQ_ARITH_ZERO_SUB"
EQ_ARMSWAP_SYMMETRIC = "EQ_ARMSWAP_SYMMETRIC"
EQ_AOR_STRING_CONCAT = "EQ_AOR_STRING_CONCAT"
EQ_AOR_FORMAT_PERCENT = "EQ_AOR_FORMAT_PERCENT"
EQ_ROR_NULL_ORDER = "EQ_ROR_NULL_ORDER"
EQ_ROR_STRINGNAME_ORDER = "EQ_ROR_STRINGNAME_ORDER"
EQ_ROR_OBJECT_ORDER = "EQ_ROR_OBJECT_ORDER"
EQ_EMPTY_STRING_ORDER = "EQ_EMPTY_STRING_ORDER"

_SYSTEM_ENTRY_DEFS = (
    {"id": EQ_AOR_STRING_CONCAT, "category": "language_semantics",
     "reason": ("String 拼接 `+` 的算术变体必然 TypeError，原行为生成期过滤"
                "迁入——位点不再静默消失，账本披露")},
    {"id": EQ_AOR_FORMAT_PERCENT, "category": "language_semantics",
     "reason": "格式串 `%` 的算术变体必然 TypeError，原行为生成期过滤迁入"},
    {"id": EQ_ROR_NULL_ORDER, "category": "language_semantics",
     "reason": ("null 比较的有序变体（<,<=,>,>=）必然无效——原行为生成期"
                "过滤迁入，只保对称变体")},
    {"id": EQ_ROR_STRINGNAME_ORDER, "category": "language_semantics",
     "reason": ("StringName 的大小比较按驻留指针序而非字典序，变异后行为"
                "逐会话不同无法可靠评分（引擎文档 StringName 运算符；"
                "B8 扩展：字面量之外，静态类型可判定为 StringName 的"
                "变量/参数/属性与 Array[StringName] 元素同样只保对称变体）")},
    {"id": EQ_ROR_OBJECT_ORDER, "category": "language_semantics",
     "reason": ("Object 派生类操作数没有关系序：`<`/`<=`/`>`/`>=` 类型上"
                "必然无效，只保对称变体（B9/§SPEC-034；R7 口径修正：静态"
                "类型**证明**是 Object 派生类——引擎 Object 派生内置类或 "
                "class_name 登记的项目类——才剪；内置值类型 Vector/Rect/"
                "Transform/Color/RID/NodePath、枚举与判不了的照旧生成）")},
    {"id": EQ_ARITH_ZERO_ADD, "category": "language_semantics",
     "reason": ("INT n + 0 ≡ INT n − 0 ≡ n（64 位 int 两侧均不溢出；仅两侧"
                "均为整数字面量时成立）——原预剪枝规则迁入")},
    {"id": EQ_ARITH_ZERO_SUB, "category": "language_semantics",
     "reason": ("INT n − 0 ≡ INT n + 0 ≡ n（同 EQ_ARITH_ZERO_ADD 论证域）"
                "——原预剪枝规则迁入")},
    {"id": EQ_ARMSWAP_SYMMETRIC, "category": "language_semantics",
     "reason": ("两臂文本相同的 ternary 交换后程序文本逐字节相同（恒等"
                "变换）——原预剪枝规则迁入")},
    {"id": EQ_EMPTY_STRING_ORDER, "category": "language_semantics",
     "reason": ("空串是最小字符串：与空串字面量比较、另一边静态确定为 "
                "String 时 `==`→`<=`、`!=`→`>` 恒等价；`==`→`>=`、"
                "`!=`→`<` 仍生成（B2 新增）")},
)


class EquivalenceLedgerError(Exception):
    """项目账本 schema 不合法 → 具名 fail-loud（零位点执行）。"""


_ENV_OFF_VALUES = frozenset({"0", "false", "no"})
_ENV_ON_VALUES = frozenset({"1", "true", "yes", "on"})
_env_warned = False


def resolve_enabled(flag: bool | None = None) -> bool:
    """等价账本总开关：显式 flag 最高优先；env 按既有约定——显式 off 值
    （`0|false|no`）关，显式 on 值/未设开，非法取值 stderr 具名披露一次
    并按缺省（开）处理。"""
    global _env_warned
    if flag is not None:
        return bool(flag)
    raw = os.environ.get(ENV_EQUIVALENCE, "").strip()
    if raw in _ENV_OFF_VALUES:
        return False
    if raw == "" or raw in _ENV_ON_VALUES:
        return True
    if not _env_warned:
        _env_warned = True
        print(f"env {ENV_EQUIVALENCE}={raw!r} is not a recognized value "
              "(0|false|no off; 1|true|yes|on on) — treating as default "
              "(on)", file=sys.stderr)
    return True


@dataclass(frozen=True)
class SystemEntry:
    id: str
    category: str
    reason: str
    source: str = "system"
    premise: str = "静态构造性证明；GDScript 语义或引擎文档依据，随 gqt 发布"
    guard_tests: tuple = ()
    registered_by: str = "gqt"
    date: str = "2026-12-16"
    review_status: str = "accepted"

    def disclosure(self) -> dict:
        return {"id": self.id, "source": self.source,
                "category": self.category, "reason": self.reason,
                "premise": self.premise, "guard_tests": list(self.guard_tests),
                "registered_by": self.registered_by, "date": self.date,
                "review_status": self.review_status}


# steer-6：guard_tests 指针必须指向**真实存在的 nodeid**——8 个旧指针
# 是 `test_{id.lower()}` 的推测名，文件里并不存在（只有
# test_eq_ror_object_order 恰好同名）。逐条映射到文件里的实钉。
_SYSTEM_GUARD_NODEIDS = {
    "EQ_AOR_STRING_CONCAT":
        "tests/unit/test_see1756_system_entries.py::"
        "TestStringConstConcatB9::test_const_string_name_concat_variants_pruned",
    "EQ_AOR_FORMAT_PERCENT":
        "tests/unit/test_see1756_system_entries.py::"
        "TestLegacyRules::test_string_concat_and_format_pruned",
    "EQ_ROR_NULL_ORDER": (
        "tests/unit/test_see1717_operator_and_lane.py::"
        "test_null_equality_ordered_variants_filtered",
        "tests/unit/test_see1717_operator_and_lane.py::"
        "test_null_inequality_ordered_variants_filtered"),
    "EQ_ROR_STRINGNAME_ORDER":
        "tests/unit/test_see1756_system_entries.py::"
        "TestStringNameOrderB8::test_literal_member_param_elem_only_ordered_pruned",
    "EQ_ROR_OBJECT_ORDER":
        "tests/unit/test_see1756_system_entries.py::"
        "TestObjectOrderB9::test_eq_ror_object_order",
    "EQ_ARITH_ZERO_ADD":
        "tests/unit/test_see1756_system_entries.py::"
        "TestLegacyRules::test_zero_add_sub_pruned",
    "EQ_ARITH_ZERO_SUB":
        "tests/unit/test_see1756_system_entries.py::"
        "TestLegacyRules::test_zero_add_sub_pruned",
    "EQ_ARMSWAP_SYMMETRIC":
        "tests/unit/test_see1756_system_entries.py::"
        "TestLegacyRules::test_armswap_symmetric_pruned",
    "EQ_EMPTY_STRING_ORDER":
        "tests/unit/test_see1756_system_entries.py::"
        "TestEmptyStringOrder::test_positive_typed_string_variants",
}
assert set(_SYSTEM_GUARD_NODEIDS) == {d["id"] for d in _SYSTEM_ENTRY_DEFS}


def _guard_tuple(nodeids) -> tuple:
    return ((nodeids,) if isinstance(nodeids, str) else tuple(nodeids))


SYSTEM_ENTRIES: tuple[SystemEntry, ...] = tuple(
    SystemEntry(**defn, guard_tests=_guard_tuple(_SYSTEM_GUARD_NODEIDS[defn["id"]]))
    for defn in _SYSTEM_ENTRY_DEFS)
_SYSTEM_BY_ID = {e.id: e for e in SYSTEM_ENTRIES}


# ---------------------------------------------------------------------------
# 静态位点面：单次解析收集 arith/mdr/comparison 的算子 Token 位置 → 操作数
# 类型信息（等价账本的系统条目按 (start_pos, original, mutated) 匹配位点）。
# ---------------------------------------------------------------------------

_INT_LIT_RE = re.compile(r"^\d+$")


@dataclass
class _SiteInfo:
    op: str
    left: tuple = ("other", None)   # (kind, value)
    right: tuple = ("other", None)


def _string_literal_value(node) -> "str | None":
    """Tree(string) → 字面量内容（剥引号）；不是字符串节点 → None。"""
    if getattr(node, "data", None) != "string":
        return None
    for c in getattr(node, "children", []) or []:
        v = getattr(c, "value", None)
        if isinstance(v, str) and len(v) >= 2:
            body = v[1:-1] if v[0] in "\"'" else v
            return body
    return None


def _operand_info(node, src: str, project_root: "str | None" = None,
                  line: int = 0) -> tuple:
    """操作数 → (kind, value)：kind ∈ {int, string, string_name, null,
    typed_sn, typed_sn_elem, typed_string, other}。括号包裹（par_expr
    单子节点，L-13）逐层解包后再判。"""
    node = _unwrap_par_expr(node)
    if node is None:
        return ("other", None)
    data = getattr(node, "data", None)
    if data == "string":
        return ("string", _string_literal_value(node))
    if data == "string_name":
        return ("string_name", None)
    if data == "subscr_expr":
        return _subscr_operand_info(node, src)
    value = getattr(node, "value", None)
    ttype = getattr(node, "type", "")
    if ttype == "NUMBER" and isinstance(value, str) and _INT_LIT_RE.match(
            value):
        return ("int", int(value))
    if isinstance(value, str) and value == "null":
        return ("null", None)
    # 点分访问（getattr 树或标识符链）：经 gdstatic 解析成员类型
    expr_text = _operand_expr_text(node, src, ttype)
    return _typed_operand_kind(expr_text, src, ttype, project_root, line)


def _unwrap_par_expr(node):
    """括号包裹逐层解包（L-13，_operand_info 机械抽取）：单子节点 par_expr
    取其子；子节点数不是 1 → None（调用方按 other 处理）。"""
    while getattr(node, "data", None) == "par_expr":
        kids = getattr(node, "children", None) or []
        if len(kids) != 1:
            return None
        node = kids[0]
    return node


def _subscr_operand_info(node, src: str) -> tuple:
    """下标操作数（_operand_info 机械抽取）：`Array[StringName]` 元素的
    静态类型判定（B8）；其余不猜。"""
    kids = getattr(node, "children", []) or []
    base = kids[0] if kids else None
    base_name = getattr(base, "value", None)
    if isinstance(base_name, str) and \
            re.fullmatch(r"[A-Za-z_]\w*", base_name):
        base_t = static_type_of(src, base_name)
        if base_t and base_t.startswith("Array[StringName"):
            return ("typed_sn_elem", base_name)
    return ("other", None)


def _operand_expr_text(node, src: str, ttype) -> "str | None":
    """操作数的表达式文本（_operand_info 机械抽取）：NAME 直接取 value；
    getattr 树取源码片段或由子节点标识符链拼回。"""
    expr_text = getattr(node, "value", None)
    if ttype != "NAME" or not isinstance(expr_text, str):
        data = getattr(node, "data", None)
        if data == "getattr":
            meta = getattr(node, "meta", None)
            if meta is not None and getattr(meta, "start_pos",
                                            -1) >= 0 and src:
                expr_text = src[meta.start_pos:meta.end_pos]
            else:
                kids = getattr(node, "children", []) or []
                parts = [getattr(k, "value", "") for k in kids
                         if getattr(k, "value", None)]
                expr_text = ".".join(parts)
    return expr_text


def _typed_operand_kind(expr_text, src: str, ttype,
                        project_root: "str | None", line: int) -> tuple:
    """经 gdstatic 静态类型归类（_operand_info 机械抽取，判定顺序与
    保守口径不变）。"""
    if isinstance(expr_text, str) and expr_text:
        # const K := "" —— 静态确定为空串字面量值的标识符与 "" 同处理
        # （判不了 / 可变 var / 有 shadow 一律不认，保守不剪）
        if ttype == "NAME" and re.fullmatch(r"[A-Za-z_]\w*", expr_text) \
                and _static_empty(expr_text, src, project_root, line):
            return ("string", "")
        t = static_expr_type(src, expr_text, project_root, line=line)
        if t == "StringName":
            return ("typed_sn", expr_text)
        if t == "String":
            return ("typed_string", expr_text)
        # B9/§SPEC-034（R7 口径）：静态类型**证明**是 Object 派生类
        # （引擎 Object 派生内置类白名单，或 class_name 登记的项目类）
        # 才归 Object；内置值类型（Vector/Rect/Transform/Color/RID/
        # NodePath 等）、枚举（=int）与判不了的一律照旧生成，不猜类型。
        if t is not None and _is_object_derived(t, project_root):
            return ("typed_object", expr_text)
    return ("other", None)


# GDScript 值类型（非 Object 派生）：这些类型上的关系比较不归
# EQ_ROR_OBJECT_ORDER 管（int/float 有序、String 走空串/StringName
# 规则、容器/Callable 判不了不剪）。
# B9/§SPEC-034（R7 口径修正）：Object 判定走**正向证明**——引擎 Object
# 派生内置类白名单，或 class_name 登记的项目类。黑名单口径（R6 首版）
# 会把 Vector2/2i/3、Rect2、Transform2D、Color、RID、NodePath 等内置
# 值类型（有序分量比较合法）与枚举（=int）误当 Object 剪掉——缩小算
# 子面；这些类型与判不了的一律照旧生成。
_ENGINE_OBJECT_TYPES = frozenset({
    "Object", "RefCounted", "Resource", "PackedScene", "SceneTree",
    "Node", "Node2D", "Node3D", "CanvasItem", "Control", "Window",
    "CharacterBody2D", "CharacterBody3D", "RigidBody2D", "RigidBody3D",
    "StaticBody2D", "StaticBody3D", "Area2D", "Area3D",
    "CollisionShape2D", "CollisionShape3D", "CollisionObject2D",
    "CollisionObject3D", "AnimationPlayer", "AnimationTree",
    "AudioStreamPlayer", "AudioStreamPlayer2D", "AudioStreamPlayer3D",
    "Camera2D", "Camera3D", "Sprite2D", "Sprite3D", "Label", "Button",
    "TextureRect", "Timer", "Tween", "Thread", "Shader",
})


def _is_object_derived(t: str, project_root: "str | None") -> bool:
    if t in _ENGINE_OBJECT_TYPES:
        return True
    from .gdstatic import class_script_map
    return t in class_script_map(project_root)


def _static_empty(expr_text: str, src: str,
                  project_root: "str | None", line: int) -> bool:
    from godot_qa_toolkit.mutation.gdstatic import is_static_empty_string
    try:
        return is_static_empty_string(src, expr_text, line)
    except Exception:
        return False


def _collect_site_map(src: str, project_root: "str | None" = None) -> dict:
    """单次 gdtoolkit 解析 → {算子 Token start_pos: _SiteInfo}。"""
    from gdtoolkit.parser import parser as gdtoolkit_parser

    tree = gdtoolkit_parser.parse(src, gather_metadata=True)
    offs = _line_offsets(src)
    sites: dict = {}

    def visit(node) -> None:
        data = getattr(node, "data", None)
        kids = getattr(node, "children", None)
        if data in ("arith_expr", "mdr_expr", "comparison",
                    "asless_comparison") and kids and len(kids) == 3:
            op_tok = kids[1]
            op = str(getattr(op_tok, "value", "") or "")
            op_line = getattr(op_tok, "line", 0)
            sites[_token_pos(offs, op_tok)] = _SiteInfo(
                op, _operand_info(kids[0], src, project_root, op_line),
                _operand_info(kids[2], src, project_root, op_line))
            return  # 操作数内部不再收集（嵌套表达式各自成位点）
        for c in kids or []:
            if getattr(c, "data", None) is not None or \
                    getattr(c, "type", None) is not None:
                visit(c)

    visit(tree)
    return sites


# ---------------------------------------------------------------------------
# 系统条目匹配
# ---------------------------------------------------------------------------

_ORDERED_VARIANTS = ("<", "<=", ">", ">=")


def _match_system(m, sites: dict) -> "SystemEntry | None":
    site = sites.get(getattr(m, "start_pos", -1))
    if getattr(m, "kind", "") == "TERNARY" and \
            m.operator == "arm_swap":
        a1, _sep, a2 = m.original.partition("\x00")
        if a1 == a2:
            return _SYSTEM_BY_ID[EQ_ARMSWAP_SYMMETRIC]
        return None
    if site is None:
        return None
    lkind, lval = site.left
    rkind, rval = site.right
    if m.kind == "AOR":
        return _match_aor_system(m, site, lkind, lval, rkind, rval)
    if m.kind == "ROR" and m.operator in ("==", "!="):
        ordered = m.mutated in _ORDERED_VARIANTS
        if not ordered:
            return None
        entry = _match_ror_order(lkind, rkind)
        if entry is not None:
            return entry
        return _match_empty_string_order(m, lkind, lval, rkind, rval)
    return None


def _match_aor_system(m, site, lkind, lval, rkind, rval) -> "SystemEntry | None":
    """AOR 档（_match_system 机械抽取，判定顺序与词表不变）。"""
    if site.op == "+":
        return _match_aor_plus(m, site, lkind, lval, rkind, rval)
    if site.op == "-" and m.mutated == "+":
        if rkind == "int" and rval == 0 and lkind == "int":
            return _SYSTEM_BY_ID[EQ_ARITH_ZERO_SUB]
    if site.op == "%" and m.mutated in ("+", "-", "*") and \
            lkind == "string":
        return _SYSTEM_BY_ID[EQ_AOR_FORMAT_PERCENT]
    return None


def _match_aor_plus(m, site, lkind, lval, rkind, rval) -> "SystemEntry | None":
    """AOR `+` 档（机械抽取）：字符串拼接的全部算术变体必然无效（生成期
    过滤迁入；B9/§SPEC-034 扩展——静态确定为 String 的标识符（如 String
    常量名）与字面量同面；类型判不了的照旧生成）。"""
    if lkind in ("string", "typed_string") or \
            rkind in ("string", "typed_string"):
        return _SYSTEM_BY_ID[EQ_AOR_STRING_CONCAT]
    if m.mutated == "-" and lkind == "int" and rval == 0 \
            and rkind == "int":
        return _SYSTEM_BY_ID[EQ_ARITH_ZERO_ADD]
    return None


def _match_ror_order(lkind, rkind) -> "SystemEntry | None":
    """ROR 有序变体档（机械抽取，判定顺序不变）：null 序 → StringName
    序 → Object 派生序。"""
    if lkind == "null" or rkind == "null":
        return _SYSTEM_BY_ID[EQ_ROR_NULL_ORDER]
    if lkind in ("string_name", "typed_sn", "typed_sn_elem") or \
            rkind in ("string_name", "typed_sn", "typed_sn_elem"):
        return _SYSTEM_BY_ID[EQ_ROR_STRINGNAME_ORDER]
    # B9/§SPEC-034（R7 口径）：Object 派生类操作数没有关系序——
    # 有序变体类型上必然无效，只保对称变体；正向证明（引擎 Object
    # 派生内置类白名单 / class_name 项目类）不成立时照旧生成。
    if lkind == "typed_object" or rkind == "typed_object":
        return _SYSTEM_BY_ID[EQ_ROR_OBJECT_ORDER]
    return None


def _match_empty_string_order(m, lkind, lval, rkind,
                              rval) -> "SystemEntry | None":
    """ROR 空串序档（B2，机械抽取）：与空串字面量比较、另一边静态确定为
    String 时，== → <= 与 != → > 恒等价（>= / < 仍生成）。"""
    equivalent_ordered = ((m.operator == "==" and m.mutated == "<=")
                          or (m.operator == "!=" and m.mutated == ">"))
    if equivalent_ordered and (
            (lkind == "string" and lval == ""
             and rkind in ("string", "typed_string"))
            or (rkind == "string" and rval == ""
                and lkind in ("string", "typed_string"))):
        return _SYSTEM_BY_ID[EQ_EMPTY_STRING_ORDER]
    return None


# ---------------------------------------------------------------------------
# 项目账本（.gqt-equivalents.json）
# ---------------------------------------------------------------------------

_MATCH_FIELDS = ("file", "scope_id", "scope_hash", "line", "column", "kind",
                 "operator", "original", "mutated")
_PROJECT_REQUIRED = ("match", "category", "reason", "premise", "guard_tests",
                     "registered_by", "date", "review_status")


def load_project_ledger(project_root: str) -> "list[dict]":
    """读项目账本；文件缺失 = 空账本；schema 不合法 → 具名 fail-loud。"""
    path = Path(project_root) / PROJECT_LEDGER_NAME
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} unreadable: {e}") from e
    except ValueError as e:
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} is not valid JSON: {e}") from e
    if not isinstance(raw, dict) or \
            raw.get("schema") != PROJECT_LEDGER_SCHEMA or \
            not isinstance(raw.get("entries"), list):
        raise EquivalenceLedgerError(
            f"{PROJECT_LEDGER_NAME} schema mismatch: expected object with "
            f"schema={PROJECT_LEDGER_SCHEMA!r} and an 'entries' list")
    entries = raw["entries"]
    for i, e in enumerate(entries):
        _validate_project_entry(e, i)
    return entries


def _validate_project_entry(e, index: int) -> None:
    where = f"{PROJECT_LEDGER_NAME}#entries[{index}]"
    if not isinstance(e, dict):
        raise EquivalenceLedgerError(f"{where}: entry is not an object")
    for field_name in _PROJECT_REQUIRED:
        if field_name not in e:
            raise EquivalenceLedgerError(
                f"{where}: missing required field {field_name!r}")
    if e["category"] not in CATEGORIES:
        raise EquivalenceLedgerError(
            f"{where}: category {e['category']!r} not in {CATEGORIES}")
    if e["review_status"] not in REVIEW_STATUSES:
        raise EquivalenceLedgerError(
            f"{where}: review_status {e['review_status']!r} not in "
            f"{REVIEW_STATUSES}")
    _validate_entry_payload(e, where)
    guards = e["guard_tests"]
    if e["category"] == "data_convention" and not guards:
        raise EquivalenceLedgerError(
            f"{where}: data_convention entries require non-empty "
            "guard_tests (B6)")


def _validate_entry_payload(e: dict, where: str) -> None:
    """条目载荷校验（_validate_project_entry 机械抽取，错误文本与校验
    顺序不变）：match 对象形状、reason/premise/registered_by/date 非空
    字符串、guard_tests 非空字符串列表。"""
    match = e["match"]
    if not isinstance(match, dict):
        raise EquivalenceLedgerError(f"{where}: match is not an object")
    for field_name in _MATCH_FIELDS:
        if field_name not in match:
            raise EquivalenceLedgerError(
                f"{where}: match missing {field_name!r}")
    for field_name in ("reason", "premise", "registered_by", "date"):
        if not isinstance(e[field_name], str) or not e[field_name]:
            raise EquivalenceLedgerError(
                f"{where}: {field_name!r} must be a non-empty string")
    guards = e["guard_tests"]
    if not isinstance(guards, list) or \
            any(not isinstance(g, str) or not g for g in guards):
        raise EquivalenceLedgerError(
            f"{where}: guard_tests must be a list of non-empty strings")


def _file_forms(project_root: str, file_label: str) -> "set[str]":
    """本文件的匹配形态集（绝对标签 / 项目内相对路径 / res:// 形态，
    全部 casefold）。项目条目 match.file 必须命中其一才参与本文件评估
    （契约 13：别的文件的条目不出现在本文件的报告里）。"""
    from ..timing import project_relative
    rel = project_relative(project_root, file_label) if file_label \
        else ""
    return {file_label.strip().casefold(), rel.strip().casefold(),
            f"res://{rel}".strip().casefold()}


def _guard_variants(guard: str) -> "list[str]":
    """守护身份的写法归一：`res://` 全路径与项目内相对路径都归一到两种
    键形（登记人两种写法都必须能命中归属图身份，不因写法失配）。"""
    key = str(guard).strip()
    base = key[6:] if key.startswith("res://") else key
    base = base[2:] if base.startswith("./") else base
    out = [f"res://{base}"]
    if base:
        out.append(base)
    return out


@dataclass
class GuardVerdicts:
    """新鲜归属图的守护判定面（`_fresh_verdict_table` 产物）。

    table: 归一键 → 'passed' | 'failed'（红集覆盖绿集，红权威）；
    identities: 归属图 `arms.gut_full` 的全部身份键（存在性判定）；
    reds: map 基线快照 `red_pairs` 的红集。"""
    table: dict
    identities: set
    reds: set


def _project_effectiveness(entry: dict, project_root: str, mutants: list,
                           scopes: dict,
                           verdicts: "GuardVerdicts | None") -> tuple:
    """项目条目 → (生效位点 stable_id 或 None, 失效原因或 None, 位点)。"""
    # review_status 参与生效判定（steer-4）：rejected 一律不生效并具名；
    # pending / accepted 生效。
    if str(entry.get("review_status", "")) == "rejected":
        return None, "review_status_rejected", None
    match = entry["match"]
    site = _match_project_site(match, mutants)
    if site is None:
        return None, "site_not_found", None
    if match.get("scope_id") != getattr(site, "scope_id", None):
        return None, "site_not_found", None
    if match.get("scope_hash") != scopes.get(getattr(site, "scope_id", None)):
        return None, "function_changed", None
    guard_fail = _data_convention_guard_fail(entry, verdicts)
    if guard_fail is not None:
        return None, guard_fail, None
    return site.stable_id, None, site


def _match_project_site(match: dict, mutants: list):
    """匹配键定位位点（steer R8 第 2 条补充，机械抽取）：match 带
    site_index 时按 (scope_id, scope_hash, site_index, column, kind,
    operator, original, mutated) 匹配，line 只用于展示；无 site_index
    的旧条目退回六项全等（含 line），schema 不升。"""
    if match.get("site_index") is not None:
        return _match_site_by_index(match, mutants)
    return _match_site_by_six(match, mutants)


def _match_site_by_index(match: dict, mutants: list):
    """site_index 键匹配（_project_effectiveness 机械抽取；位点身份的
    五项签名比较与差分复用共用 ops.site_fields_equal——tidy2 DRY）。"""
    return next((m for m in mutants
                 if getattr(m, "scope_id", None) == match.get("scope_id")
                 and getattr(m, "n", None) == match.get("site_index")
                 and site_fields_equal(match, m, _SITE_MATCH_KEYS)),
                None)


def _match_site_by_six(match: dict, mutants: list):
    """六项全等匹配（含 line；无 site_index 的旧条目，机械抽取；五项
    签名比较与差分复用共用 ops.site_fields_equal——tidy2 DRY）。"""
    return next((m for m in mutants
                 if getattr(m, "line", None) == match.get("line")
                 and site_fields_equal(match, m, _SITE_MATCH_KEYS)),
                None)


def _data_convention_guard_fail(entry: dict,
                                verdicts: "GuardVerdicts | None") -> "str | None":
    """data_convention 守护判定（HIGH-1 修复路径，机械抽取）：红集来自
    map 基线快照 `red_pairs`，身份集来自归属图 `arms.gut_full`（R6 首版
    读 passing/failing 键——快照根本没有这两个键，判定表恒空）。判定序：
    红 → 缺失 → 绿；红权威（快照知道它的真实结局），身份缺失次之。
    非 data_convention 条目不设防（None）。"""
    if entry["category"] != "data_convention":
        return None
    if verdicts is None:
        return "guard_test_unverified"
    for guard in entry["guard_tests"]:
        variants = _guard_variants(guard)
        if any(k in verdicts.reds for k in variants):
            return "guard_test_red"
        if not any(k in verdicts.identities for k in variants):
            return "guard_test_missing"
    return None


_verdict_table_warned = False


def _fresh_verdict_table(project_root: str) -> "GuardVerdicts | None":
    """新鲜归属图的守护判定面（guard 校验用，HIGH-1 修复后的真实路径）。

    红集 = map 源基线快照的 `red_pairs`（快照只产出 rc/tail/elapsed/
    source/red_names/red_pairs——R6 首版读的 passing/failing 键不存在，
    判定表恒空）；身份集 = 归属图 `arms.gut_full.test_to_files` 的身份
    （存在性判定）。两种键形（`res://` 全路径 / 项目内相对）都进表。

    拿不到新鲜映射（map 缺失/不新鲜/快照不可得）→ None
    （guard_test_unverified——登记不生效，位点照跑）。不可得的原因
    stderr 具名披露一次（不静默吞）。"""
    global _verdict_table_warned
    try:
        from .map_contract import view as _mc_view
        from .verdict_source import map_baseline_snapshots, baseline_source

        if baseline_source() != "map":
            return None
        # freshness 由 map_baseline_snapshots（五查门）与 map_contract 视图
        # 内部判定——这里不再另发选面解析（空目标在严格模式必抛
        # target_outside_project，只会把整条路径打成 unverified）。
        snaps, _fail = map_baseline_snapshots([], project_root, None)
        doc = _mc_view(project_root).doc
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        snap = (snaps or {}).get(None) or {}
        return _build_guard_verdicts(doc, arm, snap)
    except Exception as e:  # noqa: BLE001 — 判定表不可得 = unverified
        if not _verdict_table_warned:
            _verdict_table_warned = True
            print(f"equivalence ledger: fresh verdict table unavailable "
                  f"({type(e).__name__}: {e}) — data_convention guard "
                  "tests are guard_test_unverified this run", file=sys.stderr)
        return None


def _build_guard_verdicts(doc: dict, arm: dict, snap: dict) -> GuardVerdicts:
    """守护判定面组装（_fresh_verdict_table 机械抽取，判定序与键形不变）。
    红集 = map 源基线快照的 `red_pairs`（快照只产出 rc/tail/elapsed/
    source/red_names/red_pairs——R6 首版读的 passing/failing 键不存在，
    判定表恒空）；身份集 = 归属图 `arms.gut_full.test_to_files` 的身份
    （存在性判定）。两种键形（`res://` 全路径 / 项目内相对）都进表。"""
    table: dict = {}
    identities: set = set()
    # MEDIUM-1（R9）：存在性数据源取**全集**——test_to_files 只含命中
    # 生产文件探针行的测试；跑过且绿的守护测试（如只读数据表/断言约定
    # 的典型形态）没有归属文件也会缺席，被误判 guard_test_missing。
    # test_verdicts 是地图契约要求守恒的全集（§SPEC-025），键（跳过
    # gherkin://）并入身份集。红对仍以快照 red_pairs 为准（表内红条
    # 目经 red_pairs 同源派生）。
    for ident in (doc.get("test_verdicts") or {}):
        if str(ident).startswith("gherkin://"):
            continue
        for key in _guard_variants(str(ident)):
            identities.add(key)
    for ident in (arm.get("test_to_files") or {}):
        for key in _guard_variants(str(ident)):
            identities.add(key)
            table.setdefault(key, "passed")
    reds: set = set()
    for sr, t in (snap.get("red_pairs") or []):
        for key in _guard_variants(f"{sr}::{t}"):
            reds.add(key)
            table[key] = "failed"
    return GuardVerdicts(table=table, identities=identities, reds=reds)


# ---------------------------------------------------------------------------
# 询问入口（每个文件每次运行恰一次）
# ---------------------------------------------------------------------------

@dataclass
class LedgerResult:
    matches: dict = field(default_factory=dict)
    system_pruned: dict = field(default_factory=dict)
    registered: list = field(default_factory=list)
    ineffective: list = field(default_factory=list)
    system_counts: dict = field(default_factory=dict)


def query_file(project_root: str, src: str, mutants: list,
               file_label: str = "",
               enabled: bool | None = None,
               project_entries: "list[dict] | None" = None,
               verdict_table: "GuardVerdicts | None" = None,
               scopes: "dict | None" = None) -> LedgerResult:
    """等价账本唯一询问入口：位点生成并标定 id 之后、排运行计划之前调用。

    verdict_table：预构的守护判定面（None = 现场经 _fresh_verdict_table
    取）；其余返回形态同前。registered / ineffective 为项目条目的生效与
    具名未生效清单。
    """
    on = resolve_enabled(enabled)
    result = LedgerResult()
    sites = (_collect_site_map(src, project_root)
            if (on and mutants) else {})
    rules, items = _match_system_entries(on, mutants, sites, result)
    result.system_counts = rules
    result.system_pruned = {
        "enabled": on,
        "rules": rules,
        "sites_before": len(mutants),
        "sites_after": len(mutants) - len(items),
        "items": items,
        "execution_cost_saved": {
            "mutants_pruned": len(items),
            "note": ("每剪枝位点省一轮 GUT 腿；绝对秒数见实测对比，"
                     "估算不作结论"),
        },
    }
    if on and project_entries is None:
        project_entries = load_project_ledger(project_root)
    if on and project_entries:
        # 契约 13：只评估 match.file 是本文件的条目；别的文件的条目不进
        # 本文件的报告（site_not_found 也不出现）。
        forms = _file_forms(project_root, file_label)
        project_entries = [e for e in project_entries
                           if str(e.get("match", {}).get("file", ""))
                           .strip().casefold() in forms]
        table = verdict_table if verdict_table is not None else \
            _fresh_verdict_table(project_root)
        scope_map = scopes or {}
        for entry in project_entries:
            eid = f"project:{entry.get('match', {}).get('file', '')}:" \
                  f"{entry.get('match', {}).get('line', '')}:" \
                  f"{entry.get('match', {}).get('column', '')}:" \
                  f"{entry.get('operator', entry.get('match', {}).get('operator', ''))}:" \
                  f"{entry.get('date', '')}"
            sid, reason, site = _project_effectiveness(
                entry, project_root, mutants, scope_map, table)
            row = {"entry": eid, "id": eid, "source": "project",
                   "category": entry["category"], "reason": entry["reason"],
                   "premise": entry["premise"],
                   "guard_tests": entry["guard_tests"],
                   "registered_by": entry["registered_by"],
                   "date": entry["date"],
                   "review_status": entry["review_status"],
                   "match": entry["match"]}
            if reason is not None:
                result.ineffective.append({**row, "why": reason})
                continue
            result.matches[sid] = {**row, "line": site.line,
                                   "column": site.column, "kind": site.kind,
                                   "operator": site.operator,
                                   "original": site.original,
                                   "mutated": site.mutated}
            result.registered.append({**row, "stable_id": sid})
    return result


def equivalent_label(info: dict) -> str:
    """HIGH-1（R10）唯一取号入口：等价匹配记录 → 展示名。

    query_file 的匹配记录形态统一：系统条目带 `id`，项目条目带
    `entry` 与 `id`（同值）——消费方（sitegate 的 decide /
    decide_forced、dry-run 与实跑的强制寻址路径）一律经本函数取号，
    不得各自按键取值。"""
    return (f"{info.get('source', 'system')}:"
            f"{info.get('entry') or info.get('id') or '?'}")


def _match_system_entries(on: bool, mutants: list, sites: dict,
                          result: LedgerResult) -> "tuple[dict, list]":
    """系统条目匹配循环（query_file 机械抽取，遍历顺序与披露键不变）：
    每个命中的位点写 result.matches 并产出 items 行；返回 (规则计数,
    items)。账本关闭（on=False）立即停。"""
    rules: dict = {}
    items: list = []
    for m in mutants:
        if not on:
            break
        entry = _match_system(m, sites)
        if entry is None:
            continue
        result.matches[m.stable_id] = {
            **entry.disclosure(),
            "line": m.line, "column": m.column, "kind": m.kind,
            "operator": m.operator, "original": m.original,
            "mutated": m.mutated,
        }
        rules[entry.id] = rules.get(entry.id, 0) + 1
        items.append({
            "stable_id": m.stable_id, "rule": entry.id,
            "proof": entry.reason, "line": m.line, "column": m.column,
            "kind": m.kind, "operator": m.operator, "original": m.original,
            "mutated": m.mutated, "source": "system",
            "category": entry.category,
        })
    return rules, items


def disclose_summary(result: "LedgerResult") -> dict:
    """报告面加法键（契约 7）：equivalent_registered / equivalent_ineffective。"""
    out: dict = {}
    if result.registered:
        out["equivalent_registered"] = result.registered
    if result.ineffective:
        out["equivalent_ineffective"] = result.ineffective
    return out


def stderr_disclose(project_root: str) -> None:
    """项目账本在场时一次性披露（可见性，不改判定）。"""
    path = Path(project_root) / PROJECT_LEDGER_NAME
    if path.is_file():
        count = 0
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            count = len(doc.get("entries") or [])
        except (OSError, ValueError):
            return
        print(f"equivalence ledger: project entries file in play "
              f"({path}) with {count} entr{'y' if count == 1 else 'ies'}",
              file=sys.stderr)
