#!/usr/bin/env python3
"""§SPEC-070：全量建账与选择性续新的分段细分剖析（先量，不改变被剖析路径行为）。

机器命令（外层默认 HOME；非 small 场景的 --project-root 为基底普通非硬链复制件）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_phase_profile.py \
      --project-root <复制件目录> --scenario <full、gut、feature、small> --report <JSON 路径>

可选参数：--small-root <目录>（显式指定小夹具位置）/ --on-small-fixture（该场景以自建小夹具执行）/
--commit <提交号>（拷出 git 仓运行时由调用方显式传入）。

rc：0 通过；1 判据失败；2 守卫拒绝。stdout 输出单 JSON 摘要。

口径：段墙钟取原计时器 stages_s 与 arm_times；进程内给模块级/类级缝隙挂计时包装与
线程局部计数（fsync 次数、写盘文件数与字节、复制文件数与字节、json 解析次数、拉起进程数、
读字节数）；叶子子步骤互不嵌套、残差单列；pre_cycle 单列装载与选测；含三段合计与
非执行开销合计两口径；含重复计时负控自测与 stage 间子步骤覆盖判别。
"""

from __future__ import annotations

import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve()
_REPO_ROOT = _HERE.parents[2]
sys.path.insert(0, str(_REPO_ROOT / "src"))
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_HERE.parent))

import check_see1825_renew_preflight as pf  # noqa: E402
from tests.support import phase_profile as pp  # noqa: E402

SCRIPT_NAME = "see1825_phase_profile"
PROTECTED = (Path("/tmp/see1807-kol-ledger-seed"), Path("/tmp/see1807-d013-new-baseline"))
TL = threading.local()
LEAVES = []
SCOPES = []
SAVED = []
def _fail(report, stage, msg, rc=1):
    report["ok"] = False
    report["stage"] = stage
    report["error"] = msg
    rp = report.get("_report_path")
    if rp:
        Path(rp).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return rc


def _summary(r):
    keep = ("script", "ok", "stage", "error", "scenario", "project_root", "root_mode",
            "commit", "walls_s", "pre_cycle", "sums", "substeps", "concurrency",
            "loads", "negative_control", "chosen", "checks", "failures")
    return {k: r[k] for k in keep if k in r}


def _machine_load():
    out = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "load1": round(os.getloadavg()[0], 2)}
    return out


def _stack():
    if not hasattr(TL, "st"):
        TL.st = []
    return TL.st


def _cnt():
    if not hasattr(TL, "d"):
        TL.d = {"fsync_calls": 0, "fsync_s": 0.0, "write_files": 0, "write_bytes": 0,
                "copy_files": 0, "copy_bytes": 0, "process_spawns": 0, "json_parses": 0, "read_bytes": 0,
                "file_reads": 0, "tmp_write_bytes": 0}
    return TL.d


def _snap():
    return dict(_cnt())


def _delta(before):
    now = _snap()
    out = {}
    for k in now:
        diff = now[k] - before.get(k, 0)
        if diff:
            out[k] = round(diff, 6) if isinstance(diff, float) else diff
    return out


def _set(obj, attr, fn):
    orig = getattr(obj, attr)
    setattr(obj, attr, fn)
    SAVED.append((obj, attr, orig))
def install_counter_hooks():
    orig_fsync = os.fsync

    def f_fsync(fd):
        t0 = time.monotonic()
        orig_fsync(fd)
        c = _cnt()
        c["fsync_calls"] += 1
        c["fsync_s"] += time.monotonic() - t0

    os.fsync = f_fsync
    SAVED.append((os, "fsync", orig_fsync))
    orig_wt = Path.write_text
    orig_wb = Path.write_bytes

    def f_wt(self, data, *a, **k):
        r = orig_wt(self, data, *a, **k)
        c = _cnt()
        c["write_files"] += 1
        c["write_bytes"] += len(str(data).encode("utf-8"))
        return r

    def f_wb(self, data, *a, **k):
        r = orig_wb(self, data, *a, **k)
        c = _cnt()
        c["write_files"] += 1
        c["write_bytes"] += len(data)
        return r

    Path.write_text = f_wt
    Path.write_bytes = f_wb
    SAVED.append((Path, "write_text", orig_wt))
    SAVED.append((Path, "write_bytes", orig_wb))
    orig_cf = shutil.copyfile

    def f_cf(src, dst, *a, **k):
        try:
            sz = os.path.getsize(src)
        except OSError:
            sz = 0
        r = orig_cf(src, dst, *a, **k)
        c = _cnt()
        c["copy_files"] += 1
        c["copy_bytes"] += sz
        return r

    shutil.copyfile = f_cf
    SAVED.append((shutil, "copyfile", orig_cf))
