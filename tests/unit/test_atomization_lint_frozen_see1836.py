"""SEE-1836 §SPEC-012 用例：E2 登记表只减不增（冻结允许集 + 硬顶）。

承载目标 ``//tests/unit:test_atomization_lint_frozen_see1836``（集成分支
上没有这个目标——本套用例对「只减不增是否落地」有判别力）。本文件
≤18 条、不登记条数基线。E2 本体检查（新增状态必须登记、条目陈旧即红）
不在此重复，真实树正门把两层串联；合成负例走规则函数的参数注入，不在
用例里引用 ``src/`` 私有符号。
"""

import json

from tests.unit.lint_rules_frozen_see1836 import (
    FROZEN_BASELINE_JSON,
    FROZEN_MUTABLE_STATE_HARD_CAP,
    frozen_allow_set,
    frozen_registry_offenders,
)
from tests.unit.lint_rules_see1773 import (
    _MUTABLE_STATE_REGISTRY,
    module_state_candidates,
    mutable_state_offenders,
    src_files,
)

REGISTRY_KEYS = {(rel, name)
                 for rel, names in _MUTABLE_STATE_REGISTRY.items()
                 for name in names}

_PROBE_ENTRY = ("src/godot_qa_toolkit/x/newmod.py", "_PROBE_FROZEN_STATE")


def test_frozen_real_tree_gate():
    """真实树正门：登记表 ⊆ 冻结集、冻结集 ≤ 硬顶、E2 双向一致，全绿。"""
    frozen = frozen_allow_set()
    assert len(frozen) <= FROZEN_MUTABLE_STATE_HARD_CAP
    assert REGISTRY_KEYS <= frozen
    files = src_files()
    assert module_state_candidates(files), \
        "扫描域失效：src 树不在 runfiles（E2 正门空转）"
    assert mutable_state_offenders(files) == []


def test_frozen_new_registry_entry_outside_set_is_red():
    """负例：登记表新增冻结集之外的条目即红，文案点名条目。"""
    hits = frozen_registry_offenders(REGISTRY_KEYS | {_PROBE_ENTRY},
                                     frozen_allow_set())
    assert len(hits) == 1, hits
    assert "_PROBE_FROZEN_STATE" in hits[0] and "冻结允许集" in hits[0]


def test_frozen_cap_grow_is_red():
    """负例：冻结集 69→70 超硬顶即红——登记表同步加条也救不回。"""
    frozen = frozen_allow_set() | {_PROBE_ENTRY}
    hits = frozen_registry_offenders(REGISTRY_KEYS | {_PROBE_ENTRY}, frozen)
    assert len(hits) == 1, hits
    assert "70" in hits[0] and str(FROZEN_MUTABLE_STATE_HARD_CAP) in hits[0]


def test_frozen_shrink_cannot_orphan_registered_entry():
    """负例：冻结集摘条目而登记表仍在册 → 子集破坏即红（下调须与登记
    表同一提交同步，不得把在册状态甩出集外）。"""
    drop = sorted(frozen_allow_set())[0]
    frozen = frozen_allow_set() - {drop}
    hits = frozen_registry_offenders(REGISTRY_KEYS, frozen)
    assert len(hits) == 1, hits
    assert drop[1] in hits[0] and "冻结允许集" in hits[0]


def test_frozen_shrink_both_ok():
    """正例：登记表与冻结集同时摘同一条（子集成立、硬顶不超）不红。"""
    drop = sorted(REGISTRY_KEYS)[0]
    assert frozen_registry_offenders(REGISTRY_KEYS - {drop},
                                     frozen_allow_set() - {drop}) == []


def test_frozen_data_file_agrees_with_constant():
    """数据文件形态钉：JSON 内 hard_cap 与常量一致、条目形态合法——防漂移。"""
    doc = json.loads(FROZEN_BASELINE_JSON.read_text(encoding="utf-8"))
    assert doc["hard_cap"] == FROZEN_MUTABLE_STATE_HARD_CAP
    frozen = frozen_allow_set()
    assert len(doc["frozen"]) == len(frozen)
