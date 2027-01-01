"""SEE-1594 BTIDY（零行为拆分）：test-attribution/6 行级归属产物构建——
行事实/派生视图/臂级 payload/映射构建/产物与报告节。自 orchestrator.py
原行段物理迁移；`_derive_views_from_line_facts`、`_attribution_payload`、
`build_attribution_map`、`_attribution_section` 按阶段分解为 ≤50 行函数，
逻辑逐语句等价。"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.measurement.shadowio import _read_attr_merged, _read_registries

# SEE-1587：行级主真值 schema——行事实（per-test covered line sets）是唯一
# 主数据，file/function 视图退为派生投影；旧产物 fail-loud 拒绝（无兼容
# 别名，消费方 load 即报 schema 不符）。SEE-1631：/7——gherkin 臂归属
# 接入，新增 `gherkin://feature/...` 身份形态与 feature/scenario 反查视图。
from godot_qa_toolkit.map_facts import ATTRIBUTION_SCHEMA  # 唯一定义 map_facts（H2）
# SEE-1631：gherkin 身份规范形态（稳定、无 per-run token；feature 与
# scenario 两级身份均可反查行事实）。生成脚本路径（含 run token）只在
# 运行期注册表出现，收集期经 identity rewrite 映射为规范形态。
from godot_qa_toolkit.map_facts import GHERKIN_IDENTITY_PREFIX

from godot_qa_toolkit.measurement.attribution_map import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _GHERKIN_GENERATED_ANCHOR,
    _UNATTR_PHASES,
    _attribution_counts_head,
    _attribution_lane_block,
    _attribution_payload,
    _attribution_view_block,
    _derive_views_from_line_facts,
    _file_lane_slots,
    _file_unattributed,
    _fn_probe_line_facts,
    _fns_from_lines,
    _fns_view_from_lines,
    _gherkin_identity_rewrite,
    _gherkin_views,
    _hit_rate,
    _hotspot_report,
    _invert_files_view,
    _is_unmapped_gherkin,
    _line_facts_views,
    _line_pair_counts,
    _phase_lane_report,
    _probe_surface_lines,
    _rewrite_ident,
    _tests_face_map,
    build_attribution_map,
    gherkin_feature_of,
)
from godot_qa_toolkit.measurement.attribution_verdict import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    _emit_collided,
    _emit_unambiguous,
    _test_verdict_table,
    _verdict_build_table,
    _verdict_collect_arm,
    _verdict_collect_gherkin_arm,
    _verdict_collect_gut_arm,
    _verdict_emit_reds,
    _verdict_ident_key,
    _verdict_identity_collisions,
    _verdict_is_gherkin,
    _verdict_match_candidate,
    _verdict_norm_gherkin,
    _verdict_red_scripts,
    _verdict_universe_by_key,
)
# 归属形态探针文本版本：插桩文本任何变化都要 bump，否则 prep 缓存会复用
# 旧模板（缓存键含 algo 但不含探针文本本身）。SEE-1587：归属粒度进 algo
# 键——全量与增量必须共用同一粒度键，fn 级旧条目（attr/6）与新 hit 级
# 条目（attr-line/1）绝不互相命中（SEE-1585 原型教训：同一键下两种形态
# 静默共存会让行集退化为函数入口行）。
ATTRIBUTION_ALGO_TAG = "attr-line/1"
# 归属身份的规范形态（映射键），产物与报告同源
_ATTRIBUTION_IDENTITY = "res://script::test_name"
# 报告 test_attribution 节从逐臂映射里抽出的汇总键（映射正文留在产物）
_ATTRIBUTION_SUMMARY_KEYS = (
    "tests", "scripts", "files", "pairs", "script_pairs", "function_pairs",
    "line_pairs", "script_line_pairs",
    "attributed_hit_events", "script_hit_events", "unattributed_hit_events",
    "lanes", "unattributed_phases", "unattributed_hotspots",
    "attributed_rate", "script_rate", "unattributed_rate",
    "files_with_unattributed", "unmapped_count", "unmapped_script_count")























































def _assemble_arm_state(baseline_state: "dict | None", *,
                        invalid_reason: "str | None" = None,
                        leg_evidence: "dict | None" = None,
                        whole_arm: bool = False,
                        excluded_tests: "list | None" = None,
                        pairs: "int | None" = None) -> dict:
    """臂状态块单源装配表（§SPEC-048：两臂同一张表；I1：出场即 9 键，
    全量与增量共用）。档位：

    - invalid：9 键定值（与全量 `_gherkin_error_result` 经 `_arms_state`
      的 invalid 臂逐键相同，只有原因文案不同，C-3）；
    - 整臂替换（whole_arm）：valid，证据键本轮现算；`partial` /
      `excluded_tests` 按本轮分片排除取值；
    - 部分合并 / 纯继承：继承 `baseline_state`（缺键补 None，§5.1），
      `pairs` 按合并后行事实重算；`excluded_tests` 非空时承载按名排除
      披露（GUT 腿超时排除，§SPEC-047）。
    """
    if invalid_reason is not None:
        return {"state": "invalid", "invalid_reason": invalid_reason,
                "invalid_evidence": None, "partial": False,
                "excluded_tests": [], "bundles": 0, "pairs": 0,
                "probes_fired": 0, "vacuous": False}
    if whole_arm:
        ex = excluded_tests if excluded_tests is not None else []
        ev = leg_evidence or {}
        return {"state": "valid", "invalid_reason": None,
                "invalid_evidence": None,
                "partial": bool(ex),
                "excluded_tests": ex,
                "bundles": int(ev.get("bundles") or 0),
                "pairs": int(pairs or 0),
                "probes_fired": int(ev.get("probes_fired") or 0),
                "vacuous": bool(ev.get("vacuous"))}
    base = dict(baseline_state or {})
    base.setdefault("state", "valid")
    for k in ("invalid_reason", "invalid_evidence", "partial",
              "excluded_tests", "bundles", "probes_fired", "vacuous"):
        base.setdefault(k, None)
    if pairs is not None:
        base["pairs"] = int(pairs)
    if excluded_tests:
        base["partial"] = True
        base["excluded_tests"] = list(excluded_tests)
    return base


def _assemble_gherkin_arm_state(baseline: dict,
                                carried_gherkin: "dict | None",
                                *, invalid_reason: "str | None" = None,
                                leg_evidence: "dict | None" = None,
                                whole_arm: bool = False,
                                excluded_tests: "list | None" = None) -> dict:
    """gherkin 臂装配（§SPEC-048 通用表 `_assemble_arm_state` 的 gherkin
    入口；基线状态取 `arms_state.gherkin`，pairs 按合并后行事实）。"""
    return _assemble_arm_state(
        (baseline.get("arms_state") or {}).get("gherkin"),
        invalid_reason=invalid_reason, leg_evidence=leg_evidence,
        whole_arm=whole_arm, excluded_tests=excluded_tests,
        pairs=(int(carried_gherkin.get("pairs") or 0)
               if carried_gherkin else None))


def _gherkin_state_from_arm(arm: dict, _sent) -> dict:
    """gherkin **valid** 臂经 `_assemble_gherkin_arm_state` 装配（L-E：
    全量 valid 臂与增量侧同一装配单源）。invalid 臂不走此函数——T-1
    （§SPEC-044 形态矩阵 ③④⑤）：invalid 档的定值会清掉臂上的真实
    证据（`invalid_evidence` / partial / excluded_tests / 计数），与
    `1efdada` 输出不同；invalid 臂保持原内联块（`_generic_state_from_
    arm`），其与 `_gherkin_error_result` 形态逐键相同由
    `test_spec044_3` / `test_spec044_c3_*` 常驻钉住。"""
    sentinels = [_sent(b) for b in (arm.get("bundles_data")
                                    or {}).values()]
    attribution = arm.get("attribution") or {}
    return _assemble_gherkin_arm_state(
        {},
        whole_arm=True,
        leg_evidence={"bundles": arm.get("bundles"),
                      "probes_fired": sum(
                          int((s or {}).get("probes_fired") or 0)
                          for s in sentinels),
                      "vacuous": bool(sentinels) and all(
                          bool((s or {}).get("vacuous"))
                          for s in sentinels)},
        excluded_tests=arm.get("excluded_tests") or [],
        carried_gherkin={"pairs": sum(
            len(v) for v in
            (attribution.get("test_to_files") or {}).values())})


def _generic_state_from_arm(arm: dict, _sent) -> dict:
    """非 valid 臂（invalid / disabled 占位臂 / gut_full）的原内联装配块
    （SEE-1587 D3 逐字节形态；tidy-R8b/T-1 起 gherkin invalid 臂恢复
    走此块——输出与 `1efdada` 逐字节相同）。"""
    attribution = arm.get("attribution") or {}
    bundles_data = arm.get("bundles_data") or {}
    sentinels = [_sent(b) for b in bundles_data.values()]
    probes_fired = sum(int((s or {}).get("probes_fired") or 0)
                       for s in sentinels)
    vacuous = bool(sentinels) and all(
        bool((s or {}).get("vacuous")) for s in sentinels)
    return {
        "state": arm.get("state"),
        "invalid_reason": arm.get("invalid_reason"),
        "invalid_evidence": arm.get("invalid_evidence"),
        # §SPEC-TIMEOUT-ADAPT：partial + excluded_tests（按名排除，
        # reason=shard_timeout/explicit_partial_continue）
        "partial": bool(arm.get("excluded_tests")),
        "excluded_tests": arm.get("excluded_tests") or [],
        "bundles": int(arm.get("bundles") or 0),
        "pairs": sum(len(v) for v in
                     (attribution.get("test_to_files") or {}).values()),
        "probes_fired": probes_fired,
        "vacuous": vacuous,
    }


def _arms_state(arms: tuple[dict, ...]) -> dict:
    """臂有效性（失效臂的空映射不得被消费方当真值，fail-loud 于消费侧）。

    SEE-1587 D3（QA 回归）：除 state/bundles/pairs 外落盘**执行完整性
    证据**——`probes_fired`（本臂全部 bundle 的探针点火总数）与 `vacuous`
    （全体 bundle 零可执行行）。消费侧据此区分：
    - 零测试/探针未点火且非 vacuous → 不是有效测量（fail-loud）；
    - 合法空面（确有测试执行/探针点火，但无归属边）→ 仍可用。
    缺省字段（旧产物）= 无法证明测过 → 消费侧 fail-loud（不假新鲜）。
    gherkin **valid** 臂经 `_assemble_gherkin_arm_state` 装配（L-E：与
    增量侧同一装配单源）；invalid / disabled 臂保持原内联块（T-1/
    §SPEC-044：输出与 `1efdada` 逐字节相同，形态矩阵
    `test_see1654_arms_state_shapes_see1654.py` 常驻钉）。"""
    def _sent(bundle: dict) -> dict:
        # coverage-evidence/2 的哨兵嵌在 sentinels 下；顶层键形态留兜底
        # （直接调用方/测试可能给扁平 bundle）。
        return (bundle or {}).get("sentinels") or bundle or {}

    out: dict[str, dict] = {}
    for arm in arms:
        if arm.get("arm") == "gherkin" and arm.get("state") == "valid":
            out["gherkin"] = _gherkin_state_from_arm(arm, _sent)
            continue
        out[arm["arm"]] = _generic_state_from_arm(arm, _sent)
    return out
































def _instrumentable_lines_from_prepared(prepared: dict) -> dict[str, list[int]]:
    """每目标文件的探针面（可插桩行全集）：块入口 probe_lines 经 block_map
    展开为全部块内语句起始行。Coverage Store 投影的合法跳过锚来源。"""
    out: dict[str, list[int]] = {}
    for rel, item in (prepared or {}).items():
        out[rel] = _probe_surface_lines(item.get("probe_lines") or [],
                                        item.get("block_map") or {})
    return out


def _production_content_fingerprint(root: Path) -> "dict[str, str]":
    """生产内容类文件指纹（rel→sha256；§SPEC-029 表 #5/#6）。

    生产 `.gd` 之外的场景/资源/数据文本与生产 `.gd` 同类——内容变更、
    新增、删除都判过期；二进制资产与引擎边车不纳入（表 #7）。"""
    import hashlib

    from godot_qa_toolkit.measurement.classify import production_content_files

    out: dict[str, str] = {}
    for rel in production_content_files(root):
        p = Path(root) / rel
        try:
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
    return out


