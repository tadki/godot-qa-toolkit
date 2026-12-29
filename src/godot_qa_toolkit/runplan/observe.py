"""runplan 观测归一（纯函数）：把各腿 RunResult / 记录与 adapter 收割结果组装成 RunObservation。

铁律（架构 §5.3 / R-1 / R-2 / R-7 / R-9）：
- ``execution_state`` / ``verdict_summary`` / ``probe_state`` 三正交状态分离；
- 未确认执行的单元素材绝不计入 passed，也绝不伪造 failed；``not_run`` 绝不进 ``csv_completed_scripts``；
- ``verdicts`` 以 ``<script_res>::<test_name>`` 全路径身份为键，跨 feature 同名测试互不覆盖。
"""

from __future__ import annotations

from functools import partial

from godot_qa_toolkit.gutexec.diagnostics import gut_diagnostics
from godot_qa_toolkit.runplan.model import PROBE_KINDS, RunObservation


def _as_dict(v) -> dict:
    return dict(v) if isinstance(v, dict) else {}


def _as_list(v) -> list:
    return list(v) if isinstance(v, (list, tuple, set)) else []


def _filter_in(items, keep_set) -> list:
    return [x for x in items if x in keep_set]


def _union_sets(sets: list[set]) -> set:
    return set().union(*sets) if sets else set()


def _non_timeout_results(records: list[dict]) -> list:
    return [r for rec in records for r in rec.get("results", ())
            if getattr(r, "status", "") in ("passed", "failed")]


def _all_results(records: list[dict]) -> list:
    out = []
    for rec in records:
        out.extend(rec.get("results", ()))
        out.extend(rec.get("partial_results", ()))
    return out


def make_verdict_key(script_res: str, test_name: str) -> str:
    return f"{script_res}::{test_name}"


def select_csv_completed(leg_units: list[str], confirmed_units: list[str],
                         csv_read_ok: bool, sink_ok: bool) -> list[str]:
    """R-6 防洗白：只有本腿确认完成执行且 CSV（及所需探针 sink）成功收割的单元才进名单。"""
    if not csv_read_ok or not sink_ok:
        return []
    return _filter_in(leg_units, set(confirmed_units))


def _field_sum(vals: list) -> int | None:
    return sum(vals) if vals else None


def _sum_counts(results: list) -> dict:
    def _get(name):
        return [getattr(r, name) for r in results if getattr(r, name, None) is not None]
    return {"tests_ran": _field_sum(_get("tests_ran")),
            "pass_count": _field_sum(_get("pass_count")),
            "fail_count": _field_sum(_get("fail_count"))}


