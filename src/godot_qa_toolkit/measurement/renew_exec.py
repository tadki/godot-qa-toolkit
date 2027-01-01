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
import shutil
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


def _batch_plan_state_path(root: str) -> Path:
    return Path(root) / ".qa-cache" / "ledger-v1" / "renew-batch-plan.json"


def record_round_batch_plan(root: str, ckpt, plan_info: dict,
                            gut_workers, gh_shards) -> None:
    """记录本轮两臂批大小计划（断点未清时的下一轮恢复原批划分用；
    与断点同生命周期：断点 clear 后不再被恢复逻辑采用）。"""
    del ckpt  # 仅要求在断点生命周期内调用；状态文件路径由 root 显式给出
    bd = (plan_info or {}).get("batch_derivation") or {}
    doc = {
        "gut_batch_sizes": (bd.get("gut") or {}).get("batch_sizes_plan") or [],
        "gh_batch_sizes": (bd.get("gh") or {}).get("batch_sizes_plan") or [],
        "gut_parallelism": int(gut_workers or 0),
        "gh_shards": int(gh_shards or 0),
    }
    p = _batch_plan_state_path(root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc), encoding="utf-8")
    except OSError:
        pass


def exec_cycle_legs(root, split, inst_targets, timeout_s, gut_dirs, recipe,
                    runner_eff, gh_keys, budget, gut_workers, gh_shards,
                    plan_info, no_to, stall_s, templates, ckpt, run_uuid,
                    gut_tmp: str, gut_part_fn, gh_part_fn) -> tuple:
    """GUT 臂与 feature 臂并发执行并计时。返回 (fg, csv_paths, fgh, arm_times)。
    `gut_tmp` 生命周期归调用方管（须等 CSV 收割完成后才清理）。"""
    if plan_info.get("mode") == "measured_budget" and plan_info.get("total_slots") == 0:
        from godot_qa_toolkit.map_errors import MapContractError
        raise MapContractError(
            "measured budget capacity is zero lanes (not amplified): "
            + str(plan_info.get("zero_capacity_reason")
                  or (plan_info.get("capacity") or {}).get("zero_reason") or "no positive headroom"))
    common = {"no_timeout": no_to, "stall_s": stall_s, "templates": templates}
    ckpt_gut = ckpt.namespaced("gut")
    ckpt_gh = ckpt.namespaced("gh")
    is_plan = plan_info.get("mode") == "measured_budget"
    g_num = plan_info.get("gut_batches") if is_plan else None
    h_num = plan_info.get("gherkin_batches") if is_plan else None
    arm_times: dict = {}
    if is_plan:
        record_round_batch_plan(root, ckpt, plan_info, gut_workers, gh_shards)
    g_sizes = ((plan_info.get("batch_derivation") or {}).get("gut") or {}).get("batch_sizes_plan") or []
    h_sizes = ((plan_info.get("batch_derivation") or {}).get("gh") or {}).get("batch_sizes_plan") or []
    g_first = (not ((plan_info.get("batch_derivation") or {}).get("gut") or {}).get("resumed_checkpoint_plan")) and bool(g_sizes)

    def _gut_call():
        t = time.monotonic()
        try:
            if is_plan and g_sizes and list(split.get("gut_scripts") or []):
                f_out, cp_out = gut_part_fn(
                    root, runner_eff, split, inst_targets, timeout_s, gut_dirs,
                    recipe, gut_tmp, workers=gut_workers, budget=budget,
                    num_batches=len(g_sizes),
                    explicit_batch_sizes=g_sizes,
                    measured_params=plan_info.get("measured_budget_params"),
                    **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gut))
                if g_first and isinstance(f_out, dict):
                    f_out["first_run_sample_groups"] = True
                return f_out, cp_out
            return gut_part_fn(
                root, runner_eff, split, inst_targets, timeout_s, gut_dirs,
                recipe, gut_tmp, workers=gut_workers, budget=budget,
                num_batches=g_num,
                measured_params=plan_info.get("measured_budget_params"),
                **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gut))
        finally:
            arm_times["gut_arm_s"] = round(time.monotonic() - t, 3)

    def _gh_call():
        t = time.monotonic()
        try:
            if is_plan and h_sizes and gh_keys:
                return gh_part_fn(
                    root, runner_eff, gh_keys, inst_targets, timeout_s, recipe,
                    shards=gh_shards, budget=budget, num_batches=len(h_sizes),
                    explicit_batch_sizes=h_sizes,
                    measured_params=plan_info.get("measured_budget_params"),
                    **dict(common, run_uuid=run_uuid, leg_checkpoint=ckpt_gh))
            return gh_part_fn(
                root, runner_eff, gh_keys, inst_targets, timeout_s, recipe,
                shards=gh_shards, budget=budget, num_batches=h_num,
                measured_params=plan_info.get("measured_budget_params"),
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
    workers = ir._parallel_workers_from_env()
    # §SPEC-076①（停点 B 二审第 6 项，D-020）：并行只在目标文件数达到
    # 阈值时启用——量测：mid 90 文件并行回归（3.16 vs 2.69s）、small 26
    # 文件并行回归（3.28 vs 2.43s），池构建+序列化开销 ~1.3s 在小解析
    # 量下吃掉收益；KOL 全量 429 大文件（单文件 ~200ms）远超阈值。
    # GQT_TEMPLATE_PARALLEL_WORKERS=0 强制串行、正整数覆盖默认并发。
    if workers > 0 and len(abs_targets) >= ir.TEMPLATE_PARALLEL_MIN_FILES:
        from godot_qa_toolkit.gutexec import _perf_run

        ir.set_template_executor_factory(
            _perf_run.budgeted_pool_factory(_perf_run.attr_template_process_pool))
    else:
        ir.set_template_executor_factory(None)
    return ir.prepare_attr_templates(root, abs_targets, recipe, False)


def has_explicit_width(shard_width, gherkin_shards) -> bool:
    if shard_width is not None or gherkin_shards is not None:
        return True
    return bool(os.environ.get("GQT_MAP_SHARD_WIDTH")) or bool(
        os.environ.get("GQT_MAP_GHERKIN_SHARDS"))


def prior_unit_costs(ledger_dir: Path) -> dict:
    p = Path(ledger_dir) / "renew-unit-costs.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def evaluate_fit_quality(sums: dict) -> tuple:
    """§SPEC-057④ 拟合良态门槛：样本须含批大小相差 ≥2 倍的两组、每组 ≥2 个样本。

    不满足时返回 ``(False, 原因)``，调用方保持未拟合并如实披露（噪声斜率不得
    进入后续续新规划）。只差 1 的批大小（如 12 与 13）即被拒收。"""
    groups = {int(k): int(v[1]) for k, v in (sums or {}).items()
              if isinstance(v, list) and len(v) == 2 and int(k) > 0 and v[1] >= 2}
    qualified = [m for m, cnt in groups.items() if cnt >= 2]
    if len(qualified) < 2:
        return False, "need >=2 size groups with >=2 samples each"
    lo, hi = min(qualified), max(qualified)
    if hi < 2 * lo:
        return False, f"batch sizes too close (max/min={hi / max(1, lo):.2f} < 2)"
    return True, "ok"


def fit_unit_startup(pairs: list) -> tuple:
    """对 ``(批内单元数 m, 该批墙钟 s)`` 样本做一元最小二乘拟合 ``wall = c + u*m``。

    斜率 ``u`` 为边际单位执行成本、截距 ``c`` 为单进程冷启动开销——全部由真实
    腿墙钟样本拟合，无假定常数。少于 2 个不同批大小、或拟合出负斜率/负截距时
    返回 ``(None, None)``（调用方沿用上一轮实测值，不编造）。"""
    pts = [(float(m), float(w)) for m, w in pairs if m and w is not None and m > 0]
    if len({m for m, _ in pts}) < 2:
        return None, None
    mm = sum(m for m, _ in pts) / len(pts)
    mw = sum(w for _, w in pts) / len(pts)
    denom = sum((m - mm) ** 2 for m, _ in pts)
    if denom <= 0:
        return None, None
    u = sum((m - mm) * (w - mw) for m, w in pts) / denom
    c = mw - u * mm
    if u <= 0 or c < 0:
        return None, None
    return round(u, 6), round(c, 6)


def _size_sums(prior: dict, key: str, fg: dict) -> dict:
    """把本轮实测 ``leg_walls``/``leg_sizes`` 按批大小聚合为 ``{m: [wall和, 次数]}``。"""
    sums = {str(k): [float(v[0]), int(v[1])] for k, v in
            (prior.get(key) or {}).items() if isinstance(v, list) and len(v) == 2}
    walls = fg.get("leg_walls") if isinstance(fg, dict) else {}
    sizes = fg.get("leg_sizes") if isinstance(fg, dict) else {}
    walls = walls if isinstance(walls, dict) else {}
    sizes = sizes if isinstance(sizes, dict) else {}
    run_acc: dict = {}
    for lid, w in walls.items():
        m = int(sizes.get(lid) or 0)
        if m >= 1 and float(w) > 0:
            acc = run_acc.setdefault(m, [0.0, 0])
            acc[0] += float(w)
            acc[1] += 1
    for m, (tot, cnt) in run_acc.items():
        mean_w = tot / cnt
        prev = sums.get(str(m))
        if prev:
            prev[0] += mean_w * cnt
            prev[1] += cnt
        else:
            sums[str(m)] = [mean_w * cnt, cnt]
    return sums


def _fit_from_sums(sums: dict) -> tuple:
    pairs = [(int(k), v[0] / v[1]) for k, v in sorted(
        ((int(k), v) for k, v in sums.items() if v[1] > 0), key=lambda kv: kv[0])]
    return fit_unit_startup(pairs)


def plan_unit_costs(prior_costs: dict, machine: dict) -> dict:
    """给 ``optimal_renew_plan`` 准备带明确出处标签的单位成本/冷启动参数。

    已有实测拟合时直接沿用并标 measured 出处；首轮无历史时退回实测裸启墙钟并
    显式标 ``first-run estimate``（不伪装成实测批次拟合）。"""
    uc = dict(prior_costs or {})
    boot_wall = float((machine or {}).get("rss_measure_wall_s") or 0.0)
    for label in ("gut", "gh"):
        u, c = uc.get(f"{label}_unit_s"), uc.get(f"{label}_startup_s")
        has_fit = bool(uc.get(f"{label}_fit_at")) and u and u > 0 and c is not None
        if has_fit:
            uc[f"{label}_cost_source"] = "measured OLS fit of persisted leg walls/sizes"
        else:
            base_u = float(u) if u and float(u) > 0 else boot_wall
            if base_u <= 0:
                base_u = 0.01
            base_c = float(c) if c is not None else boot_wall
            uc[f"{label}_unit_s"] = round(base_u, 6)
            uc[f"{label}_startup_s"] = round(max(0.0, base_c), 6)
            if prior_costs.get("first_run_sample_done"):
                uc[f"{label}_cost_source"] = (
                    "estimated fallback after first-run sample plan (OLS fit not established; "
                    "estimated parameters marked estimated)")
            else:
                uc[f"{label}_cost_source"] = (
                    "first-run estimate (bare-boot wall recorded for reference only; "
                    "no prior leg fit yet — waves planned by fit-sample groups, not bare-boot)")
    return uc


def update_measured_costs(ledger_dir: Path, fg: dict, fgh: dict) -> dict:
    """成功提交后把实测腿墙钟/批大小累计进 ``renew-unit-costs.json`` 并拟合 u/c。"""
    prior = prior_unit_costs(ledger_dir)
    doc = dict(prior)
    doc["source"] = ("measured leg wall vs batch size running sums; OLS fit wall=c+u*m")
    for f in (fg, fgh):
        if isinstance(f, dict) and f.get("first_run_sample_groups"):
            doc["first_run_sample_done"] = True
    all_walls: list = []
    for f in (fg, fgh):
        if isinstance(f, dict):
            all_walls += [float(v) for v in (f.get("leg_walls") or {}).values()
                          if isinstance(v, (int, float)) and v > 0]
    prev_max = float(prior.get("max_leg_wall_s") or 0.0)
    doc["max_leg_wall_s"] = round(max([prev_max] + all_walls), 4)
    mean_legs = [sum(all_walls) / len(all_walls)] if all_walls else []
    prev_mean = prior.get("mean_leg_wall_s")
    if prev_mean and float(prev_mean) > 0:
        mean_legs.append(float(prev_mean))
    doc["mean_leg_wall_s"] = round(max(mean_legs) if mean_legs else 0.0, 4)
    for label, key_sums, key_u, key_c, fg_d in (
            ("gut", "gut_size_sums", "gut_unit_s", "gut_startup_s", fg),
            ("gh", "gh_size_sums", "gh_unit_s", "gh_startup_s", fgh)):
        sums = _size_sums(prior, key_sums, fg_d or {})
        doc[key_sums] = sums
        ok, reason = evaluate_fit_quality(sums)
        if not ok:
            # §SPEC-057④：样本不足/无良态差异时保持未拟合（沿用历史值），如实披露
            doc[f"{label}_fit_skipped_reason"] = reason
            continue
        u, c = _fit_from_sums(sums)
        if u is not None and c is not None:
            doc[key_u], doc[key_c] = u, c
            doc[f"{label}_fit_at"] = time.time()
            doc.pop(f"{label}_fit_skipped_reason", None)
        else:
            doc[f"{label}_fit_skipped_reason"] = "ols fit rejected (non-positive slope/intercept)"
    doc["peak_child_rss_mib"] = round(
        resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 1)
    p = Path(ledger_dir) / "renew-unit-costs.json"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"write renew-unit-costs failed ({p}): {exc}") from exc
    return doc


