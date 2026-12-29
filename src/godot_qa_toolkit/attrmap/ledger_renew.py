"""SEE-1806 批 4：账本路径单轮续新的执行段。

一次装载判据 → 重跑计划 → 执行器选择（裁定 D）→ 现有增量腿或完整
测量通道（私有基线与私有产物）→ 逐记录写回 → 复检 fresh 才导出。
补跑后仍过期一律具名失败，绝不改走全量兜底；无 heads 旧路径不经
本模块。

依赖：ledger_gate / ledger_ingest / ledger_projection / ledger_store /
map_source / verdict_source / map_generate / map_errors（不回指
map_contract；map_contract 单向调用本模块）。"""

from __future__ import annotations

import json as _json
import shutil as _shutil
import tempfile
import time as _time
from pathlib import Path

from godot_qa_toolkit.map_error_types import MapContractError
from godot_qa_toolkit.map_plan import RefreshPlan

# 裁定 D：某臂全部在册身份都过期（R 或 M 命中、该臂无未过期记录）且
# 在册身份数不少于本阈值时，该臂改用现行完整测量通道（分片并行）。
# 估算依据：仓内实测算 KOL 逐脚本约 8.9 秒/本、两臂全量约 4 分钟，
# 30×8.9≈4.5 分钟与全量相当，低于此走增量更省。
FULL_ARM_ALL_EXPIRED_THRESHOLD = 30


def _mismatch_texts(state: dict) -> list:
    """失配条目 → 具名文本（完整列出，不截断）。"""
    texts = []
    for m in state.get("mismatches") or []:
        tail = m.get("file") if m.get("file") is not None \
            else (m.get("field") or m.get("kind"))
        texts.append(
            f"ledger_record:{m.get('identity')}:{m.get('reason')}:{tail}")
    return texts


def ledger_round_fail(state: dict, *, failed: "list | None" = None) -> None:
    """账本续新轮后仍有失配：具名失败（附剩余 mismatches/stale_records，
    兼容图不动；绝不改走全量）。异常携带 mismatches / stale_records。"""
    texts = _mismatch_texts(state)
    if failed:
        texts.extend(str(x) for x in failed)
    err = MapContractError(
        "refresh still stale after ledger renewal (ledger_records_stale): "
        + "; ".join(texts))
    err.mismatches = state.get("mismatches") or []
    err.stale_records = state.get("stale_records") or []
    raise err


def _ledger_baseline(root: str) -> dict:
    """增量基线取账本投影（已含对齐自检字段）；无投影回退旧图。"""
    from .ledger_projection import project_legacy_doc
    from .map_source import default_map_path, load_map_file

    baseline = project_legacy_doc(root)
    if isinstance(baseline, dict):
        return baseline
    path0 = Path(default_map_path(root))
    baseline = load_map_file(str(path0)) if path0.is_file() else None
    if not isinstance(baseline, dict):
        raise MapContractError(
            "ledger refresh round requires a baseline project/map")
    return baseline


def _private_product_path(root: str) -> "tuple[Path, Path]":
    """私有产物文件路径与所属临时目录（finally 清理；不覆盖兼容图）。"""
    cache_dir = Path(root) / ".qa-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    td = Path(tempfile.mkdtemp(dir=str(cache_dir), prefix=".ledger-round."))
    return td / "product.json", td


def _run_increment(root: str, baseline: dict, timeout_s: int, plan,
                   *, renew_deadline=None, renew_budget_s=None,
                   renew_budget_source: str = "",
                   shard_width: int = 6, gherkin_shards: int = 4) -> dict:
    """现有增量腿（私有产物文件，不覆盖兼容图）；账本路径传现值环境
    哈希并跳过旧六面装填前 assert（改 check_view_contract）。"""
    from .map_source import load_map_file
    from .verdict_source import _prepare_increment_renewal

    prod_p, td = _private_product_path(root)
    try:
        prod_p.write_text(
            _json.dumps(baseline, ensure_ascii=False), encoding="utf-8")
        _prepare_increment_renewal(
            baseline, root, str(prod_p), [], timeout_s, plan=plan,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards,
            current_env_hashes=True, skip_legacy_fresh_assert=True)
        return load_map_file(str(prod_p))
    finally:
        _shutil.rmtree(td, ignore_errors=True)


