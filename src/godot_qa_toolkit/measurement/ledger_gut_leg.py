"""B06d-1：账本闭环 GUT 腿薄适配 runplan（§SPEC-032/034/035 执行层）。

插桩腿（``GutInstrumentedAdapter``，probe_sink 域适配器）：``prepare_wave`` 一次同步
隔离槽树并写插桩/钩子（R-10：槽内插桩、源树零写入）；每腿一个冷进程精确脚本批
（``-gdir= -gtest=``，§SPEC-028 原语——一进程一批，进程数==批数）；``collect_wave``
一次读回探针 facts 并把 ``durations`` 并入（R-5，修 G-23）。非插桩腿经 runplan 冷通道
（``test_mark`` 钩子）按并发宽切精确批，不再逐脚本串行（修 G-15/G-16）。

信息流纪律：facts 以 ``res://`` 全路径为键、只从结构化证据与未截断完整输出组装
（R-1/R-2，修 G-26）；未确认跑成（超时/拉起失败/零执行证据）计入 ``not_run``（R-7）；
CSV 日志路径由 runplan 执行计划按腿绑定并写入该腿 env（R-6）。
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from pathlib import Path

from godot_qa_toolkit.gutexec.parse import strip_ansi
from godot_qa_toolkit.gutexec.types import RunRequest
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunSpec, execute_run,
)

__all__ = [
    "GutInstrumentedAdapter",
    "assemble_gut_facts",
    "batch_env",
    "run_instrumented",
    "run_uninstrumented",
]


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _as_res(v: str) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


def _default_uuid() -> str:
    return f"lgg{time.time_ns():x}"


def _instrument_texts(templates: dict, run_uuid: str) -> tuple:
    from godot_qa_toolkit.measurement import increment_runner as ir
    from godot_qa_toolkit.measurement import prepcache

    started: dict = {}
    instrumented: dict = {}
    for rel, item in _d(templates).items():
        if "template" not in _d(item):
            continue
        inst = _d(item)["template"].replace(prepcache.SINK_UUID_PLACEHOLDER, run_uuid)
        started[_d(item)["abs"]] = _d(item)["src"]
        instrumented[_d(item)["abs"]] = inst
    return started, instrumented


def _slot_stage_maps(slot_root: Path, root: Path, started: dict, instrumented: dict) -> tuple:
    from godot_qa_toolkit.measurement import increment_runner as ir

    return ir._map_slot_stages(slot_root, root, started, instrumented)


def _clean_xdg_dirs(xdgs: list) -> None:
    """探针读回成功合并事实后清理各批一次性 XDG 目录（中断未走到此处则留给续跑读回）。"""
    for x in list(xdgs or []):
        p = Path(x)
        if p.is_dir():
            shutil.rmtree(p)


def _put_texts(mapping: dict) -> None:
    for p, text in _d(mapping).items():
        Path(p).write_text(text, encoding="utf-8")


def _read_durations(root: Path, run_uuid: str) -> dict:
    p = Path(root) / ".qa-cache" / "attr-durations-latest.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    runs = _d(_d(doc).get("runs"))
    return dict(_d(_d(runs).get(str(run_uuid))).get("durations") or {})


def batch_env(env_extra, leg_env, xdg: str, home: str, tmpdir: str) -> dict:
    """批进程 env 组装（R-12 白名单）：隔离基底（XDG/HOME/TMPDIR 一次性）在前，
    调用方声明性 ``env_extra`` 覆盖其后；计划按腿绑定的 ``GQT_CSV_READ_LOG``
    最后覆盖——绝不透传任意父环境。公开纯函数（单测与真机共用）。"""
    env = dict(env_extra or {})
    env.update({"XDG_DATA_HOME": xdg, "HOME": home, "TMPDIR": tmpdir})
    csv = _s(_d(leg_env).get("GQT_CSV_READ_LOG"))
    if csv:
        env["GQT_CSV_READ_LOG"] = csv
    return env


def _adapter_cfg(root, gut_dirs, instrument_rels, recipe, run_uuid, env_extra) -> tuple:
    """适配器构造参数归一（默认值单点，Q6：__init__ cc 降到 ≤7 以下）。"""
    return (Path(root).resolve(),
            _as_str_list(gut_dirs, ["res://tests/"]),
            _as_str_list(instrument_rels, []),
            dict(recipe) if recipe else {},
            str(run_uuid or _default_uuid()),
            dict(env_extra or {}))


def _as_str_list(v, default: list) -> list:
    return [str(x) for x in (v if v is not None else default)]


class GutInstrumentedAdapter:
    """probe_sink 域适配器：一次建账/续新内一次插桩、一槽（幂等不随波重做），每腿一个冷进程精确批。

    ``slot_executor(slot_root, units, timeout_s, leg_env, leg_id)`` 为测试注入缝
    （默认真实实现）；``leg_env`` 来自执行计划的按腿绑定（含 ``GQT_CSV_READ_LOG``）。
    ``no_timeout=True`` 时不施加墙钟超时，挂死按进展判定（``progress_spawn``）。
    """

    def __init__(self, root, gut_dirs, instrument_rels, recipe, run_uuid,
                 env_extra=None, slot_executor=None, xdg_factory=None,
                 *, no_timeout: bool = False, stall_s: float = 60.0,
                 templates: dict | None = None):
        cfg = _adapter_cfg(root, gut_dirs, instrument_rels, recipe, run_uuid, env_extra)
        (self._root, self._dirs, self._rels, self._recipe, self._uuid,
         self._env_extra) = cfg
        self._slot_executor = slot_executor
        self._xdg_factory = xdg_factory
        self._shared_templates = templates
        self._no_timeout = bool(no_timeout)
        self._stall_s = float(stall_s)
        self.prep_s = 0.0
        self._prepared = False
        self._leg_xdg: dict = {}
        self._templates: dict = {}
        self._cm = None
        self._slot_root = ""
        self._slot_started: dict = {}
        self._backup = None
        self._hook_relpaths: tuple = ()
        self._xdg: list[str] = []
        self.leg_walls: dict = {}
        self.leg_sizes: dict = {}

    def prepare_wave(self, request, plan) -> dict:
        import time as _time

        if self._prepared:
            return {}
        t0 = _time.monotonic()
        from godot_qa_toolkit.gutexec import exec_slot
        from godot_qa_toolkit.measurement import increment_runner as ir
        from godot_qa_toolkit.measurement.backup import (
            _recover_stale_backups, require_clean_stage_face)

        if self._shared_templates is not None:
            self._templates = self._shared_templates
        else:
            abs_targets = [str(self._root / r.removeprefix("res://")) for r in self._rels]
            self._templates = ir.prepare_attr_templates(
                self._root, abs_targets, self._recipe, False)
        started, instrumented = _instrument_texts(self._templates, self._uuid)
        hook_files = ir._rerun_hook_files(self._uuid, False)
        self._hook_relpaths = tuple(rel for rel, _t in hook_files)
        recovered = _recover_stale_backups(self._root)
        require_clean_stage_face(self._root, recovered=recovered,
                                 rewrite_face=started.keys(),
                                 hook_relpaths=self._hook_relpaths)
        self._cm = exec_slot.acquire_exec_slot(str(self._root), group="ledger-u2-gut")
        try:
            slot = self._cm.__enter__()
            self._slot_root = str(Path(slot.root).resolve())
            exec_slot.sync_slot_tree(str(self._root), self._slot_root)
            # 槽内回收上次进程被 SIGKILL 遗留的陈旧备份（槽已被本租约独占）
            _recover_stale_backups(Path(self._slot_root))
            s_started, s_inst = _slot_stage_maps(Path(self._slot_root), self._root,
                                                 started, instrumented)
            self._slot_started = s_started
            self._backup = ir._increment_backup_stage(
                Path(self._slot_root), s_started, hook_files, self._uuid)
            _put_texts(s_inst)
            for rel, text in hook_files:
                hp = Path(self._slot_root) / rel
                hp.parent.mkdir(parents=True, exist_ok=True)
                hp.write_text(text, encoding="utf-8")
        except BaseException:
            self._teardown_slot()
            raise
        self._prepared = True
        self.prep_s = round(_time.monotonic() - t0, 3)
        return {}

    def _register_xdg(self, leg_id: str = "") -> str:
        if self._xdg_factory is not None:
            xdg = str(self._xdg_factory())
        else:
            xdg = tempfile.mkdtemp(prefix=f"gqt-lgg-{self._uuid[:8]}-")
        self._xdg.append(xdg)
        if leg_id:
            self._leg_xdg[str(leg_id)] = xdg
        return xdg

    def dump_leg_state(self, leg) -> dict:
        key = str(getattr(leg, "leg_id", ""))
        return {"xdg": [self._leg_xdg[key]] if key in self._leg_xdg else []}

    def load_leg_state(self, leg, state: dict) -> None:
        for x in [str(v) for v in _l(_d(state).get("xdg")) if v]:
            if x not in self._xdg:
                self._xdg.append(x)

    def run_leg(self, request, leg, wave, timeout_s):
        leg_id = _s(getattr(leg, "leg_id", ""))
        self.leg_sizes[leg_id] = len([str(u) for u in getattr(leg, "units", ()) or ()])
        t0 = time.monotonic()
        try:
            return self._run_leg_timed(leg, wave, timeout_s, leg_id)
        finally:
            self.leg_walls[leg_id] = round(time.monotonic() - t0, 4)

    def _run_leg_timed(self, leg, wave, timeout_s, leg_id: str):
        leg_env = _d(_d(wave).get("leg_env")).get(leg_id, {})
        units = [str(u) for u in getattr(leg, "units", ()) or ()]
        xdg = self._register_xdg(leg_id)
        if self._slot_executor is not None:
            return self._slot_executor(self._slot_root, units, int(timeout_s),
                                       dict(leg_env), leg_id)
        t_req = int(self._stall_s) if self._no_timeout else int(timeout_s)
        return self._exec_batch(units, t_req, _d(leg_env), leg_id, xdg)

    def _exec_batch(self, units: list, timeout_s: int, leg_env: dict, leg_id: str,
                    xdg: str):
        from godot_qa_toolkit.gutexec import cold as cold_mod
        from godot_qa_toolkit.measurement import increment_runner as ir
        from godot_qa_toolkit.measurement.renew_runtime import progress_spawn
        home = tempfile.mkdtemp(prefix="gqt-lgg-home-")
        tmp = tempfile.mkdtemp(prefix="gqt-lgg-tmp-")
        env = batch_env(self._env_extra, leg_env, xdg, home, tmp)
        try:
            spawn = progress_spawn(self._stall_s) if self._no_timeout else None
            req = RunRequest(project_root=self._slot_root, timeout_s=int(timeout_s),
                             env_extra=env, spawn=spawn,
                             pre_run_hook_res="res://" + ir._PRE_HOOK_RELPATH,
                             label=leg_id)
            return cold_mod.run_script_batch(req, units)
        finally:
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)

    def collect_wave(self, request, wave, results) -> dict:
        from godot_qa_toolkit.measurement import increment_runner as ir

        try:
            probe = ir.read_probe_facts(str(self._root), self._uuid,
                                        self._templates, list(self._xdg),
                                        arm="gut_full")
            de = dict(_d(probe), durations=_read_durations(self._root, self._uuid))
            _clean_xdg_dirs(self._xdg)
            self._xdg = []
            return {"domain_evidence": de}
        finally:
            self._teardown_slot()

    def teardown(self) -> None:
        self._teardown_slot()

    def _teardown_slot(self) -> None:
        from godot_qa_toolkit.measurement.shadowio import force_rmtree

        try:
            for spath, src in _d(self._slot_started).items():
                Path(spath).write_text(src, encoding="utf-8")
            for rel in self._hook_relpaths:
                (Path(self._slot_root) / rel).unlink(missing_ok=True)
            if self._backup is not None:
                force_rmtree(Path(self._backup), "ledger u2 gut backup")
        finally:
            self._slot_started = {}
            self._backup = None
            if self._cm is not None:
                self._cm.__exit__(None, None, None)
                self._cm = None


def _verdict_entry(ident: str, failed_names: set) -> dict:
    sc, _, name = ident.partition("::")
    if name not in failed_names:
        return {"verdict": "green", "classification": None, "script": sc}
    return {"verdict": "red", "classification": "new", "script": sc}


_TEST_LINE_RE = re.compile(r"^[*-]\s+(test_\S+)")


def _scan_output_lines(stdout: str):
    """剥 ANSI 逐行产出 ``(当前脚本头或 "", 行内容)``，Run Summary 处截断。"""
    current = ""
    for raw in (stdout or "").splitlines():
        stripped = strip_ansi(raw).replace("\r", "").strip()
        if stripped.startswith("res://") and ".gd" in stripped:
            current = stripped
        elif "Run Summary" in stripped or stripped.startswith("Totals"):
            return
        yield current, stripped


def _leg_finished(stdout: str, status: str) -> bool:
    """腿正常收尾：status 落在终态且输出到达 Run Summary（截断/超时/拉起
    失败的腿输出不完整，跳过标记不可信）。"""
    if status not in ("passed", "failed"):
        return False
    for raw in (stdout or "").splitlines():
        s = strip_ansi(raw).replace("\r", "").strip()
        if "Run Summary" in s or s.startswith("Totals"):
            return True
    return False


def _script_ran_sections(stdout: str, finished: bool) -> dict:
    """逐脚本段判定是否有实际执行内容：测试行（``*``/``-`` test_）或显式
    ``[Script skipped]``（仅腿正常收尾时豁免——跳过与否按脚本自己的段落
    判定，不因同批其他脚本失败连坐；超时/拉起失败/输出未收尾的腿不豁免）。"""
    ran: dict = {}
    for current, stripped in _scan_output_lines(stdout):
        if not current:
            continue
        ran.setdefault(current, False)
        if _TEST_LINE_RE.match(stripped) or (
                "[Script skipped]" in stripped and finished):
            ran[current] = True
    return ran


def _section_test_idents(stdout: str) -> set:
    """完整输出里出现过的 ``(script_res, test_name)`` 执行身份（绿候选来源，
    R-2：只在未截断完整输出上扫描）。"""
    out: set = set()
    for current, stripped in _scan_output_lines(stdout):
        m = _TEST_LINE_RE.match(stripped)
        if m and current:
            out.add((current, m.group(1)))
    return out


def _merge_not_run(obs, requested) -> list:
    out = _obs_not_run_entries(obs)
    seen = {e["script"] for e in out}
    ran_map = _leg_ran_maps(obs)
    dropped = set(_l(getattr(obs, "dropped_unloadable", ()) or ()))
    out.extend(_zero_evidence_entries(ran_map, requested, seen, dropped))
    return out


def _obs_not_run_entries(obs) -> list:
    out: list = []
    for n in _l(getattr(obs, "not_run", ()) or ()):
        entry = _d(n)
        unit = _s(entry.get("unit"))
        out.append({"script": unit, "shape": _s(entry.get("reason")),
                    "detail": _s(entry.get("reason"))})
    return out


def _leg_ran_maps(obs) -> dict:
    ran: dict = {}
    for rep in _l(getattr(obs, "leg_reports", ()) or ()):
        stdout = _s(_d(rep).get("stdout"))
        finished = _leg_finished(stdout, _s(_d(rep).get("status")))
        ran.update(_script_ran_sections(stdout, finished))
    return ran


def _zero_evidence_entries(ran_map: dict, requested, seen: set, dropped: set) -> list:
    out: list = []
    for u in _l(requested):
        unit = _s(u)
        if unit in seen or unit in dropped or ran_map.get(unit):
            continue
        out.append({"script": unit, "shape": "zero_execution_evidence",
                    "detail": "script header without test content or skip marker"})
    return out


def _failed_name_index(pairs: list) -> set:
    concrete = {n for s, n in pairs if s != "*"}
    # 通配失败对（"*", name）：无具体同名失败时适用全部脚本（与旧账同语义）
    wildcard = {n for s, n in pairs if s == "*" and n not in concrete}
    return concrete | wildcard


def _timed_out_units(obs) -> list:
    return sorted({_s(_d(n).get("unit")) for n in _l(getattr(obs, "not_run", ()) or ())
                   if _s(_d(n).get("reason")) in ("timeout", "timed_out")})


def _skip_mark_and_test_lines(stdout: str, finished: bool) -> tuple[set, set]:
    """单腿输出：返回 ``(有跳过标记的脚本集, 有测试行的脚本集)``。"""
    marks: set = set()
    tests: set = set()
    for current, stripped in _scan_output_lines(stdout):
        if not current:
            continue
        if _TEST_LINE_RE.match(stripped):
            tests.add(current)
        elif "[Script skipped]" in stripped and finished:
            marks.add(current)
    return marks, tests


def _skipped_script_sections(obs) -> list:
    """本轮整脚本被显式跳过的脚本集（`res://` 全路径，排序）：脚本段含
    ``[Script skipped]`` 且腿正常收尾、且段内零测试行（无测试身份产出）——
    与「单个测试跳过但仍有测试行」区分（后者段内有测试行，不在此集）。"""
    skipped: set = set()
    for rep in _l(getattr(obs, "leg_reports", ()) or ()):
        stdout = _s(_d(rep).get("stdout"))
        marks, tests = _skip_mark_and_test_lines(
            stdout, _leg_finished(stdout, _s(_d(rep).get("status"))))
        skipped |= (marks - tests)
    return sorted(skipped)


def _leg_ran_idents(obs) -> set:
    idents: set = set()
    for rep in _l(getattr(obs, "leg_reports", ()) or ()):
        idents |= {f"{s}::{n}" for s, n in
                   _section_test_idents(_s(_d(rep).get("stdout")))}
    return idents


def _facts_verdicts(obs, t2l: dict) -> dict:
    pairs = [(_s(s), _s(n)) for s, n in (_l(getattr(obs, "failed_pairs", ()) or ()))]
    failed_names = _failed_name_index(pairs)
    idents = sorted(set(t2l) | {f"{s}::{n}" for s, n in pairs if s != "*"}
                    | _leg_ran_idents(obs))
    return {i: _verdict_entry(i, failed_names) for i in idents}


def _facts_executed(obs, not_run: list) -> list:
    nr = {_s(e.get("script")) for e in not_run}
    headers = {_s(x) for x in _l(getattr(obs, "executed_scripts", ()) or ())}
    return sorted(headers - nr)


def assemble_gut_facts(obs, *, requested=(), probe_measured: bool,
                       arm_exec_s: float = 0.0) -> dict:
    """RunObservation + 探针读回 → 账本 facts（R-1/R-2/R-7，res:// 全路径键）。"""
    de = _d(getattr(obs, "domain_evidence", {}))
    t2l = _d(de.get("test_to_lines"))
    verdicts = _facts_verdicts(obs, t2l)
    not_run = _merge_not_run(obs, requested)
    timed_out = _timed_out_units(obs)
    return {
        "probe_measured": probe_measured,
        "test_to_lines": t2l,
        "script_to_lines": _d(de.get("script_to_lines")),
        "test_to_functions": _d(de.get("test_to_functions")),
        "script_to_functions": _d(de.get("script_to_functions")),
        "verdicts": verdicts,
        "ran_idents": sorted(verdicts),
        "executed_scripts": _facts_executed(obs, not_run),
        "skipped_scripts": _skipped_script_sections(obs),
        "not_run": not_run,
        "timed_out": timed_out,
        "leg_evidence": _d(de.get("leg_evidence")),
        "csv_log_paths": [_s(x) for x in _l(getattr(obs, "csv_log_paths", ()) or ())],
        "csv_completed_scripts": [_s(x) for x in _l(getattr(obs, "csv_completed_scripts", ()) or ())],
        "csv_missing_paths": [_s(x) for x in _l(de.get("csv_missing_paths"))],
        "durations": _d(de.get("durations")),
        "parallelism": int(_d(getattr(obs, "plan_echo", {})).get("parallelism", 1) or 1),
        "arm_exec_s": round(float(arm_exec_s), 3),
    }


