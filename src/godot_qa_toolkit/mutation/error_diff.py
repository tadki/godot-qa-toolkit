"""§SPEC-018（工作项 J）：报错差集击杀——归一化与差集原语。

归一化规则（契约同步）：报错记录归一为 ``type|msg|loc|test`` 键，其中
行号（``:N``）抹平为 ``:N``、十六进制地址（``0x…``）抹平为 ``0xX``、
路径中的随机段（8 位以上十六进制连字符段）抹平为 ``UID``、消息截断
200 字。判定不看 ``handled``；归属到测试 = 记录 ``test`` 字段非空
（GUT tracker 的 test_id 形态 ``<file>:<name>[idx]``，函数名取 ``name``
段并做参数化归一化）。
"""

from __future__ import annotations

import re

_LINE_NO = re.compile(r":\d+")
_HEX_ADDR = re.compile(r"0x[0-9a-fA-F]+")
_UID_SEG = re.compile(r"-[0-9a-fA-F]{8,}(?=[./\\]|$)")
# J-R5：Godot 实例编号（「节点名#数字」）每次运行不同——抹平防假击杀。
_INSTANCE_ID = re.compile(r"#\d+")
_MSG_CAP = 200


def normalize_gut_error(rec: dict) -> "str | None":
    """报错记录 → 归一化键（易变部分抹平；None = 非 dict 记录）。"""
    if not isinstance(rec, dict):
        return None
    kind = str(rec.get("type", ""))
    msg = _INSTANCE_ID.sub("#N", _UID_SEG.sub("-UID", _HEX_ADDR.sub(
        "0xX", _LINE_NO.sub(":N", str(rec.get("msg") or "")))))
    loc = _INSTANCE_ID.sub("#N", _UID_SEG.sub("-UID", _LINE_NO.sub(
        ":N", str(rec.get("loc") or ""))))
    test = str(rec.get("test") or "")
    return f"{kind}|{msg[:_MSG_CAP]}|{loc}|{test}"


def normalized_keys(records) -> "set[str] | None":
    """记录列表 → 归一化键集合；None = 基线报错集不可得（不默认空）。"""
    if records is None:
        return None
    keys: set[str] = set()
    for rec in records:
        key = normalize_gut_error(rec)
        if key is not None:
            keys.add(key)
    return keys


def error_diff_keys(mutant_records, baseline_records) -> "set[str] | None":
    """变异体报错 − 基线报错；任一侧不可得 → None（退回现行判定）。"""
    mutant = normalized_keys(mutant_records)
    baseline = normalized_keys(baseline_records)
    if mutant is None or baseline is None:
        return None
    return mutant - baseline


def owner_test_of(rec: dict) -> "str | None":
    """报错记录的归属测试函数名（test_id 的 name 段，参数化归一化）。"""
    test = str((rec or {}).get("test") or "")
    if ":" in test:
        test = test.rsplit(":", 1)[1]
    if "[" in test:
        test = test.split("[", 1)[0]
    from .identity import normalize_test_name
    return normalize_test_name(test) if test else None


def owner_script_of(rec: dict) -> "str | None":
    """报错记录 test_id 的脚本段 → res:// 路径（重名归属的脚本头）。"""
    test = str((rec or {}).get("test") or "")
    if ":" not in test:
        return None
    script = test.rsplit(":", 1)[0]
    if script.startswith("res://"):
        return script
    return f"res://{script}"
