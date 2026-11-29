"""SEE-1654 C3-R32（决策表定稿 §3.1 步①）：规则表结构测试——

- T1：优先级等价类枚举 7 GUT 类 × 4 feature 类 = 28 计划格
  （不按 2 的幂枚举，X25）→ `decide()` 纯函数逐格等于 §1.2/§1.3 表值
- T6：「预言 = 动作」性质断言——加入更高优先级因素不降低动作；
  feature 侧因素不改变 GUT 动作；`gherkin_arm_full:` 在场 ⇒ GUT 重跑
  列表为空（§1.5 可测不变量）
- T2 抽样：单因素接线（A-17 / A-18 / A-19 的因素 → 计划形态）

`decide(report, inputs) -> RefreshPlan` 是纯函数：FactorReport 载因素
（family/scope/text/code），PlanInputs 载重跑面与可继承性。规则表 =
§1.2 优先级（建图 > 不可构建 > 结构 > recipe 级 > GUT 侧回退 > feature
侧 > 新鲜），候选原因先算齐再仲裁（§1.4）。

在 `85f5924` 上本文件 ImportError（`map_plan` 未存在）= 红；步②实现后
全绿。
"""

from __future__ import annotations

import pytest

from godot_qa_toolkit.mutation.map_plan import (
    ArmPlan,
    Factor,
    FactorReport,
    PlanInputs,
    RefreshPlan,
    decide,
)


# ---------------------------------------------------------------------------
# 因素构造器（family/scope/text 与 collect_factors 的渲染形态一致）
# ---------------------------------------------------------------------------

def _f(family: str, scope: str, text: str,
       code: "str | None" = None) -> Factor:
    return Factor(family=family, scope=scope, text=text, code=code)


MISSING = _f("feature", "feature", "feature_sha256_missing: missing (map "
             "carries no feature_sha256 — direct-build artifact predates "
             "feature fingerprinting); full rebuild required",
             code="gherkin_face_missing_fingerprint_full")
OVERFLOW = _f("feature", "feature", "feature_sha256: rerun surface above "
              "cap", code="gherkin_rerun_surface_too_large_fallback")
VIEW_FEATURE = _f("view", "feature", "view: construction failed — dropped "
                  "feature identities still in verdict table")
SCHEMA = _f("schema", "structure", "schema: mismatch")
MISSING_TABLE = _f("test_verdicts", "structure", "test_verdicts: missing — "
                   "map cannot be consumed as fresh; full rebuild required")
PRISTINE = _f("recipe", "recipe", "recipe: pristine hash mismatch")
TOOLCHAIN = _f("report_recipe_hash", "recipe", "report_recipe_hash: stored "
               "aaa != computed bbb (toolchain/environment drift since the "
               "map was built) — full rebuild required")
UNBUILDABLE = _f("report_recipe_hash", "recipe", "report_recipe_hash: "
                 "recipe unbuildable from the current tree — the map was "
                 "built from a buildable recipe face but the recipe can no "
                 "longer be built (config face deleted/corrupted/"
                 "unparseable since the build, e.g. .gutconfig.json) — "
                 "restore the config, then full rebuild")
NEW_PROD = _f("pipeline", "gut", "fallback: new_prod_file_fallback",
              code="new_prod_file_fallback")
CALIBRATION = _f("pipeline", "gut", "fallback: calibration_due_fallback",
                 code="calibration_due_fallback")
GUT_OVERFLOW = _f("pipeline", "gut", "fallback: rerun_surface_too_large_"
                  "fallback", code="rerun_surface_too_large_fallback")
NOT_ELIGIBLE = _f("pipeline", "gut", "increment_not_eligible: 1 changed "
                  "path(s) cannot be classified as test/prod change "
                  "(non-.gd or no baseline edges) — failing loud per "
                  "module contract: some.bin")

GUT_SIDE_FORCED = {
    "structural": [SCHEMA],
    "missing_table": [MISSING_TABLE],
    "recipe_drift": [PRISTINE],
    "toolchain": [TOOLCHAIN],
    "unbuildable": [UNBUILDABLE],
    "new_prod": [NEW_PROD],
    "calibration": [CALIBRATION],
    "gut_overflow": [GUT_OVERFLOW],
    "not_eligible": [NOT_ELIGIBLE],
}


def _report(factors: "list[Factor]", present: bool = True) -> FactorReport:
    return FactorReport(present=present, factors=tuple(factors))


def _inputs(gut_rerun: "tuple[str, ...]" = (),
            feature_rerun: "tuple[str, ...]" = (),
            feature_dropped: "tuple[str, ...]" = (),
            inheritable: bool = True) -> PlanInputs:
    return PlanInputs(gut_rerun=gut_rerun, feature_rerun=feature_rerun,
                      feature_dropped=feature_dropped,
                      feature_inheritable=inheritable)


