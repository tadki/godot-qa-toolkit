"""SEE-1825 D-013 返工 §SPEC-044：按实测容量与单位成本定两臂最优跑法。

判别对象：``runplan.budget.optimal_renew_plan`` 纯规划（容量/保底/单位成本
批数/显式覆盖/来源披露）、闭环 ``refresh_cycle`` 两臂真并发（Barrier 判别：
若串行必超时炸）、``outcome`` 汇报实际生效并发与分阶段耗时、插桩模板与
``prepare_wave`` 幂等不随波/逐腿重做。全部公开入口与公共测试缝，零真机。
"""

from __future__ import annotations

import threading

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.measurement import increment_runner as ir
from godot_qa_toolkit.measurement import ledger_gut_leg as lgl
from godot_qa_toolkit.runplan import budget as rpb

from tests.support import ledger_seed as seed


def test_optimal_plan_capacity_from_measured_machine():
    # §SPEC-065 改钉：实测输入按公式计算（limit 32、当前实占 6、每路 2 → CPU 槽 13；
    # 可用 16000、保留 2000、基础 192、每路 500 → 内存槽 floor(13808/500)=27）
    machine = {"cpu_count": 32, "cpu_effective_cores": 32, "limit_cores": 32,
               "cpu_busy_cores": 6.0, "lane_cpu_cores": 2.0, "load1": 99.0,
               "mem_available_mib": 16000.0, "reserve_mem_mib": 2000.0,
               "base_mem_mib": 192.0, "lane_mem_mib": 500.0, "engine_rss_mib": 500.0}
    plan = rpb.optimal_renew_plan(machine=machine, unit_costs=None,
                                  n_gut=12, n_gh=6)
    assert plan["capacity"]["cpu_slots"] == 13
    assert plan["capacity"]["mem_slots"] == 27
    assert plan["total_slots"] == 13
    for key in ("total_slots", "gut_parallelism", "gherkin_parallelism",
                "gut_batches", "gherkin_batches"):
        assert plan["sources"][key], f"{key} 缺来源披露"
        assert "measured" in plan["sources"][key] or "capacity" in plan["sources"][key]

def test_optimal_plan_ant_serial_floor_keeps_both_arms_parallel():
    # §SPEC-065：实测输入算出 CPU 槽 floor((16-4)/3) = 4，内存槽充足 → 两臂各 2
    machine = {"cpu_count": 16, "cpu_effective_cores": 16, "limit_cores": 16,
               "cpu_busy_cores": 4.0, "lane_cpu_cores": 3.0, "load1": 3.0, "mem_available_mib": 20000.0,
               "reserve_mem_mib": 2000.0, "base_mem_mib": 500.0,
               "lane_mem_mib": 500.0, "engine_rss_mib": 600.0}
    plan = rpb.optimal_renew_plan(machine=machine, unit_costs=None,
                                  n_gut=8, n_gh=4)
    assert plan["gut_parallelism"] == 2 and plan["gherkin_parallelism"] == 2, \
        "容量 4 两臂并发不得把一臂压成 1（单分片绕行）"
    assert plan["capacity"]["mem_slots"] > plan["capacity"]["cpu_slots"]


def test_optimal_plan_explicit_overrides_record_source():
    machine = {"cpu_count": 32, "load1": 0.0, "mem_available_mib": 30000.0,
               "engine_rss_mib": 400.0}
    plan = rpb.optimal_renew_plan(machine=machine, unit_costs=None,
                                  n_gut=20, n_gh=10,
                                  explicit_shard_width=3, explicit_gh_shards=2)
    assert plan["gut_parallelism"] == 3 and plan["gherkin_parallelism"] == 2
    assert "explicit" in plan["sources"]["gut_parallelism"]
    assert "explicit" in plan["sources"]["gherkin_parallelism"]


