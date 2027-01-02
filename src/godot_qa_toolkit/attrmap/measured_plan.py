"""§SPEC-065/B06e-1：续新实测并发规划（规划侧职责单源）。

从 `ledger_cycle`（800 行红线内腾空间）整体搬入的完整职责块，按 Owner
2026-12-31 裁决以显式参数与显式文件路径实现：校准只读项目根固定文件
``.gqt-measured-budget.json``（§SPEC-066 采集脚本产物），不写进程环境变量、
不写运行时快照、不缓存；实测参数对象经 ``plan["measured_budget_params"]``
显式传给执行链（RunOptions → perf_req → build_plan）。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.gutexec import measured_budget as mbud

CALIBRATION_FILENAME = ".gqt-measured-budget.json"


def math_ceil(v: float) -> int:
    import math
    return max(1, int(math.ceil(float(v))))


def read_calibration(root: str) -> tuple[dict, str]:
    """读项目根固定位置的 §SPEC-066 校准文件；缺失/非法返回空 dict。"""
    path = Path(root) / CALIBRATION_FILENAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, ""
    return (doc, str(path)) if isinstance(doc, dict) and doc else ({}, "")


def _apply_calibration_overrides(machine: dict, calib: dict, calib_path: str) -> tuple[float, float | None]:
    """把校准文件实测值按统一键名写入 `machine` 并标 `measured calibration file`。"""
    if not calib:
        return 0.0, None
    inputs = calib.get("formula_inputs", calib)
    for ck, mk in (("lane_cpu_cores", "lane_cpu_cores"),
                   ("per_lane_mem_mib", "lane_mem_mib"),
                   ("reserve_mem_mib", "reserve_mem_mib"),
                   ("base_mem_mib", "base_mem_mib")):
        if inputs.get(ck) is not None:
            machine[mk] = float(inputs[ck])
            machine["measured_sources"][mk] = (
                f"measured calibration file {calib_path} (§SPEC-066 measured report, key {ck})")
    calib_p95 = float(inputs["lane_cpu_p95_cores"]) if inputs.get("lane_cpu_p95_cores") is not None else None
    if calib_p95 is not None:
        machine["lane_cpu_p95_cores"] = calib_p95
        machine["measured_sources"]["lane_cpu_p95_cores"] = (
            f"measured calibration file {calib_path} (§SPEC-066 lane_cpu_p95_cores)")
    extra_res = float(inputs.get("reserve_mem_mib") or 0.0) if calib.get("reserve_semantics") == "extra_margin" else 0.0
    return extra_res, calib_p95


def _reserve_source_label(calib_extra_reserve: float, extra_mem_reserve: float, per_lane_mem: float) -> str:
    if calib_extra_reserve > 0:
        return (f"calibration extra safety margin {calib_extra_reserve} MiB + extra_engine reserve "
                f"{extra_mem_reserve:.1f} MiB (2x per-lane memory, policy value ADR-0034; kernel "
                f"kernel available memory already nets out other processes)")
    return (f"extra_engine reserve {extra_mem_reserve:.1f} MiB (2x per-lane memory {per_lane_mem:.1f}, "
            f"policy value ADR-0034; extra margin 0, kernel available memory already nets out others)")


def machine_for_plan(root: str, prior_costs: dict) -> dict:
    """组装续新规划的机器实测输入快照（含实测回填与逐项出处）。"""
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.measurement.renew_runtime import measure_machine_snapshot
    from godot_qa_toolkit.runplan.measured_capacity import (
        measure_cpu_busy_cores, resolve_machine_inputs)

    machine = measure_machine_snapshot(
        godot_bin=engine.godot_command(), project_root=root)
    prior_rss = (prior_costs or {}).get("peak_child_rss_mib")
    if prior_rss:
        bare_rss = machine.get("engine_rss_mib")
        machine["engine_rss_mib"] = prior_rss
        machine["sources"]["engine_rss_mib"] = (
            f"prior-run child peak RSS via RUSAGE_CHILDREN.ru_maxrss "
            f"(real runs; bare-boot RSS was {bare_rss} MiB)")
    lim_c = float(machine.get("cpu_effective_cores") or machine.get("cpu_count") or 1)
    busy_c, busy_src = measure_cpu_busy_cores(limit_cores=lim_c)
    machine["cpu_busy_cores"] = busy_c
    machine.setdefault("measured_sources", {})["cpu_busy_cores"] = busy_src
    machine["measured_sources"]["mem_available_mib"] = "measured kernel available memory (perf.sample_snapshot)"
    calib, calib_path = read_calibration(root)
    calib_extra_reserve, calib_p95 = _apply_calibration_overrides(machine, calib, calib_path)
    inp = resolve_machine_inputs(machine, sample_cpu=False)
    cur_c = float(inp["cpu"]["current_cpu_cores"])
    per_lane_mem = float(inp["mem"]["per_lane_mem_mib"])
    extra_mem_reserve = 2.0 * per_lane_mem
    machine["limit_cores"] = float(inp["cpu"]["limit_cores"])
    machine["cpu_busy_cores"] = round(cur_c, 4)
    machine["lane_cpu_cores"] = float(inp["cpu"]["per_lane_cpu_cores"])
    machine["lane_mem_mib"] = per_lane_mem
    machine["lease_weight_per_lane"] = math_ceil(calib_p95) if calib_p95 is not None else 2.0
    machine["reserve_mem_mib"] = round(calib_extra_reserve + extra_mem_reserve, 1)
    machine["lease_reserve_mem_mib"] = round(calib_extra_reserve, 1)
    machine["base_mem_mib"] = float(inp["mem"]["base_mib"])
    ms = machine["measured_sources"]
    ms.update({
        "limit_cores": inp["cpu"]["sources"]["limit_cores"],
        "cpu_busy_cores": inp["cpu"]["sources"]["current_cpu_cores"],
        "lane_cpu_cores": inp["cpu"]["sources"]["per_lane_cpu_cores"],
        "lane_mem_mib": inp["mem"]["sources"]["per_lane_mem_mib"],
        "reserve_mem_mib": _reserve_source_label(calib_extra_reserve, extra_mem_reserve, per_lane_mem),
        "base_mem_mib": inp["mem"]["sources"]["base_mib"],
        "lease_weight_per_lane": (f"measured calibration p95 ceil ({calib_p95})" if calib_p95 is not None
                                  else "lease-only static prior weight fallback 2 (ADR-0030, conservative engine concurrency)"),
    })
    if calib and calib_extra_reserve >= 0.0:
        # N1：使四项校准输入在 ms 中来源都显式写明出自校准文件（含 extra_margin=0 情形）
        ms["reserve_mem_mib"] = (f"measured calibration file {calib_path} (key reserve_mem_mib={calib_extra_reserve}) + "
                                 + ms["reserve_mem_mib"])
    machine["estimated_fields_note"] = sorted(set(inp["estimated_fields"]))
    return machine


def _read_json_obj(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _arm_resume_ready(der: dict, sizes: list, slots: int) -> bool:
    if not sizes:
        return False
    if slots <= 0:
        return False
    return int(der.get("n") or 0) == sum(int(s) for s in sizes)


def _resume_arm_plan(plan: dict, bd: dict, prev: dict, arm: str, key_sizes: str,
                     key_slots: str, key_batches: str, key_bs: str) -> bool:
    from godot_qa_toolkit.runplan.batch_policy import resume_der_from_sizes

    der = bd.get(arm) or {}
    sizes = prev.get(key_sizes) or []
    slots = int(prev.get(key_slots) or 0)
    if not _arm_resume_ready(der, sizes, slots):
        return False
    new_der = resume_der_from_sizes(sizes, min(slots, int(der.get("workers") or slots)), der)
    bd[arm] = new_der
    plan[key_batches] = new_der["batches"]
    plan[key_bs] = new_der["batch_size"]
    plan[key_slots] = new_der["workers"]
    return bool(new_der.get("resumed_checkpoint_plan"))


def stabilize_plan_for_checkpoint(root: str, plan: dict) -> dict:
    """断点未清（含已完成腿）时沿用上一轮批大小划分与并发宽，保证
    `_leg_ck_key`（单元集合哈希）精确命中已完成批，不漂移重跑。"""
    ledger_dir = Path(root) / ".qa-cache" / "ledger-v1"
    prog = _read_json_obj(ledger_dir / "renew-progress.json")
    done = prog.get("done")
    if not isinstance(done, dict) or not done:
        return plan
    prev = _read_json_obj(ledger_dir / "renew-batch-plan.json")
    if not prev:
        return plan
    bd = dict(plan.get("batch_derivation") or {})
    resumed_any = _resume_arm_plan(plan, bd, prev, "gut", "gut_batch_sizes",
                                   "gut_parallelism", "gut_batches", "gut_batch_size")
    resumed_gh = _resume_arm_plan(plan, bd, prev, "gh", "gh_batch_sizes",
                                  "gh_shards", "gherkin_batches", "gherkin_batch_size")
    if resumed_any or resumed_gh:
        plan["resumed_checkpoint_batches"] = True
        plan["batch_derivation"] = bd
    return plan


def build_measured_concurrency(root: str, shard_width, gherkin_shards, runner,
                               n_gut: int, n_gh: int, map_contract_fn) -> tuple:
    """默认真实路径的实测并发规划（原 `ledger_cycle._measured_concurrency` 全职责）。"""
    from godot_qa_toolkit.measurement import renew_exec
    from godot_qa_toolkit.runplan.budget import optimal_renew_plan

    prior_costs = renew_exec.prior_unit_costs(Path(root) / ".qa-cache" / "ledger-v1")
    has_explicit = renew_exec.has_explicit_width(shard_width, gherkin_shards)
    auto_path = (not has_explicit) and (runner is None)
    if not auto_path:
        return map_contract_fn(shard_width, gherkin_shards)
    machine = machine_for_plan(root, prior_costs)
    plan = optimal_renew_plan(
        machine=machine,
        unit_costs=renew_exec.plan_unit_costs(prior_costs, machine),
        n_gut=n_gut,
        n_gh=n_gh)
    plan["mode"] = "measured_budget"
    plan = stabilize_plan_for_checkpoint(root, plan)
    plan["machine"] = machine
    plan["prior_unit_costs"] = prior_costs
    params = mbud.from_machine(machine)
    plan["measured_budget_params"] = params.as_request_dict()
    return plan["gut_parallelism"], plan["gherkin_parallelism"], plan
