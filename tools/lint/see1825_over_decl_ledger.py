"""
§SPEC-072③ 过声明保留台账（机器生成）。键=target 标签，值=允许保留的过声明类别；理由见 REASONS。
"""

OVER_ALLOWANCES = {
    "//tests/bdd:test_see1550_forms": [
        "tests_all"
    ],
    "//tests/integration:test_see1691_mutation_e2e": [
        "tests_all"
    ],
    "//tests/real:test_c3_integration_see1631_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r23_same_name_increment_see1648_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r24_identity_lanes_see1651_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r25_return_items_see1651_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r26_return_items_see1651_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r6_fakekill_see1631_real": [
        "tests_all"
    ],
    "//tests/real:test_c3r6_replay_rerecord_see1695_real": [
        "src_all",
        "tests_all"
    ],
    "//tests/real:test_see1654_gherkin_leg_success_pin_real": [
        "tests_all"
    ],
    "//tests/real:test_see1654_mutation_hardening_pin_real": [
        "tests_all"
    ],
    "//tests/unit:test_atomization_lint_seam_see1773": [
        "benchmarks_all",
        "src_all"
    ],
    "//tests/unit:test_atomization_lint_see1658": [
        "features_all",
        "tools_all"
    ],
    "//tests/unit:test_c3r21_d2_same_basename_build_see1645": [
        "tests_all"
    ],
    "//tests/unit:test_c3r6_fakekill_see1631": [
        "tests_all"
    ],
    "//tests/unit:test_c3r6_replay_rerecord_see1695": [
        "tests_all"
    ],
    "//tests/unit:test_cli": [
        "tests_all"
    ],
    "//tests/unit:test_cli_hierarchy_see1583": [
        "tests_all"
    ],
    "//tests/unit:test_doctor": [
        "scripts_all"
    ],
    "//tests/unit:test_prb_hardener_see1546": [
        "src_all"
    ],
    "//tests/unit:test_risk_hardener_see1546": [
        "src_all"
    ],
    "//tests/unit:test_runplan_policy_guards": [
        "src_all"
    ],
    "//tests/unit:test_see1550_channel_router": [
        "tests_all"
    ],
    "//tests/unit:test_see1550_worker_battery": [
        "tests_all"
    ],
    "//tests/unit:test_see1550_worker_channel": [
        "tests_all"
    ],
    "//tests/unit:test_see1564_bench_fixes": [
        "benchmarks_all"
    ],
    "//tests/unit:test_see1594_governance_scan": [
        "docs_all",
        "scripts_all"
    ],
    "//tests/unit:test_see1594_governance_semantics_gate": [
        ".github_all",
        "docs_all",
        "scripts_all",
        "src_all"
    ],
    "//tests/unit:test_see1594_semantic_retirement": [
        "src_all"
    ],
    "//tests/unit:test_see1606_p2r1_d2_battery": [
        "tests_all"
    ],
    "//tests/unit:test_see1623_qa_cli_subprocess": [
        "src_all"
    ],
    "//tests/unit:test_see1654_structure_pin": [
        "src_all"
    ],
    "//tests/unit:test_see1659_hardener_pins": [
        "src_all"
    ],
    "//tests/unit:test_see1706_facade_removed": [
        "benchmarks_all"
    ],
    "//tests/unit:test_see1728_g_r7r8r9": [
        "tests_all"
    ],
    "//tests/unit:test_see1756_baseline_dirty_real": [
        "tests_all"
    ],
    "//tests/unit:test_see1773_ledger_scopes": [
        "tests_all"
    ],
    "//tests/unit:test_see1811_spec23_perf": [
        "tests_all"
    ],
    "//tests/unit:test_see1813_replay_ledger_realign": [
        "tests_all"
    ],
    "//tests/unit:test_see1825_gazelle_scope_census": [
        "tests_all",
        "tools_all"
    ],
    "//tests/unit:test_see1825_no_hand_input_registry": [
        "tests_all",
        "tools_all"
    ],
    "//tests/unit:test_see1825_pin_registration_validity": [
        "tests_all"
    ],
    "//tests/unit:test_see1825_scan_decl_guard": [
        "tests_all",
        "tools_all"
    ]
}

