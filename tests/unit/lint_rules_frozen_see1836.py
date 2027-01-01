"""SEE-1836 §SPEC-012 规范沉淀：E2 登记表只减不增（非测试模块）。

Owner 2027-01-01 19:51 答卡「从现在起不许新增，冻在 69 个」：E2 的
``_MUTABLE_STATE_REGISTRY``（``lint_rules_see1773.py``）以
``frozen_mutable_state_see1836.json`` 的冻结允许集为上界——登记表必须
是冻结集的子集，登记表新增清单外条目即红；冻结集条数以常量硬顶钉住，
下调允许、上调即红（上调须 Owner 裁决并同步常量与数据文件）。E2 本体
的双向一致检查（新增状态必须登记、条目陈旧即红）在
``lint_rules_see1773.py`` 保持不变，本模块只加「登记表对冻结集」这一层。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

FROZEN_BASELINE_JSON = Path(__file__).parent / "frozen_mutable_state_see1836.json"

# Owner 2027-01-01 19:51 答卡：冻在 69 个。上调 = 先改这里再改数据，须
# Owner 裁决留痕；下调允许（冻结集与登记表对应条目同一提交摘除）。
FROZEN_MUTABLE_STATE_HARD_CAP = 69


def frozen_allow_set(path=FROZEN_BASELINE_JSON) -> "set[tuple[str, str]]":
    """冻结允许集 {(文件, 名字)}；数据文件缺失或形态非法即抛错（正门变红）。"""
    doc = json.loads(path.read_text(encoding="utf-8"))
    frozen = doc["frozen"]
    if not isinstance(frozen, list) or not all(
            isinstance(p, list) and len(p) == 2
            and all(isinstance(x, str) for x in p) for p in frozen):
        raise ValueError(
            "frozen_mutable_state_see1836.json 形态非法："
            "frozen 须为 [文件, 名字] 二元组的列表")
    return {(p[0], p[1]) for p in frozen}


def frozen_cap_offenders(frozen,
                         hard_cap=FROZEN_MUTABLE_STATE_HARD_CAP) -> list:
    """冻结集条数超过硬顶即红（下调允许，上调须 Owner 裁决）。"""
    out = []
    if len(frozen) > hard_cap:
        out.append(
            f"冻结允许集 {len(frozen)} 条超过硬顶 {hard_cap}"
            "（SEE-1836 §SPEC-012）—— 上调须 Owner 裁决并同步常量与"
            "数据文件")
    return out


def frozen_registry_offenders(registry_keys, frozen,
                              hard_cap=FROZEN_MUTABLE_STATE_HARD_CAP) -> list:
    """E2 只减不增违规文案：登记表新增冻结集之外的条目 + 冻结集超硬顶。

    registry_keys：``_MUTABLE_STATE_REGISTRY`` 的 (文件, 名字) 键集合。
    条目陈旧（符号消失或已无写点）由 E2 本体的双向一致检查判红，不在
    本层重复。"""
    out = list(frozen_cap_offenders(frozen, hard_cap))
    for rel, name in sorted(set(registry_keys) - set(frozen)):
        out.append(
            f"{rel}: 登记条目 {name} 不在冻结允许集（SEE-1836 §SPEC-012"
            " 只减不增）—— 全局状态从现在起不许新增：改为显式上下文"
            "对象，或经 Owner 裁决上调冻结集")
    return out


# 内容指纹（SEE-1836 硬化目标83）：69 个 (文件, 名字) 对排序后规范 JSON 的
# SHA-256，单独放在规则文件本常量里（与 JSON 数据文件分属两处改动点）。
# 先摘一条再放一条新键保持 69 条的换键写法，必须同时改本常量才能过门。
FROZEN_MUTABLE_STATE_SHA256 = (
    "5f1f8038ac203055981732138b390298793857c8868883a992be6911e0507cc1")


def frozen_fingerprint(frozen) -> str:
    """冻结允许集的内容指纹：对排序后的 [文件, 名字] 列表做规范 JSON 序列化后取 SHA-256。"""
    canon = json.dumps(sorted([list(p) for p in frozen]),
                       ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def frozen_fingerprint_offenders(frozen,
                                 expected_sha256: "str | None" = None) -> list:
    """内容指纹与钉值不一致即红（与条数硬顶、子集检查正交）。"""
    expected = (FROZEN_MUTABLE_STATE_SHA256 if expected_sha256 is None
                else expected_sha256)
    actual = frozen_fingerprint(frozen)
    if actual != expected:
        return [
            f"冻结允许集内容指纹 {actual} 与钉值 {expected} 不一致"
            "（SEE-1836 §SPEC-012 只减不增）—— 换入或新增冻结条目须 "
            "Owner 裁决，并显式同步第二处常量 FROZEN_MUTABLE_STATE_SHA256"
        ]
    return []
