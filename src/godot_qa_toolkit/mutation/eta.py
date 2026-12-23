"""静态 ETA（SEE-1754 §SPEC-001～006）：`gqt mutation --dry-run` 在
``summary.plan.eta`` 给出命令墙钟的静态耗时估算——不拉引擎、不改任何
执行行为；估算本身的计算量是常数级文件读取 + 算术（50 位点 <1s）。

原则（Owner 2026-12-15 裁决，SEE-1736 评论 ``01a27998-cd60``）：
第一准确、第二快、第三在合适的地点披露。

诚实性边界（description 高风险通道 1 / §SPEC-006）：
- 通道/工作量可判定 → ``status=estimated``（已知通道给 ``estimate_s``
  数值 + ``range_s`` 区间；通道未知只给保守包络 → ``estimate_s=null`` +
  宽 ``range_s``，不宣称三成精度）；
- 缺位点数 / 先验损坏 / 证据不足 → ``status=unavailable``，两个时长字段
  为 null、``reasons`` 具名；不伪造精确值。
- 运行中不可预知的 cold 降级只进 ``assumptions`` / 扩宽区间，不假装
  静态已知。

校准（§SPEC-004）：优先同文件 ``project_history``（``.qa-cache/
gqt-mutation-file-timing.json``，由正式 run 的 ``eta_actual`` 回填——
单写者 = 单文件 run 收尾点，dry-run 不写）；缺历史回退全局 cost-priors
的 ``per_mutant_s``；再缺用版本化缺省先验（``default_priors``）。
"""

from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path
import time

SCHEMA = "gqt-mutation-eta/1"
SCOPE = "command_wall"

# eta_actual 报告键集 schema 单源（§SPEC-034 键面，SEE-1770 收口）：base
# 七键恒在；dynamic 为可选键（在线判据快照在场才写）。串行写点
# （runner._record_eta_actual）经 make_eta_actual 构造，并行写点
# （executor._record_eta_actual_and_tail）以 update 保原地变更语义
# （分片透传的 eta_actual 键面不被覆盖丢弃）；分片 passthrough
# （merging._PASSTHROUGH_KEYS 的 "eta_actual" 条目）与文档键面以此为
# 单一出处。
ETA_ACTUAL_KEYS = ("scope", "wall_s", "channel", "jobs", "executed",
                   "baseline_source", "calibration_recorded")
ETA_ACTUAL_OPTIONAL_KEYS = ("dynamic",)


def make_eta_actual(*, scope: str, wall_s: float, channel: str, jobs: int,
                    executed: int, baseline_source: str,
                    calibration_recorded: bool,
                    dynamic: "dict | None" = None) -> dict:
    """eta_actual dict 的唯一构造点（键集 = schema；dynamic 缺省不写键）。"""
    ea = {"scope": scope, "wall_s": wall_s, "channel": channel,
          "jobs": jobs, "executed": executed,
          "baseline_source": baseline_source,
          "calibration_recorded": calibration_recorded}
    if dynamic is not None:
        ea["dynamic"] = dynamic
    return ea

FILE_TIMING_DIRNAME = ".qa-cache"
FILE_TIMING_FILENAME = "gqt-mutation-file-timing.json"
FILE_TIMING_MAX_SAMPLES = 24

# 缺省先验（标定来源：SEE-1736 只读调查实测——串行 cold 基线
# 19–71s/位点、并行腿 ~50–100s、地图 create 4–5 分钟、increment 30–60s、
# 惰性基线 ~7 分钟、导入秒级到 1 分钟；取区间中值偏保守）。
DEFAULT_PER_MUTANT_S = 45.0
DEFAULT_MAP_CREATE_S = 270.0
DEFAULT_MAP_INCREMENT_S = 45.0
DEFAULT_IMPORT_S = 60.0
DEFAULT_FARM_PROVISION_S = 95.0
# 校准 store 写锁等待上限（秒）：活锁（持有者存活）等待后放弃单条样本；
# 陈旧锁（持有者已死）立即回收，不受此限。monkeypatch 可覆盖（测试）。
_LOCK_TIMEOUT_S = 5.0
# §SPEC-029 修正页 C：经常性 CLI 相位（启动+计划+地图新鲜度检查）的版本化
# 小先验——Archi §028 实测约 3.4s（static_plan 1.45 + 地图检查 1.35 +
# 导入探测 0.39 + 解释器 0.19）。一次性准备（重新导入/地图续新）走既有
# 固定项，不进任何经常性历史中位数。
CLI_PHASE_RECURRING_S = 3.4

