"""mutation coverage 前置过滤执行链（SEE-1771 H2 按真实消费域归位）。

apply_coverage_prefilter 的唯一生产消费方是 mutation（planner/executor
共用），其解析链（/2 投影 store → live 现场投影）与 mutation 的语句折叠
（sitefold）构成同一条 mutation 专属链路——自顶层基座 coverlink 迁入
本域；coverlink 保留中立投影机器（投影、缓存、身份戳、map 指纹），
不再持有任何业务域出边。

跨域边界（r5）：地图读取只经 attrmap 公共核心接口 ``map_contract.view``；
投影条目读取/校验复用 coverlink 基座原语 ``load_projection_raw``；工具
链新鲜度经中立叶 toolchain_face；map 三态哨兵常量来自 coverlink。
"""
from __future__ import annotations

import sys
from pathlib import Path

from godot_qa_toolkit.attrmap.map_read import view as _mc_view
from godot_qa_toolkit.coverlink import (MAP_PATH_METADATA_INCONSISTENT,
                         MAP_PATH_UNRESOLVED, load_projection_raw,
                         project_coverage_from_map)
from godot_qa_toolkit.timing import binary_kind_tag, project_relative
from godot_qa_toolkit.mutation.sitefold import fold_for_file


def _prefilter_projection_store(
        project_root: str, file_path: str, tests_glob: str,
        binary_kind, identity: "dict | None", pristine: str,
        current_doc: "dict | None" = None,
        ) -> "tuple[set[int] | None, set[int] | None, str | None]":
    """prefilter 解析链 store 层：see1420-coverage/2 派生缓存条目（绑定包
    含映射内容/执行证据指纹，与当前映射全匹配才可用；A05：单次读取同时
    取 covered 与 instrumentable）。返回 (covered, instrumentable, 原因)；
    covered 非 None 而 instrumentable 为 None = 条目有效但 face 缺失
    （消费侧按 instrumentable_face_missing 披露，不过滤）。"""
    raw, why = load_projection_raw(
        project_root, file_path, tests_glob, binary_kind, identity,
        current_recipe_pristine=pristine, current_doc=current_doc)
    if raw is None:
        return None, None, why
    lines = raw.get("covered_lines")
    if not isinstance(lines, list):
        return None, None, "coverage cache malformed (covered_lines missing)"
    cov = {int(l) for l in lines if isinstance(l, (int, float))}
    inst = {int(l) for l in raw.get("instrumentable_lines") or []
            if isinstance(l, (int, float))}
    if not inst:
        return cov, None, "instrumentable face unavailable"
    return cov, inst, None


def _prefilter_live_projection(
        project_root: str, file_path: str, tests_glob: str,
        scripts: "list[str] | set[str] | None", binary_kind,
        identity: "dict | None", pristine: str, *,
        doc: "dict | None", map_path: "str | None",
        ) -> "tuple[set[int] | None, set[int] | None, str | None]":
    """prefilter 解析链 live 层：新鲜行级主真值映射现场投影（scripts =
    本次 tests_glob 承载的测试脚本集；零第二次插桩/零 GUT），落盘为 /2
    条目供后续复用。doc/map_path 由调用方传入 selection 已解析的映射
    （A06：本层不重猜默认路径），与 store 层共享同一次加载（A05）。
    返回 (covered, instrumentable, 失败原因)。"""
    if not map_path:
        return None, None, "no attribution map for live projection"
    if doc is None:
        return None, None, "attribution map unusable for live projection"
    if not scripts:
        return None, None, "selection scripts unknown for live projection"
    doc_cov, doc_reason = project_coverage_from_map(
        project_root, doc, file_path, scripts, tests_glob,
        binary_kind=binary_kind, identity=identity,
        current_recipe_pristine=pristine)
    if doc_cov is None:
        return None, None, doc_reason
    rel = project_relative(str(Path(project_root).resolve()),
                           str(Path(file_path).resolve()))
    doc_inst = doc.get("instrumentable_lines", {}).get(rel)
    if isinstance(doc_inst, list) and doc_inst:
        return doc_cov, {int(l) for l in doc_inst}, None
    return None, None, "map lacks instrumentable surface"

