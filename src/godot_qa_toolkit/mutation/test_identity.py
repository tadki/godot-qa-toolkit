"""测试身份归一公共底座（SEE-1754 §SPEC-010）：`equivalent`（等价账本
守护归一，宽松）与 `verdict_source`（map 基线红集恢复）此前各自维护
`res://`/项目相对/`./`/basename 归一——两个实现漂移会让「登记的守护测
试」与「判定表恢复的红对」对不上。两侧共用本模块的无依赖归一。

边界（刻意不收进这里）：verdict_source 的 `test_verdicts` 守恒门
（fail-loud，§SPEC-025）与 gherkin:// 跳过留在 verdict_source；本模块
不做任何判定，只做键形归一。
"""

from __future__ import annotations

from pathlib import Path

_RES_PREFIX = "res://"
_DOT_SLASH = "./"


def normalize_base(identity: str) -> str:
    """身份键的基形：剥首尾空白、`res://` 前缀、`./` 前缀（先 res 后
    ./，`res://./x` 也归一到 `x`）。"""
    base = str(identity).strip()
    if base.startswith(_RES_PREFIX):
        base = base[len(_RES_PREFIX):]
    if base.startswith(_DOT_SLASH):
        base = base[len(_DOT_SLASH):]
    return base


def identity_variants(guard: str) -> "list[str]":
    """身份键的两种写法形态：`res://` 全路径与项目内相对路径（登记人两
    种写法都必须能命中归属图身份，不因写法失配）。基形为空只剩 res 形。"""
    base = normalize_base(guard)
    out = [f"{_RES_PREFIX}{base}"]
    if base:
        out.append(base)
    return out


def basename_registry(tests_face) -> "dict[str, str]":
    """测试面清单 → basename 到 `res://` 全路径注册表（首见优先）。判定
    表绿测条目本无 script 键，红测回退裸 basename 时经此恢复目录信息。"""
    registry: "dict[str, str]" = {}
    for rel in (tests_face or {}):
        registry.setdefault(Path(str(rel)).name, "res://" + str(rel))
    return registry


def resolve_script(entry_script: str, ident: str,
                   registry: "dict[str, str] | None") -> str:
    """红测条目的脚本恢复三级回退（§SPEC-030/D10 语义原样搬移）：表内
    完整路径优先（同名碰撞按完整路径消歧，不按 basename 把另一目录绿
    杀手误跳过）→ 注册表 basename 反查 → 身份段兜底；无 `res://` 前缀
    一律补全。"""
    script = str(entry_script or "")
    if not script:
        head = str(ident).split("::", 1)[0]
        script = (registry or {}).get(head, "")
    if not script:
        script = str(ident).split("::", 1)[0]
    if not script.startswith(_RES_PREFIX):
        script = _RES_PREFIX + script
    return script


def split_script_test(ident: str) -> "tuple[str, str]":
    """`script::test` 身份拆分（无 `::` 时测试名空串）。"""
    parts = str(ident).split("::", 1)
    return (parts[0], parts[1] if len(parts) == 2 else "")
