"""B06d-1：账本闭环 Gherkin 腿薄适配 runplan（§SPEC-033/034 执行层）。

编排：``gherkin_suite`` 域适配器每腿**恰一个 feature**，经公开入口
``increment_runner.run_gherkin_increment_leg`` 按批执行（私有 suite 全部场景一个进程
=一进程一批；并发宽由 ``gherkin_shards`` 经 runplan 计划控制）。一腿一 feature 使失败
判定结构化精确：该腿执行账里的失败名必然属于该 feature（R-8/G-24——不同 feature 同名
``test_name`` 一红一绿互不误伤），无执行证据的 feature 进 ``not_run`` 不再一律判红；
红 feature 的不插桩对照（``_cmp``）不再丢弃，进领域证据（R-8）。
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunSpec, execute_run,
)

__all__ = [
    "GherkinFeatureLegAdapter",
    "GherkinBatchSuiteAdapter",
    "build_gherkin_leg_verdicts",
    "run_gherkin_legs",
]


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _default_recipe() -> dict:
    return {"recipe_hash": canonical_sha256({"ledger_gherkin_dirs": []})}


def _gh_exec_launched(ex: dict) -> bool:
    e = _d(ex)
    if e.get("error") or e.get("rc") is None:
        return False
    if e.get("rc") == 0:
        return True
    return bool(_l(e.get("failing_tests")))


def build_gherkin_leg_verdicts(feature_records: list) -> tuple:
    """单 feature 腿记录 → ``(verdicts, not_run_idents)`` 精确判定（R-8/G-24）。

    ``feature_records`` 每项：``{"key", "scenarios"（gherkin:// 全身份列表）,
    "failing"（该 feature 执行账失败名集）, "launched"（是否确认拉起执行）}``。
    未拉起 feature 的身份全部进 ``not_run``（不判红）；拉起 feature 的身份按
    失败名精确判红/绿——一腿一 feature 结构上排除跨 feature 同名误伤。
    """
    verdicts: dict = {}
    not_run: list = []
    for rec in _l(feature_records):
        v, nr = _one_feature_verdicts(rec)
        verdicts.update(v)
        not_run.extend(nr)
    return verdicts, sorted(set(not_run))


def _one_feature_verdicts(rec: dict) -> tuple:
    key = _s(_d(rec).get("key"))
    scenarios = [_s(i) for i in _l(_d(rec).get("scenarios"))]
    if not _d(rec).get("launched"):
        return {}, (scenarios or [f"gherkin://feature/{key}"])
    return _scenario_verdicts(key, scenarios, rec), []


def _scenario_verdicts(key: str, scenarios: list, rec: dict) -> dict:
    failing = {_s(n) for n in _l(_d(rec).get("failing"))}
    script = f"test_{key}.gd"

    def _entry(ident: str) -> dict:
        red = ident.partition("::")[2] in failing
        return {"verdict": "red" if red else "green",
                "classification": "new" if red else None, "script": script}

    return {ident: _entry(ident) for ident in scenarios}


class GherkinFeatureLegAdapter:
    """gherkin_suite 域适配器：每腿恰一个 feature，经公开增量腿入口按批执行。

    ``leg_executor(root, key, templates, recipe, timeout_s, leg_id)`` 为测试注入缝
    （默认 ``increment_runner.run_gherkin_increment_leg`` 单 feature 调用）。
    """

    def __init__(self, root, instrument_rels, recipe, run_uuid, leg_executor=None):
        self._root = str(Path(root).resolve())
        self._rels = [str(x) for x in (instrument_rels or [])]
        self._recipe = recipe if recipe else _default_recipe()
        self._uuid = str(run_uuid)
        self._leg_executor = leg_executor
        self._templates: dict = {}
        self.leg_sizes: dict = {}

    def prepare_wave(self, request, plan) -> dict:
        from godot_qa_toolkit.measurement import increment_runner as ir

        if self._rels:
            abs_targets = [str(Path(self._root) / r.removeprefix("res://"))
                           for r in self._rels]
            self._templates = ir.prepare_attr_templates(
                Path(self._root), abs_targets, self._recipe, False)
        return {}

    def run_leg(self, request, leg, wave, timeout_s):
        key = str(leg.units[0])
        leg_id = _s(getattr(leg, "leg_id", ""))
        self.leg_sizes[leg_id] = len(_l(getattr(leg, "units", ())))
        fresh, executions, comparison = self._executor(key, int(timeout_s), leg_id)
        # R5：缝契约是每腿恰一个 feature——计划把多个 feature 切进同一腿时，
        # 未执行单元如实进 not_run（零执行证据），绝不静默丢。
        skipped = [str(u) for u in _l(getattr(leg, "units", ()))[1:]]
        wave.setdefault("gherkin_legs", {})[leg_id] = {
            "key": key, "fresh": _d(fresh), "executions": _l(executions),
            "comparison": _d(comparison) if _d(comparison) else None,
            "skipped_units": skipped}
        return _leg_result(key, _l(executions))

    def _executor(self, key: str, timeout_s: int, leg_id: str):
        if self._leg_executor is not None:
            return self._leg_executor(self._root, key, self._templates,
                                      self._recipe, timeout_s, leg_id)
        from godot_qa_toolkit.measurement import increment_runner as ir

        return ir.run_gherkin_increment_leg(
            Path(self._root), [key], self._templates, self._recipe, False,
            f"{self._uuid}_{leg_id}", int(timeout_s))

    def collect_wave(self, request, wave, results) -> dict:
        recs = _d(_d(wave).get("gherkin_legs"))
        merged = _merge_leg_records(_d(recs).values())
        verdicts, not_run = build_gherkin_leg_verdicts(merged["feature_records"])
        de: dict = {"test_to_lines": merged["t2l"], "test_to_functions": merged["t2f"],
                    "not_run": not_run, "durations": merged["durations"],
                    "leg_evidence": {"probes_fired": merged["probes"],
                                     "vacuous": merged["vacuous"],
                                     "bundles": len(_d(recs))}}
        if merged["comparisons"]:
            de["intolerant_comparison"] = merged["comparisons"]
        return {"domain_evidence": de, "verdicts": verdicts}


def _feature_of(ident: str) -> str:
    s = _s(ident)
    if s.startswith("gherkin://feature/"):
        return s.removeprefix("gherkin://feature/").partition("::")[0]
    return ""


def _merge_leg_records(recs) -> dict:
    acc = {"t2l": {}, "t2f": {}, "durations": {}, "probes": 0, "vacuous": True,
           "feature_records": [], "comparisons": {}}
    for rec in recs:
        _merge_one_leg(rec, acc)
    return acc


def _leg_outcome(executions: list) -> tuple:
    failing: set = set()
    for ex in executions:
        failing.update(_s(x) for x in _l(_d(ex).get("failing_tests")))
    launched = bool(executions) and all(_gh_exec_launched(_d(ex)) for ex in executions)
    return sorted(failing), launched


def _merge_one_leg(rec: dict, acc: dict) -> None:
    fresh = _d(_d(rec).get("fresh"))
    own_t2l = _d(fresh.get("test_to_lines"))
    acc["t2l"].update(own_t2l)
    acc["t2f"].update(_d(fresh.get("test_to_functions")))
    acc["durations"].update(_d(fresh.get("durations")))
    ev = _d(fresh.get("leg_evidence"))
    acc["probes"] += int(ev.get("probes_fired") or 0)
    acc["vacuous"] = acc["vacuous"] and bool(ev.get("vacuous"))
    failing, launched = _leg_outcome(_l(_d(rec).get("executions")))
    scenarios = sorted(set(own_t2l)
                       | {_s(x) for x in _l(fresh.get("gherkin_scenarios"))})
    acc["feature_records"].append({"key": _s(_d(rec).get("key")),
                                   "scenarios": scenarios,
                                   "failing": failing, "launched": launched})
    # R5：测试缝每腿只跑一个 feature，同腿其余计划单元零执行证据 → not_run
    for sk in _l(_d(rec).get("skipped_units")):
        acc["feature_records"].append({"key": _s(sk), "scenarios": [],
                                       "failing": [], "launched": False})
    if _d(rec).get("comparison"):
        # 对照结果已按 feature key 键控，直接并入领域证据不再重包。
        acc["comparisons"].update(_d(_d(rec).get("comparison")))


def _leg_status(executions: list) -> tuple:
    launched = bool(executions) and all(_gh_exec_launched(_d(ex)) for ex in executions)
    if not launched:
        return "run_error", None
    rc = _d(executions[0]).get("rc")
    has_failure = any(_d(ex).get("failing_tests") or _d(ex).get("rc") not in (0, None)
                      for ex in executions)
    return ("failed" if has_failure else "passed"), rc


def _leg_result(key: str, executions: list) -> dict:
    status, rc = _leg_status(executions)
    failing: set = set()
    executed: set = set()
    for ex in executions:
        failing.update(_s(x) for x in _l(_d(ex).get("failing_tests")))
        executed.update(_s(x) for x in _l(_d(ex).get("executed_scripts")))
    return {"status": status, "rc": rc, "tail": "",
            "executed_scripts": sorted(executed), "failing_tests": sorted(failing),
            "gherkin_key": key}


class GherkinBatchSuiteAdapter:
    """默认真实 Gherkin 腿：一次套件编译、一次插桩与槽准备（不逐 feature 重做）。

    全部选中 feature 一次编译进槽内私有套件目录，槽内一次性写插桩文本与 ATTR
    钩子、跑一次 validator 预检（Godot 一次）与纯 Python 重锚 `replay_check`；
    之后按 runplan 批次并发跑 `-gdir` 套件或 `-gtest` 精确脚本批（每批一个冷进程、
    槽内文件只读不改），判定统一走 `build_gherkin_leg_verdicts` 单源。套件目录
    位于槽内并在 teardown 回收——主根不产生、不残留 `.gqt-run-*`。
    """

    def __init__(self, root, instrument_rels, recipe, run_uuid, *,
                 no_timeout: bool = False, stall_s: float = 60.0,
                 templates: dict | None = None):
        self._root = str(Path(root).resolve())
        self._rels = [str(x) for x in (instrument_rels or [])]
        self._recipe = recipe if recipe else _default_recipe()
        self._uuid = str(run_uuid)
        self._no_timeout = bool(no_timeout)
        self._stall_s = float(stall_s)
        self._shared_templates = templates
        self._templates: dict = {}
        self._prepared = False
        self.prep_s = 0.0
        self._cm = None
        self._slot_root = ""
        self._backup = None
        self._slot_started: dict = {}
        self._hook_relpaths: tuple = ()
        self._suite_dir: Path | None = None
        self._key_script: dict = {}
        self._key_scenarios: dict = {}
        self._scenario_of_test: dict = {}
        self._leg_ran: dict = {}
        self._leg_failures: dict = {}
        self._leg_rc: dict = {}
        self._leg_xdg: dict = {}
        self._leg_csv: dict = {}
        self.csv_missing_paths: list = []
        self._csv_completed_features: set = set()
        self.csv_log_paths: list = []
        self.batch_source: str = ""
        self._xdg: list[str] = []
        self.leg_walls: dict = {}
        self.leg_sizes: dict = {}

    def _templates_once(self) -> dict:
        from godot_qa_toolkit.measurement import increment_runner as ir

        if self._shared_templates is not None:
            return self._shared_templates
        abs_targets = [str(Path(self._root) / r.removeprefix("res://")) for r in self._rels]
        return ir.prepare_attr_templates(self._root, abs_targets, self._recipe, False)

    def prepare_wave(self, request, plan) -> dict:
        if self._prepared:
            return {}
        t0 = time.monotonic()
        from godot_qa_toolkit.gutexec import exec_slot
        from godot_qa_toolkit.gherkin import addon as gh_addon
        from godot_qa_toolkit.measurement import increment_runner as ir
        from godot_qa_toolkit.measurement.backup import require_clean_stage_face

        keys = sorted({str(u) for u in _l(getattr(request, "units", ()))})
        self._keys = keys
        gh_addon.compile_preflight(self._root)
        self._templates = self._templates_once()
        started, inst, hook_files = ir._gherkin_leg_texts(self._templates, self._uuid, False)
        self._hook_relpaths = tuple(rel for rel, _t in hook_files)
        self._check_clean_face(started, require_clean_stage_face)
        self._cm = exec_slot.acquire_exec_slot(str(self._root),
                                               group="ledger-u2-gherkin")
        try:
            self._setup_slot(ir, started, inst, hook_files)
            self._prepare_suite(keys)
        except BaseException:
            self.teardown()
            raise
        self._prepared = True
        self.prep_s = round(time.monotonic() - t0, 3)
        return {}

    def _check_clean_face(self, started: dict, checker) -> None:
        from godot_qa_toolkit.measurement.backup import _recover_stale_backups

        recovered = _recover_stale_backups(Path(self._root))
        checker(Path(self._root), recovered=recovered, rewrite_face=started.keys(),
                hook_relpaths=self._hook_relpaths)

    def _setup_slot(self, ir, started: dict, inst: dict, hook_files: list) -> None:
        from godot_qa_toolkit.gutexec import exec_slot
        from godot_qa_toolkit.measurement.backup import _recover_stale_backups
        from godot_qa_toolkit.measurement.ledger_gut_leg import (
            _put_texts, _slot_stage_maps)

        slot = self._cm.__enter__()
        self._slot_root = str(Path(slot.root).resolve())
        exec_slot.sync_slot_tree(str(self._root), self._slot_root)
        _recover_stale_backups(Path(self._slot_root))  # 槽内回收上次 SIGKILL 遗留的陈旧备份
        s_started, s_inst = _slot_stage_maps(Path(self._slot_root), self._root,
                                             started, inst)
        self._slot_started = s_started
        self._backup = ir._increment_backup_stage(
            Path(self._slot_root), s_started, hook_files, self._uuid)
        _put_texts(s_inst)
        for rel, text in hook_files:
            hp = Path(self._slot_root) / rel
            hp.parent.mkdir(parents=True, exist_ok=True)
            hp.write_text(text, encoding="utf-8")

    def _prepare_suite(self, keys: list) -> None:
        from godot_qa_toolkit.gherkin import suite as ghs
        from godot_qa_toolkit.gherkin.addon import run_validator_preflight
        from godot_qa_toolkit.measurement import attribution as attr
        from godot_qa_toolkit.measurement import increment_runner as ir

        root_p = Path(self._slot_root)
        suite_dir = ghs.create_suite_dir(
            root_p, run_uuid=ir.suite_dir_token(self._uuid))
        self._suite_dir = suite_dir
        out = ghs.compile_keys_to_suite(root_p, keys, suite_dir)
        _gh_err, replay_check = ir._gherkin_run_names()
        for k in keys:
            replay_check(root_p, k, suite_dir=suite_dir)
        v_to = int(self._stall_s) if self._no_timeout else 60
        run_validator_preflight(root_p, timeout_s=max(1, v_to))
        manifests = _d(out.get("manifests"))
        identities = {k: (_d(manifests.get(k)).get("attribution") or [])
                      for k in keys}
        self._rw = attr._gherkin_identity_rewrite(
            root_p, [{"suite_dir": str(suite_dir), "keys": keys}], identities)
        self._scenario_of_test = ir._scenario_map_from_manifests(out, keys)
        gen_res = ("res://" + suite_dir.relative_to(root_p).as_posix() + "/generated")
        self._map_keys(keys, gen_res)

    def _map_keys(self, keys: list, gen_res: str) -> None:
        scen_by_canon = _d(_d(self._rw).get("scenarios"))
        for k in keys:
            self._key_script[k] = f"{gen_res}/test_{k}.gd"
            self._key_scenarios[k] = sorted(
                c for c, meta in scen_by_canon.items()
                if _s(_d(meta).get("feature_key")) == k)

    def _batch_keys(self, leg) -> list:
        return [str(u) for u in _l(getattr(leg, "units", ()))]

    def dump_leg_state(self, leg) -> dict:
        lid = _s(getattr(leg, "leg_id", ""))
        recs = {}
        for k in self._batch_keys(leg):
            if k in self._leg_ran or k in self._leg_failures:
                recs[k] = {"ran": bool(self._leg_ran.get(k)),
                           "failing": sorted(self._leg_failures.get(k, ())),
                           "rc": self._leg_rc.get(k)}
        return {"xdg": _l(self._leg_xdg.get(lid)), "leg_records": recs}

    def load_leg_state(self, leg, state: dict) -> None:
        self._load_leg_xdgs(_d(state))
        for k, rec in _d(_d(state).get("leg_records")).items():
            self._merge_one_leg_state(str(k), _d(rec))

    def _load_leg_xdgs(self, st: dict) -> None:
        for x in [str(v) for v in _l(st.get("xdg")) if v]:
            if x not in self._xdg:
                self._xdg.append(x)

    def _merge_one_leg_state(self, k: str, rec: dict) -> None:
        self._leg_ran[k] = bool(rec.get("ran"))
        self._leg_failures[k] = set(_l(rec.get("failing")))
        self._leg_rc[k] = rec.get("rc")

    def run_leg(self, request, leg, wave, timeout_s):
        keys = self._batch_keys(leg)
        lid = _s(getattr(leg, "leg_id", ""))
        self.leg_sizes[lid] = len(keys)
        # R1：CSV 日志走执行计划按腿绑定的收割保留目录（wave leg_env），绝不
        # 放进随腿销毁的 XDG 临时目录；续跑恢复的腿环境经 checkpoint 同路带上。
        planned_csv = _s(_d(_d(wave).get("leg_env")).get(lid, {})
                         .get("GQT_CSV_READ_LOG"))
        t0 = time.monotonic()
        try:
            return self._run_batch_timed(keys, lid, timeout_s, planned_csv)
        finally:
            self.leg_walls[lid] = round(time.monotonic() - t0, 4)

    def _run_batch_timed(self, keys: list, lid: str, timeout_s: float,
                         planned_csv: str = "") -> dict:
        from godot_qa_toolkit.gutexec import cold as cold_mod
        from godot_qa_toolkit.gutexec.parse import _parse_failing_tests

        if not keys:
            return {"status": "passed", "rc": 0, "tail": "", "executed_scripts": [],
                    "failing_tests": []}
        xdg, home, tmp, env, t_req, spawn = self._leg_env(lid, timeout_s,
                                                          planned_csv)
        try:
            r = self._run_one_batch(cold_mod, lid, keys, env, t_req, spawn)
            full_out = _s(r.stdout) + "\n" + _s(r.stderr)
            self._record_batch(keys, r, full_out, _parse_failing_tests,
                               planned_csv)
            return {"status": r.status, "rc": r.rc, "tail": _s(r.tail),
                    "executed_scripts": [], "failing_tests": []}
        finally:
            shutil.rmtree(home, ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)

    def _leg_env(self, lid: str, timeout_s: float, planned_csv: str = "") -> tuple:
        xdg = tempfile.mkdtemp(prefix=f"gqt-lgg-gh-{self._uuid[:8]}-")
        home = tempfile.mkdtemp(prefix=f"gqt-lgg-gh-home-{self._uuid[:8]}-")
        tmp = tempfile.mkdtemp(prefix=f"gqt-lgg-gh-tmp-{self._uuid[:8]}-")
        self._xdg.append(xdg)
        self._leg_xdg[lid] = [xdg]
        env = dict(os.environ)
        env.update({"XDG_DATA_HOME": xdg, "HOME": home, "TMPDIR": tmp})
        # R1：计划绑定的收割保留目录路径；未绑定（need_csv_reads 关）不注入
        if planned_csv:
            self._leg_csv[lid] = planned_csv
            self.csv_log_paths.append(planned_csv)
            env["GQT_CSV_READ_LOG"] = planned_csv
        if self._no_timeout:
            return xdg, home, tmp, env, int(self._stall_s), self._progress_spawn()
        return xdg, home, tmp, env, max(1, int(timeout_s)), None
    def _progress_spawn(self):
        from godot_qa_toolkit.measurement.renew_runtime import progress_spawn

        return progress_spawn(self._stall_s)

    def _run_one_batch(self, cold_mod, lid: str, keys: list, env: dict,
                       t_req: int, spawn):
        from godot_qa_toolkit.gutexec.types import RunRequest
        from godot_qa_toolkit.measurement import increment_runner as ir

        req = RunRequest(project_root=self._slot_root, timeout_s=t_req, env_extra=env,
                         spawn=spawn,
                         pre_run_hook_res="res://" + ir._PRE_HOOK_RELPATH, label=lid)
        return cold_mod.run_script_batch(req, [self._key_script[k] for k in keys])

    def _gate_batch_csv(self, planned_csv: str) -> bool:
        """§SPEC-061③+R8：本批日志心跳门——文件在但无心跳行（或无文件）
        = 无心跳证据 → 披露缺失、旧边保留，返回 False。"""
        hb_ok = _log_has_heartbeat(planned_csv) if planned_csv else False
        if planned_csv and (not Path(planned_csv).is_file() or not hb_ok):
            self.csv_missing_paths.append(planned_csv)
        return hb_ok

    def _record_batch(self, keys: list, r, full_out: str, parse_fail,
                      planned_csv: str = "") -> None:
        from godot_qa_toolkit.gutexec.parse import executed_script_headers

        headers = {_s(h) for h in executed_script_headers(full_out)}
        by_script = _segment_by_script(full_out)
        for k in keys:
            self._record_one_key(k, headers, by_script, r, parse_fail)
        if not self._gate_batch_csv(planned_csv):
            return
        rel_map = _feature_rels_of_keys(self._root, keys)
        for k in keys:
            if self._leg_ran.get(k):
                self._csv_completed_features.add(rel_map.get(k, k))

    def _record_one_key(self, k: str, headers: set, by_script: dict, r,
                        parse_fail) -> None:
        sp = self._key_script[k]
        if sp not in headers or r.rc is None:
            self._leg_ran[k] = False
            self._leg_failures[k] = set()
            self._leg_rc[k] = r.rc
            return
        seg_text = "\n".join(by_script.get(sp, []))
        # 段内零 [Failed] 即该 feature 绿——绝不回退取进程全局失败名连坐其它 feature
        self._leg_ran[k] = True
        self._leg_failures[k] = set(parse_fail(seg_text)) if seg_text.strip() else set()
        self._leg_rc[k] = (0 if not self._leg_failures[k] else max(1, int(r.rc or 1)))

    def _feature_record(self, k: str, t2l: dict) -> dict:
        prefix = f"gherkin://feature/{k}::"
        scen = sorted({i for i in t2l if i.startswith(prefix)}
                      | set(self._key_scenarios.get(k, ())))
        return {"key": k, "scenarios": scen,
                "failing": sorted(self._leg_failures.get(k, ())),
                "launched": bool(self._leg_ran.get(k))}

    def collect_wave(self, request, wave, results) -> dict:
        fresh = read_gherkin_probe_facts(
            Path(self._root), self._uuid, self._templates,
            [Path(x) for x in self._xdg], self._rw)
        for x in self._xdg:
            if Path(x).is_dir():
                shutil.rmtree(x)
        self._xdg = []
        t2l = _d(fresh.get("test_to_lines"))
        frecs = [self._feature_record(k, t2l)
                 for k in _l(getattr(self, "_keys", []))]
        verdicts, not_run = build_gherkin_leg_verdicts(frecs)
        ev = _d(fresh.get("leg_evidence"))
        de = {
            "test_to_lines": t2l,
            "test_to_functions": _d(fresh.get("test_to_functions")),
            "durations": _d(fresh.get("durations")),
            "not_run": not_run,
            "leg_evidence": {"probes_fired": int(ev.get("probes_fired") or 0),
                             "vacuous": bool(ev.get("vacuous")),
                             "bundles": len(frecs)},
        }
        return {"domain_evidence": de, "verdicts": verdicts}

    def _restore_slot_orig(self) -> None:
        for spath, src in list(self._slot_started.items()):
            try:
                Path(spath).write_text(src, encoding="utf-8")
            except OSError:
                pass

    def _clean_slot_files(self) -> None:
        from godot_qa_toolkit.measurement.shadowio import force_rmtree

        self._restore_slot_orig()
        for rel in self._hook_relpaths:
            try:
                (Path(self._slot_root) / rel).unlink(missing_ok=True)
            except OSError:
                pass
        if self._backup is not None and self._slot_root:
            force_rmtree(Path(self._backup), "ledger u2 gherkin backup")
        self._slot_started = {}
        self._backup = None

    def teardown(self) -> None:
        self._clean_slot_files()
        self._cleanup_suite_dir()
        self._exit_slot_cm()

    def _cleanup_suite_dir(self) -> None:
        if self._suite_dir is None:
            return
        from godot_qa_toolkit.gherkin import suite as ghs

        try:
            ghs.cleanup_suite_dir(self._suite_dir, self._slot_root)
        except OSError:
            pass
        self._suite_dir = None

    def _exit_slot_cm(self) -> None:
        if self._cm is None:
            return
        try:
            self._cm.__exit__(None, None, None)
        except BaseException:
            pass
        self._cm = None


def _log_has_heartbeat(csv_path: str) -> bool:
    """R8：心跳证据 = 日志里至少一行 ``{"heartbeat": ...}`` JSON 对象行；
    文件在但零心跳行（空文件/无心跳证据）不算「确认跑完且日志可证」。"""
    try:
        with open(csv_path, "r", encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and "heartbeat" in obj:
                    return True
    except OSError:
        return False
    return False


def _feature_rels_of_keys(root: str, keys: list) -> dict:
    """feature key → `.feature` 仓相对路径（`by_script` 键同形）；盘上缺席
    的 key 回退 key 本身（R3：对外暴露必须是 rel 形态）。"""
    from godot_qa_toolkit.map_facts import features_disk_sha256

    try:
        disk = features_disk_sha256(Path(root))
    except Exception:
        disk = {}
    return {k: _d(disk).get(k, (k, ""))[0] for k in keys}


def read_gherkin_probe_facts(root: Path, run_uuid: str, templates: dict,
                             xdg_homes: list, rw) -> dict:
    """公开探针读回薄包装（测试可打桩的公开缝；内部委托 increment_runner 读回）。"""
    from godot_qa_toolkit.measurement import increment_runner as ir

    return ir._gherkin_leg_readback(root, run_uuid, templates, xdg_homes, rw)


def _segment_by_script(full_out: str) -> dict:
    """按 GUT 脚本头切分运行流为 ``script_res -> [行文本...]``（剥 ANSI）。"""
    from godot_qa_toolkit.gutexec.parse import strip_ansi

    by_script: dict = {}
    cur = ""
    for raw in full_out.splitlines():
        line = strip_ansi(raw).replace("\r", "").strip()
        if line.startswith("res://") and ".gd" in line:
            cur = line
            by_script.setdefault(cur, [])
            continue
        if cur:
            by_script[cur].append(line)
    return by_script


def gherkin_run_options(keys: list, shards, num_batches,
                        renew_budget_s) -> "tuple[RunOptions, str]":
    """§SPEC-063：批数同源——不再固定为每个 feature 一个进程。

    - 实测计划批数（`num_batches`）优先（§SPEC-044/057 路径，不重做）；
    - 显式宽度（`shards`）→ 批数 = min(宽度, 键数)（一批可含多 feature）；
    - 都没有时不再写死 `len(keys)`，交由统一计划按生效宽度自动分组
      （与 GUT 腿同源），`gherkin_num_batches=None` 让策略按 `perf_cap`
      推导批数——共享一次套件编译、一次插桩与槽准备和一个冷进程。
    返回 ``(RunOptions, batch_source)``；source ∈ {"measured_plan",
    "explicit_width", "auto_width"}。"""
    n = len(keys)
    if num_batches is not None:
        nb, src = int(num_batches), "measured_plan"
    elif shards:
        nb, src = max(1, min(int(shards), n)), "explicit_width"
    else:
        nb, src = None, "auto_width"
    opts = RunOptions(channel="cold", gherkin_num_batches=nb,
                      num_batches=(int(num_batches) if num_batches else None),
                      parallelism=(max(1, int(shards)) if shards else None),
                      measured_perf_cap=(max(1, int(shards)) if (shards and num_batches) else None),
                      renew_budget_s=(int(renew_budget_s) if renew_budget_s else None))
    return opts, src


def _gherkin_adapter(root: str, instrument_rels, recipe, uuid_s: str,
                     leg_executor, no_timeout: bool, stall_s: float, templates):
    if leg_executor is not None:
        return GherkinFeatureLegAdapter(root, instrument_rels, recipe, uuid_s,
                                        leg_executor=leg_executor)
    return GherkinBatchSuiteAdapter(root, instrument_rels, recipe, uuid_s,
                                    no_timeout=no_timeout, stall_s=stall_s,
                                    templates=templates)


def _run_gherkin_exec(spec, opts, adapter, timeout_s, project_root, snapshot,
                      renew_budget_s, leg_checkpoint):
    to_arg = None if timeout_s is None else int(timeout_s)
    return execute_run(spec, opts, timeout_s=to_arg,
                       project_root=project_root, machine_snapshot=snapshot,
                       renew_budget_s=renew_budget_s,
                       adapters=RunAdapters(gherkin_suite=adapter),
                       leg_checkpoint=leg_checkpoint)


def _gherkin_run_and_collect(spec, opts, adapter, batch_source, timeout_s, root,
                             machine_snapshot, renew_budget_s, leg_checkpoint,
                             keys: list) -> dict:
    """执行 + 波次收尾（批适配器 teardown）+ facts 组装（含 CSV 披露）。"""
    t_eff = timeout_s
    t0 = time.monotonic()
    try:
        obs = _run_gherkin_exec(spec, opts, adapter, t_eff, root, machine_snapshot,
                                renew_budget_s, leg_checkpoint)
    finally:
        if isinstance(adapter, GherkinBatchSuiteAdapter):
            adapter.teardown()
    facts = _gherkin_facts_from_obs(obs, keys, root, round(time.monotonic() - t0, 3))
    facts["prep_s"] = float(getattr(adapter, "prep_s", 0.0))
    facts["leg_walls"] = dict(getattr(adapter, "leg_walls", {}) or {})
    facts["leg_sizes"] = dict(getattr(adapter, "leg_sizes", {}) or {})
    facts["gherkin_batch_source"] = getattr(adapter, "batch_source", batch_source)
    facts["csv_log_paths"] = [_s(x) for x in getattr(adapter, "csv_log_paths", []) if _s(x)]
    facts["csv_completed_features"] = sorted(getattr(adapter, "_csv_completed_features", set()))
    facts["csv_missing_paths"] = [_s(x) for x in getattr(adapter, "csv_missing_paths", []) if _s(x)]
    return facts


def run_gherkin_legs(project_root, feature_keys, instrument_rels, timeout_s, *,
                     run_uuid=None, recipe=None, shards=None, leg_executor=None,
                     machine_snapshot=None, renew_budget_s=None,
                     no_timeout=False, stall_s=60.0, templates=None,
                     num_batches=None, leg_checkpoint=None,
                     explicit_batch_sizes=None,
                     measured_params=None) -> dict:
    """Gherkin 腿：默认共享套件批执行，注入 `leg_executor` 时按原单 feature 腿。"""
    root = str(Path(project_root).resolve())
    keys = sorted({_s(k) for k in _l(feature_keys)})
    if not keys:
        return _empty_gherkin_facts()
    uuid_s = _s(run_uuid) if run_uuid else f"lgh{time.time_ns():x}"
    probe_mode = "attr" if instrument_rels else "none"
    spec = RunSpec(kind=RunKind.GHERKIN_ASSERT, units=tuple(keys),
                   data_needs=DataNeeds(probe_mode=probe_mode,
                                        need_csv_reads=True),
                   project_root=root)
    opts, batch_source = gherkin_run_options(keys, shards, num_batches,
                                              renew_budget_s)
    if explicit_batch_sizes:
        opts.explicit_batch_sizes = tuple(int(x) for x in explicit_batch_sizes)
    if measured_params:
        opts.measured_params = dict(measured_params)
    adapter = _gherkin_adapter(root, instrument_rels, recipe, uuid_s, leg_executor,
                               no_timeout, stall_s, templates)
    adapter.batch_source = batch_source
    return _gherkin_run_and_collect(spec, opts, adapter, batch_source,
                                    None if no_timeout else timeout_s, root,
                                    machine_snapshot, renew_budget_s,
                                    leg_checkpoint, keys)


def _empty_gherkin_facts() -> dict:
    return {"test_to_lines": {}, "test_to_functions": {}, "verdicts": {},
            "feature_keys": [], "feature_rels": {}, "not_run": [],
            "leg_evidence": None, "durations": {}, "gh_exec_s": 0.0,
            "parallelism": 0}


def _gherkin_facts_from_obs(obs, keys: list, root: str, exec_s: float) -> dict:
    # collect_wave 返回值经 executor 合并：领域证据进 domain_evidence、verdicts 进
    # obs.verdicts（build_verdicts 归一）——facts 分别从两处单源组装。
    de = _d(getattr(obs, "domain_evidence", {}))
    facts = {
        "test_to_lines": _d(de.get("test_to_lines")),
        "test_to_functions": _d(de.get("test_to_functions")),
        "verdicts": _d(getattr(obs, "verdicts", {})),
        "not_run": [_s(x) for x in _l(de.get("not_run"))],
        "durations": _d(de.get("durations")),
        "leg_evidence": _d(de.get("leg_evidence")),
        "feature_keys": keys,
        "feature_rels": _rels_map(root, keys),
        "parallelism": int(_d(getattr(obs, "plan_echo", {})).get("parallelism", 0) or 0),
        "gherkin_num_batches": int(_d(getattr(obs, "plan_echo", {}))
                                   .get("gherkin_num_batches", 0) or 0),
        "gh_exec_s": exec_s,
    }
    if _d(de.get("intolerant_comparison")):
        facts["intolerant_comparison"] = _d(de.get("intolerant_comparison"))
    return facts


def _rels_map(root: str, keys: list) -> dict:
    from godot_qa_toolkit.map_facts import features_disk_sha256

    disk = features_disk_sha256(Path(root))
    want = set(keys)

    def _entry_rel(v):
        if isinstance(v, (list, tuple)) and len(v) >= 1:
            return _s(v[0])
        return _s(v)

    return {k: _entry_rel(v) for k, v in _d(disk).items() if k in want}
