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

from ..map_errors import MapContractError
from ..map_plan import RefreshPlan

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
    from .map_source import load_map, map_path

    baseline = project_legacy_doc(root)
    if isinstance(baseline, dict):
        return baseline
    path0 = map_path(Path(root))
    baseline = load_map(path0) if path0 else None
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
    from .map_source import load_map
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
        return load_map(str(prod_p))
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


def full_channel_arms(root: str, state: dict,
                      plan: "RefreshPlan | None" = None) -> dict:
    """裁定 D：某臂全部在册身份都过期（R 或 M 命中、该臂无未过期记录）
    且在册身份数 ≥ 阈值时，该臂改用现行完整测量通道。只在开跑前判定
    并具名披露，不改新鲜度语义。返回 ``{arm: 依据}``。"""
    from . import ledger_store as ls

    heads = ls.read_heads(root) or {}
    expired = {str(s.get("identity")) for s in state.get("stale_records")
               or () if s.get("identity")}
    chosen: dict = {}
    for arm in ("gut_full", "gherkin"):
        registered = _arm_identities(heads, arm)
        if len(registered) < FULL_ARM_ALL_EXPIRED_THRESHOLD:
            continue
        if not (registered - expired):
            chosen[arm] = {
                "arm": arm, "registered": len(registered),
                "expired": len(registered),
                "threshold": FULL_ARM_ALL_EXPIRED_THRESHOLD}
    return chosen


def _run_full_channel(root: str, baseline: dict, timeout_s: int,
                      *, renew_deadline=None, renew_budget_s=None,
                      renew_budget_source: str = "",
                      shard_width: int = 6,
                      gherkin_shards: int = 4) -> dict:
    """现行完整测量通道（分片并行，产物写私有路径，不覆盖兼容图；
    结果只入账本逐记录写回，不借整臂 prune）。"""
    from ..toolchain_face import build_recipe
    from .map_generate import measure_map_doc
    from .map_source import load_map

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
        return load_map(str(prod_p))
    finally:
        _shutil.rmtree(td, ignore_errors=True)


def _export_paths(root: str) -> Path:
    from .map_source import map_path

    return Path(map_path(Path(root)) or str(
        Path(root) / ".qa-cache" / "attribution-map.json"))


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


def _attach_increment(produced: dict, baseline: dict, plan) -> dict:
    """完整通道产物无 ``increment`` 块：按本轮过期计划附上逐记录写回
    清单（只更新本轮过期身份、显式 dropped 剔除、未跑成不动）。"""
    inc = dict(baseline.get("increment") or {})
    inputs = plan.inputs
    inc.update({
        "mode": "incremental",
        "reason": None,
        "base_recipe_hash": baseline.get("report_recipe_hash"),
        "changed_files": dict(inputs.classes or {}),
        "rerun_scripts": list(inputs.gut_rerun),
        "dropped_scripts": list(inputs.gut_dropped),
        "rerun_sources": dict(inputs.gut_sources or {}),
        "gherkin_rerun_features": list(inputs.feature_rerun),
        "gherkin_dropped_features": list(inputs.feature_dropped),
        "increments_since_full": int(
            inc.get("increments_since_full") or 0) + 1,
        "rerun_executions": [],
    })
    out = dict(produced)
    out["increment"] = inc
    return out


def _round_outcome(root: str, produced: dict, full_arms: dict) -> dict:
    from .ledger_projection import export_legacy_map, project_legacy_doc
    from .map_source import map_path
    from .map_view import MapView

    export_legacy_map(root)
    final = project_legacy_doc(root, align=False) or produced
    path = map_path(Path(root)) or str(
        Path(root) / ".qa-cache" / "attribution-map.json")
    out = {"fresh": True, "already_fresh": False,
           "view": MapView(root, final, map_path=path)}
    out["executor"] = {
        "channel": "full_measurement" if full_arms else "incremental",
        "full_arms": full_arms or {},
        "threshold": FULL_ARM_ALL_EXPIRED_THRESHOLD}
    return out


def _carry_mismatches(exc: Exception, state: dict) -> MapContractError:
    """异常转换时一并带上 .mismatches / .stale_records（不丢属性）。"""
    from ..map_errors import carry_failure_attrs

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
             full_arms: dict, *, renew_deadline=None, renew_budget_s=None,
             renew_budget_source: str = "", shard_width: int = 6,
             gherkin_shards: int = 4) -> dict:
    """按裁定 D 的执行器选择产出续新产物（增量腿或完整通道）。"""
    kwargs = {
        "renew_deadline": renew_deadline, "renew_budget_s": renew_budget_s,
        "renew_budget_source": renew_budget_source,
        "shard_width": shard_width, "gherkin_shards": gherkin_shards}
    if full_arms:
        produced = _run_full_channel(root, baseline, timeout_s, **kwargs)
        return _attach_increment(produced, baseline, plan)
    return _run_increment(root, baseline, timeout_s, plan, **kwargs)


def refresh_ledger_round(root: str, files: "list[str]", timeout_s: int, *,
                         renew_deadline: "float | None" = None,
                         renew_budget_s=None, renew_budget_source: str = "",
                         shard_width: int = 6, gherkin_shards: int = 4,
                         t_start_wall: "float | None" = None) -> dict:
    """账本路径单轮续新（批 4 补齐）：一次装载判据/计划 → 执行器选择
    （裁定 D）→ 增量腿或完整通道（私有产物）→ 逐记录写回 → 复检
    fresh 才导出；仍过期具名失败（裁定 G）。无 heads 路径不经此处。"""
    from .ledger_gate import evaluate_ledger
    from .ledger_ingest import ingest_writeback

    state, plan = evaluate_ledger(root)
    if state["fresh"]:
        return _round_outcome(root, {}, {})
    if plan.would_refresh == "error":
        raise MapContractError(
            f"refresh refused (ledger rerun plan): {plan.reason}")
    if plan.would_refresh is None:
        ledger_round_fail(state)
    baseline = _ledger_baseline(root)
    full_arms = full_channel_arms(root, state, plan)
    before_map = _snapshot_export(root)
    try:
        produced = _produce(
            root, baseline, timeout_s, plan, full_arms,
            renew_deadline=renew_deadline, renew_budget_s=renew_budget_s,
            renew_budget_source=renew_budget_source,
            shard_width=shard_width, gherkin_shards=gherkin_shards)
        ingest_writeback(root, baseline, produced, frozenset(),
                         t_start=t_start_wall or _time.time())
    except Exception as exc:  # noqa: BLE001 — 统一契约出口，不丢属性
        _restore_export(root, before_map)
        err = _carry_mismatches(exc, state)
        if err is exc:
            raise
        raise err from exc
    state2, _plan2 = evaluate_ledger(root)
    if not state2["fresh"]:
        _restore_export(root, before_map)
        ledger_round_fail(state2)
    return _round_outcome(root, produced, full_arms)
