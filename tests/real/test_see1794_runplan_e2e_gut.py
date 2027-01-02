"""B06c U1 小夹具真机 E2E：GUT 路由覆盖（冷批单/多批、串行、常驻禁 bail、钩子、精确面、超时补跑）。

每个文件收集 ≤18 条；全部用例标 ``real_godot``（目标在 ``REAL_GODOT_LABELS`` 登记，Bazel 宏自动
挂引擎/GUT runfiles 与隔离参数）。小夹具一次 ``--import`` 冻结为只读模板，逐用例真拷贝克隆。
本批导出 ``COVERED_ROUTES`` 为裁定附件 §7.3 ``GUT-*`` 类别 ID 的 **U1 已实现子集**，终验全集核对在 B10c。
"""

from __future__ import annotations

import atexit
from functools import lru_cache
import json
import shutil
import tempfile
import threading
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine, perf
from godot_qa_toolkit import gutexec
from godot_qa_toolkit.gutexec.types import RunRequest, Selection
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunPlanError, RunSpec,
    execute_run, plan_run,
)
from tests.support.real_godot import (
    build_real_project_template, engine_subprocess_env, require_gut_addon_src,
    require_real_godot, restore_gqt_env, set_gqt_env, snapshot_gqt_env,
)
from tests.support.runplan_e2e_verify import (
    BUSINESS_GUT_SCRIPT, g6_business_gut_argvs, read_g6_launches,
    verify_concurrency_cap, verify_oracle_entry, verify_process_count,
    verify_result_equivalence, verify_routes_covered,
)

# T3：真机自证收集器——每个测试仅在自己全部断言通过后登记自己负责的 route；
# 模块收尾测试断言登记集合覆盖 COVERED_ROUTES（缺任何一个类别立即失败）。
_OBSERVED_ROUTES: set = set()


def _mark_route(*ids: str) -> None:
    _OBSERVED_ROUTES.update(ids)

pytestmark = pytest.mark.real_godot

# U1 本批先实现的 GUT 路由类别子集（裁定附件 §7.3 全集核对在 B10c 收口）。
COVERED_ROUTES = frozenset({
    "GUT-COLD-1", "GUT-COLD-P", "GUT-SERIAL-J1", "GUT-RESIDENT-OPT",
    "GUT-MARK-NONE", "GUT-MARK-TM", "GUT-RECURSE-EXACT", "GUT-PROBE-REPAIR",
})

CAP_SNAPSHOTS = {
    2: {"mem_total_mib": 11400, "mem_available_mib": 9352, "cores": 6},  # pin: implementation-behavior: runplan 对照二档机器内存模型总容量固定为 11400
    3: {"mem_total_mib": 14088, "mem_available_mib": 12040, "cores": 8},  # pin: implementation-behavior: runplan 链路三核档可用内存基线数据取 12040
    4: {"mem_total_mib": 16776, "mem_available_mib": 14728, "cores": 12},  # pin: implementation-behavior: gut 端到端第四档资源剖面内存规模固定 16776
    6: {"mem_total_mib": 22856, "mem_available_mib": 20808, "cores": 16},  # pin: implementation-behavior: gut 真机高并发档内存快照可用量记录 20808
}


def cap_snapshot(cap: int, entry: str = "gut_run") -> dict:
    s = dict(CAP_SNAPSHOTS[cap])
    snap = {"sampled_at": 0.0, "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
            "load1": 0.0, "load5": 0.0, **s}
    assert perf.entry_dynamic_cap(snap, entry) == cap, f"calibrated snapshot failed for cap={cap}"
    return snap


