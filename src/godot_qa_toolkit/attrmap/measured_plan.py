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


def read_calibration(root: str) -> tuple[dict, str]:
    """读项目根固定位置的 §SPEC-066 校准文件；缺失/非法返回空 dict。"""
    path = Path(root) / CALIBRATION_FILENAME
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, ""
    return (doc, str(path)) if isinstance(doc, dict) and doc else ({}, "")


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
    machine["measured_sources"]["mem_available_mib"] = (
        "measured kernel available memory (perf.sample_snapshot)")

    calib, calib_path = read_calibration(root)
    if calib:
        inputs = calib.get("formula_inputs", calib)
        for key in ("lane_cpu_cores", "lane_mem_mib", "reserve_mem_mib", "base_mem_mib"):
            if inputs.get(key) is not None:
                machine[key] = inputs[key]
                machine["measured_sources"][key] = (
                    f"measured calibration file {calib_path} (§SPEC-066 measured report)")

    # extra_engine 预留（政策值）加进公式侧基线占用；租约侧预算基线不含预留，
    # 两臂第 2 引擎补额即批即得（ADR-0034 §4）。
    inp = resolve_machine_inputs(machine, sample_cpu=False)
    cur_c = float(inp["cpu"]["current_cpu_cores"])
    budget_busy = round(cur_c + mbud.EXTRA_ENGINE_RESERVE_CORES, 4)
    machine["limit_cores"] = float(inp["cpu"]["limit_cores"])
    machine["cpu_busy_cores"] = budget_busy
    machine["lane_cpu_cores"] = float(inp["cpu"]["per_lane_cpu_cores"])
    machine["lane_mem_mib"] = float(inp["mem"]["per_lane_mem_mib"])
    # 内存侧 extra_engine 预留与 CPU 侧同构（ADR-0034 §4）：公式侧保留需求加
    # 2 份每路内存，租约侧 params.reserve_mib 仍用实测值不扣——账上恒留 2 份
    # 给两臂第 2 引擎补额，不再被两臂承诺挤到 0。
    extra_mem_reserve = 2.0 * float(inp["mem"]["per_lane_mem_mib"])
    machine["reserve_mem_mib"] = round(float(inp["mem"]["reserve_mib"]) + extra_mem_reserve, 1)
    machine["lease_reserve_mem_mib"] = round(float(inp["mem"]["reserve_mib"]), 1)
    machine["base_mem_mib"] = float(inp["mem"]["base_mib"])
    machine.setdefault("measured_sources", {}).update({
        "limit_cores": inp["cpu"]["sources"]["limit_cores"],
        "cpu_busy_cores": (f"measured /proc/stat busy {cur_c} cores + extra_engine reserve "
                           f"{mbud.EXTRA_ENGINE_RESERVE_CORES} cores (policy value, ADR-0034)"),
        "lane_cpu_cores": inp["cpu"]["sources"]["per_lane_cpu_cores"],
        "lane_mem_mib": inp["mem"]["sources"]["per_lane_mem_mib"],
        "reserve_mem_mib": inp["mem"]["sources"]["reserve_mib"],
        "base_mem_mib": inp["mem"]["sources"]["base_mib"],
    })
    machine["estimated_fields_note"] = sorted(set(inp["estimated_fields"]))
    return machine


def stabilize_plan_for_checkpoint(root: str, plan: dict) -> dict:
    """断点未清（含已完成腿）时沿用上一轮批大小划分与并发宽，保证
    `_leg_ck_key`（单元集合哈希）精确命中已完成批，不漂移重跑。"""
    from godot_qa_toolkit.runplan.batch_policy import resume_der_from_sizes

    ledger_dir = Path(root) / ".qa-cache" / "ledger-v1"
    try:
        prog = json.loads((ledger_dir / "renew-progress.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return plan
    done = prog.get("done") if isinstance(prog, dict) else None
    if not isinstance(done, dict) or not done:
        return plan
    try:
        prev = json.loads((ledger_dir / "renew-batch-plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return plan
    bd = plan.get("batch_derivation") or {}
    resumed_any = False
    for arm, key_sizes, key_slots, key_batches, key_bs in (
            ("gut", "gut_batch_sizes", "gut_parallelism", "gut_batches", "gut_batch_size"),
            ("gh", "gh_batch_sizes", "gh_shards", "gherkin_batches", "gherkin_batch_size")):
        der = bd.get(arm) or {}
        sizes = prev.get(key_sizes) or []
        slots = int(prev.get(key_slots) or 0)
        if not sizes or slots <= 0 or int(der.get("n") or 0) != sum(int(s) for s in sizes):
            continue
        new_der = resume_der_from_sizes(
            sizes, min(slots, int(der.get("workers") or slots)), der)
        bd[arm] = new_der
        plan[key_batches] = new_der["batches"]
        plan[key_bs] = new_der["batch_size"]
        plan[key_slots] = new_der["workers"]
        resumed_any = resumed_any or bool(new_der.get("resumed_checkpoint_plan"))
    if resumed_any:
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
