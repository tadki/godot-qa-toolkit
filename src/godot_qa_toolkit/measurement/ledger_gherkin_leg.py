"""B06d-1：账本闭环 Gherkin 腿薄适配 runplan（§SPEC-033/034 执行层）。

编排：``gherkin_suite`` 域适配器每腿**恰一个 feature**，经公开入口
``increment_runner.run_gherkin_increment_leg`` 按批执行（私有 suite 全部场景一个进程
=一进程一批；并发宽由 ``gherkin_shards`` 经 runplan 计划控制）。一腿一 feature 使失败
判定结构化精确：该腿执行账里的失败名必然属于该 feature（R-8/G-24——不同 feature 同名
``test_name`` 一红一绿互不误伤），无执行证据的 feature 进 ``not_run`` 不再一律判红；
红 feature 的不插桩对照（``_cmp``）不再丢弃，进领域证据（R-8）。
"""

from __future__ import annotations

import time
from pathlib import Path

from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunSpec, execute_run,
)

__all__ = [
    "GherkinFeatureLegAdapter",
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
        fresh, executions, comparison = self._executor(key, int(timeout_s), leg_id)
        wave.setdefault("gherkin_legs", {})[leg_id] = {
            "key": key, "fresh": _d(fresh), "executions": _l(executions),
            "comparison": _d(comparison) if _d(comparison) else None}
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


def run_gherkin_legs(project_root, feature_keys, instrument_rels, timeout_s, *,
                     run_uuid=None, recipe=None, shards=None, leg_executor=None,
                     machine_snapshot=None, renew_budget_s=None) -> dict:
    """Gherkin 腿：runplan 按并发宽编排单 feature 腿（一进程一 feature 批）。"""
    root = str(Path(project_root).resolve())
    keys = sorted({_s(k) for k in _l(feature_keys)})
    if not keys:
        return _empty_gherkin_facts()
    uuid_s = str(run_uuid or f"lgh{time.time_ns():x}")
    spec = RunSpec(kind=RunKind.GHERKIN_ASSERT, units=tuple(keys),
                   data_needs=DataNeeds(probe_mode="attr" if instrument_rels else "none"),
                   project_root=root)
    opts = RunOptions(channel="cold", gherkin_num_batches=len(keys),
                      parallelism=(max(1, int(shards)) if shards else None),
                      renew_budget_s=(int(renew_budget_s) if renew_budget_s else None))
    adapter = GherkinFeatureLegAdapter(root, instrument_rels, recipe, uuid_s,
                                       leg_executor=leg_executor)
    t0 = time.monotonic()
    obs = execute_run(spec, opts, timeout_s=int(timeout_s), project_root=root,
                      machine_snapshot=machine_snapshot,
                      adapters=RunAdapters(gherkin_suite=adapter))
    return _gherkin_facts_from_obs(obs, keys, root, round(time.monotonic() - t0, 3))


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
