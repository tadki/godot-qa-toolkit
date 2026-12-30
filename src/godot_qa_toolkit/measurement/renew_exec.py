"""D-013 返工第②步：续新闭环执行编排、预算规划辅助与 outcome 指标组装。

闭环内部腿函数（``gut_part_fn``/``gh_part_fn``）以参数注入，本模块不依赖
attrmap 内部模块——保持跨域单向无环（D4）。所有规划参数与耗时/并发指标
带来源披露（§SPEC-044 / §SPEC-045）。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path
import resource
import tempfile
import time

from godot_qa_toolkit.digest import canonical_sha256


def _l(v) -> list:
    return list(v) if v else []


def accepted_kwargs(fn, extra: dict) -> dict:
    """只向接受对应参数（或 **kw）的 runner 方法传新增可选参数——既有窄
    签名假 runner 不受新可选参数影响。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(extra)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(extra)
    return {k: v for k, v in extra.items() if k in params}


def run_arms_parallel(gut_call, gh_call, run_gh: bool) -> tuple:
    """两臂并发执行（走 runplan budget.fanout 统一扇出原语——池实现在
    gutexec/_perf_run 允许文件，本模块零自建池）。"""
    if not run_gh:
        return gut_call(), None
    from godot_qa_toolkit.runplan import budget as rpb

    results = rpb.fanout([gut_call, gh_call], 2, lambda call: call())
    return results[0], results[1]


def plan_info_num(d: dict, key: str) -> float:
    v = d.get(key)
    return float(v) if v is not None else 0.5


def exec_cycle_legs(root, split, inst_targets, timeout_s, gut_dirs, recipe,
                    runner_eff, gh_keys, budget, gut_workers, gh_shards,
                    plan_info, no_to, stall_s, templates, ckpt, run_uuid,
                    gut_tmp: str, gut_part_fn, gh_part_fn) -> tuple:
    """GUT 臂与 feature 臂并发执行并计时。返回 (fg, csv_paths, fgh, arm_times)。
    `gut_tmp` 生命周期归调用方管（须等 CSV 收割完成后才清理）。"""
    common = {"no_timeout": no_to, "stall_s": stall_s, "templates": templates}
    ckpt_gut = ckpt.namespaced("gut")
    ckpt_gh = ckpt.namespaced("gh")
    is_plan = plan_info.get("mode") == "measured_budget"
    g_num = plan_info.get("gut_batches") if is_plan else None
    h_num = plan_info.get("gherkin_batches") if is_plan else None
    arm_times: dict = {}

    def _gut_call():
        t = time.monotonic()
        try:
            return gut_part_fn(
                root, runner_eff, split, inst_targets, timeout_s, gut_dirs,
                recipe, gut_tmp, workers=gut_workers, budget=budget,
                num_batches=g_num,
                **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gut))
        finally:
            arm_times["gut_arm_s"] = round(time.monotonic() - t, 3)

    def _gh_call():
        t = time.monotonic()
        try:
            return gh_part_fn(
                root, runner_eff, gh_keys, inst_targets, timeout_s, recipe,
                shards=gh_shards, budget=budget, num_batches=h_num,
                **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gh))
        finally:
            arm_times["gh_arm_s"] = round(time.monotonic() - t, 3)

    (fg, csv_paths), fgh = run_arms_parallel(_gut_call, _gh_call, bool(gh_keys))
    arm_times["gut_prep_s"] = (float(fg.get("prep_s") or 0.0)
                               if isinstance(fg, dict) else 0.0)
    arm_times["gh_prep_s"] = (float(fgh.get("prep_s") or 0.0)
                              if isinstance(fgh, dict) else 0.0)
    return fg, csv_paths, fgh, arm_times


def shared_templates_once(root: str, inst_targets: list, recipe: dict) -> dict:
    """一次建账/续新内两臂共用同一份插桩模板（插桩准备不逐腿/逐臂重做）。"""
    if not inst_targets:
        return {}
    from godot_qa_toolkit.measurement import increment_runner as ir

    abs_targets = [str(Path(root) / r.removeprefix("res://")) for r in inst_targets]
    return ir.prepare_attr_templates(root, abs_targets, recipe, False)


def has_explicit_width(shard_width, gherkin_shards) -> bool:
    if shard_width is not None or gherkin_shards is not None:
        return True
    return bool(os.environ.get("GQT_MAP_SHARD_WIDTH")) or bool(
        os.environ.get("GQT_MAP_GHERKIN_SHARDS"))


def measured_machine_for_plan(root: str, prior_costs: dict) -> dict:
    from godot_qa_toolkit.gutexec import engine
    from godot_qa_toolkit.measurement.renew_runtime import measure_machine_snapshot

    machine = measure_machine_snapshot(
        godot_bin=engine.godot_command(), project_root=root)
    prior_rss = prior_costs.get("peak_child_rss_mib")
    if prior_rss:
        bare_rss = machine.get("engine_rss_mib")
        machine["engine_rss_mib"] = prior_rss
        machine["sources"]["engine_rss_mib"] = (
            f"prior-run child peak RSS via RUSAGE_CHILDREN.ru_maxrss "
            f"(real runs; bare-boot RSS was {bare_rss} MiB)")
    return machine


