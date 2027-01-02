"""Gherkin 公开执行域适配器：按腿单元经 `gutexec.cold.run_script_batch` 真跑。

`runplan` 负责计划、预算与并发调度；本适配器仅按 `leg.units` 映射到生成
测试脚本，并通过 `RunRequest(mark_current_test=True)` 单源挂载当前测试标记，
不手写目录旗标 argv、不间接调用旧单进程拉起原语。
"""

from __future__ import annotations

import threading

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import RunRequest, RunResult, cold


class GherkinHeadlessAdapter:
    """符合 GherkinSuiteAdapter 协议的精确脚本冷批适配器。"""

    def __init__(self, root, key_scripts: dict, *, env_extra=None):
        self.root = str(root)
        self.key_scripts = dict(key_scripts)
        self.env_extra = dict(env_extra) if env_extra else None
        self._raw_results: list[RunResult] = []
        self._lock = threading.Lock()

    def prepare_wave(self, request, plan) -> dict:
        return {"key_scripts": dict(self.key_scripts)}

    def run_leg(self, request, leg, wave, timeout_s: int):
        mapping = wave.get("key_scripts") or self.key_scripts
        scripts = tuple(mapping[str(u)] for u in leg.units
                        if str(u) in mapping)
        if not scripts:
            raise runplan.RunPlanError(
                "missing_gherkin_scripts",
                f"no generated scripts for leg units {list(leg.units)}")
        greq = RunRequest(
            project_root=self.root, timeout_s=int(timeout_s),
            mark_current_test=True, env_extra=self.env_extra)
        res = cold.run_script_batch(greq, scripts)
        with self._lock:
            self._raw_results.append(res)
        # 喂给 runplan 非重试状态防止软重试/切半；原始 status/evidence 由 leg_infos 带回。
        rp_status = ("passed" if res.status == "passed"
                     else ("failed" if res.status == "failed" else "run_error"))
        return RunResult(
            status=rp_status, rc=res.rc, stdout=res.stdout or "",
            stderr=res.stderr or "", tail=res.tail or "",
            elapsed_s=float(res.elapsed_s or 0.0))

    def collect_wave(self, request, wave, results) -> dict:
        with self._lock:
            raw = list(self._raw_results)
        return {"domain_evidence": {"leg_infos": [
            {"status": r.status, "rc": r.rc,
             "stdout": r.stdout or "", "stderr": r.stderr or "",
             "evidence": dict(r.evidence or {})}
            for r in raw]}}


def leg_infos_from_obs(obs) -> list[dict]:
    """取原始腿状态/流/evidence：`leg_infos` 优先，缺省回退 `leg_reports`（桩观测兼容）。"""
    infos = (getattr(obs, "domain_evidence", None) or {}).get("leg_infos")
    if infos:
        return list(infos)
    return [{"status": rep.get("status"), "rc": rep.get("rc"),
             "stdout": rep.get("stdout") or "",
             "stderr": rep.get("stderr") or "", "evidence": {}}
            for rep in (getattr(obs, "leg_reports", None) or [])]


__all__ = ["GherkinHeadlessAdapter", "leg_infos_from_obs"]
