"""SEE-1805 §SPEC-002/003：记录 key 与按记录过期——五成分 key、R1 收紧
输入超集（生产 .gd 只经探针行覆盖入超集；helper/mock 限非生产非 GUT
可执行 .gd 深度 ≤2；资源只取测试与第 1 层 helper 的非 .gd 目标）、两面
过渡环境子键（裁定⑤）、S1 单次求值共享 sha_cache/provider_cache、按
记录过期与 ``ingest_writeback``（R4 ``full_arms`` 驱动剔除与防洗白）。

依赖：标准库、digest、toolchain_face、gdself、map_facts、map_errors、
ledger_store（单向链：ledger_store → ledger_key）。耗时摘要只读
``.qa-cache/attr-durations-latest.json`` 数据文件（写入方在 measurement
侧执行腿，无包内 import 边——D3 基线零新增）。"""

from __future__ import annotations

import json
from pathlib import Path

from .. import digest
from ..digest import canonical_sha256
from ..map_errors import MapContractError
from . import ledger_store as ls
from .ledger_store import (ARM_GHERKIN, ARM_GUT, DECL_RESERVED_KEY,
                           LANE_SCRIPT, LANE_TEST, PROBE_SOURCE,
                           decl_deps_digest)

MISSING = "missing"
_KEY_BFS_MAX_DEPTH = 2
_DURATION_SUMMARY_REL = ".qa-cache/attr-durations-latest.json"

# 组装门面（实现单源在 ledger_store；输入摘要/key 计算经延迟 import 回
# 本模块公开名——单向链不破）
make_record = ls.make_record


# ───────────────── key 计算 ─────────────────


def compute_record_key(identity: str, command_shape, input_digests: dict,
                       env_subkey=None,
                       schema_version: str = ls.LEDGER_KEY_VERSION) -> str:
    """五成分 key：结构版本/身份/命令形状/输入摘要/环境子键，排序稳定
    sha256（定案 4.1 组成框架，环境子键结构可扩展）。"""
    return canonical_sha256({
        "v": schema_version,
        "identity": str(identity),
        "command": command_shape,
        "inputs": {str(k): str(v) for k, v in (input_digests or {}).items()},
        "env": env_subkey or {},
    })


def env_subkey_provider(root, arm, lane) -> dict:
    """公开默认实现（裁定⑤/D-013 两面）：磁盘树面
    ``recipe_hash_pristine`` + 工具链面 ``report_recipe_hash``。第 3 块
    实现三层子键时直接替换本 provider。"""
    from ..toolchain_face import current_report_recipe_hash, \
        fresh_recipe_hash

    r = str(Path(root).resolve())
    return {"recipe_hash_pristine": fresh_recipe_hash(r),
            "report_recipe_hash": current_report_recipe_hash(r)}


# ───────────────── 输入超集（R1）与摘要缓存（S1） ─────────────────


def collect_input_digests(root: str, rels, sha_cache: "dict | None" = None
                          ) -> dict:
    """创建或复用调用方传入的局部 ``sha_cache``：同一文件（含
    ``missing`` 结果）一次求值内只查盘一次、只算一次 sha256（S1）。"""
    cache = {} if sha_cache is None else sha_cache
    out: dict = {}
    for raw in rels:
        rel = str(raw)
        if rel in cache:
            out[rel] = cache[rel]
            continue
        p = Path(root) / rel
        val = digest.sha256_file(p) if p.is_file() else MISSING
        cache[rel] = val
        out[rel] = val
    return out


def _norm_rel(p) -> str:
    return str(p).removeprefix("res://")


def _script_rel_of(identity: str, feature_path: "str | None") -> str:
    """GUT：身份脚本段（去 ``res://``）；Gherkin：feature 盘上 rel。"""
    ident = str(identity)
    if ident.startswith("gherkin://"):
        if feature_path:
            return _norm_rel(feature_path)
        raise MapContractError(
            f"gherkin record input requires feature_path "
            f"(identity={ident})")
    return _norm_rel(ident.partition("::")[0])