def _arm_identities(heads: dict, arm: str) -> set:
    ids: set = set()
    for table in ("method_heads", "script_heads"):
        for ident in (heads.get(table) or {}):
            is_gh = str(ident).startswith("gherkin://")
            if (arm == "gherkin") == is_gh:
                ids.add(str(ident))
    return ids


def _gherkin_paused() -> bool:
    from .ledger_evidence import gherkin_paused

    return gherkin_paused()


def _arm_all_expired(heads: dict, arm: str, expired: set):
    registered = _arm_identities(heads, arm)
    if len(registered) < FULL_ARM_ALL_EXPIRED_THRESHOLD:
        return None
    if registered - expired:
        return None
    return {"arm": arm, "registered": len(registered),
            "expired": len(registered),
            "threshold": FULL_ARM_ALL_EXPIRED_THRESHOLD}


def _active_arms() -> list:
    arms = ["gut_full"]
    if not _gherkin_paused():
        arms.append("gherkin")
    return arms


def full_channel_arms(root: str, state: dict,
                      plan: "RefreshPlan | None" = None) -> dict:
    """裁定 D：某臂全部在册身份都过期（R 或 M 命中、该臂无未过期记录）
    且在册身份数 ≥ 阈值时，该臂改用现行完整测量通道。只在开跑前判定
    并具名披露，不改新鲜度语义。当前停用的 Gherkin 臂不计入。
    返回 ``{arm: 依据}``。"""
    from . import ledger_gate
    from . import ledger_store as ls

    heads = ls.read_heads(root) or {}
    expired = {str(s.get("identity")) for s in state.get("stale_records")
               or () if s.get("identity")}
    # SEE-1823 D-001：仅内容文件输入失效的记录不触发整臂全量通道
    expired -= ledger_gate.content_only_expired(root, state)
    chosen: dict = {}
    for arm in _active_arms():
        info = _arm_all_expired(heads, arm, expired)
        if info is not None:
            chosen[arm] = info
    return chosen


def _run_full_channel(root: str, baseline: dict, timeout_s: int,
                      *, renew_deadline=None, renew_budget_s=None,
                      renew_budget_source: str = "",
                      shard_width: int = 6,
                      gherkin_shards: int = 4) -> dict:
    """现行完整测量通道（分片并行，产物写私有路径，不覆盖兼容图；
    结果只入账本逐记录写回，不借整臂 prune）。"""
    from godot_qa_toolkit.toolchain_face import build_recipe
    from .map_generate import measure_map_doc
    from .map_source import load_map_file

    recipe, error = build_recipe(root)
    if error is not None:
        raise MapContractError(
            f"ledger full measurement channel recipe unavailable: {error}")
    targets = [str(Path(root) / t)
               for t in (baseline.get("target_files") or [])]
    targets = [t for t in targets if Path(t).is_file()]
    prod_p, td = _private_product_path(root)
    try:
        measure_map_doc(
            root, targets, recipe, attribution_out=str(prod_p),
            timeout_s=timeout_s, renew_deadline=renew_deadline,
            renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards)
        return load_map_file(str(prod_p))
    finally:
        _shutil.rmtree(td, ignore_errors=True)


def _export_paths(root: str) -> Path:
    from .map_source import default_map_path

    return Path(default_map_path(root))


def _snapshot_export(root: str) -> "bytes | None":
    p = _export_paths(root)
    return p.read_bytes() if p.is_file() else None


def _restore_export(root: str, before: "bytes | None") -> None:
    """失败路径：兼容图保持旧字节（不导出非 fresh 投影）。"""
    p = _export_paths(root)
    if before is None:
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
        return
    if not p.is_file() or p.read_bytes() != before:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(before)


def _refresh_arms(plan) -> set:
    """本轮要刷新（有重跑面）的臂：需在完整通道产物里校验有效。"""
    inputs = plan.inputs
    arms = set()
    if inputs.gut_rerun or inputs.gut_dropped:
        arms.add("gut_full")
    if inputs.feature_rerun or inputs.feature_dropped:
        arms.add("gherkin")
    return arms


def _arm_state_allowed(arm: str, st: dict) -> bool:
    if arm == "gherkin" and _gherkin_paused():
        return st.get("state") in ("valid", "disabled")
    return st.get("state") == "valid"


