"""SEE-1811 Harden 覆盖率补充 + §SPEC-015 关键位点判别用例（只用公开名）。

覆盖 `gutexec/_perf_model.py`（校验失败分支）、`_perf_probe.py`（真实进程内
采样）、`_perf_ledger.py`（过期票清理/损坏头保守计数/worker_init 进程内）、
`perf.py`（公开辅助与租约/披露边界）。全部走 `perf` 公开面，不引私有名。
"""


from __future__ import annotations

import concurrent.futures
import copy
import fcntl
import json
import os
import sys
import time
from pathlib import Path

import pytest


from godot_qa_toolkit.gutexec import perf

# conftest 会把公开 `perf.sample_snapshot` patch 成充足快照；模块导入期
# 先存真实现引用，供「真实进程内采样」用例还原后调用（仍只经公开名）。
_REAL_SAMPLE_SNAPSHOT = perf.sample_snapshot

ABUNDANT = {"sampled_at": 1.0, "mem_total_mib": 262144,
            "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 16}
TIGHT = {"sampled_at": 1.0, "mem_total_mib": 19611,
         "mem_available_mib": 9000, "cgroup_mem_max_mib": None,
         "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
         "cores": 16}


def _preview_plan(entry="gut_run", units=None, req=None, snap=None):
    return perf.ask({"entry": entry,
                     "units": dict(units or {"shard": 2}),
                     "requested_jobs": req if req is not None else 2,
                     "timeout_s": 60, "preview": True,
                     "snapshot": dict(snap or ABUNDANT)})


class TestValidatePlanBranches:
    """`validate_plan` 的契约拒绝分支（缺键/错型/非法枚举/关系约束）。"""
    @staticmethod
    def _valid():
        return _preview_plan()
    @pytest.mark.parametrize("mutate", [
        lambda p: p.update({"telemetry": []}) or p,
        lambda p: p["telemetry"].update({"sampled_at": "1"}) or p,
        lambda p: p["telemetry"].update({"ttl_s": True}) or p,
        lambda p: p["telemetry"].update({"load1": "0"}) or p,
        lambda p: p["telemetry"].update({"mem_total_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"mem_available_mib": True}) or p,
        lambda p: p["telemetry"].update({"reserve_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"cores": "16"}) or p,
        lambda p: p["telemetry"].update({"cpu_cap_weight": True}) or p,
        lambda p: p["telemetry"].update({"cgroup_mem_max_mib": "1"}) or p,
        lambda p: p["telemetry"].update({"cgroup_headroom_mib": "1"}) or p,
    ])
    def test_bad_plan_rejected_c(self, mutate):
        plan = mutate(self._valid())
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)
    def test_fail_decision_shape_rules(self):
        plan = _preview_plan()
        plan["decision"] = "fail"
        plan["run"]["pool"]["max_workers"] = 1
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)
        # fail 必须带具名原因
        plan["run"]["pool"].update({"max_workers": 0, "ceiling": 0})
        plan["effective"]["reason"] = "jobs_cap"
        with pytest.raises(perf.PlanSchemaError):
            perf.validate_plan(plan)
        plan["effective"]["reason"] = "budget_wait_timeout"
        perf.validate_plan(plan)
