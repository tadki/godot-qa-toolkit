"""SEE-1656 §SPEC-057（Leader 复核 QA-R14 查出）：feature 增量腿「对照绿」
的声明草稿接线。

- feature 增量腿对照绿 → 该 feature 的红场景判定行
  `suspected_intolerant`，且产物 `suspected_intolerance_draft` 里有且
  只有这些行（与全量路径同形：script = `gherkin://feature/<key>`、
  name = 编译测试名）——草稿经增量主流程接线（此前 `_verdict_gherkin_
  rerun` 的返回值在调用点被丢弃 → 草稿缺席，`810885f` 上本测红）。
- 混合场景：同一次增量里真红 feature 不进草稿（草稿只含对照绿的
  feature 的红场景）。
- 两腿同轮都有草稿 → 合在同一 `suspected_intolerance_draft` 键下。
- 对照红的 feature 不产生草稿。
测试经增量主流程（`_run_attribution_increment_locked`）断言产物，
不直接调草稿函数；夹具形态取自真实产物（决策 19）。
"""

from __future__ import annotations

import json
from pathlib import Path

MAP_REL = ".qa-cache/attribution-map.json"


def _classes(**over):
    out = {k: [] for k in (
        "test_changed", "test_new", "test_removed", "prod_changed",
        "prod_new", "prod_removed", "content_changed", "content_new",
        "content_removed", "feature_changed", "feature_new",
        "feature_removed", "untracked_removed", "unknown")}
    out.update(over)
    return out


def _proj_with_gherkin_baseline(tmp_path):
    """真实产物形态夹具（`map_contract_fixtures` 派生，决策 19）：feature
    臂 valid、两个 feature 的 gherkin 身份在判定表（基线绿）。"""
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    i1 = "gherkin://feature/demo::t1"
    i2 = "gherkin://feature/demo2::t2"
    doc["arms"]["gherkin"] = {
        "feature_to_lines": {"demo": {"prod.gd": [7]},
                             "demo2": {"prod.gd": [7]}},
        "test_to_lines": {i1: {"prod.gd": [7]}, i2: {"prod.gd": [7]}},
        "pairs": 2}
    doc.setdefault("arms_state", {})["gherkin"] = {
        "state": "valid", "invalid_reason": None, "invalid_evidence": None,
        "partial": False, "excluded_tests": [], "bundles": 1, "pairs": 2,
        "probes_fired": 5, "vacuous": False}
    doc.setdefault("test_verdicts", {})[i1] = {"verdict": "green"}
    doc["test_verdicts"][i2] = {"verdict": "green"}
    (proj / "addons" / "gqt_gherkin" / "features" / "demo2.feature") \
        .write_text(
            "Feature: D2\n  Scenario: s2\n    Then hp is 1\n",
            encoding="utf-8")
    from tests.unit.map_contract_fixtures import _write_map
    _write_map(proj, doc)
    return proj, doc


def _locked_renewal(tmp_path, proj, *, gh_comparison, gut_leg):
    """经增量主流程执行（真实接线）：GUT 臂与 gherkin 腿按真实形态
    替身注入，产物从 out_path 读回。"""
    import godot_qa_toolkit.measurement.increment as inc
    from godot_qa_toolkit.mutation.map_plan import ArmPlan, PlanInputs, \
        RefreshPlan

    doc = json.loads((proj / MAP_REL).read_text(encoding="utf-8"))
    baseline_path = proj / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    gut = doc.setdefault("arms", {}).setdefault("gut_full", {})
    gut.setdefault("test_to_files", {})
    gut.setdefault("test_to_functions", {})
    gut.setdefault("script_to_functions", {})
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    out_path = proj / "renewed.json"

    def _fake_gut_arm(root, target_files, recipe, rerun, timeout_s, causal):
        return 0.0, {k: {} for k in (
            "test_to_files", "test_to_functions", "script_to_files",
            "script_to_functions", "test_to_lines", "script_to_lines")}, \
            [], {}

    def _fake_gherkin_section(baseline_, root, arm_targets, recipe_,
                              classes_, invalidation, removed, plan_,
                              timeout_s, causal_):
        fresh = {
            "feature_to_lines": {"demo": {"prod.gd": [7]},
                                 "demo2": {"prod.gd": [7]}},
            "test_to_lines": {"gherkin://feature/demo::t1": {"prod.gd": [7]},
                              "gherkin://feature/demo2::t2": {"prod.gd": [7]}},
            "pairs": 2,
            "executions": [{"rc": 1, "out": "",
                            "failing_tests": ["t1", "t2"],
                            "executed_scripts": ["res://g.gd"],
                            "error": None}]}
        inv = dict(invalidation)
        inv["gherkin_rerun"] = ["demo", "demo2"]
        inv["gherkin_dropped"] = []
        return (inv, {"demo", "demo2"}, set(), fresh, [{"rc": 1}], 0.0,
                fresh, None, gh_comparison)

    monkey_targets = inc
    orig_arm = monkey_targets._run_increment_arm
    orig_sec = monkey_targets._gherkin_renewal_section
    monkey_targets._run_increment_arm = _fake_gut_arm
    monkey_targets._gherkin_renewal_section = _fake_gherkin_section
    if gut_leg is not None:
        import godot_qa_toolkit.measurement.increment_runner as irr
        orig_cmp = irr.run_uninstrumented_gut_scripts
        irr.run_uninstrumented_gut_scripts = gut_leg
    try:
        plan = RefreshPlan(
            gut=ArmPlan("increment", rerun=("test_a.gd",)),
            feature=ArmPlan("rerun", rerun=("demo", "demo2")),
            inputs=PlanInputs(gut_rerun=("test_a.gd",),
                              classes=_classes(
                                  feature_changed=["demo", "demo2"]),
                              since_full=0,
                              feature_rerun=("demo", "demo2")))
        inc._run_attribution_increment_locked(
            str(proj), [str(proj / "prod.gd")],
            {"recipe_hash": doc["report_recipe_hash"]}, baseline_path,
            [], out_path, timeout_s=60, plan=plan)
    finally:
        monkey_targets._run_increment_arm = orig_arm
        monkey_targets._gherkin_renewal_section = orig_sec
        if gut_leg is not None:
            import godot_qa_toolkit.measurement.increment_runner as irr
            irr.run_uninstrumented_gut_scripts = orig_cmp
    assert out_path.is_file(), "renewal must land the artifact"
    return json.loads(out_path.read_text(encoding="utf-8"))