def install_more_counters():
    orig_init = subprocess.Popen.__init__

    def f_pi(self, *a, **k):
        orig_init(self, *a, **k)
        _cnt()["process_spawns"] += 1

    subprocess.Popen.__init__ = f_pi
    SAVED.append((subprocess.Popen, "__init__", orig_init))
    orig_jl = json.loads

    def f_jl(*a, **k):
        r = orig_jl(*a, **k)
        _cnt()["json_parses"] += 1
        return r

    json.loads = f_jl
    SAVED.append((json, "loads", orig_jl))
    orig_rt = Path.read_text

    def f_rt(self, *a, **k):
        r = orig_rt(self, *a, **k)
        _cnt()["read_bytes"] += len(str(r).encode("utf-8"))
        _cnt()["file_reads"] += 1
        return r

    Path.read_text = f_rt
    SAVED.append((Path, "read_text", orig_rt))


def make_scope(group, name, orig):
    def w(*a, **k):
        st = _stack()
        st.append(group)
        prev_scope = getattr(TL, "scope_name", "")
        TL.scope_name = name
        t0 = time.monotonic()
        try:
            return orig(*a, **k)
        finally:
            dt = time.monotonic() - t0
            SCOPES.append({"group": group, "name": name, "wall_s": dt, "t_start": t0})
            TL.scope_name = prev_scope
            st.pop()
    return w


def make_leaf(sub, orig):
    def w(*a, **k):
        st = _stack()
        grp = st[-1] if st else ""
        if not grp or getattr(TL, "leaf_active", False):
            # 两种情形只透传：不在被剖析段内；或已处于另一叶子内——外层
            # 叶子时长已完整包含本调用，再单记一叶会把嵌套双计进叶子之和
            # （热树预热轮 instrument_and_slot_prep.gh 过计的根因，本单
            # §SPEC-074① 修复）。thread-local 守卫：两腿并行互不误伤。
            return orig(*a, **k)
        TL.leaf_active = True
        try:
            before = _snap()
            t0 = time.monotonic()
            r = orig(*a, **k)
            dt = time.monotonic() - t0
            LEAVES.append({"group": grp, "sub": sub, "duration_s": round(dt, 5),
                           "workload": _delta(before),
                           "scope_name": getattr(TL, "scope_name", "") or (st[-1] if st else "")})
            return r
        finally:
            TL.leaf_active = False
    return w
def install_seam_hooks():
    from godot_qa_toolkit.attrmap import ledger_cycle as lc, ledger_gate as lg, ledger_writeback as lwb
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap import ledger_key as lk_probe
    from godot_qa_toolkit.measurement import renew_exec, increment_runner as ir, ledger_gut_leg as lgl
    from godot_qa_toolkit.measurement import ledger_gherkin_leg as lgh
    from godot_qa_toolkit.gutexec import exec_slot
    from godot_qa_toolkit.gherkin import addon as gh_addon
    from godot_qa_toolkit.measurement import backup

    _set(lc, "_load_state", make_scope("pre_load", "_load_state", lc._load_state))
    _set(lg, "load_inputs", make_leaf("load_inputs", lg.load_inputs))
    _set(lg, "records_state", make_leaf("records_state_in_load", lg.records_state))
    orig_tpl_once = renew_exec.shared_templates_once

    def _tpl_once_recorder(root, inst_targets, recipe):
        # D-026：进程池 worker 内的叶子留在 worker 内存——这里只记录父进程
        # 可知的规模与池宽度（不改函数行为与返回值），供并行段整体准备项用。
        # 容缺：基线 5901c81c 的 increment_runner 尚无 _parallel_workers_from_env，
        # 读取失败按串行记 1（该版本本身无模板并行池）。
        from godot_qa_toolkit.measurement import increment_runner as _ir

        wfn = getattr(_ir, "_parallel_workers_from_env", None)
        _TPL_META["n"] = len(inst_targets or [])
        _TPL_META["workers"] = int(wfn()) if callable(wfn) else 1
        res = orig_tpl_once(root, inst_targets, recipe)
        _TPL_META["built"] = len(res or {})
        return res

    _set(renew_exec, "shared_templates_once",
         make_scope("templates", "templates", _tpl_once_recorder))
    _set(ir, "_attr_template_entry", make_leaf("attr_template_entry", ir._attr_template_entry))
    _set(lc, "_write_and_commit", make_scope("harvest", "_write_and_commit", lc._write_and_commit))
    _set(lc, "_csv_harvest_plan", make_leaf("csv_harvest_plan", lc._csv_harvest_plan))
    for name in ("_csv_doc_for_ingest", "_prepare_base_records", "_writeback_extra",
                 "_merged_instrumentable", "_file_identities_map",
                 "_final_pointer_sets", "_arms_and_feature_meta", "_build_meta_updates",
                 "_non_whitewash_tests_face", "prune_stale_gut_identities"):
        _safe_leaf(lwb, name, "wb:" + name)
    if hasattr(lwb, "gdself") and hasattr(lwb.gdself, "build_index"):
        _safe_leaf(lwb.gdself, "build_index", "wb:build_index")
    else:
        SKIPPED_HOOKS.append("wb:build_index")
    _set(ls, "merge_heads", make_leaf("wb:merge_heads_commit", ls.merge_heads))
    # §SPEC-074①：写回逐条归因内层叶子（逐条构建 / 逐条落盘 / 索引与
    # 摘要各建一次 / 逐条全表扫描计数——消除后应为 0 次）。缝隙在
    # 基线侧旧代码上可能不存在：容缺记入 skipped_hooks，不炸安装。
    _safe_leaf(lwb, "_store_built", "wb:store_built")
    _safe_leaf(lwb, "_build_script_lane_index", "wb:script_lane_index_build")
    _safe_leaf(lwb, "_build_feature_rel_index", "wb:feature_rel_index_build")
    _safe_leaf(lwb, "_old_script_lane_rec_impl", "wb:script_lane_full_scan")
    _safe_leaf(lwb, "merge_lines_for_record", "wb:merge_lines_for_record")
    _safe_leaf(lwb, "_merge_functions_for", "wb:merge_functions")
    _safe_leaf(lk_probe, "collect_record_inputs", "wb:collect_record_inputs")
    _safe_leaf(lk_probe, "compute_record_key", "wb:compute_record_key")
    _safe_leaf(lc, "_prod_universe", "sel:prod_universe")
    _set(lwb, "_apply_gut_method_facts", make_scope("harvest", "apply_gut_method", lwb._apply_gut_method_facts))
    _set(lwb, "_apply_script_lane_facts", make_scope("harvest", "apply_script_lane", lwb._apply_script_lane_facts))
    _set(lwb, "_apply_gherkin_facts", make_scope("harvest", "apply_gherkin", lwb._apply_gherkin_facts))
    _safe_leaf(lwb, "_gut_opt", "wb:gut_opt")
    _safe_leaf(lwb, "_gherkin_opt", "wb:gherkin_opt")
    _safe_leaf(lwb, "_script_skipped", "wb:script_skipped")
    _safe_leaf(lwb, "_candidates_with_ran", "wb:candidates_with_ran")
    _safe_leaf(lwb, "_script_lane_cands", "wb:script_lane_cands")
    _safe_leaf(lwb, "_drop_gherkin_for_rerun_keys", "wb:drop_gherkin_rerun")
    if hasattr(ls, "_write_tmp"):
        orig_wt = ls._write_tmp

        def f_wt(dst, payload, durable):
            r = orig_wt(dst, payload, durable)
            # 落盘字节并入所在逐条落盘叶子的 workload（不单独成叶，避免
            # 嵌套双计触发负控）
            _cnt()["tmp_write_bytes"] += len(payload)
            return r

        _set(ls, "_write_tmp", f_wt)
    else:
        SKIPPED_HOOKS.append("wb:tmp_write_bytes")
