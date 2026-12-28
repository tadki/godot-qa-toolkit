"""SEE-1651 C3-R26：QA-R3 退回项 D1/D2 的回归钉。

- D1（HIGH）：`_content_changed_rerun` 只查 `file_to_scripts`（script
  车道）——真实建图里 script 车道通常为空（script 级行事实只在测试
  窗口外命中；KOL 真图 `script_to_lines` 0 条、`test_to_lines` 208
  条），内容修改后触达测试照样不重跑、续新报假新鲜。触达反查改按
  **行事实双车道**（与 `prod_removed` 的 `_line_fact_touchers` 同源，
  test 车道 + script 车道，basename 归一）。
- D2（HIGH）：执行账第五形态——有账、`rc=0`、零执行证据（无脚本头、
  无失败对、无失败名；典型形态：GUT `Failed to load script … Parse
  error` 零测试执行）= 不可归因，此前按 rc==0 放绿（45 条既有绿继承、
  假 kill 方向）。补保守整脚本红 + 具名披露；gherkin 腿同口径（rc=0
  且零 scenario 执行证据不得放绿）。

单元红测试在 `2858dbb` 的产品代码上为红；真机段（真实 Godot）覆盖
主流形态（test 体内消费、真实 GUT 解析失败），无真机时
require_real_godot 具名失败（不 skip）。
"""


from __future__ import annotations

import json

import pytest

from tests.support import map_builders as _v1

VALID_TRES = '[gd_resource type="Resource" format=3]\n\n[resource]\n'


def _face(rels: list) -> dict:
    import hashlib

    return {rel: hashlib.sha256(rel.encode()).hexdigest() for rel in rels}


# ───────────────── D1：content_changed 触达反查按行事实双车道 ─────────────────
def test_d1_content_change_rerun_uses_line_facts_both_lanes(tmp_path):
    """单元：script 车道为空（真实建图形态：KOL 真图 0:208）、test 车道
    有触达（test 体内消费的主流形态）→ 内容修改后 rerun 必含触达测试、
    `rerun_sources` 带 `content_prod:<gd>`（2858dbb 上只查
    file_to_scripts → rerun 空，本测为红）。"""
    import hashlib

    from godot_qa_toolkit.map_decision import _increment_decision

    root = tmp_path / "proj"
    (root / "tests" / "x").mkdir(parents=True)
    (root / "data.tres").write_text(VALID_TRES, encoding="utf-8")
    (root / "prod_user.gd").write_text(
        'extends RefCounted\nconst D = preload("res://data.tres")\n'
        "func value() -> int:\n\treturn 1\n", encoding="utf-8")
    baseline = {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": "h-ok",
        "production_content_sha256": {
            "data.tres": hashlib.sha256(b"k=0\n").hexdigest()},
        "tests_face": {"tests/x/test_user.gd": "sha"},
        "arms": {"gut_full": {
            "test_to_files": {
                "res://tests/x/test_user.gd::t": ["prod_user.gd"]},
            "script_to_files": {},
            "test_to_lines": {
                "res://tests/x/test_user.gd::t": {"prod_user.gd": [2]}},
            # 真实建图形态：script 车道为空（触达都在测试窗口内）
            "script_to_lines": {},
            "file_to_scripts": {},
        }},
    }
    classes, invalidation, rerun, reason = _increment_decision(
        root, {"recipe_hash": "h-ok"}, baseline, ["data.tres"], 0, 5, 0.05)
    assert classes.get("content_changed") == ["data.tres"], classes
    assert "test_user.gd" in rerun, (rerun, invalidation["sources"])
    assert any("content_prod:prod_user.gd" in s
               for s in (invalidation["sources"].get("test_user.gd") or [])), \
        invalidation["sources"]





