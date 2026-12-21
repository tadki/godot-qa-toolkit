"""SEE-1581 — mutation 选面（A09 后静态归属零消费者）。

合同（Owner 2026-11-14 拍板 + ④ 实测数据）：

- **映射来源**：attrmap 归属地图域的产物（行级主真值），位置由代码决定
  （定案 20：项目唯一一份 map 在默认位置）；
- **新鲜判据**：产物 `report_recipe_hash` 与本树现值一致（含 toolchain 注入
  口径）+ **目标文件 sha256 与产物 `file_sha256` 绑定一致**；任一不满足 →
  不可用 → fail-loud（`MutationSelectionError`，Owner 定稿：取消自动全脸；
  全脸仅显式 `--select full` 审计开关）；
- **选面**：file → 测试脚本集（test 车道 ∪ script 车道）→ 选择目录
  （`.gqt-attr-select/<sel-id>/`）内的 `extends` 包装脚本——`tests_glob`
  仍是单一 res:// 目录，下游 resume/coverage/worker 零分叉；
- **零引用短路**：新鲜映射且集合为空 → 短路（`zero_ref=True`，来源
  `runtime_mapping`）；无映射/过期 → 严格模式 fail-loud 拒跑；
- **kill 证书归属**：`RuntimeOwnership` 以映射身份（`script.gd::test`）解析
  killer 脚本；无新鲜映射 → 不产出证书（fail-safe 只偏向重跑），不混用静态
  索引。
- **只读结构保证（SEE-1771 r5 §SPEC-002）**：本模块只消费地图公开接口，
  建图/续新执行链在 attrmap（refresh 阶梯）；本文件的 run 时续新链是
  休眠残留，由后续提交删除。
"""

from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

from ..attrmap.map_build import _auto_increment, _regenerate
from ..attrmap.map_source import (
    MutationSelectionError,
    SelectionError,
    _tests_face_drift,
    arms_valid,
    gherkin_disclosure as _gherkin_disclosure,
    load_map,
    map_path,
    mode,
    sha256_maybe as _sha256,
    test_scripts_by_name as _test_scripts_by_name,
    tests_for_target as _tests_for_target,
)
from .truth_lines import (
    RuntimeOwnership,
    _line_script_sets,
    _resolve_script_paths,
    materialize_selection,
    ownership_for,  # noqa: F401 — runner 经本模块取用（选面域）
    parse_lines_spec,  # noqa: F401 — cli_mutation_run 经此引用（选面域入口）
)