SKIPPED_HOOKS = []
_TPL_META = {"n": 0, "built": 0, "workers": 1}


def _safe_leaf(obj, attr, label):
    if not hasattr(obj, attr):
        SKIPPED_HOOKS.append(label)
        return
    _set(obj, attr, make_leaf(label, getattr(obj, attr)))


def install_prep_hooks():
    from godot_qa_toolkit.measurement import increment_runner as ir, ledger_gut_leg as lgl
    from godot_qa_toolkit.measurement import ledger_gherkin_leg as lgh, backup
    from godot_qa_toolkit.gutexec import exec_slot
    from godot_qa_toolkit.gherkin import addon as gh_addon

    for obj, attr, nm in (
            (lgl, "_instrument_texts", "instrument_texts"),
            (ir, "_rerun_hook_files", "rerun_hook_files"),
            (ir, "_gherkin_leg_texts", "gherkin_leg_texts"),
            (lgl, "_slot_stage_maps", "slot_stage_maps"),
            (ir, "_increment_backup_stage", "increment_backup_stage"),
            (exec_slot, "sync_slot_tree", "sync_slot_tree"),
            (backup, "_recover_stale_backups", "recover_stale_backups"),
            (backup, "require_clean_stage_face", "require_clean_stage_face"),
            (lgl, "_put_texts", "put_instrumented_texts"),
            (gh_addon, "compile_preflight", "gherkin_compile_preflight")):
        _safe_leaf(obj, attr, "prep:" + nm)


def _install_fresh_scope():
    from godot_qa_toolkit.attrmap import ledger_cycle as lc
    _set(lc, "_records_state", make_scope("freshness", "freshness", lc._records_state))


def _install_leg_scopes():
    from godot_qa_toolkit.measurement import ledger_gut_leg as lgl, ledger_gherkin_leg as lgh
    _set(lgl.GutInstrumentedAdapter, "prepare_wave",
         make_scope("gut_prep", "gut_prepare_wall", vars(lgl.GutInstrumentedAdapter)["prepare_wave"]))
    for nm, cls in inspect.getmembers(lgh, inspect.isclass):
        if cls.__module__ == lgh.__name__ and "prepare_wave" in vars(cls):
            _set(cls, "prepare_wave", make_scope("gh_prep", "gh_prepare_wall", vars(cls)["prepare_wave"]))