def cleanup_harvest_dirs(root: str) -> int:
    """成功提交后清理 ``.qa-cache/runplan-harvest`` 下历次收割目录，返回清理个数。"""
    base = Path(root) / ".qa-cache" / "runplan-harvest"
    if not base.is_dir():
        return 0
    removed = 0
    for child in sorted(base.iterdir()):
        if child.is_dir():
            shutil.rmtree(child)
            removed += 1
        elif child.is_file():
            child.unlink()
            removed += 1
    return removed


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
    """无进展挂死容忍窗口：全部由实测墙钟推导，且随缓存命中不退化（§SPEC-045）。

    锚定实测完整腿墙钟（`max_leg_wall_s`/`mean_leg_wall_s`，持久化历次真实单批
    墙钟，不随 prepcache 命中归零）：4×历史最慢单批墙钟（正常腿整批跑完都不超它，
    静默 4 倍时长必为挂死）+ 20×实测裸启墙钟 + 10×模板准备墙钟的较大者。
    倍率为安全余量政策值，非硬编码秒数上限；全零仅 mock runner 时退 1.0s 披露。"""
    pc = prior_costs or {}
    boot_wall = float((machine or {}).get("rss_measure_wall_s") or 0.0)
    max_leg = float(pc.get("max_leg_wall_s") or 0.0)
    mean_leg = float(pc.get("mean_leg_wall_s") or 0.0)
    tpl_s = float(templates_wall_s or 0.0)
    vals = [20.0 * boot_wall, 4.0 * max_leg, 4.0 * mean_leg, 10.0 * tpl_s]
    top = max(vals)
    if top <= 0:
        return 1.0, "fallback 1.0s (all measured inputs zero; injected mock runner only)"
    return round(top, 2), (
        f"max(20x boot_wall={boot_wall:.3f}s, 4x max_leg_wall={max_leg:.3f}s, "
        f"4x mean_leg_wall={mean_leg:.3f}s, 10x templates_wall={tpl_s:.3f}s) = {top:.2f}s "
        "(all from measured walls; cache-hit immune)")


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
