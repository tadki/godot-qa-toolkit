"""B06c U1 小夹具真机 E2E：性能 cap、显式串行、env 收紧 cap、互斥零拉起与适配器 fail-closed 矩阵。

本批覆盖 U1 已实现的 ``CAP-*`` 类别子集并导出 ``COVERED_ROUTES``；B10c 负责全集与
``CAP-CONVERGENCE-ALL`` 总闸核对。每文件收集 ≤18 条、全部 ``real_godot``。
"""

from __future__ import annotations

import atexit
from functools import lru_cache
import shutil
import tempfile
import threading
from pathlib import Path

import pytest

from godot_qa_toolkit import runplan
from godot_qa_toolkit.gutexec import engine, perf
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunPlanError, RunSpec,
    execute_run, plan_run,
)
from tests.support.real_godot import (
    build_real_project_template, engine_subprocess_env, require_gut_addon_src,
    require_real_godot, restore_gqt_env, set_gqt_env, snapshot_gqt_env,
)
from tests.support.runplan_e2e_verify import (
    g6_business_gut_argvs, read_g6_launches, verify_concurrency_cap,
    verify_disjoint_batch_coverage, verify_oracle_entry, verify_process_count,
    verify_result_equivalence, verify_routes_covered,
)

# T3：真机自证收集器——每个测试仅在自己全部断言通过后登记负责的 route。
_OBSERVED_ROUTES: set = set()


def _mark_route(*ids: str) -> None:
    _OBSERVED_ROUTES.update(ids)

pytestmark = pytest.mark.real_godot

# U1 本批先实现的 CAP 路由类别子集（裁定附件 §7.3 全集与 CAP-CONVERGENCE-ALL 在 B10c 核对）。
COVERED_ROUTES = frozenset({
    "CAP-BUDGET-CLAMP-P2", "CAP-EXPLICIT-J1", "CAP-ENV-CAP-LOWER",
    "CAP-MUTEX-AUTOGEN", "CAP-MISSING-ADAPTER",
})

CAP_SNAPSHOTS = {
    2: {"mem_total_mib": 11400, "mem_available_mib": 9352, "cores": 6},  # pin: implementation-behavior: cap matrix 最低档位快照总内存 11400 可用内存 9352
    4: {"mem_total_mib": 16776, "mem_available_mib": 14728, "cores": 12},  # pin: implementation-behavior: cap matrix 四核档对应的内存与可用量夹具值 16776
    6: {"mem_total_mib": 22856, "mem_available_mib": 20808, "cores": 16},  # pin: implementation-behavior: cap matrix 六核档高位内存样本可用余量快照 20808
}
_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def cap_snapshot(cap: int) -> dict:
    snap = {"sampled_at": 0.0, "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
            "load1": 0.0, "load5": 0.0, **CAP_SNAPSHOTS[cap]}
    assert perf.entry_dynamic_cap(snap, "gut_run") == cap
    return snap


class PeakSpawn:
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


def _simple_green() -> str:
    return "extends GutTest\nfunc test_ok_a() -> void:\n\tassert_eq(2 + 2, 4)\nfunc test_ok_b() -> void:\n\tassert_true(true)\n"


