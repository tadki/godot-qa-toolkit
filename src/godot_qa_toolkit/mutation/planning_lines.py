"""SEE-1831② 零行为拆分：行级分片——行映射集、分区、逐行 chunk、组切分与组块生成（`_line_group_chunks`/`_fn_group_chunks`）。自 planning.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.mutation.identity import WORKER_SCHEME

from godot_qa_toolkit.mutation.planner import store_face_digest

from godot_qa_toolkit.mutation.runner import _res_path_of

from pathlib import Path

def _fid_of_line(registry: dict, line: int) -> str | None:
    for entry in (registry or {}).get("entries") or []:
        if not entry.get("instrumentable"):
            continue
        start, end = entry.get("start_line"), entry.get("end_line")
        if isinstance(start, int) and isinstance(end, int) \
                and start <= line <= end:
            return entry["fid"]
    return None


def _fn_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                     src, baseline, timeout_factor, timeout_s, budget,
                     mutate_all, attention, *, run_id, identity,
                     worker_channel, selection_meta, total_sites,
                     face=None):
    """按函数分组出 chunk：每 chunk 独立选择目录 glob，基线共享文件级面。

    函数不在映射（unknown/新函数）→ 文件级回退并披露（source=
    file_fallback）；组间由 worker 池并发复用 warm 槽。"""
    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.mutation import truth_select

    rel = _res_path_of(f, project_root).removeprefix("res://")
    registry = build_file_registry(src, file_label=rel)
    groups: dict[str | None, list] = {}
    for m in executed_list:
        fid = _fid_of_line(registry, getattr(m, "line", -1))
        groups.setdefault(fid, []).append(m)
    # B08-1：账本事实包恰一次装载；逐 fid 调 resolve_function_selection
    # （组装单源；fn 组数增长不放大底层记录装载）。
    facts = truth_select.selection_facts(
        str(Path(project_root).resolve()), rel)
    file_selection = {
        "source": "runtime_mapping", "zero_ref": False,
        "tests": selection_meta.get("tests") or [],
        "tests_glob": file_glob,
        "mapping": selection_meta.get("mapping"),
    }
    chunks: list[dict] = []
    meta: list[dict] = []
    for fid, mutants in sorted(groups.items(), key=lambda kv: str(kv[0])):
        try:
            sel = truth_select.resolve_function_selection(
                project_root, f, fid or "",
                file_selection=file_selection, facts=facts)
        except truth_select.MutationSelectionError:
            raise
        group_glob = sel.get("tests_glob") or file_glob
        source = ("file_fallback" if fid is None else sel.get("source"))
        reason = ("module_scope" if fid is None else sel.get("reason"))
        meta.append({"function_id": fid, "source": source, "reason": reason,
                     "tests": len(sel.get("tests") or []),
                     "mutants": len(mutants)})
        chunks.append({
            "file": f, "project_root": project_root, "budget": budget,
            "timeout_s": timeout_s, "tests_glob": group_glob,
            # SEE-1667 R-BUG-3 成因二：条目统一落文件级 store（与父层
            # manifest 同 key）——组 glob 只承载 GUT 测试面，不再分裂
            # 存储键。只有文件级选测集合变化（文件级选择目录内容变化）
            # 才换 store key → 旧 verdict 按构造不可复用（保守整文件
            # 重跑，方向安全）；组内面变化不换键。
            "store_tests_glob": file_glob,
            "binary_kind": binary_kind,
            "timeout_factor": timeout_factor, "total_sites": total_sites,
            "attention": attention, "mutate_all": mutate_all,
            "retry_ids": [m.stable_id for m in mutants],
            "baseline": baseline,
            "store_face_digest": store_face_digest(None, sel.get("tests") or None)
                                 if sel.get("tests") else face,
            "progress": {"run_id": run_id, "worker": f"fn:{fid or 'module'}",
                         "total": len(executed_list)},
            "identity": identity, "worker_channel": worker_channel,
        })
    return chunks, meta


def _line_map_sets(f, project_root, selection_meta, executed_list,
                   src=None) -> tuple:
    """S2.3 守卫（runtime_mapping 必携带账本标识——缺失 = 具名 fail-loud，
    绝不回退默认重猜）+ 账本行事实包装载 + 行/名双表。

    B08-1：数据源 = `ledger_entry.file_probe_coverage`（零旧图、零
    `view().doc`）。SEE-1691 §SPEC-001：续行位点按折叠后的语句起始行取
    行事实（cov 键是语句起始行），结果按原位点行键控——分组签名/披露键
    保持位点原行。"""
    from godot_qa_toolkit.mutation import truth_select

    mapping_path = (selection_meta.get("mapping") or {}).get("path")
    if selection_meta.get("source") == "runtime_mapping" and not mapping_path:
        raise truth_select.MutationSelectionError(
            "selection_metadata_inconsistent",
            "line_group_chunks: source=runtime_mapping without a resolved "
            "ledger identity — refusing to re-guess the default "
            "attribution map")
    rel = _res_path_of(f, project_root).removeprefix("res://")
    # B08-1：账本行事实经统一公开接口（读门异常 → 具名 fail-loud）。
    from godot_qa_toolkit.map_error_types import MapContractError

    def _le():
        return __import__('importlib').import_module(
            'godot_qa_toolkit.attrmap.ledger_entry')  # see1819-bazel-adaptation

    try:
        pack = _le().file_probe_coverage(str(Path(project_root).resolve()),
                                         rel)
    except MapContractError as e:  # noqa: BLE001 — 不可用即 fail-loud
        raise truth_select.MutationSelectionError(
            "line_selection_map_unusable", str(e)) from e
    want = {getattr(m, "line", -1) for m in executed_list}
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, _unattributed = fold_for_file(
        str(Path(project_root).resolve()), rel, want, src=src)
    lookup = {folded.get(ln, ln) for ln in want}
    by_line_folded = truth_select._line_script_sets(pack, lookup)
    # SEE-1610 §SPEC-IMPL：test 级 allowlist 数据（身份 + script 车道）。
    from godot_qa_toolkit.mutation.truth_lines import line_identity_sets
    idents_folded, lane = line_identity_sets(pack, lookup)
    by_line = {ln: by_line_folded.get(folded.get(ln, ln), set())
               for ln in want}
    idents = {ln: idents_folded.get(folded.get(ln, ln), []) for ln in want}
    by_name = truth_select._test_scripts_by_name(
        str(Path(project_root).resolve()))
    return by_line, by_name, idents, lane


def _line_partitions(executed_list: list, by_line: dict) -> tuple:
    """位点按行测试集签名分组；无映射行不静默丢弃（uncovered 口径返回）。"""
    groups: dict[frozenset, list] = {}
    no_mapped: list = []          # Mutant 对象（与 prefilter uncovered 同形态）
    for m in executed_list:
        names = frozenset(by_line.get(getattr(m, "line", -1)) or ())
        if not names:
            no_mapped.append(m)
            continue
        groups.setdefault(names, []).append(m)
    return groups, no_mapped


def _line_chunk_for(f, project_root, file_glob, binary_kind, names, mutants,
                    *, baseline, timeout_factor, timeout_s, budget,
                    mutate_all, attention, run_id, identity, worker_channel,
                    total_sites, selection_meta, by_name, seq,
                    executed_list, allow_identities=None,
                    allow_lane=None, face=None) -> tuple:
    """单签名组 → 物化选择目录 glob → chunk。脚本漂移（行事实指向的脚本
    不在 tests 树）按 uncovered 口径返回（与无映射行同形态）。"""
    from godot_qa_toolkit.mutation import truth_select

    scripts, ambiguous = truth_select._resolve_script_paths(by_name,
                                                            names)
    if ambiguous:
        raise truth_select.MutationSelectionError(
            "ambiguous_test_names", str(sorted(ambiguous)[:5]))
    if not scripts:
        return None, mutants, None
    try:
        group_glob = truth_select.materialize_selection(
            str(Path(project_root).resolve()), scripts)
    except OSError as e:
        raise truth_select.MutationSelectionError(
            "selection_materialize_failed", str(e)) from e
    meta = {"signature": sorted(names), "tests": len(scripts),
            "mutants": len(mutants)}
    chunk = {
        "file": f, "project_root": project_root, "budget": budget,
        "timeout_s": timeout_s, "tests_glob": group_glob,
        # SEE-1667 R-BUG-3 成因二：条目统一落文件级 store（见 fn 组同款注）。
        "store_tests_glob": file_glob,
        "binary_kind": binary_kind,
        "timeout_factor": timeout_factor, "total_sites": total_sites,
        "attention": attention, "mutate_all": mutate_all,
        "retry_ids": [m.stable_id for m in mutants],
        "baseline": baseline,
        # SEE-1756 A3+契约 5 粒度：worker 分片的条目落盘带**本组**测试
        # 面摘要（与父层按位点算的组摘要同源同值）。
        "store_face_digest": store_face_digest(None, scripts),
        # SEE-1587：worker 侧 prefilter 投影需要该 glob 实际承载的测试
        # 脚本集（组内签名），不用文件级并集冒充组面。
        "selection_meta": {**selection_meta, "tests": scripts,
                           "source": "runtime_mapping",
                           "reason": "line_mapping_fresh",
                           # SEE-1610 §SPEC-IMPL：组内 test 级 allowlist
                           # （identities=[script::name]，script_lane=[script]
                           # 整脚本保留——runner 入口解析进宿主 allow_tests）。
                           "tests_allow": {
                               "identities": list(allow_identities or []),
                               "script_lane": list(allow_lane or [])}},
        "selection_mode": "line",
        "progress": {"run_id": run_id,
                     "worker": f"line:{seq}",
                     "total": len(executed_list)},
        "identity": identity, "worker_channel": worker_channel,
    }
    return chunk, meta, None


def _split_group_chunk(chunk: dict, jobs: "int | None") -> list:
    """SEE-1691 §SPEC-003：同签名组内按 mutant 分片（jobs>1 且组内多位点
    时生效）——分片间 retry_ids 零重叠、继承组 glob / allowlist / store
    键 / 身份（与 `_slice_retry_ids` 同一保序纪律，per-id 条目写无竞态）；
    有效 jobs 不再仅由组数钳制。均分切分（每片非空，片数恰为
    min(jobs, 组内位点数)）。jobs 缺省或 ≤1 保持整组单 chunk（既有形状）。

    返修（Atlas Code Review HIGH-1）：分片只授权给**冷通道**——权威身份
    包 exec_scheme=worker-reset/1 的目标保持整组单 chunk（worker 会话
    的逐腿调度语义不因本位改变）；未解析身份按缺省冷语义处理。"""
    scheme = (chunk.get("identity") or {}).get("exec_scheme")
    if scheme == WORKER_SCHEME:
        return [chunk]
    ids = chunk.get("retry_ids") or []
    if not jobs or jobs <= 1 or len(ids) <= 1:
        return [chunk]
    n = min(jobs, len(ids))
    base, rem = divmod(len(ids), n)
    base_worker = (chunk.get("progress") or {}).get("worker") or "line"
    out: list = []
    start = 0
    for i in range(n):
        take = base + (1 if i < rem else 0)
        slice_ids = ids[start:start + take]
        start += take
        out.append({**chunk,
                    "retry_ids": slice_ids,
                    "progress": {**(chunk.get("progress") or {}),
                                 "worker": f"{base_worker}.{i + 1}"}})
    return out


def _line_group_chunks(f, project_root, file_glob, binary_kind, executed_list,
                       selection_meta, baseline, timeout_factor,
                       timeout_s, budget, mutate_all, attention, *, run_id,
                       identity, worker_channel, total_sites, src=None,
                       jobs=None, face=None):
    """SEE-1587 行级分组：按位点所在行的测试集签名 `frozenset(line→tests)`
    分组，同签名共享一个物化选择目录 glob（组数 = 不同测试集合数）。
    SEE-1691 §SPEC-003：组内按 mutant 分片（jobs 驱动），判定语义零变化。

    返回 (chunks, group_meta, uncovered_records)。"""
    by_line, by_name, idents_by_line, lane_scripts = _line_map_sets(
        f, project_root, selection_meta, executed_list, src=src)
    groups, no_mapped = _line_partitions(executed_list, by_line)
    chunks: list[dict] = []
    meta: list[dict] = []
    for names, mutants in sorted(groups.items(),
                                 key=lambda kv: (len(kv[0]), sorted(kv[0]))):
        # SEE-1610 §SPEC-IMPL：组内行集 → 身份并集 + script 车道整脚本。
        group_lines = {getattr(mm, "line", -1) for mm in mutants}
        group_idents: set[str] = set()
        for ln in group_lines:
            group_idents.update(idents_by_line.get(ln, ()))
        group_lane = sorted(set(names) & set(lane_scripts))
        chunk, m, extra = _line_chunk_for(
            f, project_root, file_glob, binary_kind, names, mutants,
            baseline=baseline, timeout_factor=timeout_factor,
            timeout_s=timeout_s, budget=budget, mutate_all=mutate_all,
            attention=attention, run_id=run_id, identity=identity,
            worker_channel=worker_channel, total_sites=total_sites,
            selection_meta=selection_meta, by_name=by_name,
            seq=len(meta) + 1, executed_list=executed_list,
            allow_identities=sorted(group_idents), allow_lane=group_lane,
            face=face)
        if chunk is None:
            no_mapped.extend(extra)
            continue
        chunks.extend(_split_group_chunk(chunk, jobs))
        meta.append(m)
    return chunks, meta, no_mapped


def _attach_chunk_selection(results: list[dict], chunks: list[dict]) -> None:
    """串行回退/无 ctx 的 chunk 也要带选面披露（观测面不因降级而丢失）。"""
    from godot_qa_toolkit.mutation.testscan import selection_disclosure
    by_file = {r.get("summary", {}).get("file"): r for r in results}
    for ch in chunks:
        meta = ch.get("selection_meta")
        r = by_file.get(ch.get("file"))
        if not meta or r is None:
            continue
        r["summary"].update(selection_disclosure(meta))
        if ch.get("selection_mode"):
            r["summary"].setdefault("selection_mode", ch["selection_mode"])