def _arm_full_cause(factors: "list[Factor]") -> "str | None":
    for f in factors:
        if f.startswith("gherkin_arm_full:"):
            return f
    return None


# ---------------------------------------------------------------------------
# T1：7 GUT 类 × 4 feature 类 = 28 计划格
# ---------------------------------------------------------------------------

def _gut_class_cells():
    """(类名, 因素, gut_rerun) —— GUT 侧 7 个优先级等价类。"""
    return [
        ("create", None, (), dict(present=False)),
        ("unbuildable", GUT_SIDE_FORCED["unbuildable"], (), {}),
        ("structural", GUT_SIDE_FORCED["structural"], (), {}),
        ("missing_table", GUT_SIDE_FORCED["missing_table"], (), {}),
        ("recipe_drift", GUT_SIDE_FORCED["recipe_drift"], (), {}),
        ("toolchain", GUT_SIDE_FORCED["toolchain"], (), {}),
        ("gut_new_prod", GUT_SIDE_FORCED["new_prod"], (), {}),
        ("gut_calibration", GUT_SIDE_FORCED["calibration"], (), {}),
        ("gut_overflow", GUT_SIDE_FORCED["gut_overflow"], (), {}),
        ("not_eligible", GUT_SIDE_FORCED["not_eligible"], (), {}),
        ("gut_increment", [], ("tests/unit/test_b.gd",), {}),
        ("gut_keep", [], (), {}),
    ]


FEATURE_SIDE_CELLS = [
    # (名, 因素, feature_rerun, feature_dropped, inheritable)
    ("keep", [], (), (), True),
    ("rerun", [], ("demo",), (), True),
    ("clean", [], (), ("demo",), True),
    ("full_missing", [MISSING], (), (), True),
    ("full_overflow", [OVERFLOW], ("demo",), (), True),
    ("full_view", [VIEW_FEATURE], (), (), True),
]


@pytest.mark.parametrize("gut_name,gut_factors,gut_rerun,gut_kw",
                         _gut_class_cells())
@pytest.mark.parametrize("feat_name,feat_factors,feat_rerun,feat_dropped,"
                         "inherit", FEATURE_SIDE_CELLS)
def test_t1_plan_cell_matrix(gut_name, gut_factors, gut_rerun, gut_kw,
                             feat_name, feat_factors, feat_rerun,
                             feat_dropped, inherit):
    """计划格逐格等于 §1.2/§1.3 表值（GUT 侧 12 等价类 × feature 侧 6
    形态——覆盖 7×4 等价类的细分展开）。"""
    plan = decide(_report(list(gut_factors or []) + list(feat_factors),
                          present=gut_kw.get("present", True)),
                  _inputs(gut_rerun=gut_rerun, feature_rerun=feat_rerun,
                          feature_dropped=feat_dropped, inheritable=inherit))
    wr = plan.would_refresh
    if gut_name == "create":
        assert wr == "create", (gut_name, feat_name, wr)
        return
    if gut_name == "unbuildable":
        # ② 具名失败：预言 full，原因 = 因素文本（任何管线都需要 recipe）
        assert wr == "full", (gut_name, feat_name, wr)
        assert plan.reason == UNBUILDABLE.text, plan.reason
        return
    if gut_name == "not_eligible":
        # §SPEC-046d（SEE-1656 决策 28）：A-14 真归不了类 → 预言 error
        # （取代原「两臂全量」格——零进程具名失败）；吞并 feature 侧因素
        assert wr == "error", (gut_name, feat_name, wr)
        assert plan.reason == NOT_ELIGIBLE.text, plan.reason
        assert plan.gut.action == "error" and plan.feature.action == \
            "error", (gut_name, feat_name)
        return
    if gut_name in ("structural", "missing_table", "recipe_drift",
                    "toolchain", "gut_new_prod", "gut_calibration",
                    "gut_overflow"):
        # ③④⑤ 两臂全量：GUT 侧因素吞并 feature 侧（校准优先于 feature
        # 超限，C-8）
        assert wr == "full", (gut_name, feat_name, wr)
        assert plan.gut.action == "full", (gut_name, feat_name)
        assert plan.feature.action == "full", (gut_name, feat_name)
        if feat_name == "full_overflow" and gut_name == "gut_calibration":
            assert plan.reason == "calibration_due_fallback", plan.reason
        return
    # ⑥ GUT 增量/继承 × feature 按自身因素取最重动作
    if feat_name == "full_missing":
        # 缺键：臂级全量自述（factors 不另带 gherkin_arm_full:，沿现状）
        assert wr == "full", (gut_name, feat_name, wr)
        assert plan.feature.action == "full", (gut_name, feat_name)
        assert plan.feature.reason == \
            "gherkin_face_missing_fingerprint_full", plan.feature.reason
        assert _arm_full_cause(plan.factors) is None, plan.factors
    elif feat_name == "full_overflow":
        assert wr == "full", (gut_name, feat_name, wr)
        assert plan.feature.action == "full", (gut_name, feat_name)
        assert plan.feature.reason == \
            "gherkin_rerun_surface_too_large_fallback", plan.feature.reason
    elif feat_name == "full_view":
        assert wr == "full", (gut_name, feat_name, wr)
        assert plan.feature.action == "full", (gut_name, feat_name)
    else:
        assert plan.feature.action == feat_name, (gut_name, feat_name)
        if feat_name == "keep" and gut_name == "gut_keep":
            assert wr is None, (gut_name, feat_name, wr)
        else:
            assert wr == "increment", (gut_name, feat_name, wr)
    # GUT 臂动作不因 feature 侧因素改变（决策 20）
    if gut_name == "gut_increment":
        assert plan.gut.action == "increment", (gut_name, feat_name)
        assert plan.gut.rerun == ("tests/unit/test_b.gd",), \
            (gut_name, feat_name)
    else:
        assert plan.gut.action == "keep", (gut_name, feat_name)