def _build_files(proj: Path) -> None:
    proj.mkdir(parents=True, exist_ok=True)
    shutil.copytree(require_gut_addon_src(), proj / "addons" / "gut")
    (proj / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="see1807_u1_cap_fixture"\n'
        'config/features=PackedStringArray("4.6")\n', encoding="utf-8")
    (proj / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/unit/"], "include_subdirs": true, "prefix": "test_"}', encoding="utf-8")
    for i in range(10):
        (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
        (proj / f"tests/unit/test_cap_{i:02d}.gd").write_text(_simple_green(), encoding="utf-8")
    # 同前缀干扰面与红脚本（供互斥对拍时如果误吸或误跑可被观测发现）
    (proj / "tests/unit/test_cap_01_extra.gd").write_text(_simple_green(), encoding="utf-8")


def _release_template(tpl) -> None:
    tpl.release()
    shutil.rmtree(tpl.root.parent, ignore_errors=True)


@lru_cache(maxsize=1)
def _cached_cap_template(godot_bin: str):
    base = Path(tempfile.mkdtemp(prefix="gqt-u1-cap-tpl-", dir="/tmp"))
    root = base / "proj"
    _build_files(root)
    tpl = build_real_project_template(
        root, godot_bin=godot_bin, timeout=600,
        env=engine_subprocess_env(extra={"GQT_GODOT_BIN": godot_bin},
                                  home_root=base / "home"))
    atexit.register(_release_template, tpl)
    return tpl


@pytest.fixture
def cap_proj(tmp_path):
    # function scope 夹具消费 lru_cache 只读模板（符合 S3，不改任何 lint 白名单）。
    tpl = _cached_cap_template(require_real_godot())
    return tpl.clone(tmp_path / "proj"), tpl.godot_bin


def _units(root: Path, n: int = 10) -> tuple[str, ...]:
    return tuple(f"res://tests/unit/test_cap_{i:02d}.gd" for i in range(n))


def _gut_test_lists(argvs: list[list[str]]) -> list[list[str]]:
    out = []
    for a in argvs:
        g = [x[len("-gtest="):] for x in a if x.startswith("-gtest=")]
        if g:
            out.append(g[0].split(","))
    return out


def _obs_dict(obs) -> dict:
    return {"executed_scripts": obs.executed_scripts, "failed_pairs": obs.failed_pairs,
            "verdict_summary": obs.verdict_summary}


def test_cap_budget_clamp_p2_and_explicit_j1(cap_proj, tmp_path):
    """CAP-BUDGET-CLAMP-P2 + CAP-EXPLICIT-J1：预算 cap=2 封顶并发 6→2，显式 parallelism=1 恒为 1。"""
    root, godot = cap_proj
    units = _units(root, 10)
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    ref_opts = RunOptions(channel="cold", parallelism=1)
    ref = _obs_dict(execute_run(spec, ref_opts, project_root=str(root), godot_bin=godot,
                                machine_snapshot=cap_snapshot(6)))
    # T2：参考锚点自证——串行参考必须真的跑完全部 units。
    assert set(ref["executed_scripts"]) == set(units)

    # CAP-BUDGET-CLAMP-P2：cap=2、请求 parallelism=6
    snap2 = cap_snapshot(2)
    plan2 = plan_run(spec, RunOptions(parallelism=6), machine_snapshot=snap2)
    verify_oracle_entry(plan2.effective, {"channel": "cold", "num_batches": 2, "parallelism": 2})
    assert plan2.budget["perf_cap"] == 2 and any(r.get("code") == "budget_clamped" for r in plan2.reasons)
    assert any(r.get("jobs_limit_reason") in ("memory_budget", "load_budget") for r in plan2.reasons if r.get("code") == "budget_clamped")
    tracker = PeakSpawn()
    ledger = tmp_path / "g6_cap2.jsonl"
    snap_env = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_G6_LEDGER": str(ledger)})
        obs2 = execute_run(spec, RunOptions(parallelism=6), project_root=str(root), godot_bin=godot,
                           machine_snapshot=snap2, adapters=RunAdapters(spawn=tracker))
    finally:
        restore_gqt_env(snap_env)
    assert "CAP-BUDGET-CLAMP-P2" in COVERED_ROUTES and "CAP-EXPLICIT-J1" in COVERED_ROUTES
    verify_process_count(len(g6_business_gut_argvs(ledger)), plan2.effective["num_batches"])
    verify_process_count(len(tracker.argvs), plan2.effective["num_batches"])
    verify_concurrency_cap(tracker.peak, 2, plan2.effective["parallelism"], min_peak=2)
    verify_result_equivalence(_obs_dict(obs2), ref)
    # T2：结果集独立锚点——自动模式必须真的跑完全部 units。
    assert set(obs2.executed_scripts) == set(units)
    # T1 同款两源互查：真实每进程 -gtest 列表与 plan2.legs 不重叠、并集精确。
    verify_disjoint_batch_coverage(_gut_test_lists(tracker.argvs), list(units))
    assert sorted(map(tuple, (lg.units for lg in plan2.legs))) == \
        sorted(map(tuple, _gut_test_lists(tracker.argvs)))

    # CAP-EXPLICIT-J1：cap=4 机器预算下显式 parallelism=1（多批串行或单大批串行均并发 1）
    snap4 = cap_snapshot(4)
    for opts, exp_b in ((RunOptions(parallelism=1), 1), (RunOptions(parallelism=1, num_batches=3), 3)):
        pj = plan_run(spec, opts, machine_snapshot=snap4)
        assert pj.effective["parallelism"] == 1 and pj.effective["num_batches"] == exp_b
        tj = PeakSpawn()
        ledger_j = tmp_path / f"g6_j1_{exp_b}.jsonl"
        se = snapshot_gqt_env()
        try:
            set_gqt_env({"GQT_G6_LEDGER": str(ledger_j)})
            obj = execute_run(spec, opts, project_root=str(root), godot_bin=godot,
                              machine_snapshot=snap4, adapters=RunAdapters(spawn=tj))
        finally:
            restore_gqt_env(se)
        assert len(read_g6_launches(ledger_j)) == len(gut_argvs(tj.argvs)) == exp_b
        verify_process_count(len(gut_argvs(tj.argvs)), exp_b)
        assert tj.peak == 1
        verify_concurrency_cap(tj.peak, 1, pj.effective["parallelism"])
        verify_result_equivalence(_obs_dict(obj), ref)
        # T2：J1 结果集独立锚点。
        assert set(obj.executed_scripts) == set(units)
    _mark_route("CAP-BUDGET-CLAMP-P2", "CAP-EXPLICIT-J1")


def gut_argvs(argvs: list[list[str]]) -> list[list[str]]:
    return [a for a in argvs if "-s" in a and a[a.index("-s") + 1] == "res://addons/gut/gut_cmdln.gd"]


def test_cap_env_cap_lower_only_tightens(cap_proj, tmp_path):
    """CAP-ENV-CAP-LOWER：GQT_MUTATION_JOBS_CAP=2 把请求 8 压到 2；env 给 16 不放大显式 2。"""
    root, godot = cap_proj
    units = _units(root, 8)
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(root))
    assert "CAP-ENV-CAP-LOWER" in COVERED_ROUTES
    se = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_MUTATION_JOBS_CAP": "2"})
        p1 = plan_run(spec, RunOptions(parallelism=8), machine_snapshot=_ROOMY)
        assert p1.effective["parallelism"] == 2 and p1.budget["jobs_limit_reason"] == "jobs_cap"
        assert any(r.get("code") == "env_cap_clamped" for r in p1.reasons)
        t1 = PeakSpawn()
        ledger = tmp_path / "g6_envcap.jsonl"
        set_gqt_env({"GQT_G6_LEDGER": str(ledger)})
        o1 = execute_run(spec, RunOptions(parallelism=8), project_root=str(root), godot_bin=godot,
                         machine_snapshot=_ROOMY, adapters=RunAdapters(spawn=t1))
        # execute_run 缺省 env=None 时直接翻译真实 GQT_MUTATION_JOBS_CAP 环境变量
        assert o1.plan_echo["parallelism"] == 2
    finally:
        restore_gqt_env(se)
    assert len(read_g6_launches(ledger)) == len(gut_argvs(t1.argvs)) == o1.plan_echo["num_batches"] == 2
    assert t1.peak <= 2
    verify_concurrency_cap(t1.peak, 2, o1.plan_echo["parallelism"], min_peak=2)
    verify_process_count(len(gut_argvs(t1.argvs)), o1.plan_echo["num_batches"])
    # T2：o1 结果集独立锚点与参考对拍。
    assert set(o1.executed_scripts) == set(units) and not o1.failed_pairs
    ref_env = _obs_dict(execute_run(spec, RunOptions(parallelism=1), project_root=str(root),
                                    godot_bin=godot, machine_snapshot=_ROOMY))
    assert set(ref_env["executed_scripts"]) == set(units)
    verify_result_equivalence(_obs_dict(o1), ref_env)

    # env 给更大值不能把显式 2 调大
    p2 = plan_run(spec, RunOptions(parallelism=2), machine_snapshot=_ROOMY, env={"GQT_MUTATION_JOBS_CAP": "16"})
    assert p2.effective["parallelism"] == 2
    o2_tracker = PeakSpawn()
    ledger_o2 = tmp_path / "g6_envcap_o2.jsonl"
    snap_o2 = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_G6_LEDGER": str(ledger_o2)})
        o2 = execute_run(spec, RunOptions(parallelism=2), project_root=str(root), godot_bin=godot,
                         machine_snapshot=_ROOMY, env={"GQT_MUTATION_JOBS_CAP": "16"},
                         adapters=RunAdapters(spawn=o2_tracker))
    finally:
        restore_gqt_env(snap_o2)
    assert o2.plan_echo["parallelism"] == 2 and set(o2.executed_scripts) == set(units)
    assert o2.plan_echo == p2.effective, "R3：plan_run 输出必须与 execute_run 的 plan_echo 逐项相等"
    verify_process_count(len(gut_argvs(o2_tracker.argvs)), p2.effective["num_batches"])
    # M7：o2 与 o1 同款双源互查——G6 账本实记拉起数 == 注入计数器 == 计划批数
    assert len(read_g6_launches(ledger_o2)) == len(gut_argvs(o2_tracker.argvs)) == p2.effective["num_batches"]
    verify_result_equivalence(_obs_dict(o2), ref_env)
    _mark_route("CAP-ENV-CAP-LOWER")


def test_cap_mutex_autogen_rejected_before_any_spawn(cap_proj, tmp_path):
    """CAP-MUTEX-AUTOGEN：互斥 RunOptions 在 plan/execute 前置具名拒绝，0 个引擎进程拉起（附正控对账）。"""
    root, godot = cap_proj
    units = _units(root, 4)
    assert "CAP-MUTEX-AUTOGEN" in COVERED_ROUTES
    cases = [
        ("I-01", RunSpec(kind=RunKind.GUT_ASSERT, units=units, data_needs=DataNeeds(probe_mode="attr")), RunOptions(channel="resident")),
        ("I-02", RunSpec(kind=RunKind.GUT_ASSERT, units=units, data_needs=DataNeeds(probe_mode="attr")), RunOptions(isolation="fresh")),
        ("I-03", RunSpec(kind=RunKind.GUT_ASSERT, units=units, hook_intents=("attr", "test_mark")), None),
        ("I-08", RunSpec(kind=RunKind.GUT_ASSERT, units=units), RunOptions(bail=True)),
        ("I-10", RunSpec(kind=RunKind.GUT_ASSERT, units=units), RunOptions(selector="gselect")),
        ("I-11", RunSpec(kind=RunKind.GUT_ASSERT, units=units, gut_dirs=("res://tests/unit",), recurse=False), RunOptions(channel="cold")),
        ("I-15", RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("f1", "f2")), RunOptions(perf_entry="gherkin_run", parallelism=2)),
    ]
    ledger = tmp_path / "g6_mutex.jsonl"
    se = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_G6_LEDGER": str(ledger)})
        for idx, (code, spec, opts) in enumerate(cases):
            before = len(read_g6_launches(ledger))
            with pytest.raises(RunPlanError) as ei_plan:
                plan_run(spec, opts, machine_snapshot=_ROOMY)
            assert ei_plan.value.reason_code == code, f"{code} got {ei_plan.value.reason_code}"
            with pytest.raises(RunPlanError) as ei_exec:
                execute_run(spec, opts, project_root=str(root), godot_bin=godot, machine_snapshot=_ROOMY)
            assert ei_exec.value.reason_code == code
            assert len(read_g6_launches(ledger)) == before, f"{code} 拒绝前拉起了引擎进程！"
        assert read_g6_launches(ledger) == []
        # T3 真引擎正控：同一账本下跑一次真实普通 GUT 腿，G6 拉起记录 0 -> >0
        #（证明 fail-open 真拉起不可能漏过 0 拉起断言）。
        good = RunSpec(kind=RunKind.GUT_ASSERT, units=units[:2])
        go = execute_run(good, RunOptions(parallelism=1), project_root=str(root), godot_bin=godot,
                         machine_snapshot=cap_snapshot(2))
        assert go.execution_state == "completed" and len(read_g6_launches(ledger)) >= 1
        _mark_route("CAP-MUTEX-AUTOGEN")
    finally:
        restore_gqt_env(se)