REASONS = {
    "//tests/bdd:test_see1550_forms": "BDD 端到端目标经 CLI 在真树动态构面，静态访客不可见；保留（§SPEC-072③）",
    "//tests/integration:test_see1691_mutation_e2e": "端到端目标经 CLI 在真树动态构面；保留（§SPEC-072③）",
    "//tests/real:test_c3_integration_see1631_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r23_same_name_increment_see1648_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r24_identity_lanes_see1651_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r25_return_items_see1651_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r26_return_items_see1651_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r6_fakekill_see1631_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_c3r6_replay_rerecord_see1695_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_see1654_gherkin_leg_success_pin_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/real:test_see1654_mutation_hardening_pin_real": "真机目标经 gqt CLI 在真树动态构面（夹具树/脚本树），静态 AST 访客不可见；保留宽声明（§SPEC-072③ 台账登记）",
    "//tests/unit:test_atomization_lint_seam_see1773": "lint 规则真树哨兵扫描跨 benchmarks/src/features 钉面；保留（§SPEC-072③）",
    "//tests/unit:test_atomization_lint_see1658": "lint 规则真树哨兵扫描跨 features 钉面；S1 子进程收集 tests 全树时需导入 tools/lint 模块族（静态 AST 不计）；保留（§SPEC-072③）",
    "//tests/unit:test_c3r21_d2_same_basename_build_see1645": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_c3r6_fakekill_see1631": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_c3r6_replay_rerecord_see1695": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_cli": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_cli_hierarchy_see1583": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_doctor": "doctor CLI 子进程动态扫 scripts 真树；保留（§SPEC-072③）",
    "//tests/unit:test_prb_hardener_see1546": "CLI 集成子进程动态读 src 真树；保留（§SPEC-072③）",
    "//tests/unit:test_risk_hardener_see1546": "CLI 集成子进程动态读 src 真树；保留（§SPEC-072③）",
    "//tests/unit:test_runplan_policy_guards": "CLI 集成子进程动态读 src 真树；保留（§SPEC-072③）",
    "//tests/unit:test_see1550_channel_router": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1550_worker_battery": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1550_worker_channel": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1564_bench_fixes": "benchmarks 钉面树扫描；保留（§SPEC-072③）",
    "//tests/unit:test_see1594_governance_scan": "经子进程 checker 动态扫 docs/scripts/.github 真树，静态访客不可见；保留（§SPEC-072③）",
    "//tests/unit:test_see1594_governance_semantics_gate": "经子进程 checker 动态扫 docs/scripts/.github 真树，静态访客不可见；保留（§SPEC-072③）",
    "//tests/unit:test_see1594_semantic_retirement": "语义退役扫描经 checker 动态读 src 真树；保留（§SPEC-072③）",
    "//tests/unit:test_see1606_p2r1_d2_battery": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1623_qa_cli_subprocess": "qa CLI 子进程动态读 src 真树；保留（§SPEC-072③）",
    "//tests/unit:test_see1654_structure_pin": "结构钉跨 src/tests 钉面树，声明按钉面全集；保留（§SPEC-072③）",
    "//tests/unit:test_see1659_hardener_pins": "结构钉跨 src/tests 钉面树；保留（§SPEC-072③）",
    "//tests/unit:test_see1706_facade_removed": "退役面钉跨 benchmarks/tests 钉面树；保留（§SPEC-072③）",
    "//tests/unit:test_see1728_g_r7r8r9": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1756_baseline_dirty_real": "真机路径动态构面；保留（§SPEC-072③）",
    "//tests/unit:test_see1773_ledger_scopes": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1811_spec23_perf": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1813_replay_ledger_realign": "历史 include_dep 声明宽于本次静态可见读面；无动态读证据，保留登记、收窄留待逐目标核验（§SPEC-072③）",
    "//tests/unit:test_see1825_gazelle_scope_census": "runfiles 内 spec 加载 tools/lint 兄弟模块并扫全仓结构，静态 AST 不计 spec 加载面；保留（§SPEC-072③）",
    "//tests/unit:test_see1825_no_hand_input_registry": "runfiles 内 spec 加载 tools/lint 模块族，静态 AST 不计；保留（§SPEC-072③）",
    "//tests/unit:test_see1825_pin_registration_validity": "spec 加载 tools/lint 模块族与钉面清单，静态 AST 不计；保留（§SPEC-072③）",
    "//tests/unit:test_see1825_scan_decl_guard": "spec 加载 tools/lint 模块族与台账生成器，静态 AST 不计；保留（§SPEC-072③）"
}
