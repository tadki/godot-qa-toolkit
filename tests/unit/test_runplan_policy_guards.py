"""B06c §SPEC-027 / RP-G5：I-01～I-16 互斥守卫、适配器 fail-closed、观测与钩子完整性、AST 红线。"""

from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit import runplan
from godot_qa_toolkit.runplan import (
    DataNeeds, RunAdapters, RunKind, RunOptions, RunPlanError, RunSpec, plan_run,
)
from tests.support.lint_tree_guard import require_tree_dir_has_sentinels

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}
_U = ("res://tests/unit/test_a.gd", "res://tests/unit/test_ab.gd", "res://tests/unit/test_c.gd")
_AD_ALL = RunAdapters(probe_sink=object(), gherkin_suite=object(), mutation_protocol=object(),
                      preflight=object())


def _expect_code(code: str, spec: RunSpec, options=None, adapters=None, env=None):
    with pytest.raises(RunPlanError) as ei:
        plan_run(spec, options, machine_snapshot=_ROOMY, adapters=adapters, env=env)
    assert ei.value.reason_code == code, f"expected {code}, got {ei.value.reason_code}: {ei.value}"
    assert ei.value.reason_code in str(ei.value)


def test_run_options_all_fields_default_none_and_rejects_not_value_error():
    opts = RunOptions()
    assert all(v is None for v in vars(opts).values())
    for bad in (RunOptions(parallelism=-1), RunOptions(parallelism=True),
                RunOptions(batch_size=0), RunOptions(timeout_s=0)):
        with pytest.raises(RunPlanError):
            plan_run(RunSpec(kind=RunKind.GUT_ASSERT, units=_U), bad, machine_snapshot=_ROOMY)


def test_i01_i02_i03_probe_isolation_and_hook_mutex_plus_auto_reroute():
    # I-01：attr/flags 插桩显式 resident 具名拒绝；auto 自动改道 cold 并披露原因。
    for pm in ("attr", "flags"):
        spec = RunSpec(kind=RunKind.GUT_ASSERT, units=_U,
                       data_needs=DataNeeds(probe_mode=pm))
        _expect_code("I-01", spec, RunOptions(channel="resident"), _AD_ALL)
        auto_p = plan_run(spec, RunOptions(channel="auto"), machine_snapshot=_ROOMY, adapters=_AD_ALL)
        assert auto_p.effective["channel"] == "cold"
        assert any(r.get("code") == "instrumented_sink_exit_flush" for r in auto_p.reasons)
    # I-02：插桩或默认 user:// CSV 配 fresh 一次性 env 事后读盘必丢。
    _expect_code("I-02", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(probe_mode="attr")),
                 RunOptions(isolation="fresh"), _AD_ALL)
    _expect_code("I-02", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(need_csv_reads=True)),
                 RunOptions(isolation="fresh"))
    # 非插桩非 CSV 普通断言可合法用 fresh。
    ok_fresh = plan_run(RunSpec(kind=RunKind.GUT_ASSERT, units=_U), RunOptions(isolation="fresh"),
                        machine_snapshot=_ROOMY)
    assert ok_fresh.effective["isolation"] == "fresh" and ok_fresh.effective["bail"] is False
    # I-03：双 pre-hook 意图互斥。
    _expect_code("I-03", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, hook_intents=("attr", "test_mark")), None, _AD_ALL)
    _expect_code("I-03", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(probe_mode="attr"),
                                 context={"mark_current_test": True}), None, _AD_ALL)


