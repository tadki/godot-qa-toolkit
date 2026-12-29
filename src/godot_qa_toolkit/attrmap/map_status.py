"""地图状态只读层（SEE-1782 §SPEC-005 P3c，预期图 r2.5）。

承载：`status` 全文与随迁 helpers（因素收集 `_*_factors` /
`_collect_factors` / `_collect_plan_inputs` / `_build_plan` /
`_feature_face_drift` / `_last_measured_cost` /
`_report_hash_drift_reason`，自 map_contract 迁入）与 dry-run 预览
`map_preview_state`（自 map_source 迁入——该迁出同时断掉
`map_source → map_contract` 回接，map_source 退出跨域环）。

依赖允许集（r2 §3-P3c）：map_fresh / map_decision / MapView（map_view）
/ map_source / map_facts / map_plan / map_errors / measurement.recipe /
measurement.toolchain / source_io。不 import 维护侧（verdict_source /
map_build / map_generate）或 measurement 执行模块
（increment / orchestrator / increment_runner / instrument）——增量
计划单源直取 `map_decision.build_increment_plan`（measurement.increment
只是其再导出消费方）。`map_contract.status` 为公共门面再导出。
"""
from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.map_error_types import BaselineSourceError
from godot_qa_toolkit.map_facts import features_disk_sha256
from godot_qa_toolkit.map_plan import (
    MISSING_FINGERPRINT_FULL,
    Factor,
    FactorReport,
    PlanInputs,
    RefreshPlan,
    decide,
)
from godot_qa_toolkit.attrmap.map_fresh import (
    _assert_map_arm_valid,
    _assert_map_schema,
    _assert_recipe_pristine,
    _assert_target_files,
    _assert_tests_face,
    _prepare_drift_state,
)
from godot_qa_toolkit.attrmap.map_source import _load_map_doc, map_path
from godot_qa_toolkit.attrmap.map_view import MapView