def _arm_gate_error(arm: str, st: dict, state: dict) -> MapContractError:
    err = MapContractError(
        f"ledger full channel product arm not valid: arm={arm} "
        f"state={st.get('state')!r} "
        f"invalid_reason={st.get('invalid_reason')!r}; "
        + "; ".join(_mismatch_texts(state)))
    err.mismatches = list(state.get("mismatches") or [])
    err.stale_records = list(state.get("stale_records") or [])
    return err


def _validate_full_product(product: dict, state: dict, plan) -> None:
    """完整通道产物先过闸：刷新臂须 valid（停用 Gherkin 允许 disabled），
    并过视图契约；不满足具名失败（带臂状态/原因与失配身份）。"""
    from .map_view import check_view_contract

    states = (product or {}).get("arms_state") or {}
    for arm in sorted(_refresh_arms(plan)):
        st = states.get(arm)
        st = st if isinstance(st, dict) else {}
        if not _arm_state_allowed(arm, st):
            raise _arm_gate_error(arm, st, state)
    check_view_contract(product)


def _evidence_ident(ident: str, gut_ev, gh_ev, gut_scripts: set,
                    gh_features: set) -> None:
    from godot_qa_toolkit.map_facts import gherkin_feature_of
    from .ledger_evidence import has_identity_evidence

    table = "method_heads" if "::" in ident else "script_heads"
    empty = frozenset()
    if ident.startswith("gherkin://"):
        if has_identity_evidence(
                ident, table=table, row_idents=gh_ev[0],
                verdict_idents=gh_ev[1], executed=empty, pairs=empty):
            key = gherkin_feature_of(ident)
            if key:
                gh_features.add(key)
        return
    if not has_identity_evidence(
            ident, table=table, row_idents=gut_ev[0],
            verdict_idents=gut_ev[1], executed=empty, pairs=empty):
        return
    script = ident.partition("::")[0]
    if script:
        gut_scripts.add(Path(script).name)


def _evidence_surface(produced: dict, state: dict) -> "tuple[set, set]":
    from .ledger_evidence import product_arm_evidence

    gut_ev = product_arm_evidence(produced, "gut_full")
    gh_ev = product_arm_evidence(produced, "gherkin")
    gut_scripts: set = set()
    gh_features: set = set()
    for entry in state.get("stale_records") or ():
        ident = str(entry.get("identity") or "")
        if ident:
            _evidence_ident(ident, gut_ev, gh_ev, gut_scripts, gh_features)
    return gut_scripts, gh_features


def _attach_increment(produced: dict, baseline: dict, plan,
                      state: dict) -> dict:
    """完整通道产物无 ``increment`` 块：按产物证据附逐记录写回清单
    （只有出现在行表或判定表的过期身份才进重跑面；没证据的旧指针
    不动、继续过期；显式 dropped 照旧）。"""
    inputs = plan.inputs
    gut_scripts, gh_features = _evidence_surface(produced, state)
    sources = {k: v for k, v in (inputs.gut_sources or {}).items()
               if Path(k).name in gut_scripts}
    inc = dict(baseline.get("increment") or {})
    inc.update({
        "mode": "incremental",
        "reason": None,
        "base_recipe_hash": baseline.get("report_recipe_hash"),
        "changed_files": dict(inputs.classes or {}),
        "rerun_scripts": sorted(gut_scripts),
        "dropped_scripts": list(inputs.gut_dropped),
        "rerun_sources": sources,
        "gherkin_rerun_features": sorted(gh_features),
        "gherkin_dropped_features": list(inputs.feature_dropped),
        "increments_since_full": int(
            inc.get("increments_since_full") or 0) + 1,
        "rerun_executions": [],
    })
    out = dict(produced)
    out["increment"] = inc
    return out


def _round_outcome(root: str, produced: dict, full_arms: dict, *,
                   scope_channel: "str | None" = None) -> dict:
    from .ledger_projection import export_legacy_map, project_legacy_doc
    from .map_read import view_from_doc
    from .map_source import default_map_path

    export_legacy_map(root)
    final = project_legacy_doc(root, align=False) or produced
    path = default_map_path(root)
    out = {"fresh": True, "already_fresh": False,
           "view": view_from_doc(root, final, map_path=path)}
    if scope_channel:
        channel = scope_channel
    elif full_arms:
        channel = "full_measurement"
    else:
        channel = "incremental"
    out["executor"] = {
        "channel": channel,
        "full_arms": full_arms or {},
        "threshold": FULL_ARM_ALL_EXPIRED_THRESHOLD}
    return out