def test_i04_i05_i06_mutation_isolation_and_cold_anchor_rules():
    # I-04：同一进程内多 mutant 互写目标 .gd。
    _expect_code("I-04", RunSpec(kind=RunKind.CODE_MUTATION, units=("m1", "m2")),
                 RunOptions(mutants_per_process=2), _AD_ALL)
    # I-05：autoload / GUT 域 / closure 场景缓存 × worker-reset/1 五类不兼容目标。
    for kw in ({"autoload_target": True}, {"gut_domain_target": True},
               {"closure_scene_cached": True}, {"closure_autoload": True}):
        _expect_code("I-05", RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",), **kw),
                     RunOptions(mutation_scheme="worker-reset/1"), _AD_ALL)
    # I-06：parity / canary / baseline 锚腿显式请求 worker 通道具名拒绝；auto 自动冷通道。
    for role in ("parity", "canary", "baseline"):
        spec = RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",), leg_role=role)
        _expect_code("I-06", spec, RunOptions(channel="worker"), _AD_ALL)
        auto_p = plan_run(spec, None, machine_snapshot=_ROOMY, adapters=_AD_ALL)
        assert auto_p.effective["channel"] == "cold"


def test_i07_i08_resident_per_leg_override_and_assertion_bail():
    _expect_code("I-07", RunSpec(kind=RunKind.GUT_ASSERT, units=_U),
                 RunOptions(channel="resident", isolation="per_unit_user"))
    _expect_code("I-07", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, context={"per_leg_env_extra": True}),
                 RunOptions(channel="resident"))
    # I-08：普通断言 bail=True 具名拒绝（默认与显式 False 恒 bail=False）。
    _expect_code("I-08", RunSpec(kind=RunKind.GUT_ASSERT, units=_U), RunOptions(bail=True))
    _expect_code("I-08", RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1",)), RunOptions(bail=True), _AD_ALL)
    # 变异 kill-bail 允许 True（契约内）。
    mp = plan_run(RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",)), RunOptions(bail=True),
                  machine_snapshot=_ROOMY, adapters=_AD_ALL)
    assert mp.effective["bail"] is True


def test_i09_i10_i11_exact_face_selection_guards():
    _expect_code("I-09", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, context={"use_legacy_selection_face": True}),
                 RunOptions(channel="cold"))
    _expect_code("I-10", RunSpec(kind=RunKind.GUT_ASSERT, units=_U), RunOptions(selector="gselect"))
    # I-11：显式 recurse=False 走冷/auto 具名拒绝；resident 支持非递归（allow_bail=False）。
    rec_spec = RunSpec(kind=RunKind.GUT_ASSERT, units=_U, gut_dirs=("res://tests/unit",), recurse=False)
    _expect_code("I-11", rec_spec, RunOptions(channel="cold"))
    _expect_code("I-11", rec_spec, None)
    res_ok = plan_run(rec_spec, RunOptions(channel="resident"), machine_snapshot=_ROOMY)
    assert res_ok.effective["channel"] == "resident"


def test_i12_i13_shared_csv_and_shared_xdg_parallel_guards():
    _expect_code("I-12", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(need_csv_reads=True),
                                 context={"csv_log_path": "/tmp/shared.jsonl"}),
                 RunOptions(parallelism=2))
    # parallelism=1 串行写同一文件不冲突（负对照不误伤）。
    p_serial = plan_run(RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(need_csv_reads=True),
                                context={"csv_log_path": "/tmp/shared.jsonl"}),
                        RunOptions(parallelism=1), machine_snapshot=_ROOMY)
    assert p_serial.effective["parallelism"] == 1
    _expect_code("I-13", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(probe_mode="attr"),
                                 context={"shared_xdg_home": "/tmp/shared-xdg"}),
                 RunOptions(parallelism=2), _AD_ALL)


def test_i14_i15_i16_raw_args_force_k1_and_cow_write_guards():
    _expect_code("I-14", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, context={"expect_raw_gut_args_account": True}))
    _expect_code("I-15", RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1", "k2")),
                 RunOptions(perf_entry="gherkin_run", parallelism=2), _AD_ALL)
    _expect_code("I-15", RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1", "k2")),
                 RunOptions(perf_entry="gherkin_mutate", gherkin_num_batches=2), _AD_ALL)
    ok_k1 = plan_run(RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1",)),
                     RunOptions(perf_entry="gherkin_run", parallelism=1), machine_snapshot=_ROOMY, adapters=_AD_ALL)
    assert ok_k1.budget["entry"] == "gherkin_run"
    _expect_code("I-16", RunSpec(kind=RunKind.GUT_ASSERT, units=_U, mutates_workspace_inplace=True),
                 RunOptions(isolation="hardlink_cow"))


