"""统一测试入口宏（大计划 §2「我们自己写的只有统一入口宏」）。

SEE-1819 返修 1（H1）：宏回到薄封装——
- tags：`fast` + 名单（KOL 三标签 / 纯真机 real_godot+manual）。
- env：PYTHONDONTWRITEBYTECODE / PYTHONNOUSERSITE。
- deps：仅包初始化入口（`//src/godot_qa_toolkit:__init__`，任何
  `import godot_qa_toolkit.*` 都会先执行它；属语义必需）与
  `@pypi//pytest_timeout`（pytest 插件基座，`pytest.mark.timeout` 在
  strict-markers 下需注册）。
- data：仅 `//:gqt_pyproject`（pytest 的配置文件，官方文档要求入
  runfiles）与 KOL tar（KOL 目标）。

**不再**给所有测试挂全树 data 或 `cli`/`increment` 等公共 deps（那会把
「改哪儿跑哪儿」废掉）。`data` 按真实读取挂在读取它的测试/helper 上：
见各测试 BUILD 或 `//tests:data_*` helper 目标。

注意：Starlark 无法读仓库文件，KOL / 纯真机名单以显式常量维护（与
`bazel/kol_targets_see1819.txt` 等清单一致，由 manifest_test 核对）。
"""

load("@rules_python//python:pytest_test.bzl", _official_pytest_test = "pytest_test")

# §SPEC-A19：纯真机文件（阶段 A 打 real_godot + manual 标签；阶段 2 接真机后去 manual）
REAL_GODOT_ONLY_LABELS = [
    "//tests/bdd:test_see1550_forms",
    "//tests/integration:test_see1691_mutation_e2e",
    "//tests/integration:test_see1726_caliper_parallel",
    "//tests/unit:test_c3r21_d2_same_basename_build_see1645",
    "//tests/unit:test_see1550_worker_battery",
    "//tests/unit:test_see1606_p2r1_d2_battery",
    "//tests/unit:test_see1738_hang_real_forms",
    "//tests/unit:test_see1738_wait_samples_real_forms",
    "//tests/unit:test_see1738_worker_leg_error_isolation",
    "//tests/unit:test_see1756_baseline_dirty_real",
]

# 依赖 KOL 的测试目标（`bazel/kol_targets_see1819.txt` 同源）。
SCAN_TEST_LABELS = [
    "//tests/unit:test_atomization_lint_forms_see1772",
    "//tests/unit:test_atomization_lint_rev15_see1658",
    "//tests/unit:test_atomization_lint_s8_see1704",
    "//tests/unit:test_atomization_lint_seam_see1773",
    "//tests/unit:test_atomization_lint_see1658",
    "//tests/unit:test_atomization_lint_see1771",
    "//tests/unit:test_atomization_lint_see1772",
    "//tests/unit:test_atomization_lint_see1773",
    "//tests/unit:test_atomization_lint_see1796",
    "//tests/unit:test_c3r6_fakekill_see1631",
    "//tests/unit:test_c3r6_replay_rerecord_see1695",
    "//tests/unit:test_ci_workflow_contract",
    "//tests/unit:test_default_parallel_see1413",
    "//tests/unit:test_doctor",
    "//tests/unit:test_final_review_r25",
    "//tests/unit:test_mechanism_audit_see1587",
    "//tests/unit:test_mutation_eta_queue_see1754",
    "//tests/unit:test_mutation_eta_see1754",
    "//tests/unit:test_qa_fix_d1d3_see1587",
    "//tests/unit:test_see1564_bench_fixes",
    "//tests/unit:test_see1594_crap_parity",
    "//tests/unit:test_see1594_governance_scan",
    "//tests/unit:test_see1594_s5_flags_semantics",
    "//tests/unit:test_see1594_s81_progress",
    "//tests/unit:test_see1594_governance_semantics_gate",
    "//tests/unit:test_see1594_shape_scan",
    "//tests/unit:test_see1619_gherkin_perf",
    "//tests/unit:test_see1654_structure_pin",
    "//tests/unit:test_see1659_hardener_pins",
    "//tests/unit:test_see1706_facade_removed",
    "//tests/unit:test_see1720_cap_consumers",
    "//tests/unit:test_see1726_version",
    "//tests/unit:test_see1756_bump_disclosure",
    "//tests/unit:test_see1756_entry_granularity",
    "//tests/unit:test_see1769_gd2py_gut_compat",
    "//tests/unit:test_see1771_scc_guard",
    "//tests/unit:test_see1772_cli_split_pins",
    "//tests/unit:test_see1813_normalize_linear",
    "//tests/unit:test_see1813_replay_ledger_realign",
]