def _carry_mismatches(exc: Exception, state: dict) -> MapContractError:
    """异常转换时一并带上 .mismatches / .stale_records（不丢属性）。"""
    from godot_qa_toolkit.map_error_types import carry_failure_attrs

    if isinstance(exc, MapContractError):
        if getattr(exc, "mismatches", None) is None:
            exc.mismatches = list(state.get("mismatches") or [])
            exc.stale_records = list(state.get("stale_records") or [])
        return exc
    err = MapContractError(
        f"renewal pipeline failed ({type(exc).__name__}): {exc}")
    err.mismatches = list(state.get("mismatches") or [])
    err.stale_records = list(state.get("stale_records") or [])
    carry_failure_attrs(err, exc)
    return err


def _produce(root: str, baseline: dict, timeout_s: int, plan,
             full_arms: dict, *, state=None, renew_deadline=None,
             renew_budget_s=None, renew_budget_source: str = "",
             shard_width: int = 6, gherkin_shards: int = 4) -> dict:
    """按裁定 D 的执行器选择产出续新产物（增量腿或完整通道）。"""
    kwargs = {
        "renew_deadline": renew_deadline, "renew_budget_s": renew_budget_s,
        "renew_budget_source": renew_budget_source,
        "shard_width": shard_width, "gherkin_shards": gherkin_shards}
    if full_arms:
        produced = _run_full_channel(root, baseline, timeout_s, **kwargs)
        _validate_full_product(produced, state or {}, plan)
        return _attach_increment(produced, baseline, plan, state or {})
    return _run_increment(root, baseline, timeout_s, plan, **kwargs)


def _scope_measure_step(root: str, targets: dict,
                        timeout_s: int, *, renew_deadline=None,
                        renew_budget_s=None, renew_budget_source: str = "",
                        shard_width: int = 6, gherkin_shards: int = 4
                        ) -> dict:
    """③ 只插新纳入/变化目标文件的一次测量（打桩点 measure_map_doc，
    仅把目标文件作为 targets）。返回产物（供合并与簿记复用）。"""
    from godot_qa_toolkit.toolchain_face import build_recipe
    from .map_generate import measure_map_doc
    from .map_source import load_map_file

    files = sorted(set(targets.get("added") or ())
                   | set(targets.get("recheck") or ()))
    if not files:
        return {}
    recipe, error = build_recipe(root)
    if error is not None:
        raise MapContractError(
            f"ledger scope measure recipe unavailable: {error}")
    abs_targets = [str(Path(root) / rel) for rel in files
                   if (Path(root) / rel).is_file()]
    prod_p, td = _private_product_path(root)
    try:
        measure_map_doc(
            root, abs_targets, recipe, attribution_out=str(prod_p),
            timeout_s=timeout_s, renew_deadline=renew_deadline,
            renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards)
        return load_map_file(str(prod_p))
    finally:
        _shutil.rmtree(td, ignore_errors=True)


def _validate_scope_product_arms(product: dict) -> None:
    """M2：差集产物臂有效性闸——GUT 恒校验，Gherkin 未停用时校验；
    不满足具名失败，不并事实、不动簿记。"""
    states = (product or {}).get("arms_state") or {}
    bad: list = []
    for arm in _active_arms():
        st = states.get(arm)
        st = st if isinstance(st, dict) else {}
        if st.get("state") != "valid":
            bad.append(f"{arm}={st.get('state')!r}")
    if bad:
        raise MapContractError(
            "ledger scope product arm not valid: " + "; ".join(bad))


def _arm_payload_ok(product: dict, arm: str) -> dict:
    """产物单臂 payload（仅 valid 臂出场，invalid/disabled 臂行不并）。"""
    state = (product.get("arms_state") or {}).get(arm) or {}
    if state.get("state") != "valid":
        return {}
    return (product.get("arms") or {}).get(arm) or {}