def run_instrumented(project_root, instrument_rels, script_names, timeout_s, *,
                     gut_dirs=None, run_uuid=None, recipe=None, env_extra=None,
                     shard_width=None, num_batches=None, slot_executor=None,
                     xdg_factory=None, machine_snapshot=None,
                     renew_budget_s=None, no_timeout=False, stall_s=60.0,
                     templates=None, leg_checkpoint=None,
                     explicit_batch_sizes=None,
                     measured_params=None) -> dict:
    """插桩 GUT 腿：runplan 一次插桩一槽、每腿一冷进程精确批；返回账本 facts。"""
    root = str(Path(project_root).resolve())
    units = tuple(_as_res(s) for s in _l(script_names))
    csv_base = _s(_d(env_extra).get("GQT_CSV_READ_LOG"))
    spec = RunSpec(kind=RunKind.GUT_PROBE, units=units,
                   data_needs=DataNeeds(probe_mode="attr",
                                        need_csv_reads=bool(csv_base)),
                   project_root=root, gut_dirs=tuple(str(d) for d in (gut_dirs or ())))
    opts = _cold_opts(shard_width, num_batches)
    if explicit_batch_sizes:
        opts.explicit_batch_sizes = tuple(int(x) for x in explicit_batch_sizes)
    if measured_params:
        opts.measured_params = dict(measured_params)
    adapter = GutInstrumentedAdapter(root, gut_dirs, instrument_rels, recipe,
                                     run_uuid or _default_uuid(), env_extra,
                                     slot_executor=slot_executor,
                                     xdg_factory=xdg_factory,
                                     no_timeout=no_timeout, stall_s=stall_s,
                                     templates=templates)
    t0 = time.monotonic()
    try:
        obs = execute_run(spec, opts, timeout_s=(None if no_timeout else int(timeout_s)),
                          project_root=root,
                          machine_snapshot=machine_snapshot,
                          renew_budget_s=renew_budget_s,
                          adapters=RunAdapters(probe_sink=adapter),
                          leg_checkpoint=leg_checkpoint)
    except BaseException:
        adapter.teardown()
        raise
    facts = assemble_gut_facts(obs, requested=units, probe_measured=True,
                               arm_exec_s=time.monotonic() - t0)
    facts["prep_s"] = adapter.prep_s
    facts["leg_walls"] = dict(adapter.leg_walls)
    facts["leg_sizes"] = dict(adapter.leg_sizes)
    return facts