def test_cap_missing_adapter_fail_closed_zero_spawn(cap_proj, tmp_path):
    """CAP-MISSING-ADAPTER：需要探针/Gherkin/变异域数据未传对应适配器 → 具名 fail-closed、0 进程拉起。"""
    root, godot = cap_proj
    assert "CAP-MISSING-ADAPTER" in COVERED_ROUTES
    cases = [
        (RunSpec(kind=RunKind.GUT_PROBE, units=_units(root, 2), data_needs=DataNeeds(probe_mode="attr")), "missing_probe_adapter"),
        (RunSpec(kind=RunKind.GUT_ASSERT, units=_units(root, 2), data_needs=DataNeeds(probe_mode="flags")), "missing_probe_adapter"),
        (RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("f1", "f2")), "missing_gherkin_adapter"),
        (RunSpec(kind=RunKind.CODE_MUTATION, units=("mut-1",)), "missing_mutation_adapter"),
    ]
    ledger = tmp_path / "g6_missing_adapter.jsonl"
    se = snapshot_gqt_env()
    try:
        set_gqt_env({"GQT_G6_LEDGER": str(ledger)})
        for spec, code in cases:
            with pytest.raises(RunPlanError) as ei:
                execute_run(spec, None, project_root=str(root), godot_bin=godot, machine_snapshot=_ROOMY)
            assert ei.value.reason_code == code
        assert read_g6_launches(ledger) == [], "缺适配器 fail-closed 不得拉起任何 Godot 进程"

        # R4：同一 GQT_G6_LEDGER 文件上真引擎正控（0→≥1），证明 0 拉起不是空账假象
        good = RunSpec(kind=RunKind.GUT_ASSERT, units=_units(root, 2))
        go = execute_run(good, RunOptions(parallelism=1), project_root=str(root), godot_bin=godot,
                         machine_snapshot=cap_snapshot(2))
        assert go.execution_state == "completed"
        assert len(read_g6_launches(ledger)) >= 1, "真引擎正控后 G6 拉起记录必须 > 0"
        positive_launches = len(read_g6_launches(ledger))

        # 注入最小协议适配器后同一请求可进入调度（验证拦截的确只是缺适配器，而非通用拒绝）
        class _StubProbe:
            def run_leg(self, request, leg, wave, timeout_s):
                from godot_qa_toolkit.gutexec.types import RunResult
                return RunResult(status="passed", rc=0, tail="", executed_scripts=list(leg.units), tests_ran=2, pass_count=2, fail_count=0)
        obs = execute_run(cases[0][0], RunOptions(parallelism=1), project_root=str(root), godot_bin=godot,
                          machine_snapshot=_ROOMY, adapters=RunAdapters(probe_sink=_StubProbe()))
        assert set(obs.executed_scripts) == set(cases[0][0].units)
        # 适配器腿不走内建冷路径：以「正控后计数不变」恢复零拉起判据（M4）
        assert len(read_g6_launches(ledger)) == positive_launches, \
            "适配器腿不得经内建冷路径拉起任何引擎进程"
        _mark_route("CAP-MISSING-ADAPTER")
    finally:
        restore_gqt_env(se)


def test_routes_self_certified():
    """T3：路由完备自证——本文件实际验证通过的 route 集合必须覆盖 COVERED_ROUTES。"""
    verify_routes_covered(_OBSERVED_ROUTES, COVERED_ROUTES)
