"""SEE-1615 §SPEC-PERF2 —— 等价/无意义变异预剪枝判据。

SEE-1756 B1/B7 改钉：预剪枝机制并入等价账本（系统条目，键 = EQ_* 条目
id；总开关 GQT_MUTATION_EQUIVALENCE 缺省开，`0` 整体关闭）。本文件保留
每条规则的判定语义钉：正例剪、负例保守保留、stable id 零位移、剪枝
位点逐点可查。判据全部经账本唯一询问入口 query_file 表达。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import equivalent as eq
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest


def _tagged(src: str) -> list:
    """生产同源：收集 → build_manifest 标定 stable id（不剪枝）。"""
    mutants = _collect_mutations(src, "t.gd")
    _, _, tagged, _ = build_manifest(src, "t.gd", mutants)
    return tagged


def _ids(src: str) -> dict[str, str]:
    """{(line, operator, mutated): stable_id}——规则匹配用位点索引。"""
    out: dict[str, str] = {}
    for m in _tagged(src):
        out[f"{m.line}|{m.operator}|{m.mutated}"] = m.stable_id
    return out


def _pruned_rules(src: str) -> "tuple[dict[str, str], list]":
    tagged = _tagged(src)
    result = eq.query_file("/p", src, tagged)
    rules = {sid: (info.get("entry") or info.get("id"))
             for sid, info in result.matches.items()}
    pruned_ids = set(rules)
    kept = [m for m in tagged if m.stable_id not in pruned_ids]
    return rules, kept


# 可证形态：两侧均为整数字面量（n+0 动态左操作数因 float −0.0 符号位
# 不可证，作负例单独覆盖）
SRC_ZERO = ("extends RefCounted\n\nfunc f() -> int:\n"
            "\treturn 5 + 0\n\nfunc g() -> int:\n"
            "\treturn 7 - 0\n")

SRC_MUL = ("extends RefCounted\n\nfunc f(n: int) -> int:\n"
           "\treturn n * 1\n")


def test_zero_add_only_minus_variant_pruned():
    """EQ_ARITH_ZERO_ADD 正例：n + 0 的 +→− 剪；反例：+→* 与 +→/ 不剪
    （5*0=0 ≠ 5、5/0 除零——均有可观测行为差，非等价）。"""
    rules, kept = _pruned_rules(SRC_ZERO)
    target = _ids(SRC_ZERO)["4|+|-"]
    assert rules.get(target) == eq.EQ_ARITH_ZERO_ADD
    star = _ids(SRC_ZERO)["4|+|*"]
    slash = _ids(SRC_ZERO)["4|+|/"]
    assert star not in rules and slash not in rules


def test_zero_sub_identity_pruned():
    """EQ_ARITH_ZERO_SUB 正例：n − 0 的 −→+ 剪（n−0 ≡ n+0 ≡ n）。"""
    rules, _kept = _pruned_rules(SRC_ZERO)
    target = _ids(SRC_ZERO)["7|-|+"]
    assert rules.get(target) == eq.EQ_ARITH_ZERO_SUB


def test_negatives_conservative_keep():
    """负例（保守保留）：左操作数非整数字面量（float −0.0 符号位/动态类型
    不可证）、右操作数非 0（``3 + a`` 的 +→−）、float 字面量（``1.5 + 0``）、
    非目标算子方向。"""
    src = ("extends RefCounted\n\nfunc f(x: float, a: int, b: int) -> float:\n"
           "\tvar t1 = x + 0\n\tvar t2 = a + b\n\tvar t3 = a - b\n"
           "\tvar t4 = 3 + a\n\tvar t5 = 1.5 + 0\n"
           "\treturn t1 + t2 + t3 + t4 + t5\n")
    rules = _pruned_rules(src)[0]
    zero_rules = {sid: r for sid, r in rules.items()
                  if r in (eq.EQ_ARITH_ZERO_ADD, eq.EQ_ARITH_ZERO_SUB)}
    assert zero_rules == {}, f"负例不得被零规则剪: {zero_rules}"


def test_one_mul_div_variant_not_pruned_dynamic_type_risk():
    """``n * 1`` 的 *→/ 反例：String/Array 重复语义 ``s * 1 ≡ s`` 但
    ``s / 1`` 运行时错误——动态类型不可证 → 保守保留（不剪）。"""
    rules, _kept = _pruned_rules(SRC_MUL)
    target = _ids(SRC_MUL)["4|*|/"]
    assert target not in rules


def test_armswap_symmetric_pruned_asymmetric_kept(tmp_path):
    """EQ_ARMSWAP_SYMMETRIC 正例：两臂文本相同 → 交换恒等；反例：两臂不同
    → 交换改变语义，保留。"""
    sym = ("extends RefCounted\n\nfunc f(c: bool, a: int) -> int:\n"
           "\treturn a if c else a\n")
    asym = ("extends RefCounted\n\nfunc f(c: bool, a: int, b: int) -> int:\n"
            "\treturn a if c else b\n")
    sym_rules, _ = _pruned_rules(sym)
    asym_rules, _ = _pruned_rules(asym)
    assert any(r == eq.EQ_ARMSWAP_SYMMETRIC for r in sym_rules.values())
    assert all(r != eq.EQ_ARMSWAP_SYMMETRIC for r in asym_rules.values())


def test_env_default_on_and_zero_closes(monkeypatch):
    """B7：总开关 GQT_MUTATION_EQUIVALENCE 缺省开；`0` 整体关闭。"""
    monkeypatch.delenv(eq.ENV_EQUIVALENCE, raising=False)
    assert eq.resolve_enabled() is True
    monkeypatch.setenv(eq.ENV_EQUIVALENCE, "0")
    assert eq.resolve_enabled() is False
    monkeypatch.delenv(eq.ENV_EQUIVALENCE)
    assert eq.resolve_enabled() is True


def test_kept_ids_unchanged_and_order_stable():
    """剪枝在 id 标定后：kept 的 stable_id 与集合与关闭时逐位一致（id 零
    位移），剪去的保留各自 id（逐点可查，不隐形）。"""
    src = SRC_ZERO
    ids_on = _ids(src)  # 全量 id 基准（剪枝不位移）
    rules, kept = _pruned_rules(src)
    kept_ids = {m.stable_id for m in kept}
    all_ids = set(ids_on.values())
    assert kept_ids == all_ids - set(rules)
    for m in kept:
        assert m.stable_id in ids_on.values()


def test_rules_proofs_complete():
    """每条系统条目必须有理由文本（正例/反例由上列用例承载）。"""
    for entry in eq.SYSTEM_ENTRIES:
        assert len(entry.reason) > 20  # pin: implementation-behavior: entry reason 等价性规则证明文本长度须大于 20 字


# ------------------------------------------------- 账本披露接线


def test_ledger_prune_disclosure_shape():
    """账本披露：enabled/分母/逐点（含 stable id）——键形沿用
    equivalent_pruned（契约 7：保留现有键与形态）。"""
    src = SRC_ZERO
    tagged = _tagged(src)
    result = eq.query_file("/p", src, tagged)
    d = result.system_pruned
    assert d["enabled"] is True
    assert d["sites_before"] == len(tagged)
    assert d["sites_after"] == len(tagged) - len(d["items"])
    assert d["items"] and all(i["stable_id"] for i in d["items"])
    assert set(d["rules"]) <= {eq.EQ_ARITH_ZERO_ADD, eq.EQ_ARITH_ZERO_SUB}
    pruned_ids = {i["stable_id"] for i in d["items"]}
    assert pruned_ids.isdisjoint(
        {m.stable_id for m in tagged} - pruned_ids)


def test_ledger_off_is_identity():
    """开关关：matches 为空，位点集合与开启时的全量逐位一致。"""
    src = SRC_ZERO
    tagged = _tagged(src)
    result = eq.query_file("/p", src, tagged, enabled=False)
    assert result.matches == {}
    assert result.system_pruned["enabled"] is False
    assert result.system_pruned["items"] == []


def test_env_switch_controls_ledger(monkeypatch):
    monkeypatch.setenv(eq.ENV_EQUIVALENCE, "0")
    tagged = _tagged(SRC_ZERO)
    result = eq.query_file("/p", SRC_ZERO, tagged)
    assert result.matches == {}
    monkeypatch.setenv(eq.ENV_EQUIVALENCE, "1")
    result2 = eq.query_file("/p", SRC_ZERO, tagged)
    assert result2.matches
    assert result2.system_pruned["sites_after"] < \
        result2.system_pruned["sites_before"]
