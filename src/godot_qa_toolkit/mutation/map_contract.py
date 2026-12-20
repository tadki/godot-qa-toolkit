"""SEE-1631 §SPEC-032（D1 定案）：map 模块的使用契约——对外只有两个
维护动作 `status`（只读）与 `refresh`（prepare 专用），fresh 时返回薄
只读视图 `MapView`（只作为返回值，消费方不得从裸路径自行构造绕过判定）。

- `status`：零续新、零 GUT、零 import、零写盘；按 map 自身输入全集判
  新鲜（§SPEC-029 全集对账），逐因素具名漂移与不可定位原因；
  `would_refresh` 含范围与最近一次实测成本或 "unknown"。
- `refresh`：prepare 专用——内部决定 create/increment/full；锁内先
  status 复检 fresh 即合并返回；失败或复检仍 stale 时具名失败且旧图
  字节不变（原子装填由既有 ensure_map/increment 原子写承担）。
- `MapView` 构造期三断言（QA 反例转常驻测试）：§SPEC-025 verdict 表
  在场、§SPEC-028 dropped 无残留、§SPEC-015 invalid 臂边不出场。

运行期唯一门仍是既有 `_assert_fresh` 五查；消费方自行解析裸 map JSON
属于违反契约（评审面）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .map_plan import (
    MISSING_FINGERPRINT_FULL,
    MapContractError,
    Factor,
    FactorReport,
    PlanInputs,
    RefreshPlan,
    check_view_contract,
    decide,
)
from .verdict_source import (
    BaselineSourceError,
    _assert_map_arm_valid,
    _assert_map_schema,
    _features_disk_sha256,
    _load_map_doc,
    assert_map_fresh,
)
from .truth_select import map_path


def _report_hash_drift_reason(root: str, doc: dict) -> "str | None":
    """工具链面漂移具名（C3-R22 D3-b 引入；C3-R23 R1 起新鲜路径同样
    探测）——地图存储的 report_recipe_hash 与现算注入哈希不同 = 建图后
    工具链/环境漂移（Godot/GUT/gqt 版本或 `GQT_GODOT_BIN` 指向变化），
    增量资格闸（`_increment_decision` 的 stored == 现算）恒假 → 决策必
    为具名全量。只读：零写盘、零 GUT；现算走
    `truth_select._current_report_recipe_hash`（与 run 侧谓词同一实现
    与进程内缓存）。"""
    stored = doc.get("report_recipe_hash")
    if not (isinstance(stored, str) and stored):
        return None
    from .truth_select import _current_report_recipe_hash

    computed = _current_report_recipe_hash(str(Path(root).resolve()))
    if computed is None and doc.get("recipe_buildable"):
        # C3-R28（D4）：建图时可构建、现在不可构建 → 具名全量原因
        # （调用方带 `report_recipe_hash:` 前缀，属强制全量因素族）。
        return ("recipe unbuildable from the current tree — the map was "
                "built from a buildable recipe face but the recipe can "
                "no longer be built (config face deleted/corrupted/"
                "unparseable since the build, e.g. .gutconfig.json) — "
                "restore the config, then full rebuild")
    if computed is None or computed == stored:
        return None
    return (f"stored {str(stored)[:12]} != computed {str(computed)[:12]} "
            "(toolchain/environment drift since the map was built) — "
            "full rebuild required")


def _dropped_residue_factor(doc: dict) -> "Factor | None":
    """§SPEC-028 dropped 残留的只读探测（feature 域缺陷，A-20/R10）。"""
    dropped = ((doc.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    table = doc.get("test_verdicts") or {}
    residue = [k for k in sorted(table)
               if any(k.startswith(f"gherkin://feature/{dk}::")
                      for dk in dropped)]
    if residue:
        return Factor("view", "feature",
                      f"view: dropped feature identities still in "
                      f"verdict table: {residue[:6]}")
    return None


def _invalid_edge_factors(doc: dict) -> "list[Factor]":
    """§SPEC-015 invalid 臂边出场的只读探测——feature 域缺陷
    scope=feature（只重建 feature 臂），其余臂 scope=structure。"""
    states = doc.get("arms_state") or {}
    arms = doc.get("arms") or {}
    invalid_exposed = [name for name, st in states.items()
                       if st.get("state") == "invalid" and name in arms]
    return [Factor("view",
                   "feature" if name == "gherkin" else "structure",
                   f"view: invalid arm edges exposed in map: [{name}]")
            for name in invalid_exposed]


def _view_factors(doc: dict) -> "list[Factor]":
    """视图三断言的只读探测（§SPEC-025 表在场由 test_verdicts 因素承担，
    此处探 §SPEC-028 dropped 残留与 §SPEC-015 invalid 臂边出场）。"""
    out: "list[Factor]" = []
    residue = _dropped_residue_factor(doc)
    if residue is not None:
        out.append(residue)
    out.extend(_invalid_edge_factors(doc))
    return out


def _collect_factors(root: str, doc: dict,
                     files: list[str]) -> "tuple[list[Factor], list[str], list[str]]":
    """因素探测（每族一个探测器；对外前缀文案只在此一处渲染，取值
    不变）。返回 (因素条目, 增量可续新变更面, 漂移描述集)。"""
    factors: "list[Factor]" = []
    try:
        _assert_map_schema(doc)
    except BaselineSourceError as e:
        factors.append(Factor("schema", "structure", f"schema: {e}"))
    try:
        _assert_map_arm_valid(doc)
    except BaselineSourceError as e:
        factors.append(Factor("arms", "structure", f"arms: {e}"))
    from .verdict_source import (
        _assert_recipe_pristine,
        _assert_target_files,
        _assert_tests_face,
    )
    try:
        _assert_recipe_pristine(root, doc)
    except BaselineSourceError as e:
        factors.append(Factor("recipe", "recipe", f"recipe: {e}"))
    # C3-R23（R1）：工具链面探测（存储 report_recipe_hash vs 现算注入
    # 或配置面不可构建——unbuildable 文案自带标记，decide ② 具名失败）
    drift_reason = _report_hash_drift_reason(root, doc)
    if drift_reason:
        factors.append(Factor("report_recipe_hash", "recipe",
                              f"report_recipe_hash: {drift_reason}"))
    try:
        _assert_tests_face(root, doc)
    except BaselineSourceError as e:
        factors.append(Factor("tests_face", "gut", f"tests_face: {e}"))
    try:
        # C3-R21（LOW ②）：`_assert_target_files` 末尾已调用
        # `_assert_no_new_production`（生产内容指纹对账）——不以
        # new_production: 标签重复包装同一次探测。
        _assert_target_files(root, doc, files)
    except BaselineSourceError as e:
        factors.append(Factor("content", "gut", f"content: {e}"))
    # C3-R15/R18 契约自洽缺口：各项因素新鲜但缺 `test_verdicts` →
    # 视图构造必失败 → 具名因素走一次全量重建补表。
    if "test_verdicts" not in doc:
        factors.append(Factor(
            "test_verdicts", "structure",
            "test_verdicts: missing — map cannot be consumed as fresh; "
            "full rebuild required"))
    # C3-R15（定案 4/§SPEC-016）：feature 内容失效面纳入新鲜度判定。
    # C3-R19（P4）：缺键因素文案自带 `feature_sha256_missing:` 标签。
    feature_drift = _feature_face_drift(root, doc)
    if feature_drift:
        if feature_drift.startswith("feature_sha256_missing:"):
            factors.append(Factor("feature", "feature", feature_drift,
                                  code=MISSING_FINGERPRINT_FULL))
        else:
            factors.append(Factor("feature", "feature",
                                  f"feature_sha256: {feature_drift}"))
    factors.extend(_view_factors(doc))
    from .verdict_source import _prepare_drift_state

    try:
        changed, drift, _ok = _prepare_drift_state(doc, root, files)
    except BaselineSourceError:
        # 漂移面收集的范围读取失败（如 `.gqt-scope.json` 损坏）已由
        # recipe 不可构建因素具名（build_recipe 同源具名拒绝）——收集器
        # 聚合全部因素，不在此向外抛（factors 在场 → fresh 恒 False）。
        changed, drift = [], []
    return factors, changed, drift


def _collect_plan_inputs(root: str, doc: dict, changed: "list[str]",
                         since_full: int, renewal_due: bool
                         ) -> "tuple[PlanInputs, list[Factor]]":
    """重跑面计算（classes、失效面、known 集一次算齐——纯计算，不拉
    Godot）。recipe 不可构建 → 具名失败因素（decide ②）；决策核心单源
    在 `increment.build_increment_plan`（与直调入口共用）。"""
    from ..measurement.increment import _inject_toolchain
    from ..measurement.increment import build_increment_plan
    from ..measurement.recipe import build_recipe

    root_path = Path(root)
    # 决策 9/§5.1（C3-R28 D4 口径）：无 recipe 事实键的直建产物（建图时
    # 即不可构建）不涉 recipe 对账——跳过 build_recipe 探测，保持零漂移
    # 时的 fresh（决策 9 默认行为不变）；真实建图产物恒有 recipe 面。
    if not any(k in doc for k in ("recipe_hash_pristine",
                                  "report_recipe_hash", "recipe_buildable")):
        return build_increment_plan(root_path, {"recipe_hash": None}, doc,
                                    sorted(changed), since_full,
                                    renewal_due=renewal_due)
    recipe, error = build_recipe(root_path)
    if error is not None:
        return PlanInputs(), [Factor(
            "recipe", "recipe", f"recipe: build failed vs current tree: "
            f"{error}")]
    injected = _inject_toolchain(root_path, dict(recipe))
    return build_increment_plan(root_path, injected, doc, sorted(changed),
                                since_full, renewal_due=renewal_due)


def _build_plan(root: str, doc: dict, files: list[str]) -> RefreshPlan:
    """一份因素报告 → 一张规则表 → 一个二维计划（status 与 refresh 的
    唯一决策来源）。纯函数失败即缺陷——调用方不得兜底（决策 24）。"""
    factors, changed, drift = _collect_factors(root, doc, files)
    forced = any(f.scope in ("structure", "recipe") for f in factors)
    if forced:
        return decide(FactorReport(True, tuple(factors)), PlanInputs())
    renewal_due = bool(factors) or bool(changed) or bool(drift)
    since_full = int((doc.get("increment") or {})
                     .get("increments_since_full") or 0)
    inputs, extra = _collect_plan_inputs(root, doc, sorted(changed),
                                         since_full, renewal_due)
    return decide(FactorReport(True, tuple(factors) + tuple(extra)), inputs)


def _feature_face_drift(root: str, doc: dict) -> "str | None":
    """feature 内容指纹对账（status 只读探测）：返回漂移描述或 None。

    与 `_map_drift` 的 `_feature_drift`（增量变更面收集）同一对账源——
    status 面答"新不新鲜"，增量面答"重跑什么"。基线无 feature_sha256
    （旧产物）→ 保守返回 None（不误报，等首次全量补齐）。"""
    features_dir = Path(root) / "addons" / "gqt_gherkin" / "features"
    if not features_dir.is_dir():
        return None
    baseline_sha = doc.get("feature_sha256")
    if not isinstance(baseline_sha, dict):
        # C3-R16（退回项 2）：项目有 feature 而 map 无指纹（直建产物
        # 缺键 / 旧产物）→ 具名因素走一次全量重建，不得当 fresh。
        # C3-R18：`_missing` 后缀供 status 区分——缺键归 full，内容变化
        # 走 per-feature 增量。
        return ("feature_sha256_missing: missing (map carries no "
                "feature_sha256 — direct-build artifact predates feature "
                "fingerprinting); full rebuild required")
    disk_sha = {k: sha for k, (_rel, sha)
                in _features_disk_sha256(Path(root)).items()}
    changed = [k for k in sorted(set(disk_sha) & set(baseline_sha))
               if disk_sha[k] != baseline_sha[k]]
    new = sorted(set(disk_sha) - set(baseline_sha))
    removed = sorted(set(baseline_sha) - set(disk_sha))
    parts: list[str] = []
    if changed:
        parts.append(f"changed={changed[:4]}")
    if new:
        parts.append(f"new={new[:4]}")
    if removed:
        parts.append(f"removed={removed[:4]}")
    return "; ".join(parts) if parts else None


def _last_measured_cost(doc: dict) -> "str | float":
    """最近一次实测成本（增量/建图墙钟；无记录 = "unknown"）。C3-R32
    （O-10）：含 gherkin 腿成本（两个既有键相加，不新增键——臂级全量后
    不含会报 0 或旧值）。"""
    inc = doc.get("increment") or {}
    parts = [inc.get("arm_exec_s"), inc.get("gherkin_leg_exec_s")]
    vals = [v for v in parts if isinstance(v, (int, float))]
    if vals:
        return round(sum(vals), 3)
    return "unknown"


def status(project_root: str, files: "list[str] | None" = None) -> dict:
    """只读维护动作：零续新、零 GUT、零 import、零写盘。

    返回 {"present", "fresh", "factors", "would_refresh", "scope",
    "reason", "last_cost", "view"}——`would_refresh` 含范围与最近一次
    实测成本或 "unknown"；`reason` = 计划对象的原因（C3-R32：不再从
    字符串反推）；`view` 为 fresh 时的薄只读视图（契约违反不下发，
    None，§SPEC-035/S5）；map 缺失 → present=False /
    would_refresh="create"。"""
    files = files or []
    root = str(Path(project_root).resolve())
    try:
        doc = _load_map_doc(root)
    except BaselineSourceError as e:
        msg = str(e)
        missing = "no attribution map" in msg
        return {"present": False, "fresh": False,
                "factors": [msg], "would_refresh": "create",
                "scope": ["attribution map missing"], "reason": None,
                "last_cost": "unknown",
                "error": msg, "missing": missing}
    plan = _build_plan(root, doc, files)
    if plan.would_refresh is None:
        # fresh 时返回同一薄只读视图（视图三断言已作为因素探测——同源
        # 保证此处构造必通过，决策 24：不加兜底）。
        view = MapView(root, doc, map_path=map_path(Path(root)))
        return {"present": True, "fresh": True, "factors": [],
                "would_refresh": None, "scope": [], "reason": None,
                "last_cost": _last_measured_cost(doc), "view": view}
    factors = list(plan.factors)
    return {"present": True, "fresh": False, "factors": factors,
            "would_refresh": plan.would_refresh,
            "reason": plan.reason,
            "scope": [f.split(":", 1)[0] for f in factors] if factors
            else [],
            "last_cost": _last_measured_cost(doc)}


def view(project_root: str) -> MapView:
    """C3-R18（定案 22）：只读取视图的唯一入口（零续新、零写盘）——
    map 模块之外不得裸读/自行查路径。

    fresh 且三断言通过 → MapView（含 map_path 披露）；不新鲜、缺键、
    视图构造失败 → 具名 `MapContractError`（消费方按不新鲜处理，由
    prepare 重建）。"""
    # map_path 的函数内 import 是打桩 seam（打桩点在 truth_select 模块
    # 属性，与 `_refresh_locked` 的 fresh 分支同一约定）——不是冗余绑定。
    from .truth_select import map_path

    root = str(Path(project_root).resolve())
    path = map_path(Path(root))
    if not path:
        raise MapContractError(
            "no attribution map at the default location — run any gqt "
            "command with preparation (e.g. measure coverage) to build it")
    st = status(root, [])
    if not st.get("fresh"):
        raise MapContractError(
            "attribution map is not fresh: "
            + "; ".join(st.get("factors") or []))
    try:
        doc = _load_map_doc(root)
        return MapView(root, doc, map_path=path)
    except MapContractError:
        # 契约自洽缺口（R15/定案 22）：判定新鲜但视图构造失败 → 视为
        # 不新鲜（由 prepare 重建），不要求用户手删地图。
        raise MapContractError(
            "attribution map judged fresh but view construction failed "
            "— treating as stale; prepare will rebuild")


ENV_MAP_RENEW_BUDGET_S = "GQT_MAP_RENEW_BUDGET_S"
_RENEW_BUDGET_FLOOR_S = 60
_RENEW_BUDGET_SCALE = 4


ENV_MAP_SHARD_WIDTH = "GQT_MAP_SHARD_WIDTH"
ENV_MAP_GHERKIN_SHARDS = "GQT_MAP_GHERKIN_SHARDS"
# 缺省与 orchestrator 既有默认同值（measurement/orchestrator.py 的
# shard_width=6 / gherkin_shards=4）——不传任何开关时行为与旧版一致。
_DEFAULT_MAP_SHARD_WIDTH = 6
_DEFAULT_MAP_GHERKIN_SHARDS = 4


def _resolve_map_parallel(explicit: "int | str | None", env_name: str,
                          field: str, default: int) -> "tuple[int, str]":
    """并行度单源解析：显式参数 > 显式 env > 代码缺省，来源随值披露
    （口径与 ``resolve_renew_budget_s`` 一致）。非法显式参数具名失败
    （MapContractError，含字段名与原值）；非法 env 忽略并回退下一级、
    来源串披露非法原值与回退去向（不静默吞掉）。值 1 = 串行。"""
    if explicit is not None:
        try:
            value = int(explicit)
        except (TypeError, ValueError):
            value = -1
        if isinstance(explicit, bool) or value < 1:
            raise MapContractError(
                f"invalid {field}: {explicit!r} — must be an integer "
                f">= 1 (1 = sequential)")
        return value, f"parameter {field}={value}"
    import os as _os

    raw = _os.environ.get(env_name, "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = -1
        if value >= 1:
            return value, f"explicit env {env_name}={raw}"
        return default, (f"explicit env {env_name}={raw} invalid, "
                         f"fallback to default: {default}")
    return default, f"default: {default}"


def resolve_global_godot_slots() -> "tuple[int, str]":
    """全局 Godot 槽容量 (值, 来源)：env ``GQT_GLOBAL_GODOT_SLOTS`` 优先、
    缺省 ``max(2, cpu//2)``——与 ``gutexec.engine.slot_capacity`` 同值同
    口径（容量计算单源在引擎侧，此处只做来源披露，不改既有闸语义）。两
    道闸独立叠加：分片宽是「想开几路」，槽是「跨进程最多几路」，实际
    并行 = 两者钳制后的较小面（SEE-1753 更正：闸已先行存在，新开关不
    取代它、只在其上补正式参数与披露）。"""
    import os as _os

    from ..gutexec.engine import ENV_GLOBAL_SLOTS, slot_capacity

    raw = _os.environ.get(ENV_GLOBAL_SLOTS, "").strip()
    value = slot_capacity()
    if raw:
        try:
            parsed = int(raw)
        except ValueError:
            parsed = -1
        if parsed > 0:
            return value, f"explicit env {ENV_GLOBAL_SLOTS}={raw}"
        return value, (f"explicit env {ENV_GLOBAL_SLOTS}={raw} invalid, "
                       f"fallback to default: max(2, cpu//2)={value}")
    return value, f"default: max(2, cpu//2)={value}"



# SEE-1772 §SPEC-007 I5：地图维护预热公开单源（mutation prepare 与
# measure risk 共用）。off 模式跳过（既有语义不变）。既有差异用参数
# 显式表达：do_prewarm（mutation 真；risk 假——无引擎导入段）、
# timeout_s（mutation 传门控值；risk 传 None 即 refresh 不带 timeout）、
# swallow_prewarm_errors（mutation 真——LOW-5 预热失败不打破；risk 假，
# 异常原样上抛由调用方转具名 JSON）、outcome_sink（mutation 的续新
# outcome 通道；risk 传 None）。
def warm_map_if_enabled(project_root: str, files: list[str],
                        timeout_s: "int | None" = None,
                        outcome_sink: "dict | list | None" = None,
                        do_prewarm: bool = False,
                        swallow_prewarm_errors: bool = False) -> None:
    from .truth_select import mode as _map_mode

    if _map_mode() == "off":
        return
    if do_prewarm:
        from .executor import prewarm_import

        if swallow_prewarm_errors:
            try:
                prewarm_import(project_root)
            except Exception as e:  # noqa: BLE001 — LOW-5 预热失败不打破
                print(f"prewarm flow error (before refresh): {e}",
                      file=__import__("sys").stderr)
        else:
            prewarm_import(project_root)
    outcome_refresh = (
        refresh(project_root, files)
        if timeout_s is None
        else refresh(project_root, files, timeout_s=timeout_s))
    if outcome_sink is not None:
        outcome_sink.append(outcome_refresh)


# SEE-1772 §SPEC-007 I4：并行度披露投影公开单源（mutation success
# summary 与 measure map-update summary 共用）。emit_slots_always 表达
# 两调用方的既有差异：map-update 恒写全局槽两键，mutation 仅在有
# parallelism 时写。键集合与写入顺序与两份内联版逐字相同。
def project_parallelism_keys(summary: dict, outcome: dict,
                             emit_slots_always: bool = False) -> None:
    parallelism = outcome.get("parallelism") or {}
    if not parallelism and not emit_slots_always:
        return
    if parallelism:
        summary["shard_width"] = parallelism.get("shard_width")
        summary["shard_width_source"] = parallelism.get("shard_width_source")
        summary["gherkin_shards"] = parallelism.get("gherkin_shards")
        summary["gherkin_shards_source"] = parallelism.get(
            "gherkin_shards_source")
    _slots, _slots_source = resolve_global_godot_slots()
    summary["global_godot_slots"] = _slots
    summary["global_godot_slots_source"] = _slots_source

def resolve_map_shard_width(explicit=None) -> "tuple[int, str]":
    """GUT 臂分片数 (值, 来源)：参数 > ``GQT_MAP_SHARD_WIDTH`` > 6。

    ``explicit`` 可为 ``int``、``str`` 或 ``None``（CLI 入口按 ``str`` 传入）。"""
    return _resolve_map_parallel(explicit, ENV_MAP_SHARD_WIDTH,
                                 "shard_width", _DEFAULT_MAP_SHARD_WIDTH)


def resolve_map_gherkin_shards(explicit=None) -> "tuple[int, str]":
    """gherkin 臂分片数 (值, 来源)：参数 > ``GQT_MAP_GHERKIN_SHARDS`` > 4。

    ``explicit`` 可为 ``int``、``str`` 或 ``None``（CLI 入口按 ``str`` 传入）。"""
    return _resolve_map_parallel(explicit, ENV_MAP_GHERKIN_SHARDS,
                                 "gherkin_shards",
                                 _DEFAULT_MAP_GHERKIN_SHARDS)


def resolve_renew_budget_s(timeout_s: "int | float",
                           explicit: "int | None" = None) -> "tuple[int, str]":
    """续新总时限 (秒, 来源)：显式参数 > 显式 env > 规模推导
    max(60, 4×腿超时)——D-002 动态值（项目间/同期前后差异大，不写死），
    口径与 ``resolve_arm_timeout`` 的「显式优先、来源披露」一致。"""
    if explicit is not None:
        return int(explicit), f"parameter renew_budget_s={int(explicit)}"
    import os as _os
    raw = _os.environ.get(ENV_MAP_RENEW_BUDGET_S, "").strip()
    if raw:
        try:
            v = int(raw)
            return max(1, v), f"explicit env {ENV_MAP_RENEW_BUDGET_S}={raw}"
        except ValueError:
            pass
    derived = max(_RENEW_BUDGET_FLOOR_S, _RENEW_BUDGET_SCALE * int(timeout_s))
    return derived, (f"derived: max({_RENEW_BUDGET_FLOOR_S}, "
                     f"{_RENEW_BUDGET_SCALE}×timeout_s={int(timeout_s)})")


def _load_map_doc_quiet(root: str) -> "dict | None":
    """续新前 map 文档只读装载；缺失/损坏 → None（事件面按无证据）。"""
    try:
        return _load_map_doc(root)
    except Exception:  # noqa: BLE001 — 证据缺席即不推断变更
        return None


def _capture_face_events(root: str, files: list, doc: "dict | None") -> None:
    """SEE-1726 §SPEC-002：prepare 段登记 tests-face 变更事件（run-local、
    仅进程内；不落盘、不写 resume verdict/cache）。

    同一 run 可能有两段 prepare（gate 早续新 + 主准备链）：第二次的空结果
    不覆盖第一次的真实事件（record_prepare_events 并集合并语义）。"""
    from .face_events import capture_changed_test_events, \
        record_prepare_events
    try:
        record_prepare_events(capture_changed_test_events(root, doc, files))
    except Exception:  # noqa: BLE001 — 证据捕获失败不阻断 prepare（回退原序）
        return


def refresh(project_root: str, files: "list[str] | None" = None,
            timeout_s: int = 600,
            renew_budget_s: "int | None" = None, *,
            shard_width=None, gherkin_shards=None) -> dict:
    """prepare 专用维护动作：内部决定 create/increment/full。

    C3-R14（§SPEC-032③）全程持 `<map>.lock`：锁内 status 复检 fresh 即
    合并返回（并发对端已刷完——零多余增量腿，双方 rc=0、增量台账恰 1
    条）；否则走既有续新管线（唯一 tmp 原子装填），装填后
    `assert_map_fresh` 校验——失败或复检仍 stale → 具名
    `MapContractError`，旧图字节不变。成功返回 {"fresh": True, "view":
    MapView}。锁可重入（进程内续新腿复用同一把）。

    SEE-1720 §SPEC-003：等锁与续新各有动态总时限——等锁超限抛
    ``MapLockWaitTimeoutError``（MapContractError 子类）；续新总时限是
    开工前的约束：入口已耗尽 → 具名 ``MapContractError``（预算与来源
    随消息披露，零阶段启动）；否则各阶段执行器的 per-leg timeout 钳到
    剩余预算，超预算由阶段自身的超时语义兜住（成功 outcome 带
    ``renewal.budget_s/renewal.source/renewal.effective_timeout_s``），
    已完成的续新不再检查预算。"""
    files = files or []
    root = str(Path(project_root).resolve())
    from .truth_select import (_refresh_lock, map_path,
                               resolve_map_lock_wait_s)

    budget_s, budget_source = resolve_renew_budget_s(
        timeout_s, explicit=renew_budget_s)
    # SEE-1753：并行度在锁内解析（与预算同口径由调用方取值、orchestrator
    # 只收数值入参）——并发调用同一 root 时各自用各自的解析结果，锁内
    # 复检不串参数。解析在取锁前 fail-loud（非法值零阶段启动）。
    resolved_shard_width, shard_width_source = resolve_map_shard_width(
        shard_width)
    resolved_gherkin_shards, gherkin_shards_source = \
        resolve_map_gherkin_shards(gherkin_shards)
    lock_wait_s, lock_wait_source = resolve_map_lock_wait_s(timeout_s)
    lock_path = map_path(Path(root)) or str(
        Path(root) / ".qa-cache" / "attribution-map.json")
    with _refresh_lock(lock_path, wait_timeout_s=lock_wait_s,
                       wait_source=lock_wait_source):
        return _refresh_locked(root, files, timeout_s,
                               renew_budget_s=budget_s,
                               renew_budget_source=budget_source,
                               shard_width=resolved_shard_width,
                               shard_width_source=shard_width_source,
                               gherkin_shards=resolved_gherkin_shards,
                               gherkin_shards_source=gherkin_shards_source)


def _renewal_ladder(doc: dict, root: str, path: str, files: "list[str]",
                    changed: "list[str]", drift: "list[str]",
                    timeout_s: int, *,
                    renew_deadline: "float | None" = None,
                    renew_budget_s: "int | float | None" = None,
                    renew_budget_source: str = "",
                    shard_width: int = _DEFAULT_MAP_SHARD_WIDTH,
                    gherkin_shards: int = _DEFAULT_MAP_GHERKIN_SHARDS) -> None:
    """续新阶梯（C3-R32/决策表定稿）：预言 = 计划（`_build_plan`——与
    status 同一来源），动作 = 按二维计划分派执行器（腿不再决策）：

    - 地图缺失 → `_prepare_build_missing`（计划 ① create）
    - face=universe（结构 / recipe 级 / recipe 不可构建）→
      `_prepare_full_rebuild`（③④；不可构建在 build_recipe 具名失败）
    - 其余（GUT 侧回退 face=content、增量、继承、feature 臂级）→
      `_prepare_increment_renewal(..., plan=plan)`——增量管线按计划
      执行 GUT 臂与 feature 臂各自的动作
    （规则表末条为新鲜——阶梯只在 stale 时进入，表是全函数，无兜底。）
    SEE-1668 §SPEC-003（Owner 2-b）：renew_deadline 三元组透传到插桩
    制备段的逐文件预算边界；未传时行为与改前一致。"""
    from .verdict_source import (
        _prepare_build_missing,
        _prepare_full_rebuild,
        _prepare_increment_renewal,
    )

    plan = _build_plan(root, doc, files)
    if not plan.present:
        _prepare_build_missing(root, files, timeout_s,
                               renew_deadline=renew_deadline,
                               renew_budget_s=renew_budget_s,
                               renew_budget_source=renew_budget_source,
                               shard_width=shard_width,
                               gherkin_shards=gherkin_shards)
        return
    if plan.would_refresh == "error":
        # §SPEC-046d：真·归不了类的变更 → 具名失败（零 Godot 进程、
        # 地图字节不变由「未执行任何续新」构造性成立）
        raise MapContractError(
            f"refresh refused (unclassifiable changed paths, "
            f"§SPEC-046d): {plan.reason}")
    if plan.face == "universe":
        _prepare_full_rebuild(root, files, path, timeout_s,
                              renew_deadline=renew_deadline,
                              renew_budget_s=renew_budget_s,
                              renew_budget_source=renew_budget_source,
                              shard_width=shard_width,
                              gherkin_shards=gherkin_shards)
        return
    _prepare_increment_renewal(doc, root, path, sorted(changed), timeout_s,
                               plan=plan,
                               renew_deadline=renew_deadline,
                               renew_budget_s=renew_budget_s,
                               renew_budget_source=renew_budget_source,
                               shard_width=shard_width,
                               gherkin_shards=gherkin_shards)


def _refresh_locked(root: str, files: "list[str]",
                    timeout_s: int,
                    renew_budget_s: "int | float | None" = None,
                    renew_budget_source: str = "",
                    shard_width: int = _DEFAULT_MAP_SHARD_WIDTH,
                    shard_width_source: str = "",
                    gherkin_shards: int = _DEFAULT_MAP_GHERKIN_SHARDS,
                    gherkin_shards_source: str = "") -> dict:
    """锁内段：复检 + 续新阶梯 + 装填后校验（调用方持 `<map>.lock`）。

    SEE-1720 §SPEC-003/H-2：``renew_budget_s`` 是**开工前**的约束——
    入口已耗尽 → 具名 ``MapContractError``（preflight，零阶段启动）；
    否则阶段执行器的 per-leg timeout 钳到剩余预算（超预算由阶段自身
    超时语义兜住，披露 ``renewal.effective_timeout_s``）。续新一旦完成
    不再检查预算——完成后翻脸会把成功续新翻成 exit 1 + 虚假的
    「old map bytes unchanged」（H-2 复核实证）。"""
    # C3-R19（P1）：import 收敛到函数头——旧写法在分支之后再 import
    # `map_path`，使它在整个函数域成为局部名，锁内复检 fresh 的早退
    # 分支触发 UnboundLocalError（已有新鲜地图时四个入口全坏）。
    import time as _time
    from .truth_select import (
        MutationSelectionError, SelectionError, load_map, map_path,
    )
    from .verdict_source import (
        _prepare_build_missing,
        _prepare_drift_state,
    )

    def _budget_deadline() -> "float | None":
        return (_time.monotonic() + renew_budget_s
                if renew_budget_s is not None else None)

    def _check_budget(stage: str) -> None:
        if renew_budget_s is not None and _time.monotonic() >= deadline:
            raise MapContractError(
                f"renewal budget exceeded after stage '{stage}': "
                f"budget={renew_budget_s}s (source: {renew_budget_source}) "
                f"— refusing to continue; old map bytes unchanged")

    deadline = _budget_deadline()

    # 锁内复检（D1 并发修复：后到者不重复增量）——status 只读探测；
    # fresh 时 status 已按要点①验证视图可构造（构造失败按不新鲜处理），
    # 此处按同一 doc 重建视图（含 map_path 披露）。
    # SEE-1753：生效并行度（含来源）成功 outcome 必披露——already_fresh
    # 路径同样披露当前生效值（零阶段启动时这也是唯一可核对面）。
    parallelism = {"shard_width": shard_width,
                   "shard_width_source": shard_width_source,
                   "gherkin_shards": gherkin_shards,
                   "gherkin_shards_source": gherkin_shards_source}
    st = status(root, files)
    if st["fresh"]:
        doc = _load_map_doc(root)
        _capture_face_events(root, files, doc)
        return {"fresh": True, "already_fresh": True,
                "parallelism": parallelism,
                "view": MapView(root, doc,
                                map_path=map_path(Path(root)))}
    # SEE-1726 §SPEC-002：events 唯一来源 = prepare 续新前的 map 足迹
    # （prepare 后 tests_face 已被续新覆写，届时再快照必为空）。
    _capture_face_events(root, files, _load_map_doc_quiet(root))
    # C3-R19（要点②）+ C3-R20（F1）：status 的预言即本函数的实际动作。
    # 直接全量重建只留给结构性缺失（无可续新内容：缺判定表 / 视图构造
    # 失败 / schema/arms 失配 / 缺 feature_sha256 键）与 pristine 失配；
    # 内容面有可续新改动时一律经增量腿——腿的具名全量回退把原因写进
    # 地图台账（`increment.reason`；不可定位变更另有具名 stderr 说明），
    # 预言 full 不再绕过它直接重建（C3-R19 曾使具名回退在生产路径不可
    # 达——Leader 复核退回项）。腿的决策与 status 预言同源
    # （`_increment_decision`），预言与实际动作保持一致。
    path = map_path(Path(root))
    try:
        _check_budget("preflight")
        # SEE-1720 H-2：预算是开工前的约束——阶段执行器的 per-leg timeout
        # 钳到剩余预算（超预算由阶段自身的超时语义兜住）；续新一旦完成
        # 不再翻脸（完成后检查会把成功续新翻成 exit 1 + 虚假的
        # 「old map bytes unchanged」，复核 H-2 实证）。
        effective_timeout = timeout_s
        if renew_budget_s is not None:
            remaining = deadline - _time.monotonic()
            effective_timeout = min(timeout_s, max(remaining, 1e-6))
            effective_timeout_s = round(effective_timeout, 6)
        if not path or not Path(path).is_file():
            _prepare_build_missing(root, files, effective_timeout,
                                   renew_deadline=deadline,
                                   renew_budget_s=renew_budget_s,
                                   renew_budget_source=renew_budget_source,
                                   shard_width=shard_width,
                                   gherkin_shards=gherkin_shards)
        else:
            try:
                doc = load_map(path)
            except SelectionError as e:
                # O-1（决策 27/§SPEC-049）：不可装载的地图（坏 JSON / 旧
                # schema / 解析失败）→ 按创建原子重建，不留底——ensure_map
                # 的原子写保证失败路径旧文件字节不变（此前在此具名拒绝，
                # 与 create 阶梯的语义重复且把坏图留给下一次继续撞）。
                # L-Q：stderr 写明实际原因（不可装载），不误报缺失。
                _prepare_build_missing(
                    root, files, effective_timeout,
                    reason=f"attribution map unreadable ({e}) — rebuilding",
                    renew_deadline=deadline,
                    renew_budget_s=renew_budget_s,
                    renew_budget_source=renew_budget_source,
                    shard_width=shard_width,
                    gherkin_shards=gherkin_shards)
            else:
                changed, drift, _pristine_ok = _prepare_drift_state(
                    doc, root, files)
                _renewal_ladder(doc, root, path, files, changed, drift,
                                effective_timeout,
                                renew_deadline=deadline,
                                renew_budget_s=renew_budget_s,
                                renew_budget_source=renew_budget_source,
                                shard_width=shard_width,
                                gherkin_shards=gherkin_shards)
        renewal_meta = ({"budget_s": renew_budget_s,
                         "source": renew_budget_source,
                         "effective_timeout_s":
                             effective_timeout_s}
                        if renew_budget_s is not None else None)
    except (MapContractError, BaselineSourceError, SelectionError,
            MutationSelectionError):
        raise
    except Exception as e:  # noqa: BLE001 — C3-R19（P7/要点⑤）：续新管线
        # 的任何失败（gherkin 增量腿的 GherkinRunError/SuiteError/
        # AddonError 一族）都以契约错误类型出 refresh——四个入口才是
        # 具名 JSON、零 traceback、旧图字节不变。
        raise MapContractError(
            f"renewal pipeline failed ({type(e).__name__}): {e}") from e
    # 装填后校验（复检仍 stale → 具名失败，不装半成品）；§SPEC-025 表
    # 守恒：缺 `test_verdicts` 键的产物不许出装填口（增量把缺表基线
    # 补成空表冒充守恒的通路在入口已断，这里是纵深防御）。
    try:
        doc = _load_map_doc(root)
        assert_map_fresh(root, doc, files)
        if "test_verdicts" not in doc:
            raise MapContractError(
                "refresh produced a map without `test_verdicts` "
                "(§SPEC-025 table conservation violated)")
    except BaselineSourceError as e:
        raise MapContractError(
            f"refresh still stale after renewal (old map bytes "
            f"unchanged on failure paths): {e}") from e
    # C3-R19：create 分支的 path 在建图前解析为 None——装填后按默认位置
    # 重解析，视图披露不再带 null 路径。
    path = map_path(Path(root)) or path
    outcome = {"fresh": True, "already_fresh": False,
               "parallelism": parallelism,
               "view": MapView(root, doc, map_path=path)}
    if renewal_meta is not None:
        outcome["renewal"] = renewal_meta
    return outcome

@dataclass
class MapView:
    """薄只读视图（只作为 `refresh`/`status` fresh 的返回值）。

    构造期三断言（QA 反例转常驻测试）：§SPEC-025 verdict 表在场、
    §SPEC-028 dropped 无残留、§SPEC-015 invalid 臂边不出场。
    `map_path` 供披露使用（定案 22：消费方不得自行从裸路径构造视图）。"""

    project_root: str
    doc: dict
    map_path: str = ""

    def __post_init__(self) -> None:
        # 三断言单源在 `map_plan.check_view_contract`（C3-R32：status 探测
        # / 装填序前移共用同一实现；本视图构造是其中之一的出场点）。
        check_view_contract(self.doc)

    # ---- 选面查询（委托既有单一实现，视图只做薄封装）----
    def tests_for(self, rel: str) -> "tuple[list[str], list[str]]":
        """目标 → (test scripts, ambiguous)（gut_full 臂）。"""
        from .truth_select import _tests_for_target

        return _tests_for_target(self.project_root,
                                 (self.doc.get("arms") or {})
                                 .get("gut_full") or {}, rel)

    # ---- 仅可执行 GUT 红集（mutation 判定消费；gherkin 身份不可执行）----
    def executable_reds(self) -> "dict[str, tuple[str, str, str]]":
        from .verdict_source import _red_entries

        out: dict[str, tuple[str, str, str]] = {}
        for ident, (cls, script, name) in _red_entries(self.doc).items():
            out[ident] = (cls, script, name)
        return out

    # ---- gherkin §SPEC-015 门控披露（invalid 臂不出场由构造期断言守住）
    def gherkin_gate(self, rel: str) -> dict:
        from .truth_select import _gherkin_disclosure

        return _gherkin_disclosure(self.doc, rel)

    # ---- 投影输入（每文件可插桩行全集）
    def projection_inputs(self, rel: str) -> "list[int]":
        return list((self.doc.get("instrumentable_lines") or {}).get(rel)
                    or [])