def _attribution_artifact(recipe_hash: str, recipe_pristine_hash: str | None,
                          project_root: Path, causal_meta: dict,
                          file_sha256: "dict[str, str] | None",
                          target_files: "list[str] | None",
                          tests_face: "dict[str, str] | None",
                          arms: tuple[dict, ...], arms_attr: dict,
                          notes: list[str],
                          instrumentable_lines: "dict[str, list[int]] | None" = None,
                          baseline_meta: "dict | None" = None,
                          feature_sha256: "dict | None" = None,
                          preflight_meta: "dict | None" = None) -> dict:
    """归属产物正文：行级主真值 + 派生视图 + 臂有效性 + 新鲜绑定
    （recipe/文件/测试面）+ 探针面（可插桩行全集）。

    baseline_meta：本构建生效的基线失败集披露（§SPEC-060a——显式提供或
    懒获取的方式/对数/内容哈希/耗时）；无基线构建（绿臂零额外 GUT）为
    None，键不出场。增量刷新经 increment 产物携带（消费者不读不改语义）。"""
    # F-22（§SPEC-015）：判定表与碰撞披露只从有效臂派生——无效臂的行
    # 不得出场（`arms_state` 仍保留其 invalid 块，那是有效性披露）
    edge_arms = tuple(a for a in arms if a.get("state") != "invalid")
    doc = {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": recipe_hash,
        # SEE-1581：pristine recipe hash（注入 toolchain 之前）——消费方
        # 新鲜判据用它做零 godot 依赖的现算对照
        "recipe_hash_pristine": recipe_pristine_hash,
        # C3-R28（D4）：建图时事实——build_recipe 成功是建图前置条件，
        # 本文件在场即证明建图时配置面可构建；新鲜度对账据此区分「建图
        # 时可构建、现在不可构建」（具名过期）与「建图时即不可构建」
        # （合成夹具形态，跳过 pristine 对账保持现状）。增量产物沿基线
        # 继承同一事实。
        "recipe_buildable": True,
        "project_root": str(project_root),
        "identity": _ATTRIBUTION_IDENTITY,
        "causal": causal_meta,
        # SEE-1581：文件级新鲜绑定（mutation 真值选面的 file hash 判据）
        "file_sha256": dict(file_sha256 or {}),
        # §SPEC-029 表 #5/#6：生产**内容类**文件（场景/资源/数据文本）
        # 的内容指纹——建图不插桩它们，但内容变更/新增/删除必须判过期
        # （与生产 .gd 同一套 prod_changed/new/removed 逻辑）
        "production_content_sha256": _production_content_fingerprint(
            project_root),
        "target_files": list(target_files or []),
        # C3-R15/R16（定案 4/§SPEC-016）：feature 内容指纹随产物直建
        # 落盘（不在落盘后二次改写）；status/增量的 feature 失效面对账源。
        "feature_sha256": dict(feature_sha256 or {}),
        # 测试面内容绑定：测试脚本内容变化同样使映射过期（recipe 不含
        # 测试内容；覆盖边却依赖它）
        "tests_face": dict(tests_face or {}),
        # SEE-1587：每文件可插桩行全集（行级主真值的测量宇宙；Coverage
        # Store 投影的 instrumentable 锚直接取自此处）
        "instrumentable_lines": dict(instrumentable_lines or {}),
        "arms": arms_attr,
        "arms_state": _arms_state(arms),
        # SEE-1631 §SPEC-020：逐测试 verdict 表（mutation 判定原图）
        "test_verdicts": _test_verdict_table(edge_arms),
        # §SPEC-030：同名碰撞/空 script 红键具名披露（空列表常态键在场）
        "identity_collisions": _verdict_identity_collisions(edge_arms),
        "notes": notes,
    }
    if baseline_meta is not None:
        doc["baseline_failures_meta"] = baseline_meta
    # §SPEC-PREFLIGHT×PLANFIRST：基线预检产物（status=partial 时
    # excluded_tests 具名在 meta 内）——映射消费者直读「按名排除」事实
    if preflight_meta is not None:
        doc["baseline_preflight"] = preflight_meta
    return doc

