"""SEE-1654 C3-R32（决策表定稿 §3.1 步③）：B 表产物格与不可达格断言。

- R8c：不可继承·disabled × 普通增量 L0 → `arms.gherkin` 出场但为 `{}`、
  disabled 9 键保持（X24）
- R9（O-3(a)）：不可继承 × 仅删除 → 只清（零进程）：绑定删键、dropped
  披露、状态保持原状、`would_refresh=increment`（I9 后不再判不可定位）
- R4：臂级全量 L1 → 整臂替换 + 证据键本轮现算（bundles = 本轮插桩目标
  文件数；probes_fired = 腿内同一读回函数求和；§2.4 整臂档）
- I2：`state == invalid` ⇒ `arms.gherkin` 不出场、判定表无 gherkin:// 行
  （单向；disabled 占位臂 = 边出场但空 dict 不违规）
- 不可达格断言（T4）：
  - 不可继承 × 普通增量 × L1（部分合并）——计划结构上不可达（F2 病格：
    「valid 标签的部分臂」，X17）
  - 臂级全量 × L0——盘上零 feature 被 recipe 层具名拒绝（A-21），管线
    不可能以「重跑面为空」进入臂级腿
- O-10：`status.last_cost` = GUT 臂 + gherkin 腿两个既有键相加
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def _make_project(tmp_path: Path) -> Path:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _make_project

    return _make_project(tmp_path)


def _fresh_doc(proj: Path) -> dict:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _fresh_doc

    return _fresh_doc(proj)


def _write_map(proj: Path, doc: dict) -> Path:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _write_map

    return _write_map(proj, doc)


def _strip_gherkin_arm(doc: dict) -> dict:
    return {**doc, "arms": {k: v for k, v in (doc.get("arms") or {}).items()
                            if k != "gherkin"},
            "arms_state": {k: v for k, v in
                           (doc.get("arms_state") or {}).items()
                           if k != "gherkin"}}


def _gh_ident(feature: str = "demo") -> str:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from gherkin_verdict_fixtures import _test_name

    return (f"gherkin://feature/{feature}::"
            f"{_test_name('50×50 最坏混合布局单秒稳态求解 p95 预算')}")


_NINE_KEYS = {"state", "invalid_reason", "invalid_evidence", "partial",
              "excluded_tests", "bundles", "pairs", "probes_fired",
              "vacuous"}


# ---------------------------------------------------------------------------
# R8c：disabled 占位 × 普通增量 L0 → E+ 但为 {}、状态保持
# ---------------------------------------------------------------------------

def test_r8c_disabled_placeholder_kept_as_empty_dict(tmp_path, monkeypatch):
    """disabled 占位（`arms.gherkin={}`）× 纯 GUT 侧漂移 → 产物
    `arms.gherkin` 出场但为空 dict、`arms_state.gherkin` disabled 状态
    原样继承（不洗白、不凭空造 valid 臂）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    import godot_qa_toolkit.mutation.map_contract as mc
    from godot_qa_toolkit.mutation.verdict_source import _prepare_drift_state

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    doc["arms"]["gherkin"] = {}
    disabled = {"state": "disabled", "invalid_reason": None,
                "invalid_evidence": None, "partial": False,
                "excluded_tests": [], "bundles": 0, "pairs": 0,
                "probes_fired": 0, "vacuous": False}
    doc["arms_state"]["gherkin"] = dict(disabled)
    map_file = _write_map(proj, doc)
    monkeypatch.setattr(inc, "_run_increment_arm",
                        lambda *a, **k: (0.0, {}, [], {}))
    monkeypatch.setattr(irr, "run_gherkin_increment_leg",
                        lambda *a, **k: (None, []))
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n# changed\n", encoding="utf-8")
    changed, drift, _ok = _prepare_drift_state(doc, str(proj), ["prod.gd"])
    mc._renewal_ladder(doc, str(proj), str(map_file), ["prod.gd"], changed,
                       drift, timeout_s=60)
    after = json.loads(map_file.read_text(encoding="utf-8"))
    assert after["arms"].get("gherkin") == {}, sorted(after["arms"])
    state = (after.get("arms_state") or {}).get("gherkin") or {}
    assert state.get("state") == "disabled", state
    assert set(state) == _NINE_KEYS, sorted(state)


# ---------------------------------------------------------------------------
# R9（O-3(a)）：不可继承 × 仅删除 → 只清、零进程、increment
# ---------------------------------------------------------------------------