def install_all_hooks():
    install_counter_hooks()
    install_more_counters()
    install_seam_hooks()
    install_prep_hooks()
    _install_fresh_scope()
    _install_leg_scopes()
    from godot_qa_toolkit.attrmap import ledger_cycle as lc
    _set(lc, "_compute_selection", make_scope("selection", "selection", lc._compute_selection))


def restore_all():
    for obj, attr, orig in reversed(SAVED):
        try:
            setattr(obj, attr, orig)
        except (AttributeError, TypeError):
            pass
    SAVED.clear()


def _merge_leaf_records(recs):
    by_name = {}
    for r in recs:
        name = r["sub"]
        item = by_name.setdefault(name, {"name": name, "duration_s": 0.0, "workload": {}, "calls": 0})
        item["duration_s"] += r["duration_s"]
        item["calls"] += 1
        for k, v in (r.get("workload") or {}).items():
            if isinstance(v, (int, float)):
                item["workload"][k] = item["workload"].get(k, 0) + v
    out = []
    for item in by_name.values():
        item["duration_s"] = round(item["duration_s"], 4)
        wl = {k: (round(v, 6) if isinstance(v, float) else v) for k, v in item["workload"].items() if v}
        wl["calls"] = item["calls"]
        item["workload"] = wl
        out.append({"name": item["name"], "duration_s": item["duration_s"], "workload": wl})
    return out
def _gut_src(hot_rel, n_funcs=1):
    funcs = "\n\n".join(
        f"func test_hot_value_{i}() -> void:\n\tassert_eq(P.new().value(), 7)"
        for i in range(max(1, int(n_funcs))))
    return (f'extends GutTest\nconst P = preload("res://{hot_rel}")\n\n{funcs}\n')


def _prod_src(ret):
    return f"extends Node\n\nfunc value() -> int:\n\treturn {ret}\n"


def build_small_fixture(root: Path, godot: str, gut_src: str, gh_src: str) -> dict:
    from godot_qa_toolkit.measurement.renew_runtime import (
        isolated_probe_env, remove_isolated_probe_env)

    t0 = time.monotonic()
    pf._build_fixture(root, godot, gut_src, gh_src, {})
    (root / "systems" / "prod").mkdir(parents=True, exist_ok=True)
    (root / "systems" / "prod" / "hot_a.gd").write_text(_prod_src(7), encoding="utf-8")
    (root / "systems" / "prod" / "cold_b.gd").write_text(_prod_src(2), encoding="utf-8")
    tests_dir = root / "tests" / "unit"
    for i in range(24):
        (tests_dir / f"test_hot_{i + 1:02d}.gd").write_text(
            _gut_src("systems/prod/hot_a.gd"), encoding="utf-8")
    for i in range(2):
        (tests_dir / f"test_cold_{i + 1:02d}.gd").write_text(
            _gut_src("systems/prod/cold_b.gd"), encoding="utf-8")
    feats_dir = root / "addons" / "gqt_gherkin" / "features"
    for i in range(4, 8):
        name = f"f{i + 1:02d}"
        (feats_dir / f"{name}.feature").write_text(pf._feature_src(name), encoding="utf-8")
    env, iso_root = isolated_probe_env()
    try:
        r = subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                           capture_output=True, text=True, timeout=180, env={**env, "GQT_CSV_READ_LOG": ""})
        if r.returncode != 0:
            raise RuntimeError(f"small fixture import rc={r.returncode}: {(r.stderr or '')[-300:]}")
    finally:
        remove_isolated_probe_env(iso_root)
    return {"small_root": str(root), "hot_prod": "systems/prod/hot_a.gd", "hot_scripts_written": 24,
            "wall_s": round(time.monotonic() - t0, 1)}


MID_PROD_FILES = ("systems/prod/hot_a.gd", "systems/prod/bulk_a.gd",
                  "systems/prod/bulk_b.gd", "systems/prod/bulk_c.gd",
                  "systems/prod/bulk_d.gd", "systems/prod/bulk_e.gd",
                  "systems/prod/bulk_f.gd")


