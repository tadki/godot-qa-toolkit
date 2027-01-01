"""SEE-1581 — mutation 选面（A09 后静态归属零消费者）。

合同（Owner 2026-11-14 拍板 + ④ 实测数据；SEE-1840 B08-1 起数据源切
统一账本公开接口）：

- **映射来源**：账本统一公开接口（`attrmap.ledger_entry`，D18）——行级
  主真值来自当前指针记录的行事实；本模块零旧图读取（不 import
  `map_source` 的装载/路径函数、不 import `map_fresh`、不读
  `attribution-map.json`）；
- **新鲜判据**：账本在场且新鲜（`target_selection_facts` 的 R+M+T 读门，
  同一目标内全量评估恰一次）+ **目标在账本宇宙内且绑定一致**（记录输入
  摘要与当前文件 sha 一致）；任一不满足 → 过期 → fail-loud
  （`MutationSelectionError`，Owner 定稿：取消自动全脸；全脸仅显式
  `--select full` 审计开关）。run 侧零续新由结构保证（SEE-1771 r5
  §SPEC-002：续新单链在 attrmap refresh 阶梯）；
- **选面**：file → 测试脚本集（test 车道 ∪ script 车道，账本行事实候选）
  → 选择目录（`.gqt-attr-select/<sel-id>/`）内的 `extends` 包装脚本——
  `tests_glob` 仍是单一 res:// 目录，下游 resume/coverage/worker 零分叉；
- **零引用短路**：新鲜账本且集合为空 → 短路（`zero_ref=True`，来源
  `runtime_mapping`）；账本不可用/过期 → 严格模式 fail-loud 拒跑；
- **kill 证书归属**：`RuntimeOwnership` 以账本身份（`script.gd::test`）
  解析 killer 脚本；无新鲜账本 → 不产出证书（fail-safe 只偏向重跑），不
  混用静态索引；
- **granular reason（P12/D-P12）**：账本失配 `kind` 单源映射回原标签词表
  （`_reason_from_mismatches`，契约 `mutation-selection.md` 注明判据来源
  已切账本失配）；
- **性能（B07b 教训）**：同一目标内文件级/行级/函数级解析经
  `_resolve_core` 共享同一事实包（装载与全量新鲜度评估各恰一次，显式
  传参复用，无模块级可变缓存）；
- **只读结构保证（SEE-1771 r5 §SPEC-002）**：本模块只消费账本公开接口，
  建图/续新执行链在 `attrmap`（`map_contract.refresh` 阶梯）；本模块只做
  run 侧只读选面，结构上零续新。
"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap.map_source import (
    MutationSelectionError,
    mode,
    sha256_maybe as _sha256,
    test_scripts_by_name as _test_scripts_by_name,
)
from godot_qa_toolkit.map_facts import LEDGER_IDENTITY_REL
from godot_qa_toolkit.mutation.truth_lines import (
    RuntimeOwnership,
    _line_script_sets,
    _resolve_script_paths,
    materialize_selection,
    ownership_for,  # noqa: F401 — runner 经本模块取用（选面域）
    parse_lines_spec,  # noqa: F401 — cli_mutation_run 经此引用（选面域入口）
)


def _le():
    """账本公开门面（惰性 importlib 适配形态：避免静态 import 造成的
    Bazel 库依赖环，运行时经测试闭包装载）。"""
    return __import__('importlib').import_module(
        'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation


def selection_facts(project_root: str, rel: str) -> dict:
    """单目标账本事实包（patch 缝）：薄包装
    `ledger_entry.target_selection_facts`——文件级/行级/函数级解析共享
    同一装载与新鲜度评估（显式传参复用）。"""
    return _le().target_selection_facts(project_root, rel)


def ledger_identity(root: str) -> str:
    """账本标识字符串（P3 报告口径，非文件路径——任何代码不得 open）。"""
    return str(Path(root) / LEDGER_IDENTITY_REL)


# P12/D-P12：账本失配 kind → 原 granular reason 词表（单一映射函数；
# 未覆盖 kind 一律归 file_binding_missing_or_stale——与旧六面消息映射的
# else 分支同语义）。
_REASON_BY_KIND = {
    "tests_face": "tests_face_drift",
    "env_subkey": "report_recipe_hash_drift",
    "target_diff": "production_new_file",
}
_REASON_FALLBACK = "file_binding_missing_or_stale"


def _reason_from_mismatches(mismatches) -> str:
    """账本失配 `kind` → 原 granular reason 标签（P12/D-P12）。优先级序
    镜像旧六面消息映射的 if 链顺序（tests_face 最高），集合判定与出现
    顺序无关——多类失配并存时取最高优先级标签。

    `missing_record`（GUT 执行面脚本漂移/新增，账本 M 判据）与
    `tests_face`（未引用 mock 面漂移，SEE-1823 D-001）同归
    tests_face_drift——旧图世界两者同为 face 注册表漂移标签。"""
    kinds = {str((m or {}).get("kind") or "") for m in mismatches or ()}
    if "tests_face" in kinds or "missing_record" in kinds:
        return _REASON_BY_KIND["tests_face"]
    if "env_subkey" in kinds:
        return _REASON_BY_KIND["env_subkey"]
    if "target_diff" in kinds:
        return _REASON_BY_KIND["target_diff"]
    return _REASON_FALLBACK


def _freshness_reason_text(mismatches) -> str:
    """账本失配 → 紧凑披露文本（随 mapping.freshness_reason 出信封）。"""
    bits = []
    for m in (mismatches or ())[:8]:
        kind = str((m or {}).get("kind") or "?")
        ident = str((m or {}).get("identity") or "?")
        reason = str((m or {}).get("reason") or "")
        bits.append(f"{kind}:{ident}" + (f":{reason}" if reason else ""))
    return "; ".join(bits) or "ledger mismatches unknown"


def _evaluate(root: str, rel: str, facts: dict) -> dict:
    """单次新鲜性判定 → {ok, reason, scripts, ambiguous, mapping, gherkin}。

    §SPEC-029（Leader 复核修正）账本口径：谓词单一实现——
    `target_selection_facts` 的 R+M+T 读门（同一目标内恰一次），本处只
    保留"该文件在宇宙内且已绑定"的结构门与选面产出。"""
    pack = facts["pack"]
    mapping = {"path": None, "file_sha256_bound": False,
               "recipe_hash_ok": False,
               "arms_valid": bool((pack.get("execution") or {})
                                  .get("arms_valid"))}
    mapping["file_sha256_bound"] = bool(facts["file_sha256_bound"])
    mapping["path"] = ledger_identity(root)
    if not mapping["arms_valid"]:
        return {"ok": False, "reason": "measurement_invalid",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    if not mapping["file_sha256_bound"]:
        return {"ok": False, "reason": "file_binding_missing_or_stale",
                "scripts": [], "ambiguous": [], "mapping": mapping}
    if not facts["fresh"]:
        mapping["freshness_reason"] = _freshness_reason_text(
            facts["mismatches"])
        # P12/D-P12：账本失配 kind → 原 granular reason 词表（映射表
        # 单源在本函数域；契约注明判据来源已切账本失配）。
        reason = _reason_from_mismatches(facts["mismatches"])
        return {"ok": False, "reason": reason,
                "detail": mapping["freshness_reason"],
                "scripts": [], "ambiguous": [], "mapping": mapping}
    scripts, ambiguous = _tests_for_target(pack, root)
    return {"ok": True, "reason": "fresh_runtime_mapping",
            "scripts": scripts, "ambiguous": ambiguous, "mapping": mapping,
            "gherkin": _le().gherkin_face_for(root, rel)}


def _tests_for_target(pack: dict, root: str) -> "tuple[list[str], list[str]]":
    """账本行事实 → 文件级测试脚本集（test 车道 ∪ script 车道候选）与
    歧义名。候选 basename 经 `_test_scripts_by_name` 注册表中介展开
    （与旧图 `tests_for_target` 同一中介语义）——同名跨脚本判歧义，不
    猜。"""
    candidates = ({s for ss in (pack.get("line_scripts") or {}).values()
                   for s in ss}
                  | set(pack.get("script_rows") or {}))
    # 候选段两形态归一（真机 probe 记录 script 字段可能为全身份形态）。
    names = {Path(s.partition("::")[0]).name for s in candidates}
    return _resolve_script_paths(_test_scripts_by_name(root), names)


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


def _stale_decision_reason(evaluation_reason: str, *, auto: bool) -> str:
    """过期终态 reason 合成：续新已试仍 stale 统一标注 still_stale。"""
    return ("auto_update_still_stale:" if auto else "") + evaluation_reason


def _universe_target_gate(base: dict, evaluation: dict, facts: dict,
                          rel: str, *, auto: bool,
                          project_root: str = "") -> bool:
    """SEE-1623 M10：预存账本宇宙不含目标 → 增量通道无法归类该路径
    （unknown_changed_paths 必失败且白跑一次 gut_full 臂）——零 GUT 具名
    失败，指向包含该目标的重建路径（F5/组8 缺陷收口）。这道门与续新无关：
    run 侧固定不续新（§SPEC-035/S4）后同样生效，否则宇宙外目标会退化为
    误导性的 auto_update_still_stale。

    SEE-1667 R-BUG-7：目标按项目自己的 scope 分类落在生产宇宙之外时
    （测试类/非生产），refresh the map 按构造不可能成功——指引改指
    production universe，不再建议重建。

    B08-1：宇宙判定改 `target_selection_facts.in_universe`（heads
    target_files），不再读旧图 file_sha256 键集。

    命中时写入 base（reason= target_not_in_map_universe + universe_guidance）
    并返回 True（调用方 `_finish(base, strict)` 终止）。"""
    if (auto
            and evaluation.get("reason") == "file_binding_missing_or_stale"
            and facts.get("present")
            and not facts.get("in_universe")):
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
    from godot_qa_toolkit.measurement.classify import ScopeError, gd_universe
    try:
        universe = set(gd_universe(project_root))
    except ScopeError:
        return False
    return ("res://" + rel) not in universe


def _resolve_core(root: str, target_file: str, strict: bool) -> tuple:
    """文件级解析核心（事实包共享单点）：文件级/行级/函数级 one-shot
    解析共用——同一目标内账本装载与全量新鲜度评估恰一次，事实包显式
    返回给行/函数层复用（零模块级缓存）。

    返回 `(done, base, facts, rel)`：不可用 → `(已收口 base, None, None,
    None)`；零引用终态/可用 → `(None, base, facts, rel)`（零引用时
    facts/rel 仍返回，调用方按 zero_ref 终态处理）。"""
    base = {"source": "full_face", "reason": None, "tests": [],
            "tests_glob": None, "zero_ref": False, "mapping": None,
            "ambiguous_names": []}
    try:
        rel = _file_rel(root, target_file)
    except ValueError:
        base["reason"] = "target_outside_project"
        return _finish(base, strict), None, None, None
    facts = selection_facts(root, rel)
    if not facts["present"]:
        base["reason"] = "no_attribution_map"
        return _finish(base, strict), None, None, None
    auto = mode() == "auto"
    evaluation = _evaluate(root, rel, facts)
    base["gherkin"] = evaluation.get("gherkin")
    base["mapping"] = evaluation["mapping"]
    if _universe_target_gate(base, evaluation, facts, rel, auto=auto,
                             project_root=root):
        return _finish(base, strict), None, None, None
    if not evaluation["ok"]:
        base["reason"] = _stale_decision_reason(
            evaluation["reason"], auto=auto)
        return _finish(base, strict), None, None, None
    if evaluation["ambiguous"]:
        # 同名跨脚本 → 身份不可判定：不猜（严格模式 fail-loud）
        base["ambiguous_names"] = evaluation["ambiguous"]
        base["reason"] = "ambiguous_test_names"
        return _finish(base, strict), None, None, None
    scripts = evaluation["scripts"]
    if not scripts:
        base.update({"source": "runtime_mapping", "zero_ref": True,
                     "reason": "mapping_says_no_tests"})
        return None, base, facts, rel
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        base["reason"] = f"selection_materialize_failed:{e}"
        return _finish(base, strict), None, None, None
    base.update({"source": "runtime_mapping", "tests": scripts,
                 "tests_glob": sel_dir, "reason": "fresh_runtime_mapping"})
    return None, base, facts, rel


def resolve_selection(project_root: str | Path, target_file: str,
                      strict: bool = True,
                      timeout_s: int | None = None) -> dict:
    """目标 → 文件级选面决策（严格模式不可用即 fail-loud）。mode=auto：
    账本过期具名拒绝（零续新——续新唯一执行链在 attrmap refresh 阶梯，
    SEE-1771 r5 结构保证）；strict=False 供证书归属等只读旁路（返回
    full_face 描述，不抛）。"""
    root = str(Path(project_root).resolve())
    done, base, _facts, _rel = _resolve_core(root, target_file, strict)
    return done if done is not None else base


def function_tests(project_root: str, test_functions: dict, rel: str,
                   fid: str) -> tuple[list[str], list[str]]:
    """账本 GUT 函数面 → function→tests（test 车道；多轮并集口径即产物
    边集本身）。`test_functions` = `target_selection_facts` 的
    `test_functions`（{identity: 函数面}）。

    返回 (测试脚本 res:// 列表, 同名歧义名列表)。"""
    names: set[str] = set()
    for identity, fids in (test_functions or {}).items():
        if fid in (fids or ()):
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
    """runtime_mapping 守卫（S2.2 必携带账本标识——缺失具名 fail-loud，
    绝不回退默认重猜）+ 账本行事实包装载与 rel 解析。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "line_group: source=runtime_mapping without a resolved ledger "
            "identity — refusing to re-guess the default attribution map")
    try:
        rel = _file_rel(root, target_file)
        pack = _le().file_probe_coverage(root, rel)
    except Exception as e:  # noqa: BLE001 — 读门/路径异常统一具名（旧
        # SelectionError/ValueError 双径在账本口径下并为读门失败）
        raise MutationSelectionError("line_selection_load_failed",
                                     str(e)) from e
    return pack, rel


def _line_folded_facts(root, rel, want, pack) -> tuple:
    """SEE-1691 §SPEC-001：续行位点按折叠后的语句起始行取行事实（行事实
    键 = 语句起始行）；结果按原始请求行键控——no_mapped 披露语义不变，
    折叠映射（仅非恒等项）随 selection 具名披露。"""
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, _unattributed = fold_for_file(root, rel, want)
    lookup = {folded.get(ln, ln) for ln in want}
    per_line_folded = _line_script_sets(pack, lookup)
    per_line = {ln: per_line_folded.get(folded.get(ln, ln), set())
                for ln in want}
    return folded, lookup, per_line


def _line_tests_allow(pack, lookup) -> dict:
    """SEE-1610 §SPEC-IMPL：组内 test 级 allowlist（--lines 串行路径与
    planning 并行 chunk 同源；runner 入口按开关解析后下发宿主）。"""
    from godot_qa_toolkit.mutation.truth_lines import line_identity_sets
    idents, lane = line_identity_sets(pack, lookup)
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
    MutationSelectionError（fail-loud），非 strict 透传 file_sel。
    B08-1：未传 file_selection 时与文件级解析共享同一事实包（同一目标
    内装载与新鲜度评估各恰一次）。"""
    root = str(Path(project_root).resolve())
    want = {int(l) for l in lines}
    if file_selection is None:
        done, base, facts, rel = _resolve_core(root, target_file, strict)
        if done is not None or base.get("zero_ref"):
            return done if done is not None else base
        pack = facts["pack"]
    else:
        file_sel = file_selection
        if file_sel.get("source") != "runtime_mapping" \
                or file_sel.get("zero_ref"):
            return file_sel
        base = file_sel
        pack, rel = _line_group_load(root, target_file, file_sel)
    folded, lookup, per_line = _line_folded_facts(root, rel, want, pack)
    names: set[str] = set()
    for scripts in per_line.values():
        names |= scripts
    no_mapped = sorted(ln for ln in want if not per_line.get(ln))
    by_name = _test_scripts_by_name(root)
    scripts, ambiguous = _resolve_script_paths(by_name, names)
    if ambiguous:
        raise MutationSelectionError("ambiguous_test_names",
                                     str(sorted(ambiguous)[:5]))
    tests_allow = _line_tests_allow(pack, lookup)
    sel_base = {"no_mapped_tests": no_mapped, "lines": sorted(want),
                "mapping": base.get("mapping"), "zero_ref": False,
                "ambiguous_names": [],
                "tests_allow": tests_allow,
                "folded_lines": {str(ln): folded[ln] for ln in sorted(want)
                                 if ln in folded and folded[ln] != ln}}
    if not scripts:
        return {**sel_base, "source": "no_mapped_tests",
                "reason": "line_has_no_mapped_tests", "tests": [],
                "tests_glob": None}
    try:
        sel_dir = materialize_selection(root, scripts)
    except OSError as e:
        raise MutationSelectionError("selection_materialize_failed",
                                     str(e)) from e
    return {**sel_base, "source": "line_mapping",
            "reason": "line_mapping_fresh",
            "tests": scripts, "tests_glob": sel_dir}


def _fn_group_load(root, target_file, file_sel) -> tuple:
    """runtime_mapping 守卫（S2.2 必携带账本标识）+ 账本事实包与 rel
    解析（fn 面）。"""
    path = (file_sel.get("mapping") or {}).get("path")
    if not path:
        raise MutationSelectionError(
            "selection_metadata_inconsistent",
            "function: source=runtime_mapping without a resolved ledger "
            "identity — refusing to re-guess the default attribution map")
    try:
        rel = _file_rel(root, target_file)
        facts = selection_facts(root, rel)
    except Exception as e:  # noqa: BLE001 — 读门/路径异常统一具名
        raise MutationSelectionError("function_selection_load_failed",
                                     str(e)) from e
    return facts, rel


def resolve_function_selection(project_root: str | Path, target_file: str,
                               fid: str,
                               file_selection: dict | None = None,
                               strict: bool = True,
                               facts: "dict | None" = None) -> dict:
    """fn 级选面（结果组装单源）：fn 命中 → function_mapping；未命中 →
    文件级回退（file_fallback，披露 function_not_in_mapping 且 `tests`
    = 文件级选面测试集）；`ambiguous` → fail-loud
    `ambiguous_test_names`；文件级不可用 → fail-loud（全脸仅显式审计
    开关）。

    B08-1：未传 `file_selection` 时与文件级解析共享同一事实包；
    `facts` 为只读可选参数——调用方（planner/planning 热路径）传入已
    装载的 `target_selection_facts` 事实包即跳过内部重复装载（同一
    目标内装载与新鲜度评估各恰一次）；与 `file_selection` 的关系：
    `file_selection` 供兼容旧调用面，`facts` 供热路径事实包复用，两者
    互斥使用（facts 在场优先，file_selection 仅作信封来源）。"""
    root = str(Path(project_root).resolve())
    if facts is not None:
        # 热路径事实包复用：信封从 file_selection 取（缺省按 runtime_mapping
        # 形态组装），跳过内部装载；fn 级语义（回退/歧义）不受影响。
        file_sel = file_selection or {
            "source": "runtime_mapping", "zero_ref": False, "tests": [],
            "tests_glob": None, "mapping": None}
        if file_sel.get("source") != "runtime_mapping" \
                or file_sel.get("zero_ref"):
            return file_sel
        rel = _file_rel(root, target_file)
    elif file_selection is None:
        done, base, facts, rel = _resolve_core(root, target_file, strict)
        if done is not None or base.get("zero_ref"):
            return done if done is not None else base
        file_sel = base
    else:
        file_sel = file_selection
        if file_sel.get("source") != "runtime_mapping" \
                or file_sel.get("zero_ref"):
            return file_sel
        facts, rel = _fn_group_load(root, target_file, file_sel)
    scripts, ambiguous = function_tests(root, facts["test_functions"],
                                        rel, fid)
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