# §SPEC-083：报告节固定 notes（causal 追加项运行时按开关拼接）
_ATTRIBUTION_NOTES = (
    "lanes: test = hits inside a GUT test window (start_test..end_test); "
    "script (R1) = hits between start_script and end_script outside any "
    "test window (before_all/after_all, inter-test execution); "
    "unattributed is subdivided into named phase buckets (方向③): "
    "bootstrap = before the first start_script, script_gap = between "
    "scripts, shutdown = after GUT end_run, other = defensive fallback",
    "SEE-1587 line-primary: every block-entry probe carries the "
    "attribution block (hit-level edges over the full probe surface); "
    "per-test/per-script covered line sets are the primary truth "
    "(test_to_lines / script_to_lines / line_to_tests), and file/"
    "function views are derived projections from line facts plus the "
    "source registry; lane event counts are all-probe events (not "
    "comparable to the old fn-entry counts)",
    "SEE-1631: both arms carry attribution (two-arm semantics restored "
    "from SEE-1581 §SPEC-083); the gherkin arm rewrites its generated "
    "suite identities to stable feature/scenario identities "
    "(gherkin://feature/<key>::<test_name>) at collection time, with "
    "feature_to_lines / line_to_features / gherkin_scenarios views for "
    "reverse lookup; unmapped generated identities are kept raw and "
    "counted in gherkin_unmapped_identities (never guessed away)",
    "every hit event is counted in exactly one lane/phase; rates use the "
    "three-lane sum as denominator — no hit is silently assigned",
    "unattributed_hotspots rank probe sites by unattributed hit events "
    "with line and function_id resolution",
    "this is a snapshot of one run bound to recipe_hash; code/"
    "test changes make it stale — rebuild periodically",
    "diagnostic evidence only — certification stays full-face "
    "(not_certified, exploratory)",
)