def collect_record_inputs(root, identity, lane, lines, *,
                          script_rel=None, feature_path=None,
                          production_rels=(), gd_index=None,
                          decl_deps=None, sha_cache=None) -> dict:
    """R1 收紧超集 → {rel: sha}（+ ``\\u0000decl_deps`` 保留键）。

    五类来源（定案 4.1 精确定义）：测试脚本本身、helper/mock BFS
    （非生产、非 GUT 可执行、深度 ≤2、生产不收集不穿透、资源不沿生产
    下钻）、上次跑到的生产文件（``lines`` 键）、声明依赖文件、测试与
    第 1 层 helper 的静态资源引用。Gherkin 记录不做 suite BFS，只取
    feature 文件 + 声明 + 行覆盖。"""
    from .. import gdself

    root = str(Path(root).resolve())
    rel = _script_rel_of(identity, feature_path) if script_rel is None \
        else _norm_rel(script_rel)
    prod_fold = {_norm_rel(p).casefold() for p in (production_rels or ())}
    helpers: set = set()
    assets: set = set()
    is_gherkin = str(identity).startswith("gherkin://")
    if not is_gherkin:
        index = gd_index if gd_index is not None else \
            gdself.build_index(root)
        frontier = [("res://" + rel, 0)]
        visited = {rel.casefold()}
        while frontier:
            node_res, depth = frontier.pop(0)
            result = gdself.query_targets(root, node_res, index=index)
            for tgt in result.get("targets") or ():
                t_res = str(tgt.get("res") or "")
                t_rel = t_res.removeprefix("res://")
                t_fold = t_rel.casefold()
                if not t_rel or t_fold in visited:
                    continue
                visited.add(t_fold)
                if t_res.lower().endswith(".gd"):
                    if t_fold in prod_fold:
                        # 生产 .gd：不收集、不穿透、资源不经它下钻（R1）
                        continue
                    info = index["files"].get(
                        ("res://" + t_rel).casefold())
                    if info and info.get("kind") == "gd" \
                            and not info.get("gut_test"):
                        helpers.add(t_rel)
                        if depth + 1 < _KEY_BFS_MAX_DEPTH:
                            frontier.append((t_res, depth + 1))
                else:
                    assets.add(t_rel)
    declared_rels: list = []
    if decl_deps:
        deps = decl_deps.get("deps") if isinstance(decl_deps, dict) \
            and "deps" in decl_deps else (decl_deps or {})
        for key, rels in (deps or {}).items():
            if str(key) in (identity, "res://" + rel):
                declared_rels.extend(_norm_rel(r) for r in (rels or ()))
    all_rels = ({rel} | helpers | {str(k) for k in (lines or {})}
                | set(declared_rels) | assets)
    inputs = collect_input_digests(root, sorted(all_rels),
                                   sha_cache=sha_cache)
    inputs[DECL_RESERVED_KEY] = decl_deps_digest(sorted(declared_rels))
    return inputs


# ───────────────── 失配与过期（不截断） ─────────────────


def _current_env(root, record, provider, provider_cache) -> dict:
    if provider is None:
        provider = env_subkey_provider
    key = (str(record.get("arm")), str(record.get("lane")))
    if key not in provider_cache:
        provider_cache[key] = provider(root, *key)
    return provider_cache[key]


def _declared_rels_for(root, record, decl_deps) -> list:
    deps = decl_deps
    if deps is None:
        deps = ls.load_decl_deps(root).get("deps") or {}
    elif isinstance(deps, dict) and "deps" in deps:
        deps = deps.get("deps") or {}
    identity = str(record.get("identity"))
    script_res = "res://" + _script_rel_of(identity,
                                           record.get("feature_path"))
    out: list = []
    for key, rels in (deps or {}).items():
        if str(key) in (identity, script_res):
            out.extend(_norm_rel(r) for r in (rels or ()))
    return sorted(out)


def record_mismatches(root, record, *, decl_deps=None,
                      env_subkey_provider=None, sha_cache=None,
                      provider_cache=None) -> "list[dict]":
    """逐项返回全部失配（不截断）：``input``（changed/removed 具名文件）、
    ``decl_deps``（声明列表变化，file=None）、``env_subkey``（两面任一
    变化，``field`` 列首个变化子键）、``key_mismatch``（重算 key 不符）。"""
    root = str(Path(root).resolve())
    sha_cache = {} if sha_cache is None else sha_cache
    provider_cache = {} if provider_cache is None else provider_cache
    identity = str(record.get("identity"))
    out: "list[dict]" = []

    def _item(kind, reason, file=None, **extra):
        item = {"identity": identity, "kind": kind, "file": file,
                "reason": reason}
        item.update(extra)
        out.append(item)

    inputs = record.get("input_files") or {}
    file_keys = [k for k in inputs if k != DECL_RESERVED_KEY]
    current = collect_input_digests(root, file_keys, sha_cache=sha_cache)
    for rel in file_keys:
        cur = current.get(rel)
        if cur == MISSING and inputs[rel] != MISSING:
            _item("input", "removed", rel)
        elif cur != inputs[rel]:
            _item("input", "changed", rel)
    if DECL_RESERVED_KEY in inputs:
        declared = _declared_rels_for(root, record, decl_deps)
        if decl_deps_digest(declared) != inputs[DECL_RESERVED_KEY]:
            _item("decl_deps", "declared_changed", None)
            current[DECL_RESERVED_KEY] = decl_deps_digest(declared)
        else:
            current[DECL_RESERVED_KEY] = inputs[DECL_RESERVED_KEY]
    cur_env = _current_env(root, record, env_subkey_provider,
                           provider_cache)
    rec_env = record.get("env_subkey") or {}
    if canonical_sha256(cur_env) != canonical_sha256(rec_env):
        field = None
        for k in sorted(set(cur_env) | set(rec_env)):
            if cur_env.get(k) != rec_env.get(k):
                field = k
                break
        _item("env_subkey", "env_changed", None, field=field,
              expected=rec_env.get(field), actual=cur_env.get(field))
    key = compute_record_key(identity, record.get("command_shape"),
                             current, env_subkey=cur_env)
    if key != record.get("key"):
        _item("key_mismatch", "key_mismatch", None)
    return out