class SpawnTracker:
    """经 RunAdapters.spawn 注入的真实拉起计数与并发峰值观测（进程退出才归还 inflight）。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.inflight = 0
        self.peak = 0
        self.argvs: list[list[str]] = []

    def __call__(self, argv, **kw):
        with self.lock:
            self.inflight += 1
            self.peak = max(self.peak, self.inflight)
            self.argvs.append(list(argv))
        try:
            return engine.spawn_godot(list(argv), **kw)
        finally:
            with self.lock:
                self.inflight -= 1


class G6LedgerSession:
    """用 S7 单源 set_gqt_env/restore_gqt_env 管理单次场景独立 G6 拉起账文件。"""

    def __init__(self, tmp_path: Path, tag: str):
        self.path = tmp_path / f"g6_{tag}.jsonl"
        self.snap = None

    def __enter__(self) -> Path:
        self.snap = snapshot_gqt_env()
        set_gqt_env({"GQT_G6_LEDGER": str(self.path)})
        return self.path

    def __exit__(self, *exc):
        if self.snap is not None:
            restore_gqt_env(self.snap)
        return False


def _gd(t: str) -> str:
    return t.lstrip("\n").replace("\n    ", "\n\t").replace("\n        ", "\t\t")


def _simple_green(n_tests: int = 2) -> str:
    body = "extends GutTest\n"
    for i in range(n_tests):
        body += f"\nfunc test_green_{i}() -> void:\n\tassert_eq({i} + {i}, {2 * i})\n"
    return body


CSV_HELPER_GD = '''
func _slot_info() -> Dictionary:
\tvar has_m := Engine.has_meta("gqt_cov_slot")
\tvar slot := int(Engine.get_meta("gqt_cov_slot", 0)) if has_m else -1
\tvar reg: Array = Engine.get_meta("gqt_cov_ctx_registry", [])
\tvar ident := ""
\tif slot > 0 and slot <= reg.size():
\t\tvar entry := String(reg[slot - 1])
\t\tif entry.begins_with("test\\t"):
\t\t\tident = entry.substr(5)
\treturn {"has_meta": has_m, "slot": slot, "identity": ident}
func _emit_obs(tag: String) -> void:
\tvar txt := FileAccess.get_file_as_string("res://data/numbers.csv")
\tif txt.length() == 0:
\t\tpush_error("empty fixture csv")
\tvar info := _slot_info()
\tinfo["script"] = get_script().resource_path
\tinfo["tag"] = tag
\tvar base := OS.get_environment("GQT_MARK_PROBE_OUT")
\tif base != "":
\t\tvar f := FileAccess.open(base + "." + str(OS.get_process_id()) + ".jsonl", FileAccess.WRITE_READ if FileAccess.file_exists(base + "." + str(OS.get_process_id()) + ".jsonl") else FileAccess.WRITE)
\t\tif f != null:
\t\t\tf.seek_end()
\t\t\tf.store_line(JSON.stringify(info))
\t\t\tf.close()
\tvar csv_log := OS.get_environment("GQT_CSV_READ_LOG")
\tif csv_log != "" and tag != "before_each":
\t\tvar cf := FileAccess.open(csv_log, FileAccess.READ_WRITE if FileAccess.file_exists(csv_log) else FileAccess.WRITE)
\t\tif cf != null:
\t\t\tcf.seek_end()
\t\t\tcf.store_line(JSON.stringify({"identity": info["identity"], "script": get_script().resource_path, "test": tag, "table": "data/numbers.csv", "line": 2, "row_key": "a"}))
\t\t\tcf.close()
'''


def _csv_script_body(body_test_name: str, with_before: bool) -> str:
    s = "extends GutTest\n" + CSV_HELPER_GD.strip() + "\n"
    if with_before:
        s += '\nfunc before_each() -> void:\n\t_emit_obs("before_each")\n'
    s += f'\nfunc {body_test_name}() -> void:\n\t_emit_obs("{body_test_name}")\n\tassert_true(true)\n'
    return s


def build_gut_fixture_files(proj: Path) -> dict[str, str]:
    proj.mkdir(parents=True, exist_ok=True)
    shutil.copytree(require_gut_addon_src(), proj / "addons" / "gut")
    (proj / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="see1807_u1_gut_fixture"\n'
        'config/features=PackedStringArray("4.6")\n', encoding="utf-8")
    (proj / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/unit/", "res://tests/sub/"],
        "include_subdirs": True, "prefix": "test_", "should_exit": True}), encoding="utf-8")
    (proj / "data").mkdir()
    (proj / "data" / "numbers.csv").write_text("k,v\na,10\nb,20\n", encoding="utf-8")
    (proj / "data" / "numbers.csv.import").write_text(
        '[remap]\n\nimporter="keep"\n', encoding="utf-8")
    scripts = {
        "res://tests/unit/test_alpha.gd": _simple_green(2),
        "res://tests/unit/test_alpha_extra.gd": _simple_green(2),
        "res://tests/unit/test_beta.gd": (
            "extends GutTest\nfunc test_deliberate_red() -> void:\n"
            "\tassert_eq(1, 2, \"fixture intentional red\")\n"
            "func test_green_sibling() -> void:\n\tassert_true(true)\n"),
        "res://tests/unit/test_gamma.gd": _simple_green(2),
        "res://tests/unit/test_delta.gd": _simple_green(2),
        "res://tests/unit/test_epsilon.gd": _simple_green(1),
        "res://tests/unit/test_csv_body.gd": _csv_script_body("test_body_read", False),
        "res://tests/unit/test_csv_before.gd": _csv_script_body("test_after_before", True),
        "res://tests/sub/test_deep_neighbor.gd": _simple_green(1),
        "res://tests/unit/deep/test_deep_omega.gd": _simple_green(1),
        "res://tests/sub/special_case_probe.gd": "extends GutTest\nfunc test_custom_named() -> void:\n\tassert_eq(4, 4)\n",
        "res://tests/sub/test_slow_hang.gd": (
            "extends GutTest\nfunc test_hang_twenty_s() -> void:\n"
            "\tawait get_tree().create_timer(20.0).timeout\n\tassert_true(true)\n"),
    }
    for rel, content in scripts.items():
        p = proj / rel[len("res://"):]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return scripts


def _release_template(tpl) -> None:
    tpl.release()
    shutil.rmtree(tpl.root.parent, ignore_errors=True)


@lru_cache(maxsize=1)
def _cached_gut_template(godot_bin: str):
    base = Path(tempfile.mkdtemp(prefix="gqt-u1-gut-tpl-", dir="/tmp"))
    root = base / "proj"
    build_gut_fixture_files(root)
    tpl = build_real_project_template(
        root, godot_bin=godot_bin, timeout=600,
        env=engine_subprocess_env(extra={"GQT_GODOT_BIN": godot_bin},
                                  home_root=base / "home"))
    atexit.register(_release_template, tpl)
    return tpl


@pytest.fixture
def gut_proj(tmp_path):
    # function scope 用例夹具 + lru_cache 只读模板（一次 --import 冻结、逐用例真拷贝克隆），符合 S3 规则。
    tpl = _cached_gut_template(require_real_godot())
    return tpl.clone(tmp_path / "proj"), tpl.godot_bin


def _obs_dict(obs) -> dict:
    return {"executed_scripts": obs.executed_scripts, "failed_pairs": obs.failed_pairs,
            "verdict_summary": obs.verdict_summary}


def _serial_ref(spec: RunSpec, root: Path, godot: str, timeout_s: int = 90) -> dict:
    opts = RunOptions(channel="cold", parallelism=1)
    return _obs_dict(execute_run(spec, opts, timeout_s=timeout_s, project_root=str(root),
                                 godot_bin=godot, machine_snapshot=cap_snapshot(6)))


def test_gut_cold_1_auto_small_batch_and_mark_none(gut_proj, tmp_path):
    """GUT-COLD-1 + GUT-MARK-NONE：自动小批 1 冷进程跑多脚本精确批、无 -gpre_run_script，与参考一致。"""
    root, godot = gut_proj
    units = ("res://tests/unit/test_alpha.gd", "res://tests/unit/test_gamma.gd",
             "res://tests/unit/test_delta.gd", "res://tests/unit/test_epsilon.gd")
    decoys = {"res://tests/unit/test_alpha_extra.gd", "res://tests/unit/deep/test_deep_omega.gd"}
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref = _serial_ref(spec, root, godot)
    tracker = SpawnTracker()
    with G6LedgerSession(tmp_path, "cold1") as ledger:
        plan = plan_run(spec, None, machine_snapshot=cap_snapshot(6))
        assert "GUT-COLD-1" in COVERED_ROUTES and "GUT-MARK-NONE" in COVERED_ROUTES
        verify_oracle_entry(plan.effective, {"channel": "cold", "num_batches": 1,
                                             "parallelism": 1, "batch_size": 4,
                                             "hooks": "none", "bail": False})
        obs = execute_run(spec, None, timeout_s=90, project_root=str(root), godot_bin=godot,
                          machine_snapshot=cap_snapshot(6), adapters=RunAdapters(spawn=tracker))
        verify_process_count(len(g6_business_gut_argvs(ledger)), plan.effective["num_batches"])
        verify_process_count(len(tracker.argvs), plan.effective["num_batches"])
    verify_concurrency_cap(tracker.peak, 1, plan.effective["parallelism"])
    verify_result_equivalence(_obs_dict(obs), ref)
    assert set(obs.executed_scripts) == set(units) and not (set(obs.executed_scripts) & decoys)
    argvs = [a for a in tracker.argvs if BUSINESS_GUT_SCRIPT in a]
    assert len(argvs) == 1
    assert "-gdir=" in argvs[0] and ("-gtest=" + ",".join(units)) in argvs[0]
    assert not any(a.startswith("-gpre_run_script") for a in argvs[0]), "GUT-MARK-NONE 不得挂 pre-hook"
    assert argvs[0].count("-gexit") == 1
    _mark_route("GUT-COLD-1", "GUT-MARK-NONE")


def test_gut_cold_p_multi_batches_under_perf_cap(gut_proj, tmp_path):
    """GUT-COLD-P：9 个非红非挂脚本在 cap=2/3 下切成 min(N, cap) 多脚本批并行，进程数==批数、峰值<=cap。"""
    root, godot = gut_proj
    units = (
        "res://tests/unit/test_alpha.gd", "res://tests/unit/test_alpha_extra.gd",
        "res://tests/unit/test_gamma.gd", "res://tests/unit/test_delta.gd",
        "res://tests/unit/test_epsilon.gd", "res://tests/sub/test_deep_neighbor.gd",
        "res://tests/unit/deep/test_deep_omega.gd", "res://tests/unit/test_csv_body.gd",
        "res://tests/unit/test_csv_before.gd",
    )
    assert "GUT-COLD-P" in COVERED_ROUTES
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref = _serial_ref(spec, root, godot)
    for cap in (2, 3):
        snap = cap_snapshot(cap)
        plan = plan_run(spec, RunOptions(parallelism=99), machine_snapshot=snap)
        eff_b = min(len(units), cap)
        verify_oracle_entry(plan.effective, {"channel": "cold", "num_batches": eff_b,
                                             "parallelism": eff_b})
        assert plan.effective["batch_size"] >= 2, "多脚本合批不得退化成一进程一脚本"
        assert plan.budget["perf_cap"] == cap
        tracker = SpawnTracker()
        with G6LedgerSession(tmp_path, f"coldp_{cap}") as ledger:
            obs = execute_run(spec, RunOptions(parallelism=99), timeout_s=90,
                              project_root=str(root), godot_bin=godot, machine_snapshot=snap,
                              adapters=RunAdapters(spawn=tracker))
            verify_process_count(len(g6_business_gut_argvs(ledger)), plan.effective["num_batches"])
            verify_process_count(len(tracker.argvs), plan.effective["num_batches"])
        verify_concurrency_cap(tracker.peak, cap, plan.effective["parallelism"], min_peak=2)
        verify_result_equivalence(_obs_dict(obs), ref)
        assert set(obs.executed_scripts) == set(units)
        # T1 同款判据：真实每进程 -gtest 列表与 plan.legs 两源互查（不重叠、并集精确）。
        gtest_lists = [[x[len("-gtest="):] for x in a if x.startswith("-gtest=")] for a in tracker.argvs]
        from tests.support.runplan_e2e_verify import verify_disjoint_batch_coverage
        verify_disjoint_batch_coverage([l[0].split(",") for l in gtest_lists], list(units))
        plan_leg_lists = [lg.units for lg in plan.legs]
        assert sorted(map(tuple, plan_leg_lists)) == sorted(map(tuple, [l[0].split(",") for l in gtest_lists]))
    _mark_route("GUT-COLD-P")


def test_gut_serial_j1_single_and_multi_batch_serial(gut_proj, tmp_path):
    """GUT-SERIAL-J1：parallelism=1 恒串行（1 大批或多显式批依次串行），并发峰值==1，进程数==计划批数。"""
    root, godot = gut_proj
    units = ("res://tests/unit/test_beta.gd", "res://tests/unit/test_alpha.gd",
             "res://tests/unit/test_gamma.gd", "res://tests/unit/test_delta.gd")
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref = _serial_ref(spec, root, godot)
    assert "GUT-SERIAL-J1" in COVERED_ROUTES
    for opts, exp_batches in ((RunOptions(parallelism=1), 1),
                              (RunOptions(parallelism=1, num_batches=3), 3)):
        plan = plan_run(spec, opts, machine_snapshot=cap_snapshot(6))
        assert plan.effective["parallelism"] == 1 and plan.effective["num_batches"] == exp_batches
        assert plan.effective["bail"] is False
        tracker = SpawnTracker()
        with G6LedgerSession(tmp_path, f"j1_{exp_batches}") as ledger:
            obs = execute_run(spec, opts, timeout_s=90, project_root=str(root), godot_bin=godot,
                              machine_snapshot=cap_snapshot(6), adapters=RunAdapters(spawn=tracker))
            verify_process_count(len(g6_business_gut_argvs(ledger)), plan.effective["num_batches"])
            verify_process_count(len(tracker.argvs), exp_batches)
        assert tracker.peak == 1, f"串行并发峰值必须恒 1，实测 {tracker.peak}"
        verify_concurrency_cap(tracker.peak, 1, plan.effective["parallelism"])
        verify_result_equivalence(_obs_dict(obs), ref)
        assert obs.failed_pairs == [( "res://tests/unit/test_beta.gd", "test_deliberate_red")]
    _mark_route("GUT-SERIAL-J1")


def test_gut_resident_opt_no_bail_real_engine(gut_proj, tmp_path):
    """GUT-RESIDENT-OPT：常驻 add_script 多脚本 + allow_bail=False，红脚本之后的脚本全部真实执行。

    负对照：同环境用旧默认 ``allow_bail=True`` 会话跑同批脚本，宿主 chunk=1 时首红 chunk 后早停。
    """
    root, godot = gut_proj
    units = ("res://tests/unit/test_beta.gd", "res://tests/unit/test_alpha.gd",
             "res://tests/unit/test_gamma.gd", "res://tests/unit/test_delta.gd",
             "res://tests/unit/test_epsilon.gd")
    assert "GUT-RESIDENT-OPT" in COVERED_ROUTES
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    snap = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_MUTATION_BAIL_CHUNK": "1"})
        # 负对照：旧默认会话（allow_bail=True）确实在首红 chunk 后 bail 截断
        legacy = gutexec.open_session(gutexec.Workspace.slot(str(root), str(root)),
                                      leg_timeout_s=90, godot_bin=godot, allow_bail=True)
        try:
            legacy_res = legacy.run(RunRequest(
                project_root=str(root), timeout_s=90, selection=Selection(scripts=units)))
            legacy_executed = set(legacy_res.executed_scripts)
        finally:
            legacy.close()
            # 旧 API 自身会把宿主/会合文件写进 root（这就是 N2 要修的行为）；
            # 负对照结束后清掉，恢复 root 干净以供 runplan 内建路径的 N2 断言。
            (root / ".gqt_worker_host.gd").unlink(missing_ok=True)
            shutil.rmtree(root / ".gqt-worker", ignore_errors=True)

        ref = _serial_ref(spec, root, godot)
        opts = RunOptions(channel="resident", num_batches=1, parallelism=1)
        plan = plan_run(spec, opts, machine_snapshot=cap_snapshot(6))
        assert plan.effective["channel"] == "resident" and plan.effective["bail"] is False
        with G6LedgerSession(tmp_path, "resident_opt") as ledger:
            obs = execute_run(spec, opts, timeout_s=90, project_root=str(root), godot_bin=godot,
                              machine_snapshot=cap_snapshot(6))
            # 1 个常驻会话腿 = 1 个常驻 worker 引擎拉起（非 gut_cmdln 宿主，分开计数）
            launches = read_g6_launches(ledger)
            assert len(launches) >= 1 and len(g6_business_gut_argvs(ledger)) == 0
    finally:
        restore_gqt_env(snap)
    assert len(legacy_executed) < len(units), f"负对照未复现 bail 截断：legacy_executed={legacy_executed}"
    assert set(obs.executed_scripts) == set(units), "allow_bail=False 常驻会话必须跑完红脚本之后的全部脚本"
    verify_result_equivalence(_obs_dict(obs), ref)
    # N2：runplan 内建常驻走真实槽工作区——真实 project_root 不留宿主/会合文件。
    assert not (root / ".gqt_worker_host.gd").exists(), "宿主脚本不得落进真实项目根"
    assert not (root / ".gqt-worker").exists(), "会合目录不得落进真实项目根"
    _mark_route("GUT-RESIDENT-OPT")


def test_gut_resident_multi_leg_single_host_zero_reopens(gut_proj, tmp_path):
    """GUT-RESIDENT-OPT 多腿场景（M1）：≥2 条常驻腿共享同一常驻宿主——宿主只启动 1 次、
    ``resident_session_reopens == 0``、结果与串行参考一致。

    内建常驻此前没有任何真机调用方跑过多腿复用（单测假会话曾掩盖每腿重开缺陷），
    故用真引擎钉死：G6 拉起账恰 1 条 worker host、无业务 gut_cmdln 冷宿主。
    """
    root, godot = gut_proj
    units = ("res://tests/unit/test_alpha.gd", "res://tests/unit/test_gamma.gd",
             "res://tests/unit/test_delta.gd", "res://tests/unit/test_epsilon.gd")
    assert "GUT-RESIDENT-OPT" in COVERED_ROUTES
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref = _serial_ref(spec, root, godot)
    opts = RunOptions(channel="resident", num_batches=2, parallelism=1)
    plan = plan_run(spec, opts, machine_snapshot=cap_snapshot(6))
    assert plan.effective["channel"] == "resident" and plan.effective["bail"] is False
    assert plan.effective["num_batches"] == 2 and len(plan.legs) == 2, "场景前提：恰 2 条常驻腿"
    with G6LedgerSession(tmp_path, "resident_multi") as ledger:
        obs = execute_run(spec, opts, timeout_s=90, project_root=str(root), godot_bin=godot,
                          machine_snapshot=cap_snapshot(6))
        launches = read_g6_launches(ledger)
        # 常驻宿主只启动 1 次：全部引擎拉起恰 1 条（worker host），且无业务 gut_cmdln 冷宿主
        assert len(launches) == 1, f"2 条常驻腿必须共享 1 个宿主，实测拉起 {len(launches)} 次"
        assert len(g6_business_gut_argvs(ledger)) == 0, "常驻多腿场景不得出现任何冷 gut_cmdln 拉起"
    assert obs.resident_session_reopens == 0, f"跨腿复用下重开计数必须为 0，实测 {obs.resident_session_reopens}"
    assert obs.execution_state == "completed" and set(obs.executed_scripts) == set(units)
    verify_result_equivalence(_obs_dict(obs), ref)
    # N2 同款：内建常驻走真实槽工作区——真实 project_root 不留宿主/会合文件。
    assert not (root / ".gqt_worker_host.gd").exists(), "宿主脚本不得落进真实项目根"
    assert not (root / ".gqt-worker").exists(), "会合目录不得落进真实项目根"
    _mark_route("GUT-RESIDENT-OPT")


def test_gut_mark_tm_hook_mount_and_identity(gut_proj, tmp_path):
    """GUT-MARK-TM：need_csv_reads=True 挂 test_mark 钩子（每腿至多一个），测试体内身份准确、CSV 收割防洗白。"""
    root, godot = gut_proj
    units = ("res://tests/unit/test_csv_body.gd", "res://tests/unit/test_csv_before.gd")
    assert "GUT-MARK-TM" in COVERED_ROUTES
    out_base = str(tmp_path / "mark_obs")
    snap = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_MARK_PROBE_OUT": out_base})
        spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root),
                       data_needs=DataNeeds(need_csv_reads=True))
        plan = plan_run(spec, RunOptions(parallelism=1, batch_size=2), machine_snapshot=cap_snapshot(6))
        assert plan.effective["hooks"] == "test_mark"
        with G6LedgerSession(tmp_path, "mark_tm") as ledger:
            obs = execute_run(spec, RunOptions(parallelism=1, batch_size=2), timeout_s=90,
                              project_root=str(root), godot_bin=godot, machine_snapshot=cap_snapshot(6))
            gut_argv = g6_business_gut_argvs(ledger)
            assert len(gut_argv) == 1
            hooks = [a for a in gut_argv[0] if a.startswith("-gpre_run_script")]
            assert len(hooks) == 1 and gut_argv[0].count("-gexit") == 1
    finally:
        restore_gqt_env(snap)
    assert obs.execution_state == "completed" and not obs.failed_pairs
    # T2/N1：结果集锚点、串行参考对拍与 csv_log_paths 磁盘存在性。
    assert set(obs.executed_scripts) == set(units)
    ref_mark = _serial_ref(spec, root, godot)
    verify_result_equivalence(_obs_dict(obs), ref_mark)
    assert len(obs.csv_log_paths) == plan.effective["num_batches"] == 1
    assert all(Path(p).is_file() for p in obs.csv_log_paths), "返回后 CSV 日志必须仍在磁盘上"
    assert obs.harvest_dir and obs.domain_evidence.get("csv_paths_by_leg")
    assert not obs.domain_evidence.get("csv_missing_paths"), "本场景日志必须全部生成"
    csv_rows_by_leg = obs.domain_evidence.get("csv_rows_by_leg") or {}
    rows = [r for rs in csv_rows_by_leg.values() for r in rs]
    body_rows = [r for r in rows if r.get("test") == "test_body_read"]
    assert body_rows and all(str(r.get("identity", "")).startswith("res://tests/unit/test_csv_body.gd::test_body_read")
                             for r in body_rows), f"测试体内 CSV identity 未正确归属当前测试: {body_rows}"
    assert set(obs.csv_completed_scripts) == set(units)
    assert not list((root / "addons").glob("gqt_test_mark_*.gd")), "stage 临时钩子运行后必须清理"
    obs_lines = []
    for p in Path(tmp_path).glob("mark_obs.*.jsonl"):
        obs_lines.extend(json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip())
    assert obs_lines and all(r["has_meta"] is True for r in obs_lines)
    in_body = [r for r in obs_lines if r["tag"] != "before_each"]
    assert in_body and all(r["slot"] > 0 and r["identity"].endswith("::" + r["tag"]) for r in in_body)
    _mark_route("GUT-MARK-TM")


def test_gut_recurse_exact_and_nonrecursive_cold_guard(gut_proj, tmp_path):
    """GUT-RECURSE-EXACT：include_subdirs=true 下精确清单批不吸子目录与同前缀；I-11 非递归冷拒绝 0 拉起。"""
    root, godot = gut_proj
    units = ("res://tests/unit/test_alpha.gd", "res://tests/unit/test_gamma.gd")
    forbidden = {"res://tests/unit/test_alpha_extra.gd", "res://tests/unit/deep/test_deep_omega.gd"}
    assert "GUT-RECURSE-EXACT" in COVERED_ROUTES
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref = _serial_ref(spec, root, godot)
    tracker = SpawnTracker()
    # T2：独立锚点——计划来自独立 plan_run 调用（非被测执行器自报），并核对 oracle。
    plan_exact = plan_run(spec, RunOptions(channel="cold", batch_size=5, parallelism=1),
                          machine_snapshot=cap_snapshot(4))
    verify_oracle_entry(plan_exact.effective, {"channel": "cold", "num_batches": 1,
                                               "parallelism": 1, "bail": False})
    with G6LedgerSession(tmp_path, "exact") as ledger:
        obs = execute_run(spec, RunOptions(channel="cold", batch_size=5, parallelism=1),
                          timeout_s=90, project_root=str(root), godot_bin=godot,
                          machine_snapshot=cap_snapshot(4), adapters=RunAdapters(spawn=tracker))
        verify_process_count(len(g6_business_gut_argvs(ledger)), plan_exact.effective["num_batches"])
    assert set(obs.executed_scripts) == set(units) and not (set(obs.executed_scripts) & forbidden)
    verify_process_count(len(tracker.argvs), plan_exact.effective["num_batches"])
    verify_result_equivalence(_obs_dict(obs), ref)

    # I-11：recurse=False 显式目录语义在冷通道拒绝且 0 进程拉起
    rec_spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, gut_dirs=("res://tests/unit",),
                       recurse=False, project_root=str(root))
    with G6LedgerSession(tmp_path, "recurse_guard") as ledger2:
        with pytest.raises(RunPlanError) as ei:
            execute_run(rec_spec, RunOptions(channel="cold"), project_root=str(root),
                        godot_bin=godot, machine_snapshot=cap_snapshot(4))
        assert ei.value.reason_code == "I-11"
        assert read_g6_launches(ledger2) == []
    _mark_route("GUT-RECURSE-EXACT")


def test_gut_timeout_repair_rerun_unconfirmed_only(gut_proj, tmp_path):
    """GUT-PROBE-REPAIR：首轮超时后只对未确认子集补跑（已完成脚本不重跑），卡死单脚本进 not_run。

    非超时兄弟脚本结果保留，并与非卡死参考集逐项对拍一致。
    """
    root, godot = gut_proj
    a = "res://tests/unit/test_alpha.gd"
    hang = "res://tests/sub/test_slow_hang.gd"
    b = "res://tests/unit/test_gamma.gd"
    c = "res://tests/unit/test_delta.gd"
    units = (a, hang, b, c)
    assert "GUT-PROBE-REPAIR" in COVERED_ROUTES
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    # 非卡死 3 脚本的串行参考（1 进程跑完 3 脚本，超时给足）
    ref_spec = RunSpec(kind=RunKind.GUT_ASSERT, units=(a, b, c), project_root=str(root))
    ref = _serial_ref(ref_spec, root, godot, timeout_s=90)

    plan = plan_run(spec, None, timeout_s=6, machine_snapshot=cap_snapshot(4))
    assert plan.effective["num_batches"] == 1, "4 脚本小批首轮应 1 批冷进程"
    tracker = SpawnTracker()
    with G6LedgerSession(tmp_path, "repair") as ledger:
        obs = execute_run(spec, None, timeout_s=6, project_root=str(root), godot_bin=godot,
                          machine_snapshot=cap_snapshot(4), adapters=RunAdapters(spawn=tracker))
        gut_argv = g6_business_gut_argvs(ledger)

    # 首轮整批 1 进程 + 补跑对未确认子集细分补跑（已完成脚本 a 绝不在后续补跑 argv 的 -gtest 中）
    assert len(gut_argv) == len(tracker.argvs) >= 2
    assert set(tracker.argvs[0]) >= {"-gdir=", "-gexit"}
    first_gtest = [x for x in tracker.argvs[0] if x.startswith("-gtest=")][0]
    assert first_gtest == "-gtest=" + ",".join(units)
    for later in tracker.argvs[1:]:
        gt = [x for x in later if x.startswith("-gtest=")]
        assert len(gt) == 1 and a not in gt[0], f"已完成脚本 {a} 被重复补跑: {gt}"

    assert [n["unit"] for n in obs.not_run] == [hang] and obs.not_run[0]["reason"] == "timeout"
    assert set(obs.executed_scripts) == {a, b, c}
    assert obs.execution_state == "timeout"
    verify_result_equivalence(_obs_dict(obs), ref, check_counts=False)
    _mark_route("GUT-PROBE-REPAIR")


def test_gut_run_u3_public_entry_real(gut_proj, tmp_path, monkeypatch, capsys):
    """U3 路线甲：`gqt gut run` 公开入口在真机下仍投影完整 summary 契约。"""
    import json

    from godot_qa_toolkit import gutrun
    from godot_qa_toolkit.cli import build_parser

    root, _bin = gut_proj
    monkeypatch.setenv("GQT_GODOT_BIN", _bin)
    args = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "1",
        "--tests", "res://tests/unit/test_alpha.gd"])
    rc = gutrun.cmd_gut_run(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, out
    summary = out["summary"]
    assert len(summary["shards"]) == 1
    assert len(summary["spawns"]) == 1
    assert summary["shards"][0]["status"] == "passed"
    assert "totals" in summary and "plan" in summary
    assert not (root / "addons" / "gut" / "gqt_cov_flusher.gd").exists()
    green = root / "tests" / "green2"
    green.mkdir(parents=True, exist_ok=True)
    for name in ("test_alpha", "test_gamma"):
        (green / f"{name}.gd").write_text(
            (root / "tests/unit" / f"{name}.gd").read_text(encoding="utf-8"),
            encoding="utf-8")
    from godot_qa_toolkit.gutexec import perf

    real_plan = perf.resolve_entry_plan

    def _two_shard_floor(entry, request):
        plan = real_plan(entry, request)
        if entry == "gut_run" and int(request.get("requested_jobs") or 0) >= 2:
            plan = dict(plan)
            run = dict(plan.get("run") or {})
            run["shards"] = dict(run.get("shards") or {}, shard=2)
            run["engine_slots"] = max(2, int(run.get("engine_slots") or 2))
            plan["run"] = run
            eff = dict(plan.get("effective") or {})
            eff["granted"] = max(2, int(eff.get("granted") or 2))
            plan["effective"] = eff
        return plan

    monkeypatch.setattr(perf, "resolve_entry_plan", _two_shard_floor)
    args2 = build_parser().parse_args([
        "gut", "run", "--project-root", str(root), "--jobs", "2",
        "--tests", "res://tests/green2/"])
    rc2 = gutrun.cmd_gut_run(args2)
    out2 = json.loads(capsys.readouterr().out)
    assert rc2 == 0, out2
    summary2 = out2["summary"]
    assert len(summary2["shards"]) >= 2
    assert all(s["status"] == "passed" for s in summary2["shards"])
    assert "totals" in summary2 and "plan" in summary2


def test_routes_self_certified():
    """T3：路由完备自证——本文件实际验证通过的 route 集合必须覆盖 COVERED_ROUTES。"""
    verify_routes_covered(_OBSERVED_ROUTES, COVERED_ROUTES)
