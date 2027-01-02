"""Gherkin 公开执行域适配器：按腿单元经 `gutexec.cold.run_script_batch` 真跑。

`runplan` 负责计划、预算与并发调度；本适配器仅按 `leg.units` 映射到生成
测试脚本，并通过 `RunRequest(mark_current_test=True)` 单源挂载当前测试标记，
不手写目录旗标 argv、不间接调用旧单进程拉起原语。
"""

from __future__ import annotations

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import RunRequest, cold


class GherkinHeadlessAdapter:
    """符合 GherkinSuiteAdapter 协议的精确脚本冷批适配器。"""

    def __init__(self, root, key_scripts: dict, *, env_extra=None):
        self.root = str(root)
        self.key_scripts = dict(key_scripts)
        self.env_extra = dict(env_extra) if env_extra else None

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
        return cold.run_script_batch(greq, scripts)

    def collect_wave(self, request, wave, results) -> dict:
        return {"domain_evidence": {}}


__all__ = ["GherkinHeadlessAdapter"]
