"""SEE-1654 §SPEC-044（tidy-R8b/T-1）：全量路径 `_arms_state` 对 gherkin
臂的 9 键输出逐字节钉——形态矩阵 ①–⑤ 每形态一条常驻单元测试，直接
断言 9 键字典（tidy 前后对同一臂输入逐字节相同）。

- ① valid（含分片超时排除：`partial` / `excluded_tests` 取臂上的值）
- ② `disabled` 占位臂（orchestrator 显式暂停形态）
- ③ `_gherkin_error_result` 形态
- ④ 门控 invalid 带 `invalid_evidence`（对照后仍 `new_failures` /
  `reconciliation_failed` / 启动失败 / 不可归因失败）
- ⑤ 超时分片全排除（`excluded_tests` 非空、`partial=True`）

④⑤ 在 tidy-R8 @`8a39891` 上红（invalid 臂被改走装配函数 invalid 档，
证据键被清零、`invalid_evidence` 置 None、`excluded_tests` 清空——与
`1efdada` 的臂上真实值不同）；修后（invalid 臂恢复 1efdada 内联块）全绿。
另：增量侧 invalid 档与 ③ 逐键相同（C-3）一条常驻断言。
"""


from __future__ import annotations

from godot_qa_toolkit.measurement.attribution import _arms_state


# ---------------------------------------------------------------------------
# 臂输入夹具（五种形态，字段取自真实生产者的产物形状）
# ---------------------------------------------------------------------------

def _arm_valid_with_exclusion() -> dict:
    """① valid + 分片超时排除（partial / excluded_tests 取臂上的值）。"""
    return {"arm": "gherkin", "state": "valid", "bundles": 2,
            "bundles_data": {
                "a": {"sentinels": {"probes_fired": 5, "vacuous": False}},
                "b": {"sentinels": {"probes_fired": 3, "vacuous": True}}},
            "excluded_tests": ["tests/unit/test_x.gd::t_timeout"],
            "attribution": {"test_to_files": {
                "gherkin://feature/x::t": ["res://f.gd"],
                "gherkin://feature/y::u": ["res://f.gd"],
                "gherkin://feature/z::v": ["res://g.gd"],
                "gherkin://feature/z::w": ["res://g.gd"],
                "gherkin://feature/z::x": ["res://g.gd"],
                "gherkin://feature/z::y": ["res://g.gd"],
                "gherkin://feature/z::z": ["res://g.gd"],
            }}}


def _arm_disabled_placeholder() -> dict:
    """② disabled 占位臂（`orchestrator.gherkin_arm_disabled` 形态）。"""
    return {"arm": "gherkin", "state": "disabled",
            "invalid_reason": None, "invalid_evidence": None,
            "bundles": 0, "bundles_data": {}, "attribution": {}}


def _arm_error_result() -> dict:
    """③ `_gherkin_error_result` 形态（attribution 缺席、零 bundle）。"""
    return {"arm": "gherkin", "state": "invalid",
            "invalid_reason": ("suite_error: compile failed | "
                               "suite_residue: none"),
            "invalid_evidence": None, "bundles": 0, "bundles_data": {}}


def _arm_gated_invalid_with_evidence() -> dict:
    """④ 门控 invalid 带 `invalid_evidence`（对照后仍 new_failures）——
    臂上的真实证据与计数不得被清零。"""
    return {"arm": "gherkin", "state": "invalid",
            "invalid_reason": ("gate: comparison kept new_failures "
                               "(reconciliation_failed)"),
            "invalid_evidence": {"observed": 3, "new_failures": 2,
                                 "keys": ["k1", "k2"]},
            "bundles": 1,
            "bundles_data": {"a": {"sentinels": {"probes_fired": 5,
                                                 "vacuous": False}}},
            "excluded_tests": ["tests/unit/test_x.gd::t_timeout"],
            "attribution": {"test_to_files": {
                "gherkin://feature/x::t": ["res://f.gd"],
                "gherkin://feature/y::u": ["res://f.gd"],
                "gherkin://feature/y::v": ["res://f.gd"]}}}


def _arm_timeout_shards_invalid() -> dict:
    """⑤ 超时分片全排除（excluded_tests 非空、partial=True）的 invalid 臂
    ——排除面与计数取臂上的真实值。"""
    return {"arm": "gherkin", "state": "invalid",
            "invalid_reason": "explicit_partial_continue: shard timeout",
            "invalid_evidence": {"observed": 1, "new_failures": 1},
            "bundles": 3,
            "bundles_data": {
                "a": {"sentinels": {"probes_fired": 4, "vacuous": False}},
                "b": {"sentinels": {"probes_fired": 6, "vacuous": False}},
                "c": {"sentinels": {"probes_fired": 2, "vacuous": True}}},
            "excluded_tests": ["tests/unit/test_a.gd::t1",
                               "tests/unit/test_a.gd::t2",
                               "tests/unit/test_a.gd::t3"],
            "attribution": {"test_to_files": {
                "gherkin://feature/x::t": ["res://f.gd"]}}}


