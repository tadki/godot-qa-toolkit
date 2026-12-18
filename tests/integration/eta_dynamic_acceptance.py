"""SEE-1754 §SPEC-021：动态 ETA 全新真机 calibration/hold-out 实测与评分。

真实验收优先轻量合成 Godot 工程（不跑数小时 KOL 全量变异；不得制造或
施压共享机器负载——负载窗口只记录 os.getloadavg 的自然差异，不足则
如实报未满足）。

设计：
- 每个集合（calibration / hold-out）一个**持久工作根**（同一工程连续
  跑，与「固定工作根连续跑」的生产口径一致）：逐 run 只清 resume-v2
  台账（强制真实执行），保留 file-timing 校准史 / 地图 / prewarm；
- calibration 先跑（写 per-file 腿校准史），hold-out 后跑（全新 run，
  本身不进任何拟合；外部墙钟独立计时）；
- 串行（--jobs 1 --select full）与并行（--auto-prepare 编排路径，
  jobs=4）覆盖；工作量经 --budget 变化；
- 初始估值 = run 前 dry-run 的 plan.eta.estimate_s（与正式 run 同
  --budget/位点集）；在线 checkpoint = 产品内部首跨快照
  （eta_actual.dynamic.checkpoints，n12/p50/p75），评分对真实退出的
  外部墙钟 wall_external_s（§SPEC-029）；外部采样只经读侧折叠 F 生成
  run 级 timeline 供对账，不参与判分；
- 负载窗口 = loadavg 自然分桶，不足 2 档如实报未满足。

用法：
  python3 -m tests.integration.eta_dynamic_acceptance run-all \
      [--godot G] [--gut-dir DIR] [--workroot /tmp/eta-dynamic] \
      [--evidence build/eta-dynamic-evidence] [--force]
  python3 -m tests.integration.eta_dynamic_acceptance score \
      [--evidence build/eta-dynamic-evidence] [--require-runs 6] \
      [--max-initial-error 0.30] [--max-online-error 0.10]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

EVIDENCE_SCHEMA = "gqt-eta-dynamic-evidence/1"

# 合成目标（≥16 个可变异位点；单一事实：期望值由 _ref 与目标同式计算）。
_TARGET_SRC = (
    "extends RefCounted\n"
    "func score(v: int) -> int:\n"
    "\tvar acc := 0\n"
    "\tfor i in range(4):\n"
    "\t\tif v > i:\n\t\t\tacc += 2\n"
    "\t\telif v < -i:\n\t\t\tacc -= 1\n"
    "\t\telse:\n\t\t\tacc += 0 if acc >= 0 else 1\n"
    "\tif acc >= 4:\n\t\tacc = 4\n"
    "\tif acc <= -4:\n\t\tacc = -4\n"
    "\treturn acc\n"
)


def _expected(v: int) -> int:
    acc = 0
    for i in range(4):
        if v > i:
            acc += 2
        elif v < -i:
            acc -= 1
    if acc >= 4:
        acc = 4
    if acc <= -4:
        acc = -4
    return acc


def _loadavg() -> float:
    try:
        return float(os.getloadavg()[0])
    except (OSError, AttributeError):
        return -1.0


def build_project(root: Path, gut_dir: "str | None") -> None:
    """合成工程（轻量、真实引擎可跑）：目标 + 绿测 + GUT + gherkin 元数据
    （auto-prepare 建图需要）+ recipe。"""
    tests_unit = Path(__file__).resolve().parent.parent / "unit"
    for p in (str(tests_unit),):
        if p not in sys.path:
            sys.path.insert(0, p)
    gut = gut_dir or os.environ.get("GQT_FORMS_GUT_DIR", "")
    if not gut or not Path(gut, "gut_cmdln.gd").is_file():
        raise RuntimeError("real GUT addon unavailable — 设 GQT_FORMS_GUT_DIR")
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="etadyn"\n'
        'config/features=PackedStringArray("4.6")\n')
    (root / "src" / "target.gd").write_text(_TARGET_SRC)
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "test_target.gd").write_text(
        "extends GutTest\n"
        'const C = preload("res://src/target.gd")\n'
        "func test_scores():\n"
        f"\tassert_eq(C.new().score(5), {_expected(5)})\n"
        f"\tassert_eq(C.new().score(-5), {_expected(-5)})\n"
        f"\tassert_eq(C.new().score(0), {_expected(0)})\n")
    shutil.copytree(gut, root / "addons" / "gut")
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata
    install_recipe(root)
    ensure_addon_metadata(root)


def _cli_env(run_root: Path, godot: str) -> dict:
    env = dict(os.environ)
    env["GQT_GODOT_BIN"] = godot
    env["HOME"] = str(run_root / "home")
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        env[k] = str(run_root / "home" / k)
    env["TMPDIR"] = str(run_root / "tmp")
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    return env


def prepare_set(workroot: Path, set_name: str, godot: str,
                gut_dir: "str | None", env: dict) -> Path:
    """集合工作根（持久）：工程组装 + 引擎导入一次；已存在则复用。
    hold-out 根从 calibration 根迁移校准史（file-timing + cost-priors）：
    校准写历史、hold-out 消费历史——生产「固定工作根携带历史」口径；
    hold-out run 本身不进任何拟合（§SPEC-021）。"""
    proj = workroot / f"{set_name}-proj"
    if set_name == "holdout":
        # §SPEC-031（二轮 #4）：冻结快照在**每次** hold-out prepare 时从
        # calibration-proj 重新刷新（force 亦然）——校准集更新后旧快照
        # 不得残留；同轮内 calibration-proj 不再变化 → 各 run 同快照。
        frozen = workroot / "holdout-frozen"
        frozen.mkdir(parents=True, exist_ok=True)
        cal_cache = workroot / "calibration-proj" / ".qa-cache"
        for fname in ("gqt-mutation-file-timing.json",
                      "gqt-mutation-cost-priors.json"):
            src_f = cal_cache / fname
            if src_f.is_file():
                shutil.copy2(src_f, frozen / fname)
    if (proj / "project.godot").is_file():
        return proj
    build_project(proj, gut_dir)
    subprocess.run([godot, "--headless", "--path", str(proj), "--import"],
                   capture_output=True, env=env, timeout=900)
    # §SPEC-023③：根制备时预建归属地图——否则每集首个 dry-run 落
    # plan_only（eta unavailable），初始数值覆盖不达标。
    map_build = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure",
         "map-update", "--project-root", str(proj)],
        capture_output=True, text=True, env=env, timeout=1800)
    print(f"   map-update rc={map_build.returncode}")
    if set_name == "holdout":
        cal_cache = workroot / "calibration-proj" / ".qa-cache"
        dst_cache = proj / ".qa-cache"
        frozen = workroot / "holdout-frozen"
        frozen.mkdir(parents=True, exist_ok=True)
        for fname in ("gqt-mutation-file-timing.json",
                      "gqt-mutation-cost-priors.json"):
            src_f = cal_cache / fname
            if src_f.is_file():
                dst_cache.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_f, dst_cache / fname)
                # §SPEC-031 H5：同一份冻结快照——每条 hold-out run 前恢复，
                # 后续 run 不得消费前序 hold-out 样本。
                shutil.copy2(src_f, frozen / fname)
    return proj


def dry_run_command(target_abs: str, proj: str, jobs: int, budget: int,
                    extra: "list[str] | None" = None) -> "list[str]":
    """§SPEC-029 修正页 A：验收 dry-run 与正式 run 完全相同的 --budget/
    位点集（budget 同口径，工作量错配不再抵消误差）。"""
    return [sys.executable, "-m", "godot_qa_toolkit.cli", "mutation",
            str(target_abs), "--project-root", str(proj), "--dry-run",
            "--select", "full", "--jobs", str(jobs),
            "--budget", str(budget)] + list(extra or [])


def run_once(*, name: str, set_name: str, channel: str, jobs: int,
             budget: int, proj: Path, workroot: Path, godot: str,
             env: dict, first_run: bool) -> dict:
    """一个真机 run：清 resume（强制真实执行）→ dry-run 初始 → 正式 run
    （外部墙钟 + 进度分片旁路采样）。"""
    import glob as _glob

    resume_dir = proj / ".qa-cache" / "gqt-mutation-resume-v2"
    shutil.rmtree(resume_dir, ignore_errors=True)
    # §SPEC-031 H5：每条 hold-out run 前恢复同一份冻结 calibration 快照
    # （dry-run 与正式 run 都只消费冻结史，不消费前序 hold-out 样本）；
    # 摘要随证据落盘，score 断言各 hold-out run 摘要一致。
    cal_snapshot: dict = {}
    if set_name == "holdout":
        import hashlib
        frozen = workroot / "holdout-frozen"
        dst_cache = proj / ".qa-cache"
        dst_cache.mkdir(parents=True, exist_ok=True)
        for fname in ("gqt-mutation-file-timing.json",
                      "gqt-mutation-cost-priors.json"):
            src_f = frozen / fname
            dst_f = dst_cache / fname
            if src_f.is_file():
                shutil.copy2(src_f, dst_f)
            elif dst_f.exists():
                dst_f.unlink()
            if dst_f.exists():
                cal_snapshot[fname.split("-", 2)[-1].replace(".json", "")] =                     hashlib.sha256(dst_f.read_bytes()).hexdigest()[:16]
    progress_dir = proj / ".qa-cache" / "gqt-mutation-progress"
    home = workroot / f"{set_name}-home"
    home.mkdir(parents=True, exist_ok=True)
    env = dict(env)
    env["HOME"] = str(home)
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        env[k] = str(home / k)
    env["TMPDIR"] = str(workroot / f"{set_name}-tmp")
    Path(env["TMPDIR"]).mkdir(parents=True, exist_ok=True)

    extra = ["--auto-prepare"] if first_run else []
    # ① dry-run：初始已知通道估值（静态先验 / 已校准 project_history）
    # §SPEC-029 修正页 A：dry-run 带与正式 run 完全相同的 --budget/位点集
    # （旧口径按全量位点估、正式 run 预算截断，工作量错配抵消误差）。
    t0 = time.monotonic()
    target_abs = str(proj / "src" / "target.gd")
    dry = subprocess.run(
        dry_run_command(target_abs, str(proj), jobs, budget, extra),
        capture_output=True, text=True, env=env, timeout=1800)
    initial = None
    dry_eta_meta = {}
    initial_unavailable_named = False
    try:
        doc = json.loads(dry.stdout)
        dry_eta = (doc.get("summary", {}).get("plan", {}).get("eta") or {})
        initial = dry_eta.get("estimate_s")
        dry_eta_meta = {"status": dry_eta.get("status"),
                        "reasons": dry_eta.get("reasons") or [],
                        "selection_mode": doc.get("summary", {}).get(
                            "selection_mode")}
    except ValueError:
        dry_eta_meta = {"status": "dry_run_unparseable", "reasons": []}
    # §SPEC-031：只有 status=unavailable 且 reasons 非空才豁免数值初始；
    # dry-run 失败 / eta 缺失一律 failed，不放行。
    initial_unavailable_named = bool(
        initial is None
        and dry_eta_meta.get("status") == "unavailable"
        and dry_eta_meta.get("reasons"))

    # ② 正式 run：外部墙钟 + 进度分片旁路采样（外部观察者，非产品轮询）。
    # 只采本 run 开始后写入的分片（mtime 过滤）——上一 run 的分片目录在
    # 产品侧 24h 保留窗口内仍在场，不滤会把陈旧计数混进时间线。
    start_wall = time.time()
    samples: list[dict] = []
    t0 = time.monotonic()
    # §SPEC-031：负载值在 run 前立即采样（run 后值在真实退出后立即
    # 采样）；冷却值另记 cooldown_after_s，不再冒充窗口证据。
    load_start = _loadavg()
    # stdout 落临时文件——JSON 报告（含 eta 动态历史）可超 64KB 管道缓冲，
    # 轮询期间不读管道会令子进程阻塞在 anon_pipe_write（本轮实证死锁）。
    stdout_path = workroot / f"{name}.stdout.json"
    stdout_fh = open(stdout_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "mutation",
         target_abs, "--project-root", str(proj), "--select", "full",
         "--jobs", str(jobs), "--budget", str(budget)]
        + (["--auto-prepare"] if first_run else []),
        stdout=stdout_fh, stderr=subprocess.DEVNULL, text=True,
        env=env)
    # §SPEC-029 修正页 A：外部墙钟 = 进程启动 → 真实退出，不经 1s 轮询
    # 量化（pidfd 精确等退出；无 pidfd 内核时退回轮询并如实量化）。
    _pfd = None
    try:
        import select as _select
        _pfd = os.pidfd_open(proc.pid)
        _poll = _select.poll()
        _poll.register(_pfd, _select.POLLIN)
    except (AttributeError, OSError):
        _poll = None
    while proc.poll() is None:
        if _poll is not None:
            if _poll.poll(1000):
                break  # pidfd 可读 = 进程此刻已退出，墙钟精确
        else:
            time.sleep(1.0)
        seen = set()
        for shard in _glob.glob(str(progress_dir / "*" / "*.json")):
            if shard in seen:
                continue
            try:
                if os.path.getmtime(shard) < start_wall - 2.0:
                    continue
            except OSError:
                continue
            seen.add(shard)
            try:
                doc = json.loads(Path(shard).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            eta = doc.get("eta")
            if eta:
                eta = dict(eta)
                eta["worker"] = doc.get("worker")
                eta["done"] = doc.get("done")
                # §SPEC-026 修正页 E：读侧折叠 F 需要分片文档的
                # updated_at_ts（墙钟）与 elapsed_s 同基。
                eta["updated_at_ts"] = doc.get("updated_at_ts")
                samples.append({"observed_wall_s": round(
                    time.monotonic() - t0, 3),
                    "observed_wall_ts": time.time(), "eta": eta})
    # 真实退出时刻（pidfd 分支已精确；轮询分支在此处补测）+ 末次采样
    exit_monotonic = time.monotonic()
    load_end = _loadavg()
    if _pfd is not None:
        try:
            import os as _os
            _os.close(_pfd)
        except OSError:
            pass
    proc.wait()
    exit_monotonic = time.monotonic() if _poll is None else exit_monotonic
    stdout_fh.close()
    seen = set()
    for shard in _glob.glob(str(progress_dir / "*" / "*.json")):
        try:
            if os.path.getmtime(shard) < start_wall - 2.0 or shard in seen:
                continue
        except OSError:
            continue
        seen.add(shard)
        try:
            doc = json.loads(Path(shard).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        eta = doc.get("eta")
        if eta:
            eta = dict(eta)
            eta["worker"] = doc.get("worker")
            eta["done"] = doc.get("done")
            eta["updated_at_ts"] = doc.get("updated_at_ts")
            samples.append({"observed_wall_s": round(
                exit_monotonic - t0, 3),
                "observed_wall_ts": time.time(), "eta": eta})
    out = Path(stdout_path).read_text(encoding="utf-8")
    # §SPEC-029：command_wall = 进程启动到真实退出（不量化）
    wall_external = exit_monotonic - t0
    # ③ §SPEC-023：窗口间冷却——等自然负载落回 light 档以下（≤90s），
    # 不让连续 run 自增负载；等不到按实测记录（如实）。
    cooldown_s = 0.0
    cooldown_cap = 240.0 if set_name == "holdout" else 30.0
    while _loadavg() >= 2.0 and cooldown_s < cooldown_cap:
        time.sleep(3.0)
        cooldown_s += 3.0
    try:
        result = json.loads(out)
    except ValueError:
        result = None
    summary = (result or {}).get("summary") or {}
    executed = (summary.get("executed") or summary.get("mutants")
                or ((summary.get("eta_actual") or {}).get("dynamic") or {})
                .get("final", {}).get("completed"))
    record = {
        "name": name, "set": set_name, "channel": channel, "jobs": jobs,
        "budget": budget, "rc": proc.returncode,
        "executed": executed,
        "wall_external_s": round(wall_external, 3),
        "initial_estimate_s": initial,
        "dry_eta": dry_eta_meta,
        "checkpoints_internal": (summary.get("eta_actual") or {}).get(
            "dynamic", {}).get("checkpoints") or {},
        "progress_samples": samples,
        "loadavg_start": round(load_start, 3),
        "loadavg_end": round(load_end, 3),
        "loadavg_after_cooldown": round(_loadavg(), 3),
        "cooldown_after_s": round(cooldown_s, 1),
        "initial_unavailable_named": bool(initial_unavailable_named),
        "cal_snapshot_digest": cal_snapshot.get("file-timing"),
        "cal_priors_digest": cal_snapshot.get("cost-priors"),
        "eta_actual": summary.get("eta_actual") or {},
    }
    return record


# ────────────────────────── run 级聚合与评分（纯函数面） ──────────────

def run_level_timeline(record: dict) -> "list[dict]":
    """分片 eta → run 级时间线：completed/total 求和（分片位面互斥），
    elapsed 用外部墙钟（含基线/地图等固定阶段）。§SPEC-026 修正页 E：
    total_estimate 由读侧折叠 F 给出（与产品 read_progress 同式）——QA
    可拿实时 run 级 ETA 与父层重建的 checkpoint 对账；本时间线只供
    对账与 checkpoint_estimates 披露，评分走产品内部首跨快照 vs
    wall_external_s。"""
    ticks: "dict[float, list[dict]]" = {}
    tick_ts: "dict[float, float]" = {}
    for s in record.get("progress_samples") or []:
        ticks.setdefault(s["observed_wall_s"], []).append(s["eta"])
        tick_ts[s["observed_wall_s"]] = s.get("observed_wall_ts") \
            or time.time()
    timeline = []
    for wall in sorted(ticks):
        etas = ticks[wall]
        # 并行编排路径父层会留一个 done=0 的 main 分片（恒 learning）——
        # 有 worker 分片在场时剔除，避免 completed 被重复计数污染。
        workers = [e for e in etas if e.get("worker")
                   and str(e["worker"]).startswith(("w", "line:", "fn:",
                                                    "caliper"))]
        if workers:
            etas = workers
        completed = sum(int(e.get("completed") or 0) for e in etas)
        total = sum(int(e.get("total") or 0) for e in etas)
        remaining_sum = None
        total_est = None
        from godot_qa_toolkit.mutation.eta_online import fold_run_eta
        f = fold_run_eta([dict(e) for e in etas],
                         now_ts=tick_ts[wall])
        if f is not None:
            # F 的 total_estimate_s 自命令入口起算（分片 elapsed 基点
            # = 命令入口，含 CLI 相位）；外部 observed_wall_s 自进程启动
            # 起算，两者同为 command_wall 参照，不作减法换算。
            total_est = round(f["total_estimate_s"], 3)
            remaining_sum = round(f["remaining_s"], 3)
        timeline.append({
            "observed_wall_s": wall, "completed": completed, "total": total,
            "remaining_sum_s": remaining_sum,
            "total_estimate_s": total_est,
        })
    return timeline


def checkpoint_estimates(record: dict) -> "dict[str, dict | None]":
    """run 级 checkpoint（首个 completed≥12 / ≥50% / ≥75% 采样）的
    total_estimate_s——单点，不做均值掩盖。"""
    tl = run_level_timeline(record)
    out: "dict[str, dict | None]" = {}
    total = tl[-1]["total"] if tl else int(record.get("executed") or 0)
    for key, ratio in (("n12", None), ("p50", 0.5), ("p75", 0.75)):
        hit = None
        for point in tl:
            if ratio is None:
                if point["completed"] >= 12:
                    hit = point
                    break
            elif total and point["completed"] / total >= ratio:
                hit = point
                break
        out[key] = hit
    return out


def _initial_error(record: dict) -> "float | None":
    est = record.get("initial_estimate_s")
    wall = record.get("wall_external_s")
    if not est or not wall:
        return None
    return abs(est - wall) / wall


def _checkpoint_errors(record: dict) -> "dict[str, float | None]":
    """§SPEC-029：初始与动态 checkpoint 统一 command_wall 参照——
    total_estimate_s（已含 CLI 相位，起点=命令入口）vs 真实退出外部墙钟
    （pidfd 精确，不量化）。eta_actual.wall_s 仍为 impl 段语义（公共键
    不改），只不再是 checkpoint 评分分母。"""
    wall = (record.get("wall_external_s")
            or (record.get("eta_actual") or {}).get("wall_s"))
    out: "dict[str, float | None]" = {}
    cps = record.get("checkpoints_internal") or {}
    for key in ("n12", "p50", "p75"):
        est = (cps.get(key) or {}).get("total_estimate_s")
        out[key] = (abs(est - wall) / wall
                    if est is not None and wall else None)
    return out


def _load_windows(records: list[dict]) -> "list[str]":
    buckets = set()

    def bucket(v: float) -> str:
        if v < 0:
            return "unknown"
        if v < 1:
            return "idle"
        if v < 2:
            return "light"
        if v < 4:
            return "loaded"
        return "heavy"

    for r in records:
        buckets.add(bucket(float(r.get("loadavg_start") or -1)))
        buckets.add(bucket(float(r.get("loadavg_end") or -1)))
    buckets.discard("unknown")
    return sorted(buckets)


def score_evidence(evidence: list[dict], *, require_runs: int = 6,
                   max_initial_error: float = 0.30,
                   max_online_error: float = 0.10,
                   require_load_windows: bool = True) -> dict:
    holdout = [r for r in evidence if r.get("set") == "holdout"]
    calibration = [r for r in evidence if r.get("set") == "calibration"]
    rows = []
    failures: list[str] = []
    if len(holdout) < require_runs:
        failures.append(
            f"hold-out runs {len(holdout)} < require_runs {require_runs}")
    if len(calibration) < require_runs:
        failures.append(
            f"calibration runs {len(calibration)} < require_runs "
            f"{require_runs}")
    numeric_initial: "dict[str, int]" = {"serial": 0, "parallel": 0}
    for r in holdout:
        sites = int(r.get("executed") or 0)
        if sites < 16:
            failures.append(f"{r.get('name')}: valid sites {sites} < 16")
        ie = _initial_error(r)
        if ie is None:
            # §SPEC-023①：缺同通道历史 → unavailable 具名是合规形态，
            # 不罚；数值覆盖按通道另查（≥2）。
            pass
        elif ie > max_initial_error:
            failures.append(
                f"{r.get('name')}: initial error {ie:.3f} > "
                f"{max_initial_error}")
        else:
            ch = r.get("channel") or "unknown"
            numeric_initial[ch] = numeric_initial.get(ch, 0) + 1
        cps = _checkpoint_errors(r)
        for key, ce in cps.items():
            if ce is None:
                failures.append(f"{r.get('name')}: checkpoint {key} missing")
            elif ce > max_online_error:
                failures.append(
                    f"{r.get('name')}: checkpoint {key} error {ce:.3f} > "
                    f"{max_online_error}")
        rows.append({"name": r.get("name"), "channel": r.get("channel"),
                     "code_head": r.get("code_head"),
                     "jobs": r.get("jobs"), "budget": r.get("budget"),
                     "wall_external_s": r.get("wall_external_s"),
                     "wall_s": (r.get("eta_actual") or {}).get("wall_s"),
                     "valid_sites": sites,
                     "initial_estimate_s": r.get("initial_estimate_s"),
                     "initial_error": ie,
                     "checkpoint_estimates": {
                         k: (v or {}).get("total_estimate_s")
                         for k, v in checkpoint_estimates(r).items()},
                     "checkpoint_errors": cps})
    for ch, count in numeric_initial.items():
        if count < 2:
            failures.append(
                f"numeric initial estimates for {ch}: {count} < 2 "
                "(不能全部以 unavailable 规避)")
    # §SPEC-031（二轮 #3）：每条 hold-out 的 file-timing 与 cost-priors
    # 冻结摘要**都非空且分别全同**——全缺/部分缺/不一致一律 failed。
    snap_digests: "dict[str, list]" = {}
    for r in holdout:
        snap = r.get("cal_snapshot_digest")
        priors = r.get("cal_priors_digest")
        if not snap or not priors:
            failures.append(
                f"{r.get('name')}: 冻结 calibration 快照摘要缺失 "
                f"(file-timing={bool(snap)}, cost-priors={bool(priors)})"
                " — 不得放行")
            continue
        # §SPEC-033 最小修复：对外键用稳定可读 JSON 字符串（tuple 键使
        # json.dumps 确定性 TypeError，score rc=1 且不产出 score 文件）；
        # file-timing / cost-priors 两类摘要保留可辨识。
        snap_digests.setdefault(
            f"file-timing={snap}; cost-priors={priors}",
            []).append(r.get("name"))
    if len(snap_digests) > 1:
        failures.append(
            "hold-out runs consumed differing calibration snapshots "
            f"{ {k: v for k, v in snap_digests.items()} } "
            "(冻结快照被破坏/未恢复)")
    # code_head（二轮 #3 修正）：校验**原始值**是非空字符串、非 unknown
    # 且全同——str() 包装会把缺失变 "None" 永远抓不到。
    heads = {r.get("code_head") for r in evidence}
    heads_ok = (len(heads) == 1
                and all(isinstance(h, str) and h and h != "unknown"
                        for h in heads))
    if not heads_ok:
        failures.append(
            f"evidence code_head missing/non-uniform: {sorted(map(repr, heads))} "
            "— 证据必须绑定同一非空提交头")
    # 初始估计缺失且非具名 unavailable → failed（M7，二轮 #3 修正）：
    # 豁免**只认原始 dry_eta**——status == "unavailable" 且 reasons 为
    # 非空列表；派生标记 initial_unavailable_named 不作为豁免依据。
    for r in holdout:
        if r.get("initial_estimate_s") is None:
            dry = r.get("dry_eta") or {}
            named = (dry.get("status") == "unavailable"
                     and isinstance(dry.get("reasons"), list)
                     and len(dry["reasons"]) > 0)
            if not named:
                failures.append(
                    f"{r.get('name')}: missing initial ETA without named "
                    "unavailable (dry_eta.status != unavailable 或 "
                    "reasons 空，不得放行)")
    windows = _load_windows(holdout)
    if require_load_windows and len(windows) < 2:
        failures.append(
            f"natural load windows {len(windows)} < 2 ({windows}; "
            "不得制造负载——不足即如实未满足)")
    # §SPEC-031：score 同时输出 calibration 误差行（校准集不参与判分但
    # 必须披露——r8 实证只报 hold-out 会掩盖一次性准备污染）。
    cal_rows = []
    for r in calibration:
        wext = r.get("wall_external_s")
        ie = r.get("initial_estimate_s")
        cps = _checkpoint_errors(r)
        cal_rows.append({
            "name": r.get("name"), "channel": r.get("channel"),
            "wall_external_s": wext,
            "initial_estimate_s": ie,
            "initial_error": (abs(ie - wext) / wext
                              if ie and wext else None),
            "checkpoint_errors": cps})
    return {"schema": "gqt-eta-dynamic-score/1",
            "verdict": "passed" if not failures else "failed",
            "require_runs": require_runs,
            "max_initial_error": max_initial_error,
            "max_online_error": max_online_error,
            "load_windows": windows,
            "numeric_initial_by_channel": numeric_initial,
            "failures": failures,
            "holdout_rows": rows,
            "calibration_rows": cal_rows,
            "calibration_snapshot_digests": snap_digests,
            "calibration_runs": len(calibration),
            "holdout_runs": len(holdout)}


# ────────────────────────── CLI ──────────────────────────

def _cli_run_all(args: argparse.Namespace) -> int:
    workroot = Path(args.workroot)
    workroot.mkdir(parents=True, exist_ok=True)
    ev_dir = Path(args.evidence)
    ev_dir.mkdir(parents=True, exist_ok=True)
    godot = args.godot
    env = _cli_env(workroot, godot)
    # §SPEC-031：证据绑定代码头——skip-existing 拒绝头不一致（换头后旧
    # 证据不得混入），--force 显式重采。
    try:
        _head = subprocess.run(["git", "rev-parse", "HEAD"],
                               capture_output=True, text=True,
                               cwd=Path(__file__).resolve().parents[2],
                               timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"REFUSE: git rev-parse failed ({e}) — 证据必须绑定提交头",
              flush=True)
        return 2
    if not _head:
        print("REFUSE: git rev-parse returned empty — 证据必须绑定提交头",
              flush=True)
        return 2
    print(f"== code head: {_head}")
    # hold-out 串/并交替：run 自身的并行度差异是自然负载档（非制造）。
    plan = ([("calibration", "serial", 1, 50)] * 3
            + [("calibration", "parallel", 4, 50)] * 3
            + [("holdout", "serial", 1, 50),
               ("holdout", "parallel", 4, 17),
               ("holdout", "serial", 1, 50),
               ("holdout", "parallel", 4, 17),
               ("holdout", "serial", 1, 50),
               ("holdout", "parallel", 4, 17)])
    for i, (set_name, channel, jobs, budget) in enumerate(plan):
        name = f"{set_name}-{channel}-{i:02d}"
        out = ev_dir / f"{name}.json"
        if out.is_file() and not args.force:
            try:
                _prev_head = (json.loads(out.read_text(
                    encoding="utf-8")) or {}).get("code_head")
            except (OSError, ValueError):
                _prev_head = None
            if _prev_head != _head:
                print(f"REFUSE skip-existing: {name} evidence head="
                      f"{_prev_head} != current {_head} — 用 --force 重采")
                return 2
            print(f"skip existing evidence: {name}")
            continue
        proj = prepare_set(workroot, set_name, godot, args.gut_dir, env)
        warm_marker = workroot / f"{set_name}-warmup.done"
        if not warm_marker.is_file():
            print(f"== warm-up {set_name} (吸收首 run 冷启动，不入证据)")
            run_once(name=f"{set_name}-warmup", set_name="warmup",
                     channel="parallel", jobs=4, budget=50, proj=proj,
                     workroot=workroot, godot=godot, env=env,
                     first_run=True)
            warm_marker.write_text("done")
        print(f"== run {name} (jobs={jobs} budget={budget})")
        rec = run_once(name=name, set_name=set_name, channel=channel,
                       jobs=jobs, budget=budget, proj=proj,
                       workroot=workroot, godot=godot, env=env,
                       first_run=(i in (0, 3, 6)))
        rec["schema"] = EVIDENCE_SCHEMA
        rec["code_head"] = _head
        out.write_text(json.dumps(rec, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(f"   wall={rec['wall_external_s']}s "
              f"executed={rec['executed']} → {out}")
    return 0


def _cli_score(args: argparse.Namespace) -> int:
    ev_dir = Path(args.evidence)
    evidence = []
    for p in sorted(ev_dir.glob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"evidence unreadable: {p}: {e}")
            continue
        if doc.get("schema") == EVIDENCE_SCHEMA:
            evidence.append(doc)
    result = score_evidence(evidence, require_runs=args.require_runs,
                            max_initial_error=args.max_initial_error,
                            max_online_error=args.max_online_error)
    out = Path("build") / "eta-dynamic-score.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(json.dumps({k: result[k] for k in
                      ("verdict", "holdout_runs", "calibration_runs",
                       "load_windows", "failures")},
                     ensure_ascii=False, indent=1))
    print(f"score written: {out}")
    return 0 if result["verdict"] == "passed" else 1


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_run = sub.add_parser("run-all")
    p_run.add_argument("--godot", default=os.environ.get("GQT_GODOT_BIN",
                                                         "godot"))
    p_run.add_argument("--gut-dir", default=os.environ.get(
        "GQT_FORMS_GUT_DIR"))
    p_run.add_argument("--workroot", default="/tmp/eta-dynamic")
    p_run.add_argument("--evidence", default="build/eta-dynamic-evidence")
    p_run.add_argument("--force", action="store_true")
    p_run.set_defaults(func=_cli_run_all)
    p_score = sub.add_parser("score")
    p_score.add_argument("--evidence", default="build/eta-dynamic-evidence")
    p_score.add_argument("--require-runs", type=int, default=6)
    p_score.add_argument("--max-initial-error", type=float, default=0.30)
    p_score.add_argument("--max-online-error", type=float, default=0.10)
    p_score.set_defaults(func=_cli_score)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