def test_batch_count_from_measured_width_and_unit_costs_disclosed():
    # §SPEC-065：实测输入 CPU 槽 floor((14-2)/2) = 6、内存充足 → capacity=6
    machine = {"cpu_count": 16, "limit_cores": 14, "cpu_busy_cores": 2.0,
               "lane_cpu_cores": 2.0, "mem_available_mib": 30000.0,
               "reserve_mem_mib": 2000.0, "base_mem_mib": 1000.0,
               "lane_mem_mib": 500.0, "engine_rss_mib": 500.0}
    plan = rpb.optimal_renew_plan(
        machine=machine, n_gut=10, n_gh=4,
        unit_costs={"gut_startup_s": 2.5, "gut_unit_s": 0.4})
    assert plan["gut_parallelism"] == 3 and plan["gherkin_parallelism"] == 3
    # 批数推导不变（u=0.4,c=2.5,w=3,n=10 → target=5, waves_max=1, batches=3, bs=4）；
    # §SPEC-058④：loss_share 主键为最坏份额 min(w,b)*bs/n（封顶 1.0），单批 0.4 另列
    assert plan["gut_batch_size"] == -(-10 // plan["gut_batches"])
    assert plan["gut_batches"] == 3
    der = plan["batch_derivation"]["gut"]
    assert der["unit_s"] == 0.4 and der["cold_start_s"] == 2.5
    assert der["target_batch_size"] == 5 and der["waves_max"] == 1
    assert der["loss_share_single_batch"] == pytest.approx(0.4, abs=1e-6)
    assert der["loss_share"] == pytest.approx(1.0, abs=1e-6) and der["bound_binding"] is False
    assert (der["waves"] - 1) * der["cold_start_s"] <= der["startup_budget_s"] + 1e-9
    assert "measured" in plan["sources"]["gut_batches"]
    assert "measured gut_unit_s=0.4" in plan["sources"]["gut_batches"]
    assert "cold_start" in plan["sources"]["gut_batches"]


def _seeded_both_arm_project(tmp_path):
    proj = seed.make_project(tmp_path, features=("f1", "f2"), files={
        "prod.gd": seed.node_src(),
        "addons/gqt_gherkin/harness.gd": "extends Node\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"])})
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "res://tests/unit/test_a.gd::test_a", "res://tests/unit/test_a.gd",
        {"prod.gd": [2]})])
    return proj, root


class _BarrierRunner:
    """两臂并发判别 runner：GUT 与 gherkin 入口必须同时在飞才能在 5s 内会合。"""

    def __init__(self):
        self.barrier = threading.Barrier(2, timeout=5.0)
        self.gut_workers = None
        self.gh_shards = None

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, **kw):
        self.barrier.wait()
        self.gut_workers = kw.get("workers")
        return {"probe_measured": True, "test_to_lines": {},
                "script_to_lines": {}, "verdicts": {},
                "executed_scripts": [str(s) for s in script_names],
                "not_run": [], "timed_out": [],
                "leg_evidence": {"bundles": 1, "probes_fired": 1, "vacuous": False},
                "parallelism": kw.get("workers"), "prep_s": 0.01}

    def measure_gut_uninstrumented(self, *a, **kw):
        raise AssertionError("expected instrumented leg")

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, **kw):
        self.barrier.wait()
        self.gh_shards = kw.get("shards")
        return {"test_to_lines": {}, "test_to_functions": {}, "verdicts": {},
                "feature_keys": list(feature_keys), "feature_rels": {},
                "not_run": [], "durations": {},
                "leg_evidence": {"bundles": 1, "probes_fired": 1, "vacuous": False},
                "parallelism": kw.get("shards"), "prep_s": 0.02}


def test_refresh_cycle_arms_parallel_and_stage_timings(tmp_path):
    proj, root = _seeded_both_arm_project(tmp_path)
    runner = _BarrierRunner()
    sel = {"scripts": ["res://tests/unit/test_a.gd",
                       "res://addons/gqt_gherkin/features/f1.feature"],
           "instrument_targets": ["prod.gd"]}
    out = lcyc.refresh_cycle(
        root, files=["prod.gd"], timeout_s=60, shard_width=4, gherkin_shards=2,
        selection=sel, runner=runner)
    assert out["fresh"] is True
    assert runner.gut_workers == 4 and runner.gh_shards == 2
    stages = out["executor"]["stages_s"]
    for k in ("selection", "instrument_and_slot_prep", "gut_arm",
              "gherkin_arm", "harvest_writeback"):
        assert k in stages and stages[k] >= 0, k
    assert out["parallelism"]["gut_parallelism"] == 4
    assert out["parallelism"]["gherkin_parallelism"] == 2
    assert "budget_plan" in out["parallelism"]


def test_refresh_cycle_parallelism_reports_facts_actual(tmp_path):
    _proj, root = _seeded_both_arm_project(tmp_path)
    sel = {"scripts": ["res://tests/unit/test_a.gd"], "instrument_targets": ["prod.gd"]}

    class _R:
        def measure_gut_instrumented(self, project_root, instrument_rels,
                                     script_names, timeout_s, **kw):
            return {"probe_measured": True, "test_to_lines": {}, "verdicts": {},
                    "executed_scripts": [str(s) for s in script_names],
                    "not_run": [], "parallelism": 2}

    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             shard_width=8, gherkin_shards=4, selection=sel,
                             runner=_R())
    assert out["parallelism"]["gut_parallelism"] == 2, \
        "parallelism 必须汇报执行器实收生效值（非请求值）"