CLI_SUBPROC_TEST_LABELS = [
    "//tests/bdd:test_see1413_default_parallel",
    "//tests/integration:test_see1726_caliper_parallel",
    "//tests/unit:test_arch_see1426",
    "//tests/unit:test_atomization_lint_see1658",
    "//tests/unit:test_atomization_lint_see1772",
    "//tests/unit:test_c2r1_prepare_renewal_see1631",
    "//tests/unit:test_c3_integration_see1631",
    "//tests/unit:test_c3r13_map_source_entries",
    "//tests/unit:test_c3r14_qa_defects",
    "//tests/unit:test_c3r21_low_fixes_see1645",
    "//tests/unit:test_c3r23_toolchain_face_freshness_see1648",
    "//tests/unit:test_c3r28_config_face_freshness_see1654",
    "//tests/unit:test_c3r29_cold_parity_abort_see1654",
    "//tests/unit:test_c3r33a_contract_semantics_see1656",
    "//tests/unit:test_c3r6_fakekill_see1631",
    "//tests/unit:test_canonical_input_contract_see1546_part14",
    "//tests/unit:test_canonical_input_contract_see1546_part15",
    "//tests/unit:test_canonical_recipe_see1546",
    "//tests/unit:test_canonical_report_see1546",
    "//tests/unit:test_cli",
    "//tests/unit:test_cli_hierarchy_see1583",
    "//tests/unit:test_cli_inprocess",
    "//tests/unit:test_cli_m2",
    "//tests/unit:test_cli_semantic_cleanup_see1583",
    "//tests/unit:test_cli_steps_dir",
    "//tests/unit:test_complexity",
    "//tests/unit:test_default_parallel_see1413",
    "//tests/unit:test_doctor",
    "//tests/unit:test_evidence_see1546",
    "//tests/unit:test_final_review_r25",
    "//tests/unit:test_gherkin_boundary_r5_see1624",
    "//tests/unit:test_gherkin_failure_residue_see1624",
    "//tests/unit:test_gherkin_hardener_see1624",
    "//tests/unit:test_gherkin_naming_see1624",
    "//tests/unit:test_gherkin_review_r4_see1624",
    "//tests/unit:test_gherkin_see1426",
    "//tests/unit:test_gherkin_suite_see1546",
    "//tests/unit:test_gherkin_suite_see1546_hardener",
    "//tests/unit:test_godot_bin_harden_see1525",
    "//tests/unit:test_godot_bin_unify_see1525",
    "//tests/unit:test_gut_run_cli_see1706",
    "//tests/unit:test_gut_run_exec_see1706",
    "//tests/unit:test_hardener_1312",
    "//tests/unit:test_line_mutation_cli_see1587",
    "//tests/unit:test_low_fixes_see1405",
    "//tests/unit:test_mechanism_audit_see1587",
    "//tests/unit:test_mutation_progress_see1525",
    "//tests/unit:test_parity_see1546",
    "//tests/unit:test_prb_hardener_see1546",
    "//tests/unit:test_risk_hardener_see1546",
    "//tests/unit:test_risk_see1546",
    "//tests/unit:test_see1550_dw123_passthrough",
    "//tests/unit:test_see1589_l3l4_eval",
    "//tests/unit:test_see1589_measure_exit",
    "//tests/unit:test_see1589_single_file_envelope",
    "//tests/unit:test_see1594_s5_flags_semantics",
    "//tests/unit:test_see1594_semantic_retirement",
    "//tests/unit:test_see1605_auto_map_fail_loud",
    "//tests/unit:test_see1605_virgin_auto_map",
    "//tests/unit:test_see1606_h1_hardener",
    "//tests/unit:test_see1606_p2_baseline_filter",
    "//tests/unit:test_see1606_p3_kill_bail",
    "//tests/unit:test_see1606_timeout_default",
    "//tests/unit:test_see1623_h4a_single_arm_exit",
    "//tests/unit:test_see1623_h6_error_envelope",
    "//tests/unit:test_see1623_m1_explicit_face_gate",
    "//tests/unit:test_see1623_m2_prereq_enumeration",
    "//tests/unit:test_see1623_m3_red_baseline_controls",
    "//tests/unit:test_see1623_m4_numeric_args",
    "//tests/unit:test_see1623_m6_input_prevalidation",
    "//tests/unit:test_see1623_m7_envelope_contract",
    "//tests/unit:test_see1623_qa_cli_subprocess",
    "//tests/unit:test_see1659_hardener_pins",
    "//tests/unit:test_see1665_compile_clean_scope",
    "//tests/unit:test_see1666_cli_envelope",
    "//tests/unit:test_see1666_hardener_pins",
    "//tests/unit:test_see1667_arch_extends_forms",
    "//tests/unit:test_see1667_dryrun_missing_target",
    "//tests/unit:test_see1667_dryrun_no_targets",
    "//tests/unit:test_see1667_intolerant_s5",
    "//tests/unit:test_see1667_intolerant_wiring_u2",
    "//tests/unit:test_see1667_risk_no_eligible_s4",
    "//tests/unit:test_see1667_risk_universe_gate",
    "//tests/unit:test_see1667_run_exit_semantics_s3",
    "//tests/unit:test_see1667_scan_surface",
    "//tests/unit:test_see1667_scan_walk_r2",
    "//tests/unit:test_see1667_scan_walk_s2",
    "//tests/unit:test_see1667_scope_discovery",
    "//tests/unit:test_see1667_spec018_s6",
    "//tests/unit:test_see1667_target_derivation",
    "//tests/unit:test_see1668_baseline_break_trigger",
    "//tests/unit:test_see1668_doctor_env_misuse",
    "//tests/unit:test_see1668_gherkin_import_bootstrap",
    "//tests/unit:test_see1668_harden_threading",
    "//tests/unit:test_see1668_no_clean_help",
    "//tests/unit:test_see1668_risk_performance_source",
    "//tests/unit:test_see1691_risk_scope",
    "//tests/unit:test_see1717_gut_diagnostics",
    "//tests/unit:test_see1728_a_drop_agree",
    "//tests/unit:test_see1728_g_landings",
    "//tests/unit:test_see1728_g_landings2",
    "//tests/unit:test_see1738_hang_real_forms",
    "//tests/unit:test_see1738_wait_samples_real_forms",
    "//tests/unit:test_see1738_worker_leg_error_isolation",
    "//tests/unit:test_see1753_map_parallel_switch",
    "//tests/unit:test_see1754_plan_only_eta",
    "//tests/unit:test_see1756_system_entries",
    "//tests/unit:test_see1769_attribution_causal_requires",
    "//tests/unit:test_see1769_convert_error_class",
    "//tests/unit:test_see1769_empty_scan",
    "//tests/unit:test_see1769_equivalence_ledger_setup_error",
    "//tests/unit:test_see1769_exclude_paths",
    "//tests/unit:test_see1769_gd2py_gut_compat",
    "//tests/unit:test_see1769_gherkin_compile_selectors",
    "//tests/unit:test_see1769_gut_launch_error",
    "//tests/unit:test_see1769_parity_closure",
    "//tests/unit:test_see1769_risk_core_tests",
    "//tests/unit:test_see1769_scope_failure_envelope",
    "//tests/unit:test_see1772_cli_split_pins",
    "//tests/unit:test_see1773_run_switches",
    "//tests/unit:test_see1796_dryrun_and_disclosure",
    "//tests/unit:test_see1796_entry_caps",
    "//tests/unit:test_see1802_2b_perf_entry",
    "//tests/unit:test_see1802_2b_rework",
    "//tests/unit:test_see1803_cli_window_budget",
    "//tests/unit:test_see1811_spec23_perf",
    "//tests/unit:test_single_mutation_see1420",
    "//tests/unit:test_spec016_reporting_1321",
    "//tests/unit:test_spec059_final_review_fr_see1659",
    "//tests/unit:test_w3a_hardener_see1546",
    "//tests/unit:test_wp1b_hardener_see1546",
    "//tests/unit:test_zero_ref_shortcut_see1571",
]

