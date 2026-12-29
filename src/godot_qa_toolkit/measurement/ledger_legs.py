"""SEE-1807 B05a：账本闭环的执行原语与执行账解析（measurement 域内腿封装）。

不读写 `attribution-map.json`、不生成旧整图 JSON；复用 `increment_runner` 的
插桩准备/GUT 执行/Gherkin 增量腿与 `read_probe_facts` 读回公开原语。
非插桩腿经 `gutexec.cold.run_once` 显式传 `mark_current_test=True` 与
`env_extra={"GQT_CSV_READ_LOG": ...}`（`RunRequest.mark_current_test` 缺省 False
完全不动），CSV 日志路径透传给引擎子进程供 `csv_reads` 收割。
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.gutexec.parse import strip_ansi
from godot_qa_toolkit.measurement import increment_runner

__all__ = [
    "LedgerLegRunner",
    "gut_ident_verdict",
    "parse_gut_script_results",
    "ran_test_pairs",
]

_TEST_LINE_RE = re.compile(r"^[*-]\s+(test_\S+)")


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _res(v) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


def _field(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _ev_sets(r: dict) -> tuple:
    ev = _d(r.get("evidence"))
    failing = {_s(x) for x in _l(ev.get("failing"))}
    pairs = {(_s(p[0]), _s(p[1])) for p in _l(ev.get("pairs")) if _pair_len2(p)}
    executed = {_s(x) for x in _l(ev.get("executed"))}
    return failing, pairs, executed


def _pair_len2(p) -> bool:
    return isinstance(p, (list, tuple)) and len(p) == 2


def _not_run_info(r: dict, reason: str) -> dict:
    return {"script": _s(r.get("script")), "shape": reason,
            "detail": _s(r.get("error") or "not run")}


def _no_evidence(executed: set, pairs: set, failing: set) -> bool:
    return not (executed or pairs or failing)


def _timeout_or_launch_reason(r: dict):
    if r.get("error_kind") == "timeout":
        return "timeout"
    if r.get("error") or r.get("rc") is None:
        return "launch_or_rc_missing"
    return None


def _zero_ev_reason(rc: int, failing: set, pairs: set, executed: set):
    if rc != 0 and not failing:
        return "rc_nonzero_no_failing_names"
    if rc == 0 and _no_evidence(executed, pairs, failing):
        return "zero_execution_evidence"
    return None


def _not_run_shape(r: dict, rc: int, failing: set, pairs: set, executed: set):
    early = _timeout_or_launch_reason(r)
    if early is not None:
        return early
    return _zero_ev_reason(rc, failing, pairs, executed)


def _classify_one_result(r: dict) -> tuple:
    name = Path(_s(r.get("script"))).name
    rc_raw = r.get("rc")
    rc = int(rc_raw) if isinstance(rc_raw, (int, float)) else 0
    failing, pairs, executed = _ev_sets(r)
    reason = _not_run_shape(r, rc, failing, pairs, executed)
    if reason == "timeout":
        return ("timeout", name, name)
    if reason is not None:
        return ("not_run", name, _not_run_info(r, reason))
    return ("ran", name, {"rc": rc, "failing": failing,
                          "pairs": pairs, "executed": executed})


def parse_gut_script_results(results) -> dict:
    """逐脚本执行账三分离：`accounts`、`timed_out`、`not_run`、`executed_headers`。"""
    accounts, timed_out, not_run = {}, [], []
    for r in _l(results):
        kind, name, payload = _classify_one_result(_d(r))
        if kind == "timeout":
            timed_out.append(name)
        elif kind == "not_run":
            not_run.append(payload)
        else:
            accounts[name] = payload
    headers: set = set()
    for a in accounts.values():
        headers.update(a["executed"])
    return {"accounts": accounts, "timed_out": sorted(set(timed_out)),
            "not_run": not_run, "executed_headers": sorted(headers)}


def _is_script_header(stripped: str) -> bool:
    return stripped.startswith("res://") and ".gd" in stripped


def _summary_marker(stripped: str) -> bool:
    return "Run Summary" in stripped or stripped.startswith("Totals")


def _pair_on_line(stripped: str, current_script: str):
    m = _TEST_LINE_RE.match(stripped)
    if m and stripped.startswith("*") and current_script:
        return (current_script, m.group(1))
    return None


def _scan_line_for_pair(raw: str, current_script: str) -> tuple:
    stripped = strip_ansi(raw).replace("\r", "").strip()
    if _is_script_header(stripped):
        return stripped, None, False
    if _summary_marker(stripped):
        return current_script, None, True
    return current_script, _pair_on_line(stripped, current_script), False


def ran_test_pairs(gut_output: str) -> list:
    """剥 ANSI 后从 GUT 运行流解析 `(script_res, test_name)` 去重排序列表。"""
    out: set = set()
    current_script = ""
    for raw in _s(gut_output).splitlines():
        current_script, pair, stop = _scan_line_for_pair(raw, current_script)
        if stop:
            break
        if pair is not None:
            out.add(pair)
    return sorted(out)


def _concrete_failed_names(pairs: set) -> set:
    return {n for (s, n) in pairs if s != "*"}


def _failed_with_headers(name: str, sc: str, pairs: set, failing: set) -> bool:
    if (sc, name) in pairs:
        return True
    if ("*", name) in pairs:
        return name not in _concrete_failed_names(pairs)
    return name in failing


def _scoped_failed(sc: str, name: str, acct: dict) -> bool:
    if sc.startswith("res://") and acct["executed"]:
        return _failed_with_headers(name, sc, acct["pairs"], acct["failing"])
    return name in acct["failing"]


def _other_script_not_run(sc: str, acct: dict) -> bool:
    return bool(acct["executed"]) and sc.startswith("res://") and sc not in acct["executed"]


def _verdict_entry(failed: bool, sc: str, prior: dict) -> dict:
    if not failed:
        return {"verdict": "green", "classification": None, "script": sc}
    cls = (prior.get("classification") if prior.get("verdict") == "red" else None) or "new"
    return {"verdict": "red", "classification": cls, "script": sc}


def gut_ident_verdict(ident: str, accounts: dict, prior=None):
    """单方法身份判定；同名碰撞下该物理脚本未执行 → None（继承不改写）。"""
    sc, _, name = _s(ident).partition("::")
    acct = _d(accounts).get(Path(sc).name)
    if acct is None or _other_script_not_run(sc, acct):
        return None
    return _verdict_entry(_scoped_failed(sc, name, acct), sc, _d(prior))


def _candidate_method_idents(results, t2l) -> list:
    out = {_s(k) for k in _d(t2l) if not _s(k).startswith("gherkin://")}
    for r in _l(results):
        for sc, nm in ran_test_pairs(_s(_d(r).get("out"))):
            out.add(f"{sc}::{nm}")
    return sorted(out)


def _build_gut_verdicts(candidates: list, accounts: dict) -> tuple:
    verdicts, ran_idents = {}, []
    for ident in candidates:
        v = gut_ident_verdict(ident, accounts)
        if v is not None:
            verdicts[ident] = v
            ran_idents.append(ident)
    return verdicts, ran_idents


def _exec_paths_for_result(r: dict, acct: dict) -> list:
    out = {_s(sc) for sc in acct["executed"] if _s(sc).startswith("res://")}
    if r.get("script_res"):
        out.add(_s(r["script_res"]))
    return sorted(out)


def _executed_script_paths(results, accounts: dict) -> list:
    out: set = set()
    for r in _l(results):
        b = Path(_s(_d(r).get("script"))).name
        if b in accounts:
            out.update(_exec_paths_for_result(_d(r), accounts[b]))
    return sorted(out)


def _canon_ident(ident: str, req_by_base: dict) -> str:
    sc, sep, nm = _s(ident).partition("::")
    default = sc if sc.startswith("res://") else "res://" + sc
    res_sc = req_by_base.get(Path(sc).name, default)
    return f"{res_sc}::{nm}" if sep else res_sc


def _extra_pair_idents(results, req_by_base: dict) -> set:
    out = set()
    for r in _l(results):
        ev = _d(_d(r).get("evidence"))
        for p in _l(ev.get("pairs")):
            if _pair_len2(p) and _s(p[0]) != "*":
                out.add(_canon_ident(f"{p[0]}::{p[1]}", req_by_base))
    return out


def _lines_map(raw) -> dict:
    return {_s(k): {_s(r): sorted(int(x) for x in _l(ls))
                    for r, ls in _d(v).items()}
            for k, v in _d(raw).items()}


def _default_recipe(gut_dirs) -> dict:
    return {"recipe_hash": canonical_sha256({"ledger_gut_dirs": _l(gut_dirs)})}


def _run_uuid(run_uuid) -> str:
    return _s(run_uuid) if run_uuid else f"ledgern{time.time_ns():x}"


def _template_abs(root: Path, instrument_rels) -> list:
    return [str(root / _s(r).removeprefix("res://")) for r in _l(instrument_rels)]


def _prepare_templates(root: Path, instrument_rels, recipe, gut_dirs) -> dict:
    return increment_runner.prepare_attr_templates(
        root, _template_abs(root, instrument_rels),
        recipe if recipe else _default_recipe(gut_dirs), False)


def _cold_err_text(status, tail) -> "str | None":
    if status in (None, "passed", "failed"):
        return None
    return _s(tail) or _s(status)


def _is_gut_explicit_skip(out: str, rc) -> bool:
    if rc is None or int(rc) != 0:
        return False
    return "[Script skipped]" in strip_ansi(_s(out))


def _should_clear_skip_err(err, kind, out: str, rc) -> bool:
    if err is None or kind is not None:
        return False
    return _is_gut_explicit_skip(out, rc)


def _cold_result_to_entry(s_res: str, r) -> dict:
    status = _field(r, "status")
    rc = _field(r, "rc")
    err = _cold_err_text(status, _field(r, "tail", ""))
    kind = "timeout" if status == "timeout" else None
    out = _s(_field(r, "stdout", "")) + "\n" + _s(_field(r, "stderr", ""))
    if _should_clear_skip_err(err, kind, out, rc):
        # GUT 脚本级显式跳过（如 headless visual 测试）rc=0 正常退出，非拉起失败；
        # 仅认 [Script skipped] 标记，无标记 Nothing was run / 超时 / 非零 rc 仍 fail-loud。
        err = None
    return {"script": Path(s_res).name, "script_res": s_res,
            "rc": rc, "out": out, "error": err,
            "error_kind": kind, "evidence": _field(r, "evidence", {}) or {}}


def _gherkin_failing_and_ok(executions: list) -> tuple:
    failing: set = set()
    all_ok = bool(executions)
    for ex in executions:
        failing.update(_s(x) for x in _l(_d(ex).get("failing_tests")))
        exd = _d(ex)
        if exd.get("rc") != 0 or exd.get("error"):
            all_ok = False
    return failing, all_ok


def _gherkin_verdicts(scenarios: list, failing: set, all_ok: bool) -> dict:
    out = {}
    for ident in scenarios:
        tname = _s(ident).partition("::")[2]
        failed = False if all_ok else (not failing or tname in failing)
        out[ident] = ({"verdict": "green", "classification": None}
                      if not failed else
                      {"verdict": "red", "classification": "new"})
    return out


def _env_extra_for(csv_log_path):
    return {"GQT_CSV_READ_LOG": _s(csv_log_path)} if csv_log_path else None


def _run_cold_uninstrumented(root: Path, script_rels, timeout_s, env_extra, mark_current_test) -> list:
    from godot_qa_toolkit.gutexec import cold as cold_mod
    from godot_qa_toolkit.gutexec.types import RunRequest, Selection

    results: list = []
    for raw in sorted({_s(s) for s in _l(script_rels)}):
        s_res = _res(raw)
        req = RunRequest(
            project_root=_s(root), timeout_s=int(timeout_s),
            selection=Selection(tests_glob=s_res),
            env_extra=(dict(env_extra) if env_extra else None),
            isolation="fresh",
            mark_current_test=bool(mark_current_test),
            label="ledger-noninstrumented")
        results.append(_cold_result_to_entry(s_res, cold_mod.run_once(req)))
    return results


def _gherkin_empty_out() -> dict:
    return {"test_to_lines": {}, "test_to_functions": {}, "verdicts": {},
            "feature_keys": [], "feature_rels": {}, "not_run": [],
            "leg_evidence": None}


def _gh_exec_launched(ex: dict) -> bool:
    e = _d(ex)
    if e.get("error") or e.get("rc") is None:
        return False
    if e.get("rc") == 0:
        return True
    return bool(_l(e.get("failing_tests")))


def _gh_leg_not_run(executions: list, keys: list) -> list:
    exs = [_d(x) for x in _l(executions)]
    if exs and all(_gh_exec_launched(e) for e in exs):
        return []
    return list(keys)


def _gherkin_rels_map(disk: dict, keys: list) -> dict:
    return {_s(k): _s(v[0]) for k, v in _d(disk).items() if k in set(keys)}


def _auto_gut_workers(project_root, script_count: int) -> int:
    """自适应并发批数：小批（<8 脚本）单路；大批取 min(6, 槽池容量, 脚本数)。"""
    if script_count < 8:
        return 1
    from godot_qa_toolkit.gutexec import exec_slot

    pool = int(exec_slot.pool_size(_s(project_root)))
    return max(1, min(6, pool, script_count))


def _round_robin_chunks(items: list, k: int) -> list:
    kk = max(1, int(k))
    return [list(items[i::kk]) for i in range(kk) if items[i::kk]]


def _absorb_rel_map(out: dict, by_rel: dict) -> None:
    slot = out
    for rel, vals in _d(by_rel).items():
        prev = slot.get(_s(rel), ())
        slot[_s(rel)] = sorted(set(prev) | {int(x) for x in _l(vals)})


def _merge_by_rel_map(maps: list) -> dict:
    out: dict = {}
    for m in maps:
        for ident, by_rel in _d(m).items():
            _absorb_rel_map(out.setdefault(_s(ident), {}), by_rel)
    return out


def _merge_str_list_map(maps: list) -> dict:
    out: dict = {}
    for m in maps:
        for k, v in _d(m).items():
            out[_s(k)] = sorted(set(out.get(_s(k), ())) | {_s(x) for x in _l(v)})
    return out


def _ev_probes(e) -> int:
    return int(_d(e).get("probes_fired") or 0)


def _all_vacuous(evs: list) -> bool:
    return all(bool(_d(e).get("vacuous")) for e in evs) if evs else False


def _merge_leg_evidence(evs: list, bundles: int) -> dict:
    return {"bundles": int(bundles),
            "probes_fired": sum(_ev_probes(e) for e in evs),
            "vacuous": _all_vacuous(evs)}


def _exec_and_read_batch(root: Path, dirs: list, batch_names: list, timeout_s: int,
                         templates: dict, run_uuid: str, env_extra) -> tuple:
    results, xdg_homes = increment_runner.execute_rerun_scripts(
        root, dirs, batch_names, timeout_s, templates, False, run_uuid, env_extra=env_extra)
    arm_map = increment_runner.read_probe_facts(
        root, run_uuid, templates, xdg_homes, arm="gut_full")
    return results, arm_map


def _split_pairs(pairs: list) -> tuple:
    return [p[0] for p in pairs], [p[1] for p in pairs]


def _fanout_batch(args: tuple) -> tuple:
    root, dirs, ch, timeout_s, templates, batch_uuid, env_extra = args
    return _exec_and_read_batch(root, dirs, ch, timeout_s, templates, batch_uuid, env_extra)


def _run_gut_batches(root: Path, dirs: list, script_names: list, timeout_s: int,
                     templates: dict, base_uuid: str, env_extra, workers: int) -> tuple:
    chunks = _round_robin_chunks(script_names, workers)
    if len(chunks) <= 1:
        r, m = _exec_and_read_batch(root, dirs, list(script_names), timeout_s,
                                    templates, base_uuid, env_extra)
        return [r], [m]
    from godot_qa_toolkit.gutexec import perf

    tasks = [(root, dirs, ch, timeout_s, templates, f"{base_uuid}_p{i}",
              _batch_env(env_extra, i, True))
             for i, ch in enumerate(chunks)]
    pairs = perf.thread_fanout(_fanout_batch, tasks, len(chunks))
    return _split_pairs(pairs)


def _resolve_workers(workers, root: Path, script_count: int) -> int:
    return int(workers) if workers else _auto_gut_workers(root, script_count)


def _base_csv_log(env_extra) -> str:
    return _s(_d(env_extra).get("GQT_CSV_READ_LOG"))


def _batch_csv_path(base: str, idx: int) -> str:
    p = Path(base)
    suffix = p.suffix or ".jsonl"
    return str(p.with_name(f"{p.stem}.batch{int(idx)}{suffix}"))


def _batch_env(env_extra, idx: int, multi: bool):
    base = _base_csv_log(env_extra)
    if not multi or not base:
        return env_extra
    out = dict(_d(env_extra))
    out["GQT_CSV_READ_LOG"] = _batch_csv_path(base, idx)
    return out


def _batch_csv_log_paths(env_extra, chunk_count: int) -> list:
    base = _base_csv_log(env_extra)
    if not base:
        return []
    if chunk_count <= 1:
        return [base]
    return [_batch_csv_path(base, i) for i in range(chunk_count)]


def _single_csv_list(csv_log_path) -> list:
    return [_s(csv_log_path)] if csv_log_path else []


def _flatten_lists(lists: list) -> list:
    out: list = []
    for sub in lists:
        out.extend(sub)
    return out


def _pluck(maps: list, key: str) -> list:
    return [_d(m).get(key) for m in maps]


def _assemble_gut_facts(results: list, t2l: dict, s2l: dict, pa: dict,
                        templates: dict, maps: list, t0: float,
                        csv_logs: list) -> dict:
    verdicts, ran_idents = _build_gut_verdicts(
        _candidate_method_idents(results, t2l), pa["accounts"])
    return {
        "probe_measured": True, "test_to_lines": t2l, "script_to_lines": s2l,
        "test_to_functions": _merge_str_list_map(_pluck(maps, "test_to_functions")),
        "script_to_functions": _merge_str_list_map(_pluck(maps, "script_to_functions")),
        "verdicts": verdicts, "ran_idents": sorted(ran_idents),
        "executed_scripts": _executed_script_paths(results, pa["accounts"]),
        "not_run": pa["not_run"], "timed_out": pa["timed_out"],
        "leg_evidence": _merge_leg_evidence(_pluck(maps, "leg_evidence"), len(templates)),
        "csv_log_paths": list(csv_logs),
        "arm_exec_s": round(time.monotonic() - t0, 3),
    }


class LedgerLegRunner:
    """默认真实执行原语实现（闭环测试可传入实现同名方法的假 `runner` 替换）。"""

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, *,
                                 gut_dirs=None, run_uuid=None, recipe=None,
                                 env_extra=None, workers=None):
        """插桩 GUT 腿：透传 `env_extra`（如 `GQT_CSV_READ_LOG`）到子进程 env；
        多批并发时各批用独立 `run_uuid` 在独立执行槽中运行（只读共享同一 `templates`），
        各批 `xdg_homes` 由其 `read_probe_facts` 内部 `finally` 统一回收一次，随后合并行/函数/
        执行账/`leg_evidence`。`workers` 显式并发批数；缺省小批（<8 脚本）单路、大批按槽池上限。"""
        root = Path(project_root).resolve()
        dirs = list(gut_dirs or ["res://tests/"])
        names = list(script_names)
        wk = _resolve_workers(workers, root, len(names))
        n_chunks = len(_round_robin_chunks(names, wk))
        uuid_s = _run_uuid(run_uuid)
        t0 = time.monotonic()
        templates = _prepare_templates(root, instrument_rels, recipe, dirs)
        rlists, maps = _run_gut_batches(
            root, dirs, names, int(timeout_s), templates, uuid_s, env_extra, wk)
        results = _flatten_lists(rlists)
        t2l = _merge_by_rel_map(_pluck(maps, "test_to_lines"))
        s2l = _merge_by_rel_map(_pluck(maps, "script_to_lines"))
        csv_logs = _batch_csv_log_paths(env_extra, n_chunks)
        return _assemble_gut_facts(results, t2l, s2l, parse_gut_script_results(results),
                                   templates, maps, t0, csv_logs)

    def measure_gut_uninstrumented(self, project_root, script_rels,
                                   timeout_s, *, csv_log_path=None,
                                   gut_dirs=None, mark_current_test=True):
        """非插桩腿：显式 `mark_current_test=True`（P9），透传 `GQT_CSV_READ_LOG`。"""
        root = Path(project_root).resolve()
        results = _run_cold_uninstrumented(
            root, script_rels, timeout_s, _env_extra_for(csv_log_path),
            mark_current_test)
        pa = parse_gut_script_results(results)
        req_by_base = {Path(_res(s)).name: _res(s) for s in _l(script_rels)}
        cand = {_canon_ident(i, req_by_base) for i in _candidate_method_idents(results, {})}
        cand.update(_extra_pair_idents(results, req_by_base))
        verdicts, ran_idents = _build_gut_verdicts(sorted(cand), pa["accounts"])
        return {
            "probe_measured": False, "test_to_lines": {}, "script_to_lines": {},
            "test_to_functions": {}, "script_to_functions": {},
            "verdicts": verdicts, "ran_idents": ran_idents,
            "executed_scripts": _executed_script_paths(results, pa["accounts"]),
            "not_run": pa["not_run"], "timed_out": pa["timed_out"],
            "leg_evidence": None, "csv_log_paths": _single_csv_list(csv_log_path),
            "arm_exec_s": 0.0,
        }

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, *, run_uuid=None, recipe=None):
        from godot_qa_toolkit.map_facts import features_disk_sha256

        root = Path(project_root).resolve()
        keys = sorted({_s(k) for k in _l(feature_keys)})
        if not keys:
            return _gherkin_empty_out()
        uuid_s = _run_uuid(run_uuid)
        t0 = time.monotonic()
        recipe = recipe if recipe else _default_recipe([])
        templates = (_prepare_templates(root, instrument_rels, recipe, []) if instrument_rels else {})
        fresh, executions, _cmp = increment_runner.run_gherkin_increment_leg(
            root, keys, templates, recipe, False, uuid_s, int(timeout_s))
        fresh = _d(fresh)
        t2l = _lines_map(fresh.get("test_to_lines"))
        scenarios = sorted(set(_l(fresh.get("gherkin_scenarios"))) | set(t2l))
        failing, all_ok = _gherkin_failing_and_ok(_l(executions))
        return {
            "test_to_lines": t2l,
            "test_to_functions": dict(_d(fresh.get("test_to_functions"))),
            "verdicts": _gherkin_verdicts(scenarios, failing, all_ok),
            "feature_keys": keys,
            "feature_rels": _gherkin_rels_map(features_disk_sha256(root), keys),
            "not_run": _gh_leg_not_run(_l(executions), keys),
            "leg_evidence": dict(_d(fresh.get("leg_evidence"))),
            "gh_exec_s": round(time.monotonic() - t0, 3),
        }
