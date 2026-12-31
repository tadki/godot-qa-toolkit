"""§SPEC-065：并发预算由实测输入按公式算出（CPU/内存两路容量单出处纯公式）。

公式（D-012 / §SPEC-065①～④）：
- CPU 路数 = floor((极限核数 − 实测当前 CPU 实占核数) ÷ 每路实测 CPU 核数)；
  余量（极限−当前）≤ 0 时判 **0 路**并具名原因，绝不借 max(1,…) 或固定比例放大；
- 内存路数 = floor((可用内存 − 实测保留需求 − 基础额) ÷ 每路实测独占内存)；
  可用额 ≤ 0 时判 **0 路**并具名原因；
- 机器容量 = min(CPU 路数, 内存路数)；每个数值带出处（实测/配额/显式/回退）；
- 旧拍脑袋常数（0.25 余量、权重 2、load1、12% 保留、1920 基础额、2688/5376 静
  态单价、8% 上浮）不参与这两条路数计算；无实测时的回退值标 estimated。
"""
from __future__ import annotations

import pytest

from godot_qa_toolkit.runplan import budget as budget_mod


def _mod():
    from godot_qa_toolkit.runplan import measured_capacity as mc
    return mc


def _machine_measured(**over):
    base = {
        "cpu_count": 16, "cpu_effective_cores": 16, "limit_cores": 16,
        "cpu_busy_cores": 4.0, "load1": 3.4,
        "mem_available_mib": 20000, "mem_total_mib": 26000,
        "reserve_mem_mib": 3000, "base_mem_mib": 500,
        "lane_cpu_cores": 1.25, "lane_mem_mib": 2500,
        "engine_rss_mib": 1800, "rss_measure_wall_s": 1.2,
        "measured_sources": {
            "cpu_busy_cores": "measured /proc/stat delta (all processes)",
            "lane_cpu_cores": "measured KOL calibration report",
            "lane_mem_mib": "measured per-lane exclusive USS",
            "reserve_mem_mib": "measured non-gqt system PSS",
            "base_mem_mib": "measured orchestrator PSS",
        },
    }
    base.update(over)
    return base


def test_cpu_lanes_equals_measured_formula_and_distinguishes_legacy():
    mc = _mod()
    out = mc.cpu_capacity_lanes(limit_cores=16.0, current_cpu_cores=4.0,
                                per_lane_cpu_cores=1.25,
                                sources={"limit_cores": "quota", "current_cpu_cores": "measured",
                                         "per_lane_cpu_cores": "measured"})
    # (16 - 4) / 1.25 = 9.6 → 9；旧公式 (16*0.75-4)/2 = 4 → 强区分
    assert out["lanes"] == 9
    legacy = int((16 * 0.75 - 4.0) / 2.0)
    assert out["lanes"] != legacy
    assert out["headroom_cores"] == pytest.approx(12.0)


def test_cpu_non_positive_headroom_gives_zero_lanes_with_named_reason():
    mc = _mod()
    out = mc.cpu_capacity_lanes(limit_cores=8.0, current_cpu_cores=8.5,
                                per_lane_cpu_cores=1.0,
                                sources={"limit_cores": "explicit", "current_cpu_cores": "measured",
                                         "per_lane_cpu_cores": "measured"})
    assert out["lanes"] == 0
    assert out["zero_reason"], "余量 ≤0 必须具名说明零路原因"


def test_mem_lanes_equals_measured_formula_and_no_12pct_or_1920():
    mc = _mod()
    out = mc.mem_capacity_lanes(avail_mib=20000.0, reserve_mib=3000.0,
                                base_mib=500.0, per_lane_mem_mib=2500.0,
                                sources={"avail_mib": "measured", "reserve_mib": "measured",
                                         "base_mib": "measured", "per_lane_mem_mib": "measured"})
    # (20000 - 3000 - 500) / 2500 = 6.6 → 6；旧公式 (20000*0.88-1920)/2688 = 5 → 强区分
    assert out["lanes"] == 6
    legacy = int((20000 * 0.88 - 1920) / 2688)
    assert out["lanes"] != legacy


def test_mem_non_positive_room_gives_zero_lanes():
    mc = _mod()
    out = mc.mem_capacity_lanes(avail_mib=5000.0, reserve_mib=3000.0,
                                base_mib=2500.0, per_lane_mem_mib=1000.0,
                                sources={})
    assert out["lanes"] == 0 and out["zero_reason"]