def is_record_fresh(root, record, **kw) -> bool:
    return record_mismatches(root, record, **kw) == []


def fresh_records(project_root, *, arm=None, lane=None, **kw) -> "list[dict]":
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root, arm=arm, lane=lane):
        if record_mismatches(root, rec, sha_cache=sha_cache,
                             provider_cache=provider_cache, **kw) == []:
            out.append(rec)
    return out


def expired_records(project_root, *, arm=None, lane=None, **kw) -> "list[dict]":
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root, arm=arm, lane=lane):
        if record_mismatches(root, rec, sha_cache=sha_cache,
                             provider_cache=provider_cache, **kw):
            out.append(rec)
    return out


def expired_records_by_file(project_root, rel=None, **kw) -> "list[dict]":
    """按文件只列因该 ``file`` 失配的记录（rel=None 列全部过期记录）；
    缺对象不当新鲜（object_missing 由 collect 入口披露）。"""
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root):
        mm = record_mismatches(root, rec, sha_cache=sha_cache,
                               provider_cache=provider_cache, **kw)
        if rel is None:
            if mm:
                out.append(rec)
        elif any(m.get("kind") == "input" and m.get("file") == str(rel)
                 for m in mm):
            out.append(rec)
    return out


def collect_ledger_record_mismatches(project_root, *,
                                     env_subkey_provider=None) -> dict:
    """组合读门的账本层入口（S1 落点）：唯一局部 ``sha_cache`` 与
    ``provider_cache`` 贯穿全部记录；返回
    {"fresh", "mismatches"（完整不截断）, "stale_records"}。缺对象指针
    具名 ``object_missing`` 不当中新鲜。"""
    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return {"fresh": True, "mismatches": [], "stale_records": []}
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps: "dict | None" = None
    try:
        deps = ls.load_decl_deps(root)
    except MapContractError:
        deps = {"deps": {}}
    mismatches: "list[dict]" = []
    stale: "list[dict]" = []
    for table, lane in (("method_heads", LANE_TEST),
                        ("script_heads", LANE_SCRIPT)):
        for ident, key in sorted((heads.get(table) or {}).items()):
            obj = ls.read_object(root, key)
            if not isinstance(obj, dict):
                mismatches.append({"identity": ident,
                                   "kind": "object_missing",
                                   "file": None,
                                   "reason": "object_missing"})
                stale.append({"identity": ident, "lane": lane,
                              "key": key,
                              "reasons": ["object_missing"]})
                continue
            mm = record_mismatches(root, obj, decl_deps=deps,
                                   env_subkey_provider=env_subkey_provider,
                                   sha_cache=sha_cache,
                                   provider_cache=provider_cache)
            if mm:
                mismatches.extend(mm)
                stale.append({"identity": ident, "lane": lane,
                              "key": key,
                              "reasons": sorted({m["reason"]
                                                 for m in mm})})
    return {"fresh": not mismatches, "mismatches": mismatches,
            "stale_records": stale}


# ───────────────── 原语 ─────────────────


def records_covering_file(project_root, rel) -> "list[dict]":
    """``lines`` 含 ``rel`` 的两车道当前记录。"""
    rel = _norm_rel(rel)
    return [r for r in ls.current_records(project_root)
            if rel in (r.get("lines") or {})]


