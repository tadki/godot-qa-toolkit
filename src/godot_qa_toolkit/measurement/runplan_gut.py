"""measure run / 懒基线 / diagnose 单腿经 runplan 真跑的公共薄适配。

业务调用方注入自身已有的 `_run_one_gut` 拉起 callable；本模块构造真实
RunSpec（1 个目录/脚本逻辑单元）与 RunOptions，交 `runplan.execute_run`
原生预算会话调度，并从 `domain_evidence["leg_infos"]`（桩观测回退
`leg_reports`）投影完整 stdout/stderr/rc 与原始 `gqt_status`。
"""

from __future__ import annotations

import subprocess
import threading

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import RunResult


class MeasureSingleLegAdapter:
    """`run_gut_via_runplan` 单腿域适配器：每腿只调 1 次 `runner`，不喂重试状态。"""

    def __init__(self, project_root, args, timeout_s, runner, kw):
        self.project_root = project_root
        self.args = list(args)
        self.timeout_s = int(timeout_s)
        self.runner = runner
        self.kw = dict(kw)
        self.infos: list[dict] = []
        self.lock = threading.Lock()

    def prepare_wave(self, request, plan) -> dict:
        return {}

    def run_leg(self, request, leg, wave, timeout_s: int):
        r, _w = self.runner(self.project_root, list(self.args),
                            int(timeout_s), **self.kw)
        stdout = getattr(r, "stdout", "") or ""
        stderr = getattr(r, "stderr", "") or ""
        rc = getattr(r, "returncode", 1)
        st = getattr(r, "gqt_status", None) or ("passed" if rc == 0 else "failed")
        info = {"stdout": stdout, "stderr": stderr, "returncode": rc,
                "gqt_status": getattr(r, "gqt_status", None)}
        with self.lock:
            self.infos.append(info)
        return RunResult(
            status=("passed" if st == "passed" else "run_error"),
            rc=rc, stdout=stdout, stderr=stderr, tail=stdout[-2000:],
            elapsed_s=float(getattr(r, "elapsed_s", 0.0) or 0.0))

    def collect_wave(self, request, wave, results) -> dict:
        with self.lock:
            infos = [dict(x) for x in self.infos]
        return {"domain_evidence": {"leg_infos": infos}}


def run_gut_via_runplan(project_root, args: list[str], timeout_s: int,
                        runner, *, env=None, gate_root=None,
                        script_units: tuple[str, ...] | None = None,
                        gut_dirs: tuple[str, ...] | None = None,
                        execute_via_runplan: bool = True) -> tuple:
    """经 `runplan.execute_run` 真跑一次 GUT 腿，返回 `(CompletedProcess, {})`。

    `execute_via_runplan=False` 仅供已处于 `runplan.execute_run` 腿内的
    分片 rep 复用（避免二次嵌套预算申请与重复调度）。
    """
    from godot_qa_toolkit.toolchain_face import gut_test_scripts

    units = tuple(script_units) if script_units is not None \
        else tuple(gut_test_scripts(project_root))
    if not units:
        units = ("gut_face",)

    eff_kw = {}
    if env is not None:
        eff_kw["env"] = env
    if gate_root is not None:
        eff_kw["gate_root"] = gate_root
    if not execute_via_runplan:
        r, _w = runner(project_root, list(args), int(timeout_s), **eff_kw)
        completed = subprocess.CompletedProcess(
            list(args), getattr(r, "returncode", 1),
            getattr(r, "stdout", "") or "", getattr(r, "stderr", "") or "")
        completed.gqt_status = getattr(r, "gqt_status", None)
        return completed, {}

    one_unit = (str(gut_dirs[0]) if gut_dirs
                else (str(script_units[0]) if script_units else str(units[0])))
    adapter = MeasureSingleLegAdapter(
        project_root, list(args), int(timeout_s), runner, eff_kw)
    spec = runplan.RunSpec(
        kind=runplan.RunKind.GUT_ASSERT, units=(one_unit,),
        data_needs=runplan.DataNeeds(probe_mode="flags"),
        project_root=str(project_root),
        gut_dirs=tuple(gut_dirs) if gut_dirs else ())
    opts = runplan.RunOptions(channel="cold", parallelism=1,
                              num_batches=1, bail=False,
                              perf_entry="measure_run")
    obs = runplan.execute_run(
        spec, opts, timeout_s=timeout_s, project_root=str(project_root),
        adapters=runplan.RunAdapters(probe_sink=adapter))
    infos = (obs.domain_evidence or {}).get("leg_infos") or []
    if infos:
        info = infos[0]
        completed = subprocess.CompletedProcess(
            list(args), info["returncode"], info["stdout"], info["stderr"])
        completed.gqt_status = info["gqt_status"]
        return completed, {}
    reports = obs.leg_reports or []
    stdout = "\n".join((rep.get("stdout") or "") for rep in reports)
    stderr = "\n".join((rep.get("stderr") or "") for rep in reports)
    rcs = [rep.get("rc") for rep in reports if rep.get("rc") is not None]
    rc = next((x for x in rcs if x != 0), (rcs[0] if rcs else 1))
    completed = subprocess.CompletedProcess(list(args), rc, stdout, stderr)
    cap_status = next((rep.get("status") for rep in reports
                       if rep.get("status") not in ("passed", "failed", None)),
                      obs.execution_state)
    completed.gqt_status = cap_status
    return completed, {}


__all__ = ["MeasureSingleLegAdapter", "run_gut_via_runplan"]
