"""SEE-1836 §SPEC-012 用例：E2 登记表只减不增（冻结允许集 + 硬顶）。

承载目标 ``//tests/unit:test_atomization_lint_frozen_see1836``（集成分支
上没有这个目标——本套用例对「只减不增是否落地」有判别力）。本文件
≤18 条、不登记条数基线。E2 本体检查（新增状态必须登记、条目陈旧即红）
不在此重复，真实树正门把两层串联；合成负例走规则函数的参数注入，不在
用例里引用 ``src/`` 私有符号。
"""

import hashlib
import json  # gazelle:include_dep //:cat_src_all_info

import pytest

from tests.unit.lint_rules_frozen_see1836 import (
    FROZEN_BASELINE_JSON,
    FROZEN_MUTABLE_STATE_HARD_CAP,
    FROZEN_MUTABLE_STATE_SHA256,
    frozen_allow_set,
    frozen_cap_offenders,
    frozen_fingerprint,
    frozen_fingerprint_offenders,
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


# ───────────── 硬化增量（目标82 存活变异补强 + 目标83 内容指纹） ─────────────
# 以下全部为新增用例；上方既有 6 条用例体与断言零改动。文件总条数 ≤18、
# 不登记条数基线；不新增任何 tests→src 私有符号引用。


def test_frozen_real_tree_fingerprint_and_registry_gate():
    """真实树正门（目标83）：冻结集内容指纹等于独立第二处常量钉值，且独立
    重算 SHA-256 一致、登记表 ⊆ 冻结集、hard_cap 层零违规。"""
    frozen = frozen_allow_set()
    assert len(frozen) <= FROZEN_MUTABLE_STATE_HARD_CAP
    assert frozen_registry_offenders(REGISTRY_KEYS, frozen) == []
    assert frozen_fingerprint_offenders(frozen) == []
    assert frozen_fingerprint(frozen) == FROZEN_MUTABLE_STATE_SHA256
    assert FROZEN_MUTABLE_STATE_SHA256 == (
        "5f1f8038ac203055981732138b390298793857c8868883a992be6911e0507cc1")
    canon = json.dumps(sorted([list(p) for p in frozen]),
                       ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(canon.encode("utf-8")).hexdigest() == (
        FROZEN_MUTABLE_STATE_SHA256)


def test_frozen_fingerprint_canonical_order_and_sensitivity():
    """指纹性质（防指纹函数恒真/不排序变异）：顺序无关、单字段改动敏感。"""
    a = ("src/a.py", "_A")
    b = ("src/b.py", "_B")
    c = ("src/c.py", "_C")
    base = [a, b, c]
    fp = frozen_fingerprint(base)
    assert frozen_fingerprint(list(reversed(base))) == fp
    assert frozen_fingerprint(set(base)) == fp
    assert len(fp) == 64 and all(ch in "0123456789abcdef" for ch in fp)
    assert frozen_fingerprint({a, b, ("src/c.py", "_C2")}) != fp
    assert frozen_fingerprint({("src/a2.py", "_A"), b, c}) != fp
    assert frozen_fingerprint({b, a, c}) == fp
    # 等长集合不同内容不得同指纹（杀只哈希长度或返回常量的变异）
    assert frozen_fingerprint({a, b}) != frozen_fingerprint({a, c})


def test_frozen_fingerprint_offenders_match_mismatch_and_pin(monkeypatch):
    """frozen_fingerprint_offenders 行为：匹配零违规、不匹配 1 条含双摘要、
    缺省 expected_sha256 读取模块常量（含运行时补丁联动）。"""
    import tests.unit.lint_rules_frozen_see1836 as fz_mod
    fs = {("src/a.py", "_A"), ("src/b.py", "_B")}
    d = frozen_fingerprint(fs)
    assert frozen_fingerprint_offenders(fs, expected_sha256=d) == []
    hits = frozen_fingerprint_offenders(fs, expected_sha256="0" * 64)
    assert len(hits) == 1
    assert "内容指纹" in hits[0] and d in hits[0] and ("0" * 64) in hits[0]
    # 缺省参数走模块常量（monkeypatch 模块常量后缺省调用随之判红）
    assert frozen_fingerprint_offenders(fs, expected_sha256=d) == []
    assert frozen_fingerprint_offenders(fs) != []  # fs 非真实 69 集
    monkeypatch.setattr(fz_mod, "FROZEN_MUTABLE_STATE_SHA256", d)
    assert frozen_fingerprint_offenders(fs) == []


def test_frozen_swap_key_still_69_caught_by_fingerprint():
    """目标83 核心反例：登记表与冻结集同步摘一条 + 放进一条不同新键，总数
    仍 69 且子集成立——旧两层检查判绿，内容指纹必须判红；显式改第二处
    指纹常量（expected_sha256 同步更新）后才放行。"""
    frozen = frozen_allow_set()
    reg = set(REGISTRY_KEYS)
    assert len(frozen) == 69 and reg <= frozen
    drop = sorted(reg)[0]
    new_entry = ("src/godot_qa_toolkit/x/swap_in_new.py", "_SWAP_IN_NEW_STATE")
    assert new_entry not in frozen
    reg_swapped = (reg - {drop}) | {new_entry}
    frozen_swapped = (frozen - {drop}) | {new_entry}

    assert len(frozen_swapped) == 69
    assert reg_swapped <= frozen_swapped
    assert frozen_registry_offenders(reg_swapped, frozen_swapped) == []

    fp_hits = frozen_fingerprint_offenders(frozen_swapped)
    assert len(fp_hits) == 1, fp_hits
    assert "内容指纹" in fp_hits[0] and "FROZEN_MUTABLE_STATE_SHA256" in fp_hits[0]
    new_fp = frozen_fingerprint(frozen_swapped)
    assert frozen_fingerprint_offenders(
        frozen_swapped, expected_sha256=new_fp) == []


def test_frozen_allow_set_custom_path_and_strict_shape(tmp_path):
    """杀 FZ-01/FZ-02/FZ-03：frozen_allow_set(path=...) 必须读传入路径并严格
    校验二元组长度与字符串元素类型（非法形态抛 ValueError）。"""
    good = tmp_path / "custom_ok.json"
    rows = [[f"src/fake/m{i}.py", f"_S_{i}"] for i in range(25)]
    good.write_text(json.dumps({"hard_cap": 69, "frozen": list(reversed(rows))},
                               indent=2), encoding="utf-8")
    expected = {(r[0], r[1]) for r in rows}
    got = frozen_allow_set(path=good)
    assert got == expected and len(got) == 25

    bad_cases = [
        {"hard_cap": 69, "frozen": [["src/a.py", "_A", "extra"]]},
        {"hard_cap": 69, "frozen": [["src/a.py"]]},
        {"hard_cap": 69, "frozen": [["src/a.py", 123]]},
        {"hard_cap": 69, "frozen": "not-a-list"},
        {"hard_cap": 69, "frozen": [["src/a.py", ["nested"]]]},
    ]
    for i, doc in enumerate(bad_cases):
        p = tmp_path / f"bad_{i}.json"
        p.write_text(json.dumps(doc), encoding="utf-8")
        with pytest.raises(ValueError):
            frozen_allow_set(path=p)


def test_frozen_cap_explicit_hard_cap_forwarding():
    """杀 FZ-05：frozen_cap_offenders 与 frozen_registry_offenders 对显式
    hard_cap 参数生效，等于硬顶不红、超硬顶才红。"""
    fs = {("src/a.py", "_1"), ("src/a.py", "_2"), ("src/a.py", "_3")}
    assert frozen_cap_offenders(fs, hard_cap=3) == []
    cap_hits = frozen_cap_offenders(fs, hard_cap=2)
    assert len(cap_hits) == 1 and "3" in cap_hits[0] and "2" in cap_hits[0]

    r_hits = frozen_registry_offenders(fs, fs, hard_cap=2)
    assert len(r_hits) == 1 and "2" in r_hits[0], r_hits
    assert frozen_registry_offenders(fs, fs, hard_cap=3) == []
    mixed = frozen_registry_offenders(fs | {("src/x.py", "_OUT")}, fs, hard_cap=2)
    assert len(mixed) == 2, mixed


def test_frozen_offenders_sorted_and_path_named():
    """杀 FZ-06/FZ-07：多条冻结集外条目按 (rel, name) 排序输出，且每条同时
    点名 rel 文件路径与符号名。"""
    p1 = ("src/zzz_later.py", "_ZZ_NAME")
    p2 = ("src/aaa_first.py", "_AA_NAME")
    hits = frozen_registry_offenders({p1, p2}, set())
    assert len(hits) == 2, hits
    assert "src/aaa_first.py" in hits[0] and "_AA_NAME" in hits[0]
    assert "src/zzz_later.py" in hits[1] and "_ZZ_NAME" in hits[1]