def test_missing_domain_adapters_fail_closed_zero_engine_spawn(tmp_path):
    spawned = []

    def _spy_cold(req, scripts, pre_run_hook_res=None):
        spawned.append(("cold", tuple(scripts)))
        raise AssertionError("must not spawn")

    cases = [
        (RunSpec(kind=RunKind.GUT_PROBE, units=_U), None, "missing_probe_adapter"),
        (RunSpec(kind=RunKind.GUT_ASSERT, units=_U, data_needs=DataNeeds(probe_mode="flags")), None, "missing_probe_adapter"),
        (RunSpec(kind=RunKind.GHERKIN_ASSERT, units=("k1",)), None, "missing_gherkin_adapter"),
        (RunSpec(kind=RunKind.CODE_MUTATION, units=("m1",)), None, "missing_mutation_adapter"),
        (RunSpec(kind=RunKind.ENGINE_PREFLIGHT, units=()), None, "missing_preflight_adapter"),
    ]
    for spec, opts, code in cases:
        _expect_code(code, spec, opts, None)
        with pytest.raises(RunPlanError) as ei:
            runplan.execute_run(spec, opts, project_root=str(tmp_path),
                                adapters=RunAdapters(cold_batch_runner=_spy_cold),
                                machine_snapshot=_ROOMY)
        assert ei.value.reason_code == code
    assert spawned == []


def test_gut_probe_routes_through_probe_adapter_not_builtin_when_injected():
    seen = []

    class _ProbeAdapter:
        def prepare_wave(self, request, plan):
            seen.append(("prepare", len(plan.legs)))
            return {"hook": "res://hooks/attr.gd"}
        def run_leg(self, request, leg, wave, timeout_s):
            seen.append(("leg", leg.channel, tuple(leg.units), wave["hook"], timeout_s))
            from godot_qa_toolkit.gutexec.types import RunResult
            return RunResult(status="passed", rc=0, tail="", executed_scripts=list(leg.units), tests_ran=4, pass_count=4, fail_count=0)
        def collect_wave(self, request, wave, results):
            return {"probe_facts": {"test_to_lines": {"a": [1]}, "durations": {"s": 5}},
                    "probe_state": "ok"}

    spec = RunSpec(kind=RunKind.GUT_PROBE, units=_U, data_needs=DataNeeds(probe_mode="attr"))
    obs = runplan.execute_run(spec, RunOptions(parallelism=1), project_root="/nonexistent-proj",
                              adapters=RunAdapters(probe_sink=_ProbeAdapter(), clock=lambda: 10.0),
                              machine_snapshot=_ROOMY)
    assert seen[0] == ("prepare", 1)
    assert len([s for s in seen if s[0] == "leg"]) == 1 and obs.probe_state == "ok"
    assert obs.probe_facts["durations"] == {"s": 5}
    assert obs.probe_facts["test_to_lines"] == {"a": [1]}


def test_r9_verdict_identity_per_script_and_cross_feature_same_name_isolation():
    from godot_qa_toolkit.runplan.observe import build_verdicts, make_verdict_key, resolve_wildcard_pairs

    # 通配让位：有具体归属的同名 '*' 对让位剔除，无具体归属的通配对保留。
    assert resolve_wildcard_pairs([("*", "test_x"), ("res://a.gd", "test_x"), ("*", "test_only_wild")]) == [
        ("*", "test_only_wild"), ("res://a.gd", "test_x")]

    # 两个不同 feature 生成相同 test_name，脚本 A 红脚本 B 绿：verdicts 互不串。
    extra = {make_verdict_key("res://suite/a/test_feat_a.gd", "test_scenario_0"): "passed",
             make_verdict_key("res://suite/b/test_feat_b.gd", "test_scenario_0"): "passed"}
    pairs = [("res://suite/a/test_feat_a.gd", "test_scenario_0")]
    v = build_verdicts(pairs, extra)
    assert v["res://suite/a/test_feat_a.gd::test_scenario_0"]["verdict"] == "failed"
    assert v["res://suite/b/test_feat_b.gd::test_scenario_0"]["verdict"] == "passed"
    assert len(v) == 2


