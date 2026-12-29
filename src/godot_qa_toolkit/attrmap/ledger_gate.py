"""SEE-1806：账本路径逐记录新鲜度单源（records_state）与补跑计划（rerun_plan）。

- ``records_state``：R（记录输入/声明/环境/key 失配）+ M（无记录的测试：
  GUT 当前执行面内无记录且摘要不等于 ``meta.tests_face`` 的脚本；Gherkin
  臂有效时盘上无记录的 feature）。返回
  ``{fresh, mismatches, stale_records, missing, targets}``；T 目标差
  本批（SEE-1806 批 5）入判据。
- ``rerun_plan``：过期记录集合与缺记录项 → ``PlanInputs`` → 现有
  ``map_plan.decide``（``map_plan.py`` 零改动）；缺失脚本/feature 进
  ``gut_dropped``/``feature_dropped``，不重跑。

依赖：ledger_store / ledger_key / map_plan / map_facts / toolchain_face /
digest（不 import ledger_projection 或导出函数，防递归）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.map_facts import features_disk_sha256, gherkin_feature_of
from godot_qa_toolkit.map_plan import Factor, FactorReport, PlanInputs, RefreshPlan, decide
from . import ledger_key as lk
from . import ledger_store as ls

MISSING_RECORD = "missing_record"
TESTS_FACE_KIND = "tests_face"
TESTS_FACE_CHANGED = "test_face_changed"
TESTS_FACE_REMOVED = "test_removed"


def _empty_targets() -> dict:
    return {"added": [], "removed": [], "recheck": []}


def _record_script_rel(rec) -> str:
    raw = str(rec.get("identity") or rec.get("script") or "")
    return raw.partition("::")[0].removeprefix("res://")


def _feature_key_of_record(rec) -> "str | None":
    key = rec.get("feature_key")
    if key:
        return str(key)
    return gherkin_feature_of(str(rec.get("identity") or ""))


def _cached_sha(root: str, rel: str, sha_cache: dict) -> str:
    if rel not in sha_cache:
        path = Path(root) / rel
        sha_cache[rel] = digest.sha256_file(path) if path.is_file() \
            else lk.MISSING
    val = sha_cache[rel]
    return "" if val == lk.MISSING else val


def _missing_gut(root: str, heads: dict, records: list,
                 sha_cache: dict) -> list:
    recorded = {_record_script_rel(r) for r in records
                if r.get("arm") == ls.ARM_GUT}
    face_map = (heads.get("meta") or {}).get("tests_face") or {}
    out: list = []
    for res in toolchain_face.gut_test_scripts(root):
        rel = str(res).removeprefix("res://")
        if rel in recorded:
            continue
        if face_map.get(rel) == _cached_sha(root, rel, sha_cache):
            continue
        out.append({
            "kind": MISSING_RECORD, "arm": ls.ARM_GUT,
            "lane": ls.LANE_TEST, "identity": str(res),
            "file": rel, "reason": MISSING_RECORD, "script": str(res)})
    return out


def _current_tests_face(root: str, sha_cache: dict) -> dict:
    tests = Path(root) / "tests"
    if not tests.is_dir():
        return {}
    out: dict = {}
    for p in sorted(tests.rglob("*.gd")):
        rel = p.relative_to(root).as_posix()
        out[rel] = _cached_sha(root, rel, sha_cache)
    return out


def _tests_face_reason(old: dict, cur: dict, rel: str) -> "str | None":
    if rel not in cur:
        return TESTS_FACE_REMOVED
    if old.get(rel) != cur[rel]:
        return TESTS_FACE_CHANGED
    return None


def _tests_face_items(root: str, heads: dict, sha_cache: dict) -> list:
    """SEE-1823 D-001：未引用 mock 修改（零记录脚本删）等不产生记录变化
    的 tests_face 漂移——绑定元数据面无重跑续新申报。GUT 执行面内脚本
    由 M（missing_record）与记录 R 负责，不在此重复出项。"""
    old = (heads.get("meta") or {}).get("tests_face")
    if not isinstance(old, dict) or not old:
        return []
    cur = _current_tests_face(root, sha_cache)
    executed = {str(r).removeprefix("res://")
                for r in toolchain_face.gut_test_scripts(root)}
    out: list = []
    for rel in sorted(set(old) | set(cur)):
        if rel in executed:
            continue
        reason = _tests_face_reason(old, cur, rel)
        if reason is not None:
            out.append({"identity": f"test_face:{rel}",
                        "kind": TESTS_FACE_KIND, "file": rel,
                        "reason": reason})
    return out


def _gherkin_active() -> bool:
    """Gherkin 臂是否要求记录：只看当前运行时开关（判定单源在
    ``run_switches``，与 orchestrator.gherkin_arm_disabled 同实现）；
    上次写回留下的 valid/invalid/disabled/无状态一律不豁免。退役旧变量
    在场按领域异常具名拒绝（不裸 ValueError 给 status）。"""
    from godot_qa_toolkit import run_switches
    from godot_qa_toolkit.map_errors import MapContractError

    if run_switches.retired_acceptance_disabled_set():
        raise MapContractError(
            run_switches.retired_acceptance_disabled_message())
    return not run_switches.gherkin_arm_disabled_fact()


def _recorded_feature_keys(records: list) -> set:
    keys = {k for k in (_feature_key_of_record(r) for r in records
                        if r.get("arm") == ls.ARM_GHERKIN) if k}
    return keys | {k.replace("-", "_") for k in keys}


def _missing_feature_item(key: str, rel: str) -> dict:
    return {
        "kind": MISSING_RECORD, "arm": ls.ARM_GHERKIN,
        "lane": ls.LANE_TEST, "identity": f"gherkin://feature/{key}",
        "file": rel, "reason": MISSING_RECORD, "feature_key": key}


def _gherkin_arm_valid(heads: dict) -> bool:
    states = (heads.get("meta") or {}).get("arms_state")
    st = states.get(ls.ARM_GHERKIN) if isinstance(states, dict) else None
    return isinstance(st, dict) and st.get("state") == "valid"


def _known_feature_shas(heads: dict) -> dict:
    """Gherkin 指纹通道（SEE-1817 D-002）：臂状态为 valid 时
    ``meta.feature_sha256`` 里同 sha 的 feature 视为已知（零探针事实的
    filler/通过型 feature 不入账本身份表）；非 valid 臂不豁免。"""
    if not _gherkin_arm_valid(heads):
        return {}
    raw = (heads.get("meta") or {}).get("feature_sha256")
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def _missing_gherkin(root: str, heads: dict, records: list,
                     active: "bool | None" = None) -> list:
    if active is None:
        active = _gherkin_active()
    if not active:
        return []
    recorded = _recorded_feature_keys(records)
    excluded = set(toolchain_face.gherkin_excluded_feature_keys(root))
    known = _known_feature_shas(heads)
    disk = features_disk_sha256(Path(root))
    return [_missing_feature_item(key, rel)
            for key, (rel, sha) in sorted(disk.items())
            if key not in recorded and key not in excluded
            and known.get(key) != sha]


def _is_gherkin_ident(ident) -> bool:
    return str(ident or "").startswith("gherkin://")


def _drop_gherkin(items) -> list:
    return [x for x in items or () if not _is_gherkin_ident(x.get("identity"))]


def _filter_inactive_gherkin(state: dict, active: bool) -> dict:
    """Gherkin 臂当前停用时该臂记录冻结且豁免：不参与新鲜度判定/计划。"""
    if active:
        return state
    mismatches = _drop_gherkin(state.get("mismatches"))
    stale = _drop_gherkin(state.get("stale_records"))
    missing = _drop_gherkin(state.get("missing"))
    return {**state, "fresh": not mismatches, "mismatches": mismatches,
            "stale_records": stale, "missing": missing}


def _target_items(targets: dict) -> list:
    from .ledger_scope import target_items

    return target_items(targets)


def _missing_mismatch(item: dict) -> dict:
    return {"identity": item["identity"], "kind": MISSING_RECORD,
            "file": item.get("file"), "reason": MISSING_RECORD}


def _missing_stale(item: dict) -> dict:
    return {"identity": item["identity"], "lane": item.get("lane",
                                                         ls.LANE_TEST),
            "key": None, "reasons": [MISSING_RECORD]}


def load_inputs(project_root) -> "tuple[dict | None, list | None]":
    """一次装载 heads 与当前指针记录列表（两调用者共用同一份）。"""
    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return None, None
    return heads, lk.load_ledger_records(root, heads)


def records_state(project_root, *, provider=None, sha_cache=None,
                  heads=None, records=None) -> dict:
    """账本路径唯一判据：R（记录失配）+ M（缺记录测试）+ T（目标差集）。
    ``heads``/``records`` 可传入已装载结果避免重复 read_object。"""
    root = str(Path(project_root).resolve())
    if heads is None:
        heads = ls.read_heads(root)
    if heads is None:
        return {"fresh": True, "mismatches": [], "stale_records": [],
                "missing": [], "targets": _empty_targets()}
    if records is None:
        records = lk.load_ledger_records(root, heads)
    active = _gherkin_active()
    cache = {} if sha_cache is None else sha_cache
    rec = lk.collect_ledger_record_mismatches(
        root, env_subkey_provider=provider, records=records, heads=heads,
        sha_cache=cache)
    missing = (_missing_gut(root, heads, records, cache)
               + _missing_gherkin(root, heads, records, active=active))
    mismatches = list(rec["mismatches"])
    stale = [dict(s) for s in rec["stale_records"]]
    for item in missing:
        mismatches.append(_missing_mismatch(item))
        stale.append(_missing_stale(item))
    mismatches.extend(_tests_face_items(root, heads, cache))
    base = {"fresh": not mismatches, "mismatches": mismatches,
            "stale_records": stale, "missing": missing,
            "targets": _empty_targets()}
    from .ledger_scope import compute_targets

    targets = compute_targets(root, heads, base, sha_cache=cache)
    mismatches = mismatches + _target_items(targets)
    return _filter_inactive_gherkin(
        {"fresh": not mismatches, "mismatches": mismatches,
         "stale_records": stale, "missing": missing,
         "targets": targets}, active)


def _factor_text(m: dict) -> str:
    tail = m.get("file") if m.get("file") is not None \
        else (m.get("field") or m.get("kind"))
    return f"ledger_record:{m.get('identity')}:{m.get('reason')}:{tail}"


def _feature_exists(root: str, key: str, rel: "str | None") -> bool:
    if rel and (Path(root) / rel).is_file():
        return True
    return key in features_disk_sha256(Path(root))


def _mismatches_by_ident(state: dict) -> dict:
    out: dict = {}
    for m in state.get("mismatches") or ():
        ident = m.get("identity")
        if ident is not None:
            out.setdefault(str(ident), []).append(m)
    return out


def _plan_ctx(root: str) -> dict:
    return {"root": root, "content_rels": None, "consumers": {}}


def _ctx_content_rels(ctx: dict) -> set:
    if ctx["content_rels"] is None:
        rels = lk.production_content_rels(ctx["root"])
        ctx["content_rels"] = {r for r in rels if not r.endswith(".gd")}
    return ctx["content_rels"]


def _content_input_file(m: dict, content_rels: set) -> "str | None":
    if m.get("kind") != "input":
        return None
    rel = str(m.get("file") or "")
    return rel if rel in content_rels else None


def _content_only(mm: list, ctx: dict) -> bool:
    """记录是否仅因生产内容文件输入失效（忽略连带 key_mismatch）。"""
    real = [m for m in mm if m.get("reason") != "key_mismatch"]
    if not real or any(m.get("kind") != "input" for m in real):
        return False
    return all(_content_input_file(m, _ctx_content_rels(ctx)) for m in real)


def _content_files_of(mm: list, content_rels: set) -> list:
    return sorted({r for r in (_content_input_file(m, content_rels)
                               for m in mm) if r})


def _ctx_consumers(ctx: dict, rec: dict, rel: str) -> list:
    """内容文件在记录行事实里的生产消费 gd（一层内容→生产静态引用）。"""
    return lk.content_prod_consumers(
        ctx["root"], rel, rec.get("lines"), ctx["consumers"])


def _absorb_content_gut(root: str, rec: dict, acc: dict, mm: list,
                        ctx: dict) -> bool:
    """内容输入失效记录：类 content_changed；脚本纳入 gut_rerun 经既有
    增量腿真实重跑（有消费生产 gd 时来源 content_prod:<gd>，否则
    ledger_record_expired）——绝不在写回旁路改未执行记录。"""
    files = _content_files_of(mm, _ctx_content_rels(ctx))
    for rel in files:
        acc["classes"]["content_changed"].add(rel)
    rel_script = _record_script_rel(rec)
    if not rel_script or not (Path(root) / rel_script).is_file():
        return False
    name = Path(rel_script).name
    acc["gut_rerun"].add(name)
    hit = False
    for rel in files:
        for gd in _ctx_consumers(ctx, rec, rel):
            acc["sources"].setdefault(name, set()).add(
                f"content_prod:{gd}")
            hit = True
    if not hit:
        acc["sources"].setdefault(name, set()).add(
            "ledger_record_expired")
    return True


def _record_content_classes(mm: list, acc: dict, ctx: "dict | None"
                            ) -> None:
    if not mm or ctx is None:
        return
    if not any(m.get("kind") == "input" for m in mm):
        return
    for rel in _content_files_of(mm, _ctx_content_rels(ctx)):
        acc["classes"]["content_changed"].add(rel)


def _absorb_expired_gut(root: str, rec: dict, acc: dict,
                        mm: "list | None" = None,
                        ctx: "dict | None" = None) -> None:
    _record_content_classes(mm, acc, ctx)
    if mm and ctx is not None and _content_only(mm, ctx):
        if _absorb_content_gut(root, rec, acc, mm, ctx):
            return
    rel = _record_script_rel(rec)
    if not rel:
        return
    if (Path(root) / rel).is_file():
        acc["gut_rerun"].add(Path(rel).name)
        acc["sources"].setdefault(Path(rel).name, set()).add(
            "ledger_record_expired")
        acc["classes"]["test_changed"].add(rel)
    else:
        acc["gut_dropped"].add(rel)
        acc["classes"]["test_removed"].add(rel)


def _absorb_expired_feature(root: str, rec: dict, acc: dict) -> None:
    key = _feature_key_of_record(rec)
    if not key:
        return
    rel = rec.get("feature_path")
    exists = _feature_exists(root, key, rel)
    acc["feature_rerun" if exists else "feature_dropped"].add(key)
    if rel:
        bucket = "feature_changed" if exists else "feature_removed"
        acc["classes"][bucket].add(str(rel))


def _absorb_expired(root: str, rec: dict, acc: dict, mm: list,
                    ctx: dict) -> None:
    ident = str(rec.get("identity") or "")
    arm = str(rec.get("arm") or ls.arm_of_identity(ident))
    if arm == ls.ARM_GUT:
        _absorb_expired_gut(root, rec, acc, mm, ctx)
    elif arm == ls.ARM_GHERKIN:
        _absorb_expired_feature(root, rec, acc)


def _absorb_missing_gut(root: str, item: dict, acc: dict) -> None:
    rel = item.get("file") or ""
    if not rel or not (Path(root) / rel).is_file():
        acc["gut_dropped"].add(rel)
        return
    acc["gut_rerun"].add(Path(rel).name)
    acc["sources"].setdefault(Path(rel).name, set()).add(MISSING_RECORD)
    acc["classes"]["test_new"].add(rel)


def _absorb_missing_gherkin(root: str, item: dict, acc: dict) -> None:
    rel = item.get("file") or ""
    key = str(item.get("feature_key") or "")
    if key and _feature_exists(root, key, rel):
        acc["feature_rerun"].add(key)
        acc["classes"]["feature_new"].add(rel)


def _absorb_missing(root: str, item: dict, acc: dict) -> None:
    arm = item.get("arm")
    if arm == ls.ARM_GUT:
        _absorb_missing_gut(root, item, acc)
    elif arm == ls.ARM_GHERKIN:
        _absorb_missing_gherkin(root, item, acc)


def _absorb_tests_face(state: dict, acc: dict) -> None:
    for m in state.get("mismatches") or ():
        if m.get("kind") != TESTS_FACE_KIND:
            continue
        rel = str(m.get("file") or "")
        if not rel:
            continue
        if m.get("reason") == TESTS_FACE_REMOVED:
            acc["classes"]["test_removed"].add(rel)
        else:
            acc["classes"]["test_face_changed"].add(rel)


def _new_accumulator() -> dict:
    return {
        "gut_rerun": set(), "gut_dropped": set(),
        "feature_rerun": set(), "feature_dropped": set(),
        "sources": {},
        "classes": {k: set() for k in (
            "test_changed", "test_new", "test_removed",
            "test_face_changed", "content_changed",
            "feature_changed", "feature_new", "feature_removed")},
    }


def _compact_classes(classes: dict) -> dict:
    return {k: sorted(v) for k, v in classes.items() if v}


def _since_full(heads: dict) -> int:
    cal = (heads.get("calibration") or {}).get("increments_since_full")
    if cal is not None:
        return int(cal or 0)
    meta = heads.get("meta") or {}
    return int(((meta.get("increment") or {})
                .get("increments_since_full")) or 0)


def _scan_expired(root: str, state: dict, records_by_ident: dict,
                  acc: dict, ctx: dict) -> None:
    by_ident = _mismatches_by_ident(state)
    expired = {str(s.get("identity"))
               for s in state.get("stale_records") or ()
               if s.get("identity")}
    for ident in sorted(expired):
        rec = records_by_ident.get(ident)
        if rec is not None:
            _absorb_expired(root, rec, acc, by_ident.get(ident) or [],
                            ctx)


def content_only_expired(project_root, state: dict) -> set:
    """仅因生产内容文件输入失效的过期记录身份集（SEE-1823 D-001：
    执行器选择不计入全量通道，走既有增量续新腿）。"""
    root = str(Path(project_root).resolve())
    by_ident = _mismatches_by_ident(state)
    ctx = _plan_ctx(root)
    out: set = set()
    for s in state.get("stale_records") or ():
        ident = str(s.get("identity") or "")
        if not ident:
            continue
        mm = by_ident.get(ident) or []
        if mm and _content_only(mm, ctx):
            out.add(ident)
    return out


def _plan_inputs(root: str, heads: dict, records: list, state: dict
                 ) -> PlanInputs:
    acc = _new_accumulator()
    ctx = _plan_ctx(root)
    records_by_ident = {str(r.get("identity")): r for r in records}
    _scan_expired(root, state, records_by_ident, acc, ctx)
    _absorb_tests_face(state, acc)
    for item in state.get("missing") or ():
        _absorb_missing(root, item, acc)
    states = (heads.get("meta") or {}).get("arms_state") or {}
    inheritable = (states.get(ls.ARM_GHERKIN) or {}).get("state") == "valid"
    sources = {k: sorted(v) for k, v in acc["sources"].items()}
    return PlanInputs(
        gut_rerun=tuple(sorted(acc["gut_rerun"])),
        gut_dropped=tuple(sorted(acc["gut_dropped"])),
        gut_sources=sources,
        classes=_compact_classes(acc["classes"]),
        since_full=_since_full(heads),
        feature_rerun=tuple(sorted(acc["feature_rerun"])),
        feature_dropped=tuple(sorted(acc["feature_dropped"])),
        feature_inheritable=inheritable)


def rerun_plan(project_root, *, state=None, provider=None,
               sha_cache=None, heads=None, records=None) -> RefreshPlan:
    """由过期记录集合装配 ``PlanInputs`` → 现有 ``map_plan.decide``。
    ``state``/``heads``/``records`` 可传入 ``records_state`` 同一次装载
    的结果（不重复 read_object）。"""
    root = str(Path(project_root).resolve())
    if heads is None:
        heads = ls.read_heads(root)
    if heads is None:
        return decide(FactorReport(True, ()), PlanInputs())
    if records is None:
        records = lk.load_ledger_records(root, heads)
    if state is None:
        state = records_state(root, provider=provider, sha_cache=sha_cache,
                              heads=heads, records=records)
    state = _filter_inactive_gherkin(state, _gherkin_active())
    inputs = _plan_inputs(root, heads, records, state)
    factors = tuple(Factor("ledger", "ledger", _factor_text(m))
                    for m in state.get("mismatches") or ())
    return decide(FactorReport(True, factors), inputs)


def evaluate_ledger(project_root, *, provider=None, sha_cache=None
                    ) -> "tuple[dict, RefreshPlan]":
    """一次装载同时给出 ``records_state`` 与 ``rerun_plan``（共用 heads
    与记录列表，read_object 上限 = 当前记录数 + 常数）。"""
    root = str(Path(project_root).resolve())
    heads, records = load_inputs(root)
    state = records_state(root, provider=provider, sha_cache=sha_cache,
                          heads=heads, records=records)
    plan = rerun_plan(root, state=state, provider=provider,
                      sha_cache=sha_cache, heads=heads, records=records)
    return state, plan


# ───────────────── D18 统一新鲜状态字典组装（SEE-1807 B02） ─────────────────


def _status_missing() -> dict:
    return {
        "present": False, "fresh": False, "factors": [],
        "would_refresh": "create", "scope": [], "reason": "map_missing",
        "last_cost": "unknown", "mismatches": [], "stale_records": [],
        "missing": [], "targets": _empty_targets(),
    }


def _status_list(value) -> list:
    return list(value) if value is not None else []


def _status_targets(value) -> dict:
    return dict(value) if isinstance(value, dict) else _empty_targets()


def _status_scope(mismatches: list) -> list:
    """失配维度集合：`mismatches` 各条目 `kind` 非空去重排序（具真实区分度）。"""
    return sorted({str(m["kind"]) for m in mismatches if m.get("kind")})


def _status_last_cost(heads: dict) -> "float | str":
    inc = (heads.get("meta") or {}).get("increment") or {}
    vals = [v for v in (inc.get("arm_exec_s"), inc.get("gherkin_leg_exec_s"))
            if isinstance(v, (int, float))]
    if not vals:
        return "unknown"
    return round(sum(vals), 3)


def _status_plan_brief(fresh: bool, plan) -> tuple:
    if fresh:
        return None, None
    would = plan.would_refresh if plan.would_refresh is not None else "increment"
    reason = plan.reason if plan.reason is not None else "ledger_records_stale"
    return would, reason


def _assemble_status(heads: dict, state: dict, plan) -> dict:
    fresh = bool(state.get("fresh"))
    mismatches = _status_list(state.get("mismatches"))
    factors = [_factor_text(m) for m in mismatches]
    would, reason = _status_plan_brief(fresh, plan)
    return {
        "present": True, "fresh": fresh, "factors": factors,
        "would_refresh": would, "scope": _status_scope(mismatches),
        "reason": reason, "last_cost": _status_last_cost(heads),
        "mismatches": mismatches,
        "stale_records": _status_list(state.get("stale_records")),
        "missing": _status_list(state.get("missing")),
        "targets": _status_targets(state.get("targets")),
    }


def ledger_status_dict(project_root, files=None, provider=None,
                       sha_cache=None) -> dict:
    """统一账本新鲜状态字典组装单源（D18）：`records_state` + `rerun_plan`。

    `ledger_entry.freshness_state` 直接薄委托本函数（B08 `map_status.status` 等
    旧门面切源时共用本单源，不重复拼状态键）。`files` 为签名兼容保留参数：
    新鲜度按 `records_state` 全账本 R+M+T 判据求值，不按 `files` 缩窄。"""
    heads, records = load_inputs(project_root)
    state = records_state(project_root, provider=provider, sha_cache=sha_cache,
                          heads=heads, records=records)
    if heads is None:
        return _status_missing()
    plan = rerun_plan(project_root, state=state, provider=provider,
                      sha_cache=sha_cache, heads=heads, records=records)
    return _assemble_status(heads, state, plan)