def remove_rel_data_from_records(project_root, rel) -> "list[dict]":
    """从记录 ``lines``/``input_files`` 剔除指定文件键后写回新记录
    （M-2：其余输入摘要**原样保留**、不按当前盘重算——防未重跑键被
    当前盘 sha 洗白；``lines``/``functions`` 字段口径不变；仅 ``key``
    按保留摘要重算）。供第 4 块删文件清理调用。返回更新后的新记录。"""
    root = str(Path(project_root).resolve())
    rel = _norm_rel(rel)
    updated: "list[dict]" = []
    for rec in ls.current_records(root):
        lines = rec.get("lines") or {}
        inputs = rec.get("input_files") or {}
        if rel not in lines and rel not in inputs:
            continue
        new = dict(rec)
        new["lines"] = {k: v for k, v in lines.items() if k != rel}
        keep = {k: v for k, v in inputs.items() if k != rel}
        if DECL_RESERVED_KEY not in keep:
            keep[DECL_RESERVED_KEY] = ls.decl_deps_digest(())
        new["input_files"] = keep
        new["key"] = compute_record_key(new["identity"],
                                        new.get("command_shape"), keep,
                                        env_subkey=new.get("env_subkey"))
        ls.write_object(root, new)
        updated.append(new)
    if updated:
        method = {r["identity"]: r["key"] for r in updated
                  if r["lane"] == LANE_TEST}
        script = {r["identity"]: r["key"] for r in updated
                  if r["lane"] == LANE_SCRIPT}
        ls.merge_heads(root, {"method_heads": method,
                              "script_heads": script})
    return updated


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


def arm_of(identity) -> str:
    return ARM_GHERKIN if str(identity).startswith("gherkin://") \
        else ARM_GUT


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
    p = Path(root) / _DURATION_SUMMARY_REL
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


# ───────────────── ingest_writeback（R4 驱动） ─────────────────


_META_KEYS = ("arms_state", "file_sha256", "tests_face", "feature_sha256",
              "production_content_sha256", "recipe_hash_pristine",
              "report_recipe_hash", "recipe_buildable", "causal",
              "identity_collisions", "gherkin_scenarios",
              "gherkin_unmapped_identities", "increment", "notes")


