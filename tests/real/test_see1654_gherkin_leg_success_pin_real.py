"""真机车道：由 tests/unit/test_see1654_gherkin_leg_success_pin.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import json

import pytest

from godot_qa_toolkit.gherkin.compile import _ident


PASSING_HARNESS_GD = (
    "extends RefCounted\n"
    "\n\n"
    "func smoke_check() -> bool:\n"
    "\treturn true\n"
    "\n\n"
    "func reset() -> void:\n"
    "\tpass\n"
    "\n\n"
    "func init_case(_case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func run_step(_step: Dictionary, _case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func check_expectations(_case: Dictionary) -> String:\n"
    "\treturn \"\"\n"
    "\n\n"
    "func query_state(_slot: String) -> String:\n"
    "\treturn \"\"\n"
)
PASSING_FEATURE = (
    "Feature: F\n"
    "  Scenario Outline: s\n"
    "    Then hp is <left>\n"
    "    # types: <hp>:int, <left>:numeric\n"
    "    Examples:\n"
    "      | hp | left |\n"
    "      | 7  | 7    |\n"
)
@pytest.mark.real_godot
def test_matrix_gherkin_leg_success_green_and_heals(tmp_path, monkeypatch):
    """真机成功腿：通过型 feature → 注释触发增量 → 腿真实执行 rc=0、
    `executed_scripts` 在场（R12 冒烟覆盖不到的成功分支）、身份判定
    green 不落保守红；恢复原文再增量 → 判定表逐位回基线。"""
    from tests.support import map_builders as _v1

    root = _v1._build_same_name_project(tmp_path / "r1654-leg-ok")
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        PASSING_HARNESS_GD, encoding="utf-8")
    feat = root / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.write_text(PASSING_FEATURE, encoding="utf-8")
    _v1._build_map(root, monkeypatch)
    map_file = root / ".qa-cache" / "attribution-map.json"
    # 决策 19：身份第二段 = 真实编译器命名（scenario "s" 位次 0 →
    # test_s_000 + 案例 00）——与腿的编译产物逐字符同形。
    ident = f"gherkin://feature/demo::{_ident('s', 0)}_00"
    # 补种 gherkin 臂：重跑比例帽 0.05，1/25 = 0.04 走真腿（同 c3r25 矩阵）
    # D-001/D-002（SEE-1817）：24 个 filler 键只以「盘上真实 feature 文件
    # + 基线 feature_sha256 补键」存在，不写账本身份表——gherkin 臂保持
    # 单身份：重跑腿零探针事实时合并塌缩为 None 走基线臂继承，demo 身份
    # 在账本契约下保留；25 个已知 feature 键由 feature_sha256 通道提供
    # （map_decision.baseline_gherkin_feature_keys 并集该键集），帽判定
    # 1/25 不超限；指纹随产品自身配方产出回写。盘上有、基线无会被判
    # feature_new 污染重跑面，故指纹同步补键。
    from godot_qa_toolkit.attrmap.ledger_ingest import records_from_arm
    from godot_qa_toolkit.attrmap.ledger_store import (
        ARM_GHERKIN, put_records,
    )
    from godot_qa_toolkit.map_facts import features_disk_sha256

    filler_feats = root / "addons" / "gqt_gherkin" / "features"
    for i in range(24):
        (filler_feats / f"demo_filler_{i:02d}.feature").write_text(
            PASSING_FEATURE, encoding="utf-8")
    # SEE-1817 D-001：账本在场后旧图 JSON 只是投影——经公开入口种真实
    # 账本记录（决策 19 真实编译器身份 + 行事实）与 meta 指纹键。
    put_records(
        str(root),
        records_from_arm(
            str(root), ARM_GHERKIN,
            {"test_to_lines": {ident: {"calc_sign.gd": [3]}},
             "script_to_lines": {}},
            verdicts={ident: {"verdict": "green"}}),
        meta_updates={"feature_sha256": {
            k: sha for k, (_rel, sha) in
            features_disk_sha256(root).items()}})

    from godot_qa_toolkit.attrmap.map_contract import refresh

    feat.write_text(feat.read_text(encoding="utf-8")
                    + "# harden-R1 success probe\n", encoding="utf-8")
    out = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    doc = json.loads(map_file.read_text(encoding="utf-8"))
    inc = doc.get("increment") or {}
    assert inc.get("mode") == "incremental", inc
    assert inc.get("gherkin_rerun_features") == ["demo"], inc
    gh_execs = inc.get("gherkin_leg_executions") or []
    assert gh_execs, inc
    ex = gh_execs[0]
    # 成功腿的账形态（2858dbb 上无 executed_scripts 键 = 本测为红）：
    assert ex.get("rc") == 0, ex
    assert ex.get("error") is None, ex
    assert ex.get("executed_scripts"), ex
    assert ex.get("failing_tests") == [], ex
    table = doc.get("test_verdicts") or {}
    assert table.get(ident, {}).get("verdict") == "green", \
        table.get(ident)
    baseline_table = json.loads(json.dumps(table))

    # heal：恢复原文再增量 → 判定表逐位回基线（成功路径与全量一致）
    feat.write_text(PASSING_FEATURE, encoding="utf-8")
    out2 = refresh(str(root), ["calc_sign.gd"], timeout_s=500)
    assert out2.get("fresh") is True, out2
    doc2 = json.loads(map_file.read_text(encoding="utf-8"))
    inc2 = doc2.get("increment") or {}
    assert inc2.get("mode") == "incremental", inc2
    assert (doc2.get("test_verdicts") or {}) == baseline_table, \
        "heal roundtrip drifted from baseline verdict table"