def build_mid_fixture(root: Path, godot: str, gut_src: str, gh_src: str) -> dict:
    """§SPEC-075①：确定性中夹具——账本记录量级为 KOL 的一成到四成
    （约 520～2100 条；30 hot 脚本×3 用例 + 120 bulk 脚本×2 用例 +
    48 feature ≈ 616 条），含「同一脚本多条记录」形态（hot 脚本各 3 条、
    bulk 脚本各 2 条）；源内容全部由常量模板生成，同参数两次生成文件
    清单与摘要一致；只读 KOL 源目录 addons 下两个目录作引擎侧来源，
    不写 KOL 源目录。"""
    from godot_qa_toolkit.measurement.renew_runtime import (
        isolated_probe_env, remove_isolated_probe_env)

    t0 = time.monotonic()
    pf._build_fixture(root, godot, gut_src, gh_src, {})
    (root / "systems" / "prod").mkdir(parents=True, exist_ok=True)
    (root / "systems" / "prod" / "hot_a.gd").write_text(_prod_src(7), encoding="utf-8")
    for name in MID_PROD_FILES[1:]:
        (root / name).write_text(_prod_src(len(name)), encoding="utf-8")
    tests_dir = root / "tests" / "unit"
    # 30 个脚本引用 hot_a（gut 选靶落在 20～40 区间），各 3 条用例——
    # 「同一脚本多条记录」形态；bulk 120 脚本各 2 条用例分摊 6 个生产文件
    for i in range(30):
        (tests_dir / f"test_hot_{i + 1:02d}.gd").write_text(
            _gut_src("systems/prod/hot_a.gd", 3), encoding="utf-8")
    bulk_cycle = MID_PROD_FILES[1:]
    for i in range(120):
        (tests_dir / f"test_bulk_{i + 1:02d}.gd").write_text(
            _gut_src(bulk_cycle[i % len(bulk_cycle)], 2), encoding="utf-8")
    feats_dir = root / "addons" / "gqt_gherkin" / "features"
    for i in range(48):
        name = f"m{i + 1:02d}"
        (feats_dir / f"{name}.feature").write_text(pf._feature_src(name), encoding="utf-8")
    env, iso_root = isolated_probe_env()
    try:
        r = subprocess.run([godot, "--headless", "--path", str(root), "--import"],
                           capture_output=True, text=True, timeout=300, env={**env, "GQT_CSV_READ_LOG": ""})
        if r.returncode != 0:
            raise RuntimeError(f"mid fixture import rc={r.returncode}: {(r.stderr or '')[-300:]}")
    finally:
        remove_isolated_probe_env(iso_root)
    return {"fixture_scale": "mid", "small_root": str(root),
            "hot_prod": "systems/prod/hot_a.gd", "gut_scripts_written": 150,
            "features_written": 48,
            "hot_same_script_records": 90, "bulk_same_script_records": 240,
            "wall_s": round(time.monotonic() - t0, 1)}


def _current_records(root: Path) -> list:
    from godot_qa_toolkit.attrmap import ledger_store as ls

    recs = ls.current_records(str(root))
    if isinstance(recs, dict):
        return list(recs.values())
    return list(recs or [])


def _records_summary(root: Path) -> dict:
    from godot_qa_toolkit.attrmap import ledger_gate as lg

    st = lg.records_state(str(root))
    kinds = {}
    for mm in st.get("mismatches") or []:
        k = str(mm.get("kind") or "unknown")
        kinds[k] = int(kinds.get(k, 0)) + 1
    return {"fresh": bool(st.get("fresh")), "mismatch_count": len(st.get("mismatches") or []),
            "missing_count": len(st.get("missing") or []), "mismatch_kinds": kinds}
def _guard_existing_root(root: Path):
    exists = root.exists()
    is_dir = root.is_dir()
    has_git = ".git" in root.parts or (root / ".git").exists()
    has_pg = (root / "project.godot").is_file()
    reason = pp.guard_root_pure(str(root), exists, is_dir, has_git, has_pg, [str(p) for p in PROTECTED])
    if reason:
        return reason
    hl = subprocess.run(["find", str(root), "-type", "f", "-links", "+1"], capture_output=True, text=True)
    n = len(hl.stdout.splitlines())
    if n:
        return f"copy contains {n} hardlinked files"
    return ""


def _prepare_root(args, report):
    if args.scenario == "small" or args.on_small_fixture or getattr(args, "fixture", "") in ("small", "mid"):
        godot, gut_src, gh_src, miss = _fixture_sources()
        if miss:
            return None, report, f"small fixture needs env sources, missing: {miss}", 2
        scale = "small" if args.scenario == "small" else (getattr(args, "fixture", "") or "small")
        if args.scenario == "small" and args.small_root:
            sroot = Path(args.small_root).resolve()
        elif args.scenario == "small":
            sroot = Path(tempfile.mkdtemp(prefix="b06e2_small_"))
            report["_auto_fixture_root"] = str(sroot)
        elif args.fixture == "mid" and args.small_root:
            sroot = Path(args.small_root).resolve()
        elif args.fixture == "mid":
            sroot = Path(tempfile.mkdtemp(prefix="b06e2_mid_")) / "fixture"
            report["_auto_fixture_root"] = str(sroot.parent)
        elif args.fixture == "small" and args.small_root:
            # §SPEC-075④（停点 B 二审第 1 项）：--fixture small 与 mid 同
            # 口径认 --small-root，且绝不删除（等价比对要在同一棵树上
            # 读到两侧账本，自动建+删会让等价空转 0=0）。
            sroot = Path(args.small_root).resolve()
        elif args.fixture == "small":
            sroot = Path(tempfile.mkdtemp(prefix="b06e2_fixture_small_")) / "fixture"
            report["_auto_fixture_root"] = str(sroot.parent)
        else:
            sroot = Path(tempfile.mkdtemp(prefix="b06e2_on_small_")) / "fixture"
            report["_auto_fixture_root"] = str(sroot.parent)
        if scale == "mid":
            report["fixture"] = build_mid_fixture(sroot, godot, gut_src, gh_src)
            report["fixture_scale"] = "mid"
        else:
            report["fixture"] = build_small_fixture(sroot, godot, gut_src, gh_src)
            report["fixture_scale"] = "small"
        report["project_root"] = str(sroot)
        report["root_mode"] = "small-fixture-exclusive"
        return sroot, report, "", 0
    root = Path(args.project_root).resolve()
    gerr = _guard_existing_root(root)
    if gerr:
        return None, report, gerr, 2
    report["project_root"] = str(root)
    report["root_mode"] = "existing-copy"
    return root, report, "", 0


