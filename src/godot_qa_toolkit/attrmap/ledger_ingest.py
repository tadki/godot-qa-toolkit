"""SEE-1805 §3.2：账本写回（R4 ``full_arms`` 驱动、H-6 全身份覆盖）。

自 ``ledger_key`` 拆出（行数硬线）：``ingest_writeback`` 及其增量/继承
辅助、``records_from_arm`` 族、耗时窗口读取。单向链
``ledger_store → ledger_key → ledger_ingest``（本模块可 import
ledger_key 公开名与 ``_norm_rel``/``arm_of`` 模内助手，``ledger_key``
不模块级回 import 本模块——D4 无环）。

H-6 三处全覆盖（增量与迁移写回后投影各表 == 产物各表）：
- (a) 本轮重跑集合内、在产物 ``test_verdicts`` 而不在产物行表的身份
  （红绿同样处理）一律补 ``lines={}`` 新记录替换旧指针——重跑转红且
  零行不再滞留旧绿记录；
- (b) 无 ``heads`` 首次走增量时，每条未整臂重跑臂把基线文档全部身份
  继承进账本（两车道行表 + verdicts 中该臂不在行表的红原始键；
  Gherkin 用 ``feature_rels`` 解析 ``feature_path``；``input_files``
  取基线快照不洗白；已重跑与已剔除不继承）；
- (c) 夹具窗口车道零命中同样补 ``lines={}`` 新记录（after 行表空键或
  基线有而产物已清键两形态）。
LOW-6：产物无 ``increment`` 键时清 ``meta.increment``（merge None=删
键），投影不再导出过期增量块。"""

from __future__ import annotations

import json
from pathlib import Path

from . import ledger_store as ls
from .ledger_key import (_norm_rel, arm_of, compute_record_key,
                         env_subkey_provider)
from .ledger_store import (ARM_GHERKIN, ARM_GUT, DECL_RESERVED_KEY,
                           LANE_SCRIPT, LANE_TEST)

DURATION_SUMMARY_REL = ".qa-cache/attr-durations-latest.json"

_META_KEYS = ("arms_state", "file_sha256", "tests_face", "feature_sha256",
              "production_content_sha256", "recipe_hash_pristine",
              "report_recipe_hash", "recipe_buildable", "causal",
              "identity_collisions", "gherkin_scenarios",
              "gherkin_unmapped_identities", "increment", "notes",
              "baseline_failures_meta")


