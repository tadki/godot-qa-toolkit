"""SEE-1807 B05a：账本原生续新闭环单源（统一选测 → 分流 → 纯执行 → facts 写回 → 全 fresh 复检）。

`ledger_entry.refresh_ledger` 与 `ledger_entry.select_and_renew` 薄委托到本模块。
不读写 `attribution-map.json`、不调用 `export_legacy_map`/`project_legacy_doc`/`load_map` 等
旧图函数、不依赖旧 `MapView`（outcome 不产 `view`；`view` 与 `map_contract.refresh` 的
对接在 B08 统一薄委托时按账本支撑 `MapView` 定稿，见 `docs/contracts/ledger-interface.md`）。
旧 `ledger_renew.refresh_ledger_round` 与 `ledger_gate.rerun_plan` 保留给尚未迁移的
`map_contract.refresh`/`map_status` 至 B08，本模块不改写它们的外部契约。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from godot_qa_toolkit import map_facts, toolchain_face
from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb

__all__ = [
    "plan_brief",
    "refresh_cycle",
    "select_and_renew_cycle",
    "split_selection_for_renew",
]

_GHERKIN_HARNESS_PREFIX = "res://addons/gqt_gherkin/"


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _norm(v) -> str:
    return _s(v).removeprefix("res://")


def _as_res(v) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


def _shared_env(provider):
    base = provider if provider is not None else lk.env_subkey_provider
    memo: dict = {}

    def _p(root, arm, lane):
        key = (str(arm), str(lane))
        if key not in memo:
            memo[key] = base(root, arm, lane)
        return memo[key]

    return _p


def _records_state(root: str, env_p) -> dict:
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    return lg.records_state(root, provider=env_p)


def _raise_round_fail(state: dict) -> None:
    from godot_qa_toolkit.attrmap import ledger_renew as lr

    lr.ledger_round_fail(state)


def _default_runner():
    from godot_qa_toolkit.measurement import ledger_legs

    return ledger_legs.LedgerLegRunner()


# ───────────────── 1. 单一分流原语（B-2） ─────────────────


def _is_gut_item(s: str) -> bool:
    t = _s(s)
    return t.lower().endswith(".gd") and not t.startswith(_GHERKIN_HARNESS_PREFIX)


def _is_feature_item(s: str) -> bool:
    return _s(s).lower().endswith(".feature")


def _gut_items_res(scripts) -> list:
    return sorted({_as_res(s) for s in _l(scripts) if _is_gut_item(s)})


def _feature_items_list(scripts) -> list:
    return sorted({s for s in _l(scripts) if _is_feature_item(s)})


def _feature_map_entry_rel(v):
    if isinstance(v, (list, tuple)) and len(v) >= 1:
        return _s(v[0])
    return _s(v)


def _rel_to_feature_key(disk: dict) -> dict:
    out = {}
    for k, v in _d(disk).items():
        out[_feature_map_entry_rel(v).casefold()] = _s(k)
    return out


def _feature_entry_for(root: str, item: str, rel_to_key: dict, excluded: set):
    rel = _norm(item)
    key = rel_to_key.get(rel.casefold(), map_facts.feature_disk_key(Path(rel).stem))
    if key in excluded:
        return None
    return key, rel


def _collect_feature_targets(root: str, f_items: list, disk: dict, excluded: set) -> tuple:
    rel_to_key = _rel_to_feature_key(disk)
    keys, frels = set(), {}
    for item in f_items:
        entry = _feature_entry_for(root, item, rel_to_key, excluded)
        if entry is not None:
            keys.add(entry[0])
            frels[entry[0]] = entry[1]
    return sorted(keys), dict(sorted(frels.items()))


def _is_live_prod_gd(root: str, raw) -> bool:
    rel = _norm(raw)
    return rel.endswith(".gd") and (Path(root) / rel).is_file()


def _live_instrument_targets(root: str, selection: dict) -> list:
    return sorted({_norm(r) for r in _l(_d(selection).get("instrument_targets"))
                   if _is_live_prod_gd(root, r)})


def _is_deleted_gut_rec(rec: dict, root: str) -> bool:
    if _s(rec.get("identity")).startswith("gherkin://"):
        return False
    rel = _norm(_s(rec.get("identity")).partition("::")[0])
    return bool(rel) and not (Path(root) / rel).is_file()


def _removed_test_script_rels(root: str) -> list:
    out = set()
    for rec in ls.current_records(root):
        if _is_deleted_gut_rec(rec, root):
            out.add(_norm(_s(rec.get("identity")).partition("::")[0]))
    return sorted(out)


def split_selection_for_renew(project_root, selection, *, feature_map=None) -> dict:
    """唯一分流转换原语：把混合 `scripts` 拆成 GUT 脚本、`feature_key`、插桩差集与已删测试剔除集。

    - `.gd` GUT 项（排除 Gherkin harness 目录）进 `gut_scripts`/`gut_script_names`，绝不混入 `.feature`；
    - `.feature` 项经 `map_facts.features_disk_sha256` 权威反查（盘键 `feature_disk_key`）映射为
      `feature_key`（去掉 `res://`、非 `res://...feature` 路径），`.feature` 不进入 GUT `-gselect`；
    - `instrument_targets` 仅保留盘上存在的生产 `.gd` rel；`removed_test_scripts` 为当前账本指针中
      脚本文件已从盘上消失的 GUT 脚本 rel（供写回剔除指针与 `csv_reads` 条目）。
    """
    root = _s(Path(project_root).resolve())
    sel = _d(selection)
    scripts = _l(sel.get("scripts"))
    disk = feature_map if feature_map is not None else map_facts.features_disk_sha256(Path(root))
    excluded = set(toolchain_face.gherkin_excluded_feature_keys(root))
    fkeys, frels = _collect_feature_targets(root, _feature_items_list(scripts), disk, excluded)
    gut_scripts = _gut_items_res(scripts)
    return {
        "gut_scripts": gut_scripts,
        "gut_script_names": sorted(Path(s).name for s in gut_scripts),
        "feature_keys": fkeys, "feature_rels": frels,
        "instrument_targets": _live_instrument_targets(root, sel),
        "removed_test_scripts": _removed_test_script_rels(root),
    }


# ───────────────── 2. 同源计划摘要（`ledger_status_dict` 与本闭环共用） ─────────────────


def _targets_dirty(targets: dict) -> bool:
    return any((targets.get("added"), targets.get("removed"), targets.get("recheck")))


def _plan_reason(state: dict) -> str:
    if state.get("mismatches") or state.get("stale_records"):
        return "ledger_records_stale"
    if _targets_dirty(_d(state.get("targets"))):
        return "ledger_targets_diff"
    return "ledger_records_stale"


def _is_gut_test_rec(rec) -> bool:
    r = _d(rec)
    return r.get("arm") == ls.ARM_GUT and r.get("lane") == ls.LANE_TEST


def _gut_test_idents(records) -> set:
    return {_s(r.get("identity")) for r in _l(records) if _is_gut_test_rec(r)}


def _stale_identities(state) -> set:
    return {_s(s.get("identity")) for s in _l(_d(state).get("stale_records")) if _d(s).get("identity")}


def _full_renewal_required(state, heads, records) -> bool:
    """全量插桩判定原语（无 heads 首建或全部 GUT 方法记录均过期）。"""
    if heads is None:
        return True
    gut_ids = _gut_test_idents(records)
    if not gut_ids:
        return False
    return gut_ids <= _stale_identities(state)


def plan_brief(state, heads, records) -> tuple:
    """`(would_refresh, reason)` 单源计划摘要（与 `_run_cycle` 共用 `_full_renewal_required`）。"""
    st = _d(state)
    if st.get("fresh"):
        return None, None
    if _full_renewal_required(st, heads, records):
        return "full", "ledger_full_renewal"
    return "increment", _plan_reason(st)


# ───────────────── 3. 选测计算（一次调用产出选测与插桩差集） ─────────────────


def _prod_universe(root: str) -> list:
    return sorted(toolchain_face.production_gd_universe(root))


def _mm_file_rels(pre_state: dict) -> set:
    out = set()
    for m in _l(_d(pre_state).get("mismatches")):
        f = _d(m).get("file")
        if f:
            out.add(_norm(f))
    for item in _l(_d(pre_state).get("missing")):
        f = _d(item).get("file")
        if f:
            out.add(_norm(f))
    return out


def _target_diff_rels(pre_state: dict) -> set:
    targets = _d(_d(pre_state).get("targets"))
    out = set()
    for key in ("added", "removed", "recheck"):
        out.update(_norm(r) for r in _l(targets.get(key)))
    return out


def _rec_self_track_rel(rec: dict) -> str:
    fp = rec.get("feature_path")
    if _s(rec.get("identity")).startswith("gherkin://") and fp:
        return _norm(fp)
    return _norm(_s(rec.get("identity") or rec.get("script")).partition("::")[0])


def _stale_self_rels(root: str, pre_state: dict) -> set:
    stale_ids = {_s(s.get("identity")) for s in _l(_d(pre_state).get("stale_records")) if _d(s).get("identity")}
    out = set()
    for rec in ls.current_records(root):
        if _s(rec.get("identity")) in stale_ids:
            out.add(_rec_self_track_rel(rec))
    return out


def _auto_changed_rels(root: str, pre_state: dict) -> list:
    out = (_mm_file_rels(pre_state) | _target_diff_rels(pre_state)
           | _stale_self_rels(root, pre_state))
    return sorted(out)


def _compute_selection(root: str, files, heads_before, pre_state: dict, env_p) -> dict:
    if heads_before is None:
        return lsel.select_tests_for_changes(
            root, changed_files=_prod_universe(root), env_subkey_provider=env_p)
    if files is not None:
        return lsel.select_tests_for_changes(
            root, changed_files=list(files), env_subkey_provider=env_p)
    return lsel.select_tests_for_changes(
        root, changed_files=_auto_changed_rels(root, pre_state), env_subkey_provider=env_p)


def _ensure_inst_targets(sel_full: dict, root: str, files) -> dict:
    if _d(sel_full).get("instrument_targets") is not None:
        return sel_full
    inst = lsel.compute_instrument_targets(root, files)
    return dict(sel_full, instrument_targets=inst)


def _public_three(sel_full: dict) -> dict:
    sel = _d(sel_full)
    return {
        "scripts": list(_l(sel.get("scripts"))),
        "expired_unfilled": list(_l(sel.get("expired_unfilled"))),
        "sources": {_s(k): list(_l(v)) for k, v in _d(sel.get("sources")).items()},
    }


# ───────────────── 4. 执行计划参数与腿执行 ─────────────────


def _gut_dirs(root: str) -> list:
    p = Path(root) / ".gutconfig.json"
    if not p.is_file():
        return ["res://tests/"]
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["res://tests/"]
    dirs = _d(cfg).get("dirs")
    return [str(x) for x in _l(dirs)] if dirs else ["res://tests/"]


def _recipe_for(env_p, root: str) -> dict:
    common = _d(env_p(root, ls.ARM_GUT, ls.LANE_TEST).get("common"))
    return {"recipe_hash": canonical_sha256({"ledger_common_env": common})}


def _gherkin_on() -> bool:
    from godot_qa_toolkit import run_switches

    return not run_switches.gherkin_arm_disabled_fact()


def _load_state(root: str, env_p) -> tuple:
    """一次装载 `(heads, records, records_state)` 共享给计划判定与后续流程。"""
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    heads, records = lg.load_inputs(root)
    state = lg.records_state(root, provider=env_p, heads=heads, records=records)
    return heads, records, state


def _assert_leg_not_run(payload, label: str) -> None:
    not_run = _d(payload).get("not_run")
    if not_run:
        raise MapContractError(
            f"ledger renewal {label} leg failed to execute scripts (no forgery, abort): {not_run}")


def _default_csv_log_list(default_path) -> list:
    return [_s(default_path)] if default_path else []


def _csv_log_paths_of(fg, default_path) -> list:
    paths = _d(fg).get("csv_log_paths")
    out = [_s(p) for p in _l(paths) if _s(p)]
    if out:
        return out
    return _default_csv_log_list(default_path)


def _run_gut_parts(root: str, runner, split: dict, inst_targets: list, timeout_s,
                   gut_dirs: list, recipe: dict, tmp_dir: str, *,
                   workers=None, budget=None) -> tuple:
    gut_scripts = split["gut_scripts"]
    names = [Path(s).name for s in gut_scripts]
    csv_log_path = str(Path(tmp_dir) / "csv_reads.jsonl")
    if names and inst_targets:
        # 插桩腿归属钩子自带当前测试 meta：一次运行同时拿行覆盖与 CSV JSONL，不重跑非插桩；
        # 脚本清单以 res:// 全路径传递（R-1），批切分与并发由 runplan 计划按 workers 生效
        fg = runner.measure_gut_instrumented(
            root, inst_targets, gut_scripts, timeout_s, gut_dirs=gut_dirs,
            run_uuid=f"lc{time.time_ns():x}", recipe=recipe,
            env_extra={"GQT_CSV_READ_LOG": csv_log_path},
            workers=workers,
            renew_budget_s=(budget.left("gut_instrumented") if budget else None))
        _assert_leg_not_run(fg, "gut_instrumented")
        return fg, _csv_log_paths_of(fg, csv_log_path)
    if names:
        fg = runner.measure_gut_uninstrumented(
            root, gut_scripts, timeout_s, csv_log_path=csv_log_path,
            gut_dirs=gut_dirs, mark_current_test=True, workers=workers,
            renew_budget_s=(budget.left("gut_uninstrumented") if budget else None))
        _assert_leg_not_run(fg, "gut_uninstrumented")
        return fg, _csv_log_paths_of(fg, csv_log_path)
    return None, []


def _run_gh_part(root: str, runner, feature_keys: list, inst_targets: list,
                 timeout_s, recipe: dict, *, shards=None, budget=None) -> dict:
    if not feature_keys:
        return None
    gh = runner.measure_gherkin(
        root, feature_keys, inst_targets, timeout_s,
        run_uuid=f"lgh{time.time_ns():x}", recipe=recipe, shards=shards,
        renew_budget_s=(budget.left("gherkin") if budget else None))
    _assert_leg_not_run(gh, "gherkin")
    return gh


def _executed_gh_items(fgh, split: dict) -> set:
    out = set()
    frels = _d(_d(fgh).get("feature_rels"))
    for k in _l(_d(fgh).get("feature_keys")):
        rel = frels.get(_s(k)) or _d(split.get("feature_rels")).get(_s(k))
        if rel:
            out.add("res://" + _norm(rel))
    return out


def _executed_items_from_facts(fg, fgh, split: dict) -> list:
    out = set()
    if isinstance(fg, dict):
        out.update(_as_res(s) for s in _l(fg.get("executed_scripts")))
    if isinstance(fgh, dict):
        out.update(_executed_gh_items(fgh, split))
    return sorted(out)


def _csv_replace_scripts_from_facts(fg, csv_log_path=None) -> list:
    """§SPEC-035/R-6：``replace_scripts`` 只认「确认跑完且其批 CSV 日志已完整
    读入」的脚本（``csv_completed_scripts``），绝不取全部 ``executed_scripts``
    ——未跑成或日志缺失的脚本旧读表边原样保留（G-22 防洗白）。"""
    if not isinstance(fg, dict):
        return []
    return sorted({_norm(s) for s in _l(fg.get("csv_completed_scripts"))})


def _csv_harvest_plan(fg, default_path) -> tuple:
    """CSV 收割计划：路径表取执行 facts 的按批计划路径；显式开启采集而应有
    批路径缺失时具名报错（不按 0 行洗白）；返回 ``(paths, replace_rels)``。"""
    if not isinstance(fg, dict):
        return [], []
    paths = _csv_fact_paths(fg)
    if paths is None:
        return _csv_default_plan(default_path)
    return paths, _csv_replace_scripts_from_facts(fg)


def _csv_fact_paths(fg: dict):
    missing = [_s(x) for x in _l(fg.get("csv_missing_paths"))]
    if missing:
        raise MapContractError(
            f"csv collection enabled but batch log missing (no 0-row laundering): {missing}")
    fact_paths = [_s(p) for p in _l(fg.get("csv_log_paths")) if _s(p)]
    if not fact_paths:
        return None
    _require_existing(fact_paths)
    return fact_paths


def _require_existing(paths: list) -> None:
    gone = [p for p in paths if not Path(p).is_file()]
    if gone:
        raise MapContractError(f"planned csv log missing before harvest: {gone}")


def _csv_default_plan(default_path) -> tuple:
    default_paths = _default_csv_log_list(default_path)
    if default_paths and Path(default_paths[0]).is_file():
        return default_paths, []
    return [], []


def _removed_candidates(files, pre_state: dict, heads_before: dict) -> set:
    if files is not None:
        return {_norm(r) for r in _l(files)}
    return (_mm_file_rels(pre_state) | _target_diff_rels(pre_state)
            | {_norm(t) for t in _l(_d(heads_before).get("target_files"))})


def _removed_rels_for_cycle(root: str, files, pre_state: dict, heads_before: dict) -> list:
    cands = _removed_candidates(files, pre_state, heads_before)
    return sorted(r for r in cands if r.endswith((".gd", ".csv")) and _not_on_disk(root, r))


def _not_on_disk(root: str, rel: str) -> bool:
    return not (Path(root) / rel).is_file()


def _csv_changed_rels_for_cycle(files, pre_state: dict) -> list:
    if files is not None:
        cands = {_norm(r) for r in _l(files)}
    else:
        cands = _mm_file_rels(pre_state) | _target_diff_rels(pre_state)
    return sorted(r for r in cands if r.lower().endswith(".csv"))


# ───────────────── 5. outcome 组装与闭环主流程 ─────────────────


def _slots_pair() -> tuple:
    from godot_qa_toolkit.attrmap.map_contract import resolve_global_godot_slots

    sl, sl_s = resolve_global_godot_slots()
    return sl, sl_s


def _parallelism_out(shard_width, gherkin_shards, gut_eff=None, gh_eff=None) -> dict:
    """§SPEC-034：宽度解析与 ``map_contract`` 同源（参数 > env > 默认 6/4）；
    ``gut_parallelism``/``gherkin_parallelism`` 汇报执行适配器实收的生效值
    （RP-G4：真实消费而非只进展示）。"""
    from godot_qa_toolkit.attrmap.map_contract import (
        resolve_map_gherkin_shards, resolve_map_shard_width)

    sw, sw_s = resolve_map_shard_width(shard_width)
    gh, gh_s = resolve_map_gherkin_shards(gherkin_shards)
    sl, sl_s = _slots_pair()
    return {"shard_width": sw, "shard_width_source": sw_s,
            "gherkin_shards": gh, "gherkin_shards_source": gh_s,
            "gut_parallelism": int(gut_eff if gut_eff is not None else sw),
            "gherkin_parallelism": int(gh_eff if gh_eff is not None else gh),
            "global_godot_slots": sl, "global_godot_slots_source": sl_s}


def _executor_out(channel: str, full_flag: bool) -> dict:
    return {"channel": channel,
            "full_arms": ({"gut_full": "all_stale"} if full_flag else {}),
            "threshold": 30}


def _outcome(*, fresh: bool, already_fresh: bool, channel: str, full_flag: bool,
             parallelism: dict, selected_scripts=None, instrumented_files=None) -> dict:
    return {
        "fresh": bool(fresh), "already_fresh": bool(already_fresh),
        "parallelism": parallelism,
        "executor": _executor_out(channel, full_flag),
        "selected_scripts": sorted(_l(selected_scripts)),
        "instrumented_files": sorted(_l(instrumented_files)),
    }


class _CycleBudget:
    """§SPEC-034：``renew_budget_s`` 作为闭环总预算——各腿超时与截止按剩余
    预算钳制，耗尽具名退出且不写回（MapContractError 先于任何写回抛出）。"""

    def __init__(self, renew_budget_s):
        self._deadline = (time.monotonic() + int(renew_budget_s)
                          if renew_budget_s else None)

    def left(self, label: str):
        if self._deadline is None:
            return None
        left = int(self._deadline - time.monotonic())
        if left < 1:
            raise MapContractError(
                f"ledger renewal budget exhausted before {label} leg "
                f"(renew_budget_s) — aborting without writeback")
        return left


def _run_cycle(root: str, sel_full: dict, files, *, timeout_s, renew_budget_s,
               shard_width, gherkin_shards, runner, env_p, heads_before,
               records_before, pre_state: dict) -> dict:
    split = split_selection_for_renew(root, sel_full)
    full_flag = _full_renewal_required(pre_state, heads_before, records_before)
    inst_targets = _prod_universe(root) if full_flag else _live_instrument_targets(root, sel_full)
    gh_keys = _gherkin_keys_allowed(split["feature_keys"])
    runner_eff = runner if runner is not None else _default_runner()
    gut_dirs = _gut_dirs(root)
    recipe = _recipe_for(env_p, root)
    budget = _CycleBudget(renew_budget_s)
    sw_req = _parallelism_out(shard_width, gherkin_shards)
    tmp_dir = tempfile.mkdtemp(prefix="gqt-ledger-cycle-")
    try:
        fg, csv_log_path = _run_gut_parts(
            root, runner_eff, split, inst_targets, timeout_s, gut_dirs, recipe,
            tmp_dir, workers=sw_req["shard_width"], budget=budget)
        fgh = _run_gh_part(root, runner_eff, gh_keys, inst_targets, timeout_s,
                           recipe, shards=sw_req["gherkin_shards"], budget=budget)
        csv_plan = _write_and_commit(root, fg, fgh, inst_targets, files, pre_state,
                                     heads_before, split, csv_log_path, env_p)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    post = _records_state(root, env_p)
    if not post.get("fresh"):
        _raise_round_fail(post)
    channel = "full_measurement" if full_flag else "incremental"
    parallelism = _parallelism_out(shard_width, gherkin_shards,
                                   gut_eff=_facts_int(fg, "parallelism"),
                                   gh_eff=_facts_int(fgh, "parallelism"))
    return _outcome(
        fresh=True, already_fresh=False, channel=channel, full_flag=full_flag,
        parallelism=parallelism,
        selected_scripts=_executed_items_from_facts(fg, fgh, split),
        instrumented_files=inst_targets)


def _gherkin_keys_allowed(keys: list) -> list:
    return list(keys) if _gherkin_on() else []


def _write_and_commit(root: str, fg, fgh, inst_targets: list, files, pre_state: dict,
                      heads_before: dict, split: dict, csv_log_path, env_p) -> list:
    paths, replace = _csv_harvest_plan(fg, csv_log_path)
    lwb.ingest_probe_facts(
        root, {"gut": fg, "gherkin": fgh}, instrumented_rels=inst_targets,
        removed_rels=_removed_rels_for_cycle(root, files, pre_state, heads_before),
        dropped_scripts=split["removed_test_scripts"],
        csv_log_path=(paths or None),
        changed_csv_rels=_csv_changed_rels_for_cycle(files, pre_state),
        csv_replace_scripts=replace,
        env_subkey_provider=env_p)
    return paths


def _facts_int(facts, key: str):
    v = _d(facts).get(key) if isinstance(facts, dict) else None
    return int(v) if isinstance(v, (int, float)) else None


def refresh_cycle(project_root, files=None, timeout_s=600, renew_budget_s=None, *,
                  shard_width=None, gherkin_shards=None, selection=None,
                  runner=None, env_subkey_provider=None) -> dict:
    """账本原生续新闭环（`ledger_entry.refresh_ledger` 薄委托目标）。

    - 无变更/账本已全 fresh（`files is None` 且无显式 `selection`）→ 不跑腿直接返回
      `already_fresh=True`（不伪造写回）；
    - 无 heads 首次建账自动按生产宇宙全集选测与插桩建齐记录/表项；
    - 写回后用同一 env 快照 `records_state` 复检，非全 fresh 抛 `MapContractError`（附
      `.mismatches`/`.stale_records`），不救场、不产 `view`、不碰旧图文件。
    """
    root = _s(Path(project_root).resolve())
    env_p = _shared_env(env_subkey_provider)
    heads_before, records_before, pre_state = _load_state(root, env_p)
    parallelism = _parallelism_out(shard_width, gherkin_shards)
    if heads_before is not None and pre_state.get("fresh") and selection is None and files is None:
        return _outcome(fresh=True, already_fresh=True, channel="noop", full_flag=False,
                        parallelism=parallelism)
    raw_sel = selection if selection is not None else _compute_selection(
        root, files, heads_before, pre_state, env_p)
    sel_full = _ensure_inst_targets(raw_sel, root, files)
    return _run_cycle(root, sel_full, files, timeout_s=timeout_s,
                      renew_budget_s=renew_budget_s, shard_width=shard_width,
                      gherkin_shards=gherkin_shards, runner=runner, env_p=env_p,
                      heads_before=heads_before, records_before=records_before,
                      pre_state=pre_state)


def select_and_renew_cycle(project_root, changed_files, *, timeout_s=600,
                           renew_budget_s=None, runner=None,
                           env_subkey_provider=None) -> dict:
    """一次选测驱动的续新闭环（`ledger_entry.select_and_renew` 薄委托目标）。

    `selection`（公开三键）与实际执行选测来自同一次 `ledger_select` 结果，不二次独立选测。
    """
    root = _s(Path(project_root).resolve())
    env_p = _shared_env(env_subkey_provider)
    heads_before, records_before, pre_state = _load_state(root, env_p)
    raw_sel = _compute_selection(root, changed_files, heads_before, pre_state, env_p)
    sel_full = _ensure_inst_targets(raw_sel, root, changed_files)
    outcome = _run_cycle(root, sel_full, changed_files, timeout_s=timeout_s,
                         renew_budget_s=renew_budget_s, shard_width=None,
                         gherkin_shards=None, runner=runner, env_p=env_p,
                         heads_before=heads_before, records_before=records_before,
                         pre_state=pre_state)
    return {"selection": _public_three(sel_full), "refresh": outcome}