def _fixture_sources():
    godot = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot") or ""
    gut_src = os.environ.get("GQT_FORMS_GUT_DIR") or ""
    gh_src = os.environ.get("GQT_GHERKIN_ADDON_DIR") or ""
    missing = [n for n, v in (("GQT_GODOT_BIN", godot), ("GQT_FORMS_GUT_DIR", gut_src),
                              ("GQT_GHERKIN_ADDON_DIR", gh_src)) if not v or not Path(v).exists()]
    return godot, gut_src, gh_src, missing
def _group_records(group):
    return _merge_leaf_records([r for r in LEAVES if r["group"] == group])


def _scope_wall(name):
    return round(sum(s["wall_s"] for s in SCOPES if s["name"] == name), 4)


def _prebuild_if_needed(root: Path, le):
    heads = root / ".qa-cache" / "ledger-v1" / "heads.json"
    if heads.is_file():
        return ""
    try:
        out = le.refresh_ledger(str(root), files=None, timeout_s=None, renew_budget_s=None)
    except Exception as exc:
        return f"prebuild failed: {type(exc).__name__}: {exc}"
    return "" if out.get("fresh") else "prebuild not fresh"


def _touch_file(p: Path, tag: str):
    """场景触碰（幂等）：标记只补一次、内容稳定——夹具档各轮共享同一棵
    树、轮前仅重置账本，逐轮追加会让每轮文件摘要不同，「基线/受验同输
    入」被破坏（等价比对把触碰伪差判成 field_diffs，本单 small/gut 实测
    24 条全是该文件 sha 与派生 key）。幂等后各轮同树同摘要，等价比对
    才是两版续新语义的真实对照。"""
    txt = p.read_text(encoding="utf-8")
    marker = "\n# " + tag + "\n"
    if not txt.endswith(marker):
        p.write_text(txt + marker, encoding="utf-8")


def _apply_scenario_action(args, root, report, le):
    sc = args.scenario
    if sc in ("full", "small"):
        ldir = root / ".qa-cache" / "ledger-v1"
        if ldir.exists():
            shutil.rmtree(ldir)
        report["pre_action"] = "removed ledger dir for full first build"
        return None, ""
    err = _prebuild_if_needed(root, le)
    if err:
        return None, err
    if sc == "gut":
        recs = _current_records(root)
        prod_rels = sorted(str(p.relative_to(root)) for p in root.rglob("*.gd")
                           if str(p.relative_to(root)).startswith("systems/"))
        sel = pp.select_gut_target(recs, prod_rels, 20, 40)
        rel = (sel.get("chosen") or {}).get("file") or ""
        if not rel:
            return None, "no GUT-selectable systems/*.gd production target found in ledger"
        _touch_file(root / rel, "b06e2 selective touch")
        report["chosen"] = {"scenario": "gut", **sel["chosen"], "candidates": sel["candidates"],
                            "gut_records": sel["gut_records"], "gut_scripts_total": sel["gut_scripts_total"]}
        return [rel], ""
    sel = pp.select_feature_target(_current_records(root), None)
    feats = [f for f in sel["candidates"] if (root / f).is_file()]
    rel = feats[0] if feats else (sel.get("file") or "")
    if not rel or not (root / rel).is_file():
        return None, "no .feature target with ledger records and existing file found"
    _touch_file(root / rel, "b06e2 feature touch")
    report["chosen"] = {"scenario": "feature", "file": rel, **sel}
    return [rel], ""
def _leg_windows(group):
    ws = [s for s in SCOPES if s["group"] == group]
    if not ws:
        return [], (0.0, 1.0)
    t0 = min(s["t_start"] for s in ws)
    t1 = max(s["t_start"] + s["wall_s"] for s in ws)
    return [(s["t_start"], s["t_start"] + s["wall_s"]) for s in ws], (t0, t1)


def _leg_or_skip(recs, wall):
    if wall <= 0 and not recs:
        return {"ok": True, "skipped": True, "wall_s": 0.0, "items": [],
                "reason": "arm not executed in this scenario"}
    return pp.decompose_leg(recs, wall)