def prior_unit_costs(ledger_dir: Path) -> dict:
    p = Path(ledger_dir) / "renew-unit-costs.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_unit_costs(gut_s: float, gh_s: float, n_gut: int, n_gh: int,
                    ledger_dir: Path) -> None:
    if n_gut <= 0 and n_gh <= 0:
        return
    doc = {
        "source": "measured arm exec wall (minus prep) / units this run",
        "gut_unit_s": round(gut_s / max(1, n_gut), 4) if n_gut else None,
        "gh_unit_s": round(gh_s / max(1, n_gh), 4) if n_gh else None,
        "peak_child_rss_mib": round(
            resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 1),
    }
    p = Path(ledger_dir) / "renew-unit-costs.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def source_digest(root: str, inst_targets: list) -> str:
    h = hashlib.sha256()
    for rel in sorted(inst_targets):
        p = Path(root) / rel.removeprefix("res://")
        h.update(rel.encode("utf-8"))
        try:
            h.update(hashlib.sha256(p.read_bytes()).hexdigest().encode("ascii"))
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


def make_checkpoint(path: Path, payload: dict, *, run_seed: str):
    from godot_qa_toolkit.measurement.renew_runtime import RenewCheckpoint

    return RenewCheckpoint(path, fingerprint=canonical_sha256(payload),
                           run_uuid=str(run_seed), enabled=True)


def compute_stall_s(machine: dict, prior_costs: dict, templates_wall_s: float = 0.0):
    """无进展挂死容忍窗口：由实测墙钟推导（不硬编码秒数上限）。
    取四项实测值的加权上界：20×实测引擎裸启墙钟、2×上次实测 GUT 单脚本单位耗时、
    4×本次实测插桩模板准备墙钟；倍率均为「允许正常冷启动/准备波动的安全倍数」
    （政策倍率，非墙钟预算上限）。仅当注入假 runner 时以上实测全为 0，退回
    1.0s 并在来源串显式披露退化来源。返回 ``(stall_s, source_str)``。"""
    boot_wall = float((machine or {}).get("rss_measure_wall_s") or 0.0)
    unit_gut = float((prior_costs or {}).get("gut_unit_s") or 0.0)
    tpl_s = float(templates_wall_s or 0.0)
    vals = [20.0 * boot_wall, 2.0 * unit_gut, 4.0 * tpl_s]
    top = max(vals)
    if top <= 0:
        return 1.0, "fallback 1.0s (all measured inputs zero; injected mock runner only)"
    return round(top, 2), (
        f"max(20x boot_wall={boot_wall:.3f}s, 2x prior_gut_unit={unit_gut:.3f}s, "
        f"4x templates_wall={tpl_s:.3f}s) = {top:.2f}s (all from measured walls)")


def limits_block(timeout_s, renew_budget_s, has_b: bool, no_to: bool,
                 stall_s: float) -> dict:
    if has_b:
        bsrc = "explicit renew_budget_s"
    elif not no_to:
        bsrc = "runplan derived max(60, 4*timeout_s)"
    else:
        bsrc = "none (explicit only)"
    return {
        "timeout_enabled": not no_to,
        "timeout_s": (None if no_to else timeout_s),
        "budget_enabled": (has_b or not no_to),
        "renew_budget_s": (int(renew_budget_s) if has_b and renew_budget_s is not None else None),
        "budget_source": bsrc,
        "hang_stall_guard_s": (stall_s if no_to else None),
        "source": ("explicit_only" if no_to else "explicit timeout_s passed"),
    }


def parallelism_out(sw, sw_s: str, gh, gh_s: str, sl, sl_s: str,
                    gut_eff=None, gh_eff=None) -> dict:
    return {"shard_width": sw, "shard_width_source": sw_s,
            "gherkin_shards": gh, "gherkin_shards_source": gh_s,
            "gut_parallelism": int(gut_eff if gut_eff is not None else sw),
            "gherkin_parallelism": int(gh_eff if gh_eff is not None else gh),
            "global_godot_slots": sl, "global_godot_slots_source": sl_s}


def executor_out(channel: str, full_flag: bool) -> dict:
    return {"channel": channel,
            "full_arms": ({"gut_full": "all_stale"} if full_flag else {}),
            "threshold": 30}


def outcome(*, fresh: bool, already_fresh: bool, channel: str, full_flag: bool,
            parallelism: dict, selected_scripts=None, instrumented_files=None,
            extra_executor: dict | None = None) -> dict:
    executor = executor_out(channel, full_flag)
    if extra_executor:
        executor.update(extra_executor)
    return {
        "fresh": bool(fresh), "already_fresh": bool(already_fresh),
        "parallelism": parallelism,
        "executor": executor,
        "selected_scripts": sorted(_l(selected_scripts)),
        "instrumented_files": sorted(_l(instrumented_files)),
    }


def parallelism_block(par_base: dict, plan_info: dict, gut_workers, gh_shards,
                      fg, fgh) -> dict:
    par = dict(par_base)
    par["gut_requested_workers"] = gut_workers
    par["gherkin_requested_shards"] = gh_shards
    par["budget_plan"] = plan_info
    if isinstance(fg, dict) and fg.get("parallelism") is not None:
        par["gut_parallelism"] = int(fg["parallelism"])
    if isinstance(fgh, dict) and fgh.get("parallelism") is not None:
        par["gherkin_parallelism"] = int(fgh["parallelism"])
    if plan_info.get("mode") == "measured_budget":
        par["shard_width"] = gut_workers
        par["shard_width_source"] = "measured_budget(optimal_renew_plan)"
        par["gherkin_shards"] = gh_shards
        par["gherkin_shards_source"] = "measured_budget(optimal_renew_plan)"
    return par