def _evaluate(root: str, rel: str, doc: dict) -> dict:
    """单次新鲜性判定 → {ok, reason, scripts, ambiguous, mapping}。

    §SPEC-029（Leader 复核修正）：谓词单一实现——共享
    `verdict_source.assert_map_fresh`（recipe pristine/project_face/
    工具链 + file_sha256 全集 + tests_face + 宇宙新增生产检出），本处
    只保留"该文件在宇宙内且已绑定"的结构门与选面产出。"""
    mapping = {"path": None, "file_sha256_bound": False,
               "recipe_hash_ok": False, "arms_valid": arms_valid(
                   doc.get("arms_state") or {})}
    want_hash = (doc.get("file_sha256") or {}).get(rel)
    have_hash = _sha256(Path(root) / rel)
    mapping["file_sha256_bound"] = bool(want_hash) and want_hash == have_hash
    if not mapping["arms_valid"]:
        return {"ok": False, "reason": "measurement_invalid",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    if not mapping["file_sha256_bound"]:
        return {"ok": False, "reason": "file_binding_missing_or_stale",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    from ..attrmap.verdict_source import BaselineSourceError, assert_map_fresh

    try:
        assert_map_fresh(root, doc, [rel])
    except BaselineSourceError as e:
        mapping["freshness_reason"] = str(e)
        # 既有 granular reason 契约名保持稳定（调度/契约测试单源）——
        # 共享谓词消息 → 首因 reason 映射
        msg = str(e)
        if "tests_face drift" in msg:
            reason = "tests_face_drift"
        elif "recipe_hash_pristine stale" in msg:
            reason = "recipe_hash_stale"
        elif "unbuildable" in msg:
            # C3-R28（D4）：配置面建图时可构建、现在不可构建的 granular
            # reason（选面出口与 status 因素同一标签族——不新鲜原因全部具名）
            reason = "recipe_unbuildable"
        elif "report_recipe_hash drift" in msg:
            # C3-R23（R1）：工具链面漂移的 granular reason（选面出口
            # 与 status 因素同一标签族——不新鲜原因全部具名）
            reason = "report_recipe_hash_drift"
        elif "new universe file" in msg:
            reason = "production_new_file"
        else:
            reason = "file_binding_missing_or_stale"
        return {"ok": False, "reason": reason, "detail": msg,
                "scripts": [], "ambiguous": [], "mapping": mapping}
    scripts, ambiguous = _tests_for_target(root, doc["arms"]["gut_full"], rel)
    return {"ok": True, "reason": "fresh_runtime_mapping",
            "scripts": scripts, "ambiguous": ambiguous, "mapping": mapping,
            "gherkin": _gherkin_disclosure(doc, rel)}


def _finish(base: dict, strict: bool) -> dict:
    """收口：strict 模式下非 runtime_mapping 结果一律 fail-loud。"""
    if strict and base.get("source") != "runtime_mapping":
        raise MutationSelectionError(
            base.get("reason") or "attribution_selection_unavailable",
            _detail_of(base))
    return base


def _detail_of(base: dict) -> str | None:
    mp = base.get("mapping") or {}
    bits = []
    if mp:
        bits.append(f"file_sha256_bound={mp.get('file_sha256_bound')}")
        # §SPEC-029 谓词单一实现：新鲜原因随共享谓词消息具名
        bits.append(f"arms_valid={mp.get('arms_valid')}")
        if mp.get("freshness_reason"):
            bits.append(f"freshness={mp['freshness_reason'][:160]}")
    if base.get("ambiguous_names"):
        bits.append(f"ambiguous={base['ambiguous_names'][:3]}")
    if base.get("universe_guidance"):
        # SEE-1623 M10：universe 缺目标的可操作重建指引随 detail 出信封。
        bits.append(base["universe_guidance"])
    return ", ".join(bits) or None


def _resolve_renew(root, path, doc, rel, timeout_s) -> bool:
    """mode=auto 的映射续新：无 file_sha 基线 → 全量重建；有 → 增量更新
    （tests_face 漂移并集为 changed）。返回是否成功。"""
    if not (doc.get("file_sha256") or {}):
        return _regenerate(root, path, rel, timeout_s=timeout_s)
    drift = _tests_face_drift(root, doc)
    extra = drift["changed"] + drift["removed"]
    renewed, _err = _auto_increment(root, path, doc, rel,
                                    changed_extra=extra,
                                    timeout_s=timeout_s)
    return renewed


def _resolve_materialize(root, base, scripts, strict) -> dict:
    """新鲜映射脚本集 → 选择目录物化（OSError → 具名 reason / strict 抛）。"""
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        base["reason"] = f"selection_materialize_failed:{e}"
        return _finish(base, strict)
    base.update({"source": "runtime_mapping", "tests": scripts,
                 "tests_glob": sel_dir, "reason": "fresh_runtime_mapping"})
    return base


def _resolve_entry_doc(root, path, target_file, base, strict) -> tuple:
    """映射装载与 rel 解析守卫；失败直接返回 (None, finished_base)。"""
    try:
        doc = load_map(path)
    except SelectionError as e:
        base["reason"] = f"map_invalid:{e}"
        return None, _finish(base, strict)
    try:
        rel = _file_rel(root, target_file)
    except ValueError:
        base["reason"] = "target_outside_project"
        return None, _finish(base, strict)
    return (doc, rel), None


def _auto_renew_step(root, path, doc, rel, evaluation, *, auto,
                     renew, timeout_s, base, strict) -> "tuple[dict, dict | None]":
    """过期映射的 auto 续新一步（D2 语义；定案 20 后无显式只读形态）。
    renew=False（dry-run）抑制全部续新——零 GUT；续新成功返回刷新后的
    evaluation，续新后装载失败返回终态 base。"""
    if evaluation["ok"] or not (auto and renew):
        return evaluation, None
    if not _resolve_renew(root, path, doc, rel, timeout_s):
        return evaluation, None
    try:
        renewed = _evaluate(root, rel, load_map(path))
        renewed["mapping"]["path"] = path
        return renewed, None
    except SelectionError as e:
        base["reason"] = f"auto_update_reload_failed:{e}"
        return evaluation, _finish(base, strict)


def _stale_decision_reason(evaluation_reason: str, *, auto: bool) -> str:
    """过期终态 reason 合成：续新已试仍 stale 统一标注 still_stale。"""
    return ("auto_update_still_stale:" if auto else "") + evaluation_reason


def _universe_target_gate(base: dict, evaluation: dict, doc: dict, rel: str,
                          *, auto: bool, project_root: str = "") -> bool:
    """SEE-1623 M10：预存映射 universe 不含目标 → 增量通道无法归类该路径
    （unknown_changed_paths 必失败且白跑一次 gut_full 臂）——零 GUT 具名
    失败，指向包含该目标的重建路径（F5/组8 缺陷收口）。这道门与续新无关：
    run 侧固定不续新（§SPEC-035/S4）后同样生效，否则宇宙外目标会退化为
    误导性的 auto_update_still_stale。

    SEE-1667 R-BUG-7：目标按项目自己的 scope 分类落在生产宇宙之外时
    （测试类/非生产），refresh the map 按构造不可能成功——指引改指
    production universe，不再建议重建。

    命中时写入 base（reason= target_not_in_map_universe + universe_guidance）
    并返回 True（调用方 `_finish(base, strict)` 终止）。"""
    if (auto
            and evaluation.get("reason") == "file_binding_missing_or_stale"
            and (doc.get("file_sha256") or {})
            and rel not in (doc.get("file_sha256") or {})):
        base["reason"] = "target_not_in_map_universe"
        if project_root and _outside_production_universe(project_root, rel):
            base["universe_guidance"] = (
                f"{rel} is outside the project's production scope universe "
                "(tests/non-production per .gqt-scope.json rules / gutconfig "
                "test face) — the attribution map cannot bind it and "
                "refreshing the map will not help; pass an explicit "
                "production .gd target (see `gqt measure scope`)")
        else:
            base["universe_guidance"] = (
                f"the existing attribution map does not bind {rel} — refresh "
                "the map so the target enters its universe (`gqt measure "
                "map-update` rebuilds it in place; the map is unique and its "
                "location is decided by code, §SPEC-036)")
        return True
    return False


def _outside_production_universe(project_root: str, rel: str) -> bool:
    """目标是否在生产宇宙之外（classify.gd_universe；范围规则不可读时
    保守按「宇宙内」处理——保留 refresh 指引，不扩大门的语义）。"""
    from ..measurement.classify import ScopeError, gd_universe
    try:
        universe = set(gd_universe(project_root))
    except ScopeError:
        return False
    return ("res://" + rel) not in universe


def resolve_selection(project_root: str | Path, target_file: str,
                      strict: bool = True,
                      timeout_s: int | None = None,
                      renew: bool = True) -> dict:
    """目标 → 文件级选面决策（严格模式不可用即 fail-loud）。mode=auto：
    映射过期自动增量/重建一次后重判（台账披露）；strict=False 供证书
    归属等只读旁路（返回 full_face 描述，不抛）。renew=False（dry-run）
    抑制全部续新（零 GUT）。语义分驻 `_auto_renew_step` /
    `_stale_decision_reason`（定案 20/21：显式 map 形态已退役）。"""
    root = str(Path(project_root).resolve())
    base = {"source": "full_face", "reason": None, "tests": [],
            "tests_glob": None, "zero_ref": False, "mapping": None,
            "ambiguous_names": []}
    path = map_path(root)
    if path is None:
        base["reason"] = "no_attribution_map"
        return _finish(base, strict)
    loaded, done = _resolve_entry_doc(root, path, target_file, base, strict)
    if done is not None:
        return done
    doc, rel = loaded
    auto = mode() == "auto"
    evaluation = _evaluate(root, rel, doc)
    base["gherkin"] = evaluation.get("gherkin")
    evaluation["mapping"]["path"] = path
    if _universe_target_gate(base, evaluation, doc, rel, auto=auto,
                             project_root=root):
        return _finish(base, strict)
    evaluation, terminal = _auto_renew_step(
        root, path, doc, rel, evaluation, auto=auto,
        renew=renew, timeout_s=timeout_s, base=base, strict=strict)
    if terminal is not None:
        return terminal
    base["mapping"] = evaluation["mapping"]
    if not evaluation["ok"]:
        base["reason"] = _stale_decision_reason(
            evaluation["reason"], auto=auto)
        return _finish(base, strict)
    if evaluation["ambiguous"]:
        # 同名跨脚本 → 身份不可判定：不猜（严格模式 fail-loud）
        base["ambiguous_names"] = evaluation["ambiguous"]
        base["reason"] = "ambiguous_test_names"
        return _finish(base, strict)
    scripts = evaluation["scripts"]
    if not scripts:
        base.update({"source": "runtime_mapping", "zero_ref": True,
                     "reason": "mapping_says_no_tests"})
        return base
    return _resolve_materialize(root, base, scripts, strict)


def function_tests(project_root: str, doc: dict, rel: str,
                   fid: str) -> tuple[list[str], list[str]]:
    """映射内 function→tests（test 车道；多轮并集口径即产物边集本身）。

    返回 (测试脚本 res:// 列表, 同名歧义名列表)。"""
    names: set[str] = set()
    for identity, fids in ((doc.get("arms") or {}).get("gut_full", {})
                           .get("test_to_functions") or {}).items():
        if fid in fids:
            # C3-R21（D2）：真建图身份脚本段是 res:// 全路径——按 basename
            # 反查 `_test_scripts_by_name`，两形态归一。
            names.add(Path(identity.split("::", 1)[0]).name)
    by_name = _test_scripts_by_name(str(Path(project_root).resolve()))
    scripts: list[str] = []
    ambiguous: list[str] = []
    for name in sorted(names):
        paths = by_name.get(name)
        if not paths:
            continue
        if len(paths) > 1:
            ambiguous.append(name)
        scripts.extend(paths)
    return sorted(set(scripts)), ambiguous


def _line_group_load(root, target_file, file_sel) -> tuple:
    """runtime_mapping 守卫（S2.2 必携带 resolved map path——缺失具名
    fail-loud，绝不回退默认路径重猜）+ 映射装载与 rel 解析。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "line_group: source=runtime_mapping without a resolved map "
            "path — refusing to re-guess the default attribution map")
    try:
        doc = load_map(path)
        rel = _file_rel(root, target_file)
    except (SelectionError, ValueError) as e:
        raise MutationSelectionError("line_selection_load_failed",
                                     str(e)) from e
    return doc, rel


def _line_folded_facts(root, rel, want, doc) -> tuple:
    """SEE-1691 §SPEC-001：续行位点按折叠后的语句起始行取行事实（行事实
    键 = 语句起始行）；结果按原始请求行键控——no_mapped 披露语义不变，
    折叠映射（仅非恒等项）随 selection 具名披露。"""
    from .sitefold import fold_for_file
    folded, _unattributed = fold_for_file(root, rel, want)
    lookup = {folded.get(ln, ln) for ln in want}
    per_line_folded = _line_script_sets(doc, rel, lookup)
    per_line = {ln: per_line_folded.get(folded.get(ln, ln), set())
                for ln in want}
    return folded, lookup, per_line


def _line_tests_allow(doc, rel, lookup) -> dict:
    """SEE-1610 §SPEC-IMPL：组内 test 级 allowlist（--lines 串行路径与
    planning 并行 chunk 同源；runner 入口按开关解析后下发宿主）。"""
    from .truth_lines import line_identity_sets
    idents, lane = line_identity_sets(doc, rel, lookup)
    ident_set: set[str] = set()
    for ls in idents.values():
        ident_set.update(ls)
    return {"identities": sorted(ident_set), "script_lane": sorted(lane)}


def resolve_line_group_selection(project_root: str | Path, target_file: str,
                                 lines: "list[int] | set[int]",
                                 file_selection: dict | None = None,
                                 strict: bool = True) -> dict:
    """行集合 → 测试脚本并集 → 单一选择目录 glob（行级选面唯一入口）。

    返回 dict：source ∈ {line_mapping, no_mapped_tests, file-level 透传}；
    `no_mapped_tests` = 请求行中无任何映射测试的行（默认路径消费侧标
    uncovered；卡尺消费侧披露后执行）。文件级不可用时：strict →
    MutationSelectionError（fail-loud），非 strict 透传 file_sel。"""
    root = str(Path(project_root).resolve())
    want = {int(l) for l in lines}
    file_sel = file_selection or resolve_selection(
        root, target_file, strict=strict, renew=False)
    if file_sel.get("source") != "runtime_mapping" or file_sel.get("zero_ref"):
        return file_sel
    doc, rel = _line_group_load(root, target_file, file_sel)
    folded, lookup, per_line = _line_folded_facts(root, rel, want, doc)
    names: set[str] = set()
    for scripts in per_line.values():
        names |= scripts
    no_mapped = sorted(ln for ln in want if not per_line.get(ln))
    by_name = _test_scripts_by_name(root)
    scripts, ambiguous = _resolve_script_paths(by_name, names)
    if ambiguous:
        raise MutationSelectionError("ambiguous_test_names",
                                     str(sorted(ambiguous)[:5]))
    tests_allow = _line_tests_allow(doc, rel, lookup)
    base = {"no_mapped_tests": no_mapped, "lines": sorted(want),
            "mapping": file_sel.get("mapping"), "zero_ref": False,
            "ambiguous_names": [],
            "tests_allow": tests_allow,
            "folded_lines": {str(ln): folded[ln] for ln in sorted(want)
                             if ln in folded and folded[ln] != ln}}
    if not scripts:
        return {**base, "source": "no_mapped_tests",
                "reason": "line_has_no_mapped_tests", "tests": [],
                "tests_glob": None}
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        raise MutationSelectionError("selection_materialize_failed",
                                     str(e)) from e
    return {**base, "source": "line_mapping", "reason": "line_mapping_fresh",
            "tests": scripts, "tests_glob": sel_dir}


def _fn_group_load(root, target_file, file_sel) -> tuple:
    """runtime_mapping 守卫（S2.2）+ 映射装载与 rel 解析（fn 面）。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "function: source=runtime_mapping without a resolved map path "
            "— refusing to re-guess the default attribution map")
    try:
        doc = load_map(path)
        rel = _file_rel(root, target_file)
    except (SelectionError, ValueError) as e:
        raise MutationSelectionError("function_selection_load_failed",
                                     str(e)) from e
    return doc, rel


def resolve_function_selection(project_root: str | Path, target_file: str,
                               fid: str,
                               file_selection: dict | None = None,
                               strict: bool = True) -> dict:
    """fn 级选面：fn 命中 → function_mapping；未命中 → 文件级回退
    （file_fallback，披露 function_not_in_mapping）；文件级不可用 →
    fail-loud（全脸仅显式审计开关）。"""
    root = str(Path(project_root).resolve())
    file_sel = file_selection or resolve_selection(
        root, target_file, strict=strict, renew=False)
    if file_sel.get("source") != "runtime_mapping" or file_sel.get("zero_ref"):
        return file_sel                      # 零引用终态 / 不可用（strict 已抛）
    doc, rel = _fn_group_load(root, target_file, file_sel)
    scripts, ambiguous = function_tests(root, doc, rel, fid)
    if ambiguous:
        raise MutationSelectionError("ambiguous_test_names",
                                     str(sorted(ambiguous)[:5]))
    if not scripts:
        out = dict(file_sel)
        out.update({"source": "file_fallback",
                    "reason": "function_not_in_mapping",
                    "function_id": fid,
                    "tests": file_sel.get("tests") or [],
                    "tests_glob": file_sel.get("tests_glob")})
        return out
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        raise MutationSelectionError("selection_materialize_failed",
                                     str(e)) from e
    return {"source": "function_mapping", "reason": "function_mapping_fresh",
            "function_id": fid, "tests": scripts, "tests_glob": sel_dir,
            "zero_ref": False, "mapping": file_sel.get("mapping"),
            "ambiguous_names": []}


outside_production_universe = _outside_production_universe


def _file_rel(project_root: str, target_file: str) -> str:
    p = Path(target_file).resolve()
    return p.relative_to(Path(project_root).resolve()).as_posix()