def _slot_absorb(out: dict, ident: str, rel: str, vals,
                 fns) -> None:
    """单 (身份, 文件) 行/函数事实并入 out 槽位。"""
    slot = out.setdefault(str(ident), {})
    slot.setdefault("lines", {}).setdefault(rel, sorted(set(map(int, vals))))
    for fn in fns or ():
        slot.setdefault("functions", set()).add(str(fn))


def _collect_lane_facts(payload: dict, table_key: str, fn_key: str,
                        wanted: set, out: dict) -> None:
    """单车道行表按目标文件过滤后并入 out。"""
    for ident, by_rel in (payload.get(table_key) or {}).items():
        fns = (payload.get(fn_key) or {}).get(ident)
        for rel, vals in (by_rel or {}).items():
            if rel in wanted:
                _slot_absorb(out, ident, rel, vals, fns)


def _collect_arm_facts(payload: dict, wanted: set, out: dict) -> None:
    """单臂行/函数事实按目标文件过滤后并入 out。"""
    for table_key, fn_key in (("test_to_lines", "test_to_functions"),
                              ("script_to_lines", "script_to_functions")):
        _collect_lane_facts(payload, table_key, fn_key, wanted, out)


def _measured_facts_of(product: dict, targets: dict) -> dict:
    """产物中只保留本次目标文件的 {identity: {lines:…, functions:…}}。"""
    wanted = set(targets.get("added") or ()) | set(targets.get("recheck")
                                                   or ())
    out: dict = {}
    for arm in ("gut_full", "gherkin"):
        _collect_arm_facts(_arm_payload_ok(product, arm), wanted, out)
    for slot in out.values():
        if "functions" in slot:
            slot["functions"] = sorted(slot["functions"])
    return out


def _merge_scope_facts(root: str, targets: dict, product: dict,
                       e0: set) -> list:
    """③ 把本次目标文件实测行/函数事实并入 E0 之外的新鲜记录（M1：
    recheck 量到的行事实同样并入）。"""
    from .ledger_scope import merge_additions

    measured = _measured_facts_of(product, targets)
    return merge_additions(root, measured, e0)


def _targets_after(roots: list, targets: dict) -> list:
    new_t = set(roots) - set(targets.get("removed") or ())
    new_t |= set(targets.get("added") or ())
    return sorted(new_t)


def _head_root_files(heads: dict) -> list:
    return sorted({str(t).removeprefix("res://")
                   for t in (heads.get("target_files") or ())
                   if str(t).strip()})


def _read_heads(root: str) -> dict:
    from .ledger_store import read_heads

    return read_heads(root) or {}


def _target_only(entry: dict) -> bool:
    ident = str(entry.get("identity") or "")
    return ident.startswith("target:")


def _missing_idents(state: dict) -> set:
    return {str(m.get("identity")) for m in state.get("missing") or ()
            if m.get("identity")}


def _reassert_scope_book(root: str, *, added, recheck) -> None:
    """增量写回后重申差集簿记（写回可能覆盖 target_files/file_sha）。"""
    from godot_qa_toolkit.toolchain_face import scope_rules_snapshot
    from .ledger_scope import update_after_scope_diff

    heads = _read_heads(root)
    new_targets = sorted(set(_head_root_files(heads))
                         | {str(x) for x in added or ()})
    update_after_scope_diff(
        root, added=list(added or ()), recheck=list(recheck or ()),
        new_targets=new_targets,
        scope_snapshot=scope_rules_snapshot(root))


def _scope_diff_outcome(state: dict) -> dict:
    targets = state.get("targets") or {}
    return {"scope_diff": {
        "removed": sorted(targets.get("removed") or []),
        "added": sorted(targets.get("added") or []),
        "recheck": sorted(targets.get("recheck") or [])}}


def _scope_has_diff(state: dict) -> bool:
    targets = state.get("targets") or {}
    return bool(targets.get("removed") or targets.get("added")
                or targets.get("recheck"))


def _apply_scope_removals(root: str, targets: dict) -> None:
    from .ledger_scope import apply_removals

    if targets.get("removed"):
        apply_removals(root, targets["removed"])


def _scope_measure_and_merge(root: str, state: dict, outcome: dict,
                             timeout_s: int, *, e0: set,
                             renew_deadline=None, renew_budget_s=None,
                             renew_budget_source: str = "",
                             shard_width: int = 6,
                             gherkin_shards: int = 4) -> dict:
    product = _scope_measure_step(
        root, state.get("targets") or {}, timeout_s,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards)
    _validate_scope_product_arms(product)
    merged = _merge_scope_facts(root, state.get("targets") or {},
                                product, e0)
    outcome["scope_diff"]["merged_records"] = len(merged)
    return product