APPLY_GLUE_SCOPES = ("apply_gut_method", "apply_script_lane", "apply_gherkin")
HARVEST_TOP_SCOPE = "_write_and_commit"
SEL_GLUE_SCOPES = ("selection",)


def _scope_glue_records(scope_names, group, label_prefix, nested_scope_names=()):
    """§SPEC-074①：「其余」子步——scope 范围墙钟 − 该范围内已挂叶子的
    时长＝未细化的胶水时间（逐条构建、逐条落盘等各自的归因不重复计入；
    选测段的 build_index 经全局 gdself 单点挂叶，胶水补齐剩余）。
    ``nested_scope_names``：时间上包含于本 scope 内的子 scope，其墙钟已
    由各自子步（含其胶水）承载，从本 scope 的覆盖基数中扣除以免双计。"""
    out = []
    leaves_by_scope = {}
    for r in LEAVES:
        name = r.get("scope_name") or ""
        leaves_by_scope[name] = leaves_by_scope.get(name, 0.0) + r["duration_s"]
    for s in SCOPES:
        if s["name"] not in scope_names or s["group"] != group:
            continue
        covered = leaves_by_scope.get(s["name"], 0.0)
        s_end = s["t_start"] + s["wall_s"]
        for t in SCOPES:
            if t["name"] in nested_scope_names and t["group"] == group \
                    and t["t_start"] >= s["t_start"] \
                    and t["t_start"] + t["wall_s"] <= s_end + 1e-9:
                covered += t["wall_s"]
        glue = round(max(0.0, s["wall_s"] - covered), 4)
        if glue > 0:
            out.append({"name": f"{label_prefix}:{s['name']}_glue",
                        "duration_s": glue, "workload": {}})
    return out


def _apply_glue_records():
    return (_scope_glue_records(APPLY_GLUE_SCOPES, "harvest", "wb")
            + _scope_glue_records((HARVEST_TOP_SCOPE,), "harvest", "wb",
                                  nested_scope_names=APPLY_GLUE_SCOPES))


def _build_substeps(stages, records_total, conc_stat):
    from godot_qa_toolkit.measurement import increment_runner as _ir_mod

    tpl_wall = float(stages.get("templates") or 0.0)
    min_files = getattr(_ir_mod, "TEMPLATE_PARALLEL_MIN_FILES", None)
    tpl_par = pp.parallel_templates_active(_TPL_META.get("n", 0),
                                           _TPL_META.get("workers", 0), min_files)
    sel = pp.decompose_leg(_group_records("selection") + _scope_glue_records(
        SEL_GLUE_SCOPES, "selection", "sel"),
        float(stages.get("selection") or 0.0))
    tpl = pp.templates_decomposition(
        _group_records("templates"), tpl_wall,
        n_templates_files=_TPL_META.get("built") or _TPL_META.get("n", 0),
        workers=_TPL_META.get("workers", 1), parallel=tpl_par)
    wb = pp.decompose_leg(_group_records("harvest") + _apply_glue_records(),
                          float(stages.get("harvest_writeback") or 0.0))
    rec = pp.decompose_leg(_group_records("freshness"), float(stages.get("freshness_recheck") or 0.0))
    leg_g = _leg_or_skip(_group_records("gut_prep") + _scope_glue_records(
        ("gut_prepare_wall",), "gut_prep", "prep"),
        _scope_wall("gut_prepare_wall"))
    leg_h = _leg_or_skip(_group_records("gh_prep") + _scope_glue_records(
        ("gh_prepare_wall",), "gh_prep", "prep"),
        _scope_wall("gh_prepare_wall"))
    active = [{"name": nm, "duration_s": d["wall_s"], "workload": {}}
              for nm, d in (("gut_arm_prepare_wave", leg_g), ("gh_arm_prepare_wave", leg_h)) if not d.get("skipped")]
    conc = pp.aggregate_concurrent_substeps(active, float(stages.get("instrument_and_slot_prep") or 0.0))
    conc["legs"] = {"gut": leg_g, "gh": leg_h}
    conc["actual_concurrency"] = conc_stat
    wb["stage_unit_workload"] = {"write_records_total_in_ledger": records_total}
    return {"selection": sel, "templates": tpl, "instrument_and_slot_prep": conc,
            "harvest_writeback": wb, "freshness_recheck": rec}
import argparse


def _negctl_selftest():
    doubled = [{"name": "ingest", "duration_s": 0.8}, {"name": "ingest", "duration_s": 0.8},
               {"name": "csv", "duration_s": 0.2}]
    agg = pp.aggregate_substeps(doubled, 1.0)
    return agg["ok"] is False and "double counting" in agg["reason"]