def _cold_opts(shard_width, num_batches) -> RunOptions:
    mc = _int_or_none(shard_width) if num_batches else None
    return RunOptions(channel="cold", parallelism=_int_or_none(shard_width),
                      num_batches=_int_or_none(num_batches), measured_perf_cap=mc)


def _int_or_none(v):
    return max(1, int(v)) if v else None


def run_uninstrumented(project_root, script_rels, timeout_s, *, csv_log_path=None,
                       gut_dirs=None, mark_current_test=True, shard_width=None,
                       cold_batch_runner=None, machine_snapshot=None,
                       renew_budget_s=None, no_timeout=False, stall_s=60.0,
                       leg_checkpoint=None) -> dict:
    """非插桩 GUT 腿：runplan 冷通道精确批（test_mark 钩子），不再逐脚本串行。"""
    from godot_qa_toolkit.measurement.renew_runtime import progress_spawn

    root = str(Path(project_root).resolve())
    units = tuple(_as_res(s) for s in _l(script_rels))
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units,
                   hook_intents=("test_mark",) if mark_current_test else (),
                   data_needs=DataNeeds(probe_mode="none",
                                        need_csv_reads=bool(csv_log_path)),
                   project_root=root, gut_dirs=tuple(str(d) for d in (gut_dirs or ())))
    opts = RunOptions(channel="cold", parallelism=_int_or_none(shard_width))
    t0 = time.monotonic()
    obs = execute_run(spec, opts,
                      timeout_s=(None if no_timeout else int(timeout_s)),
                      project_root=root,
                      machine_snapshot=machine_snapshot,
                      renew_budget_s=renew_budget_s,
                      adapters=RunAdapters(
                          cold_batch_runner=cold_batch_runner,
                          spawn=(progress_spawn(stall_s) if no_timeout else None)),
                      leg_checkpoint=leg_checkpoint)
    return assemble_gut_facts(obs, requested=units, probe_measured=False,
                              arm_exec_s=time.monotonic() - t0)