# ---------------------------------------------------------------------------
# §SPEC-044 形态矩阵（每形态直接断言 9 键字典）
# ---------------------------------------------------------------------------

def test_spec044_1_valid_with_shard_exclusion():
    """① valid + 分片超时排除：partial / excluded_tests / 证据键取臂上
    的值（tidy-R8 后仍经装配函数 valid 档——逐字节不变）。"""
    got = _arms_state((_arm_valid_with_exclusion(),))["gherkin"]
    assert got == {
        "state": "valid", "invalid_reason": None, "invalid_evidence": None,
        "partial": True,
        "excluded_tests": ["tests/unit/test_x.gd::t_timeout"],
        "bundles": 2, "pairs": 7, "probes_fired": 8, "vacuous": False,
    }, got


def test_spec044_2_disabled_placeholder():
    """② disabled 占位臂：原内联块逐字节（tidy-R8 未触碰的形态）。"""
    got = _arms_state((_arm_disabled_placeholder(),))["gherkin"]
    assert got == {
        "state": "disabled", "invalid_reason": None,
        "invalid_evidence": None, "partial": False, "excluded_tests": [],
        "bundles": 0, "pairs": 0, "probes_fired": 0, "vacuous": False,
    }, got


def test_spec044_3_error_result_shape():
    """③ `_gherkin_error_result` 形态：invalid 档定值 + 原因透传。"""
    got = _arms_state((_arm_error_result(),))["gherkin"]
    assert got == {
        "state": "invalid",
        "invalid_reason": ("suite_error: compile failed | "
                           "suite_residue: none"),
        "invalid_evidence": None, "partial": False, "excluded_tests": [],
        "bundles": 0, "pairs": 0, "probes_fired": 0, "vacuous": False,
    }, got


def test_spec044_4_gated_invalid_keeps_evidence_and_counters():
    """④ 门控 invalid 带 `invalid_evidence`：证据、partial /
    excluded_tests、bundles / pairs / probes_fired / vacuous 全部取臂上
    的真实值（tidy-R8 @`8a39891` 把它们清零——本条在该 head 上红）。"""
    got = _arms_state((_arm_gated_invalid_with_evidence(),))["gherkin"]
    assert got == {
        "state": "invalid",
        "invalid_reason": ("gate: comparison kept new_failures "
                           "(reconciliation_failed)"),
        "invalid_evidence": {"observed": 3, "new_failures": 2,
                             "keys": ["k1", "k2"]},
        "partial": True,
        "excluded_tests": ["tests/unit/test_x.gd::t_timeout"],
        "bundles": 1, "pairs": 3, "probes_fired": 5, "vacuous": False,
    }, got


def test_spec044_5_timeout_shards_invalid_keeps_exclusion():
    """⑤ 超时分片全排除的 invalid 臂：excluded_tests / partial=True 与
    计数取臂上的真实值（tidy-R8 @`8a39891` 上红）。"""
    got = _arms_state((_arm_timeout_shards_invalid(),))["gherkin"]
    assert got == {
        "state": "invalid",
        "invalid_reason": "explicit_partial_continue: shard timeout",
        "invalid_evidence": {"observed": 1, "new_failures": 1},
        "partial": True,
        "excluded_tests": ["tests/unit/test_a.gd::t1",
                           "tests/unit/test_a.gd::t2",
                           "tests/unit/test_a.gd::t3"],
        "bundles": 3, "pairs": 1, "probes_fired": 12, "vacuous": False,
    }, got


def test_spec044_c3_increment_invalid_form_matches_error_result_shape():
    """C-3：增量侧 invalid 档（装配函数 invalid_reason 单参形态）与 ③
    的 `_gherkin_error_result` 经 `_arms_state` 得到的 9 键逐键相同
    （只有原因文案不同）。"""
    from godot_qa_toolkit.measurement.attribution import (
        _assemble_gherkin_arm_state,
    )

    full = _arms_state((_arm_error_result(),))["gherkin"]
    incr = _assemble_gherkin_arm_state(
        {}, None, invalid_reason="feature arm rebuild failed: SuiteError: x")
    assert set(full) == set(incr) == {
        "state", "invalid_reason", "invalid_evidence", "partial",
        "excluded_tests", "bundles", "pairs", "probes_fired", "vacuous"}
    for k in full:
        if k == "invalid_reason":
            assert incr[k] != full[k]
        else:
            assert incr[k] == full[k], (k, incr[k], full[k])