def apply_coverage_prefilter(executed, file_path, project_root, tests_glob,
                             tests_scripts, binary_kind, identity,
                             reuse_coverage, disclosures,
                             map_path=MAP_PATH_UNRESOLVED):
    """A07（SEE-1594 S3）：mutation coverage 前置过滤的**单一应用 helper**
    （planner/executor 共用，禁止复制后再分叉）。

    语义单点：reuse 关断即全量；解析链经 resolve_coverage_for_prefilter；
    miss = stderr 告警 + 不过滤（宁多跑不假阴性），disclosures 只在提供时
    写入；D3 锚 = uncovered ∈ instrumentable ∧ ∉ covered——不可插桩行上的
    位点留在执行面。返回 (uncovered, pool)。"""
    if not reuse_coverage:
        return [], executed
    cov, inst, reason, source = resolve_coverage_for_prefilter(
        project_root, file_path, tests_glob, scripts=tests_scripts,
        binary_kind=binary_kind, identity=identity, map_path=map_path)
    if cov is None or inst is None:
        print(f"mutation: coverage store miss ({reason}) for {file_path} "
              f"— running unfiltered", file=sys.stderr)
        if disclosures is not None:
            disclosures["coverage_prefilter"] = source or "store_miss"
        return [], executed
    if disclosures is not None:
        disclosures["coverage_prefilter"] = source
    # SEE-1691 §SPEC-001：cov/inst 的键是语句起始行（块入口探针展开）——
    # 续行位点按折叠行对账；不可归属行保持恒等（D3 锚：留在执行面）。
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, _unattributed = fold_for_file(
        project_root, project_relative(project_root, file_path),
        [m.line for m in executed])

    def _fl(m):
        return folded.get(m.line, m.line)
    uncovered = [m for m in executed
                 if _fl(m) not in cov and _fl(m) in inst]
    pool = [m for m in executed
            if _fl(m) in cov or _fl(m) not in inst]
    return uncovered, pool


def prefilter_resolve_map(project_root, map_path, reasons) -> tuple:
    """map_path 三态解析（A06/S2.1）：未传哨兵 → 默认解析；显式 None →
    显式跳过并披露（绝不重猜默认 map）；路径 → 原样消费。返回 (resolved,
    doc_or_None)。两层共享同一次映射加载（A05 合并读取）。

    C3-R19（P3/要点③）：doc 一律取自契约视图、视图只取一次——已解析
    路径的裸装载（read_doc_at）退役（它把文件路径当项目根裸装载，任何
    路径都抛 BaselineSourceError；地图唯一、位置由代码决定，selection
    链的路径即契约默认位置）。"""
    from godot_qa_toolkit.map_error_types import MapContractError

    root = str(Path(project_root).resolve())
    doc: dict | None = None
    resolved: "str | None" = None
    if map_path is MAP_PATH_METADATA_INCONSISTENT:
        resolved = None
        reasons.append("selection metadata inconsistent: source="
                       "runtime_mapping without resolved map path — "
                       "map-derived coverage prefilter skipped")
    elif map_path is MAP_PATH_UNRESOLVED or map_path:
        try:
            v = _mc_view(root)
            doc = v.doc
            resolved = v.map_path if map_path is MAP_PATH_UNRESOLVED \
                else map_path
        except MapContractError as e:  # noqa: BLE001 — 不可用即下沉披露
            resolved = None if map_path is MAP_PATH_UNRESOLVED else map_path
            reasons.append(
                f"no attribution map for projection: {e}"
                if map_path is MAP_PATH_UNRESOLVED
                else f"attribution map unusable: {e}")
    else:
        resolved = None
        reasons.append("selection resolved no attribution map (explicit "
                       "--tests override) — map-derived coverage prefilter "
                       "skipped")
    return resolved, doc

def resolve_coverage_for_prefilter(
        project_root: str, file_path: str, tests_glob: str | None,
        scripts: "list[str] | set[str] | None" = None,
        binary_kind=None, identity: dict | None = None,
        map_path: "str | None | object" = MAP_PATH_UNRESOLVED,
        ) -> tuple[set[int] | None, set[int] | None, str | None, str | None]:
    """mutation prefilter 统一解析链（SEE-1587 消费面单一出处）。

    1. `projection_store`——`see1420-coverage/2` 派生缓存；
    2. `projection_live`——新鲜行级主真值映射现场投影（零二次插桩/零 GUT），
       落盘为 /2 条目供后续复用。任一层失败都继续下沉，失败原因逐层保留；
       全部不可用 → (None, None, 原因, state)，调用方回退不过滤（宁多跑
       不假过滤）。旧 `/1` 手动 store 已退役（A04）。"""
    if tests_glob is None:
        return None, None, "no tests_glob (full-face audit)", "store_miss"

    reasons: list[str] = []
    resolved, doc = prefilter_resolve_map(project_root, map_path, reasons)
    from godot_qa_toolkit.toolchain_face import fresh_recipe_hash as _fresh_recipe_hash
    pristine = _fresh_recipe_hash(project_root)
    proj_cov, proj_inst, proj_why = _prefilter_projection_store(
        project_root, file_path, tests_glob, binary_kind, identity, pristine,
        current_doc=doc)
    if proj_cov is not None and proj_inst is not None:
        return proj_cov, proj_inst, None, "projection_store"
    if proj_why:
        reasons.append(f"projection store: {proj_why}")
    live_cov, live_inst, live_why = _prefilter_live_projection(
        project_root, file_path, tests_glob, scripts, binary_kind, identity,
        pristine, doc=doc, map_path=resolved)
    if live_cov is not None:
        return live_cov, live_inst, None, "projection_live"
    if live_why:
        reasons.append(f"live projection: {live_why}")
    saw_cov = proj_cov is not None
    state = "instrumentable_face_missing" if saw_cov else "store_miss"
    return None, None, "; ".join(reasons) or "coverage unavailable", state
