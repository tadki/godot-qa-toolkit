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


class TestRequestValidationBranches:
    """`ask` 的请求校验（PlanRequestError）。"""

    @pytest.mark.parametrize("request_obj", [
        "not-a-dict",
        {"entry": "nope", "units": {"shard": 1}},
        {"entry": "gut_run", "units": []},
        {"entry": "gut_run", "units": {"nope": 1}},
        {"entry": "gut_run", "units": {"shard": True}},
        {"entry": "gut_run", "units": {"shard": -1}},
        {"entry": "gut_run", "units": {"shard": 0}},
        {"entry": "gut_run", "units": {"shard": 1}, "requested_jobs": 0},
        {"entry": "gut_run", "units": {"shard": 1}, "requested_jobs": True},
        {"entry": "gut_run", "units": {"shard": 1}, "timeout_s": 0},
        {"entry": "gut_run", "units": {"shard": 1}, "timeout_s": True},
    ])
    def test_bad_request_rejected(self, request_obj):
        with pytest.raises(perf.PlanRequestError):
            perf.ask(request_obj)
class TestPublicHelperEdges:
    def test_refine_reason_paths(self):
        assert perf.refine_reason("serial_fallback", ABUNDANT, "mutation",
                                  None) == "serial_fallback"
        # env 最紧 → 保持 jobs_cap
        assert perf.refine_reason("jobs_cap", ABUNDANT, "mutation",
                                  2) == "jobs_cap"
        # CPU 维紧 → load_budget
        assert perf.refine_reason("jobs_cap", ABUNDANT, "mutation",
                                  None) == "load_budget"
        # 内存维紧 → memory_budget
        assert perf.refine_reason("jobs_cap", TIGHT, "mutation",
                                  None) == "memory_budget"
    def test_arithmetic_helpers(self):
        assert perf.reserve_mib_for(1000) == 2048
        assert perf.reserve_mib_for(262144) == 31458
        assert perf.cpu_cap_weight_for(1) == 1
        assert perf.cpu_cap_weight_for(16) == 12
        assert perf.external_load_weight(2.0, 3.0) == 0.0
        assert perf.external_load_weight(5.5, 2.0) == 3.5
        assert perf.unit_fit_count(1000, 1920, 5376) == 0
        assert perf.unit_fit_count(5000, 1920, 0) == 0
        assert perf.unit_fit_count(8000, 1920, 2688) == 2
    def test_plan_job_width_edges(self):
        assert perf.plan_job_width(1, 6) == 1
        assert perf.plan_job_width(1, 0) == 1
        assert perf.plan_job_width(0, 6) == 1
        assert perf.plan_job_width(-3, 6) == 1
        assert perf.plan_job_width(None, 0) == 1
        assert perf.plan_job_width(None, 5) == 5
        assert perf.plan_job_width(9, 5) == 5
        assert perf.plan_job_width(3, 5) == 3
    def test_slot_and_gate_decisions(self):
        assert perf.slot_capacity_decision("", 16) == 8
        assert perf.slot_capacity_decision("abc", 16) == 8
        assert perf.slot_capacity_decision("-1", 16) == 8
        assert perf.slot_capacity_decision("3", 16) == 3
        assert perf.gate_wait_decision(30, "")[0] == 120
        assert perf.gate_wait_decision(30, "abc")[0] == 120
        wait, source = perf.gate_wait_decision(30, "15")
        assert wait == 15 and "15" in source
    def test_cgroup_memory_nonpositive_caps_go_none(self):
        data = {
            "/memory.max": "0",
            "/memory.high": "-5",
            "/memory.current": "1024",
        }
        got = perf.cgroup_chain_memory(
            "/child", "/cgroup", read=lambda path: data.get(
                path.replace("/cgroup", ""), ""))
        assert got == {"cgroup_mem_max_mib": None,
                       "cgroup_headroom_mib": None}
    def test_cgroup_memory_missing_current_skips_level(self):
        data = {"/parent/memory.max": str(4 * 1024 * 1024 * 1024),
                "/parent/memory.current": str(1 * 1024 * 1024 * 1024)}
        got = perf.cgroup_chain_memory(
            "/parent/child", "/cgroup",
            read=lambda path: data.get(path.replace("/cgroup", ""), ""))
        assert got["cgroup_mem_max_mib"] == 4096
        assert got["cgroup_headroom_mib"] == 3072
    def test_effective_cores_variants(self):
        eff = perf.effective_cores
        assert eff(8, 4, []) == 4
        assert eff(8, 0, ["200000 100000"]) == 2
        assert eff(8, 8, ["max 100000"]) == 8
        assert eff(8, 8, ["bad text", "0 0"]) == 8
        assert eff(0, 0, []) == 1
