"""runplan 执行调度器：按 ExecutionPlan 执行冷批/常驻/领域适配器腿并做超时精准补跑。

只依赖 ``gutexec`` 与标准库；所有引擎/会话/预算/时钟/适配器均可经 ``RunAdapters`` 注入。
腿超时与并发宽度只取 ``plan.effective`` / ``plan.legs``，不二次读参重算（报的就是跑的）。
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from functools import partial
import json
import os
import shutil
import tempfile
import threading
import time

from godot_qa_toolkit.gutexec import Workspace, open_session
from godot_qa_toolkit.gutexec import cold as _gut_cold
from godot_qa_toolkit.gutexec.types import RunRequest, RunResult, Selection
from godot_qa_toolkit.runplan import budget as _budget
from godot_qa_toolkit.runplan import observe as _observe
from godot_qa_toolkit.runplan import policy as _policy
from godot_qa_toolkit.runplan.model import (
    GHERKIN_KINDS, RunKind, RunObservation, RunOptions, RunPlanError,
)

_SOFT_RETRY_STATUSES = frozenset({"gate_wait_timeout", "engine_slot_denied"})
_REPAIRABLE = _SOFT_RETRY_STATUSES | {"timeout"}
_DONE_STATUSES = frozenset({"passed", "failed"})
_KIND_ADAPTER_ATTR = {
    RunKind.GHERKIN_ASSERT: "gherkin_suite",
    RunKind.GHERKIN_DIAG_TIMING: "gherkin_suite",
    RunKind.GHERKIN_IR_MUTATION: "gherkin_suite",
    RunKind.GHERKIN_PROBE: "gherkin_suite",
    RunKind.CODE_MUTATION: "mutation_protocol",
    RunKind.ENGINE_PREFLIGHT: "preflight",
    RunKind.GUT_PROBE: "probe_sink",
    RunKind.GUT_FLAGS_PROBE: "probe_sink",
}


def _as_dict(v) -> dict:
    return dict(v) if isinstance(v, dict) else {}


def _filter_in(items, keep_set) -> list:
    return [x for x in items if x in keep_set]


def coerce_result(res) -> RunResult:
    if isinstance(res, RunResult):
        return res
    if isinstance(res, dict):
        return _result_from_dict(res)
    raise RunPlanError("adapter_bad_result", f"expected RunResult or dict, got {type(res).__name__}")


def _result_from_dict(d: dict) -> RunResult:
    fields = RunResult.__dataclass_fields__
    known = {k: d[k] for k in d if k in fields}
    known.setdefault("status", "run_error")
    known.setdefault("rc", None)
    known.setdefault("tail", "")
    return RunResult(**known)


def _default_cold_runner(req: RunRequest, scripts, pre_run_hook_res=None) -> RunResult:
    return _gut_cold.run_script_batch(req, scripts, pre_run_hook_res=pre_run_hook_res)


def _domain_adapter_for(request, adapters):
    if adapters is None:
        return None
    pm = request.data_needs.probe_mode
    if request.kind == RunKind.GUT_ASSERT and pm == "none":
        return None
    if pm != "none" and request.kind not in GHERKIN_KINDS:
        return adapters.probe_sink
    attr = _KIND_ADAPTER_ATTR.get(request.kind)
    return getattr(adapters, attr, None) if attr else None


def _budget_probe_req(request, options, timeout_s):
    opts = options if options is not None else RunOptions()
    entry, unit = _budget.profile_and_unit(request.kind, opts)
    units_n = max(1, len(request.units))
    req_p = opts.parallelism if opts.parallelism is not None else min(units_n, 32)
    t_req = opts.timeout_s if opts.timeout_s is not None else int(timeout_s)
    hint = min(units_n, max(1, int(req_p)))
    est_bs = max(1, (units_n + hint - 1) // hint)
    ch = opts.channel if opts.channel not in (None, "auto") else "cold"
    return entry, _budget.make_perf_request(
        entry, unit, hint, t_req, request.project_root, ch, est_bs, bool(opts.arms_parallel))


def _remaining_s(deadline: float, clock) -> int:
    return int(deadline - float(clock()))


def _partial_done_units(sub_units: list[str], stdout: str) -> list[str]:
    """超时部分 stdout 中「后面已出现下一个目标脚本头」的脚本才确认完整跑完（末位头可能仍在跑）。"""
    targets = set(sub_units)
    ordered: list[str] = []
    for line in (stdout or "").splitlines():
        s = line.strip()
        if s in targets and (not ordered or ordered[-1] != s):
            ordered.append(s)
    return ordered[:-1]


def _not_run_unit_set(state: dict) -> set:
    return {str(n["unit"]) for n in state["not_run"]}


def _mark_not_run(units_list, reason: str, state: dict) -> None:
    seen = _not_run_unit_set(state)
    fresh = _filter_in(list(units_list), set(units_list) - seen)
    for u in fresh:
        state["not_run"].append({"unit": u, "reason": reason})


def _missing_from_result(res: RunResult, units_list: list[str]) -> list[str]:
    if res.status in _DONE_STATUSES:
        return []
    exec_set = set(res.executed_scripts or ())
    ev = _as_dict(res.evidence)
    dropped = set(ev.get("scripts_dropped") or ())
    excluded = (set(units_list) - exec_set) - dropped
    return _filter_in(units_list, excluded)


def _notify_completed(units_list: list[str], res: RunResult, state: dict) -> None:
    cb = state.get("on_unit_complete")
    if cb is None or res.status not in _DONE_STATUSES:
        return
    exec_set = set(res.executed_scripts or ())
    keep = exec_set if state["is_script_face"] else set(units_list)
    done_u = _filter_in(units_list, keep - set(state["notified"]))
    for u in done_u:
        state["notified"].add(u)
        cb(u, {"leg_id": state["leg_id"], "channel": state["channel"],
               "elapsed_s": float(getattr(res, "elapsed_s", 0.0) or 0.0),
               "parallelism": int(state["parallelism"])})


def _record_completed(res: RunResult, units_list: list[str], state: dict) -> None:
    state["results"].append(res)
    _mark_not_run(_missing_from_result(res, units_list), res.status, state)
    _notify_completed(units_list, res, state)


def _handle_soft_retry(todo: list[str], res: RunResult, timeout_s: int, state: dict) -> None:
    if state["soft_left"] <= 0:
        _mark_not_run(todo, res.status, state)
        return
    state["soft_left"] -= 1
    _repair_step(todo, timeout_s, state)


def _halves_minus_done(sub_units: list[str], todo: list[str]) -> list[list[str]]:
    todo_set = set(todo)
    return [_filter_in(half, todo_set) for half in _policy.split_balanced(sub_units, 2)]


def _todo_remaining(sub_units: list[str], done: list[str], state: dict) -> list[str]:
    keep = set(sub_units) - set(done) - _not_run_unit_set(state)
    return _filter_in(sub_units, keep)


def _recurse_pieces(pieces: list[list[str]], timeout_s: int, state: dict) -> None:
    for piece in filter(None, pieces):
        _repair_step(piece, timeout_s, state)


def _is_terminal_single_timeout(res: RunResult, sub_units: list[str]) -> bool:
    return res.status == "timeout" and len(sub_units) == 1


def _split_after_repair(res: RunResult, sub_units: list[str], timeout_s: int, state: dict) -> None:
    state["partial"].append(res)
    done = _partial_done_units(sub_units, getattr(res, "stdout", "") or "") if res.status == "timeout" else []
    state["confirmed_partial"].update(done)
    todo = _todo_remaining(sub_units, done, state)
    if not todo:
        return
    if _is_terminal_single_timeout(res, sub_units):
        _mark_not_run(sub_units, "timeout", state)
        return
    if res.status in _SOFT_RETRY_STATUSES:
        _handle_soft_retry(todo, res, timeout_s, state)
        return
    _recurse_pieces(_halves_minus_done(sub_units, todo), timeout_s, state)


def _repair_step(sub_units: list[str], timeout_s: int, state: dict) -> None:
    if not sub_units:
        return
    left = _remaining_s(state["deadline"], state["clock"])
    if left < 1:
        _mark_not_run(sub_units, "renew_budget_exhausted", state)
        return
    if state["attempts"] >= state["max_attempts"]:
        _mark_not_run(sub_units, "repair_attempt_cap", state)
        return
    state["attempts"] += 1
    t_eff = max(1, min(int(timeout_s), left))
    res = coerce_result(state["runner"](list(sub_units), t_eff))
    if res.status in _REPAIRABLE:
        _split_after_repair(res, list(sub_units), timeout_s, state)
        return
    _record_completed(res, list(sub_units), state)


def run_with_repair(units: list[str], timeout_s: int, runner, deadline: float,
                    clock, *, leg_id: str = "", channel: str = "cold",
                    parallelism: int = 1, is_script_face: bool = True,
                    on_unit_complete=None) -> dict:
    """对单腿执行并按未确认子集分半补跑；返回 completed/partial 结果与 not_run 账。"""
    state = {
        "runner": runner, "deadline": deadline, "clock": clock,
        "results": [], "partial": [], "not_run": [], "confirmed_partial": set(),
        "attempts": 0, "max_attempts": max(6, 4 * len(units)), "soft_left": 1,
        "notified": set(), "on_unit_complete": on_unit_complete,
        "leg_id": leg_id, "channel": channel, "parallelism": int(parallelism),
        "is_script_face": is_script_face,
    }
    _repair_step(list(units), int(timeout_s), state)
    return {"results": state["results"], "partial": state["partial"],
            "not_run": state["not_run"], "confirmed_partial": sorted(state["confirmed_partial"])}


def _parse_csv_line(text: str, csv_path: str, line_no: int):
    try:
        return json.loads(text)
    except ValueError as exc:
        raise RunPlanError("csv_log_corrupt", f"{csv_path}:{line_no} invalid JSON") from exc


def harvest_csv_log(csv_path: str, enabled: bool) -> tuple[list[str], list, bool]:
    if not enabled:
        return [], [], True
    rows: list = []
    if os.path.isfile(csv_path):
        with open(csv_path, "r", encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if ln.strip()]
        rows = [_parse_csv_line(ln, csv_path, i + 1) for i, ln in enumerate(lines)]
    return [csv_path], rows, True


def _leg_env_and_dir(leg, request, scratch: str) -> dict:
    leg_dir = os.path.join(scratch, leg.leg_id)
    leg_env = {
        "HOME": os.path.join(leg_dir, "home"),
        "XDG_DATA_HOME": os.path.join(leg_dir, "xdg_data"),
        "XDG_CONFIG_HOME": os.path.join(leg_dir, "xdg_config"),
        "XDG_CACHE_HOME": os.path.join(leg_dir, "xdg_cache"),
        "TMPDIR": os.path.join(leg_dir, "tmp"),
    }
    for path in leg_env.values():
        os.makedirs(path, exist_ok=True)
    if request.data_needs.need_csv_reads:
        leg_env["GQT_CSV_READ_LOG"] = os.path.join(leg_dir, "csv_reads.jsonl")
    for k, v in leg.env_spec.items():
        if not str(v).startswith("planned://"):
            leg_env[k] = str(v)
    return leg_env


def _pre_hook_for(leg, wave: dict):
    if leg.hooks not in ("attr", "flags_flusher"):
        return None
    per_leg = _as_dict(wave.get("leg_hooks"))
    return per_leg.get(leg.leg_id) or wave.get("pre_run_hook_res")


def _const_value(v):
    return v


def _command_fn_for(ad, godot_bin):
    if ad is not None and ad.command is not None:
        return ad.command
    if godot_bin:
        return partial(_const_value, godot_bin)
    return None


def _cold_attempt(ctx: dict, units: list[str], t_eff: int) -> RunResult:
    leg = ctx["leg"]
    ad = ctx["adapters"]
    hook_res = _pre_hook_for(leg, ctx["wave"])
    req = RunRequest(
        project_root=ctx["root"], timeout_s=int(t_eff),
        env_extra=dict(ctx["leg_env"]), pre_run_hook_res=hook_res,
        mark_current_test=(leg.hooks == "test_mark"), label=leg.leg_id,
        spawn=(ad.spawn if ad else None), command=_command_fn_for(ad, ctx["godot_bin"]),
        project_path=(ad.project_path if ad else None), gate=(ad.gate if ad else None))
    runner = (ad.cold_batch_runner if ad and ad.cold_batch_runner else _default_cold_runner)
    return coerce_result(runner(req, list(units), pre_run_hook_res=hook_res))


def _open_resident(ctx: dict, t_eff: int, leg_env: dict):
    ad = ctx["adapters"]
    leg = ctx["leg"]
    is_mut = ctx["request"].kind == RunKind.CODE_MUTATION
    allow_bail = bool(leg.bail) if is_mut else False
    if ad is not None and ad.session_factory is not None:
        return ad.session_factory(
            project_root=ctx["root"], slot_root=ctx["root"], leg_timeout_s=int(t_eff),
            env_extra=dict(leg_env), allow_bail=allow_bail, godot_bin=ctx["godot_bin"])
    ws = Workspace.slot(ctx["root"], ctx["root"])
    return open_session(ws, leg_timeout_s=int(t_eff), env_extra=dict(leg_env) or None,
                        godot_bin=ctx["godot_bin"], allow_bail=allow_bail)


def _resident_attempt(ctx: dict, units: list[str], t_eff: int) -> RunResult:
    leg = ctx["leg"]
    with closing(_open_resident(ctx, t_eff, dict(ctx["leg_env"]))) as sess:
        req = RunRequest(
            project_root=ctx["root"], timeout_s=int(t_eff),
            selection=Selection(tests_glob=None, scripts=tuple(units), recurse=ctx["request"].recurse),
            mark_current_test=(leg.hooks == "test_mark"), label=leg.leg_id)
        return coerce_result(sess.run(req))


def _adapter_attempt(ctx: dict, units: list[str], t_eff: int) -> RunResult:
    sub_leg = replace(ctx["leg"], units=list(units), timeout_s=int(t_eff))
    return coerce_result(ctx["domain_adapter"].run_leg(ctx["request"], sub_leg, ctx["wave"], int(t_eff)))


def _runner_for_ctx(ctx: dict, domain_adapter):
    if domain_adapter is not None:
        return partial(_adapter_attempt, ctx)
    if ctx["leg"].channel == "resident":
        return partial(_resident_attempt, ctx)
    return partial(_cold_attempt, ctx)


def _exec_set1(r) -> set:
    return set(r.executed_scripts or ())


def _union_sets(sets: list[set]) -> set:
    return set().union(*sets) if sets else set()


def _non_script_confirmed(units: list[str], repaired: dict, ok_units: set) -> list[str]:
    done_res = [r for r in repaired["results"] if r.status in _DONE_STATUSES]
    done = set(units) if done_res else set()
    return _filter_in(units, done & ok_units)


def _script_confirmed(units: list[str], repaired: dict, ok_units: set) -> list[str]:
    exec_set = _union_sets(list(map(_exec_set1, repaired["results"])))
    exec_set |= set(repaired["confirmed_partial"])
    return _filter_in(units, exec_set & ok_units)


def leg_confirmed_units(units: list[str], repaired: dict, is_script_face: bool) -> list[str]:
    ok_units = set(units) - {n["unit"] for n in repaired["not_run"]}
    if not is_script_face:
        return _non_script_confirmed(units, repaired, ok_units)
    return _script_confirmed(units, repaired, ok_units)


def _exec_leg_record(leg, req_norm, plan, repaired, leg_env) -> dict:
    is_script_face = req_norm.kind not in GHERKIN_KINDS and req_norm.kind != RunKind.CODE_MUTATION
    leg_confirmed = leg_confirmed_units(list(leg.units), repaired, is_script_face)
    need_csv = req_norm.data_needs.need_csv_reads
    csv_paths, csv_rows, csv_ok = harvest_csv_log(leg_env.get("GQT_CSV_READ_LOG", ""), need_csv)
    sink_ok = not any(n["reason"] == "timeout" for n in repaired["not_run"])
    csv_done = _observe.select_csv_completed(leg.units, leg_confirmed, csv_ok, sink_ok) if need_csv else []
    return {
        "leg": leg, "results": repaired["results"], "partial_results": repaired["partial"],
        "not_run": repaired["not_run"], "confirmed_partial": repaired["confirmed_partial"],
        "probe_mode": req_norm.data_needs.probe_mode, "csv_paths": csv_paths,
        "csv_completed": csv_done, "csv_read_ok": csv_ok,
        "domain_evidence": {"csv_rows_by_leg": {leg.leg_id: csv_rows}} if need_csv else {},
    }


def _exec_leg_in_wave(leg, shared: dict) -> dict:
    req_norm, plan, clock, deadline = shared["req"], shared["plan"], shared["clock"], shared["deadline"]
    remaining = _remaining_s(deadline, clock)
    if remaining < 1:
        raise RunPlanError("renew_budget_exhausted",
                           f"leg {leg.leg_id} budget exhausted before start")
    leg_env = _leg_env_and_dir(leg, req_norm, shared["scratch"])
    with shared["lock"]:
        shared["wave"].setdefault("leg_env", {})[leg.leg_id] = dict(leg_env)
    ctx = {"leg": leg, "plan": plan, "request": req_norm, "adapters": shared["adapters"],
           "wave": shared["wave"], "leg_env": leg_env, "root": req_norm.project_root,
           "godot_bin": shared["godot_bin"], "domain_adapter": shared["domain_adapter"]}
    runner = _runner_for_ctx(ctx, shared["domain_adapter"])
    is_script_face = req_norm.kind not in GHERKIN_KINDS and req_norm.kind != RunKind.CODE_MUTATION
    repaired = run_with_repair(
        list(leg.units), min(int(leg.timeout_s), remaining), runner, deadline, clock,
        leg_id=leg.leg_id, channel=leg.channel, parallelism=shared["width"],
        is_script_face=is_script_face, on_unit_complete=shared["cb"])
    return _exec_leg_record(leg, req_norm, plan, repaired, leg_env)


def _call_prepare(domain_adapter, req_norm, plan) -> dict:
    wave: dict = {}
    if domain_adapter is not None and hasattr(domain_adapter, "prepare_wave"):
        prep = domain_adapter.prepare_wave(req_norm, plan)
        if isinstance(prep, dict):
            wave.update(prep)
    return wave


def _call_collect(domain_adapter, req_norm, wave, runs) -> dict:
    if domain_adapter is None or not hasattr(domain_adapter, "collect_wave"):
        return {}
    flat_results = [r for rec in runs for r in rec.get("results", ())]
    got = domain_adapter.collect_wave(req_norm, wave, flat_results)
    return got if isinstance(got, dict) else {}


def _merge_probe_facts(collected: dict) -> dict | None:
    pf_raw = collected.get("probe_facts")
    pf = dict(pf_raw) if isinstance(pf_raw, dict) else None
    if pf is None:
        return None
    durations = _as_dict(pf.get("durations"))
    durations.update(_as_dict(collected.get("durations")))
    pf["durations"] = durations
    return pf


def _assemble(req_norm, plan, runs, perf_block, collected) -> RunObservation:
    domain_ev = dict(_as_dict(collected.get("domain_evidence")))
    if collected.get("confirmed_units") is not None:
        domain_ev["confirmed_units"] = list(collected["confirmed_units"])
    if collected.get("unit_summary") is not None:
        domain_ev["unit_summary"] = dict(collected["unit_summary"])
    verdicts = dict(collected.get("verdicts") or collected.get("unit_verdicts") or {})
    return _observe.build_observation(
        req_norm, plan, runs, perf_block, domain_evidence=domain_ev,
        adapter_verdicts=verdicts, probe_facts=_merge_probe_facts(collected),
        probe_state=collected.get("probe_state"))


def _run_wave(req_norm, plan, adapters, domain_adapter, deadline, clock,
              godot_bin, on_unit_complete, held_plan, h) -> RunObservation:
    scratch = tempfile.mkdtemp(prefix="gqt-runplan-")
    wave = _call_prepare(domain_adapter, req_norm, plan)
    wave["leg_env"] = wave.get("leg_env") or {}
    width = int(plan.effective["parallelism"])
    shared = {"req": req_norm, "plan": plan, "clock": clock, "deadline": deadline,
              "scratch": scratch, "wave": wave, "lock": threading.Lock(),
              "adapters": adapters, "godot_bin": godot_bin, "domain_adapter": domain_adapter,
              "width": width, "cb": on_unit_complete}
    try:
        runs = _budget.fanout(plan.legs, width, partial(_exec_leg_in_wave, shared=shared))
        collected = _call_collect(domain_adapter, req_norm, wave, runs)
        perf_block = _budget.disclosure_for(h, held_plan)
        return _assemble(req_norm, plan, runs, perf_block, collected)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _pick_clock(adapters):
    if adapters is not None and adapters.clock is not None:
        return adapters.clock
    return time.monotonic


def _resolve_eff_budget(plan, options, renew_budget_s) -> int:
    if options is not None and options.renew_budget_s is not None:
        return int(options.renew_budget_s)
    if renew_budget_s is not None:
        return int(renew_budget_s)
    return int(plan.effective["renew_budget_s"])


def execute_run(request, options=None, *, timeout_s: int = 600,
                renew_budget_s: int | None = None, project_root: str | None = None,
                adapters=None, godot_bin: str | None = None,
                machine_snapshot: dict | None = None,
                perf_plan: dict | None = None, env: dict | None = None,
                on_unit_complete=None) -> RunObservation:
    """一站式执行实现（``godot_qa_toolkit.runplan.execute_run`` 薄包装委托）。"""
    root = project_root or (request.project_root or "")
    if not root:
        raise RunPlanError("missing_project_root", "execute_run requires project_root or request.project_root")
    req_norm = replace(request, project_root=root)
    env_map = dict(os.environ) if env is None else dict(env)
    clock = _pick_clock(adapters)
    cb = on_unit_complete if on_unit_complete is not None else (adapters.on_unit_complete if adapters else None)
    domain_adapter = _domain_adapter_for(req_norm, adapters)
    entry, perf_probe = _budget_probe_req(req_norm, options, timeout_s)
    with _budget.budget_session(entry, perf_probe, adapters, machine_snapshot, perf_plan) as (held_plan, h):
        plan = _policy.build_plan(
            req_norm, options, timeout_s=timeout_s, renew_budget_s=renew_budget_s,
            machine_snapshot=machine_snapshot, perf_plan=held_plan, adapters=adapters,
            env=env_map, clock=clock)
        deadline = float(clock()) + _resolve_eff_budget(plan, options, renew_budget_s)
        return _run_wave(req_norm, plan, adapters, domain_adapter, deadline,
                         clock, godot_bin, cb, held_plan, h)


__all__ = [
    "coerce_result", "execute_run", "harvest_csv_log", "leg_confirmed_units",
    "run_with_repair",
]