def test_spec057_comparison_green_feature_draft_wired(tmp_path, monkeypatch):
    """对照绿 feature 的红场景 → 判定行 `suspected_intolerant` 且
    `suspected_intolerance_draft` 有且只有该行（`810885f` 上草稿缺席，
    本测红）。"""
    proj, _doc = _proj_with_gherkin_baseline(tmp_path)
    gh_cmp = {"green": ["demo"], "red": [], "no_evidence": [],
              "executions": [{"key": "demo", "rc": 1, "pairs": 1,
                              "error": None}]}
    artifact = _locked_renewal(tmp_path, proj, gh_comparison=gh_cmp,
                               gut_leg=None)
    i1 = "gherkin://feature/demo::t1"
    row = (artifact.get("test_verdicts") or {}).get(i1) or {}
    assert row.get("verdict") == "red" and \
        row.get("classification") == "suspected_intolerant", row
    draft = artifact.get("suspected_intolerance_draft")
    assert draft and len(draft) == 1, draft
    assert draft[0]["script"] == "gherkin://feature/demo", draft
    assert draft[0]["name"] == "t1", draft


def test_spec057_true_red_feature_not_in_draft(tmp_path, monkeypatch):
    """混合场景：真红 feature（不在对照绿集）→ 判定行 red/new 且不进
    草稿；草稿只含对照绿 feature 的红场景。"""
    proj, _doc = _proj_with_gherkin_baseline(tmp_path)
    gh_cmp = {"green": ["demo"], "red": ["demo2"], "no_evidence": [],
              "executions": [{"key": "demo", "rc": 1, "pairs": 1,
                              "error": None},
                             {"key": "demo2", "rc": 1, "pairs": 1,
                              "error": None}]}
    artifact = _locked_renewal(tmp_path, proj, gh_comparison=gh_cmp,
                               gut_leg=None)
    draft = artifact.get("suspected_intolerance_draft") or []
    assert [d.get("script") for d in draft] == ["gherkin://feature/demo"], \
        draft
    i2 = "gherkin://feature/demo2::t2"
    row2 = (artifact.get("test_verdicts") or {}).get(i2) or {}
    assert row2.get("verdict") == "red" and \
        row2.get("classification") == "new", row2


def test_spec057_both_legs_drafts_merged_under_one_key(
        tmp_path, monkeypatch):
    """两腿同轮都有草稿 → 合在同一 `suspected_intolerance_draft` 键下
    （GUT 腿草稿 + feature 腿草稿）。"""

    def _gut_cmp(root, gut_dirs, names, timeout_s):
        return {n: {"rc": 0, "failing": [],
                    "executed": ["res://tests/unit/test_a.gd"],
                    "error": None} for n in names}

    proj, _doc = _proj_with_gherkin_baseline(tmp_path)
    doc = json.loads((proj / MAP_REL).read_text(encoding="utf-8"))
    gut_ident = "res://tests/unit/test_a.gd::test_a"
    doc.setdefault("test_verdicts", {})[gut_ident] = {"verdict": "green"}
    gut = doc["arms"].setdefault("gut_full", {})
    gut.setdefault("test_to_files", {})[gut_ident] = ["prod.gd"]
    from tests.unit.map_contract_fixtures import _write_map
    _write_map(proj, doc)
    # 让 GUT 腿出现新红：真红经腿账（failing）注入——直接改基线使重算
    # 后为红的路径更重；这里走 _run_increment_arm 假腿带执行账
    gh_cmp = {"green": ["demo"], "red": [], "no_evidence": [],
              "executions": [{"key": "demo", "rc": 1, "pairs": 1,
                              "error": None}]}
    artifact = _locked_renewal_with_gut_new_red(tmp_path, gh_cmp)
    draft = artifact.get("suspected_intolerance_draft") or []
    scripts = [d.get("script") for d in draft]
    assert "gherkin://feature/demo" in scripts, draft
    assert any(str(d.get("script")).endswith("test_a.gd") for d in draft), \
        draft