def _update_scope_book(root: str, state: dict, product: dict) -> None:
    from godot_qa_toolkit.toolchain_face import scope_rules_snapshot
    from .ledger_scope import update_after_scope_diff

    heads = _read_heads(root)
    targets = state.get("targets") or {}
    new_targets = _targets_after(_head_root_files(heads), targets)
    update_after_scope_diff(
        root, added=targets.get("added") or [],
        recheck=targets.get("recheck") or [],
        new_targets=new_targets,
        scope_snapshot=scope_rules_snapshot(root), product=product)


def _scope_needs_measure(state: dict) -> bool:
    targets = state.get("targets") or {}
    return bool(targets.get("added") or targets.get("recheck"))


def _run_scope_round(root: str, state: dict,
                     timeout_s: int, *, e0: set,
                     renew_deadline=None, renew_budget_s=None,
                     renew_budget_source: str = "",
                     shard_width: int = 6, gherkin_shards: int = 4
                     ) -> "tuple[dict, dict | None]":
    """①③ 差集步骤：removed 零引擎清 + added/recheck 一次测量与合并。
    返回 (scope_product, outcome_delta)；scope_product 为空 dict 表示
    纯 removed 轮（零引擎）。"""
    outcome = _scope_diff_outcome(state)
    if not _scope_has_diff(state):
        return {}, None
    _apply_scope_removals(root, state.get("targets") or {})
    product: dict = {}
    if _scope_needs_measure(state):
        product = _scope_measure_and_merge(
            root, state, outcome, timeout_s, e0=e0,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards)
    _update_scope_book(root, state, product)
    return product, outcome


def _renew_stale(root: str, state: dict, plan, timeout_s: int, *,
                 renew_deadline, renew_budget_s, renew_budget_source: str,
                 shard_width: int, gherkin_shards: int,
                 t_start_wall, env_subkey_provider=None
                 ) -> "tuple[dict, dict]":
    """④ 剩余过期：增量腿/执行器选择 + 逐记录写回。
    返回 (produced, full_arms)。"""
    from .ledger_ingest import ingest_writeback

    full_arms = full_channel_arms(root, state, plan)
    baseline = _ledger_baseline(root)
    produced = _produce(
        root, baseline, timeout_s, plan, full_arms, state=state,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards)
    ingest_writeback(root, baseline, produced, frozenset(),
                     env_subkey_provider=env_subkey_provider,
                     t_start=t_start_wall or _time.time())
    return produced, full_arms


def _eval_and_renew_or_settle(
        root: str, scope_out: "dict | None", scope_touched: bool,
        scope_product: dict, timeout_s: int, *,
        renew_deadline, renew_budget_s, renew_budget_source: str,
        shard_width: int, gherkin_shards: int,
        t_start_wall, env_subkey_provider=None
        ) -> "tuple[dict, dict, dict, bool]":
    """④ 重取过期计划，非空走增量腿/执行器选择 + 差集簿记重申。
    纯差集轮（E0 外已新鲜）不再整轮写回（H1 修：局部产物不送入
    ingest_writeback 防 heads 被截断）。返回 (state, produced,
    full_arms, renewed)。"""
    from .ledger_gate import evaluate_ledger

    if env_subkey_provider is None:
        state, plan = evaluate_ledger(root)
    else:
        state, plan = evaluate_ledger(root, provider=env_subkey_provider)
    if not state["fresh"] and plan.would_refresh is None:
        ledger_round_fail(state)
    if not state["fresh"]:
        produced, full_arms = _renew_stale(
            root, state, plan, timeout_s,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards,
            t_start_wall=t_start_wall,
            env_subkey_provider=env_subkey_provider)
        if scope_out is not None and scope_touched:
            _reassert_scope_book(
                root, added=scope_out["scope_diff"].get("added") or (),
                recheck=scope_out["scope_diff"].get("recheck") or ())
        return state, produced, full_arms, True
    return state, scope_product, {}, False


