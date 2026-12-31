"""runplan 执行调度器：按 ExecutionPlan 执行冷批/常驻/领域适配器腿并做超时精准补跑。

只依赖 ``gutexec`` 与标准库；所有引擎/会话/预算/时钟/适配器均可经 ``RunAdapters`` 注入。
腿超时与并发宽度只取 ``plan.effective`` / ``plan.legs``，不二次读参重算（报的就是跑的）。
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
import json
import os
import shutil
import tempfile
import threading
import time
from uuid import uuid4

from godot_qa_toolkit.gutexec import Workspace, create_slot, open_session
from godot_qa_toolkit.gutexec import cold as _gut_cold
from godot_qa_toolkit.gutexec.types import RunRequest, RunResult, Selection
from pathlib import Path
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


_NO_TIMEOUT_DEADLINE_S = 10 ** 9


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


def result_extra_keys(res) -> dict:
    """领域适配器返回 dict 时的非 ``RunResult`` 字段（verdicts/durations/证据等）。

    这些键不得静默丢失：由 ``_adapter_attempt`` 收集并合并进领域证据
    （优先级：腿级 extras 先填、波级 ``collect_wave`` 返回值覆盖同名键）。
    """
    if not isinstance(res, dict):
        return {}
    fields = RunResult.__dataclass_fields__
    return {k: v for k, v in res.items() if k not in fields}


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
    t_req = (opts.timeout_s if opts.timeout_s is not None
             else (int(timeout_s) if timeout_s is not None else (10 ** 6)))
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
               "parallelism": int(state["parallelism"]),
               "batch_size": int(state["batch_size"]), "bail": bool(state["bail"])})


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
    state["attempt_units"].append(list(sub_units))
    t_eff = max(1, min(int(timeout_s), left))
    res = coerce_result(state["runner"](list(sub_units), t_eff))
    if res.status in _REPAIRABLE:
        # attempt_partial 与 attempt_units 同序：True=该次尝试进了 partial_results——
        # results/partial 两个列表各自按时间排，交错序只有这里能还原（M2 对齐依据）。
        state["attempt_partial"].append(True)
        _split_after_repair(res, list(sub_units), timeout_s, state)
        return
    state["attempt_partial"].append(False)
    _record_completed(res, list(sub_units), state)


def run_with_repair(units: list[str], timeout_s: int, runner, deadline: float,
                    clock, *, leg_id: str = "", channel: str = "cold",
                    parallelism: int = 1, is_script_face: bool = True,
                    batch_size: int = 0, bail: bool = False,
                    on_unit_complete=None) -> dict:
    """对单腿执行并按未确认子集分半补跑；返回 completed/partial 结果与 not_run 账。"""
    state = {
        "runner": runner, "deadline": deadline, "clock": clock,
        "results": [], "partial": [], "not_run": [], "confirmed_partial": set(),
        "attempts": 0, "max_attempts": max(12, 4 * len(units)), "soft_left": 6,
        "notified": set(), "on_unit_complete": on_unit_complete,
        "leg_id": leg_id, "channel": channel, "parallelism": int(parallelism),
        "is_script_face": is_script_face, "batch_size": int(batch_size),
        "bail": bool(bail), "attempt_units": [], "attempt_partial": [],
    }
    _repair_step(list(units), int(timeout_s), state)
    return {"results": state["results"], "partial": state["partial"],
            "not_run": state["not_run"], "confirmed_partial": sorted(state["confirmed_partial"]),
            "attempt_units": state["attempt_units"], "attempt_partial": state["attempt_partial"]}


def harvest_csv_log(csv_path: str, enabled: bool) -> tuple[list[str], list, bool, list[str]]:
    """收割腿 CSV 日志：文件缺失/不可读一律 ``ok=False``，绝不当作收割成功。

    R6.2：坏 JSON 行不再中止整波——该腿 ``ok=False``、坏行路径由调用方披露，
    其它腿不受影响。返回 ``(paths, rows, ok, corrupt_paths)``。
    """
    if not enabled:
        return [], [], True, []
    if not os.path.isfile(csv_path):
        return [], [], False, []
    return _read_csv_lines(csv_path)


def _has_heartbeat_row(rows: list) -> bool:
    """R8/§SPEC-061：心跳证据 = 至少一行 {"heartbeat": ...}。"""
    return any(isinstance(r, dict) and "heartbeat" in r for r in rows)


def _read_csv_lines(csv_path: str) -> tuple[list[str], list, bool, list[str]]:
    try:
        with open(csv_path, "r", encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh if ln.strip()]
    except OSError:
        return [], [], False, []
    rows: list = []
    corrupt: list[str] = []
    for i, ln in enumerate(lines):
        try:
            rows.append(json.loads(ln))
        except ValueError:
            corrupt.append(f"{csv_path}:{i + 1}")
    if corrupt:
        return [csv_path], rows, False, corrupt
    # R8/§SPEC-061：文件在但零心跳行（空文件）不算收割成功——确认集为空、
    # 旧读表边保留。
    return [csv_path], rows, _has_heartbeat_row(rows), []


def _harvest_dir_for(req_norm) -> str:
    override = (req_norm.context or {}).get("csv_harvest_dir")
    if override:
        # R6.3：覆盖目录时文件名带运行唯一标识，防并发运行腿号碰撞互相覆盖。
        return os.path.join(str(override), uuid4().hex[:12])
    return os.path.join(req_norm.project_root, ".qa-cache", "runplan-harvest",
                        uuid4().hex[:12])


def _leg_env_and_dir(leg, request, scratch: str, harvest_dir: str,
                     iso_fresh: bool) -> dict:
    leg_env: dict = {}
    if not iso_fresh:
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
        # CSV 日志必须落在收割保留目录（返回后仍存在），绝不放进随 run 销毁的 scratch。
        leg_env["GQT_CSV_READ_LOG"] = os.path.join(harvest_dir, f"{leg.leg_id}.csv_reads.jsonl")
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
        isolation=("fresh" if ctx["iso_fresh"] else None),
        env_extra=dict(ctx["leg_env"]), pre_run_hook_res=hook_res,
        mark_current_test=(leg.hooks == "test_mark"), label=leg.leg_id,
        spawn=(ad.spawn if ad else None), command=_command_fn_for(ad, ctx["godot_bin"]),
        project_path=(ad.project_path if ad else None), gate=(ad.gate if ad else None))
    runner = (ad.cold_batch_runner if ad and ad.cold_batch_runner else _default_cold_runner)
    return coerce_result(runner(req, list(units), pre_run_hook_res=hook_res))


def _open_resident(ctx: dict, t_eff: int):
    ad = ctx["adapters"]
    leg = ctx["leg"]
    is_mut = ctx["request"].kind == RunKind.CODE_MUTATION
    allow_bail = bool(leg.bail) if is_mut else False
    ws = ctx["workspace"]
    if ad is not None and ad.session_factory is not None:
        # 注入 session_factory：调用方自管工作区（slot_root 可为 None）。
        return ad.session_factory(
            project_root=(ws.project_root if ws is not None else ctx["root"]),
            slot_root=(ws.slot_root if ws is not None else None),
            leg_timeout_s=int(t_eff), env_extra=None, allow_bail=allow_bail,
            godot_bin=ctx["godot_bin"])
    return open_session(ws, leg_timeout_s=int(t_eff), env_extra=None,
                        godot_bin=ctx["godot_bin"], allow_bail=allow_bail)


def _get_resident_session(ctx: dict, t_eff: int):
    """会话组内跨腿复用（R1）：仅会话死亡或本次腿级超时与开户时不同才重开。

    判断不依赖会话对象暴露任何属性（内建 ``ResidentSession`` 不公开
    ``leg_timeout_s``）——开户时的 ``t_eff`` 由 ``shared`` 自行跟踪。
    """
    shared = ctx["shared"]
    sess = shared.get("resident_session")
    opened_t = shared.get("resident_session_t_eff")
    if sess is not None and (getattr(sess, "dead", False) or opened_t != int(t_eff)):
        try:
            sess.close()
        except Exception:
            pass
        shared["resident_session"] = None
        shared["resident_session_reopens"] += 1
        sess = None
    if sess is None:
        sess = _open_resident(ctx, t_eff)
        shared["resident_session"] = sess
        shared["resident_session_t_eff"] = int(t_eff)
    return sess


def _resident_attempt(ctx: dict, units: list[str], t_eff: int) -> RunResult:
    leg = ctx["leg"]
    sess = _get_resident_session(ctx, t_eff)
    req = RunRequest(
        project_root=ctx["root"], timeout_s=int(t_eff),
        selection=Selection(tests_glob=None, scripts=tuple(units), recurse=ctx["request"].recurse),
        mark_current_test=(leg.hooks == "test_mark"), label=leg.leg_id)
    return coerce_result(sess.run(req))


def _adapter_attempt(ctx: dict, units: list[str], t_eff: int) -> RunResult:
    sub_leg = replace(ctx["leg"], units=list(units), timeout_s=int(t_eff))
    raw = ctx["domain_adapter"].run_leg(ctx["request"], sub_leg, ctx["wave"], int(t_eff))
    extra = result_extra_keys(raw)
    if extra:
        ctx.setdefault("adapter_extras", []).append(dict(extra, leg_id=ctx["leg"].leg_id))
    return coerce_result(raw)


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


def _exec_leg_record(leg, req_norm, repaired, leg_env, harvest_dir: str,
                     attempt_units: list[list[str]] | None = None,
                     attempt_partial: list[bool] | None = None) -> dict:
    is_script_face = req_norm.kind not in GHERKIN_KINDS and req_norm.kind != RunKind.CODE_MUTATION
    leg_confirmed = leg_confirmed_units(list(leg.units), repaired, is_script_face)
    need_csv = req_norm.data_needs.need_csv_reads
    csv_path = leg_env.get("GQT_CSV_READ_LOG", "")
    csv_paths, csv_rows, csv_ok, corrupt_paths = harvest_csv_log(csv_path, need_csv)
    missing = bool(need_csv and not csv_paths)
    sink_ok = not any(n["reason"] == "timeout" for n in repaired["not_run"])
    csv_done = (_observe.select_csv_completed(leg.units, leg_confirmed, csv_ok, sink_ok)
                if need_csv else [])
    de = _csv_evidence(need_csv, leg.leg_id, csv_path, csv_rows, csv_paths, missing, corrupt_paths)
    return {
        "leg": leg, "results": repaired["results"], "partial_results": repaired["partial"],
        "not_run": repaired["not_run"], "confirmed_partial": repaired["confirmed_partial"],
        "attempt_units": attempt_units or [],
        "attempt_partial": list(attempt_partial or []),
        "probe_mode": req_norm.data_needs.probe_mode, "csv_paths": csv_paths,
        "csv_completed": csv_done, "csv_read_ok": csv_ok, "csv_missing": missing,
        "harvest_dir": harvest_dir, "domain_evidence": de,
    }


def _csv_evidence(need_csv: bool, leg_id: str, csv_path: str, csv_rows: list,
                  csv_paths: list, missing: bool, corrupt_paths: list[str]) -> dict:
    if not need_csv:
        return {}
    de = {"csv_rows_by_leg": {leg_id: csv_rows},
          "csv_paths_by_leg": {leg_id: (csv_path if csv_paths else "")}}
    if missing:
        de["csv_missing_paths"] = [csv_path]
    if corrupt_paths:
        de["csv_corrupt_paths"] = corrupt_paths
    return de


def _lst(v) -> list:
    return list(v) if v else []


def _serialize_results(items) -> list:
    fields = RunResult.__dataclass_fields__
    out = []
    for r in _lst(items):
        rr = coerce_result(r)
        out.append({k: getattr(rr, k, None) for k in fields})
    return out


def _entry_to_repaired(entry: dict) -> dict:
    rep = _as_dict(entry.get("repaired"))
    return {
        "results": [_result_from_dict(d) for d in _lst(rep.get("results"))],
        "partial": [_result_from_dict(d) for d in _lst(rep.get("partial"))],
        "not_run": [dict(x) for x in _lst(rep.get("not_run"))],
        "confirmed_partial": _lst(rep.get("confirmed_partial")),
        "attempt_units": [list(x) for x in _lst(entry.get("attempt_units"))],
        "attempt_partial": [bool(x) for x in _lst(entry.get("attempt_partial"))],
    }


def _leg_ck_key(leg) -> str:
    """断点 leg 键 = 腿内 unit 集合的稳定哈希（与 leg_id 编号、并发宽无关；
    批次划分变化则自然重跑该组）。"""
    import hashlib

    units = sorted(str(u) for u in _lst(getattr(leg, "units", ())))
    h = hashlib.sha256("\n".join(units).encode("utf-8")).hexdigest()[:20]
    return f"{leg.leg_id[:4]}:{h}"


def _apply_cached_state(entry: dict, leg, shared: dict) -> None:
    domain_adapter = shared.get("domain_adapter")
    if domain_adapter is not None and hasattr(domain_adapter, "load_leg_state"):
        domain_adapter.load_leg_state(leg, _as_dict(entry.get("adapter_state")))
    if entry.get("wave_extra") is not None:
        gh_map = shared["wave"].setdefault("gherkin_legs", {})
        gh_map[leg.leg_id] = entry["wave_extra"]


def _try_cached_leg(leg, shared: dict, req_norm) -> dict | None:
    """已完成批次断点命中：不起进程，直接恢复腿记录与领域状态。"""
    chk = shared.get("leg_checkpoint")
    entry = chk.get_done(_leg_ck_key(leg)) if chk is not None else None
    if not entry or _as_dict(entry.get("repaired")).get("not_run"):
        return None
    _apply_cached_state(entry, leg, shared)
    rep = _entry_to_repaired(entry)
    rec = _exec_leg_record(
        leg, req_norm, rep, _as_dict(entry.get("leg_env")),
        str(entry.get("harvest_dir") or shared["harvest_dir"]),
        rep["attempt_units"], rep["attempt_partial"])
    rec["resumed_from_checkpoint"] = True
    return rec


def _dump_adapter_state(domain_adapter, leg) -> dict:
    if domain_adapter is not None and hasattr(domain_adapter, "dump_leg_state"):
        return dict(domain_adapter.dump_leg_state(leg) or {})
    return {}


def _ck_rec_complete(rec: dict) -> bool:
    return not rec.get("not_run") and bool(rec.get("results"))


def _store_leg_checkpoint(leg, rec: dict, shared: dict, wave: dict,
                          domain_adapter) -> None:
    chk = shared.get("leg_checkpoint")
    if chk is None or not _ck_rec_complete(rec):
        return
    gh_map = wave.get("gherkin_legs") if isinstance(wave, dict) else {}
    extra = gh_map.get(leg.leg_id) if isinstance(gh_map, dict) else None
    entry = {
        "leg_env": _as_dict(rec.get("_leg_env_for_ckpt")),
        "harvest_dir": str(rec.get("harvest_dir") or ""),
        "units": [str(u) for u in leg.units],
        "repaired": {
            "results": _serialize_results(rec.get("results")),
            "partial": _serialize_results(rec.get("partial_results")),
            "not_run": _lst(rec.get("not_run")),
            "confirmed_partial": _lst(rec.get("confirmed_partial")),
        },
        "attempt_units": _lst(rec.get("attempt_units")),
        "attempt_partial": _lst(rec.get("attempt_partial")),
        "adapter_state": _dump_adapter_state(domain_adapter, leg),
        "wave_extra": dict(extra) if isinstance(extra, dict) else None,
    }
    chk.mark_done(_leg_ck_key(leg), entry)


def _exec_leg_in_wave(leg, shared: dict) -> dict:
    cached = _try_cached_leg(leg, shared, shared["req"])
    if cached is not None:
        return cached
    req_norm, plan, clock, deadline = shared["req"], shared["plan"], shared["clock"], shared["deadline"]
    remaining = _remaining_s(deadline, clock)
    if remaining < 1:
        raise RunPlanError("renew_budget_exhausted",
                           f"leg {leg.leg_id} budget exhausted before start")
    leg_env = _leg_env_and_dir(leg, req_norm, shared["scratch"], shared["harvest_dir"],
                               shared["iso_fresh"])
    with shared["lock"]:
        shared["wave"].setdefault("leg_env", {})[leg.leg_id] = dict(leg_env)
    ctx = {"leg": leg, "plan": plan, "request": req_norm, "adapters": shared["adapters"],
           "wave": shared["wave"], "leg_env": leg_env, "root": req_norm.project_root,
           "godot_bin": shared["godot_bin"], "domain_adapter": shared["domain_adapter"],
           "shared": shared, "workspace": shared.get("workspace"), "iso_fresh": shared["iso_fresh"],
           "adapter_extras": []}
    runner = _runner_for_ctx(ctx, shared["domain_adapter"])
    is_script_face = req_norm.kind not in GHERKIN_KINDS and req_norm.kind != RunKind.CODE_MUTATION
    repaired = run_with_repair(
        list(leg.units), min(int(leg.timeout_s), remaining), runner, deadline, clock,
        leg_id=leg.leg_id, channel=leg.channel, parallelism=shared["width"],
        is_script_face=is_script_face, batch_size=len(leg.units), bail=bool(leg.bail),
        on_unit_complete=shared["cb"])
    attempt_units = [list(r) for r in repaired.get("attempt_units", [])]
    attempt_partial = [bool(b) for b in repaired.get("attempt_partial", [])]
    rec = _exec_leg_record(leg, req_norm, repaired, leg_env, shared["harvest_dir"],
                           attempt_units, attempt_partial)
    rec["adapter_extras"] = ctx.get("adapter_extras", [])
    rec["session_reopens"] = int(shared.get("resident_session_reopens", 0))
    _store_leg_checkpoint(leg, dict(rec, _leg_env_for_ckpt=leg_env), shared,
                          shared["wave"], shared["domain_adapter"])
    return rec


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


def _collect_adapter_extras(runs: list[dict]) -> tuple[dict, list[dict]]:
    """R6.4：腿级 extras 先合并（去掉 leg_id），逐腿原始 extras 存 log。"""
    merged: dict = {}
    log: list[dict] = []
    for rec in runs:
        for ex in rec.get("adapter_extras", ()):
            log.append(dict(ex))
            merged.update({k: v for k, v in ex.items() if k != "leg_id"})
    return merged, log


def _assemble(req_norm, plan, runs, perf_block, collected, harvest_dir: str,
              resident_session_reopens: int = 0) -> RunObservation:
    leg_extras, extras_log = _collect_adapter_extras(runs)
    # 合并优先级：腿级 adapter extras 先填，波级 collect_wave 返回值覆盖同名键。
    domain_ev = {**leg_extras, **_as_dict(collected.get("domain_evidence"))}
    if extras_log:
        domain_ev.setdefault("adapter_leg_extras", extras_log)
    for k, conv in (("confirmed_units", list), ("unit_summary", dict)):
        if collected.get(k) is not None:
            domain_ev[k] = conv(collected[k])
    verdicts = dict(collected.get("verdicts") or collected.get("unit_verdicts") or {})
    return _observe.build_observation(
        req_norm, plan, runs, perf_block, domain_evidence=domain_ev,
        adapter_verdicts=verdicts, probe_facts=_merge_probe_facts(collected),
        probe_state=collected.get("probe_state"), harvest_dir=harvest_dir,
        resident_session_reopens=resident_session_reopens)


def _ensure_resident_workspace(req_norm, adapters, domain_adapter, plan, scratch: str):
    # 注入 session_factory 的调用方自管工作区；仅内建默认常驻路径由 runplan
    # 经 gutexec.create_slot 在本次 scratch 内建真实槽（真实仓根零宿主/会合文件）。
    if domain_adapter is not None or (adapters is not None and adapters.session_factory is not None):
        return None
    if not any(lg.channel == "resident" for lg in plan.legs):
        return None
    slot_dir, _stats = create_slot(req_norm.project_root, "linux",
                                   slot_dir=Path(scratch) / "resident-slot")
    return Workspace.slot(req_norm.project_root, str(slot_dir))


def _run_wave(req_norm, plan, adapters, domain_adapter, deadline, clock,
              godot_bin, on_unit_complete, held_plan, h, leg_checkpoint=None) -> RunObservation:
    scratch = tempfile.mkdtemp(prefix="gqt-runplan-")
    harvest_dir = _harvest_dir_for(req_norm)
    try:
        # R6.1：harvest_dir 建目录在 try 内——失败转具名 RunPlanError 且 scratch 被清理。
        if req_norm.data_needs.need_csv_reads:
            os.makedirs(harvest_dir, exist_ok=True)
    except OSError as exc:
        shutil.rmtree(scratch, ignore_errors=True)
        raise RunPlanError("harvest_dir_unwritable",
                           f"cannot create harvest dir {harvest_dir}: {exc}") from exc
    wave = _call_prepare(domain_adapter, req_norm, plan)
    wave["leg_env"] = wave.get("leg_env") or {}
    width = int(plan.effective["parallelism"])
    shared = {"req": req_norm, "plan": plan, "clock": clock, "deadline": deadline,
              "scratch": scratch, "harvest_dir": harvest_dir, "wave": wave,
              "lock": threading.Lock(), "adapters": adapters, "godot_bin": godot_bin,
              "domain_adapter": domain_adapter, "width": width, "cb": on_unit_complete,
              "iso_fresh": plan.effective.get("isolation") == "fresh",
              "workspace": None, "resident_session": None,
              "resident_session_reopens": 0, "resident_session_t_eff": None,
              "leg_checkpoint": leg_checkpoint}
    try:
        shared["workspace"] = _ensure_resident_workspace(req_norm, adapters, domain_adapter, plan, scratch)
        runs = _budget.fanout(plan.legs, width, partial(_exec_leg_in_wave, shared=shared))
        # N6.2：结构化腿记录先于 collect_wave 进 wave（适配器并发写共享 wave 自担同步）。
        wave["leg_records"] = runs
        collected = _call_collect(domain_adapter, req_norm, wave, runs)
        perf_block = _budget.disclosure_for(h, held_plan)
        reopens = int(shared.get("resident_session_reopens", 0))
        return _assemble(req_norm, plan, runs, perf_block, collected, harvest_dir, reopens)
    finally:
        sess = shared.get("resident_session")
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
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


def _exec_deadline(plan, clock, options, renew_budget_s) -> float:
    if plan.effective.get("no_timeout"):
        return clock() + _NO_TIMEOUT_DEADLINE_S
    return float(clock()) + _resolve_eff_budget(plan, options, renew_budget_s)


def execute_run(request, options=None, *, timeout_s: int | None = 600,
                renew_budget_s: int | None = None, project_root: str | None = None,
                adapters=None, godot_bin: str | None = None,
                machine_snapshot: dict | None = None,
                perf_plan: dict | None = None, env: dict | None = None,
                on_unit_complete=None, leg_checkpoint=None) -> RunObservation:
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
    # N2 显式参数链：把调用方的实测预算参数同时写进预算租约请求与计划顶层字段，
    # 使外层租约承诺与引擎补额读取到同一份 params（不靠 plan["_perf_request"] 白名单）。
    mp = getattr(options, "measured_params", None) if options is not None else None
    if mp:
        perf_probe["measured_budget_params"] = dict(mp)
    with _budget.budget_session(entry, perf_probe, adapters, machine_snapshot, perf_plan) as (held_plan, h):
        if mp and isinstance(held_plan, dict):
            held_plan["measured_budget_params"] = dict(mp)
        plan = _policy.build_plan(
            req_norm, options, timeout_s=timeout_s, renew_budget_s=renew_budget_s,
            machine_snapshot=machine_snapshot, perf_plan=held_plan, adapters=adapters,
            env=env_map, clock=clock)
        if mp and isinstance(plan, dict):
            plan["measured_budget_params"] = dict(mp)
        return _run_wave(req_norm, plan, adapters, domain_adapter,
                         _exec_deadline(plan, clock, options, renew_budget_s),
                         clock, godot_bin, cb, held_plan, h, leg_checkpoint)


__all__ = [
    "coerce_result", "execute_run", "harvest_csv_log", "leg_confirmed_units",
    "result_extra_keys", "run_with_repair",
]