def ingest_writeback(project_root, before_doc, after_doc, full_arms, *,
                     env_subkey_provider=None, t_start=None) -> dict:
    """刷新产物 → 账本写回（首轮懒迁移）。

    - ``after_doc`` 无 ``arms.gut_full`` dict → 不动作返回 ``read_heads``；
    - ``full_arms`` 中的臂整臂全量重建记录并以 ``prune_arms`` 剔除消失
      身份（R4）；未整臂重跑臂只更新本轮实际跑成部分，未重跑记录指针与
      ``input_files`` 一律不动（防洗白）；
    - ``target_files``/``instrumentable_lines`` 写 ``heads`` 顶层（11.1）；
      ``meta`` 快照 + ``calibration`` 一并更新；
    - ``file_identities`` 在含 ``gut_full`` 的 ``full_arms`` 时复用本轮
      共享 ``gdself`` 索引刷新（H-1：整个写回恰好建一次索引）；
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
    provider = env_subkey_provider or env_subkey_provider_default
    target_files = [_norm_rel(t)
                    for t in ((after_doc or {}).get("target_files") or ())]
    verdicts = (after_doc or {}).get("test_verdicts") or {}
    inc = (after_doc or {}).get("increment") or {}
    states = (after_doc or {}).get("arms_state") or {}
    # H-1：整个写回恰好一个共享 gdself 索引与一个局部 sha_cache
    gd_index = gdself.build_index(root) if ARM_GUT in full_arms or \
        isinstance(after_arms.get(ARM_GUT), dict) else None
    sha_cache: "dict" = {}
    feature_rels: "dict[str, str]" = {}
    if isinstance(after_arms.get(ARM_GHERKIN), dict) or \
        (states.get(ARM_GHERKIN) or {}).get("state") == "invalid":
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
    prune = [a for a in (ARM_GUT, ARM_GHERKIN)
             if a in full_arms and isinstance(after_arms.get(a), dict)]
    heads = ls.put_records(root, records, meta_updates=meta,
                           prune_arms=prune or None)
    if remove_methods or remove_scripts:
        heads = ls.merge_heads(root, {"remove_methods": sorted(set(remove_methods)),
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


def env_subkey_provider_default(root, arm, lane) -> dict:
    return env_subkey_provider(root, arm, lane)


def _incremental_arm_records(root, arm, payload, before_doc, inc, states,
                             verdicts, durations, target_files, provider,
                             deps, heads_before, *, gd_index=None,
                             sha_cache=None, feature_rels=None):
    """未整臂重跑臂：只更新本轮实际跑成部分。

    - GUT：``ran_bases``（rerun_scripts basename − 超时/错误排除）子集
      记录自 after 臂重写；零命中旧记录补 ``lines={}`` 清边；
      ``dropped_scripts`` 身份显式剔除；未重跑记录不动。
    - Gherkin：本轮 ``state=="invalid"`` → 整臂指针剔除（invalid 臂不
      在 after_arms 出场时由 ingest_writeback 前置判定兜住）；
      ``gherkin_rerun_features`` 子集更新；``gherkin_dropped_features``
      剔除；feature key 反查不到盘上 rel 的身份显式 ``remove_*`` 剔除
      而非带 ``feature_path=None`` 建记录（H-2）。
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
            for ident in t2l:
                remove_methods.append(str(ident))
            for ident in s2l:
                remove_methods.append(str(ident))
            return records, remove_methods, remove_scripts
        rerun = {str(k) for k in (inc.get("gherkin_rerun_features") or ())}
        dropped = {str(k) for k in
                   (inc.get("gherkin_dropped_features") or ())}
        for ident in list(t2l) + list(s2l):
            ident = str(ident)
            key = ident.partition("::")[0].rsplit("/", 1)[-1]
            fpath = (feature_rels or {}).get(key)
            if key in dropped or (key in rerun and fpath is None):
                # H-2：重跑但反查不到盘上 rel（feature 已删/键漂移）→
                # 显式剔除旧指针，不建 feature_path=None 的记录
                remove_methods.append(ident)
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
            seen.add(ident)
            if base in dropped_scripts:
                (remove_scripts if lane == LANE_SCRIPT else
                 remove_methods).append(ident)
                continue
            if base not in ran_bases:
                continue
            entry = (verdicts.get(ident) or {}) if lane == LANE_TEST else {}
            records.append(_record_for_ident(
                root, arm, lane, ident, by_rel or {},
                entry, durations, target_files,
                provider, deps, {},
                gd_index=gd_index, sha_cache=sha_cache,
                functions=fns.get(ident) or (),
                in_universe=True))
    # 本轮零命中的重跑脚本：旧行事实补 lines={} 记录清边
    for ident, entry in sorted(verdicts.items()):
        ident = str(ident)
        if arm_of(ident) != arm or ident in seen:
            continue
        base = Path(ident.partition("::")[0]).name
        if base in ran_bases and entry.get("verdict") != "red":
            records.append(_record_for_ident(
                root, arm, LANE_TEST, ident, {}, entry, durations,
                target_files, provider, deps, {},
                gd_index=gd_index, sha_cache=sha_cache,
                functions=t2f.get(ident) or (), in_universe=False))
            seen.add(ident)
    if inherit:
        records.extend(_inherited_records(
            root, arm, before_payload, before_doc, verdicts, target_files,
            provider, deps, ran_bases, dropped_scripts, seen,
            gd_index=gd_index, sha_cache=sha_cache))
    return records, remove_methods, remove_scripts


def _snapshot_digest(before_doc, rel):
    for key in ("file_sha256", "tests_face",
                "production_content_sha256"):
        val = ((before_doc or {}).get(key) or {}).get(rel)
        if isinstance(val, str) and val:
            return val
    return None


def _inherited_records(root, arm, before_payload, before_doc, verdicts,
                       target_files, provider, deps, ran_bases,
                       dropped_scripts, seen, *, gd_index=None,
                       sha_cache=None):
    """首次接增量的继承记录：input_files 取 before_doc 快照 sha（缺键
    回落当前盘一次），``lines`` 取 before 臂行事实；未重跑、未删除身份
    才继承。"""
    records: "list[dict]" = []
    t2l = before_payload.get("test_to_lines") or {}
    s2l = before_payload.get("script_to_lines") or {}
    t2f = before_payload.get("test_to_functions") or {}
    s2f = before_payload.get("script_to_functions") or {}
    for lane, table, fns in ((LANE_TEST, t2l, t2f),
                             (LANE_SCRIPT, s2l, s2f)):
        for ident, by_rel in sorted(table.items()):
            ident = str(ident)
            if ident in seen:
                continue
            base = Path(ident.partition("::")[0]).name
            if base in ran_bases or base in dropped_scripts:
                continue
            entry = (verdicts.get(ident) or {}) if lane == LANE_TEST else {}
            rec = _record_for_ident(
                root, arm, lane, ident, by_rel or {},
                entry, {}, target_files, provider,
                deps, {}, gd_index=gd_index, sha_cache=sha_cache,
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
    return records