def test_t1_a19_non_inheritable_with_rerun_surface_routes_feature_full():
    """A-19：不可继承（基线无 `arms.gherkin` 行事实或 state ≠ valid）
    且 feature 重跑面非空 → 臂级全量、新原因码（O-9）。"""
    plan = decide(_report([]), _inputs(feature_rerun=("demo",),
                                       inheritable=False))
    assert plan.would_refresh == "full"
    assert plan.feature.action == "full"
    assert plan.feature.reason == "gherkin_arm_not_inheritable_full"
    assert _arm_full_cause(plan.factors) == \
        "gherkin_arm_full: gherkin_arm_not_inheritable_full"


def test_t1_a19_non_inheritable_gut_only_drift_keeps_feature():
    """C-10 默认：不可继承 + GUT 单侧漂移 → feature 臂不动（普通增量）。"""
    plan = decide(_report([]), _inputs(gut_rerun=("tests/unit/test_a.gd",),
                                       inheritable=False))
    assert plan.would_refresh == "increment"
    assert plan.feature.action == "keep"
    assert plan.gut.action == "increment"


# ---------------------------------------------------------------------------
# T6：「预言 = 动作」性质断言
# ---------------------------------------------------------------------------

def test_t6_higher_priority_factor_does_not_lower_action():
    """加入更高优先级因素不降低动作（increment → full 单向）。"""
    base = decide(_report([]), _inputs(feature_rerun=("demo",)))
    assert base.would_refresh == "increment"
    raised = decide(_report([PRISTINE]), _inputs(feature_rerun=("demo",)))
    assert raised.would_refresh == "full"
    assert raised.gut.action == "full" and raised.feature.action == "full"


def test_t6_feature_factors_never_change_gut_action():
    """feature 侧因素（含臂级全量）不改变 GUT 动作（决策 20）。"""
    for feat in ([MISSING], [OVERFLOW], [VIEW_FEATURE]):
        plan = decide(_report(list(feat)), _inputs(
            gut_rerun=("tests/unit/test_b.gd",), feature_rerun=("demo",)))
        assert plan.gut.action == "increment", feat
        assert plan.gut.rerun == ("tests/unit/test_b.gd",), feat


def test_t6_arm_full_flag_implies_empty_gut_rerun():
    """§1.5 可测不变量：`gherkin_arm_full:` 在场 ⇒ GUT 重跑列表为空。"""
    for feat in ([OVERFLOW], [VIEW_FEATURE]):
        plan = decide(_report(list(feat)), _inputs())
        assert _arm_full_cause(plan.factors) is not None, feat
        assert plan.gut.rerun == (), feat
    # 缺键自述（不另带旗标）——X31 形态：GUT 重跑与 feature 臂级并存
    plan = decide(_report([MISSING]), _inputs())
    assert plan.feature.action == "full"
    assert _arm_full_cause(plan.factors) is None


# ---------------------------------------------------------------------------
# T2 抽样：单因素接线（计划对象 → would_refresh 与 reason 形态）
# ---------------------------------------------------------------------------

def test_t2_single_factor_reason_forms():
    """单因素 reason 形态：结构/recipe 级 = 因素文本；GUT 侧 = 台账码；
    feature 臂级 = `gherkin_arm_full: <code>`（缺键自述除外）。"""
    assert decide(_report([MISSING_TABLE]), _inputs()).reason == \
        MISSING_TABLE.text
    assert decide(_report([TOOLCHAIN]), _inputs()).reason == TOOLCHAIN.text
    gut = decide(_report([CALIBRATION]), _inputs())
    assert gut.reason == "calibration_due_fallback"
    ovf = decide(_report([OVERFLOW]), _inputs(feature_rerun=("demo",)))
    assert ovf.reason == "gherkin_arm_full: " \
        "gherkin_rerun_surface_too_large_fallback"
    fresh = decide(_report([]), _inputs())
    assert fresh.would_refresh is None and fresh.reason is None