def _dedup_not_run(records: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for rec in records:
        merged.extend(_as_list(rec.get("not_run")))
    by_unit: dict[str, str] = {}
    for item in merged:
        k = str(item.get("unit"))
        if k not in by_unit:
            by_unit[k] = str(item.get("reason", "not_run"))
    return [{"unit": k, "reason": r} for k, r in by_unit.items()]


def _pairs_of(r) -> list[tuple[str, str]]:
    return [(str(p[0]), str(p[1])) for p in (getattr(r, "failing_pairs", None) or ())]


def _exec_of(r) -> list[str]:
    return list(getattr(r, "executed_scripts", None) or ())


def _drops_of(r) -> list[str]:
    ev = r.evidence if isinstance(getattr(r, "evidence", None), dict) else {}
    return [str(s) for s in (ev.get("scripts_dropped") or ())]


def _exec_set1(r) -> set:
    return set(_exec_of(r))


def _pair_set1(r) -> set:
    return set(_pairs_of(r))


def _drop_set1(r) -> set:
    return set(_drops_of(r))


def _nr_set1(rec: dict) -> set:
    return {str(n["unit"]) for n in rec.get("not_run", ())}


def _partial_set1(rec: dict) -> set:
    return set(rec.get("confirmed_partial") or ())


def _field_str(r, attr: str) -> str:
    return getattr(r, attr, "") or ""


def _blob_of(results: list, attr: str) -> str:
    return "\n".join(filter(None, map(partial(_field_str, attr=attr), results)))


def _keep_resolved_pair(pair: tuple[str, str], concrete_names: set) -> bool:
    return pair[0] != "*" or pair[1] not in concrete_names


def resolve_wildcard_pairs(pairs) -> list[tuple[str, str]]:
    """§5.3 通配让位：已有具体脚本失败对的同名通配 ``('*', test)`` 让位剔除。"""
    norm = {(str(s), str(n)) for s, n in (pairs or ())}
    concrete_names = {n for s, n in norm if s != "*"}
    return sorted(filter(partial(_keep_resolved_pair, concrete_names=concrete_names), sorted(norm)))


def _script_sets(records: list[dict]):
    nt = _non_timeout_results(records)
    all_r = _all_results(records)
    nr_units = _union_sets(list(map(_nr_set1, records)))
    partial_ok = _union_sets(list(map(_partial_set1, records)))
    nt_exec = _union_sets(list(map(_exec_set1, nt)))
    exec_s = sorted((nt_exec | partial_ok) - nr_units)
    raw_pairs = sorted(_union_sets(list(map(_pair_set1, nt))))
    pairs = resolve_wildcard_pairs(raw_pairs)
    drop = sorted(_union_sets(list(map(_drop_set1, nt))))
    return exec_s, pairs, drop, _blob_of(all_r, "stdout"), _blob_of(all_r, "stderr")


def _confirmed_units(request_units: list[str], exec_s: list[str],
                     not_run: list[dict], domain_ev: dict) -> list[str]:
    nr = {n["unit"] for n in not_run}
    ok_requested = set(request_units) - nr
    gut_hits = _filter_in(list(exec_s), ok_requested)
    extra = _filter_in(_as_list(domain_ev.get("confirmed_units")), ok_requested)
    return sorted(set(gut_hits) | set(extra))


def _state_from_facts(timeout_hits: list, launch_failed: bool, has_evidence: bool,
                      not_run: list[dict], untested: int) -> str:
    if timeout_hits:
        return "timeout"
    if launch_failed and not has_evidence:
        return "failed_to_run"
    if not_run or untested > 0:
        return "partial"
    return "completed"


def _launch_failed(records: list[dict]) -> bool:
    statuses = {r.status for r in _all_results(records) if hasattr(r, "status")}
    bad_only = {"launch_error", "gate_wait_timeout", "engine_slot_denied", "run_error"}
    return bool(statuses) and statuses <= bad_only


def _exec_state(records: list[dict], not_run: list[dict], untested: int, has_evidence: bool) -> str:
    """N5：timeout 态只看未恢复的超时单元——补跑全部确认后为 ``completed``，
    历史超时尝试保留在 ``leg_reports``/诊断明细中（不再参与状态判定）。"""
    timeout_units = [n for n in not_run if n.get("reason") in ("timeout", "timed_out")]
    return _state_from_facts(timeout_units, _launch_failed(records),
                             has_evidence, not_run, untested)


def _verdict_entry(key: str, val, default_script: str) -> dict:
    if isinstance(val, dict):
        out = dict(val)
        verdict = str(out.get("verdict") or out.get("classification") or "unknown")
        out["verdict"] = verdict
        out.setdefault("classification", verdict)
        out.setdefault("script", default_script)
        return out
    return {"verdict": str(val), "classification": str(val), "script": default_script}


def _extra_verdicts(extra: dict | None) -> dict[str, dict]:
    items = (extra or {}).items()
    return {str(k): _verdict_entry(str(k), v, str(k).split("::", 1)[0]) for k, v in items}


def build_verdicts(failed_pairs: list[tuple[str, str]], extra: dict | None) -> dict[str, dict]:
    out: dict[str, dict] = _extra_verdicts(extra)
    for script, name in failed_pairs:
        k = make_verdict_key(script, name)
        cls = out.get(k, {}).get("classification", "assertion_failed")
        out[k] = {"verdict": "failed", "classification": cls, "script": script}
    return out


def _triplet_from_domain(domain_sum: dict) -> dict:
    return {k: int(domain_sum.get(k, 0)) for k in ("passed", "failed", "pending")}


def _unit_counts(request_units: list[str], conf_units: list[str],
                 failed_pairs: list[tuple[str, str]], domain_sum: dict | None) -> dict:
    if domain_sum is not None:
        return _triplet_from_domain(domain_sum)
    failed_scripts = {s for s, _ in failed_pairs}
    conf_set = set(conf_units)
    failed = sum(1 for u in conf_units if u in failed_scripts)
    pending = len(set(request_units) - conf_set)
    return {"passed": max(0, len(conf_units) - failed), "failed": failed, "pending": pending}


def _probe_state_from_facts(pf: dict) -> str:
    le = _as_dict(pf.get("leg_evidence"))
    if le.get("vacuous"):
        return "vacuous"
    if pf.get("incomplete"):
        return "incomplete"
    if le and int(le.get("probes_fired", 0) or 0) == 0:
        return "no_probe_fired"
    return "ok"


def derive_probe_state(probe_mode: str, kind, probe_facts: dict | None,
                       adapter_state: str | None) -> str:
    if probe_mode == "none" and kind not in PROBE_KINDS:
        return "not_requested"
    if adapter_state:
        return str(adapter_state)
    return _probe_state_from_facts(probe_facts or {})


def _bail_flag(r) -> bool:
    return bool(_as_dict(getattr(r, "evidence", None)).get("bail"))


def _or_else(a, b):
    return a if a else b


def _first_present(*vals):
    return next(filter(None, vals), [])


def _leg_timing_row(leg, rec: dict, parallelism: int, probe_mode: str) -> dict:
    res = rec.get("results") or []
    nr = len(rec.get("not_run") or [])
    exec_cnt = len(_union_sets(list(map(_exec_set1, res))))
    elapsed = _elapsed_sum(res)
    bailed = any(map(_bail_flag, res))
    face = _first_present(leg.argv_face.get("script_batch"), leg.argv_face.get("units"))
    return {
        "leg_id": leg.leg_id, "channel": leg.channel,
        "exec_scheme": _or_else(leg.exec_scheme, leg.channel),
        "host_kind": "gut_cmdln" if leg.channel == "cold" else "worker_host",
        "parallelism": int(parallelism), "batch_size": len(leg.units),
        "scripts_run": _or_else(exec_cnt, len(leg.units) - nr),
        "scripts_total": len(leg.units), "bail": bool(leg.bail), "bailed": bailed,
        "probe_mode": probe_mode, "face_key": str(list(face)),
        "elapsed_s": round(elapsed, 6), "timeout_s": int(leg.timeout_s),
        "bailed_skipped": list(map(str, rec.get("bail_skipped") or ())),
    }


def _elapsed_of(r) -> float:
    return float(getattr(r, "elapsed_s", 0.0) or 0.0)


def _elapsed_sum(res) -> float:
    return sum(map(_elapsed_of, res))


def _timing_rows(plan, records: list[dict], probe_mode: str) -> list[dict]:
    by_leg = {rec["leg"].leg_id: rec for rec in records if rec.get("leg") is not None}
    return [_leg_timing_row(leg, by_leg.get(leg.leg_id) or {}, int(plan.effective.get("parallelism", 1)), probe_mode)
            for leg in plan.legs]


def _merge_record_domain(records: list[dict], domain_ev: dict) -> dict:
    merged = dict(domain_ev)
    csv_rows: dict = {}
    csv_paths: dict = {}
    missing: list[str] = []
    for rec in records:
        for k, v in (rec.get("domain_evidence") or {}).items():
            if k == "csv_rows_by_leg":
                csv_rows.update(v)
            elif k == "csv_paths_by_leg":
                # 按腿索引保留全部腿（缺失腿以 "" 呈现，缺失事实另见 csv_missing_paths）。
                csv_paths.update(v)
            elif k == "csv_missing_paths":
                missing.extend(v)
            else:
                merged[k] = v
    if csv_rows:
        merged["csv_rows_by_leg"] = csv_rows
    if csv_paths:
        merged["csv_paths_by_leg"] = csv_paths
    if missing:
        merged["csv_missing_paths"] = missing
    return merged


def _one_leg_report(leg, r, partial: bool, attempt_units=None) -> dict:
    """N4/R7.1：逐腿完整执行证据（含未截断 stdout），JSON 可序列化。

    ``units`` 为本次尝试实际提交的单元（补跑分半后可能小于整腿清单）；
    ``executed_scripts`` / ``failed_pairs`` 来自该次结果，调用方不必反解 stdout。
    """
    units = list(attempt_units if attempt_units is not None else (getattr(leg, "units", []) or []))
    return _leg_report_row(leg, r, partial, units)


def _leg_report_row(leg, r, partial: bool, units: list) -> dict:
    return {"leg_id": getattr(leg, "leg_id", ""), "channel": getattr(leg, "channel", ""),
            "units": units, "partial": partial,
            "status": getattr(r, "status", ""), "rc": getattr(r, "rc", None),
            "stdout": getattr(r, "stdout", "") or "", "stderr": getattr(r, "stderr", "") or "",
            "elapsed_s": float(getattr(r, "elapsed_s", 0.0) or 0.0),
            "tests_ran": getattr(r, "tests_ran", None),
            "pass_count": getattr(r, "pass_count", None),
            "fail_count": getattr(r, "fail_count", None),
            "executed_scripts": list(getattr(r, "executed_scripts", None) or ()),
            "failed_pairs": [tuple(p) for p in (getattr(r, "failing_pairs", None) or ())],
            "timeout_s": int(getattr(leg, "timeout_s", 0) or 0)}


def _fallback_leg_rows(leg, rec: dict) -> list[dict]:
    # 外部手工构造的记录无尝试序列，无从还原交错序：units 回退整腿清单，不虚报对齐。
    return ([_one_leg_report(leg, r, False, None) for r in rec.get("results", ())]
            + [_one_leg_report(leg, r, True, None) for r in rec.get("partial_results", ())])


def _chron_attempt_rows(leg, rec: dict, units_seq: list, partial_seq: list) -> list[dict]:
    # 执行器保证每次尝试恰在 results/partial_results 之一追加一条且同序——
    # 长度不一致在此处直接 IndexError（fail-loud），不做静默兜底。
    results = list(rec.get("results", ()))
    partials = list(rec.get("partial_results", ()))
    rows: list[dict] = []
    ri = pi = 0
    for au, is_partial in zip(units_seq, partial_seq):
        if is_partial:
            rows.append(_one_leg_report(leg, partials[pi], True, au))
            pi += 1
        else:
            rows.append(_one_leg_report(leg, results[ri], False, au))
            ri += 1
    return rows


def _leg_report_rows(records: list[dict]) -> list[dict]:
    """R7.1/M2：行序=尝试时间序，每行 ``units`` = 该次尝试实际提交的单元。

    ``attempt_units``/``attempt_partial`` 由执行器同序追加（True=该次进了
    ``partial_results``）；逐个尝试按类别从对应列表依序取回结果，整腿超时后
    半批补跑的交错顺序因此一一对应。
    """
    rows: list[dict] = []
    for rec in records:
        leg = rec.get("leg")
        units_seq = rec.get("attempt_units") or []
        partial_seq = rec.get("attempt_partial") or []
        if not units_seq or len(units_seq) != len(partial_seq):
            rows.extend(_fallback_leg_rows(leg, rec))
        else:
            rows.extend(_chron_attempt_rows(leg, rec, units_seq, partial_seq))
    return rows


def _all_csv_values(records: list[dict], key: str) -> list:
    out: list = []
    for rec in records:
        out.extend(rec.get(key) or ())
    return out


def _ordered_unique(items) -> list:
    return list(dict.fromkeys(filter(None, items)))


def _collect_csv(records: list[dict], conf_units: list[str]) -> tuple[list[str], list[str]]:
    paths = _ordered_unique(_all_csv_values(records, "csv_paths"))
    done = _ordered_unique(_filter_in(_all_csv_values(records, "csv_completed"), set(conf_units)))
    return paths, done


def _merged_probe_facts(probe_facts, probe_mode, kind) -> dict | None:
    wants = probe_facts is not None or probe_mode != "none" or kind in PROBE_KINDS
    if not wants:
        return None
    pf = dict(probe_facts or {})
    pf.setdefault("durations", {})
    return pf


def build_observation(request, plan, records: list[dict], perf_block: dict | None = None,
                      domain_evidence: dict | None = None,
                      adapter_verdicts: dict | None = None,
                      probe_facts: dict | None = None,
                      probe_state: str | None = None,
                      harvest_dir: str = "",
                      resident_session_reopens: int = 0) -> RunObservation:
    """纯组装 ``RunObservation``（records 内已含各腿结果、未跑清单与 CSV 收割核验标志）。"""
    domain_ev = _merge_record_domain(records, _as_dict(domain_evidence))
    not_run = _dedup_not_run(records)
    exec_s, pairs, drop, out_blob, err_blob = _script_sets(records)
    conf_units = _confirmed_units(list(request.units), exec_s, not_run, domain_ev)
    untested = max(0, len(set(request.units) - set(conf_units)))
    exec_state = _exec_state(records, not_run, untested, bool(conf_units or exec_s))
    merged_facts = _merged_probe_facts(probe_facts, request.data_needs.probe_mode, request.kind)
    p_state = derive_probe_state(request.data_needs.probe_mode, request.kind, merged_facts, probe_state)
    vs = _unit_counts(list(request.units), conf_units, pairs, domain_ev.get("unit_summary"))
    counts = _sum_counts(_non_timeout_results(records))
    vs.update({"tests_ran": counts["tests_ran"], "pass_count": counts["pass_count"],
               "fail_count": counts["fail_count"], "untested_requested": untested})
    csv_paths, csv_done = _collect_csv(records, conf_units)
    # 合并优先级（N6/R2）：腿级 extras 先填，波级 collect_wave 返回值覆盖同名键。
    merged_v = dict(_as_dict(domain_ev.get("verdicts")))
    merged_v.update(adapter_verdicts or {})
    return RunObservation(
        execution_state=exec_state, verdict_summary=vs, probe_state=p_state,
        executed_scripts=exec_s, not_run=not_run, dropped_unloadable=drop,
        verdicts=build_verdicts(pairs, merged_v),
        failed_pairs=[(s, n) for s, n in pairs],
        failing_tests=sorted({n for _, n in pairs}),
        test_counts={"tests_ran": counts["tests_ran"], "pass_count": counts["pass_count"],
                     "fail_count": counts["fail_count"]},
        probe_facts=merged_facts, csv_log_paths=csv_paths, csv_completed_scripts=csv_done,
        domain_evidence=domain_ev, diagnostics=gut_diagnostics(out_blob, err_blob),
        perf=dict(perf_block or {}), plan_echo=dict(plan.effective),
        timing_meta=_timing_rows(plan, records, request.data_needs.probe_mode),
        leg_reports=_leg_report_rows(records), harvest_dir=str(harvest_dir or ""),
        resident_session_reopens=int(resident_session_reopens))


__all__ = [
    "build_observation", "build_verdicts", "derive_probe_state",
    "make_verdict_key", "select_csv_completed",
]