KOL_TARGET_LABELS = [
    "//tests/bdd:test_see1288_fork_cli",
    "//tests/bdd:test_see1546_wp1a_kol",
    "//tests/unit:test_complexity_wp1a_see1546",
    "//tests/unit:test_risk_see1546",
]


def _matches(label, names):
    return label in names or ("//" + label.split("//", 1)[-1]) in names


# 其余按目标精确补的 data（读自己仓库树内文件的测试：不挂全树，逐个列）。
EXTRA_DATA_BY_LABEL = {
    # 读 tests/bdd/test_*.py 源码做迁移契约断言
    "//tests/bdd:test_migration_contract": ["//tests/bdd:py_tree"],
    # 读 tests/fixtures/complex.gd
    "//tests/unit:test_complexity": ["//tests/fixtures:data_tree"],
    "//tests/unit:test_cli": ["//tests/fixtures:data_tree"],
    "//tests/unit:test_cli_hierarchy_see1583": ["//tests/fixtures:data_tree"],
    # 读 tests/fixtures/see1769/gut/*.gd
    "//tests/unit:test_see1769_gd2py_gut_compat": ["//tests/fixtures:data_tree"],
    # 读 tests/fixtures/see1550_forms（worker channel 路由判定）
    "//tests/unit:test_see1550_worker_channel": ["//tests/fixtures:data_tree"],
    "//tests/unit:test_see1550_channel_router": ["//tests/fixtures:data_tree"],
    # 读 benchmarks/bench_ab_see1550.py / bench_worker_channel.py（benchmarks
    # 是独立 package，glob 不跨界，直接引其 py_binary 目标进 runfiles）
    "//tests/unit:test_see1564_bench_fixes": [
        "//benchmarks:bench_ab_see1550",
        "//benchmarks:bench_worker_channel",
    ],
    # importlib.import_module("tests.unit.test_btidy_char_run_measurement")
    "//tests/unit:test_see1728_g_r7r8r9": [
        "//tests/unit:test_btidy_char_run_measurement.py",
    ],
    "//tests/unit:test_see1773_ledger_scopes": [
        "//tests/unit:test_btidy_char_run_measurement.py",
    ],
    "//tests/unit:test_see1811_spec23_perf": [
        "//tests/unit:test_btidy_char_run_measurement.py",
    ],
}

