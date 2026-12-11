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
from pathlib import Path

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
    """记录列表 → 归一化键集合；None = 基线报错集不可得（不默认空）。

    入参两形态：dict 记录列表（cold 源/parity 实测）逐条归一化；str
    （或其集合/列表——地图源读回的**已归一化键**）原样直通。图里存的
    是键不是记录，非 dict 一律丢弃的旧行为会把地图源基线悄悄折成空集
    （假击杀方向），故 str 必须直通。"""
    if records is None:
        return None
    if isinstance(records, (set, frozenset)):
        return {k for k in records if isinstance(k, str)}
    keys: set[str] = set()
    for rec in records:
        if isinstance(rec, str):
            keys.add(rec)
            continue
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
    """报错记录 test_id 的脚本段 → res:// 路径（重名归属的脚本头）。

    两种 test_id 形态：钩子注册身份 `res://x.gd::test_y` 与 tracker 形态
    `res://x.gd:test_y`——都取最后一个冒号前的脚本段（去尾冒号）。"""
    test = str((rec or {}).get("test") or "")
    if ":" not in test:
        return None
    script = test.rsplit(":", 1)[0].rstrip(":")
    if script.startswith("res://"):
        return script
    return f"res://{script}"


def error_identity(rec: dict) -> "str | None":
    """报错记录的合并身份（脚本::测试名）——增量合并的分组键。"""
    script = owner_script_of(rec)
    name = owner_test_of(rec)
    if not script or not name:
        return None
    return f"{script}::{name}"


def merge_gut_error_map(old_map: "dict[str, list[str]] | None",
                        fresh_records: "list[dict] | None",
                        dropped_scripts: "set[str] | None" = None,
                        removed_scripts: "set[str] | None" = None,
                        rerun_scripts: "set[str] | None" = None
                        ) -> "dict[str, list[str]] | None":
    """§SPEC-018（J-R8）：增量续新的报错面按测试合并——重跑的测试换新、
    没重跑的保留、被删/被丢的测试清掉（与 test_verdicts 合并同口径）。

    old_map：图里已有的 {身份: [归一化键]}；fresh_records：本次续新读的
    记录（None = 本腿报错面**不可得**——sink 缺席/解析不出；[] = 已知
    空集）；rerun_scripts：本轮真正跑完的重跑脚本——其中没在 fresh 记录
    里出现的测试 = 跑干净了，其预期报错换新为空（否则旧条目残留会把真
    击杀当成「基线已有」漏杀）。None → 不可得（调用方按判据 (c) 退回披
    露，不默认空）：旧图无报错面时续新只重跑部分测试、合并出的面残缺，
    不当基线；fresh=None 且确实重跑了测试时同样面残缺 → 不可得（J-R14，
    不清旧条目假装跑干净）。"""
    if old_map is None:
        return None
    # J-R14：本腿报错面不可得（fresh_records=None——sink 缺席或解析不出）
    # 且确实重跑了测试 = 面残缺，按不可得处理（不得清掉旧条目假装「跑
    # 干净」：缺掉的预期报错在变异体下出现会被当成新报错假击杀）；本轮
    # 没有重跑面（rerun_scripts 空）时旧面未被触碰，原样保留仍合法。
    if fresh_records is None and rerun_scripts:
        return None
    merged = _drop_dead_tests(dict(old_map), dropped_scripts,
                              removed_scripts)
    fresh_groups = _group_fresh(fresh_records)
    if rerun_scripts:
        rerun = {Path(s).name for s in rerun_scripts}
        for ident in list(merged):
            if ident in fresh_groups:
                continue
            script = ident.rsplit("::", 1)[0]
            if Path(script).name in rerun:
                merged.pop(ident, None)
    for ident, keys in fresh_groups.items():
        merged[ident] = sorted(keys)
    return merged


def _drop_dead_tests(mapping: dict, dropped_scripts, removed_scripts
                     ) -> dict:
    """被删/被丢脚本的测试身份清掉（basename 对齐）。"""
    dropped = {Path(s).name for s in (dropped_scripts or ())}
    removed = {Path(s).name for s in (removed_scripts or ())}
    for ident in list(mapping):
        script = ident.rsplit("::", 1)[0]
        if Path(script).name in dropped or Path(script).name in removed:
            mapping.pop(ident, None)
    return mapping


def _group_fresh(fresh_records) -> "dict[str, list[str]]":
    """fresh 记录按合并身份分组（去重保序）。"""
    groups: dict[str, list[str]] = {}
    for rec in (fresh_records or []):
        ident = error_identity(rec)
        key = normalize_gut_error(rec)
        if not ident or not key:
            continue
        groups.setdefault(ident, [])
        if key not in groups[ident]:
            groups[ident].append(key)
    return groups