def _attribution_causal_meta(causal: bool,
                             causal_sites: "list[dict] | None") -> dict:
    """causal (R2) 元数据与追加 note（关闭时 enabled=False、零站点）。"""
    sites = causal_sites or []
    meta = {
        "enabled": bool(causal),
        "files_rewritten": len(sites),
        "sites_rewritten": sum(int(s["sites"]) for s in sites),
        "by_file": sites,
    }
    return meta


def _attribution_write_artifact(artifact: dict,
                                attribution_out: str | None) -> str | None:
    """产物落盘（attribution_out 非空时）；返回披露路径。落盘失败
    （目标是目录 / 父路径是普通文件 / 父不可写）转 MeasurementError
    ——SEE-1666 §SPEC-007（QA 复验扩圈）：该产物写于整轮测量之后、
    报告落盘之前，失败必须具名，不裸 OSError。符号链接按基点行为
    跟随写出（Atlas 复核 R5：非裸抛形态，不在收口范围）。"""
    if not attribution_out:
        return None
    from godot_qa_toolkit.measurement.errors import MeasurementError

    out_p = Path(attribution_out)
    try:
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(
            json.dumps(artifact, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except OSError as e:
        raise MeasurementError(
            f"attribution artifact write failed: {out_p}: {e}") from e
    return str(out_p)


def _arms_attr_raw(arms: tuple[dict, ...]) -> dict:
    """臂记录 → 原始归属边 map（``_attribution_section`` 的臂面拆分，
    radon 棘轮面；SEE-1738 tidy）。

    F-22（§SPEC-015）：无效臂的归属边不出场——跑过但被判 invalid 的
    臂与增量侧同形（arms 块缺席、判定行不出场、arms_state 保留 invalid
    块与具名原因）。"""
    return {arm["arm"]: arm.get("attribution")
            for arm in arms
            if arm.get("attribution") is not None
            and arm.get("state") != "invalid"}


def _attribution_section(enabled: bool, arms: tuple[dict, ...],
                         recipe_hash: str, project_root: Path,
                         attribution_out: str | None,
                         causal: bool = False,
                         causal_sites: "list[dict] | None" = None,
                         file_sha256: "dict[str, str] | None" = None,
                         target_files: "list[str] | None" = None,
                         recipe_pristine_hash: str | None = None,
                         tests_face: "dict[str, str] | None" = None,
                         feature_sha256: "dict | None" = None,
                         prepared: "dict[str, dict] | None" = None,
                         baseline_meta: "dict | None" = None,
                       preflight_meta: "dict | None" = None) -> dict:
    """§SPEC-083：measurement 报告的 test_attribution 节（归属产物在
    attribution_out 非空时落盘，与报告共用同一 notes 列表）。

    默认关闭返回空 dict——报告形状零变化。"""
    if not enabled:
        return {}
    notes = list(_ATTRIBUTION_NOTES)
    if causal:
        notes.append(
            "causal (R2): call_deferred/create_timer creation sites inside "
            "instrumented files are wrapped so callbacks run under the "
            "creator's context; deferred callbacks triggered from engine "
            "internals, uninstrumented code/addons, or after shutdown remain "
            "unattributed — coverage is bounded by those call sites only")
    causal_meta = _attribution_causal_meta(causal, causal_sites)
    # F-22（§SPEC-015）：无效臂的归属边不出场（Tidy 拆分面保留）。
    arms_attr = _arms_attr_raw(arms)
    artifact = _attribution_artifact(
        recipe_hash, recipe_pristine_hash, project_root, causal_meta,
        file_sha256, target_files, tests_face, arms, arms_attr, notes,
        instrumentable_lines=_instrumentable_lines_from_prepared(prepared),
        baseline_meta=baseline_meta,
        feature_sha256=feature_sha256,
        preflight_meta=preflight_meta)
    artifact_path = _attribution_write_artifact(artifact, attribution_out)
    return {"test_attribution": {
        "schema_version": ATTRIBUTION_SCHEMA,
        "enabled": True,
        "artifact": artifact_path,
        "file_sha256_count": len(file_sha256 or {}),
        "identity": _ATTRIBUTION_IDENTITY,
        "causal": causal_meta,
        "arms": {
            name: {k: amap.get(k) for k in _ATTRIBUTION_SUMMARY_KEYS}
            for name, amap in arms_attr.items()},
        "notes": notes,
    }}


def _fid_by_line_from_registry(registry: dict) -> dict[int, str]:
    """函数行区间 → fid（首个声明占据该行的函数胜出，与热点口径一致）。"""
    fid_by_line: dict[int, str] = {}
    for entry in (registry or {}).get("entries") or []:
        start = entry.get("start_line")
        end = entry.get("end_line")
        if isinstance(start, int) and isinstance(end, int):
            for line in range(start, end + 1):
                fid_by_line.setdefault(line, entry["fid"])
    return fid_by_line


def _collect_attribution(enabled: bool, root: Path, run_uuid: str, arm: str,
                         sink_by_rel, xdg_homes: list[str],
                         prepared: "dict[str, dict] | None" = None,
                         identity_rewrite: "dict | None" = None
                         ) -> dict | None:
    """§SPEC-083：xdg 清理前读回归属证据与注册表，聚合成臂级映射；
    开关关闭时不读任何 sink、返回 None。prepared 提供探针 manifest、
    func-registry 与块映射（行事实展开与派生视图的输入）。SEE-1631：
    gherkin 臂经 identity_rewrite 把生成身份改写为稳定规范形态。"""
    if not enabled:
        return None
    attr_by_rel = {
        rel: _read_attr_merged(root, run_uuid, rel, xdg_homes)
        for rel in sink_by_rel}
    registries = _read_registries(root, run_uuid, xdg_homes)
    probe_lines_by_rel: dict[str, list[int]] = {}
    block_map_by_rel: dict[str, dict] = {}
    fid_by_line_by_rel: dict[str, dict[int, str]] = {}
    for rel, item in (prepared or {}).items():
        probe_lines_by_rel[rel] = list(item.get("probe_lines") or [])
        block_map_by_rel[rel] = dict(item.get("block_map") or {})
        fid_by_line_by_rel[rel] = _fid_by_line_from_registry(
            item.get("registry") or {})
    return build_attribution_map(arm, attr_by_rel, registries,
                                 probe_lines_by_rel=probe_lines_by_rel,
                                 block_map_by_rel=block_map_by_rel,
                                 fid_by_line_by_rel=fid_by_line_by_rel,
                                 identity_rewrite=identity_rewrite)
