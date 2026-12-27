"""SEE-1805 §3.2：账本写回（R4 ``full_arms`` 驱动、H-6 全身份覆盖）。

自 ``ledger_key`` 拆出（行数硬线）：``ingest_writeback`` 及增量/继承辅助、
``records_from_arm`` 族、耗时窗口读取。单向链 ``ledger_store → ledger_key
→ ledger_ingest``（ledger_key 不模块级回 import 本模块——D4 无环）。
H-6 三处：重跑集合内 verdict 表身份补 ``lines={}`` 记录；无 heads 首次
增量继承基线身份（``input_files`` 取基线快照）；夹具窗口零命中补记录。
LOW-6：产物无 ``increment`` 键时清 ``meta.increment``（merge None=删键）。"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_key as _lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap.ledger_evidence import gherkin_paused
from godot_qa_toolkit.attrmap.ledger_key import norm_rel, arm_of, compute_record_key
from godot_qa_toolkit.attrmap.ledger_store import (ARM_GHERKIN, ARM_GUT, DECL_RESERVED_KEY,
                           LANE_SCRIPT, LANE_TEST)

DURATION_SUMMARY_REL = ".qa-cache/attr-durations-latest.json"

_META_KEYS = ("arms_state", "file_sha256", "tests_face", "feature_sha256",
              "production_content_sha256", "recipe_hash_pristine",
              "report_recipe_hash", "recipe_buildable", "causal",
              "identity_collisions", "gherkin_scenarios",
              "gherkin_unmapped_identities", "increment", "notes",
              "baseline_failures_meta")


# ───────────────── 记录生成（臂 → 记录） ─────────────────


def _get(doc, key):
    """缺安全读取（不设默认）：``(doc or {}).get(key)``。"""
    return (doc or {}).get(key)


def _of(doc, key) -> dict:
    """缺安全字典读取：``(doc or {}).get(key) or {}``。"""
    return _get(doc, key) or {}


def _seq(doc, key) -> tuple:
    """缺安全序列读取：``(doc or {}).get(key) or ()``。"""
    return _get(doc, key) or ()


def _lane_records_from_tables(root, arm_name, arm_payload, verdicts,
                              durations, production_rels, provider,
                              decl_deps, feature_rels, *, gd_index=None,
                              sha_cache=None) -> "list[dict]":
    """两车道行表逐身份建记录（含空 {}）。"""
    t2l = _of(arm_payload, "test_to_lines")
    s2l = _of(arm_payload, "script_to_lines")
    t2f = _of(arm_payload, "test_to_functions")
    s2f = _of(arm_payload, "script_to_functions")
    out: "list[dict]" = []
    for lane, table, fns in ((LANE_TEST, t2l, t2f), (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            entry = _of(verdicts, ident) if lane == LANE_TEST else {}
            out.append(_record_for_ident(
                root, arm_name, lane, ident, by_rel or {}, entry,
                durations or {}, production_rels, provider, decl_deps,
                feature_rels, gd_index=gd_index, sha_cache=sha_cache,
                functions=_seq(fns, ident), in_universe=True))
    return out


def _red_raw_records(root, arm_name, arm_payload, verdicts, durations,
                     production_rels, provider, decl_deps, feature_rels, *,
                     gd_index=None, sha_cache=None) -> "list[dict]":
    """verdicts 红 raw 键（不在行表）→ ``lines={}``、宇宙外记录（仅
    test 车道，LOW-4）。"""
    t2l = _of(arm_payload, "test_to_lines")
    t2f = _of(arm_payload, "test_to_functions")
    out: "list[dict]" = []
    for ident, entry in sorted(verdicts.items()):
        if entry.get("verdict") != "red" or ident in t2l:
            continue
        if arm_of(ident) != arm_name:
            continue
        out.append(_record_for_ident(
            root, arm_name, LANE_TEST, ident, {}, entry, durations or {},
            production_rels, provider, decl_deps, feature_rels,
            gd_index=gd_index, sha_cache=sha_cache,
            functions=_seq(t2f, ident), in_universe=False))
    return out


def records_from_arm(project_root, arm_name, arm_payload, *, verdicts,
                     durations=None, production_rels=(),
                     env_subkey_provider=None, decl_deps=None,
                     fid_by_line=None, gd_index=None, sha_cache=None,
                     feature_rels=None) -> "list[dict]":
    """臂级行事实 → 两车道记录：``test_to_lines``/``script_to_lines`` 键
    各一条（含空 {}）；不在 ``test_to_lines`` 的 red raw 键补
    ``lines={}``、``in_universe=False`` 记录（仅 test 车道，LOW-4：判定
    表宇宙是方法身份，夹具窗口不携带判定）；判定字段自 verdict 表，
    ``duration_s`` 自耗时摘要；函数覆盖取臂自身 function 视图。
    ``gd_index``/``sha_cache`` 必须由批量调用方共享（H-1：绝不逐记录
    重建索引）；``feature_rels`` 缺省时按盘一次反查（H-2）。"""
    root = str(Path(project_root).resolve())
    verdicts = verdicts or {}
    feature_rels = feature_rels if feature_rels is not None \
        else _feature_rels_of(root) if arm_name == ARM_GHERKIN else {}
    out = _lane_records_from_tables(
        root, arm_name, arm_payload, verdicts, durations, production_rels,
        env_subkey_provider, decl_deps, feature_rels, gd_index=gd_index,
        sha_cache=sha_cache)
    out.extend(_red_raw_records(
        root, arm_name, arm_payload, verdicts, durations, production_rels,
        env_subkey_provider, decl_deps, feature_rels, gd_index=gd_index,
        sha_cache=sha_cache))
    return out


def _feature_rels_of(root) -> "dict[str, str]":
    """feature key → 盘上 rel（H-2：一次反查全账本共享，绝不逐记录读）。"""
    from godot_qa_toolkit.map_facts import features_disk_sha256

    return {k: rel for k, (rel, _sha) in
            features_disk_sha256(Path(root)).items()}


def _record_for_ident(root, arm_name, lane, ident, by_rel, entry,
                      durations, production_rels, provider, decl_deps,
                      feature_rels, *, gd_index=None, sha_cache=None,
                      functions=(), in_universe) -> dict:
    feature_key = None
    feature_path = None
    script = ident
    if arm_name == ARM_GHERKIN:
        from godot_qa_toolkit.map_facts import gherkin_feature_of

        feature_key = gherkin_feature_of(ident)
        feature_path = feature_rels.get(feature_key)
        script = ("res://" + feature_path) if feature_path else ident
    return ls.make_record(
        root, lane=lane, arm=arm_name, identity=ident, script=script,
        lines=by_rel, functions=functions,
        verdict=entry.get("verdict") or "green",
        classification=entry.get("classification"),
        verdict_script=entry.get("script"), in_universe=in_universe,
        duration_s=durations.get(ident), feature_key=feature_key,
        feature_path=feature_path, production_rels=production_rels,
        env_subkey_provider=provider, decl_deps=decl_deps,
        gd_index=gd_index, sha_cache=sha_cache)


# ───────────────── 耗时摘要（读数据文件，零 import 边） ─────────────────


def _duration_run_entries(runs) -> "list[tuple[float, dict]]":
    """runs → ``[(ts, durations)]``（非 dict 项跳过，缺 ts 记 0.0）。"""
    entries: "list[tuple[float, dict]]" = []
    for run in runs.values():
        if not isinstance(run, dict):
            continue
        ts = run.get("wall_ts")
        durs = run.get("durations")
        if not isinstance(durs, dict):
            continue
        entries.append((float(ts) if isinstance(ts, (int, float)) else 0.0,
                        durs))
    return entries


def _latest_durations(entries, t_start) -> "dict[str, float]":
    """时间升序吸收：早于 ``t_start`` 跳过；同身份取时间晚者。"""
    entries.sort(key=lambda e: e[0])
    out: "dict[str, float]" = {}
    for ts, durs in entries:
        if t_start is not None and ts < float(t_start) - 1e-6:
            continue
        for ident, seconds in durs.items():
            try:
                out[str(ident)] = float(seconds)
            except (TypeError, ValueError):
                continue
    return out


def load_duration_window(root, t_start=None) -> "dict[str, float]":
    """读 ``attr-durations-latest.json`` 时间窗内摘要 → {identity: 秒}；
    窗内多次 run 按时间晚者覆盖。文件缺失/坏 → 空表（无数据 = None 语义
    由调用方缺省承担）。"""
    p = Path(root) / DURATION_SUMMARY_REL
    if not p.is_file():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    runs = doc.get("runs") if isinstance(doc, dict) else None
    if not isinstance(runs, dict):
        return {}
    return _latest_durations(_duration_run_entries(runs), t_start)


# ───────────────── ingest_writeback（R4/H-6 驱动） ─────────────────


def _memoized_env_subkey_provider(provider, root=None):
    """MEDIUM-3/SEE-1806：同批写回内环境子键按（臂，车道）只求值一次；
    默认 provider 走 ``batch_env_subkey`` 共享一批评值上下文，自定义或
    打桩 provider 仍每槽位恰调一次（H-1；局部 memo 无模块级状态）。"""
    from godot_qa_toolkit.attrmap import ledger_key as _lk

    if provider is None:
        provider = _lk.env_subkey_provider
    if root is not None and _lk.is_default_env_subkey_provider(provider):
        provider = _lk.batch_env_subkey(root)
    memo: "dict[tuple[str, str], dict]" = {}

    def _memoized(root, arm, lane):
        slot = (str(arm), str(lane))
        if slot not in memo:
            memo[slot] = provider(root, arm, lane)
        return memo[slot]

    return _memoized


def _writeback_prep(root, full_arms, before_doc, after_doc, after_arms,
                    env_subkey_provider, t_start) -> dict:
    """写回预备（H-1：恰好一个共享索引与局部 sha_cache，求值次序不变）。"""
    from godot_qa_toolkit import gdself

    heads_before = ls.read_heads(root)
    durations = load_duration_window(root, t_start)
    deps = ls.load_decl_deps(root)
    provider = _memoized_env_subkey_provider(env_subkey_provider, root)
    target_files = [norm_rel(t) for t in _seq(after_doc, "target_files")]
    verdicts = _of(after_doc, "test_verdicts")
    inc = _of(after_doc, "increment")
    states = _of(after_doc, "arms_state")
    # H-1：整个写回恰好一个共享 gdself 索引与一个局部 sha_cache
    gd_index = gdself.build_index(root)
    sha_cache: "dict" = {}
    feature_rels: "dict[str, str]" = {}
    before_gh_arm = _get(_of(before_doc, "arms"), ARM_GHERKIN)
    need_gh_rels = isinstance(after_arms.get(ARM_GHERKIN), dict) or \
        _of(states, ARM_GHERKIN).get("state") == "invalid" or \
        (heads_before is None and isinstance(before_gh_arm, dict))
    if need_gh_rels:
        # 迁移时基线含 Gherkin 臂同样需要 feature_path 反查（H-6b）
        feature_rels = _feature_rels_of(root)
    return {"full_arms": full_arms, "heads_before": heads_before,
            "durations": durations, "deps": deps, "provider": provider,
            "target_files": target_files, "verdicts": verdicts,
            "inc": inc, "states": states, "gd_index": gd_index,
            "sha_cache": sha_cache, "feature_rels": feature_rels}


def _writeback_arm_records(root, before_doc, after_doc, after_arms,
                           prep) -> "tuple[list, list, list]":
    """两臂遍历：invalid 跳过、缺席对账、整臂重建、增量（次序不变）。"""
    records: "list[dict]" = []
    remove_methods: "list[str]" = []
    remove_scripts: "list[str]" = []
    for arm in (ARM_GUT, ARM_GHERKIN):
        # SEE-1806 批 4：Gherkin invalid/停用跳过该臂写回（防洗白）
        if arm == ARM_GHERKIN and \
                _of(prep["states"], arm).get("state") == "invalid":
            continue
        if arm == ARM_GHERKIN and gherkin_paused():
            continue
        payload = after_arms.get(arm)
        if not isinstance(payload, dict):
            if arm == ARM_GHERKIN:
                # H-6(d)：臂整体缺席时旧指针仍须对账剔除——空 payload
                # 走增量分支的对账段
                _recs, _rm, _rs = _incremental_arm_records(
                    root, arm, {}, before_doc, prep["inc"], prep["states"],
                    prep["verdicts"], prep["durations"],
                    prep["target_files"], prep["provider"], prep["deps"],
                    prep["heads_before"], gd_index=prep["gd_index"],
                    sha_cache=prep["sha_cache"],
                    feature_rels=prep["feature_rels"])
                remove_methods.extend(_rm)
                remove_scripts.extend(_rs)
            continue
        if arm in prep["full_arms"]:
            records.extend(records_from_arm(
                root, arm, payload, verdicts=prep["verdicts"],
                durations=prep["durations"],
                production_rels=prep["target_files"],
                env_subkey_provider=prep["provider"], decl_deps=prep["deps"],
                gd_index=prep["gd_index"], sha_cache=prep["sha_cache"],
                feature_rels=prep["feature_rels"]))
            continue
        arm_records, rm, rs = _incremental_arm_records(
            root, arm, payload, before_doc, prep["inc"], prep["states"],
            prep["verdicts"], prep["durations"], prep["target_files"],
            prep["provider"], prep["deps"], prep["heads_before"],
            gd_index=prep["gd_index"], sha_cache=prep["sha_cache"],
            feature_rels=prep["feature_rels"])
        records.extend(arm_records)
        remove_methods.extend(rm)
        remove_scripts.extend(rs)
    return records, remove_methods, remove_scripts


def _meta_unattributed(after_arms, prep) -> dict:
    """§SPEC-020：未归属名单入库时从引擎臂带进 heads meta；增量保守只
    增不减，整臂全量以产物为准（允许收紧）。"""
    gut_payload = _of(after_arms, ARM_GUT)
    if "unattributed_files" not in gut_payload:
        return {"unattributed_files": None} if \
            ARM_GUT in prep["full_arms"] else {}
    uf = list(_seq(gut_payload, "unattributed_files"))
    if ARM_GUT not in prep["full_arms"]:
        prev = _of(_of(prep["heads_before"], "meta"), "unattributed_files")
        uf = sorted(set(uf) | set(prev))
    return {"unattributed_files": uf}


def _writeback_meta(after_doc, after_arms, prep) -> dict:
    """meta 快照 + ``unattributed_files`` 合并 + 残键清理（§SPEC-020、
    LOW-6）。"""
    doc = after_doc or {}
    meta = {k: doc[k] for k in _META_KEYS if k in doc}
    meta.update(_meta_unattributed(after_arms, prep))
    states = meta.get("arms_state")
    if isinstance(states, dict) and \
            _of(states, ARM_GHERKIN).get("state") == "invalid":
        # 部分重跑失败：Gherkin 臂状态沿用旧值（无旧值则移除该臂状态）
        old_states = _of(_of(prep["heads_before"], "meta"), "arms_state")
        states = dict(states)
        if ARM_GHERKIN in old_states:
            states[ARM_GHERKIN] = old_states[ARM_GHERKIN]
        else:
            states.pop(ARM_GHERKIN, None)
        meta["arms_state"] = states
    if gherkin_paused():
        old_states = _of(_of(prep["heads_before"], "meta"), "arms_state")
        if isinstance(states, dict) and ARM_GHERKIN in old_states:
            states = dict(states)
            states[ARM_GHERKIN] = old_states[ARM_GHERKIN]
            meta["arms_state"] = states
    if "baseline_failures_meta" not in doc:
        # 全量产物无基线元数据 → 清残留（与引擎图键缺席同形）
        meta["baseline_failures_meta"] = None
    if "increment" not in doc:
        # LOW-6：全量产物无 increment 键 → 清残留（merge None=删键）
        meta["increment"] = None
    return meta


def _writeback_prune_arms(after_arms, full_arms):
    """整臂重建臂清单（payload 在场才可 prune；空集不传 prune）。"""
    prune = [a for a in (ARM_GUT, ARM_GHERKIN)
             if a in full_arms and isinstance(after_arms.get(a), dict)]
    return prune or None


def _file_identities_from(gd_index) -> dict:
    """共享 gdself 索引 → heads ``file_identities`` 快照。"""
    identities = {}
    for key, info in gd_index["files"].items():
        rel = str(info.get("res") or "").removeprefix("res://")
        identities[rel] = {"path": info.get("res"),
                           "class_name": info.get("class_name"),
                           "stem": info.get("stem"),
                           "autoload": info.get("autoload")}
    return identities


def _writeback_final_heads(root, after_doc, prep, remove_methods,
                           remove_scripts, heads) -> dict:
    """收口指针提交：显式剔除、顶层键、``file_identities`` 刷新（提交
    次序与原实现一致）。"""
    if remove_methods or remove_scripts:
        heads = ls.merge_heads(root, {"remove_methods":
                                      sorted(set(remove_methods)),
                                      "remove_scripts":
                                      sorted(set(remove_scripts))})
    heads = ls.merge_heads(root, {
        "target_files": list(_seq(after_doc, "target_files")),
        "instrumentable_lines": _of(after_doc, "instrumentable_lines"),
        "calibration": {"increments_since_full":
                        int(_get(prep["inc"], "increments_since_full")
                            or 0)}})
    if ARM_GUT in prep["full_arms"] and prep["gd_index"] is not None:
        heads = ls.merge_heads(root, {"file_identities":
                                      _file_identities_from(
                                          prep["gd_index"])})
    return heads


def ingest_writeback(project_root, before_doc, after_doc, full_arms, *,
                     env_subkey_provider=None, t_start=None) -> dict:
    """刷新产物 → 账本写回（首轮懒迁移）。

    - ``full_arms`` 臂整臂重建并以 ``prune_arms`` 剔除消失身份（R4）；
      其余臂只更新本轮跑成部分 + 零命中清边，未重跑记录不动（防洗白）；
    - 无 ``heads`` 首次走增量：未整臂重跑臂全量继承基线身份（H-6(b)）；
    - ``target_files``/``instrumentable_lines``/``meta``/``calibration``
      写 ``heads``；``file_identities`` 在含 ``gut_full`` 全量时刷新；
    - 环境子键批内按（臂，车道）至多求值一次（MEDIUM-3）；
    - Gherkin ``invalid``：跳过该臂（旧指针与臂状态沿用旧值，不整臂剔）。

    返回写回后的 ``heads``。"""
    root = str(Path(project_root).resolve())
    after_arms = _of(after_doc, "arms")
    if not isinstance(after_arms, dict) or \
            not isinstance(after_arms.get(ARM_GUT), dict):
        return ls.read_heads(root) or {}
    arms = set(map(str, full_arms or ()))
    prep = _writeback_prep(root, arms, before_doc, after_doc, after_arms,
                           env_subkey_provider, t_start)
    records, remove_methods, remove_scripts = _writeback_arm_records(
        root, before_doc, after_doc, after_arms, prep)
    before_content = _of(_of(prep.get("heads_before"), "meta"),
                         "production_content_sha256")
    records.extend(_lk.refresh_content_inputs(
        root, before_content, _of(after_doc, "production_content_sha256"),
        records, prep["sha_cache"]))
    meta = _writeback_meta(after_doc, after_arms, prep)
    heads = ls.put_records(
        root, records, meta_updates=meta,
        prune_arms=_writeback_prune_arms(after_arms, prep["full_arms"]))
    return _writeback_final_heads(root, after_doc, prep, remove_methods,
                                  remove_scripts, heads)


def _incremental_arm_records(root, arm, payload, before_doc, inc, states,
                             verdicts, durations, target_files, provider,
                             deps, heads_before, *, gd_index=None,
                             sha_cache=None, feature_rels=None):
    """未整臂重跑臂：只更新本轮实际跑成部分，零命中身份补建清边。

    - GUT：``ran_bases``（rerun_scripts basename − 超时/错误排除）子集
      记录自 after 臂重写；本轮重跑集合内、在 verdicts 而不在行表的
      身份（红绿同样处理，H-6(a)）与零命中夹具窗口（H-6(c)）补
      ``lines={}`` 清边；``dropped_scripts`` 身份显式剔除；未重跑记录
      不动。
    - Gherkin：本轮 ``state=="invalid"`` → 整臂指针剔除；重跑 feature
      子集更新；``dropped`` 与反查不到 rel 的身份显式剔除（H-2）。
      首次迁移（无 heads）时该臂基线身份全量继承（H-6(b)）。
    - 首次接增量（无 heads）：未重跑身份用 before_doc 快照 sha 初始化
      基线记录 ``input_files``（不用当前盘 sha 洗白）。"""
    if arm == ARM_GHERKIN:
        return _incremental_gherkin_arm(root, arm, payload, before_doc,
                                        inc, states, verdicts, durations,
                                        target_files, provider, deps,
                                        heads_before, gd_index=gd_index,
                                        sha_cache=sha_cache,
                                        feature_rels=feature_rels)
    return _incremental_gut_arm(root, arm, payload, before_doc, inc, states,
                                verdicts, durations, target_files, provider,
                                deps, heads_before, gd_index=gd_index,
                                sha_cache=sha_cache)


def _incremental_gherkin_arm(root, arm, payload, before_doc, inc, states,
                             verdicts, durations, target_files, provider,
                             deps, heads_before, *, gd_index=None,
                             sha_cache=None, feature_rels=None):
    """未整臂重跑的 Gherkin 臂：invalid 整臂剔除（S7，夹具窗口指针在
    script_heads）、重跑重建、对账、首次迁移继承（H-6(b)）。各段以编排
    器作用域内的闭包实现（捕获本批共享上下文）。"""
    records: "list[dict]" = []
    remove_methods: "list[str]" = []
    remove_scripts: "list[str]" = []
    t2l = _of(payload, "test_to_lines")
    s2l = _of(payload, "script_to_lines")
    t2f = _of(payload, "test_to_functions")
    s2f = _of(payload, "script_to_functions")
    rerun = {str(k) for k in _seq(inc, "gherkin_rerun_features")}
    dropped = {str(k) for k in _seq(inc, "gherkin_dropped_features")}
    seen_gh: "set[str]" = set()
    from godot_qa_toolkit.attrmap.ledger_evidence import has_identity_evidence as _has_ev
    _row_idents = {str(k) for k in t2l} | {str(k) for k in s2l}
    _verdict_idents = {str(k) for k in verdicts}

    def _rebuild(ident, lane, stale):
        by_rel = {} if stale else ((t2l.get(ident) if lane == LANE_TEST
                                    else s2l.get(ident)) or {})
        fns = () if stale else _seq(
            t2f if lane == LANE_TEST else s2f, ident)
        entry = _of(verdicts, ident) if lane == LANE_TEST else {}
        records.append(_record_for_ident(
            root, arm, lane, ident, by_rel, entry, durations, target_files,
            provider, deps, feature_rels or {}, gd_index=gd_index,
            sha_cache=sha_cache, functions=fns, in_universe=not stale))

    def _pass_ident(ident, key):
        fpath = _get(feature_rels, key)
        if key in dropped or (key in rerun and fpath is None):
            # H-2：重跑但反查不到盘上 rel（feature 已删/键漂移）→
            # 显式剔除旧指针（S8：夹具车道送 script_heads），不建
            # feature_path=None 的记录
            (remove_methods if ident in t2l
             else remove_scripts).append(ident)
            seen_gh.add(ident)
        elif key in rerun:
            lane = LANE_TEST if ident in t2l else LANE_SCRIPT
            _rebuild(ident, lane, stale=False)
            seen_gh.add(ident)

    def _heads_reconcile():
        # H-6(d)/S5a+S5b：旧指针对账——dropped 从所在表移除、rerun
        # 未处理的补 lines={} 替换（feature_path 反查不到则移除）
        def _one(ident, key, bucket):
            if key in dropped:
                bucket.append(ident)
                seen_gh.add(ident)
            elif key in rerun:
                lane = LANE_TEST if "::" in ident else LANE_SCRIPT
                table = ("method_heads" if lane == LANE_TEST
                         else "script_heads")
                if _get(feature_rels, key) is None:
                    bucket.append(ident)
                elif not _has_ev(
                        ident, table=table, row_idents=_row_idents,
                        verdict_idents=_verdict_idents,
                        executed=set(), pairs=set()):
                    return
                else:
                    _rebuild(ident, lane, stale=True)
                seen_gh.add(ident)

        for table, bucket in (("method_heads", remove_methods),
                              ("script_heads", remove_scripts)):
            for ident in _of(heads_before, table):
                ident = str(ident)
                if arm_of(ident) != arm or ident in seen_gh:
                    continue
                key = ident.partition("::")[0].rsplit("/", 1)[-1]
                _one(ident, key, bucket)

    for ident in list(t2l) + list(s2l):
        ident = str(ident)
        key = ident.partition("::")[0].rsplit("/", 1)[-1]
        _pass_ident(ident, key)
    _heads_reconcile()
    if heads_before is None and isinstance(before_doc, dict):
        # H-6(b)：首次迁移——基线身份全量继承（rerun/drop 之外全部）
        before_payload = _of(_of(before_doc, "arms"), arm)
        before_verdicts = _of(before_doc, "test_verdicts")
        records.extend(_inherited_records(
            root, arm, before_payload, before_doc, before_verdicts,
            target_files, provider, deps, set(rerun), set(dropped), seen_gh,
            gd_index=gd_index, sha_cache=sha_cache,
            feature_rels=feature_rels))
    return records, remove_methods, remove_scripts


def _incremental_gut_arm(root, arm, payload, before_doc, inc, states,
                         verdicts, durations, target_files, provider,
                         deps, heads_before, *, gd_index=None,
                         sha_cache=None):
    """未整臂重跑的 GUT 臂：ran 重建、零命中清边、旧指针对账、继承
    （H-6(a)–(d)）。各段为编排器作用域内闭包（捕获本批共享上下文）。"""
    ran_bases, dropped_scripts = _gut_ran_context(inc, states)
    inherit = heads_before is None and isinstance(before_doc, dict)
    before_payload = _of(_of(before_doc, "arms"), arm)
    seen: "set[str]" = set()
    records: "list[dict]" = []
    remove_methods: "list[str]" = []
    remove_scripts: "list[str]" = []
    t2l = _of(payload, "test_to_lines")
    s2l = _of(payload, "script_to_lines")
    t2f = _of(payload, "test_to_functions")
    s2f = _of(payload, "script_to_functions")
    from godot_qa_toolkit.attrmap.ledger_evidence import (
        execution_evidence as _exec_ev, has_identity_evidence as _has_ev,
    )
    _executed, _pairs = _exec_ev(inc)
    _row_idents = {str(k) for k in t2l} | {str(k) for k in s2l}
    _verdict_idents = {str(k) for k in verdicts}

    def _ev(ident, table):
        return _has_ev(ident, table=table, row_idents=_row_idents,
                       verdict_idents=_verdict_idents,
                       executed=_executed, pairs=_pairs)

    def _build(ident, lane, by_rel, entry, fns, in_universe):
        records.append(_record_for_ident(
            root, arm, lane, ident, by_rel, entry, durations, target_files,
            provider, deps, {}, gd_index=gd_index, sha_cache=sha_cache,
            functions=fns, in_universe=in_universe))

    def _table_records():
        def _drop(ident, lane):
            seen.add(ident)
            (remove_scripts if lane == LANE_SCRIPT else
             remove_methods).append(ident)

        for lane, table, fns in ((LANE_TEST, t2l, t2f),
                                 (LANE_SCRIPT, s2l, s2f)):
            for ident, by_rel in sorted(table.items()):
                ident = str(ident)
                base = Path(ident.partition("::")[0]).name
                if base in dropped_scripts:
                    _drop(ident, lane)
                    continue
                if base not in ran_bases:
                    # DEF-6（H-6(b)）：未重跑身份不入 seen——产物行表携带
                    # 的旧行不得挡住首次迁移继承（判定/行覆盖由继承取写
                    # 回前原值，不按当前盘重算）
                    continue
                seen.add(ident)
                entry = _of(verdicts, ident) if lane == LANE_TEST else {}
                _build(ident, lane, by_rel or {}, entry,
                       _seq(fns, ident), True)

    def _zero_hit_verdicts():
        # H-6(a)：verdicts 红绿同样处理
        for ident, entry in sorted(verdicts.items()):
            ident = str(ident)
            if arm_of(ident) != arm or ident in seen:
                continue
            base = Path(ident.partition("::")[0]).name
            if base in ran_bases:
                _build(ident, LANE_TEST, {}, entry, _seq(t2f, ident), False)
                seen.add(ident)

    def _zero_hit_scripts():
        # H-6(c)：夹具窗口（after 行表空键或基线有而产物已清键）
        before_s2l = _of(_of(_of(before_doc, "arms"), arm),
                         "script_to_lines")
        for ident in sorted(set(s2l) | set(before_s2l)):
            if ident in seen:
                continue
            base = Path(ident.partition("::")[0]).name
            if base in ran_bases and _ev(ident, "script_heads"):
                _build(ident, LANE_SCRIPT, {}, {}, _seq(s2f, ident), False)
                seen.add(ident)

    def _heads_reconcile():
        # H-6(d)/S5a+S5b：剔除集合从所在表移除；重跑集合未处理的补
        # lines={} 替换旧指针（判定取产物 verdicts，没有就绿）。
        # dropped_scripts 是完整 rel（SEE-1817：收 basename 会在同名
        # 碰撞下误清幸存脚本）；rerun_scripts 才是 basename 口径。
        def _one(ident, table, bucket):
            script_seg = ident.partition("::")[0]
            if script_seg.removeprefix("res://") in dropped_scripts:
                bucket.append(ident)
                seen.add(ident)
            elif Path(script_seg).name in ran_bases:
                if not _ev(ident, table):
                    # 无执行证据（不在行表/判定表/rerun_executions）：
                    # 旧指针不动，不补零行新记录
                    return
                entry = _of(verdicts, ident) if table == \
                    "method_heads" else {}
                _build(ident,
                       LANE_TEST if table == "method_heads"
                       else LANE_SCRIPT, {}, entry,
                       _seq(t2f, ident) or _seq(s2f, ident), False)
                seen.add(ident)

        for table, bucket in (("method_heads", remove_methods),
                              ("script_heads", remove_scripts)):
            for ident in _of(heads_before, table):
                ident = str(ident)
                if arm_of(ident) != arm or ident in seen:
                    continue
                _one(ident, table, bucket)

    _table_records()
    _zero_hit_verdicts()
    _zero_hit_scripts()
    _heads_reconcile()
    if inherit:
        before_verdicts = _of(before_doc, "test_verdicts")
        records.extend(_inherited_records(
            root, arm, before_payload, before_doc, before_verdicts,
            target_files, provider, deps, ran_bases, dropped_scripts, seen,
            gd_index=gd_index, sha_cache=sha_cache))
    return records, remove_methods, remove_scripts


def _gut_ran_context(inc, states) -> "tuple[set, set]":
    """GUT 增量口径：``ran_bases``（rerun basename − 超时/错误排除）与
    ``dropped_scripts``。"""
    rerun_bases = {Path(s).name for s in _seq(inc, "rerun_scripts")}
    excluded = {Path(t).name
                for t in _seq(_of(states, ARM_GUT), "excluded_tests")}
    errored = {Path(str(e.get("script") or "")).name
               for e in _seq(inc, "rerun_executions")
               if e.get("error_kind")}
    ran_bases = rerun_bases - excluded - errored
    dropped_scripts = {str(s) for s in _seq(inc, "dropped_scripts")}
    return ran_bases, dropped_scripts


def _snapshot_digest(before_doc, rel):
    for key in ("file_sha256", "tests_face",
                "production_content_sha256"):
        val = _get(_of(before_doc, key), rel)
        if isinstance(val, str) and val:
            return val
    return None


def _inherit_snapshot_inputs(before_doc, rec) -> dict:
    """input_files 逐键取写回前快照 sha（保留键原样，缺键回落当前盘）。"""
    inputs = {}
    for rel in rec.get("input_files") or {}:
        if rel == DECL_RESERVED_KEY:
            inputs[rel] = rec["input_files"][rel]
        else:
            snap = _snapshot_digest(before_doc, rel)
            inputs[rel] = snap if snap is not None \
                else rec["input_files"][rel]
    return inputs


def _inherited_line_records(root, arm, before_payload, before_doc,
                            before_verdicts, target_files, provider, deps,
                            ran_bases, dropped_keys, seen, *,
                            gd_index=None, sha_cache=None,
                            feature_rels=None) -> list:
    """行表身份继承（未重跑、未删除）；input 取写回前快照防洗白。
    dropped_keys 口径随臂：GUT 是完整 rel（C3-R24/决策 16，同名幸存者
    不受牵连——SEE-1817），Gherkin 是 feature 键。"""
    records: "list[dict]" = []
    t2l = _of(before_payload, "test_to_lines")
    s2l = _of(before_payload, "script_to_lines")
    t2f = _of(before_payload, "test_to_functions")
    s2f = _of(before_payload, "script_to_functions")
    for lane, table, fns in ((LANE_TEST, t2l, t2f),
                             (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            ident = str(ident)
            if ident in seen:
                continue
            script_seg = ident.partition("::")[0]
            if Path(script_seg).name in ran_bases:
                continue
            if script_seg.startswith("gherkin://"):
                if Path(script_seg).name in dropped_keys:
                    continue
            elif script_seg.removeprefix("res://") in dropped_keys:
                continue
            rec = _record_for_ident(
                root, arm, lane, ident, by_rel or {},
                _of(before_verdicts, ident), {}, target_files, provider,
                deps, feature_rels, gd_index=gd_index, sha_cache=sha_cache,
                functions=_seq(fns, ident), in_universe=True)
            rec["input_files"] = _inherit_snapshot_inputs(before_doc, rec)
            rec["key"] = compute_record_key(
                rec["identity"], rec["command_shape"], rec["input_files"],
                env_subkey=rec.get("env_subkey"))
            records.append(rec)
            seen.add(ident)
    return records


def _inherited_red_records(root, arm, before_payload, before_verdicts,
                           target_files, provider, deps, seen, records, *,
                           gd_index=None, sha_cache=None,
                           feature_rels=None) -> None:
    """verdicts 红原始键（该臂不在行表）继承为宇宙外记录。"""
    t2l = _of(before_payload, "test_to_lines")
    s2l = _of(before_payload, "script_to_lines")
    for ident, entry in sorted(before_verdicts.items()):
        ident = str(ident)
        if entry.get("verdict") != "red" or ident in seen:
            continue
        if ident in t2l or ident in s2l:
            continue
        if arm_of(ident) != arm:
            continue
        records.append(_record_for_ident(
            root, arm, LANE_TEST, ident, {}, entry, {}, target_files,
            provider, deps, feature_rels, gd_index=gd_index,
            sha_cache=sha_cache, in_universe=False))
        seen.add(ident)


def _inherited_records(root, arm, before_payload, before_doc, before_verdicts,
                       target_files, provider, deps, ran_bases,
                       dropped_scripts, seen, *, gd_index=None,
                       sha_cache=None, feature_rels=None):
    """首次接增量的继承记录（H-6(b)）：两车道行表身份 **与 verdicts 中
    该臂不在行表的红原始键** 全部继承；input_files 取 before_doc 快照
    sha（缺键回落当前盘一次）；未重跑、未删除身份才继承。
    ``ran_bases``/``dropped_scripts`` 口径随臂（同
    ``_inherited_line_records`` 的 ``dropped_keys``）：GUT 是 rerun
    basename 与完整 rel，Gherkin 是 feature 键。"""
    records: "list[dict]" = []
    records.extend(_inherited_line_records(
        root, arm, before_payload, before_doc, before_verdicts,
        target_files, provider, deps, ran_bases,
        {str(s) for s in (dropped_scripts or ())}, seen,
        gd_index=gd_index, sha_cache=sha_cache,
        feature_rels=feature_rels or {}))
    _inherited_red_records(root, arm, before_payload, before_verdicts,
                           target_files, provider, deps, seen, records,
                           gd_index=gd_index, sha_cache=sha_cache,
                           feature_rels=feature_rels or {})
    return records