def _report_hash_drift_reason(root: str, doc: dict) -> "str | None":
    """工具链面漂移具名（C3-R22 D3-b 引入；C3-R23 R1 起新鲜路径同样
    探测）——地图存储的 report_recipe_hash 与现算注入哈希不同 = 建图后
    工具链/环境漂移（Godot/GUT/gqt 版本或 `GQT_GODOT_BIN` 指向变化），
    增量资格闸（`_increment_decision` 的 stored == 现算）恒假 → 决策必
    为具名全量。只读：零写盘、零 GUT；现算走
    `map_source._current_report_recipe_hash`（与 run 侧谓词同一实现；
    进程内缓存在消费侧 `map_source` 的 lru 包装层）。"""
    stored = doc.get("report_recipe_hash")
    if not (isinstance(stored, str) and stored):
        return None
    from godot_qa_toolkit.attrmap.map_source import _current_report_recipe_hash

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
    在 `map_decision.build_increment_plan`（与直调入口共用；P3c 起本
    只读层直取决策基座，不经 measurement.increment 再导出）。"""
    from godot_qa_toolkit.map_decision import build_increment_plan
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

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
    injected = inject_toolchain(root_path, dict(recipe))
    return build_increment_plan(root_path, injected, doc, sorted(changed),
                                since_full, renewal_due=renewal_due)


def _build_plan(root: str, doc: dict, files: list[str]) -> RefreshPlan:
    """一份因素报告 → 一张规则表 → 一个二维计划（status 与 refresh 的
    唯一决策来源）。有账本时走 ledger_gate 逐记录计划；无账本旧路径不动。"""
    from godot_qa_toolkit.attrmap.ledger_store import read_heads

    if read_heads(root) is not None:
        from godot_qa_toolkit.attrmap import ledger_gate

        return ledger_gate.rerun_plan(root)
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
                in features_disk_sha256(Path(root)).items()}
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


def _ledger_factor_text(m) -> str:
    """账本层失配文案（文件路径与记录 identity 可查）。先赋值再插值
    （§SPEC-066：跨行单引号 f-string 是 3.12+ 语法）。"""
    tail = m.get("file") if m.get("file") is not None \
        else (m.get("field") or m.get("kind"))
    return f"ledger_record:{m.get('identity')}:{m.get('reason')}:{tail}"


def _doc_or_projection(root):
    """地图文件可读用地图；``BaselineSourceError``（旧图缺席）回投影。"""
    try:
        return _load_map_doc(root)
    except BaselineSourceError:
        from godot_qa_toolkit.attrmap.ledger_projection import project_legacy_doc

        return project_legacy_doc(root, align=False)


def _gate_outcome(plan, rec) -> "tuple[bool, object, object]":
    """读门合成：plan 干净且账本记录新鲜才 fresh；``would_refresh``/
    ``reason`` 如实透传 plan（不硬编码 ``increment``），账本过期以
    ``increment``/``ledger_records_stale`` 具名。"""
    fresh = (plan.would_refresh is None) and rec["fresh"]
    would_refresh = plan.would_refresh \
        if plan.would_refresh is not None \
        else ("increment" if not rec["fresh"] else None)
    reason = plan.reason if plan.reason is not None \
        else ("ledger_records_stale" if not rec["fresh"] else None)
    return fresh, would_refresh, reason


def _attach_view(root, out, *, heads=None, records=None) -> None:
    """fresh 时附 ``view``（零引擎投影装载）。"""
    from godot_qa_toolkit.attrmap.ledger_projection import project_legacy_doc
    from godot_qa_toolkit.attrmap.map_source import default_map_path

    pdoc = project_legacy_doc(root, align=False, heads=heads,
                              records=records)
    if isinstance(pdoc, dict):
        out["view"] = MapView(root, pdoc, map_path=map_path(
            Path(root)) or default_map_path(Path(root)))


def _try_load_map_doc(root):
    """已有地图文件则装载（只读 JSON）；缺席/不可读返回 None。"""
    try:
        return _load_map_doc(root)
    except BaselineSourceError:
        return None


def _evaluate_fresh(root: str, files: "list[str]",
                    env_subkey_provider=None) -> dict:
    """账本路径唯一读门：只看 ``ledger_gate.records_state`` 的逐记录失配
    （R + M），不叠整图六面因素；plan 决定 ``would_refresh`` / ``reason``
    （缺省 ``increment`` / ``ledger_records_stale``）。heads 与记录一次
    装载，记录状态、计划与投影共用（read_object 不重复）。"""
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.attrmap.ledger_projection import project_legacy_doc

    heads, records = ledger_gate.load_inputs(root)
    if heads is None:
        raise RuntimeError(
            "_evaluate_fresh requires ledger heads (caller checks)")
    state = ledger_gate.records_state(
        root, provider=env_subkey_provider, heads=heads, records=records)
    plan = ledger_gate.rerun_plan(
        root, state=state, provider=env_subkey_provider, heads=heads,
        records=records)
    doc = _try_load_map_doc(root)
    if doc is None:
        doc = project_legacy_doc(root, align=False, heads=heads,
                                 records=records)
    if doc is None:
        return {"present": False, "fresh": False,
                "factors": ["no attribution map and no ledger projection"],
                "would_refresh": "create",
                "scope": ["attribution map missing"], "reason": None,
                "last_cost": "unknown", "mismatches": [],
                "stale_records": []}
    mismatches = state["mismatches"]
    factors = [_ledger_factor_text(m) for m in mismatches]
    fresh = state["fresh"]
    # 展示兜底：非 fresh 而 plan 未给动作时仍报 "increment"；执行侧
    # refresh 会重算计划并以 ledger_round_fail 具名失败，不依赖此值。
    would_refresh = None if fresh else (
        plan.would_refresh if plan.would_refresh is not None else "increment")
    reason = None if fresh else (
        plan.reason if plan.reason is not None else "ledger_records_stale")
    out = {"present": True, "fresh": fresh, "factors": factors,
           "would_refresh": would_refresh, "reason": reason,
           "scope": sorted({f.split(":", 1)[0] for f in factors}),
           "last_cost": _last_measured_cost(doc),
           "mismatches": mismatches,
           "stale_records": state["stale_records"]}
    if fresh:
        _attach_view(root, out, heads=heads, records=records)
    return out


def status(project_root: str, files: "list[str] | None" = None) -> dict:
    """只读维护动作：零续新、零 GUT、零 import、零写盘。

    返回 {"present", "fresh", "factors", "would_refresh", "scope",
    "reason", "last_cost", "view"}——`would_refresh` 含范围与最近一次
    实测成本或 "unknown"；`reason` = 计划对象的原因（C3-R32：不再从
    字符串反推）；`view` 为 fresh 时的薄只读视图（契约违反不下发，
    None，§SPEC-035/S5）；map 缺失 → present=False /
    would_refresh="create"。P3c 起唯一实现在本模块
    （`map_contract.status` 为公共门面再导出）。

    SEE-1805：有账本（``heads``）时走 ``_evaluate_fresh`` 组合门（现行
    因素 ∪ 记录失配，R2）；无账本保持原函数体不动（旧 JSON 行为零变）。"""
    files = files or []
    root = str(Path(project_root).resolve())
    from godot_qa_toolkit.attrmap.ledger_store import read_heads

    if read_heads(root) is not None:
        return _evaluate_fresh(root, files)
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


def map_preview_state(project_root: str, target_file: str) -> dict:
    """SEE-1606 §SPEC-P2：dry-run 预览的映射状态只读探测（零续新零 GUT）。

    §SPEC-035/S3：plan 的 map 状态来自契约 `status`（不再走旧旁路判定）——
    absent → 不做新鲜度计算（具名缺失直接给 map）；在场才经 status 全集
    判定（零副作用）；不可用/解析失败按保守未知披露。返回
    {"present", "fresh", "reason"}，reason ∈
    {map_missing, map_unusable, map_fresh, map_stale:<factor>}。
    P3c 起实现在本只读层（自 map_source 迁入，断其 map_contract 回接）。"""
    from godot_qa_toolkit.attrmap.map_source import load_map, map_path
    path = map_path(project_root)
    if not path:
        return {"present": False, "fresh": None, "reason": "map_missing"}
    try:
        load_map(path)
    except Exception:  # noqa: BLE001 — 探测不得失败上抛（预览零副作用）
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    try:
        from godot_qa_toolkit.source_io import anchor_to_project_root
        # §SPEC-ANCHOR-PREVIEW：相对目标先按 project_root 锚定（与
        # runner 同源口径）——CWD≠root 时 fresh 判定不得因 CWD 相对解析
        # 误报 stale
        anchored = anchor_to_project_root(target_file, str(project_root))
        st = status(str(project_root), [anchored])
    except Exception:  # noqa: BLE001 — 同上，探测失败按未知保守披露
        return {"present": True, "fresh": None, "reason": "map_unusable"}
    if not st.get("present"):
        return {"present": False, "fresh": None, "reason": "map_missing"}
    if st.get("fresh"):
        return {"present": True, "fresh": True, "reason": "map_fresh"}
    # §SPEC-ANCHOR-PREVIEW LOW-L2：stale 前缀命名保持稳定
    detail = ",".join(st.get("factors") or []) or "stale"
    return {"present": True, "fresh": False, "reason": f"map_stale:{detail}"}