# ───────────────── 记录生成（臂 → 记录） ─────────────────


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
    t2l = (arm_payload or {}).get("test_to_lines") or {}
    s2l = (arm_payload or {}).get("script_to_lines") or {}
    t2f = (arm_payload or {}).get("test_to_functions") or {}
    s2f = (arm_payload or {}).get("script_to_functions") or {}
    feature_rels = feature_rels if feature_rels is not None \
        else _feature_rels_of(root) if arm_name == ARM_GHERKIN else {}
    out: "list[dict]" = []
    for lane, table, fns in ((LANE_TEST, t2l, t2f), (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            entry = (verdicts.get(ident) or {}) if lane == LANE_TEST else {}
            out.append(_record_for_ident(
                root, arm_name, lane, ident, by_rel or {},
                entry, durations or {},
                production_rels, env_subkey_provider, decl_deps,
                feature_rels, gd_index=gd_index, sha_cache=sha_cache,
                functions=fns.get(ident) or (),
                in_universe=True))
    for ident, entry in sorted(verdicts.items()):
        if entry.get("verdict") != "red" or ident in t2l:
            continue
        if arm_of(ident) != arm_name:
            continue
        out.append(_record_for_ident(
            root, arm_name, LANE_TEST, ident, {}, entry, durations or {},
            production_rels, env_subkey_provider, decl_deps, feature_rels,
            gd_index=gd_index, sha_cache=sha_cache,
            functions=t2f.get(ident) or (), in_universe=False))
    return out


def _feature_rels_of(root) -> "dict[str, str]":
    """feature key → 盘上 rel（H-2：一次反查全账本共享，绝不逐记录读）。"""
    from ..map_facts import features_disk_sha256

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
        from ..map_facts import gherkin_feature_of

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


# ───────────────── ingest_writeback（R4/H-6 驱动） ─────────────────


def _memoized_env_subkey_provider(provider):
    """MEDIUM-3：同批写回内环境子键按（臂，车道）只求值一次——两面配方
    摘要不随记录数重复算（KOL 规模数千条记录此前每条重算一次）；
    provider 同参同值语义不变，仅调用次数收敛。局部 memo 不跨求值，
    无模块级可变状态（与 S1 ``sha_cache`` 同口径）。"""
    if provider is None:
        from .ledger_key import env_subkey_provider as _default

        provider = _default
    memo: "dict[tuple[str, str], dict]" = {}

    def _memoized(root, arm, lane):
        slot = (str(arm), str(lane))
        if slot not in memo:
            memo[slot] = provider(root, arm, lane)
        return memo[slot]

    return _memoized


def ingest_writeback(project_root, before_doc, after_doc, full_arms, *,
                     env_subkey_provider=None, t_start=None) -> dict:
    """刷新产物 → 账本写回（首轮懒迁移）。

    - ``after_doc`` 无 ``arms.gut_full`` dict → 不动作返回 ``read_heads``；
    - ``full_arms`` 中的臂整臂全量重建记录并以 ``prune_arms`` 剔除消失
      身份（R4）；未整臂重跑臂只更新本轮实际跑成部分 + 零命中身份清边
      （H-6(a)(c)，红绿同样处理），未重跑记录指针与 ``input_files``
      一律不动（防洗白）；
    - 无 ``heads`` 首次走增量：每条未整臂重跑臂全量继承基线身份
      （H-6(b)，含 verdicts 红原始键与 Gherkin ``feature_path``）；
    - ``target_files``/``instrumentable_lines`` 写 ``heads`` 顶层（11.1）；
      ``meta`` 快照 + ``calibration`` 更新；产物无 ``increment`` 键时清
      ``meta.increment``（LOW-6）；
    - ``file_identities`` 在含 ``gut_full`` 的 ``full_arms`` 时复用本轮
      共享 ``gdself`` 索引刷新（H-1：整个写回恰好建一次索引）；
    - 环境子键经批内 memo 按（臂，车道）至多求值一次（MEDIUM-3：
      配方摘要不随记录数重算）；
    - Gherkin 臂 ``state=="invalid"`` 时按 ``heads_before`` 旧指针整臂
      剔除（H-2：判定先于 payload 在场检查）。

    返回写回后的 ``heads``。"""
    from .. import gdself

    root = str(Path(project_root).resolve())
    after_arms = (after_doc or {}).get("arms")
    if not isinstance(after_arms, dict) or \
            not isinstance(after_arms.get(ARM_GUT), dict):
        return ls.read_heads(root) or {}
    full_arms = {str(a) for a in (full_arms or ())}
    heads_before = ls.read_heads(root)
    durations = load_duration_window(root, t_start)
    deps = ls.load_decl_deps(root)
    provider = _memoized_env_subkey_provider(env_subkey_provider)
    target_files = [_norm_rel(t)
                    for t in ((after_doc or {}).get("target_files") or ())]
    verdicts = (after_doc or {}).get("test_verdicts") or {}
    inc = (after_doc or {}).get("increment") or {}
    states = (after_doc or {}).get("arms_state") or {}
    # H-1：整个写回恰好一个共享 gdself 索引与一个局部 sha_cache
    gd_index = gdself.build_index(root)
    sha_cache: "dict" = {}
    feature_rels: "dict[str, str]" = {}
    before_gh_arm = ((before_doc or {}).get("arms") or {}).get(ARM_GHERKIN)
    need_gh_rels = isinstance(after_arms.get(ARM_GHERKIN), dict) or \
        (states.get(ARM_GHERKIN) or {}).get("state") == "invalid" or \
        (heads_before is None and isinstance(before_gh_arm, dict))
    if need_gh_rels:
        # 迁移时基线含 Gherkin 臂同样需要 feature_path 反查（H-6b）
        feature_rels = _feature_rels_of(root)
    records: "list[dict]" = []
    remove_methods: "list[str]" = []
    remove_scripts: "list[str]" = []
    for arm in (ARM_GUT, ARM_GHERKIN):
        # H-2：invalid 判定先于 payload 在场检查——invalid 臂可能不在
        # after_arms 出场，旧指针仍须整臂剔除
        if arm == ARM_GHERKIN and \
                (states.get(arm) or {}).get("state") == "invalid":
            for table, bucket in (("method_heads", remove_methods),
                                  ("script_heads", remove_scripts)):
                for ident in ((heads_before or {}).get(table) or {}):
                    if arm_of(ident) == ARM_GHERKIN:
                        bucket.append(str(ident))
            continue
        payload = after_arms.get(arm)
        if not isinstance(payload, dict):
            if arm == ARM_GHERKIN:
                # H-6(d)：臂整体缺席（dropped/invalid 后不出场）时旧
                # 指针仍须对账剔除——空 payload 走增量分支的对账段
                _recs, _rm, _rs = _incremental_arm_records(
                    root, arm, {}, before_doc, inc, states, verdicts,
                    durations, target_files, provider, deps, heads_before,
                    gd_index=gd_index, sha_cache=sha_cache,
                    feature_rels=feature_rels)
                remove_methods.extend(_rm)
                remove_scripts.extend(_rs)
            continue
        if arm in full_arms:
            records.extend(records_from_arm(
                root, arm, payload, verdicts=verdicts, durations=durations,
                production_rels=target_files,
                env_subkey_provider=provider, decl_deps=deps,
                gd_index=gd_index, sha_cache=sha_cache,
                feature_rels=feature_rels))
            continue
        arm_records, rm, rs = _incremental_arm_records(
            root, arm, payload, before_doc, inc, states, verdicts,
            durations, target_files, provider, deps, heads_before,
            gd_index=gd_index, sha_cache=sha_cache,
            feature_rels=feature_rels)
        records.extend(arm_records)
        remove_methods.extend(rm)
        remove_scripts.extend(rs)
    meta = {k: (after_doc or {}).get(k) for k in _META_KEYS
            if k in (after_doc or {})}
    gut_payload = after_arms.get(ARM_GUT) or {}
    if "unattributed_files" in gut_payload:
        # SEE-1813 §SPEC-020：未归属事件账本测不了，名单在入库时从引擎臂
        # 带进 heads meta。增量写回保守只增不减（并回既有 meta 名单）；
        # 整臂全量写回以产物为准（允许收紧）。
        uf = list(gut_payload.get("unattributed_files") or [])
        if ARM_GUT not in full_arms:
            prev = ((heads_before or {}).get("meta") or {}).get(
                "unattributed_files") or []
            uf = sorted(set(uf) | set(prev))
        meta["unattributed_files"] = uf
    elif ARM_GUT in full_arms:
        meta["unattributed_files"] = None
    if "baseline_failures_meta" not in (after_doc or {}):
        # 全量产物无基线元数据 → 清残留（与引擎图键缺席同形）
        meta["baseline_failures_meta"] = None
    if "increment" not in (after_doc or {}):
        # LOW-6：全量产物无 increment 键 → 清残留（merge None=删键）
        meta["increment"] = None
    prune = [a for a in (ARM_GUT, ARM_GHERKIN)
             if a in full_arms and isinstance(after_arms.get(a), dict)]
    heads = ls.put_records(root, records, meta_updates=meta,
                           prune_arms=prune or None)
    if remove_methods or remove_scripts:
        heads = ls.merge_heads(root, {"remove_methods":
                                      sorted(set(remove_methods)),
                                      "remove_scripts":
                                      sorted(set(remove_scripts))})
    heads = ls.merge_heads(root, {
        "target_files": list((after_doc or {}).get("target_files") or []),
        "instrumentable_lines": dict(
            (after_doc or {}).get("instrumentable_lines") or {}),
        "calibration": {"increments_since_full":
                        int(inc.get("increments_since_full") or 0)}})
    if ARM_GUT in full_arms and gd_index is not None:
        identities = {}
        for key, info in gd_index["files"].items():
            rel = str(info.get("res") or "").removeprefix("res://")
            identities[rel] = {"path": info.get("res"),
                               "class_name": info.get("class_name"),
                               "stem": info.get("stem"),
                               "autoload": info.get("autoload")}
        heads = ls.merge_heads(root, {"file_identities": identities})
    return heads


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
    remove_methods: "list[str]" = []
    remove_scripts: "list[str]" = []
    records: "list[dict]" = []
    t2l = payload.get("test_to_lines") or {}
    s2l = payload.get("script_to_lines") or {}
    t2f = payload.get("test_to_functions") or {}
    s2f = payload.get("script_to_functions") or {}
    if arm == ARM_GHERKIN:
        gh_state = (states.get(arm) or {})
        if gh_state.get("state") == "invalid":
            # S7：整臂剔除按车道分流（夹具窗口指针在 script_heads）
            for ident in t2l:
                remove_methods.append(str(ident))
            for ident in s2l:
                remove_scripts.append(str(ident))
            return records, remove_methods, remove_scripts
        rerun = {str(k) for k in (inc.get("gherkin_rerun_features") or ())}
        dropped = {str(k) for k in
                   (inc.get("gherkin_dropped_features") or ())}
        seen_gh: "set[str]" = set()
        for ident in list(t2l) + list(s2l):
            ident = str(ident)
            key = ident.partition("::")[0].rsplit("/", 1)[-1]
            fpath = (feature_rels or {}).get(key)
            if key in dropped or (key in rerun and fpath is None):
                # H-2：重跑但反查不到盘上 rel（feature 已删/键漂移）→
                # 显式剔除旧指针（S8：夹具车道送 script_heads），不建
                # feature_path=None 的记录
                (remove_methods if ident in t2l
                 else remove_scripts).append(ident)
                seen_gh.add(ident)
            elif key in rerun:
                lane = LANE_TEST if ident in t2l else LANE_SCRIPT
                by_rel = t2l.get(ident) if lane == LANE_TEST \
                    else s2l.get(ident)
                fns = (t2f if lane == LANE_TEST else s2f).get(ident) or ()
                entry = (verdicts.get(ident) or {}) if lane == LANE_TEST \
                    else {}
                records.append(_record_for_ident(
                    root, arm, lane, ident, by_rel or {},
                    entry, durations,
                    target_files, provider, deps, feature_rels or {},
                    gd_index=gd_index, sha_cache=sha_cache, functions=fns,
                    in_universe=True))
                seen_gh.add(ident)
        # H-6(d)/S5a+S5b：旧指针对账（Gherkin）——剔除集合（dropped）
        # 从所在表移除；重跑集合（rerun）未处理的补 lines={} 替换
        # （feature_path 反查不到则移除）
        for table, bucket in (("method_heads", remove_methods),
                              ("script_heads", remove_scripts)):
            for ident in ((heads_before or {}).get(table) or {}):
                ident = str(ident)
                if arm_of(ident) != arm or ident in seen_gh:
                    continue
                key = ident.partition("::")[0].rsplit("/", 1)[-1]
                if key in dropped:
                    bucket.append(ident)
                    seen_gh.add(ident)
                elif key in rerun:
                    fpath = (feature_rels or {}).get(key)
                    lane = LANE_TEST if "::" in ident else LANE_SCRIPT
                    if fpath is None:
                        bucket.append(ident)
                    else:
                        entry = (verdicts.get(ident) or {}) \
                            if lane == LANE_TEST else {}
                        records.append(_record_for_ident(
                            root, arm, lane, ident, {}, entry, durations,
                            target_files, provider, deps, feature_rels or {},
                            gd_index=gd_index, sha_cache=sha_cache,
                            in_universe=False))
                    seen_gh.add(ident)
        if heads_before is None and isinstance(before_doc, dict):
            # H-6(b)：首次迁移——Gherkin 基线身份全量继承（rerun/drop
            # 之外全部；seen 只含本轮已重写/已剔除身份）
            before_payload = ((before_doc or {}).get("arms") or {})
            before_payload = before_payload.get(arm) or {}
            before_verdicts = (before_doc or {}).get("test_verdicts") or {}
            records.extend(_inherited_records(
                root, arm, before_payload, before_doc, before_verdicts,
                target_files, provider, deps, set(rerun),
                set(dropped), seen_gh,
                gd_index=gd_index, sha_cache=sha_cache,
                feature_rels=feature_rels))
        return records, remove_methods, remove_scripts
    rerun_scripts = [str(s) for s in (inc.get("rerun_scripts") or ())]
    rerun_bases = {Path(s).name for s in rerun_scripts}
    excluded = {Path(t).name for t in
                ((states.get(ARM_GUT) or {}).get("excluded_tests") or ())}
    errored = {Path(str(e.get("script") or "")).name
               for e in (inc.get("rerun_executions") or ())
               if e.get("error_kind")}
    ran_bases = rerun_bases - excluded - errored
    dropped_scripts = {str(s) for s in (inc.get("dropped_scripts") or ())}
    inherit = heads_before is None and isinstance(before_doc, dict)
    before_payload = ((before_doc or {}).get("arms") or {}).get(arm) or {}
    seen: "set[str]" = set()
    for lane, table, fns in ((LANE_TEST, t2l, t2f),
                             (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            ident = str(ident)
            base = Path(ident.partition("::")[0]).name
            if base in dropped_scripts:
                seen.add(ident)
                (remove_scripts if lane == LANE_SCRIPT else
                 remove_methods).append(ident)
                continue
            if base not in ran_bases:
                # DEF-6（H-6(b)）：未重跑身份不入 seen——产物行表携带的
                # 旧行不得挡住首次迁移继承（判定/行覆盖由继承取写回前
                # 原值，不按当前盘重算）
                continue
            seen.add(ident)
            entry = (verdicts.get(ident) or {}) if lane == LANE_TEST else {}
            records.append(_record_for_ident(
                root, arm, lane, ident, by_rel or {},
                entry, durations, target_files,
                provider, deps, {},
                gd_index=gd_index, sha_cache=sha_cache,
                functions=fns.get(ident) or (),
                in_universe=True))
    # H-6(a)(c)：本轮重跑集合内、不在产物行表的身份一律补 lines={}
    # 清边——verdicts 方法身份红绿同样处理；夹具窗口经 after 行表空键
    # 与基线有而产物已清键两形态补建。
    for ident, entry in sorted(verdicts.items()):
        ident = str(ident)
        if arm_of(ident) != arm or ident in seen:
            continue
        base = Path(ident.partition("::")[0]).name
        if base in ran_bases:
            records.append(_record_for_ident(
                root, arm, LANE_TEST, ident, {}, entry, durations,
                target_files, provider, deps, {},
                gd_index=gd_index, sha_cache=sha_cache,
                functions=t2f.get(ident) or (), in_universe=False))
            seen.add(ident)
    before_s2l = (((before_doc or {}).get("arms") or {})
                  .get(arm, {}).get("script_to_lines") or {})
    for ident in sorted(set(s2l) | set(before_s2l)):
        ident = str(ident)
        if ident in seen:
            continue
        base = Path(ident.partition("::")[0]).name
        if base in ran_bases:
            records.append(_record_for_ident(
                root, arm, LANE_SCRIPT, ident, {}, {}, durations,
                target_files, provider, deps, {},
                gd_index=gd_index, sha_cache=sha_cache,
                functions=s2f.get(ident) or (), in_universe=False))
            seen.add(ident)
    # H-6(d)/S5a+S5b：旧指针对账（GUT）——所属脚本在剔除集合
    # （dropped_scripts，basename 口径）的从所在表移除；在本轮重跑集合
    # 且未处理的补 lines={} 替换旧指针（判定取产物 verdicts，没有就绿）
    dropped_bases = {Path(s).name for s in dropped_scripts}
    for table, bucket in (("method_heads", remove_methods),
                          ("script_heads", remove_scripts)):
        for ident in ((heads_before or {}).get(table) or {}):
            ident = str(ident)
            if arm_of(ident) != arm or ident in seen:
                continue
            base = Path(ident.partition("::")[0]).name
            if base in dropped_bases:
                bucket.append(ident)
                seen.add(ident)
            elif base in ran_bases:
                entry = (verdicts.get(ident) or {}) if table == \
                    "method_heads" else {}
                records.append(_record_for_ident(
                    root, arm, LANE_TEST if table == "method_heads"
                    else LANE_SCRIPT, ident, {}, entry, durations,
                    target_files, provider, deps, {},
                    gd_index=gd_index, sha_cache=sha_cache,
                    functions=t2f.get(ident) or
                    s2f.get(ident) or (), in_universe=False))
                seen.add(ident)
    if inherit:
        before_verdicts = (before_doc or {}).get("test_verdicts") or {}
        records.extend(_inherited_records(
            root, arm, before_payload, before_doc, before_verdicts,
            target_files, provider, deps, ran_bases, dropped_scripts, seen,
            gd_index=gd_index, sha_cache=sha_cache))
    return records, remove_methods, remove_scripts


def _snapshot_digest(before_doc, rel):
    for key in ("file_sha256", "tests_face",
                "production_content_sha256"):
        val = ((before_doc or {}).get(key) or {}).get(rel)
        if isinstance(val, str) and val:
            return val
    return None


def _inherited_records(root, arm, before_payload, before_doc, before_verdicts,
                       target_files, provider, deps, ran_bases,
                       dropped_scripts, seen, *, gd_index=None,
                       sha_cache=None, feature_rels=None):
    """首次接增量的继承记录（H-6(b)）：两车道行表身份 **与 verdicts 中
    该臂不在行表的红原始键** 全部继承；input_files 取 before_doc 快照
    sha（缺键回落当前盘一次）；未重跑、未删除身份才继承。"""
    records: "list[dict]" = []
    t2l = before_payload.get("test_to_lines") or {}
    s2l = before_payload.get("script_to_lines") or {}
    t2f = before_payload.get("test_to_functions") or {}
    s2f = before_payload.get("script_to_functions") or {}
    dropped_bases = {Path(s).name for s in (dropped_scripts or ())}
    for lane, table, fns in ((LANE_TEST, t2l, t2f),
                             (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            ident = str(ident)
            if ident in seen:
                continue
            base = Path(ident.partition("::")[0]).name
            if base in ran_bases or base in dropped_bases:
                continue
            entry = ((before_verdicts or {}).get(ident) or {})
            rec = _record_for_ident(
                root, arm, lane, ident, by_rel or {},
                entry, {}, target_files, provider,
                deps, feature_rels or {}, gd_index=gd_index,
                sha_cache=sha_cache,
                functions=fns.get(ident) or (), in_universe=True)
            inputs = {}
            for rel in rec.get("input_files") or {}:
                if rel == DECL_RESERVED_KEY:
                    inputs[rel] = rec["input_files"][rel]
                else:
                    snap = _snapshot_digest(before_doc, rel)
                    inputs[rel] = snap if snap is not None \
                        else rec["input_files"][rel]
            rec["input_files"] = inputs
            rec["key"] = compute_record_key(
                rec["identity"], rec["command_shape"], inputs,
                env_subkey=rec.get("env_subkey"))
            records.append(rec)
            seen.add(ident)
    for ident, entry in sorted((before_verdicts or {}).items()):
        ident = str(ident)
        if entry.get("verdict") != "red" or ident in seen:
            continue
        if ident in t2l or ident in s2l:
            continue
        if arm_of(ident) != arm:
            continue
        records.append(_record_for_ident(
            root, arm, LANE_TEST, ident, {}, entry, {}, target_files,
            provider, deps, feature_rels or {}, gd_index=gd_index,
            sha_cache=sha_cache, in_universe=False))
        seen.add(ident)
    return records
