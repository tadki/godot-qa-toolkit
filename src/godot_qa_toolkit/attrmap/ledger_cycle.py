"""SEE-1807 B05a：账本原生续新闭环单源（统一选测 → 分流 → 纯执行 → facts 写回 → 全 fresh 复检）。

`ledger_entry.refresh_ledger` 与 `ledger_entry.select_and_renew` 薄委托到本模块。
不读写 `attribution-map.json`、不调用 `export_legacy_map`/`project_legacy_doc`/`load_map` 等
旧图函数、不依赖旧 `MapView`（outcome 不产 `view`；`view` 与 `map_contract.refresh` 的
对接在 B08 统一薄委托时按账本支撑 `MapView` 定稿，见 `docs/contracts/ledger-interface.md`）。
旧 `ledger_renew.refresh_ledger_round` 与 `ledger_gate.rerun_plan` 保留给尚未迁移的
`map_contract.refresh`/`map_status` 至 B08，本模块不改写它们的外部契约。
"""

from __future__ import annotations

import inspect
import json
import os
import resource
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


def _accepted_kwargs(fn, extra: dict) -> dict:
    """只向接受对应参数（或 **kw）的 runner 方法传新增可选参数——既有
    窄签名假 runner 不受新可选参数影响。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(extra)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(extra)
    return {k: v for k, v in extra.items() if k in params}


def _run_gut_parts(root: str, runner, split: dict, inst_targets: list, timeout_s,
                   gut_dirs: list, recipe: dict, tmp_dir: str, *,
                   workers=None, budget=None, no_timeout=False, stall_s=60.0,
                   templates=None, num_batches=None, leg_checkpoint=None,
                   run_uuid=None) -> tuple:
    gut_scripts = split["gut_scripts"]
    names = [Path(s).name for s in gut_scripts]
    csv_log_path = str(Path(tmp_dir) / "csv_reads.jsonl")
    uuid = run_uuid or f"lc{time.time_ns():x}"
    common_extra = _accepted_kwargs(
        runner.measure_gut_instrumented if names and inst_targets else runner.measure_gut_uninstrumented,
        {"no_timeout": no_timeout, "stall_s": stall_s, "templates": templates,
         "num_batches": num_batches, "leg_checkpoint": leg_checkpoint})
    if names and inst_targets:
        fg = runner.measure_gut_instrumented(
            root, inst_targets, gut_scripts, timeout_s, gut_dirs=gut_dirs,
            run_uuid=uuid, recipe=recipe,
            env_extra={"GQT_CSV_READ_LOG": csv_log_path},
            workers=workers,
            renew_budget_s=(budget.left("gut_instrumented") if budget else None),
            **common_extra)
        _assert_leg_not_run(fg, "gut_instrumented")
        return fg, _csv_log_paths_of(fg, csv_log_path)
    if names:
        fg = runner.measure_gut_uninstrumented(
            root, gut_scripts, timeout_s, csv_log_path=csv_log_path,
            gut_dirs=gut_dirs, mark_current_test=True, workers=workers,
            renew_budget_s=(budget.left("gut_uninstrumented") if budget else None),
            **common_extra)
        _assert_leg_not_run(fg, "gut_uninstrumented")
        return fg, _csv_log_paths_of(fg, csv_log_path)
    return None, []


def _run_gh_part(root: str, runner, feature_keys: list, inst_targets: list,
                 timeout_s, recipe: dict, *, shards=None, budget=None,
                 no_timeout=False, stall_s=60.0, templates=None,
                 num_batches=None, leg_checkpoint=None, run_uuid=None) -> dict:
    if not feature_keys:
        return None
    gh = runner.measure_gherkin(
        root, feature_keys, inst_targets, timeout_s,
        run_uuid=(run_uuid or f"lgh{time.time_ns():x}"), recipe=recipe,
        shards=shards,
        renew_budget_s=(budget.left("gherkin") if budget else None),
        **_accepted_kwargs(runner.measure_gherkin, {
            "no_timeout": no_timeout, "stall_s": stall_s, "templates": templates,
            "num_batches": num_batches, "leg_checkpoint": leg_checkpoint}))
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
    """CSV 收割计划（R-6/G-22 口径）：路径表取执行 facts 已报告收割的计划路径，
    这类文件收割前消失才具名报错；某腿跑完但没生成日志（零读表）不中止——
    该腿脚本不进 ``replace_scripts``（旧读表边保留），缺失路径由 facts
    ``csv_missing_paths`` 如实披露。返回 ``(paths, replace_rels)``。"""
    if not isinstance(fg, dict):
        return [], []
    paths = _csv_fact_paths(fg)
    if paths is None:
        return _csv_default_plan(default_path)
    return paths, _csv_replace_scripts_from_facts(fg)


def _csv_fact_paths(fg: dict):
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
             parallelism: dict, selected_scripts=None, instrumented_files=None,
             extra_executor: dict | None = None) -> dict:
    executor = _executor_out(channel, full_flag)
    if extra_executor:
        executor.update(extra_executor)
    return {
        "fresh": bool(fresh), "already_fresh": bool(already_fresh),
        "parallelism": parallelism,
        "executor": executor,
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


def _has_explicit_width(shard_width, gherkin_shards) -> bool:
    if shard_width is not None or gherkin_shards is not None:
        return True
    return bool(os.environ.get("GQT_MAP_SHARD_WIDTH")) or bool(
        os.environ.get("GQT_MAP_GHERKIN_SHARDS"))


def _measured_machine_for_plan(root: str, prior_costs: dict) -> dict:
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.measurement.renew_runtime import measure_machine_snapshot

    machine = measure_machine_snapshot(
        godot_bin=engine.godot_command(), project_root=root)
    prior_rss = prior_costs.get("peak_child_rss_mib")
    if prior_rss:
        bare_rss = machine.get("engine_rss_mib")
        machine["engine_rss_mib"] = prior_rss
        machine["sources"]["engine_rss_mib"] = (
            f"prior-run child peak RSS via RUSAGE_CHILDREN.ru_maxrss "
            f"(real runs; bare-boot VmHWM was {bare_rss} MiB)")
    return machine


def _map_contract_concurrency(shard_width, gherkin_shards) -> tuple:
    from godot_qa_toolkit.attrmap.map_contract import (
        resolve_map_gherkin_shards, resolve_map_shard_width)

    sw, sw_s = resolve_map_shard_width(shard_width)
    gh, gh_s = resolve_map_gherkin_shards(gherkin_shards)
    info = {"mode": "map_contract/explicit", "shard_width": sw,
            "gherkin_shards": gh, "gut_batches": None, "gherkin_batches": None,
            "sources": {"shard_width": sw_s, "gherkin_shards": gh_s}}
    return sw, gh, info


def _measured_concurrency(root: str, shard_width, gherkin_shards, runner,
                          n_gut: int, n_gh: int) -> tuple:
    """实测预算规划（§SPEC-044）：显式参数/env 或注入 runner 时保留既有解析；
    默认真实执行路径由实测机器容量与实测单位成本算出两臂并发与批数。"""
    from godot_qa_toolkit.runplan.budget import optimal_renew_plan

    prior_costs = _prior_unit_costs(root)
    has_explicit = _has_explicit_width(shard_width, gherkin_shards)
    auto_path = (not has_explicit) and (runner is None)
    machine = _measured_machine_for_plan(root, prior_costs) if auto_path else {}
    plan = optimal_renew_plan(
        machine=machine, unit_costs=prior_costs, n_gut=n_gut, n_gh=n_gh)
    if not auto_path:
        return _map_contract_concurrency(shard_width, gherkin_shards)
    rss_wall = plan_info_num(machine, "rss_measure_wall_s")
    plan["mode"] = "measured_budget"
    plan["stall_s"] = round(max(15.0, 20.0 * rss_wall), 1)
    plan["stall_s_source"] = "max(15s, 20x measured godot boot wall)"
    plan["machine"] = machine
    plan["prior_unit_costs"] = prior_costs
    return plan["gut_parallelism"], plan["gherkin_parallelism"], plan


def plan_info_num(d: dict, key: str) -> float:
    v = d.get(key)
    return float(v) if v is not None else 0.5


def _prior_unit_costs(root: str) -> dict:
    p = Path(root) / ls.LEDGER_DIR_REL / "renew-unit-costs.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_unit_costs(root: str, gut_s: float, gh_s: float, n_gut: int,
                     n_gh: int) -> None:
    if n_gut <= 0 and n_gh <= 0:
        return
    doc = {"source": "measured arm exec wall (minus prep) / units this run",
           "gut_unit_s": round(gut_s / max(1, n_gut), 4) if n_gut else None,
           "gh_unit_s": round(gh_s / max(1, n_gh), 4) if n_gh else None,
           "peak_child_rss_mib": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 1)}
    p = Path(root) / ls.LEDGER_DIR_REL / "renew-unit-costs.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _shared_templates_once(root: str, inst_targets: list, recipe: dict) -> dict:
    """一次建账/续新内两臂共用同一份插桩模板（插桩模板准备不逐腿/逐臂重做）。"""
    if not inst_targets:
        return {}
    from godot_qa_toolkit.measurement import increment_runner as ir

    abs_targets = [str(Path(root) / r.removeprefix("res://")) for r in inst_targets]
    return ir.prepare_attr_templates(root, abs_targets, recipe, False)


def _run_arms_parallel(gut_call, gh_call, run_gh: bool) -> tuple:
    """两臂按预算并行（都有活时并发两路执行；单臂有活直接跑）。"""
    if not run_gh:
        return gut_call(), None
    import concurrent.futures as cf

    with cf.ThreadPoolExecutor(max_workers=2) as pool:
        f_gut = pool.submit(gut_call)
        f_gh = pool.submit(gh_call)
        fg, csv_paths = f_gut.result()
        fgh = f_gh.result()
        return (fg, csv_paths), fgh


def _source_digest_for_ckpt(root: str, inst_targets: list) -> str:
    import hashlib

    h = hashlib.sha256()
    for rel in sorted(inst_targets):
        p = Path(root) / rel.removeprefix("res://")
        h.update(rel.encode("utf-8"))
        try:
            h.update(hashlib.sha256(p.read_bytes()).hexdigest().encode("ascii"))
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


def _make_checkpoint(root: str, *, env_p, sel_full, split, inst_targets,
                     files, plan_info):
    """建续跑断点：指纹含环境快照摘要、选测集、插桩目标与其源内容摘要、并发批计划。"""
    from godot_qa_toolkit.measurement.renew_runtime import RenewCheckpoint

    env_snap = {}
    if _l(split.get("gut_scripts")):
        env_snap["gut_full/test"] = env_p(root, "gut_full", "test")
    if _l(split.get("feature_keys")) and _gherkin_on():
        env_snap["gherkin/test"] = env_p(root, "gherkin", "test")
    payload = {"env": env_snap, "scripts": sorted(_l(sel_full.get("scripts"))),
               "features": sorted(_l(split.get("feature_keys"))),
               "inst": sorted(inst_targets),
               "files": (sorted(_l(files)) if files is not None else None),
               "source_digest": _source_digest_for_ckpt(root, inst_targets)}
    path = Path(root) / ls.LEDGER_DIR_REL / "renew-progress.json"
    run_seed = f"ck{time.time_ns():x}"
    return RenewCheckpoint(path, fingerprint=canonical_sha256(payload),
                           run_uuid=run_seed, enabled=True)


def _exec_cycle_legs(root, split, inst_targets, timeout_s, gut_dirs, recipe,
                     runner_eff, gh_keys, budget, gut_workers, gh_shards,
                     plan_info, no_to, stall_s, templates, ckpt, run_uuid,
                     gut_tmp: str) -> tuple:
    """GUT 臂与 feature 臂并发执行并计时。返回 (fg, csv_paths, fgh, arm_times)。"""
    common = {"no_timeout": no_to, "stall_s": stall_s, "templates": templates}
    ckpt_gut = ckpt.namespaced("gut")
    ckpt_gh = ckpt.namespaced("gh")
    is_plan = plan_info["mode"] == "measured_budget"
    g_num = plan_info.get("gut_batches") if is_plan else None
    h_num = plan_info.get("gherkin_batches") if is_plan else None
    arm_times: dict = {}

    def _gut_call():
        t = time.monotonic()
        try:
            return _run_gut_parts(
                root, runner_eff, split, inst_targets, timeout_s, gut_dirs,
                recipe, gut_tmp, workers=gut_workers, budget=budget,
                num_batches=g_num,
                **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gut))
        finally:
            arm_times["gut_arm_s"] = round(time.monotonic() - t, 3)

    def _gh_call():
        t = time.monotonic()
        try:
            return _run_gh_part(
                root, runner_eff, gh_keys, inst_targets, timeout_s, recipe,
                shards=gh_shards, budget=budget, num_batches=h_num,
                **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gh))
        finally:
            arm_times["gh_arm_s"] = round(time.monotonic() - t, 3)

    (fg, csv_paths), fgh = _run_arms_parallel(_gut_call, _gh_call, bool(gh_keys))
    arm_times["gut_prep_s"] = float(_d(fg).get("prep_s") or 0.0) if isinstance(fg, dict) else 0.0
    arm_times["gh_prep_s"] = float(_d(fgh).get("prep_s") or 0.0) if isinstance(fgh, dict) else 0.0
    return fg, csv_paths, fgh, arm_times


def _parallelism_block(shard_width, gherkin_shards, fg, fgh, plan_info, gut_workers, gh_shards) -> dict:
    par = _parallelism_out(shard_width, gherkin_shards,
                           gut_eff=_facts_int(fg, "parallelism"),
                           gh_eff=_facts_int(fgh, "parallelism"))
    par["gut_requested_workers"] = gut_workers
    par["gherkin_requested_shards"] = gh_shards
    par["budget_plan"] = plan_info
    if plan_info.get("mode") == "measured_budget":
        par["shard_width"] = gut_workers
        par["shard_width_source"] = "measured_budget(optimal_renew_plan)"
        par["gherkin_shards"] = gh_shards
        par["gherkin_shards_source"] = "measured_budget(optimal_renew_plan)"
    return par


def _limits_block(timeout_s, renew_budget_s, budget, no_to: bool, stall_s: float) -> dict:
    has_b = budget._deadline is not None
    if has_b:
        bsrc = "explicit renew_budget_s"
    elif not no_to:
        bsrc = "runplan derived max(60, 4*timeout_s)"
    else:
        bsrc = "none (explicit only)"
    return {"timeout_enabled": not no_to,
            "timeout_s": (None if no_to else timeout_s),
            "budget_enabled": (has_b or not no_to),
            "renew_budget_s": (int(renew_budget_s) if has_b else None),
            "budget_source": bsrc,
            "hang_stall_guard_s": (stall_s if no_to else None),
            "source": ("explicit_only" if no_to else "explicit timeout_s passed")}


def _cycle_run_and_commit(root, sel_full, files, *, timeout_s, renew_budget_s,
                          shard_width, gherkin_shards, runner, env_p,
                          heads_before, records_before, pre_state: dict) -> dict:
    split = split_selection_for_renew(root, sel_full)
    full_flag = _full_renewal_required(pre_state, heads_before, records_before)
    inst_targets = (_prod_universe(root) if full_flag
                    else _live_instrument_targets(root, sel_full))
    gh_keys = _gherkin_keys_allowed(split["feature_keys"])
    runner_eff = runner if runner is not None else _default_runner()
    recipe = _recipe_for(env_p, root)
    gut_workers, gh_shards, plan_info = _measured_concurrency(
        root, shard_width, gherkin_shards, runner, len(split["gut_scripts"]), len(gh_keys))
    no_to = timeout_s is None
    stall_s = plan_info_num(plan_info, "stall_s") if plan_info.get("stall_s") else 60.0
    ckpt = _make_checkpoint(root, env_p=env_p, sel_full=sel_full, split=split,
                            inst_targets=inst_targets, files=files, plan_info=plan_info)
    t_tpl = time.monotonic()
    templates = _shared_templates_once(root, inst_targets, recipe) if runner is None else None
    tpl_s = round(time.monotonic() - t_tpl, 3) if runner is None else 0.0
    budget = _CycleBudget(renew_budget_s)
    gut_tmp = tempfile.mkdtemp(prefix="gqt-ledger-cycle-")
    try:
        fg, csv_paths, fgh, arm_times = _exec_cycle_legs(
            root, split, inst_targets, timeout_s, gut_dirs=_gut_dirs(root),
            recipe=recipe, runner_eff=runner_eff, gh_keys=gh_keys, budget=budget,
            gut_workers=gut_workers, gh_shards=gh_shards, plan_info=plan_info,
            no_to=no_to, stall_s=stall_s, templates=templates, ckpt=ckpt,
            run_uuid=ckpt.run_uuid, gut_tmp=gut_tmp)
        t_wb = time.monotonic()
        _write_and_commit(root, fg, fgh, inst_targets, files, pre_state,
                          heads_before, split, csv_paths, env_p)
        writeback_s = round(time.monotonic() - t_wb, 3)
        t_re = time.monotonic()
        post = _records_state(root, env_p)
        recheck_s = round(time.monotonic() - t_re, 3)
        if not post.get("fresh"):
            _raise_round_fail(post)
    finally:
        shutil.rmtree(gut_tmp, ignore_errors=True)
    ckpt.clear()
    _save_unit_costs(root, arm_times.get("gut_arm_s", 0.0) - arm_times.get("gut_prep_s", 0.0),
                     arm_times.get("gh_arm_s", 0.0) - arm_times.get("gh_prep_s", 0.0),
                     len(split["gut_scripts"]), len(gh_keys))
    return {"split": split, "full_flag": full_flag, "inst_targets": inst_targets,
            "fg": fg, "fgh": fgh, "arm_times": arm_times, "writeback_s": writeback_s,
            "recheck_s": recheck_s, "tpl_s": tpl_s, "plan_info": plan_info,
            "gut_workers": gut_workers, "gh_shards": gh_shards, "ckpt": ckpt,
            "no_to": no_to, "timeout_s": timeout_s, "renew_budget_s": renew_budget_s,
            "budget": budget, "stall_s": stall_s, "shard_width": shard_width,
            "gherkin_shards": gherkin_shards}


def _run_cycle(root: str, sel_full: dict, files, *, timeout_s, renew_budget_s,
               shard_width, gherkin_shards, runner, env_p, heads_before,
               records_before, pre_state: dict, selection_s: float = 0.0) -> dict:
    t_start = time.monotonic()
    c = _cycle_run_and_commit(
        root, sel_full, files, timeout_s=timeout_s, renew_budget_s=renew_budget_s,
        shard_width=shard_width, gherkin_shards=gherkin_shards, runner=runner,
        env_p=env_p, heads_before=heads_before, records_before=records_before,
        pre_state=pre_state)
    total_wall = round(time.monotonic() - t_start, 3)
    at = c["arm_times"]
    stages_s = {"selection": round(selection_s, 3), "templates": c["tpl_s"],
                "instrument_and_slot_prep": round(at.get("gut_prep_s", 0.0) + at.get("gh_prep_s", 0.0), 3),
                "gut_arm": at.get("gut_arm_s", 0.0), "gherkin_arm": at.get("gh_arm_s", 0.0),
                "harvest_writeback": c["writeback_s"], "freshness_recheck": c["recheck_s"]}
    ckpt = c["ckpt"]
    extra_ex = {
        "stages_s": stages_s, "total_wall_s": total_wall,
        "limits": _limits_block(c["timeout_s"], c["renew_budget_s"], c["budget"],
                               c["no_to"], c["stall_s"]),
        "resume": {"checkpoint_path": str(ckpt.path),
                   "resumed_prior_progress": bool(ckpt.reused and ckpt.prior_done),
                   "completed_legs_restored": len(ckpt.prior_done)},
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 1),
    }
    parallelism = _parallelism_block(c["shard_width"], c["gherkin_shards"],
                                     c["fg"], c["fgh"], c["plan_info"],
                                     c["gut_workers"], c["gh_shards"])
    return _outcome(
        fresh=True, already_fresh=False,
        channel=("full_measurement" if c["full_flag"] else "incremental"),
        full_flag=c["full_flag"], parallelism=parallelism,
        selected_scripts=_executed_items_from_facts(c["fg"], c["fgh"], c["split"]),
        instrumented_files=c["inst_targets"], extra_executor=extra_ex)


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


def refresh_cycle(project_root, files=None, timeout_s=None, renew_budget_s=None, *,
                  shard_width=None, gherkin_shards=None, selection=None,
                  runner=None, env_subkey_provider=None) -> dict:
    """账本原生续新闭环入口（薄委托实现）。

    ``timeout_s=None``（默认）时不施加默认腿墙钟超时与总预算上限（显式传入
    ``timeout_s`` 或 ``renew_budget_s`` 才生效；挂死防护按有无进展判定并具名
    退出）。被中断后重新启动：环境快照与选测未变则已完成批次不重跑。
    其余契约不变（无变更全 fresh 时不跑腿直接返回 `already_fresh=True`；无 heads
    首建按生产宇宙全集建齐；写回后复检非全 fresh 抛 `MapContractError`）。
    """
    root = _s(Path(project_root).resolve())
    env_p = _shared_env(env_subkey_provider)
    heads_before, records_before, pre_state = _load_state(root, env_p)
    parallelism = _parallelism_out(shard_width, gherkin_shards)
    if heads_before is not None and pre_state.get("fresh") and selection is None and files is None:
        return _outcome(fresh=True, already_fresh=True, channel="noop", full_flag=False,
                        parallelism=parallelism,
                        extra_executor={"limits": _limits_block(
                            timeout_s, renew_budget_s, _CycleBudget(renew_budget_s),
                            timeout_s is None, 0.0)})
    t_sel = time.monotonic()
    raw_sel = selection if selection is not None else _compute_selection(
        root, files, heads_before, pre_state, env_p)
    sel_full = _ensure_inst_targets(raw_sel, root, files)
    selection_s = round(time.monotonic() - t_sel, 3)
    return _run_cycle(root, sel_full, files, timeout_s=timeout_s,
                      renew_budget_s=renew_budget_s, shard_width=shard_width,
                      gherkin_shards=gherkin_shards, runner=runner, env_p=env_p,
                      heads_before=heads_before, records_before=records_before,
                      pre_state=pre_state, selection_s=selection_s)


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