def test_templates_shared_dict_skips_rebuild_and_prepare_idempotent(
        tmp_path, monkeypatch):
    """传入共享 templates 时零重建；同实例重复 prepare_wave 不重复插桩备槽。"""
    proj = seed.make_project(tmp_path, features=(), files={"prod.gd": seed.node_src()})
    root = str(proj)
    calls = {"n": 0}
    real_prep = ir.prepare_attr_templates

    def _count_prep(r, targets, recipe, causal):
        calls["n"] += 1
        return real_prep(r, targets, recipe, causal)

    monkeypatch.setattr(ir, "prepare_attr_templates", _count_prep)
    monkeypatch.setattr(ir, "read_probe_facts",
                        lambda *a, **kw: {"test_to_lines": {}, "leg_evidence": {}})
    shared_tmpl = real_prep(root, [str(proj / "prod.gd")], {"recipe_hash": "r-t"}, False)
    assert shared_tmpl, "夹具模板必须真实非空"
    base_calls = calls["n"]
    recipe = {"recipe_hash": "r-t"}
    a1 = lgl.GutInstrumentedAdapter(root, ["res://tests/"], ["prod.gd"], recipe,
                                    "u-shared-1", templates=shared_tmpl)
    a2 = lgl.GutInstrumentedAdapter(root, ["res://tests/"], ["prod.gd"], recipe,
                                    "u-shared-2", templates=shared_tmpl)
    try:
        a1.prepare_wave(None, None)
        a2.prepare_wave(None, None)
        a1.prepare_wave(None, None)  # 重复调用：幂等，不再加
        assert calls["n"] == base_calls, \
            "共享 templates 或重复 prepare_wave 触发了重复模板/插桩准备"
        assert a1.prep_s >= 0.0
        # 无外部 templates 时同实例重复 prepare_wave 也只准备一次
        a3 = lgl.GutInstrumentedAdapter(root, ["res://tests/"], ["prod.gd"], recipe,
                                        "u-self-3")
        try:
            a3.prepare_wave(None, None)
            a3.prepare_wave(None, None)
            assert calls["n"] == base_calls + 1, \
                "同实例二次 prepare_wave 不得重复 prepare_attr_templates"
        finally:
            a3.teardown()
    finally:
        a1.teardown()
        a2.teardown()


def test_gherkin_shared_batch_same_scenario_name_isolated(tmp_path, monkeypatch):
    """默认 GherkinBatchSuiteAdapter 离线端到端：同一批里两 feature 同名测试一红一绿，
    判定精确不串、verdicts 走 build_gherkin_leg_verdicts 单源（全部公共缝打桩）。"""
    from godot_qa_toolkit.gherkin import addon as gh_addon
    from godot_qa_toolkit.gherkin import run as gh_run
    from godot_qa_toolkit.gherkin import suite as ghs
    from godot_qa_toolkit.gutexec import cold as cold_mod
    from godot_qa_toolkit.measurement import ledger_gherkin_leg as lgh

    proj = seed.make_project(tmp_path, features=("fa", "fb"), files={
        "prod.gd": seed.node_src(),
        "addons/gqt_gherkin/harness.gd": "extends Node\n"})
    root = str(proj)
    monkeypatch.setattr(gh_addon, "compile_preflight", lambda r: {})
    monkeypatch.setattr(gh_addon, "run_validator_preflight",
                        lambda r, timeout_s=60: {"ok": True})
    monkeypatch.setattr(gh_run, "replay_check", lambda r, k, suite_dir=None: {})

    def _fake_compile(r, keys, suite_dir):
        return {"keys": list(keys),
                "manifests": {k: {"attribution": [
                    {"test_name": "test_t0", "scenario": "S0", "scenario_line": 2}]}
                              for k in keys}}

    monkeypatch.setattr(ghs, "compile_keys_to_suite", _fake_compile)
    # 真实生成 test_<key>.gd 路径须落在套件内生成目录，由适配器 gen_res 同式生成：
    # 从 run_gherkin_legs 传入 fake run_script_batch 的 scripts 反取真实目标脚本路径。
    seen_scripts = []

    def _fake_batch(req, scripts, **kw):
        seen_scripts.append(list(scripts))
        s_fa, s_fb = scripts[0], scripts[1]
        out = (f"{s_fa}\n* test_t0\n    [Failed] fail in A\n"
               f"{s_fb}\n* test_t0\n    [Passed]\nRun Summary\nTotals\n")
        return RunResult(status="failed", rc=1, tail="", stdout=out, stderr="",
                         executed_scripts=[s_fa, s_fb], failing_tests=["test_t0"])

    monkeypatch.setattr(cold_mod, "run_script_batch", _fake_batch)
    monkeypatch.setattr(lgh, "read_gherkin_probe_facts",
                        lambda *a, **kw: {"test_to_lines": {}, "test_to_functions": {},
                                          "durations": {"gherkin://feature/fa::test_t0": 0.01},
                                          "leg_evidence": {"probes_fired": 3, "vacuous": False}})
    facts = lgh.run_gherkin_legs(
        root, ["fa", "fb"], ["prod.gd"], 60, run_uuid="gh-shard-u1", shards=2,
        num_batches=1, no_timeout=False, recipe={"recipe_hash": "r1"})
    assert seen_scripts and len(seen_scripts[0]) == 2, "两 feature 应组进同一批跑"
    v = facts["verdicts"]
    assert v["gherkin://feature/fa::test_t0"]["verdict"] == "red", v
    assert v["gherkin://feature/fb::test_t0"]["verdict"] == "green", \
        f"同名场景不得跨 feature 连坐判红: {v}"
    assert facts["not_run"] == []