def test_real_gutexec_cold_projection_through_execute_run_has_exact_face_one_hook(tmp_path):
    # 走真实 gutexec cold.run_script_batch + 注入 spawn/gate，验证真实 argv 投影与执行账。
    p = tmp_path / "proj"
    p.mkdir()
    (p / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    g = p / ".godot"
    g.mkdir()
    for name in ("uid_cache.bin", "imported", "global_script_class_cache.cfg"):
        (g / name).write_text("x", encoding="utf-8")
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n", encoding="utf-8")
    units = ("res://tests/unit/test_alpha.gd", "res://tests/unit/test_alpha_extra.gd")
    seen_argv = []

    class _NullGate:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def _spawn(argv, **kw):
        seen_argv.append(list(argv))
        out = "\n".join(f"{s}\n* test_ok\n" for s in units) + (
            "\nTotals\n------\nScripts 2\nTests 2\nPassing Tests 2\nTime 0.1s\n---- All tests passed! ----\n")
        return subprocess.CompletedProcess(argv, 0, out, "")

    ad = RunAdapters(spawn=_spawn, command=lambda: "/fake/godot",
                     project_path=lambda r: r, gate=_NullGate)
    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=units, project_root=str(p),
                   data_needs=DataNeeds(need_csv_reads=False))
    obs = runplan.execute_run(spec, RunOptions(channel="cold", parallelism=1, batch_size=2),
                              project_root=str(p), adapters=ad, machine_snapshot=_ROOMY)
    assert len(seen_argv) == 1, "一个批次恰好一次冷进程"
    argv = seen_argv[0]
    assert "-gdir=" in argv and f"-gtest={','.join(units)}" in argv
    assert all(not a.startswith("-gselect") for a in argv)
    assert argv.count("-gexit") == 1 and argv[-1] == "-gexit"
    assert sum(1 for a in argv if a.startswith("-gpre_run_script")) == 0
    assert obs.execution_state == "completed" and set(obs.executed_scripts) == set(units)