# SEE-1754 §SPEC-026（M 方案）：尾段（末次完成 → wall_s 终点的收尾段）
# 缺省先验与区间半宽——并行实测 0.17～0.66s（探针 5 条均值 0.36s），取
# 0.40s 略偏高不估短；常数在实现前预登记，看到 hold-out 后不再调。
TAIL_DEFAULT_S = 0.40
TAIL_HALF_WIDTH_S = 0.25

# 区间系数（乐观/保守乘子 + 未知通道包络；固定项不确定性并进 hi）。
RANGE_LO_KNOWN = 0.6
RANGE_HI_KNOWN = 1.6
RANGE_LO_ENVELOPE = 0.25
RANGE_HI_ENVELOPE = 4.0


def _file_timing_path(project_root: str) -> Path:
    return (Path(project_root) / FILE_TIMING_DIRNAME
            / FILE_TIMING_FILENAME)


def tail_prior(project_root: str, target_res: str,
               channel: str) -> "tuple[float, float, float, str]":
    """§SPEC-026/032 M2 尾段先验：同文件同通道「最近 ≤8 条」样本的
    post_run_s 中位数——先按存储旧→新时间序截断最近 8 条，再取中位数
    （旧实现按耗时排序取最长 8 条，语义错误）。无样本 → 版本化缺省
    0.40s ±0.25。返回 (tail_s, tail_lo, tail_hi, source)。"""
    history = load_file_leg(project_root, target_res)
    # §SPEC-029：尾段语义 = 末次完成 → run 结束的正时长——忽略 ≤0 样本
    # （r9 实证：跨基点差值可为负，负尾段会把估计拖短）。
    recent = [s for s in history
              if s.get("channel") == channel
              and s.get("post_run_s") is not None
              and float(s["post_run_s"]) > 0][-8:]
    values = [float(s["post_run_s"]) for s in recent]
    if values:
        srt = sorted(values)
        med = srt[len(srt) // 2]
        return round(med, 3), round(min(values), 3), round(max(values), 3), \
            "project_history"
    return TAIL_DEFAULT_S, TAIL_DEFAULT_S - TAIL_HALF_WIDTH_S, \
        TAIL_DEFAULT_S + TAIL_HALF_WIDTH_S, "default_priors"


def load_file_leg(project_root: str, target_res: str) -> "list[dict]":
    """同文件历史腿样本（旧→新）；缺失/损坏 = 空（调用方回退全局先验）。
    dry-run 只读；正式 run 收尾单写者（``record_file_leg``）。
    §SPEC-032 M3：损坏数值字段的条目整条跳过（float 抛异常会让 dry-run
    JSON 崩溃），全坏 → 空列表 → 调用方具名 unavailable/range-only。"""
    path = _file_timing_path(project_root)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get(target_res) if isinstance(raw, dict) else None
        if not isinstance(entries, list):
            return []
        out = []
        for e in entries:
            if not isinstance(e, dict):
                continue
            try:
                for k in ("leg_s", "post_run_s", "step_s",
                          "impl_overhead_s", "pre_impl_s"):
                    v = e.get(k)
                    if v is not None:
                        float(v)
            except (TypeError, ValueError):
                continue  # 损坏数值字段 → 整条跳过
            out.append(e)
        return out
    except (OSError, ValueError):
        return []


def _lock_holder_alive(lock: Path) -> bool:
    """锁持有者存活判定：锁内 pid > 0 且进程仍在（不可 signalling 也视为
    存在）；空/损坏内容或进程已死 → False（陈旧锁可回收）。"""
    holder = 0
    try:
        holder = int(lock.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        holder = 0
    if holder <= 0:
        return False
    try:
        os.kill(holder, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 存在但不可 signalling


def _acquire_file_timing_lock(tmp: Path, lock: Path, path: Path) -> bool:
    """原子 acquire：pid 先写进本进程专属临时件，再以硬链接原子入位——
    锁文件一旦出现即带完整 pid。旧 create-then-write 存在空窗：并发
    竞争者读到空锁内容会误判持有者已死并回收活锁（两个进程同时持锁
    → 读改写互踩丢样本）。os.link 对已存在目标原子失败，杜绝空窗；
    不支持硬链接的文件系统按既有 OSError 契约降级（放弃单条样本）。
    §SPEC-032（二轮 LOW）：陈旧锁可回收、活锁不抢——等待直至 deadline。
    返回 False = 放弃本条样本（超时）。"""
    import time as _t
    fd = os.open(str(tmp), os.O_CREAT | os.O_TRUNC | os.O_WRONLY)
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
    finally:
        os.close(fd)
    deadline = _t.monotonic() + _LOCK_TIMEOUT_S
    while True:
        try:
            os.link(str(tmp), str(lock))
            os.unlink(str(tmp))
            return True
        except FileExistsError:
            if not _lock_holder_alive(lock):
                try:
                    lock.unlink()
                except OSError:
                    pass
                continue
            if _t.monotonic() > deadline:
                print("mutation: eta file-timing lock timeout for "
                      f"{path} — continuing without this sample",
                      file=sys.stderr)
                return False
            _t.sleep(0.05)


def record_file_leg(project_root: str, target_res: str,
                    sample: dict) -> bool:
    """正式 run 收尾写同文件腿样本（单写者；最多保留 N 条旧→新）。
    写失败仅告警一次后放弃（校准是优化面，不得打破统一 JSON 契约）。
    §SPEC-032：多 worker 并发写同一 store——锁文件串行化读改写，
    防丢样本；仅 step/overhead 新字段的样本不拒收。"""
    leg_s = float(sample.get("leg_s") or 0)
    post_run_s = sample.get("post_run_s")
    pre_impl_s = sample.get("pre_impl_s")
    step_s = sample.get("step_s")
    if leg_s <= 0 and post_run_s is None and pre_impl_s is None \
            and step_s is None:
        return False
    if not target_res:
        return False
    path = _file_timing_path(project_root)
    lock = path.with_suffix(".json.lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"mutation: eta file-timing dir failed for {path}: {e} — "
              "continuing without per-file calibration", file=sys.stderr)
        return False
    tmp = path.with_suffix(f".json.lock-tmp-{os.getpid()}")
    try:
        acquired = _acquire_file_timing_lock(tmp, lock, path)
    except OSError as e:
        print(f"mutation: eta file-timing lock failed for {path}: {e} — "
              "continuing without per-file calibration", file=sys.stderr)
        return False
    finally:
        # 成功路径已在入位后删除本临时件；失败/超时路径在此兜底回收。
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    if not acquired:
        return False
    try:
        raw = {}
        if path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                raw = {}
        entries = [e for e in (raw.get(target_res) or [])
                   if isinstance(e, dict)] if isinstance(
                       raw.get(target_res), list) else []
        entries.append(dict(sample))
        raw[target_res] = entries[-FILE_TIMING_MAX_SAMPLES:]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".json.tmp-{os.getpid()}")
        tmp.write_text(json.dumps(raw, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError as e:
        print(f"mutation: eta file-timing write failed for {path}: {e} — "
              "continuing without per-file calibration", file=sys.stderr)
        return False
    finally:
        try:
            lock.unlink(missing_ok=True)
        except OSError:
            pass


def _rounds(executed: int, jobs: int) -> int:
    return max(1, math.ceil(executed / max(jobs, 1)))


def _median(vals: "list[float]") -> float:
    srt = sorted(vals)
    return srt[len(srt) // 2]


def _init_eta() -> dict:
    return {
        "schema": SCHEMA,
        "scope": SCOPE,
        "status": "unavailable",
        "estimate_s": None,
        "range_s": None,
        "channel": None,
        "baseline_source": None,
        "calibration_source": None,
        "sample_count": None,
        "dominant_factors": [],
        "assumptions": [],
        "reasons": [],
    }


def _channel_is_serial(priors: "dict | None", executed: int,
                       jobs_effective: int) -> bool:
    # 显式 jobs=1 = 用户请求串行（实跑单文件串行快路径）；仲裁只在
    # total > jobs 且小规模域内可能改判串行（cost_priors 同一门）。
    from . import cost_priors
    return (jobs_effective == 1
            or (executed > jobs_effective
                and cost_priors.prefers_serial_quiet(priors, executed,
                                                     jobs_effective)))


def _same_channel_legs(history: "list[dict]",
                       channel: str) -> "list[dict]":
    return [s for s in history
            if s.get("channel") == channel
            and (s.get("leg_s") or s.get("step_s"))]


def _no_same_channel_eta(eta: dict, channel: str) -> dict:
    """§SPEC-023：缺同文件同通道史 → unavailable 具名，不给假点估。"""
    eta["status"] = "unavailable"
    eta["reasons"].append(
        f"no same-channel ({channel}) per-file history for this face "
        "— slot_fixed / cross-channel priors are not identifiable "
        "(SEE-1754 §SPEC-023); run once to calibrate, or read the "
        "range-only envelope from summary.plan.eta of a dry-run")
    eta["calibration_source"] = None
    eta["sample_count"] = None
    return eta


def _add_fixed_terms(eta: dict, priors: "dict | None",
                     map_reason: "str | None", import_missing: bool,
                     prewarm_required: bool, baseline_warm: bool,
                     fixed_s: float) -> float:
    """§SPEC-003：地图续新 / 导入 / prewarm / 基线可静态判定的固定项
    （CLI 相位经常性先验由调用方先行计入）。"""
    # 基线阶段：cost-priors 有实测 baseline_s 时计入（暖基线复用轮没这条
    # 先验记录为 0 → 自然不计）；冷热不可静态判定时如实进 assumptions。
    priors_baseline = float((priors or {}).get("baseline_s") or 0.0)
    if priors_baseline > 0:
        fixed_s += priors_baseline
        eta["dominant_factors"].append({
            "factor": "baseline",
            "detail": f"baseline GUT stage (measured prior "
                      f"{priors_baseline:.1f}s; reused runs amortize it)",
            "added_s": priors_baseline})
    if not baseline_warm:
        eta["assumptions"].append(
            "baseline reuse vs cold not statically knowable — estimate "
            "assumes the measured-prior baseline stage runs")
    if map_reason == "map_missing":
        fixed_s += DEFAULT_MAP_CREATE_S
        eta["dominant_factors"].append({
            "factor": "map_create",
            "detail": "attribution map missing; prepare renews it "
                      "(create path, minutes-scale)",
            "added_s": DEFAULT_MAP_CREATE_S})
    elif map_reason is not None and map_reason.startswith("map_stale"):
        fixed_s += DEFAULT_MAP_INCREMENT_S
        eta["dominant_factors"].append({
            "factor": "map_increment",
            "detail": f"attribution map stale ({map_reason.split(':', 1)[1]}"
                      "); prepare renews it (increment path)",
            "added_s": DEFAULT_MAP_INCREMENT_S})
    if import_missing:
        fixed_s += DEFAULT_IMPORT_S
        eta["dominant_factors"].append({
            "factor": "import",
            "detail": "engine import cache missing; prepare imports "
                      "(seconds to ~1 minute)",
            "added_s": DEFAULT_IMPORT_S})
    if prewarm_required:
        eta["dominant_factors"].append({
            "factor": "prewarm",
            "detail": "prewarm proof absent; prepare warms slots",
            "added_s": 0.0})
    return fixed_s


def _add_work_term(eta: dict, same_channel: "list[dict]", channel: str,
                   executed: int, jobs_effective: int, leg_s: float,
                   project_root: str, target_res: "str | None",
                   farm_warm: bool, fixed_s: float) -> "tuple[float, float]":
    """工作量项（§SPEC-029 修正页 B）：返回 (fixed_s, work_s)——impl
    overhead / 尾段 / farm 平板并入 fixed_s，累加次序与旧实现逐句一致。"""
    # 并行公式使用 effective_jobs，非 dry-run 对外占位的 jobs=1；
    # 样本取近 ≤8 中位数而非最后一条；不同分片大小的腿不再混用
    # （step_s = Σ per-site 执行 / 位点数，天然按位点归一）。
    new_model = [e for e in same_channel
                 if e.get("step_s") is not None]
    tail_s: float = 0.0
    if channel == "parallel":
        tail_s, _lo, _hi, _src = tail_prior(project_root, target_res,
                                            channel)
    rounds = _rounds(executed, jobs_effective)
    if new_model:
        step_med = _median([float(e["step_s"]) for e in new_model][-8:])
        overh_vals = [float(e["impl_overhead_s"]) for e in new_model
                      if e.get("impl_overhead_s") is not None][-8:]
        overh_med = _median(overh_vals) if overh_vals else 0.0
        work_s = rounds * step_med
        fixed_s += overh_med
        eta["dominant_factors"].append({
            "factor": "impl_rounds_x_step",
            "detail": f"ceil({executed}/{jobs_effective})={rounds} "
                      f"round(s) x {step_med:.2f}s steady step + impl "
                      f"overhead {overh_med:.2f}s (worker/pool/slot "
                      f"boot, recent ≤8 median)"
                      + (f" + tail {tail_s:.2f}s" if tail_s else ""),
            "added_s": round(work_s + overh_med + tail_s, 2)})
        if tail_s:
            fixed_s += tail_s
    elif channel == "serial":
        work_s = executed * leg_s
        eta["dominant_factors"].append({
            "factor": "serial_vs_parallel",
            "detail": f"serial channel (arbitration or jobs=1): "
                      f"{executed} sites x {leg_s:.1f}s — serial legs are "
                      "3-8x slower than parallel",
            "added_s": work_s})
    else:
        work_s = rounds * leg_s
        eta["dominant_factors"].append({
            "factor": "sites_x_per_site",
            "detail": f"ceil({executed}/{jobs_effective})={rounds} "
                      f"round(s) x {leg_s:.1f}s/leg (parallel, "
                      f"jobs={jobs_effective})",
            "added_s": work_s})
        # farm 平板先验只在 slot 农场冷（无暖池证据）时计入——暖池在场
        # （KOL 常态 / 合成工程二次 run）实测近平零开销，平板 95s 会把
        # 初始估值打飞（§SPEC-021 教训）。
        if not farm_warm:
            eta["dominant_factors"].append({
                "factor": "slot_farm_provision",
                "detail": "warm-slot farm provisioning (cold farm)",
                "added_s": DEFAULT_FARM_PROVISION_S})
            fixed_s += DEFAULT_FARM_PROVISION_S
        # §SPEC-023：per-file 同通道腿已按执行位点均摊（含 slot 开销摊
        # 均），此时叠加 jobs×slot_fixed 属双重计费——只在 leg 来自全局
        # 先验（无 per-file 史，已 unavailable 不会到这）之外的场景……
        # 实际上走到这里的 leg 必有 per-file 史，slot_fixed 不再加。
    return fixed_s, work_s


def compute_eta(*, executed: "int | None",
                jobs_effective: "int | None",
                project_root: str,
                target_res: "str | None" = None,
                map_reason: "str | None" = None,
                import_missing: bool = False,
                prewarm_required: bool = False,
                farm_warm: bool = False,
                baseline_warm: bool = False,
                timeout_s: int = 600) -> dict:
    """静态 ETA（只读、常数级）：返回 §SPEC-001 契约对象。

    map_reason：``map_preview_state`` 的 reason（``map_missing`` → create
    固定项；``map_stale:<factor>`` → increment 固定项；``map_fresh``/其他
    → 无地图固定项）。冷降级不可静态预知——只进 assumptions 并扩 hi。

    本函数只做编排与早退判定；通道/固定项/工作量各段拆为
    ``_channel_is_serial`` / ``_add_fixed_terms`` / ``_add_work_term``。
    """
    eta = _init_eta()
    if executed is None:
        eta["reasons"].append("missing_executed_estimate")
        return eta
    if executed <= 0:
        eta["reasons"].append("zero_executable_sites")
        return eta
    if jobs_effective is None or jobs_effective <= 0:
        # 通道都判不了：保守包络（位点数 × 缺省先验的串/并全跨度）。
        _envelope(eta, executed)
        return eta

    # ---- 通道（§SPEC-003：与实跑串并仲裁同源同判，无 stderr 副作用）----
    from . import cost_priors
    priors = cost_priors.load(project_root)
    serial = _channel_is_serial(priors, executed, jobs_effective)
    channel = "serial" if serial else "parallel"
    eta["channel"] = channel
    eta["baseline_source"] = ("map" if map_reason == "map_fresh"
                              else "unknown")
    eta["assumptions"].append(
        "cold-baseline degradation (red map baseline) is not statically "
        "knowable; it is covered by the conservative end of the range")

    # ---- 腿时延先验（§SPEC-023：数值点估必须有同文件同通道实测史）----
    # 短并行 / 冷启动场景下，全局先验（per_mutant/slot_fixed）与异通道
    # 腿时延都不可辨识（slot_fixed 在秒级小面上 3-12× 偏差实证）——缺同
    # 通道历史一律 unavailable 具名，不给假点估。
    history = load_file_leg(project_root, target_res) if target_res else []
    same_channel = _same_channel_legs(history, channel)
    if not same_channel:
        return _no_same_channel_eta(eta, channel)
    leg_s = float(same_channel[-1]["leg_s"])
    eta["calibration_source"] = "project_history"
    eta["sample_count"] = len(same_channel)
    eta["assumptions"].append(
        f"per-site leg from this file's own last {channel} run "
        f"({leg_s:.1f}s/leg); machine load varies between windows")

    # ---- CLI 相位（§SPEC-027/029，修正页 C）：scope=command_wall 的初始
    # 估计必须覆盖 CLI 启动+计划相位。经常性开销用版本化小先验（§SPEC-029
    # 预登记实测约 3.4s），一次性准备（重新导入/地图续新）走下方既有固定
    # 项——不得混入经常性历史中位数。
    phase_s = CLI_PHASE_RECURRING_S
    eta["dominant_factors"].append({
        "factor": "cli_phase",
        "detail": f"CLI startup+plan phase (versioned recurring prior "
                  f"{phase_s:.2f}s; one-shot prepare (import/map renewal) "
                  "is a separate fixed term)",
        "added_s": round(phase_s, 2)})

    # ---- 固定项（§SPEC-003：地图续新 / 导入 / prewarm / 基线可静态判定）----
    fixed_s = _add_fixed_terms(eta, priors, map_reason, import_missing,
                               prewarm_required, baseline_warm, phase_s)

    # ---- 工作量项（执行位数 = post-diff/budget 的 executed_estimate；
    # 并行公式使用 effective_jobs，非 dry-run 对外占位的 jobs=1）--------
    fixed_s, work_s = _add_work_term(eta, same_channel, channel, executed,
                                     jobs_effective, leg_s, project_root,
                                     target_res, farm_warm, fixed_s)

    estimate = fixed_s + work_s
    eta["status"] = "estimated"
    eta["estimate_s"] = round(estimate, 1)
    lo = max(0.0, estimate * RANGE_LO_KNOWN)
    hi = estimate * RANGE_HI_KNOWN
    eta["range_s"] = [round(lo, 1), round(hi, 1)]
    return eta


def _envelope(eta: dict, executed: int) -> None:
    """通道不可判定（jobs 缺失）：保守包络——串行上限到并行下限全跨度，
    不给假精确的点估计。"""
    eta["assumptions"].append(
        "jobs unknown at planning time; envelope spans serial (slowest) "
        "to fully parallel (fastest)")
    lo = executed * DEFAULT_PER_MUTANT_S / 8.0 * RANGE_LO_ENVELOPE
    hi = executed * DEFAULT_PER_MUTANT_S * RANGE_HI_ENVELOPE
    eta["status"] = "estimated"
    eta["range_s"] = [round(lo, 1), round(hi, 1)]
    eta["dominant_factors"].append({
        "factor": "serial_vs_parallel",
        "detail": "channel unknown: serial vs parallel differs 3-8x",
        "added_s": None})


def stderr_line(eta: dict) -> str:
    """§SPEC-005：每个单文件 dry-run 恰好一行 stderr ETA 摘要。"""
    status = eta.get("status")
    if status == "estimated" and eta.get("estimate_s") is not None:
        lo, hi = eta.get("range_s") or (None, None)
        return (f"mutation ETA: estimated channel={eta.get('channel')} "
                f"est={eta['estimate_s']}s range=[{lo}s, {hi}s] "
                f"(calibration={eta.get('calibration_source')}, "
                f"samples={eta.get('sample_count')})")
    if status == "estimated":
        lo, hi = eta.get("range_s") or (None, None)
        return (f"mutation ETA: envelope (channel unknown) "
                f"range=[{lo}s, {hi}s] — no point estimate")
    reason = "; ".join(eta.get("reasons") or ["unknown"])
    return f"mutation ETA: unavailable reason={reason}"

def _impl_calibration_numbers(envelope: dict, summary: dict, wall,
                              _cands: list) -> tuple:
    """尾段回填样本的直测数值：last_done（各分片末次完成时刻最大值）、
    CLI 相位、step_s、post_run_s（尾段）与 impl_overhead_s。"""
    last_done = _last_completion(_cands)
    _phase, _step, _tail, _overh = _calibration_step_tail(
        envelope, summary, wall, last_done)
    return last_done, _phase, _step, _tail, _overh


def _last_completion(_cands: list) -> "float | None":
    """SEE-1754 §SPEC-026 提交 B：各分片末次完成时刻最大值（同通道）——
    尾段 = run 结束 − 该时刻，供下次 dry-run 的尾段先验。"""
    last_done = None
    for c in _cands:
        for e in c.get("history") or []:
            le = float(e.get("elapsed_s") or 0.0)
            if last_done is None or le > last_done:
                last_done = le
    return last_done


def _calibration_step_tail(envelope: dict, summary: dict, wall,
                           last_done: "float | None") -> tuple:
    """§SPEC-027/029 修正页 B + §SPEC-032 M4：CLI 相位、稳态步长、尾段
    与 impl 固定开销的直测值。"""
    # §SPEC-027：CLI 相位随同一条收尾样本入校准存储（可选字段）。
    _phase = envelope.get("pre_impl_s")
    # step_s = Σ per-site 执行 / 位点数；impl_overhead_s = wall −
    # 轮数×步长 − 尾段（worker/pool/slot 固定项，静态模型加回）。
    _executed = int(summary.get("executed")
                    or summary.get("mutants") or 0)
    _jobs_eff = max(int(envelope.get("jobs") or 1), 1)
    _pm = float((envelope.get("stage_timings") or {})
                .get("per_mutant") or 0.0)
    _step = (round(_pm / _executed, 3)
             if _pm > 0 and _executed > 0 else None)
    _tail = None
    if last_done is not None:
        # §SPEC-029：history elapsed 自本提交起为 command 基点（含
        # CLI 相位），尾段必须与完成时刻同钟——run 总长（command 基
        # 准）= pre_impl + wall(impl 段)；旧公式 wall − last_done 在
        # 新基点下为负（r9 实证 −2.84s 污染尾段史）。
        _pre = float(envelope.get("pre_impl_s") or 0.0)
        _tail = round(_pre + float(wall) - last_done, 3)
    _overh = None
    if _step is not None:
        _overh = _impl_overhead(envelope, float(wall), _executed,
                                _jobs_eff, _step, _tail)
    return _phase, _step, _tail, _overh


def _impl_overhead(envelope: dict, wall: float, executed: int,
                   jobs_eff: int, step: float,
                   tail: "float | None") -> float:
    """§SPEC-032 M4：一次性固定项（baseline/farm/prewarm/import 等）由
    静态模型经 priors/map 独立加回——overhead 样本先扣除防双计；
    slot_sync/worker_boot 等经常性项留在 overhead。"""
    import math as _math
    from ..stagetiming import ETA_FIXED_STAGE_KEYS
    _st = envelope.get("stage_timings") or {}
    _one_shot = sum(float(_st.get(k) or 0.0) for k in ETA_FIXED_STAGE_KEYS)
    _work = max(1, _math.ceil(executed / jobs_eff)) * step
    return round(max(wall - _work - _one_shot
                     - (float(tail) if tail is not None else 0.0), 0.0), 3)


def _emit_leg_sample(project_root: str, res: str, last_done: "float | None",
                     phase: "float | None", step: "float | None",
                     tail: "float | None",
                     overh: "float | None") -> bool:
    """record_file_leg 单写者落盘（有完成点带 post_run_s；否则仅相位/步长）。
    返回 record_file_leg 的真实落盘结果（§SPEC-034 calibration_recorded）。"""
    from .eta import record_file_leg as _rfl
    if last_done is not None:
        return _rfl(project_root, res, {
            "leg_s": 0.0, "post_run_s": tail,
            "pre_impl_s": phase, "step_s": step,
            "impl_overhead_s": overh,
            "channel": "parallel", "at": round(time.time(), 3)})
    if phase is not None or step is not None:
        return _rfl(project_root, res, {
            "leg_s": 0.0, "pre_impl_s": phase, "step_s": step,
            "impl_overhead_s": overh,
            "channel": "parallel", "at": round(time.time(), 3)})
    return False