def _locked_renewal_with_gut_new_red(tmp_path, gh_cmp):
    """GUT 腿新红形态：腿账带 failing（test_a 基线绿 → 本轮红），
    对照替身返回 executed 证据 → GUT 草稿与 feature 草稿同键合流。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    from godot_qa_toolkit.mutation.map_plan import ArmPlan, PlanInputs, \
        RefreshPlan
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path / "g")
    doc = _fresh_doc(proj)
    doc = json.loads(json.dumps(doc))
    gut = doc.setdefault("arms", {}).setdefault("gut_full", {})
    gut.setdefault("test_to_files", {})
    gut.setdefault("test_to_functions", {})
    gut.setdefault("script_to_functions", {})
    gut_ident = "res://tests/unit/test_a.gd::test_a"
    doc.setdefault("test_verdicts", {})[gut_ident] = {"verdict": "green"}
    baseline_path = proj / "baseline.json"
    baseline_path.write_text(json.dumps(doc), encoding="utf-8")
    out_path = proj / "renewed.json"

    def _fake_gut_arm(root, target_files, recipe, rerun, timeout_s, causal):
        return 0.0, {k: {} for k in (
            "test_to_files", "test_to_functions", "script_to_files",
            "script_to_functions", "test_to_lines", "script_to_lines")}, \
            [{"script": "test_a.gd", "rc": 1, "out": "", "error": None,
              "evidence": {"executed": ["res://tests/unit/test_a.gd"],
                           "pairs": [["res://tests/unit/test_a.gd",
                                      "test_a"]],
                           "failing": ["test_a"]}}], {}

    def _fake_gherkin_section(*_a, **_k):
        inv = _a[5]
        fresh = {
            "feature_to_lines": {"demo": {"prod.gd": [7]}},
            "test_to_lines": {"gherkin://feature/demo::t1": {"prod.gd": [7]}},
            "pairs": 1,
            "executions": [{"rc": 1, "out": "",
                            "failing_tests": ["t1"],
                            "executed_scripts": ["res://g.gd"],
                            "error": None}]}
        inv = dict(inv)
        inv["gherkin_rerun"] = ["demo"]
        inv["gherkin_dropped"] = []
        return (inv, {"demo"}, set(), fresh, [{"rc": 1}], 0.0, fresh, None,
                gh_cmp)

    def _fake_cmp(root, gut_dirs, names, timeout_s):
        return {n: {"rc": 0, "failing": [],
                    "executed": ["res://tests/unit/test_a.gd"],
                    "error": None} for n in names}

    orig_arm, orig_sec, orig_cmp = inc._run_increment_arm, \
        inc._gherkin_renewal_section, irr.run_uninstrumented_gut_scripts
    inc._run_increment_arm = _fake_gut_arm
    inc._gherkin_renewal_section = _fake_gherkin_section
    irr.run_uninstrumented_gut_scripts = _fake_cmp
    try:
        plan = RefreshPlan(
            gut=ArmPlan("increment", rerun=("test_a.gd",)),
            feature=ArmPlan("rerun", rerun=("demo",)),
            inputs=PlanInputs(gut_rerun=("test_a.gd",),
                              classes=_classes(feature_changed=["demo"]),
                              since_full=0, feature_rerun=("demo",)))
        inc._run_attribution_increment_locked(
            str(proj), [str(proj / "prod.gd")],
            {"recipe_hash": doc["report_recipe_hash"]}, baseline_path,
            [], out_path, timeout_s=60, plan=plan)
    finally:
        inc._run_increment_arm = orig_arm
        inc._gherkin_renewal_section = orig_sec
        irr.run_uninstrumented_gut_scripts = orig_cmp
    assert out_path.is_file()
    return json.loads(out_path.read_text(encoding="utf-8"))


def test_spec057_comparison_red_feature_no_draft(tmp_path, monkeypatch):
    """对照红的 feature → 保持红分类、不产生草稿（`810885f` 上本就不出
    草稿——守卫）。"""
    proj, _doc = _proj_with_gherkin_baseline(tmp_path)
    gh_cmp = {"green": [], "red": ["demo"], "no_evidence": [],
              "executions": [{"key": "demo", "rc": 1, "pairs": 1,
                              "error": None}]}
    artifact = _locked_renewal(tmp_path, proj, gh_comparison=gh_cmp,
                               gut_leg=None)
    # 空草稿 = 键缺席（产物契约：空 = 键缺席，与全量路径同构）——
    # 变异硬化 round2 精确化：`not artifact.get(...)` 对空列表恒真。
    assert "suspected_intolerance_draft" not in artifact, \
        sorted(artifact)
    i1 = "gherkin://feature/demo::t1"
    row = (artifact.get("test_verdicts") or {}).get(i1) or {}
    assert row.get("verdict") == "red", row
    assert row.get("classification") != "suspected_intolerant", row
