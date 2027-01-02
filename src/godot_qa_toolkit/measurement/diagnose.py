"""SEE-1594 BTIDY（零行为拆分）：§SPEC-048 diagnostic-only gherkin
计时模式（双腿计时/进度落盘/墙钟归因）。自 orchestrator.py 原行段物理
迁移；`run_measurement_diagnose` 按「单 feature 条目构建 / 编排循环」
分解为 ≤50 行函数，逻辑逐语句等价。"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from godot_qa_toolkit.coverage.evidence import clear_sink, make_run_uuid
from godot_qa_toolkit.coverage.runner import instrument, read_hits
from godot_qa_toolkit.gherkin.run import GherkinRunError
from godot_qa_toolkit.gherkin.addon import normalize_feature_key
from godot_qa_toolkit.gherkin.suite import (
    SuiteError,
    cleanup_suite_dir,
    compile_keys_to_suite,
    create_suite_dir,
)
from godot_qa_toolkit.measurement.errors import MeasurementError
from godot_qa_toolkit.measurement.backup import _backup_base, _rel_within_root, batch_sink_name
from godot_qa_toolkit.measurement.crapbuild import _cause_tail
from godot_qa_toolkit.measurement.probe_templates import (
    _AUTOLOAD_NAME,
    _FLUSHER_GD,
    _FLUSHER_RELPATH,
    _patch_autoload,
)
from godot_qa_toolkit.measurement.recipe import verify_recipe
from godot_qa_toolkit.measurement.shadowio import _run_one_gut, leg_cap_status


def _safe_log_label(label: str) -> str:
    """日志文件名消毒：组跑（"k1+k2+..."）会超文件名上限。"""
    if len(label) <= 48:
        return label
    return hashlib.sha1(label.encode()).hexdigest()[:12]


DIAGNOSTIC_VERSION = "canonical-diagnostic/1"

# §SPEC-048：wait 步骤静态识别（feature 文本）——duration 等待与
# `wait until ...` 条件等待都属于 player_session 的墙钟竞争路径。
_WAIT_STEP_RE = re.compile(r'agent (?:执行 "wait[^"]*"|等待[^\n]*)')

# §SPEC-048：GUT 汇总行解析（诊断双腿共用的输出摘要）。
_DIAG_GUT_SUMMARY_RES = {
    "scripts": re.compile(r"^Scripts\s+(\d+)$", re.M),
    "tests": re.compile(r"^Tests\s+(\d+)$", re.M),
    "passing": re.compile(r"^Passing Tests\s+(\d+)$", re.M),
    "failing": re.compile(r"^Failing Tests\s+(\d+)$", re.M),
    "risky": re.compile(r"^Risky/Pending\s+(\d+)$", re.M),
    "gut_time": re.compile(r"^Time\s+([0-9.]+)s$", re.M),
}


def _dump_progress(report: dict, progress_out: str | None) -> None:
    """诊断进度落盘：每 feature 完成即写 progress_out（长跑分段留证）。
    写失败转 MeasurementError（SEE-1666 §SPEC-007：不裸 OSError，
    CLI 既有 MeasurementError 出口转统一信封）。"""
    if progress_out:
        try:
            Path(progress_out).write_text(
                json.dumps(report, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except OSError as e:
            raise MeasurementError(
                f"diagnostic progress write failed: {progress_out}: {e}"
            ) from e


def _write_leg_log(progress_out: str | None, key: str, leg: str,
                   text: str) -> None:
    """诊断腿日志落盘（基线腿 / 插桩腿，`{out}.<key>.<leg>.log`）。
    写失败转 MeasurementError（SEE-1666 §SPEC-007 / Atlas 复核 R1：
    插桩腿与基线腿同款具名化，不裸 OSError）。"""
    if progress_out:
        path = f"{progress_out}.{_safe_log_label(key)}.{leg}.log"
        try:
            Path(path).write_text(text, encoding="utf-8")
        except OSError as e:
            raise MeasurementError(
                f"diagnostic {leg} log write failed: {path}: {e}"
            ) from e


def _parse_gut_summary(output: str) -> dict:
    parsed = {}
    for name, rx in _DIAG_GUT_SUMMARY_RES.items():
        m = rx.search(output)
        parsed[name] = (float(m.group(1)) if name == "gut_time"
                        else int(m.group(1))) if m else None
    return parsed


def _diagnose_prepare(recipe: dict, feature_keys: list[str],
                      target_files: list[str]) -> tuple[dict, dict[str, str]]:
    """校验 recipe 与 feature keys，读取目标源码；失败即 raise
    MeasurementError（与编排器其他入口同款 fail-loud 语义）。"""
    ok, reason = verify_recipe(recipe)
    if not ok:
        raise MeasurementError(f"recipe invalid: {reason}")
    # key 与 compile/group/reconcile 同口径归一（my-demo → my_demo）：
    # 原样比较会让 recipe 键 my_demo 拒掉 --features my-demo（§SPEC-019 R5e）。
    feature_by_key = {normalize_feature_key(f["key"]): f
                      for f in recipe["gherkin_face"]["features"]}
    unknown = [k for spec in feature_keys for k in spec.split("+")
               if k and normalize_feature_key(k) not in feature_by_key]
    if unknown:
        raise MeasurementError(f"unknown gherkin features: {unknown}")
    sources: dict[str, str] = {}
    for path_str in target_files:
        p = Path(path_str)
        try:
            sources[str(p.resolve())] = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            raise MeasurementError(f"target unreadable: {p}: {e}") from e
    return feature_by_key, sources


def _diagnose_feature_text(root: Path, feature_by_key: dict,
                           sub_keys: list[str]) -> str:
    feature_text = ""
    for sk in sub_keys:
        src = feature_by_key[normalize_feature_key(sk)].get("source", "")
        if isinstance(src, str) and src.startswith("res://"):
            fpath = root / src[len("res://"):]
            if fpath.is_file():
                feature_text += fpath.read_text(encoding="utf-8")
    return feature_text


def _diagnose_baseline_leg(root: Path, gut_args: list[str],
                           timeout_s: int, progress_out: str | None,
                           key: str) -> dict:
    """腿 1：未插桩基线（同题编译套件直跑），附基线腿日志落盘。"""
    from godot_qa_toolkit.measurement.runplan_gut import run_gut_via_runplan

    t0 = time.monotonic()
    r, _ = run_gut_via_runplan(root, gut_args, timeout_s, _run_one_gut)
    wall = time.monotonic() - t0
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    _write_leg_log(progress_out, key, "baseline", out)
    # SEE-1720 M-2②：被上限拦下的基线腿具名（rc≠0 已 fail-closed）
    return {"wall_s": round(wall, 3), "rc": r.returncode,
            "gqt_status": leg_cap_status(r),
            "tests": _parse_gut_summary(out)}


def _diagnose_stage_flags(root: Path, sources: dict[str, str],
                          run_uuid: str) -> tuple[Path, dict, dict[str, str],
                                                  dict[str, list[int]],
                                                  dict[str, str]]:
    """腿 2 备份与插桩：备份目录落 started.json，返回 (backup_dir,
    started, sink_by_rel, manifest_by_rel, instrumented)。零可执行行文件
    不入插桩面（vacuous 不写不还原）。

    SEE-1665：进入写入前先做残留守卫——探针标识 / flusher 残留 /
    project.godot flusher autoload 任一在场即具名失败（诊断腿不带残留
    继续改写生产文件）。"""
    from godot_qa_toolkit.measurement.backup import _recover_stale_backups, require_clean_stage_face

    recovered = _recover_stale_backups(root)
    require_clean_stage_face(
        root, recovered=recovered, rewrite_face=sources.keys(),
        hook_relpaths=(_FLUSHER_RELPATH,),
        pg_text_fn=lambda: (root / "project.godot").read_text(
            encoding="utf-8")
        if (root / "project.godot").is_file() else None)
    backup_dir = _backup_base(root) / run_uuid
    backup_dir.mkdir(mode=0o700)
    started = {"run_uuid": run_uuid, "project_root": str(root),
               "files": {}}
    sink_by_rel: dict[str, str] = {}
    manifest_by_rel: dict[str, list[int]] = {}
    instrumented: dict[str, str] = {}

    try:
        for abs_path, src_text in sources.items():
            rel = _rel_within_root(abs_path, root)
            sink = batch_sink_name(run_uuid, rel)
            inst, manifest = instrument(src_text, sink, flags=True)
            if not manifest:
                continue
            started["files"][abs_path] = src_text
            sink_by_rel[rel] = sink
            manifest_by_rel[rel] = manifest
            instrumented[abs_path] = inst
        pg_path = root / "project.godot"
        started["project_godot"] = pg_path.read_text(encoding="utf-8")
        started["created"] = [str(root / _FLUSHER_RELPATH)]
        (backup_dir / "started.json").write_text(
            json.dumps(started, ensure_ascii=False), encoding="utf-8")
    except Exception:
        # C3-R2 项2：本进程清掉自己建的目录（信任边界——无全量扫描）
        import shutil as _sh

        _sh.rmtree(backup_dir, ignore_errors=True)
        raise
    return backup_dir, started, sink_by_rel, manifest_by_rel, instrumented


def _diagnose_run_flags_leg(root: Path, gut_args: list[str],
                            timeout_s: int, backup_dir: Path,
                            started: dict,
                            instrumented: dict[str, str]
                            ) -> tuple[bool, str, int | None, float]:
    """写插桩文件、注入 finalizer、跑 GUT；finally 恢复原树后返回
    (timed_out, 合并输出, rc, 墙钟秒)。GUT 超时按 MeasurementError 带因
    捕获、不向上传播（归因腿仍需读 sink 残余）。"""
    timed_out = False
    out = ""
    rc = None
    wall = 0.0
    pg_path = root / "project.godot"
    try:
        for abs_path, inst in instrumented.items():
            Path(abs_path).write_text(inst, encoding="utf-8")
        pg_path.write_text(
            _patch_autoload(
                started["project_godot"],
                f'{_AUTOLOAD_NAME}="*res://{_FLUSHER_RELPATH}"'),
            encoding="utf-8")
        flusher_abs = root / _FLUSHER_RELPATH
        flusher_abs.parent.mkdir(parents=True, exist_ok=True)
        flusher_abs.write_text(_FLUSHER_GD, encoding="utf-8")
        t0 = time.monotonic()
        try:
            from godot_qa_toolkit.measurement.runplan_gut import (
                run_gut_via_runplan)

            r, _ = run_gut_via_runplan(root, gut_args, timeout_s,
                                       _run_one_gut)
            wall = time.monotonic() - t0
            rc = r.returncode
            out = (r.stdout or "") + "\n" + (r.stderr or "")
        except MeasurementError as e:
            # SEE-1720 H-7：异常路径 r 置缺——cap 归因读 None 安全，
            # stage 腿恢复 master 契约（timed_out=True 不上抛）
            timed_out = True
            r = None
            wall = time.monotonic() - t0
            out = str(e) + "\n" + _cause_tail(getattr(e, "__cause__", None))
        cap = leg_cap_status(r)
        if cap:
            out = f"[{cap}] resource cap (named, not counted)\n" + out
    finally:
        for abs_path, original in started["files"].items():
            Path(abs_path).write_text(original, encoding="utf-8")
        pg_path.write_text(started["project_godot"],
                           encoding="utf-8")
        for created in started.get("created", []):
            Path(created).unlink(missing_ok=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
    return timed_out, out, rc, wall


def _diagnose_collect_hits(root: Path, sink_by_rel: dict[str, str],
                           manifest_by_rel: dict[str, list[int]]
                           ) -> tuple[int, int]:
    probes_total = 0
    hit_files = 0
    for rel, sink in sink_by_rel.items():
        hits, fired = read_hits(str(root), sink,
                                 manifest_by_rel[rel])
        probes_total += fired
        hit_files += 1 if fired else 0
        clear_sink(None, str(root), sink)
    return probes_total, hit_files


def _diagnose_attribute(entry: dict, wait_commands: int,
                        timeout_s: int) -> None:
    ins = entry["instrumented"]
    base_wall = entry["baseline"].get("wall_s") or 0.0
    if ins.get("timed_out"):
        entry["attribution"] = (
            "wait_wall_dominant:instrumented capped at "
            f"{timeout_s}s (baseline {base_wall}s, waits "
            f"{wait_commands})")
    elif wait_commands and ins["wall_s"] > max(60.0, 20 * base_wall):
        entry["attribution"] = (f"slow_with_waits:{ins['wall_s']}s vs "
                                f"baseline {base_wall}s")
    else:
        entry["attribution"] = (f"other:{ins['wall_s']}s vs "
                                f"baseline {base_wall}s")
def _diagnose_feature_entry(root: Path, key_spec: str,
                            feature_by_key: dict, sources: dict[str, str],
                            timeout_s: int,
                            progress_out: str | None) -> dict:
    """单 feature 计时条目："+" 组合 = 多个 feature 编译进同一套件、
    单进程计时（跨 feature 累积成本归因；单 feature 隔离跑会漏掉进程内
    累积效应）。腿 1 未插桩基线 + 腿 2 flags 插桩，异常落 attribution。"""
    sub_keys = [k for k in key_spec.split("+") if k]
    if not sub_keys:
        return {}
    feature_text = _diagnose_feature_text(root, feature_by_key, sub_keys)
    key = key_spec
    wait_commands = len(_WAIT_STEP_RE.findall(feature_text))
    entry = {"key": key, "wait_commands": wait_commands,
             "baseline": {}, "instrumented": {}, "attribution": None}
    suite_dir: Path | None = None
    work: Path = root
    from godot_qa_toolkit.gutexec import exec_slot

    try:
        # U3：诊断插桩与双腿全部在 exec_slot 隔离实拷槽内执行，
        # 真实根 project.godot 与生产 .gd 源树零改动。
        with exec_slot.acquire_synced_exec_slot(str(root)) as (slot, _disc):
            work = Path(slot.root)
            slot_sources = {
                str(work / _rel_within_root(Path(abs_p), root)): text
                for abs_p, text in sources.items()}
            suite_dir = create_suite_dir(work)
            compile_keys_to_suite(work, sub_keys, suite_dir)
            suite_rel = suite_dir.relative_to(work).as_posix()
            gut_args = [f"-gdir=res://{suite_rel}/generated"]
            # 腿 1：未插桩基线
            entry["baseline"] = _diagnose_baseline_leg(
                work, gut_args, timeout_s, progress_out, key)
            # 腿 2：flags 插桩（同题全量文件 + finalizer 注入）
            run_uuid = make_run_uuid()
            (backup_dir, started, sink_by_rel, manifest_by_rel,
             instrumented) = _diagnose_stage_flags(work, slot_sources,
                                                   run_uuid)
            timed_out, out, rc, wall = _diagnose_run_flags_leg(
                work, gut_args, timeout_s, backup_dir, started,
                instrumented)
            probes_total, hit_files = _diagnose_collect_hits(
                work, sink_by_rel, manifest_by_rel)
        # SEE-1666 §SPEC-007 / Atlas 复核 R1：插桩腿日志写失败与基线
        # 腿/进度同款转 MeasurementError（不裸 OSError）；progress_out
        # 缺省由 _write_leg_log 自行短路，与基线腿调用点同形。
        _write_leg_log(progress_out, key, "instrumented", out)
        entry["instrumented"] = {
            "wall_s": round(wall, 3), "rc": rc,
            "timed_out": timed_out, "tests": _parse_gut_summary(out),
            "hit_files": hit_files, "probes_fired_total": probes_total,
            "output_tail": out[-1500:]}
    except (SuiteError, GherkinRunError) as e:
        entry["attribution"] = f"suite_error:{e}"
    finally:
        if suite_dir is not None:
            cleanup_suite_dir(suite_dir, work)
    if entry["attribution"] is None:
        _diagnose_attribute(entry, wait_commands, timeout_s)
    return entry


def _run_measurement_diagnose_locked(
        root: Path, target_files: list[str], recipe: dict,
        feature_keys: list[str], timeout_s: int,
        progress_out: str | None) -> dict:
    """Locked diagnose body: startup recovery, instrumentation and restore
    all run under probe_rw_lock (acquired by run_measurement_diagnose)."""
    # 先于读目标源恢复被杀 run 的遗留插桩——否则 prepare 会把残留源码
    # 当成原文读入，随后又原样写回（§SPEC-001 恢复归属）。
    from godot_qa_toolkit.measurement.backup import _recover_stale_backups

    _recover_stale_backups(root)
    feature_by_key, sources = _diagnose_prepare(recipe, feature_keys,
                                                target_files)
    report = {
        "report_version": DIAGNOSTIC_VERSION,
        "project_root": str(root),
        "instrumentation": {"files": len(sources), "mode": "flags",
                            "recipe_hash": recipe.get("recipe_hash")},
        "features": [],
        "ok": True,
    }
    _dump_progress(report, progress_out)
    for key_spec in feature_keys:
        entry = _diagnose_feature_entry(root, key_spec, feature_by_key,
                                        sources, timeout_s, progress_out)
        if not entry:
            continue
        report["features"].append(entry)
        _dump_progress(report, progress_out)
    return report


def run_measurement_diagnose(project_root: str | Path,
                           target_files: list[str], recipe: dict,
                           feature_keys: list[str], *,
                           timeout_s: int = 480,
                           progress_out: str | None = None) -> dict:
    """§SPEC-048 diagnostic-only gherkin 计时模式。

    在相同 flags 插桩（默认全 149 文件）下逐 feature 执行：同一编译套件
    先跑未插桩基线腿、再跑 flags 插桩腿，记录绝对墙钟、GUT 测试汇总、
    wait 步骤数与墙钟超限归因。不改 KOL、不排除 feature、不放宽门。
    每 feature 完成即写 progress_out（长跑分段留证）。

    SEE-1769 §SPEC-001：整段（含启动残留恢复与插桩/恢复）持
    `probe-rw.lock`——与 `measure run` / 增量续新 / 建图共用同一把互斥锁，
    占锁期间零改写、零备份，后到 diagnose 不把他人在途备份当残留恢复。
    SEE-1802 2B（§2.5 measure diagnose 行）：探针锁外问 perf 持 1 份
    引擎包络（force_k1 档），先收尾后放租约。"""
    from godot_qa_toolkit.measurement.backup import probe_rw_lock
    from godot_qa_toolkit.gutexec import perf as _perf

    root = Path(project_root).resolve()
    perf_plan = _perf.resolve_entry_plan("measure_diagnose", {
        "entry": "measure_diagnose", "units": {"engine": 1},
        "requested_jobs": 1, "timeout_s": int(timeout_s),
        "project_root": str(root)})
    with _perf.hold(perf_plan):
        with probe_rw_lock(root):
            return _run_measurement_diagnose_locked(
                root, target_files, recipe, feature_keys, timeout_s,
                progress_out)


def diagnose_gate(report: dict) -> tuple[bool, list[dict]]:
    """§SPEC-070 FR-5：diagnose 不再恒 ok=true——任一 feature 插桩腿
    超时即为失败并具名披露。（SEE-1772 §SPEC-007 I15：自
    cli_measure_run._diagnose_gate 原行段迁移，入口保留同名薄委托。）"""
    timed_out = [f["key"] for f in report.get("features", [])
                 if (f.get("instrumented") or {}).get("timed_out")]
    failures = [{"reason": f"feature instrumented leg timed out: {k}"}
                for k in timed_out]
    return (not timed_out), failures