# ───────────────── D2：执行账第五形态（rc=0 + 零执行证据） ─────────────────
def test_d2_rc0_zero_execution_evidence_voids_renewal():
    """单元（§SPEC-047 改判，Owner 裁定「没跑成与测试红是两种语义」）：
    GUT `Failed to load script … Parse error` 零测试执行 → 该账是
    「没跑成」（形态 iii）——这一轮续新作废，判定表不出任何 red 行
    （取代原「保守整脚本红」；2858dbb 上按 rc==0 放绿、2dcb752 上保守
    记红的两种旧语义一并退役）。"""
    from godot_qa_toolkit.measurement.increment import (
        _merged_test_verdicts,
        _partition_rerun_executions,
    )
    from godot_qa_toolkit.measurement.increment_runner import \
        _execution_record

    a = "res://tests/x/test_a.gd::test_one"
    b = "res://tests/x/test_a.gd::test_two"
    out = ("Godot Engine v4.6.2.stable.official.\n"
           "Failed to load script res://tests/x/test_a.gd with error "
           "\"Parse Error: Unexpected end of expression\".\n")
    rec = _execution_record("test_a.gd", 0, out)
    assert rec["evidence"]["executed"] == [], rec["evidence"]
    assert rec["evidence"]["failing"] == [], rec["evidence"]
    ran, timed_out, not_run = _partition_rerun_executions([rec])
    assert ran == [] and timed_out == [], (ran, timed_out)
    assert len(not_run) == 1 and not_run[0]["shape"] == \
        "zero_execution_evidence", not_run
    # 分离后不再进判定合并——「没跑成」不出判定行（基线判定原样保留）
    baseline = {"test_verdicts": {
        a: {"verdict": "green"},
        b: {"verdict": "green"},
    }}
    merged = _merged_test_verdicts(
        baseline, ran, {"test_a.gd"}, set(), set(),
        None, set(), set(),
        tests_face=_face(["tests/x/test_a.gd"]),
        arm_identities=[a, b], collisions=[])
    assert merged.get(a, {}).get("verdict") == "green", merged
    assert merged.get(b, {}).get("verdict") == "green", merged


def test_d2_gherkin_rc0_zero_evidence_never_green():
    """单元（两腿口径对齐）：gherkin 重跑腿 rc=0 且零 scenario 执行证据
    （executed_scripts 空集——GUT 空收集/解析失败形态）→ 不得按 rc==0
    放绿（2858dbb 上 _gherkin_rerun_all_passed 只看 rc → green，本测为
    红）。"""
    from godot_qa_toolkit.measurement.increment import _merged_test_verdicts

    ident = "gherkin://feature/demo::s::1"
    baseline = {"test_verdicts": {ident: {"verdict": "green"}}}
    fresh_gherkin = {"executions": [{
        "rc": 0, "failing_scenarios": [], "executed_scripts": [],
        "out": "Godot Engine v4.6.2.stable.official.\n"}]}
    merged = _merged_test_verdicts(
        baseline, [], set(), set(), set(),
        fresh_gherkin, {"demo"}, set(),
        tests_face=None, arm_identities=[], collisions=[])
    assert merged.get(ident, {}).get("verdict") == "red", merged


def test_d2_gut_rc0_with_headers_still_green_not_regressed():
    """守卫（不误伤真实通过）：rc=0 且脚本头在场（GUT 真实打印 res://
    头）→ 仍按逐测试判定放绿——第五形态只覆盖零执行证据。"""
    from godot_qa_toolkit.measurement.increment import _merged_test_verdicts
    from godot_qa_toolkit.measurement.increment_runner import \
        _execution_record

    a = "res://tests/x/test_ok.gd::test_pass"
    out = ("res://tests/x/test_ok.gd\n"
           "* test_pass\n"
           "Run Summary\n")
    rec = _execution_record("test_ok.gd", 0, out)
    baseline = {"test_verdicts": {a: {"verdict": "green"}}}
    merged = _merged_test_verdicts(
        baseline, [rec], {"test_ok.gd"}, set(), set(),
        None, set(), set(),
        tests_face=_face(["tests/x/test_ok.gd"]),
        arm_identities=[a], collisions=[])
    assert merged.get(a, {}).get("verdict") == "green", merged