def test_r9_deletion_only_on_invalid_baseline_cleans_without_rerun(
        tmp_path, monkeypatch):
    """invalid 基线 × 删除 feature → 只清：绑定删键、dropped 披露、
    invalid 状态保持（不洗白）、腿零调用（95f5924：判不可定位变更走
    两臂全量，X53.b）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    import godot_qa_toolkit.mutation.map_contract as mc
    from godot_qa_toolkit.mutation.verdict_source import _prepare_drift_state

    proj = _make_project(tmp_path)
    doc = _strip_gherkin_arm(_fresh_doc(proj))
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    doc["arms_state"]["gherkin"] = {"state": "invalid",
                                    "invalid_reason": "old failure"}
    # 第二个盘上 feature 且在基线指纹内（删到最后一个会被 A-21 recipe
    # 拒绝；不在指纹内则成 feature_new 重跑面——两者都不是本格形态）
    import hashlib as _hl

    keep = (proj / "addons" / "gqt_gherkin" / "features" / "keep.feature")
    keep.write_text("Feature: K\n  Scenario: s\n    Then hp is 1\n",
                    encoding="utf-8")
    doc["feature_sha256"]["keep"] = _hl.sha256(
        keep.read_bytes()).hexdigest()
    map_file = _write_map(proj, doc)
    leg_calls: list = []

    def fake_leg(*a, **k):
        leg_calls.append(1)
        return (None, [])

    monkeypatch.setattr(inc, "_run_increment_arm",
                        lambda *a, **k: (0.0, {}, [], {}))
    monkeypatch.setattr(irr, "run_gherkin_increment_leg", fake_leg)
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.unlink()
    changed, drift, _ok = _prepare_drift_state(doc, str(proj), ["prod.gd"])
    mc._renewal_ladder(doc, str(proj), str(map_file), ["prod.gd"], changed,
                       drift, timeout_s=60)
    after = json.loads(map_file.read_text(encoding="utf-8"))
    assert leg_calls == [], "只清形态零进程（腿不得被调用）"
    binding = after.get("feature_sha256") or {}
    assert "demo" not in binding, binding
    dropped = ((after.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    assert dropped == ["demo"], dropped
    state = (after.get("arms_state") or {}).get("gherkin") or {}
    assert state.get("state") == "invalid", state
    gh_rows = [k for k in (after.get("test_verdicts") or {})
               if k.startswith("gherkin://")]
    assert gh_rows == [], gh_rows


# ---------------------------------------------------------------------------
# R4：臂级全量 L1 → 整臂替换 + 证据键现算
# ---------------------------------------------------------------------------

def test_r4_arm_full_whole_arm_replacement_with_leg_evidence(
        tmp_path, monkeypatch):
    """臂级全量（缺键路径）× 腿成功 → 产物 feature 键集 = 盘上键集；
    `arms_state.gherkin` 9 键 valid、`bundles` = 本轮插桩目标文件数
    （§2.4 整臂档——leg_evidence 由腿内同一读回函数现算）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    import godot_qa_toolkit.mutation.map_contract as mc
    from godot_qa_toolkit.mutation.verdict_source import _prepare_drift_state

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    ident = _gh_ident("ghost")
    doc["arms"]["gherkin"] = {"feature_to_lines": {"ghost": {"prod.gd": [7]}},
                              "test_to_lines": {ident: {"prod.gd": [7]}},
                              "pairs": 1}
    doc["arms_state"]["gherkin"] = {"state": "valid", "pairs": 1}
    doc["test_verdicts"][ident] = {"verdict": "red"}
    doc.pop("feature_sha256", None)
    map_file = _write_map(proj, doc)
    live_ident = _gh_ident("demo")

    def fake_leg(*_a, **_k):
        return ({"feature_to_lines": {"demo": {"prod.gd": [7]}},
                 "test_to_lines": {live_ident: {"prod.gd": [7]}},
                 "pairs": 1,
                 "leg_evidence": {"bundles": 1, "probes_fired": 3,
                                  "vacuous": False}}, [])

    monkeypatch.setattr(inc, "_run_increment_arm",
                        lambda *a, **k: (0.0, {}, [], {}))
    monkeypatch.setattr(irr, "run_gherkin_increment_leg", fake_leg)
    changed, drift, _ok = _prepare_drift_state(doc, str(proj), ["prod.gd"])
    mc._renewal_ladder(doc, str(proj), str(map_file), ["prod.gd"], changed,
                       drift, timeout_s=60)
    after = json.loads(map_file.read_text(encoding="utf-8"))
    garm = (after.get("arms") or {}).get("gherkin") or {}
    assert sorted(garm.get("feature_to_lines") or {}) == ["demo"], garm
    assert "leg_evidence" not in garm, sorted(garm)
    state = (after.get("arms_state") or {}).get("gherkin") or {}
    assert state.get("state") == "valid" and set(state) == _NINE_KEYS, state
    assert state.get("bundles") == 1 and state.get("probes_fired") == 3, state
    assert state.get("vacuous") is False, state
    dropped = ((after.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    assert dropped == ["ghost"], dropped


# ---------------------------------------------------------------------------
# I2：invalid ⇒ 无臂边、无 gherkin 判定行（单向）
# ---------------------------------------------------------------------------

def test_i2_invalid_arm_one_way_invariant(tmp_path, monkeypatch):
    """`state == invalid` ⇒ `arms.gherkin` 不出场、判定表无 gherkin:// 行
    （决策 25 腿失败路径复验：产物形态由装配点保证）。"""
    from godot_qa_toolkit.measurement.increment import (
        _build_increment_artifact,
    )

    baseline = {"arms": {"gut_full": {}, "gherkin": {
        "feature_to_lines": {"demo": {"prod.gd": [7]}},
        "test_to_lines": {_gh_ident(): {"prod.gd": [7]}}, "pairs": 1}},
        "arms_state": {"gut_full": {"state": "valid"},
                       "gherkin": {"state": "valid", "pairs": 1}},
        "test_verdicts": {_gh_ident(): {"verdict": "green"}},
        "report_recipe_hash": "h0", "recipe_hash_pristine": "p0",
        "recipe_buildable": True, "target_files": ["prod.gd"]}
    classes = {k: [] for k in ("prod_changed", "prod_new", "prod_removed",
                               "test_changed", "test_new", "test_removed",
                               "feature_changed", "feature_new",
                               "feature_removed", "unknown")}
    classes["feature_changed"] = ["demo"]
    artifact = _build_increment_artifact(
        baseline, {}, {"recipe_hash": "h0", "gherkin_face":
                       {"feature_sha256": {"demo": "cur"}}},
        Path("."), classes, [], {"rerun": set(), "dropped": set(),
                                 "gherkin_rerun": ["demo"],
                                 "gherkin_dropped": [], "sources": {}},
        0, 1.0, [], merged_gherkin=None, gh_exec_s=0.0, gh_executions=[],
        merged_verdicts={}, gherkin_arm_invalid_reason="leg failed")
    assert "gherkin" not in (artifact.get("arms") or {})
    gh_rows = [k for k in (artifact.get("test_verdicts") or {})
               if k.startswith("gherkin://")]
    assert gh_rows == [], gh_rows
    state = (artifact.get("arms_state") or {}).get("gherkin") or {}
    assert state.get("state") == "invalid" and set(state) == _NINE_KEYS


# ---------------------------------------------------------------------------
# 不可达格断言（T4）
# ---------------------------------------------------------------------------

def test_unreachable_non_inheritable_partial_merge_never_planned():
    """不可达格 1（F2 病格）：不可继承基线 × 普通增量 × L1（部分合并）
    ——计划结构上不可达：`decide` 对「不可继承 + 重跑面非空」一律臂级
    全量，永不给出 (不可继承, rerun) 组合（X17：「valid 标签的部分臂」）。"""
    from godot_qa_toolkit.mutation.map_plan import (
        Factor, FactorReport, PlanInputs, decide,
    )

    for extra in ([], [Factor("feature", "feature", "feature_sha256: "
                              "changed=['demo']")]):
        plan = decide(FactorReport(True, tuple(extra)),
                      PlanInputs(feature_rerun=("demo",),
                                 feature_inheritable=False))
        assert plan.feature.action == "full", (extra, plan.feature)


def test_unreachable_arm_full_with_empty_surface_hits_recipe_gate(
        tmp_path):
    """不可达格 2：臂级全量 × L0——盘上零 feature（目录留空）被 A-21
    recipe 层具名拒绝（`build_recipe` 单源），管线不可能以「重跑面为空」
    进入臂级腿：计划携带该因素时路由 universe 面（执行器在 recipe 处
    具名失败），臂级腿零可达。（refresh 级旧图字节保全由真机证据 S 系列
    覆盖——真空 stub 二进制会绕过 recipe 拒绝门，此处不断言该层。）"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    doc["arms"]["gherkin"] = {"feature_to_lines": {"demo": {"prod.gd": [7]}},
                              "test_to_lines": {_gh_ident(): {"prod.gd": [7]}},
                              "pairs": 1}
    doc["arms_state"]["gherkin"] = {"state": "valid", "pairs": 1}
    _write_map(proj, doc)
    (proj / "addons" / "gqt_gherkin" / "features" / "demo.feature").unlink()
    from godot_qa_toolkit.measurement.recipe import build_recipe

    _recipe, error = build_recipe(proj)
    assert error is not None and "no .feature files" in error, error
    from godot_qa_toolkit.mutation.map_contract import _build_plan

    plan = _build_plan(str(proj), doc, ["prod.gd"])
    assert plan.face == "universe", plan
    assert plan.gut.action == "full" and plan.feature.action == "full"
    assert "recipe" in (plan.reason or ""), plan.reason


# ---------------------------------------------------------------------------
# O-10：last_cost = GUT 臂 + gherkin 腿
# ---------------------------------------------------------------------------

def test_o10_last_cost_sums_gherkin_leg():
    """`status.last_cost` = `arm_exec_s + gherkin_leg_exec_s`（两个既有键
    相加，不新增键；缺腿记录 = GUT 臂值；全缺 = "unknown"）。"""
    from godot_qa_toolkit.mutation.map_contract import _last_measured_cost

    assert _last_measured_cost({"increment": {"arm_exec_s": 1.5,
                                              "gherkin_leg_exec_s": 0.75}}) \
        == 2.25
    assert _last_measured_cost({"increment": {"arm_exec_s": 1.5}}) == 1.5
    assert _last_measured_cost({}) == "unknown"