def test_batches_derived_from_measured_unit_and_cold_start_cost():
    # u=0.5、c=2.0、w=4、n=48 → ideal=6.0，s_budget=max(2, 0.01*6)=2 → waves_max=1；
    # target=7、by_target=7、budget=4 → b=4、bs=12、waves=1（额外波次启动开销 0）
    machine = {"cpu_count": 16, "limit_cores": 16, "cpu_busy_cores": 4.0,
               "lane_cpu_cores": 3.0, "mem_available_mib": 30000.0,
               "reserve_mem_mib": 2000.0, "base_mem_mib": 1000.0,
               "lane_mem_mib": 500.0, "engine_rss_mib": 400.0}
    plan = rpb.optimal_renew_plan(
        machine=machine, n_gut=48, n_gh=0,
        unit_costs={"gut_unit_s": 0.5, "gut_startup_s": 2.0})
    w = plan["gut_parallelism"]
    assert w == 4 and plan["gut_batches"] == 4 and plan["gut_batch_size"] == 12
    assert plan["gut_batch_size"] == -(-48 // plan["gut_batches"])
    der = plan["batch_derivation"]["gut"]
    assert der["unit_s"] == 0.5 and der["cold_start_s"] == 2.0
    assert der["waves_max"] == 1 and der["target_batch_size"] == 7
    assert der["bound_binding"] is True
    assert der["loss_share_single_batch"] == pytest.approx(12 / 48, abs=1e-6)
    assert der["loss_share"] == pytest.approx(1.0, abs=1e-6)
    assert der["startup_overhead_s"] == pytest.approx(max(0, der["waves"] - 1) * 2.0, abs=1e-6)
    assert (der["waves"] - 1) * der["cold_start_s"] <= der["startup_budget_s"] + 1e-9
    assert der["policy_overhead_share"] == 0.01 and "B06e" in der["policy_note"]
    assert "measured" in plan["sources"]["gut_batches"] and "cold_start" in plan["sources"]["gut_batches"]


def test_fit_unit_and_cold_start_from_leg_samples():
    from godot_qa_toolkit.measurement import renew_exec as rex

    # 真实拟合关系 wall = 2.0 + m*0.5
    pairs = [(2, 3.0), (4, 4.0), (8, 6.0), (10, 7.0)]
    u, c = rex.fit_unit_startup(pairs)
    assert u is not None and c is not None
    assert abs(u - 0.5) < 1e-6 and abs(c - 2.0) < 1e-6
    # 单一样本规模无法区分启动税与单位成本 -> 返回 None（沿用上一轮实测值，不编造）
    u2, c2 = rex.fit_unit_startup([(4, 4.0), (4, 4.0)])
    assert u2 is None and c2 is None


def test_capacity_sources_no_legacy_constants_and_disclose_provenance():
    # §SPEC-065④/⑥：B06e 校准后不再标 pending legacy，来源带输入出处且不含旧常数
    machine = {"cpu_count": 16, "limit_cores": 16, "cpu_busy_cores": 4.0,
               "lane_cpu_cores": 2.0, "mem_available_mib": 20000.0,
               "reserve_mem_mib": 2000.0, "base_mem_mib": 400.0,
               "lane_mem_mib": 600.0, "engine_rss_mib": 600.0}
    plan = rpb.optimal_renew_plan(machine=machine, unit_costs=None, n_gut=8, n_gh=4)
    for key in ("cpu_slots", "mem_slots"):
        s = plan["sources"][key]
        assert "sources=" in s
        for bad in ("0.25", "0.75", "0.12", "1920"):
            assert bad not in s, f"{key} 来源仍含旧常数 {bad}: {s}"
    assert plan["capacity"]["estimated_fields"] == []