def test_machine_capacity_takes_min_and_never_amplifies_zero():
    mc = _mod()
    cap = mc.machine_capacity(
        cpu_input={"limit_cores": 16.0, "current_cpu_cores": 2.0, "per_lane_cpu_cores": 1.0},
        mem_input={"avail_mib": 10000.0, "reserve_mib": 2000.0, "base_mib": 1000.0,
                   "per_lane_mem_mib": 2000.0})
    # cpu = 14, mem = (10000-2000-1000)/2000 = 3 → min = 3
    assert cap["capacity_slots"] == 3 and cap["cpu_lanes"] == 14 and cap["mem_lanes"] == 3
    cap0 = mc.machine_capacity(
        cpu_input={"limit_cores": 2.0, "current_cpu_cores": 3.0, "per_lane_cpu_cores": 1.0},
        mem_input={"avail_mib": 10000.0, "reserve_mib": 2000.0, "base_mib": 1000.0,
                   "per_lane_mem_mib": 2000.0})
    assert cap0["capacity_slots"] == 0 and cap0["zero_reason"]


def test_optimal_renew_plan_capacity_ignores_load1_and_uses_cpu_busy_cores():
    """集成到续新容量：不再读 load1，改 cpu_busy_cores 按公式变（区分新旧）。"""
    m1 = _machine_measured(load1=0.0)
    m2 = _machine_measured(load1=15.9)  # 旧公式里 load1=15.9 会把 cpu_slots 压到 max(1, 0)=1
    p1 = budget_mod.optimal_renew_plan(machine=m1, unit_costs={}, n_gut=20, n_gh=0)
    p2 = budget_mod.optimal_renew_plan(machine=m2, unit_costs={}, n_gut=20, n_gh=0)
    # 新 CPU 槽：floor((16-4)/1.25) = 9；内存槽：floor((20000-3000-500)/2500) = 6
    assert p1["capacity"]["cpu_slots"] == 9, p1["capacity"]
    assert p1["capacity"]["mem_slots"] == 6, p1["capacity"]
    assert p2["capacity"]["cpu_slots"] == 9, "load1 不得再参与 CPU 路数计算"
    assert p1["total_slots"] == 6


def test_optimal_renew_plan_capacity_sources_carry_provenance_and_no_legacy_numbers():
    p = budget_mod.optimal_renew_plan(machine=_machine_measured(), unit_costs={},
                                      n_gut=20, n_gh=0)
    blob = str(p["sources"]) + str(p.get("capacity"))
    assert "measured" in blob, f"来源须写明实测出处: {blob}"
    for forbidden in ("0.25", "0.75", "0.12", "1920", "2688", "5376"):
        assert forbidden not in p["sources"]["cpu_slots"], blob
        assert forbidden not in p["sources"]["mem_slots"], blob


def test_optimal_renew_plan_zero_headroom_capacity_is_zero_not_forced_one():
    m = _machine_measured(cpu_busy_cores=16.0)
    p = budget_mod.optimal_renew_plan(machine=m, unit_costs={}, n_gut=20, n_gh=0)
    assert p["capacity"]["cpu_slots"] == 0 and p["total_slots"] == 0
    assert p.get("zero_capacity_reason") or p["capacity"].get("zero_reason"), (
        f"容量为 0 须有具名原因: {p.get('capacity')} {p.get('zero_capacity_reason')}")


def test_static_budget_measured_cap_bypasses_static_perf_caps():
    """runplan `static_budget` 在续新传入实测机器容量上限时按实测容量给出，
    不被 `_perf_model` 的 0.75/weight=2 静态上限钳回旧值（来源标实测）。"""
    req = budget_mod.make_perf_request("gut_run", "shard", 8, 60, "/tmp/x", "cold", 4)
    snap = {"cores": 16, "mem_total_mib": 26000, "mem_available_mib": 20000,
            "load1": 0.0, "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None}
    cap, reason, summary, _ = budget_mod.static_budget(
        "gut_run", "shard", req, perf_plan=None, machine_snapshot=snap, measured_cap=11)
    assert cap == 11, f"perf_cap 应为实测容量 11: {cap}"
    assert "measured" in str(summary.get("source")) + str(summary.get("jobs_limit_reason")) + str(reason)


def test_fallback_when_no_measured_lane_inputs_marks_estimated():
    """尚无实测每路单价时的回退：标明 estimated 与回退依据，不借固定权重 2。"""
    mc = _mod()
    m = {"cpu_count": 16, "cpu_busy_cores": 2.0, "mem_available_mib": 20000,
         "engine_rss_mib": 1800, "rss_measure_wall_s": 1.0}
    info = mc.resolve_machine_inputs(m)
    assert info["estimated_fields"], "回退项必须列入 estimated_fields"
    assert "lane_cpu_cores" in info["estimated_fields"] or "cpu_per_lane" in str(info["estimated_fields"])
    assert info["cpu"]["per_lane_cpu_cores"] != 2.0, "不得回退到拍脑袋权重 2.0"