def _refresh_body(root: str, state: dict, plan, timeout_s: int, *,
                  renew_deadline, renew_budget_s,
                  renew_budget_source: str, shard_width: int,
                  gherkin_shards: int,
                  t_start_wall, env_subkey_provider=None
                  ) -> "tuple[dict, dict, dict, dict, bool]":
    """refresh 主体（不含异常处理与终检），返回 (state, produced,
    full_arms, extra, renewed)。"""
    e0 = {str(s.get("identity"))
          for s in (state.get("stale_records") or ())
          if s.get("identity") and not _target_only(s)}
    e0 |= _missing_idents(state)
    scope_product, scope_out = _run_scope_round(
        root, state, timeout_s, e0=e0,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards)
    scope_touched = bool(scope_out and any(
        scope_out["scope_diff"].values()))
    state, produced, full_arms, renewed = _eval_and_renew_or_settle(
        root, scope_out, scope_touched, scope_product,
        timeout_s, renew_deadline=renew_deadline,
        renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards,
        t_start_wall=t_start_wall,
        env_subkey_provider=env_subkey_provider)
    extra = scope_out if scope_out else {}
    return state, produced, full_arms, extra, renewed


def _refresh_guarded(root: str, state: dict, plan, timeout_s: int, *,
                     renew_deadline, renew_budget_s,
                     renew_budget_source: str, shard_width: int,
                     gherkin_shards: int, t_start_wall,
                     before_map: "dict | None",
                     env_subkey_provider=None
                     ) -> "tuple[dict, dict, dict, dict, bool]":
    """refresh 主体 + 统一契约异常出口（还原兼容图、不丢失配属性）。"""
    try:
        return _refresh_body(
            root, state, plan, timeout_s,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards,
            t_start_wall=t_start_wall,
            env_subkey_provider=env_subkey_provider)
    except Exception as exc:  # noqa: BLE001 — 统一契约出口，不丢属性
        _restore_export(root, before_map)
        err = _carry_mismatches(exc, state)
        if err is exc:
            raise
        raise err from exc


def refresh_ledger_round(root: str, files: "list[str]", timeout_s: int, *,
                         renew_deadline: "float | None" = None,
                         renew_budget_s=None, renew_budget_source: str = "",
                         shard_width: int = 6, gherkin_shards: int = 4,
                         t_start_wall: "float | None" = None) -> dict:
    """账本路径单轮续新（批 4 补齐）：一次装载判据/计划 → 执行器选择
    （裁定 D）→ 增量腿或完整通道（私有产物）→ 逐记录写回 → 复检
    fresh 才导出；仍过期具名失败（裁定 G）。无 heads 路径不经此处。"""
    from .ledger_gate import evaluate_ledger
    from .ledger_ingest import _memoized_env_subkey_provider

    # SEE-1823 QA HIGH-1（ADR-0031 决策 4「写回同批同口径」）：整轮共用
    # 同一份 env_subkey 求值快照（局部 memo，随本轮回调释放）——写回与
    # 紧接复检（state2）之间不因探针瞬态（godot --version 失败得
    # unknown、复检成功）产生自检误杀。
    env_provider = _memoized_env_subkey_provider(None, root)
    state, plan = evaluate_ledger(root, provider=env_provider)
    if state["fresh"]:
        return _round_outcome(root, {}, {})
    if plan.would_refresh == "error":
        raise MapContractError(
            f"refresh refused (ledger rerun plan): {plan.reason}")
    if plan.would_refresh is None:
        ledger_round_fail(state)
    before_map = _snapshot_export(root)
    state, produced, full_arms, extra, renewed = _refresh_guarded(
        root, state, plan, timeout_s,
        renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
        renew_budget_source=renew_budget_source,
        shard_width=shard_width, gherkin_shards=gherkin_shards,
        t_start_wall=t_start_wall, before_map=before_map,
        env_subkey_provider=env_provider)
    state2, _plan2 = evaluate_ledger(root, provider=env_provider)
    if not state2["fresh"]:
        _restore_export(root, before_map)
        ledger_round_fail(state2)
    # scope_diff 只留给纯差集轮（④ 没跑时），不盖增量腿/完整通道
    scope_channel = ("scope_diff" if not renewed and extra.get("scope_diff")
                     else None)
    out = _round_outcome(root, produced, full_arms,
                         scope_channel=scope_channel)
    out.update(extra)
    return out
