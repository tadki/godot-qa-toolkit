"""SEE-1654 C3-R32（决策表定稿）：续新的同源计划层——一份因素报告 →
一张规则表（§1.2 优先级）→ 一个二维计划对象（GUT 臂 × feature 臂各自
取动作）。`status` 只渲染计划（预言），`refresh` 只按计划分派执行器
（动作），增量腿不再决策。

- 因素条目带族标识与作用域（structure / recipe / gut / feature）——
  对外 `factors` 仍渲染既有前缀文案（取值不变），前缀字符串只在探测
  器一处渲染。
- 规则表 = §1.2：建图 ① > recipe 不可构建 ②（具名失败）> 结构 ③ >
  recipe 级 ④ > GUT 侧回退 ⑤ > 两臂各自取最重动作 ⑥ > 新鲜 ⑦。候选
  原因先算齐再仲裁（§1.4：GUT 侧回退类内顺序沿现值 hash > 新增生产
  文件 > 校准 > gut 上限；feature 侧 缺键 > 超限 > view 缺陷 > 不可
  继承）。
- M1 表达：`full` ⇔ 本轮至少一臂整臂重建；重建哪一臂由 reason 给出
  （`gherkin_arm_full:` 一族 = 只重建 feature 臂；缺键由
  `feature_sha256_missing:` 因素自述，沿现状）。可测不变量：
  `gherkin_arm_full:` 在场 ⇔ GUT 臂零进程。

依赖方向：本模块纯计算、不做 I/O、不拉 Godot；`map_contract` 依赖
本模块（collectors + decide）；`increment` 只接收计划对象。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# feature 臂级全量的台账原因码（§1.1 / O-9）
MISSING_FINGERPRINT_FULL = "gherkin_face_missing_fingerprint_full"
GHERKIN_OVERFLOW_FULL = "gherkin_rerun_surface_too_large_fallback"
NON_INHERITABLE_FULL = "gherkin_arm_not_inheritable_full"
ARM_FULL_FLAG = "gherkin_arm_full:"
# §SPEC-046d（决策 28）：真·归不了类的变更 → 计划级具名失败（不跑任何
# Godot 进程、地图字节不变；A-14 的两臂全量动作由此取代）
UNCLASSIFIABLE_PREFIX = "increment_not_eligible"


class MapContractError(Exception):
    """map 契约违反（视图构造期断言失败 / refresh 失败不装半成品）。"""


class MapLockWaitTimeoutError(MapContractError):
    """地图锁等待超限（SEE-1720 §SPEC-003：地图锁等待有上限）。

    具名失败、绝不无锁继续（既有纪律：要么等，要么具名失败）；
    ``cap_s``/``source`` 随异常携带供披露。MapContractError 子类——
    CLI 的 map-update 既有具名 JSON 出口直接兜住。"""

    def __init__(self, message: str, cap_s: "float | None" = None,
                 source: str = ""):
        super().__init__(message)
        self.cap_s = cap_s
        self.source = source


def _assert_table_present(doc: dict) -> None:
    """§SPEC-025：verdict 表在场（缺表 = 表不守恒，拒装）。"""
    if "test_verdicts" not in (doc or {}):
        raise MapContractError(
            "MapView contract violation (§SPEC-025): attribution map "
            "is missing `test_verdicts` — rebuild the map")


def _assert_no_dropped_residue(doc: dict) -> None:
    """§SPEC-028：dropped 无残留——increment 披露的已删 feature 身份
    不得残留在 verdict 表。"""
    dropped = ((doc.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    table = doc.get("test_verdicts") or {}
    residue = [k for k in sorted(table)
               if any(k.startswith(f"gherkin://feature/{dk}::")
                      for dk in dropped)]
    if residue:
        raise MapContractError(
            "MapView contract violation (§SPEC-028): dropped feature "
            f"identities still in verdict table: {residue[:6]}")


def _assert_no_invalid_edges(doc: dict) -> None:
    """§SPEC-015：invalid 臂边不出场——invalid 臂的归属映射不得对外
    暴露（arms 块与 arms_state 一致性门）。"""
    states = doc.get("arms_state") or {}
    arms = doc.get("arms") or {}
    invalid_exposed = [name for name, st in states.items()
                       if st.get("state") == "invalid" and name in arms]
    if invalid_exposed:
        raise MapContractError(
            "MapView contract violation (§SPEC-015): invalid arm "
            f"edges exposed in map: {invalid_exposed}")


def check_view_contract(doc: dict) -> None:
    """MapView 构造期三断言的纯函数单源（C3-R32：status 探测、增量管线
    装填序前移与视图构造共用同一实现；§SPEC-025 / §SPEC-028 / §SPEC-015，
    文案不变）。"""
    _assert_table_present(doc)
    _assert_no_dropped_residue(doc)
    _assert_no_invalid_edges(doc)


@dataclass(frozen=True)
class Factor:
    """漂移因素条目：族标识 + 作用域 + 对外渲染文案 + 臂级原因码。"""

    family: str                     # schema/arms/test_verdicts/view/recipe/
                                    # report_recipe_hash/pipeline/feature/
                                    # content/tests_face
    scope: str                      # structure | recipe | gut | feature
    text: str                       # 对外 factors 文案（前缀形态取值不变）
    code: "str | None" = None       # 臂级全量台账码（feature 域专用）


@dataclass(frozen=True)
class FactorReport:
    """因素报告（collectors 的产物，decide 的唯一输入之一）。"""

    present: bool = True            # 地图在场（缺 → 建图）
    factors: "tuple[Factor, ...]" = ()

    def texts(self) -> "tuple[str, ...]":
        return tuple(f.text for f in self.factors)


@dataclass(frozen=True)
class PlanInputs:
    """重跑面计算（collectors 一次算齐，整份随计划传给腿——腿只执行，
    不得两处各算一半）。"""

    gut_rerun: "tuple[str, ...]" = ()       # GUT 重跑面（脚本名）
    gut_dropped: "tuple[str, ...]" = ()     # 删除测试脚本（完整路径）
    gut_sources: "dict" = field(default_factory=dict)  # 重跑来源披露
    classes: "dict" = field(default_factory=dict)      # 变更分类全集
    since_full: int = 0                        # 校准计数（基线值）
    feature_rerun: "tuple[str, ...]" = ()   # feature 重跑面（changed/new）
    feature_dropped: "tuple[str, ...]" = ()  # 仅删除键（只清、零进程）
    feature_inheritable: bool = True        # arms.gherkin 非空且 state=valid


@dataclass(frozen=True)
class ArmPlan:
    """单臂动作：keep（零进程）/ increment（按失效面重跑）/ rerun / clean
    （只清、零进程）/ full（整臂重建，reason = 台账码）/ error（§SPEC-046d
    具名失败——两臂同取，零进程）。"""

    action: str
    rerun: "tuple[str, ...]" = ()
    reason: "str | None" = None


@dataclass(frozen=True)
class RefreshPlan:
    """二维续新计划（GUT 臂 × feature 臂）。`would_refresh` 与管线选择
    是派生属性；`reason` = 仲裁后的计划级原因（status / map-update 的
    summary.reason 取此，不再从字符串反推）。"""

    gut: ArmPlan = field(default_factory=lambda: ArmPlan("keep"))
    feature: ArmPlan = field(default_factory=lambda: ArmPlan("keep"))
    factors: "tuple[str, ...]" = ()
    reason: "str | None" = None
    present: bool = True
    inputs: PlanInputs = field(default_factory=PlanInputs)
    face: "str | None" = None
    # 全量执行面：universe = 结构/recipe 级（ensure_map 全脸重建）；
    # content = GUT 侧回退（增量管线的 _fallback_full_face，保留台账
    # increment.reason 回写与新增生产文件并入目标面）；None = 非全量

    @property
    def feature_arm_full_reason(self) -> "str | None":
        """臂级全量台账码（非臂级 = None）。"""
        return self.feature.reason if self.feature.action == "full" else None

    @property
    def arm_level_feature_full(self) -> bool:
        """臂级全量：只重建 feature 臂（GUT 臂按自身因素）。"""
        return (self.present and self.gut.action != "full"
                and self.feature.action == "full")

    @property
    def would_refresh(self) -> "str | None":
        if not self.present:
            return "create"
        if self.gut.action == "error" or self.feature.action == "error":
            # §SPEC-046d：真·归不了类 → 对外契约新取值（具名失败，四
            # 入口一致：零进程、地图字节不变）
            return "error"
        if self.gut.action == "full" or self.feature.action == "full":
            return "full"
        if self.gut.action == "increment" or \
                self.feature.action in ("rerun", "clean", "increment"):
            return "increment"
        if self.factors:
            # ⑥ 残余因素、零重跑面（如纯测试删除 = 删除剔除 + 绑定前进
            # 的簿记轮）——管线仍须照跑，不得判 fresh
            return "increment"
        return None


def _unbuildable_of(factors: "tuple[Factor, ...]") -> "Factor | None":
    """② recipe 不可构建因素（任何管线都需要 recipe）。"""
    return next((f for f in factors
                 if f.scope == "recipe" and "unbuildable" in f.text), None)


def _gut_forced_plan(report: FactorReport, inputs: PlanInputs,
                     factors: "tuple[Factor, ...]") -> "RefreshPlan | None":
    """③④⑤ GUT 侧强制全量（结构 > recipe 级漂移 > GUT 侧回退）——上一
    级的重建包含下一级的修复，由最重的必要动作决定管线；无 → None。"""
    structure = next((f for f in factors if f.scope == "structure"), None)
    recipe_drift = next((f for f in factors if f.scope == "recipe"), None)
    gut_full = next((f for f in factors if f.scope == "gut" and
                     (f.code is not None or f.family == "pipeline")), None)
    if structure is not None:
        return _two_arm_full(report, structure.text, inputs, "universe")
    if recipe_drift is not None:
        return _two_arm_full(report, recipe_drift.text, inputs, "universe")
    if gut_full is not None:
        code = gut_full.code or _gut_code_of(gut_full.text)
        return _two_arm_full(report, code, inputs, "content")
    return None


def _own_action_plan(report: FactorReport, inputs: PlanInputs,
                     factors: "tuple[Factor, ...]") -> RefreshPlan:
    """⑥ 两臂各自取最重动作（全量 > 重跑/只清 > 继承）。"""
    gut = ArmPlan("increment", rerun=inputs.gut_rerun) \
        if inputs.gut_rerun else ArmPlan("keep")
    feature = _feature_plan(factors, inputs)
    plan_factors = list(report.texts())
    reason = _arbitrate_reason(gut, feature, plan_factors)
    if feature.action == "full" and gut.action != "full" and \
            feature.reason != MISSING_FINGERPRINT_FULL:
        # M1：臂级全量另带旗标（缺键由因素自述，沿现状）；可测不变量
        # ——旗标在场 ⇔ GUT 臂零进程（gut 增量形态的披露随台账码）
        if gut.action == "keep":
            plan_factors.append(f"{ARM_FULL_FLAG} {feature.reason}")
    return RefreshPlan(gut=gut, feature=feature,
                       factors=tuple(plan_factors), reason=reason,
                       inputs=inputs)


def decide(report: FactorReport, inputs: PlanInputs) -> RefreshPlan:
    """规则表（§1.2 首个命中，末条新鲜；表是全函数）。纯函数——失败即
    缺陷，调用方不得兜底。"""
    if not report.present:
        return RefreshPlan(
            gut=ArmPlan("full"), feature=ArmPlan("full"),
            factors=report.texts(), reason=None, present=False,
            inputs=inputs)
    factors = report.factors
    # ② recipe 不可构建（任何管线都需要 recipe）→ 预言 full；refresh 的
    #    执行器在 build_recipe 处具名失败（原因落在真正会失败的那条上）
    unbuildable = _unbuildable_of(factors)
    if unbuildable is not None:
        return RefreshPlan(
            gut=ArmPlan("full", reason=unbuildable.text),
            feature=ArmPlan("full", reason=unbuildable.text),
            factors=report.texts(), reason=unbuildable.text,
            inputs=inputs, face="universe")
    # §SPEC-046d：真·归不了类的变更（A-14）→ 计划级具名失败（取代原
    # 「两臂全量」动作；零进程、地图字节不变）
    unclassifiable = next((f for f in factors
                           if f.text.startswith(UNCLASSIFIABLE_PREFIX)),
                          None)
    if unclassifiable is not None:
        return RefreshPlan(
            gut=ArmPlan("error", reason=unclassifiable.text),
            feature=ArmPlan("error", reason=unclassifiable.text),
            factors=report.texts(), reason=unclassifiable.text,
            inputs=inputs)
    forced = _gut_forced_plan(report, inputs, factors)
    if forced is not None:
        return forced
    return _own_action_plan(report, inputs, factors)


def _two_arm_full(report: FactorReport, reason: str, inputs: PlanInputs,
                  face: str) -> RefreshPlan:
    return RefreshPlan(gut=ArmPlan("full", reason=reason),
                       feature=ArmPlan("full", reason=reason),
                       factors=report.texts(), reason=reason,
                       inputs=inputs, face=face)


def _gut_code_of(text: str) -> str:
    """`fallback: <code>` 文案 → 台账码；`increment_not_eligible: …` 沿
    因素文本（具名全量原因）。"""
    if text.startswith("fallback: "):
        return text[len("fallback: "):]
    return text


def _feature_full_reason(factors: "tuple[Factor, ...]") -> "str | None":
    """整臂重建原因（§1.4 类内顺序：缺键 > 超限 > view 缺陷；各自跨
    全部因素扫描，优先级与因素位次无关）。"""
    missing = next((f for f in factors if f.family == "feature"
                    and f.code == MISSING_FINGERPRINT_FULL), None)
    if missing is not None:
        return MISSING_FINGERPRINT_FULL
    overflow = next((f for f in factors if f.family == "feature"
                     and f.code == GHERKIN_OVERFLOW_FULL), None)
    if overflow is not None:
        return GHERKIN_OVERFLOW_FULL
    view_defect = next((f for f in factors if f.family == "view"
                        and f.scope == "feature"), None)
    if view_defect is not None:
        return view_defect.text
    return None


def _feature_plan(factors: "tuple[Factor, ...]",
                  inputs: PlanInputs) -> ArmPlan:
    """feature 臂动作（§1.4 顺序：缺键 > 超限 > view 缺陷 > 不可继承 >
    重跑/只清 > 继承）。"""
    full_reason = _feature_full_reason(factors)
    if full_reason is not None:
        return ArmPlan("full", reason=full_reason)
    if not inputs.feature_inheritable and inputs.feature_rerun:
        # A-19：不可继承 + 重跑面非空（changed/new/缺键）→ 整臂重建
        # （仅删除不算恢复触发，O-3(a)：只清）
        return ArmPlan("full", reason=NON_INHERITABLE_FULL)
    if inputs.feature_rerun:
        return ArmPlan("rerun", rerun=inputs.feature_rerun)
    if inputs.feature_dropped:
        return ArmPlan("clean", rerun=inputs.feature_dropped)
    return ArmPlan("keep")


def _arbitrate_reason(gut: ArmPlan, feature: ArmPlan,
                      plan_factors: "list[str]") -> "str | None":
    """计划级原因（§1.4 仲裁序的出口取值）：两臂全量 = GUT 侧原因；
    臂级全量 = `gherkin_arm_full: <code>`；缺键 = 因素自述（调用方已把
    missing 文案列进 factors，此处取 feature.reason 即文案）；增量/新鲜
    = None（本次不涉及重建）。"""
    if gut.action == "full":
        return gut.reason
    if feature.action == "full":
        if feature.reason == MISSING_FINGERPRINT_FULL:
            return next((t for t in plan_factors
                         if t.startswith("feature_sha256_missing:")), None)
        return f"{ARM_FULL_FLAG} {feature.reason}"
    return None