# 动态 import 的模块的依赖声明（importlib.import_module("...")）
EXTRA_DEPS_BY_LABEL = {
    "//tests/unit:test_see1726_replay_toolchain_align": [
        "//tests/support:r6_replay_flow",
    ],
}


def _extra_for(label, table):
    hit = table.get(label)
    if hit == None:
        hit = table.get("//" + label.split("//", 1)[-1])
    return hit if hit != None else []


def pytest_test(
        name,
        data = None,
        tags = None,
        env = None,
        deps = None,
        imports = None,
        **kwargs):
    """gqt 测试目标统一入口（map_kind 目标，薄封装）。"""
    if data == None:
        data = []
    if tags == None:
        tags = []
    if env == None:
        env = {}
    if deps == None:
        deps = []
    if imports == None:
        imports = ["../.."]
    label = str(native.package_relative_label(":" + name))
    is_kol = _matches(label, KOL_TARGET_LABELS)
    is_real_only = _matches(label, REAL_GODOT_ONLY_LABELS)
    is_cli_subproc = _matches(label, CLI_SUBPROC_TEST_LABELS)
    is_scantest = _matches(label, SCAN_TEST_LABELS)
    is_bdd_pkg = native.package_name() == "tests/bdd"
    full_tags = list(tags) + ["fast"]
    if is_kol:
        full_tags = full_tags + ["local", "no-cache", "no-remote-exec", "external"]
    if is_real_only:
        full_tags = [x for x in full_tags if x != "fast"] + ["real_godot", "manual"]
    full_data = list(data) + ["//:gqt_pyproject"]
    if is_bdd_pkg:
        full_data = full_data + ["//:gqt_features"]
    if is_cli_subproc:
        # P-2：纯子进程调 gqt 的目标把 py_binary 放 data（语义如实：不是
        # 测试自身的 Python import deps），其 runfiles 带上完整 CLI 树。
        full_data = full_data + ["//tools/gates:gqt_cli"]
    if is_scantest:
        full_data = full_data + [
            "//:gqt_all_py_tree",
            "//:gqt_repo_data_tree",
            "//:gqt_features",
            "//:github_tree",
        ]
    full_data = full_data + _extra_for(label, EXTRA_DATA_BY_LABEL)
    if is_kol:
        full_data = full_data + [
            "//:third_party/kol-232a1580.tar.gz",
            "//:third_party/kol-fork-cli-tree.tar.gz",
        ]
    _official_pytest_test(
        name = name,
        args = ["-p", "no:randomly"] + list(kwargs.pop("args", [])),
        data = full_data,
        deps = depset(list(deps) + [
            "//src/godot_qa_toolkit:__init__",
            "@pypi//pytest_timeout",
        ] + _extra_for(label, EXTRA_DEPS_BY_LABEL)).to_list(),
        imports = imports,
        tags = full_tags,
        env = dict(env, **{
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }),
        **kwargs
    )