def test_architecture_ast_no_business_import_no_run_measurement_and_l1_clean():
    pkg_dir = Path(runplan.__file__).resolve().parent
    require_tree_dir_has_sentinels(pkg_dir, ["policy.py", "guards.py"])
    forbidden_roots = {"measurement", "mutation", "gherkin", "attrmap", "coverage", "risk",
                       "map_facts", "map_errors", "digest", "gutrun", "complexity"}
    allowed_gqt_roots = {"gutexec", "runplan"}
    stdlib = set(sys.stdlib_module_names)
    for py in sorted(pkg_dir.glob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    assert parts[0] in stdlib or parts[0] == "godot_qa_toolkit", f"{py.name}: {alias.name}"
                    if parts[0] == "godot_qa_toolkit":
                        assert len(parts) >= 2 and parts[1] in allowed_gqt_roots, f"{py.name}: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                assert node.level == 0 and node.module, f"{py.name}: relative import disallowed"
                parts = node.module.split(".")
                assert parts[0] in stdlib or parts[0] == "godot_qa_toolkit", f"{py.name}: {node.module}"
                if parts[0] == "godot_qa_toolkit":
                    assert parts[1] in allowed_gqt_roots, f"{py.name}: {node.module}"
            elif isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                assert name != "run_measurement", f"{py.name}: run_measurement call forbidden"
        text = py.read_text(encoding="utf-8")
        assert '"tool":' not in text and "'tool':" not in text
    assert "__all__" in vars(runplan) and all(not n.startswith("_") for n in runplan.__all__)


def test_observe_pure_states_verdict_entry_and_domain_summary():
    from godot_qa_toolkit.gutexec.types import RunResult
    from godot_qa_toolkit.runplan import observe as rp_observe

    for args, expected in [
        (("none", RunKind.GUT_ASSERT, None, None), "not_requested"),
        (("attr", RunKind.GUT_PROBE, {}, "custom_state"), "custom_state"),
        (("attr", RunKind.GUT_PROBE, {"leg_evidence": {"vacuous": True}}, None), "vacuous"),
        (("attr", RunKind.GUT_PROBE, {"incomplete": True}, None), "incomplete"),
        (("attr", RunKind.GUT_PROBE, {"leg_evidence": {"probes_fired": 0}}, None), "no_probe_fired"),
        (("attr", RunKind.GUT_PROBE, {"leg_evidence": {"probes_fired": 5}}, None), "ok"),
    ]:
        assert rp_observe.derive_probe_state(*args) == expected

    v = rp_observe.build_verdicts([], {"res://a.gd::test_x": {"classification": "intolerant", "verdict": "failed"}})
    assert v["res://a.gd::test_x"]["classification"] == "intolerant" and v["res://a.gd::test_x"]["script"] == "res://a.gd"

    spec = RunSpec(kind=RunKind.GUT_ASSERT, units=("res://a.gd", "res://b.gd"))
    plan = plan_run(spec, RunOptions(parallelism=1), machine_snapshot=_ROOMY)
    # 1) 全部 launch_error 且无执行证据 -> failed_to_run
    r_launch = RunResult(status="launch_error", rc=1, tail="", executed_scripts=[], tests_ran=None)
    leg_rec = {"leg": plan.legs[0], "results": [r_launch], "partial_results": [],
               "not_run": [{"unit": "res://a.gd", "reason": "launch_error"},
                           {"unit": "res://b.gd", "reason": "launch_error"}],
               "csv_paths": ["/tmp/p.csv", "/tmp/p.csv"], "csv_completed": ["res://a.gd", "res://b.gd"],
               "domain_evidence": {"unit_summary": {"passed": 0, "failed": 0, "pending": 2}}}  # pin: implementation-behavior: unit_summary 纯状态汇总只有 pending 2 且无成败 0
    obs = rp_observe.build_observation(spec, plan, [leg_rec])
    assert obs.execution_state == "failed_to_run"
    assert obs.verdict_summary["pending"] == 2 and obs.csv_completed_scripts == []
    assert obs.csv_log_paths == ["/tmp/p.csv"]
    assert obs.timing_meta[0]["bailed_skipped"] == []

    # 2) 部分执行且部分未跑（非 timeout）-> partial，且 domain confirmed_units / unit_summary 合并生效
    r_ok = RunResult(status="passed", rc=0, tail="", executed_scripts=["res://a.gd"], tests_ran=1, pass_count=1, fail_count=0)
    leg_rec2 = {"leg": plan.legs[0], "results": [r_ok], "partial_results": [r_launch],
                "not_run": [{"unit": "res://b.gd", "reason": "gate_wait_timeout"}],
                "csv_completed": ["res://b.gd"]}
    obs2 = rp_observe.build_observation(spec, plan, [leg_rec2],
                                        domain_evidence={"confirmed_units": ["res://a.gd"],
                                                         "unit_summary": {"passed": 1, "failed": 0, "pending": 1},  # pin: implementation-behavior: domain 结果里单元通过 1 待执行 1 且无失败 0
                                                         "verdicts": {"res://a.gd::test_x": "passed"}})
    assert obs2.execution_state == "partial"
    assert obs2.verdict_summary["passed"] == 1 and obs2.verdict_summary["untested_requested"] == 1
    assert obs2.csv_completed_scripts == []
    assert obs2.verdicts["res://a.gd::test_x"]["verdict"] == "passed"
    # 未给 unit_summary 默认脚本计数路径
    obs3 = rp_observe.build_observation(spec, plan, [leg_rec2])
    assert obs3.verdict_summary["passed"] == 1 and obs3.verdict_summary["pending"] == 1

    # S2 判别：不含尝试序列的手工记录经 build_observation 仍每条结果一行
    #（units=整腿清单），绝不静默产空 leg_reports
    assert len(obs.leg_reports) == 1, \
        f"无尝试序列记录必须每条结果一行，实测 {len(obs.leg_reports)} 行"
    assert obs.leg_reports[0]["units"] == list(plan.legs[0].units)
    assert obs.leg_reports[0]["partial"] is False and obs.leg_reports[0]["status"] == "launch_error"
    assert len(obs2.leg_reports) == 2, \
        f"results+partial_results 手工记录必须 2 行，实测 {len(obs2.leg_reports)} 行"
    assert [r["partial"] for r in obs2.leg_reports] == [False, True]
    assert all(r["units"] == list(plan.legs[0].units) for r in obs2.leg_reports)


def test_e2e_verifier_negative_controls_four_bad_inputs():
    """裁定附件 §7.5：对 E2E 同一校验器函数注入四类坏输入，断言全部判红（非摆设）。"""
    from tests.support.runplan_e2e_verify import (
        verify_concurrency_cap, verify_disjoint_batch_coverage, verify_oracle_entry,
        verify_process_count, verify_result_equivalence, verify_routes_covered,
    )

    # 正例（不误伤）
    verify_routes_covered({"GUT-COLD-1", "CAP-EXPLICIT-J1"}, {"GUT-COLD-1", "CAP-EXPLICIT-J1"})
    verify_concurrency_cap(2, 2, 2, min_peak=2)
    verify_concurrency_cap(2, 2, 2)
    verify_process_count(3, 3)
    verify_oracle_entry({"channel": "cold", "num_batches": 3}, {"channel": "cold", "num_batches": 3})
    good_ref = {"executed_scripts": ["a", "b"], "failed_pairs": [("a", "t")], "verdict_summary": {"pass_count": 1, "fail_count": 1}}
    verify_result_equivalence(good_ref, good_ref)

    bad_inputs = [
        ("missing_route", lambda: verify_routes_covered({"GUT-COLD-1"}, {"GUT-COLD-1", "GUT-COLD-P"})),
        ("peak_over_cap", lambda: verify_concurrency_cap(3, 2, 2)),
        ("plan_over_cap", lambda: verify_concurrency_cap(2, 2, 3)),
        ("pseudo_parallel_peak1", lambda: verify_concurrency_cap(1, 2, 2, min_peak=2)),
        ("overlapping_batches", lambda: verify_disjoint_batch_coverage(
            [["a.gd", "b.gd"], ["b.gd", "c.gd"]], ["a.gd", "b.gd", "c.gd", "d.gd"])),
        ("batch_internal_dup", lambda: verify_disjoint_batch_coverage(
            [["a.gd", "a.gd", "b.gd"]], ["a.gd", "b.gd"])),
        ("union_missing_target", lambda: verify_disjoint_batch_coverage(
            [["a.gd"], ["b.gd"]], ["a.gd", "b.gd", "c.gd"])),
        ("union_extra_script", lambda: verify_disjoint_batch_coverage(
            [["a.gd"], ["b.gd", "c.gd"]], ["a.gd", "b.gd"])),
        ("empty_batch_list", lambda: verify_disjoint_batch_coverage([], ["a.gd"])),
        ("n_procs_pose_as_p_batches", lambda: verify_process_count(12, 3)),
        ("missing_result_item", lambda: verify_result_equivalence(
            {"executed_scripts": ["a"], "failed_pairs": [], "verdict_summary": {"pass_count": 1, "fail_count": 0}},
            good_ref)),
        ("oracle_mismatch", lambda: verify_oracle_entry({"channel": "resident"}, {"channel": "cold"})),
    ]
    for label, fn in bad_inputs:
        with pytest.raises(AssertionError):
            fn()

    # total_len_mismatch 负控（S3）：批间无重叠、批内无重复，唯有目标清单自身含重复
    # 时「并集等、总长不等」可达——判红必须只能来自长度子条件（消息含 total_len=）。
    with pytest.raises(AssertionError, match="total_len="):
        verify_disjoint_batch_coverage([["a.gd"], ["b.gd"]], ["a.gd", "a.gd", "b.gd"])