def _git_head():
    r = subprocess.run(["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
                       capture_output=True, text=True, timeout=20)
    return r.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    ap.add_argument("--scenario", required=True, choices=("full", "gut", "feature", "small"))
    ap.add_argument("--report", required=True)
    ap.add_argument("--small-root", default="")
    ap.add_argument("--on-small-fixture", action="store_true")
    ap.add_argument("--commit", default="")
    ap.add_argument("--keep-fixture", action="store_true")
    ap.add_argument("--skip-coverage", action="store_true",
                    help="基线轮：跳过覆盖与残差校验（§SPEC-075④），其余照常")
    ap.add_argument("--fixture", default="", choices=("", "small", "mid"),
                    help="§SPEC-075：按档位确定性生成夹具（mid 为 KOL 一成到四成量级）")
    args = ap.parse_args()
    report = {"script": SCRIPT_NAME, "ok": False, "scenario": args.scenario}
    report["_report_path"] = str(Path(args.report).resolve())
    if not _negctl_selftest():
        return _fail(report, "negative_control", "negctl selftest failed: doubled not flagged", 1)
    report["negative_control"] = {"ran": True, "flagged": True}
    root, report, err, rc = _prepare_root(args, report)
    if err:
        return _fail(report, "guard" if rc == 2 else "fixture", err, rc)
    report["commit"] = args.commit or _git_head()
    report["machine_load"] = _machine_load()
    from godot_qa_toolkit.attrmap import ledger_entry as le
    files, act_err = _apply_scenario_action(args, root, report, le)
    if act_err:
        return _fail(report, "prepare", act_err, 1)
    LEAVES.clear()
    SCOPES.clear()
    install_all_hooks()
    t0 = time.monotonic()
    out, run_err = None, ""
    try:
        out = le.refresh_ledger(str(root), files=files, timeout_s=None, renew_budget_s=None)
    except Exception as exc:
        run_err = f"refresh_ledger failed: {type(exc).__name__}: {exc}"
    outer_wall = round(time.monotonic() - t0, 3)
    restore_all()
    if out is None or run_err:
        return _fail(report, "refresh_ledger", run_err or "refresh returned None")
    rc_f = _finalize(report, root, out, outer_wall, files,
                     skip_coverage=getattr(args, "skip_coverage", False))
    if report.get("_auto_fixture_root") and not args.keep_fixture:
        shutil.rmtree(report["_auto_fixture_root"], ignore_errors=True)
    return rc_f
def _finalize(report, root, out, outer_wall, files, skip_coverage=False):
    ex = out.get("executor") or {}
    stages = ex.get("stages_s") or {}
    total_wall = ex.get("total_wall_s")
    loads = _records_summary(root)
    recs_total = len(_current_records(root))
    gw, gspan = _leg_windows("gut_prep")
    hw, hspan = _leg_windows("gh_prep")
    wins = list(gw) + list(hw)
    span = (min(gspan[0], hspan[0]), max(gspan[1], hspan[1])) if (gspan and hspan) else (0.0, 1.0)
    conc_stat = pp.overlap_concurrency(wins, span)
    conc_stat["process_spawns_in_prep"] = sum(
        (r.get("workload") or {}).get("process_spawns", 0) for r in LEAVES if r["group"] in ("gut_prep", "gh_prep"))
    sub = _build_substeps(stages, recs_total, conc_stat)
    report["walls_s"] = {"outer_wall_s": outer_wall, "total_wall_s": total_wall}
    report["total_wall_s"] = total_wall
    report["outer_wall_s"] = outer_wall
    report["pre_cycle_s"] = round(outer_wall - float(total_wall or 0.0), 3)
    pre_load = pp.decompose_leg(_group_records("pre_load"), _scope_wall("_load_state"))
    report["pre_cycle"] = {"pre_load_wall_s": _scope_wall("_load_state"),
                           "selection_wall_s": float(stages.get("selection") or 0.0),
                           "pre_load_substeps": pre_load,
                           "note": "state load and export/merge outside total_wall_s separated from selection timer"}
    report["stages_s"] = stages
    report["substeps"] = sub
    report["concurrency"] = {"instrument_and_slot_prep": conc_stat}
    report["sums"] = pp.sums_for_report(stages)
    report["loads"] = loads
    report["skipped_hooks"] = list(SKIPPED_HOOKS)
    in_range_ok = True
    if report.get("scenario") == "gut" and report.get("chosen"):
        in_range_ok = bool(report["chosen"].get("in_range"))
    report["checks"] = {
        "profile_not_change_behavior": bool(loads["fresh"] and loads["missing_count"] == 0),
        "stages_from_original_timers": bool(stages),
        "outer_covers_total": outer_wall >= float(total_wall or 0.0),
        "gut_target_in_range": in_range_ok,
    }
    report["failures"] = pp.validate_profile_report(report, baseline=skip_coverage)
    if skip_coverage:
        report["coverage_gate"] = "baseline-skip (§SPEC-075④)"
    if not report["failures"]:
        report["failures"] = [k for k, v in report["checks"].items() if not v]
    report["ok"] = (not report["failures"]) and all(report["checks"].values())
    Path(report["_report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(json.dumps(_summary(report), ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    import argparse as _ap  # noqa: F401
    sys.exit(main())
