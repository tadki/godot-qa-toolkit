"""SEE-1631 §SPEC-020：mutation 判定基线的单一真源——attribution map 的
逐测试 verdict 表。

`baseline_source()`：`GQT_MUTATION_BASELINE_SOURCE` ∈ {map（默认）, cold}。
map 模式下 `_precompute_baselines` 不再冷启动 GUT——按 map 的 verdict 表
合成与既有快照同形的 baseline（rc/tail/elapsed），全部下游（`_loop_baseline`
复用、`_parse_failing_tests`、`_BASELINE_RED_MAP`、worker baseline_failures、
自适应超时锚）零改动消费。map 缺失/过期/与当前树不一致 → 具名
`BaselineSourceError` fail-loud（不静默退化全脸）；cold 为显式 opt-out。
parity 门（首 mutant 双通道预检）与 re-canary/cold 回退链保持原语义；
map 源下 parity 失配由 runner 升级为具名 fail-loud（见 runner）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_BASELINE_SOURCE = "GQT_MUTATION_BASELINE_SOURCE"

_SNAPSHOT_SOURCE = "map"


from ..map_errors import BaselineSourceError
from .map_fresh import (assert_map_fresh, _map_drift,
                        _production_universe, _explicit_want, _feature_drift,
                        _content_drift, _new_test_drift, _content_removal_drift,
                        _content_fingerprint_drift, _sha_drift)  # noqa: F402
_assert_fresh = assert_map_fresh  # 内部历史调用点别名


def baseline_source() -> str:
    raw = os.environ.get(ENV_BASELINE_SOURCE, "map").strip().lower()
    return raw if raw in ("map", "cold") else "map"


def _load_map_doc(project_root: str) -> dict:
    from .map_source import (
        MutationSelectionError, SelectionError, load_map, map_path,
    )

    path = map_path(Path(project_root).resolve())
    if not path:
        raise BaselineSourceError(
            "baseline_source=map: no attribution map at the default path — "
            "run any gqt command with preparation (e.g. `gqt measure "
            "map-update`) to build it (fail-loud: silent full-face "
            "fallback is forbidden by §SPEC-020)")
    try:
        return load_map(path)
    except SelectionError as e:
        # F4（C3-R1）：SelectionError（坏 JSON/解析失败）与
        # MutationSelectionError 同样具名转 BaselineSourceError——
        # CLI 全链零 traceback（消费方只消费具名形态）
        raise BaselineSourceError(
            f"baseline_source=map: attribution map unusable: {e}") from e


    # pristine=None 且无建图事实（合成夹具/建图时即不可构建）→ 跳过该
    # 项保持现状（其余门仍在）


# 兼容别名（模块内历史调用点）
_assert_fresh = assert_map_fresh


def _red_entries(doc: dict) -> "dict[str, tuple[str, str]]":
    """mutation 判定只消费可执行测试面（gut_full：`res://` 全路径与测试
    脚本 basename 两种形态；gherkin 身份不可执行、只披露不参与）。

    §SPEC-025：/7 产物缺 `test_verdicts` 键 = 表不守恒——具名 fail-loud，
    不得当空红集静默放行（旧 /6 产物已被 schema 门拒绝）。
    SEE-1754 §SPEC-010：键形归一/脚本恢复/身份拆分与 equivalent 宽松侧
    共用 test_identity 底座；守恒门与 gherkin 跳过只留在本侧。"""
    if "test_verdicts" not in doc:
        raise BaselineSourceError(
            "baseline_source=map: /7 attribution map is missing "
            "`test_verdicts` (verdict table not conserved; §SPEC-025) — "
            "rebuild the map")
    from ..test_identity import (basename_registry, resolve_script,
                                 split_script_test)
    out: dict[str, tuple[str, str, str]] = {}
    # C3-R10：测试面清单 basename → 完整路径反查（verdict 表绿测条目本
    # 无 script 键；毒化/增量补表的红测回退裸 basename 时经测试面恢复
    # 目录信息，否则 --tests 目录前缀过滤把红对误滤空）
    registry = basename_registry(doc.get("tests_face"))
    for ident, entry in (doc.get("test_verdicts") or {}).items():
        if str(ident).startswith("gherkin://"):
            continue
        if entry.get("verdict") == "red":
            # §SPEC-030/D10：script 分量优先取表内完整路径（同名碰撞按
            # 完整路径消歧——基线合成不得按 basename 把另一目录绿杀手
            # 误跳过）；表内无 script 回退归属注册表（裸 basename 宇宙）
            # 再回退身份段规范为 `res://` 形态。
            script = resolve_script(entry.get("script"), ident, registry)
            _head, test_name = split_script_test(ident)
            out[ident] = (entry.get("classification") or "new",
                          script, test_name)
    return out


def _synthesize_tail(red_pairs: "set[tuple[str, str]]") -> str:
    """合成 GUT 输出形态的 tail：`res://script` 头 + `* test` + `[Failed]`
    行——`_parse_failing_tests` / `parse_failures_with_scripts` 逐位可解析
    （下游零改动消费）。"""
    lines: list[str] = []
    by_script: dict[str, list[str]] = {}
    for (script, name) in sorted(red_pairs):
        # §SPEC-032/D13：header 用 res://<basename>——合成身份与行选面
        # wrapper / 失败差集三处按 basename 对齐（header 需 res:// + .gd
        # 才被 parse_failures_with_scripts 识别为脚本标题行）
        by_script.setdefault(script if script.startswith("res://")
                             else f"res://{script}", []).append(name)
    for script, names in sorted(by_script.items()):
        lines.append(script)  # script 已是 res://<original>（完整路径）
        for name in names:
            lines.append(f"* {name}")
            lines.append(f"[Failed] {name}")
    lines.append("Run Summary")
    for script, names in sorted(by_script.items()):
        for name in names:
            lines.append(f"- {name}")
            lines.append(f"[Failed] {name}")
    return "\n".join(lines) + "\n"


def map_baseline_snapshots(files: list[str], project_root: str,
                           tests_glob: str | None,
                           select_mode: str = "full") -> "tuple[dict, dict]":
    """map verdict 表 → per-glob 合成基线快照（与 `_run_baseline_snapshot`
    同形：{rc, tail, elapsed}；elapsed=0 → 自适应超时锚回落参数值）。

    返回 (baselines, failures)：baselines 键与既有消费一致（scoped glob /
    None=全量面）；failures 恒空（map 源不产生"尝试失败"——不可用直接
    fail-loud）。tests_glob 过滤：None = 全部 gut 身份；非 None = 脚本
    前缀在 glob 目录内的身份。"""
    doc = _load_map_doc(project_root)
    _assert_fresh(project_root, doc, files)
    reds = _red_entries(doc)
    prefix = None
    if tests_glob:
        base = str(tests_glob)
        if base.startswith("res://"):
            base = base[len("res://"):]
        # 选面目录只承载选中脚本的 wrapper（wrapper 名 = 原脚本名）——
        # 按 basename 对应，不做目录前缀过滤（prefix 保持 None）。
        if ".gqt-attr-select/" not in base:
            prefix = base.rstrip("/") + "/"
    face_pairs: set[tuple[str, str]] = set()
    prefix_res = "res://" + prefix if prefix is not None else None
    for ident, (_cls, script, name) in reds.items():
        rel = script[len("res://"):] if script.startswith("res://") else script
        # C3-R10：裸 basename 回退（绿测条目无 script 键）统一规范为
        # res:// 形态再比对目录前缀——否则 --tests 目录选面的红对被
        # 误滤空（基线 tail 缺红测 → parity 期望集恒空 → 负对照失效）
        rel_res = rel if rel.startswith("res://") else "res://" + rel
        if prefix_res is not None and not rel_res.startswith(prefix_res):
            continue
        # §SPEC-032/D13（Leader 修正）：脚本身份 = 完整路径；行选面
        # wrapper 由 skip 下发前按 basename 映射回原脚本完整路径（见
        # runhelp 直驱 cfg 组装；同名歧义由选择目录具名拒绝）
        face_pairs.add((script, name))
    baselines: dict = {}
    tail = _synthesize_tail(face_pairs)
    key = tests_glob if tests_glob is not None else None
    baselines[key] = {"rc": (1 if face_pairs else 0), "tail": tail,
                      "elapsed": 0.0, "source": _SNAPSHOT_SOURCE,
                      "red_names": sorted(n for _s, n in face_pairs),
                      "red_pairs": sorted(face_pairs)}
    return baselines, {}


# SEE-1771 H1 去重：盘键口径与 feature 指纹的唯一实现中立在
# map_facts（governance SINGLE_POINT_DEFS 钉单点）；本模块只做 re-export，
# 不得再落第二份 def（否则 scan_single_point 即红）。
from ..map_facts import (ATTRIBUTION_SCHEMA, feature_disk_key as _feature_disk_key,
                         features_disk_sha256)


def _prepare_build_missing(project_root: str, files: list[str],
                           timeout_s: int, *,
                           reason: str = "attribution map missing",
                           renew_deadline: "float | None" = None,
                           renew_budget_s: "int | float | None" = None,
                           renew_budget_source: str = "",
                           shard_width: int = 6,
                           gherkin_shards: int = 4) -> str:
    """阶梯第一级：map 缺失 → `ensure_map` 全脸自动建图（measure run
    同形态；宇宙 = §SPEC-031 清单 production 全集）。L-Q：`reason` 由
    调用方给实际触发原因（O-1 的不可装载重建 ≠ 缺失），stderr 不误报。
    SEE-1668 §SPEC-003：renew_deadline 三元组透传到插桩制备段边界。"""
    from .map_source import MutationSelectionError; from .map_build import ensure_map

    build_files = _production_universe(project_root, files)
    print(f"mutation prepare: {reason} — building "
          f"(universe={len(build_files)} production .gd, §SPEC-021/029)",
          file=sys.stderr)
    try:
        ensure_map(project_root, build_files, timeout_s=timeout_s,
                   renew_deadline=renew_deadline,
                   renew_budget_s=renew_budget_s,
                   renew_budget_source=renew_budget_source,
                   shard_width=shard_width, gherkin_shards=gherkin_shards)
    except MutationSelectionError as e:
        raise BaselineSourceError(
            f"prepare renewal failed (map build): {e}") from e
    return _verify_prepared(project_root, build_files)


def _prepare_drift_state(doc: dict, project_root: str,
                         files: list[str]) -> "tuple[list[str], bool]":
    """map 在场漂移分类：增量可续新面 + pristine 失配并入漂移列表。
    返回 (drift, pristine_ok)。"""
    from .map_source import _fresh_recipe_hash

    changed, drift = _map_drift(doc, project_root, files)
    pristine_ok = True
    pristine = _fresh_recipe_hash(str(Path(project_root).resolve()))
    if pristine is not None and pristine != doc.get("recipe_hash_pristine"):
        pristine_ok = False
        drift.append("recipe_hash_pristine")
    if pristine is None and doc.get("recipe_buildable"):
        # C3-R28（D4）：配置面建图时可构建、现在不可构建 → 并入漂移面
        # （refresh 阶梯据此走全量腿；全量腿在 recipe 构建处具名失败）。
        pristine_ok = False
        drift.append("recipe_unbuildable")
    return changed, drift, pristine_ok


def _prepare_increment_renewal(doc: dict, project_root: str, path: str,
                               changed: list[str], timeout_s: int, *,
                               plan: "object" = None,
                               renew_deadline: "float | None" = None,
                               renew_budget_s: "int | float | None" = None,
                               renew_budget_source: str = "",
                               shard_width: int = 6,
                               gherkin_shards: int = 4) -> None:
    """增量管线执行器（C3-R32：只执行计划，不再决策）。`plan` 是
    `map_plan.RefreshPlan`——GUT 臂按 `plan.gut`、feature 臂按
    `plan.feature` 执行；GUT 侧回退全量（face=content）在腿内直达
    `fallback_full_face`（保留台账 `increment.reason` 回写与新增生产
    文件并入目标面）。§SPEC-029 表 #5 的不可定位变更已由计划在探测期
    判成 A-14（不再用异常做控制流）。
    SEE-1668 §SPEC-003：renew_deadline 三元组透传到回退全量的插桩制备
    段边界（Owner 2-b）。"""
    from .map_source import load_map
    from ..measurement.increment import (
        IncrementError, run_attribution_increment,
    )
    from ..measurement.recipe import build_recipe

    # C3-R14（§SPEC-025 表守恒）：基线缺 `test_verdicts` 键时增量续新
    # 会把它"补"成一张空表——表在场检查反而通过、静默消费。具名拒绝，
    # 走全量重建（结构性缺失不可增量）。
    if "test_verdicts" not in (doc or {}):
        raise BaselineSourceError(
            "incremental renewal refused: baseline map is missing "
            "`test_verdicts` (§SPEC-025) — incremental would fabricate "
            "an empty table; full rebuild required")
    root = Path(project_root).resolve()
    recipe, error = build_recipe(root)
    if error is not None:
        raise BaselineSourceError(
            f"prepare renewal failed (recipe build): {error}")
    targets = [str(root / t) for t in (doc.get("target_files") or [])]
    targets = [t for t in targets if Path(t).is_file()]
    if not targets:
        raise BaselineSourceError(
            "prepare renewal failed: no measurable targets in map")
    # C3-R3/R5 项2：增量产物先写唯一 tmp → **校验通过后**原子替换目标
    # （旧 map 字节在任一失败路径下不变；此前"先替换后校验"，校验失败
    # 时目标已被换成不新鲜产物——与报错文字矛盾）
    # C3-R14（D1 唯一临时产物）：固定名 `.renew-tmp` 在并发下会被对端
    # `finally` unlink 掉——败者 FileNotFoundError 且旧图字节被误动。
    # 带进程唯一后缀，清理仍由本进程 finally 承担。
    import os as _os
    import time as _t0clock
    import uuid as _uuid

    tmp = f"{path}.renew-tmp.{_os.getpid()}.{_uuid.uuid4().hex[:8]}"
    try:
        if plan is not None and plan.gut.action == "full":
            # GUT 侧回退全量（A-10/A-12/A-13/A-14）——计划直派
            # `fallback_full_face`（决策表 §3 全量的两种入口之二）。
            from ..measurement.increment import fallback_full_face

            fallback_full_face(root, targets, dict(recipe), tmp,
                                plan.inputs.classes, plan.gut.reason,
                                False, timeout_s, _t0clock.monotonic(),
                                renew_deadline=renew_deadline,
                                renew_budget_s=renew_budget_s,
                                renew_budget_source=renew_budget_source,
                                shard_width=shard_width,
                                gherkin_shards=gherkin_shards)
        else:
            run_attribution_increment(
                project_root, targets, recipe, path, changed, tmp,
                timeout_s=timeout_s, plan=plan,
                shard_width=shard_width, gherkin_shards=gherkin_shards)
        import os as _os
        tmp_doc = load_map(tmp)
        assert_map_fresh(project_root, tmp_doc, targets)
        # C3-R32/C-6（I7）：视图契约三断言前移到不可逆写入之前（纯函数
        # 单源 `map_plan.check_view_contract`；S9：MapView 只在 map_contract
        # 构造）——增量产物违反 §SPEC-025/028/015 时具名失败、旧图字节
        # 不变（此前先替换后构造，失败路径旧图已被换掉，X2.2）。
        from ..map_plan import check_view_contract

        check_view_contract(tmp_doc)
        _os.replace(tmp, path)
        # §SPEC-058：增量落盘同样补自含忽略（地图写入路径三处落点之一）
        from .map_source import _ensure_map_dir_self_ignored

        _ensure_map_dir_self_ignored(path)
    except IncrementError as e:
        raise BaselineSourceError(
            f"prepare renewal failed (increment): {e}") from e
    finally:
        Path(tmp).unlink(missing_ok=True)


def _prepare_full_rebuild(project_root: str, files: list[str], path: str,
                          timeout_s: int, *,
                          renew_deadline: "float | None" = None,
                          renew_budget_s: "int | float | None" = None,
                          renew_budget_source: str = "",
                          shard_width: int = 6,
                          gherkin_shards: int = 4) -> None:
    """全脸重建（measure run 同形态；recipe pristine 失配/结构性漂移
    不可增量）——宇宙 = §SPEC-031 清单 production 全集（§SPEC-029）。

    C3-R3 项2：**不删旧 map**——ensure_map(force=True) 直接原子替换
    默认位置目标路径；生成/校验失败时旧 map 字节不变。
    SEE-1668 §SPEC-003：renew_deadline 三元组透传到插桩制备段边界。"""
    from .map_source import MutationSelectionError; from .map_build import ensure_map

    build_files = _production_universe(project_root, files)
    try:
        ensure_map(project_root, build_files, timeout_s=timeout_s,
                   force=True,
                   renew_deadline=renew_deadline,
                   renew_budget_s=renew_budget_s,
                   renew_budget_source=renew_budget_source,
                   shard_width=shard_width, gherkin_shards=gherkin_shards)
    except MutationSelectionError as e:
        raise BaselineSourceError(
            f"prepare renewal failed (rebuild): {e}") from e


def prepare_map_for_baseline(project_root: str, files: list[str],
                             timeout_s: int = 600) -> str:
    """§SPEC-021/032：map 源判定基线的 prepare（薄适配器）——阶梯本体
    已收口 `map_contract.refresh`（D1：create/increment/full 决策、锁内
    复检、装填后校验单源）；本适配器只返回可用 map 路径。"""
    from ..attrmap.map_contract import refresh
    from .map_source import SelectionError as _SelErr

    try:
        refresh(project_root, files, timeout_s=timeout_s)
    except _SelErr as e:
        # F4：装/检阶段的 SelectionError（坏 JSON 等）→ 具名
        # BaselineSourceError（CLI 零 traceback）
        raise BaselineSourceError(str(e)) from e
    # 旧防线保留（与契约装填后校验同向——verify 具名口径沿用）
    return _verify_prepared(project_root, files)


def _verify_prepared(project_root: str, files: list[str]) -> str:
    """续新后一致性复检：失配即具名 fail-loud（不静默进入 run）。"""
    from .map_source import load_map, map_path

    path = map_path(Path(project_root).resolve())
    if not path:
        raise BaselineSourceError(
            "prepare renewal produced no map at the default path")
    try:
        doc = load_map(path)
        _assert_fresh(project_root, doc, files)
    except Exception as e:
        # 异常类型分类（MutationSelectionError 等）在此无差异披露——
        # 两路同文，收敛为单一具名出口（疑似未完成的分类意图，已登记
        # 交 Leader 复核）。
        raise BaselineSourceError(
            f"prepare renewal still inconsistent: {e}") from e
    states = doc.get("arms_state") or {}
    if not states or all(st.get("state") not in ("valid", "disabled")
                         for st in states.values()):
        raise BaselineSourceError(
            "prepare renewal produced a map without a valid arm")
    return path
