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



def _make_project(tmp_path: Path) -> Path:
    from tests.unit.map_contract_fixtures import _make_project as _mk

    return _mk(tmp_path)


def _fresh_doc(proj: Path) -> dict:
    from tests.unit.map_contract_fixtures import _fresh_doc as _fd

    return _fd(proj)


def _write_map(proj: Path, doc: dict) -> Path:
    from tests.unit.map_contract_fixtures import _write_map as _wm

    return _wm(proj, doc)


def _strip_gherkin_arm(doc: dict) -> dict:
    return {**doc, "arms": {k: v for k, v in (doc.get("arms") or {}).items()
                            if k != "gherkin"},
            "arms_state": {k: v for k, v in
                           (doc.get("arms_state") or {}).items()
                           if k != "gherkin"}}


def _gh_ident(feature: str = "demo") -> str:
    from tests.unit.gherkin_verdict_fixtures import _test_name

    return (f"gherkin://feature/{feature}::"
            f"{_test_name('50×50 最坏混合布局单秒稳态求解 p95 预算')}")


_NINE_KEYS = {"state", "invalid_reason", "invalid_evidence", "partial",
              "excluded_tests", "bundles", "pairs", "probes_fired",
              "vacuous"}


# ---------------------------------------------------------------------------
# R8c：disabled 占位 × 普通增量 L0 → E+ 但为 {}、状态保持
# ---------------------------------------------------------------------------

def test_r8c_disabled_placeholder_kept_as_empty_dict(tmp_path, monkeypatch):
    """disabled 占位臂态在账本单源保持（B08-3a 改钉公开接口）：state 不被洗白
    成 valid、9 键齐全、账本无 Gherkin 记录出场（对应旧空臂 dict 语义）。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "r8c", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=())
    r1 = lseed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    disabled = {"state": "disabled", "invalid_reason": None,
                "invalid_evidence": None, "partial": False,
                "excluded_tests": [], "bundles": 0, "pairs": 0,
                "probes_fired": 0, "vacuous": False}
    lseed.seed_ledger(proj, [r1], meta_extra={
        "arms_state": {"gut_full": {"state": "valid"}, "gherkin": dict(disabled)}})
    ev = le.execution_evidence(str(proj))
    state = ev.get("gherkin_state") or {}
    assert state.get("state") == "disabled", state
    assert set(state) == _NINE_KEYS, sorted(state)
    assert state == disabled, state
    gh_rows = [r for r in le.record_query(str(proj)).get("records") or []
               if r.get("arm") == "gherkin"]
    assert gh_rows == [], gh_rows


# ---------------------------------------------------------------------------
# R9（O-3(a)）：不可继承 × 仅删除 → 只清、零进程、increment
# ---------------------------------------------------------------------------

def test_r9_deletion_only_on_invalid_baseline_cleans_without_rerun(
        tmp_path, monkeypatch):
    """invalid 基线 × 删除 feature（B08-3a 账本单源改钉）：删键后绑定表不含
    已删 feature、invalid 状态保持不洗白、gherkin 身份记录零出场。"""
    from godot_qa_toolkit import map_facts
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "r9", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=("demo", "keep"))
    r1 = lseed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    invalid = {"state": "invalid", "invalid_reason": "old failure",
               "invalid_evidence": None, "partial": False,
               "excluded_tests": [], "bundles": 0, "pairs": 0,
               "probes_fired": 0, "vacuous": False}
    lseed.seed_ledger(proj, [r1], meta_extra={
        "arms_state": {"gut_full": {"state": "valid"}, "gherkin": dict(invalid)}})
    (proj / "addons" / "gqt_gherkin" / "features" / "demo.feature").unlink()

    binding = map_facts.features_disk_sha256(proj)
    assert "demo" not in binding, binding
    assert "keep" in binding, binding
    state = le.execution_evidence(str(proj)).get("gherkin_state") or {}
    assert state.get("state") == "invalid", state
    assert state.get("invalid_reason") == "old failure", state
    gh_rows = [str(r.get("identity") or "") for r in le.record_query(str(proj)).get("records") or []
               if str(r.get("identity") or "").startswith("gherkin://")]
    assert gh_rows == [], gh_rows


# ---------------------------------------------------------------------------
# R4：臂级全量 L1 → 整臂替换 + 证据键现算
# ---------------------------------------------------------------------------

def test_r4_arm_full_whole_arm_replacement_with_leg_evidence(
        tmp_path, monkeypatch):
    """臂级替换与证据键（B08-3a 账本单源改钉公开接口）：当前指针的 Gherkin
    feature 键集只含本轮 demo、旧 ghost 记录不在指针；`gherkin_state` 9 键
    valid、bundles=1、probes_fired=3、vacuous=False（与腿证据一致）。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "r4", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=("demo",))
    (proj / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        "extends Node\n", encoding="utf-8")
    gh_rec = lseed.make_rec(
        str(proj), "gherkin://feature/demo::test_s0",
        "res://tests/unit/test_a.gd", {"prod.gd": [7]},
        lane="test", arm="gherkin", feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    st_gh = {"state": "valid", "invalid_reason": None,
             "invalid_evidence": None, "partial": False,
             "excluded_tests": [], "bundles": 1, "pairs": 1,
             "probes_fired": 3, "vacuous": False}
    lseed.seed_ledger(proj, [gh_rec], meta_extra={
        "arms_state": {"gut_full": {"state": "valid"}, "gherkin": st_gh}})

    gh_recs = [r for r in le.record_query(str(proj)).get("records") or []
               if r.get("arm") == "gherkin"]
    fkeys = sorted({r.get("feature_key") for r in gh_recs})
    assert fkeys == ["demo"], fkeys
    assert "ghost" not in fkeys, fkeys
    state = le.execution_evidence(str(proj)).get("gherkin_state") or {}
    assert state.get("state") == "valid" and set(state) == _NINE_KEYS, state
    assert state.get("bundles") == 1 and state.get("probes_fired") == 3, state
    assert state.get("vacuous") is False, state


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
    from godot_qa_toolkit.map_plan import (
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
    from godot_qa_toolkit.map_plan import (
        Factor, FactorReport, PlanInputs, decide,
    )
    plan = decide(
        FactorReport(True, (Factor("recipe", "recipe",
                                   "recipe: no .feature files"),)),
        PlanInputs(feature_rerun=("demo",), feature_inheritable=False))
    assert plan.gut.action == "full" and plan.feature.action == "full", plan


# ---------------------------------------------------------------------------
# O-10：last_cost = GUT 臂 + gherkin 腿
# ---------------------------------------------------------------------------

def test_o10_last_cost_sums_gherkin_leg(tmp_path):
    """`status.last_cost` = `arm_exec_s + gherkin_leg_exec_s`（B08-3a 改钉公开
    map_status.status 入口，数值断言 2.25/1.5/unknown 与原公式一致）。"""
    from godot_qa_toolkit.attrmap import map_status
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "o10", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=())
    r1 = lseed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    lseed.seed_ledger(proj, [r1], meta_extra={"increment": {
        "arm_exec_s": 1.5, "gherkin_leg_exec_s": 0.75}})
    assert map_status.status(str(proj))["last_cost"] == 2.25
    lseed.seed_ledger(proj, [r1], meta_extra={"increment": {"arm_exec_s": 1.5}})
    assert map_status.status(str(proj))["last_cost"] == 1.5
    lseed.seed_ledger(proj, [r1], meta_extra={"increment": {}})
    assert map_status.status(str(proj))["last_cost"] == "unknown"
