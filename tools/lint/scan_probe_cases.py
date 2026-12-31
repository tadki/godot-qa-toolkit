"""§SPEC-047 逐目标对照实验探针用例表与纯判定（共享单源模块，无外部副作用）。

供全量核验脚本（``tests/integration/check_see1825_scan_input_decls.py``）与
沙箱单测（``tests/unit/test_see1825_scan_decl_guard.py``）共同加载。
探针里的敏感标记串用拼接构造，避免模块自身被文本扫描门误伤。
"""

from __future__ import annotations

FORBIDDEN_FILES = frozenset({
    "tests/test_count_baseline_see1819.txt", "tools/lint/see1819_cap.py",
    "tools/lint/see1819_cap_rule.py", "tests/unit/test_conftest_dependency_lint.py",
    "tests/unit/seam_baseline_see1773.json", "tests/conftest.py", "conftest.py",
})

PROBE_ROWS = [
    ("//:requirements_test", "append", "requirements.in", "NEW_PKG", ""),
    ("//:ruff_f821_test", "append", "src/godot_qa_toolkit/runplan/policy.py", "F821", ""),
    ("//:import_gate_test", "append", "src/godot_qa_toolkit/fsprobe.py", "SYNTAX", ""),
    ("//:complexity_gate_test", "complex_gd", "tests/fixtures/complex.gd", "", ""),
    ("//:kol_targets_manifest_test", "append", "bazel/kol_targets_see1819.txt", "//tests/unit:test_doctor\n", ""),
    ("//:gazelle_test", "new", "src/godot_qa_toolkit/zz_d014_gaz_new.py", "import json\n", ""),
    ("//:gazelle_python_manifest_test", "replace", "gazelle_python.yaml",
     "    colorama: colorama", "    colorama: zz_d014_wrong_module"),
    ("//tests/unit:test_atomization_lint_s8_see1704", "new",
     "src/godot_qa_toolkit/measurement/zz_d014_s8.py",
     "import subprocess\ndef _zz():\n    return subprocess.Popen(['godot'])\n", ""),
    ("//tests/unit:test_atomization_lint_seam_see1773", "new", "tests/unit/zz_d014_e4b.py",
     "from tests.integration import check_see1594_shape\n", ""),
    ("//tests/unit:test_atomization_lint_see1658", "append", "tests/unit/test_parser.py", "S6_PATH", ""),
    ("//tests/unit:test_atomization_lint_see1771", "new",
     "src/godot_qa_toolkit/mutation/zz_d014_d3.py",
     "from godot_qa_toolkit.measurement import orchestrator\n", ""),
    ("//tests/unit:test_atomization_lint_see1772", "new", "src/godot_qa_toolkit/measurement/zz_d014_l3.py",
     "PAD_L3", ""),
    ("//tests/unit:test_atomization_lint_see1773", "new", "src/godot_qa_toolkit/mutation/zz_d014_e1.py",
     "ENV1", ""),
    ("//tests/unit:test_atomization_lint_see1796", "new", "src/godot_qa_toolkit/mutation/zz_d014_p1.py",
     "P1M", ""),
    ("//tests/unit:test_conftest_dependency_lint", "append", "src/godot_qa_toolkit/gutexec/perf.py",
     "CLOSURE", ""),
    ("//tests/unit:test_ci_workflow_contract", "replace", "pyproject.toml",
     '"ruff==0.17.7",', '"ruff==0.17.6",'),
    ("//tests/unit:test_doctor", "append", "scripts/install.sh", "if then\n", ""),
    ("//tests/unit:test_mechanism_audit_see1587", "append",
     "src/godot_qa_toolkit/measurement/increment_runner.py", "BUILD_FRESH", ""),
    ("//tests/unit:test_c3r6_fakekill_see1631", "replace",
     "tests/unit/recordings/c3r6/template.json", '"role": "template"', '"role": "bad_role_probe"'),
    ("//tests/unit:test_c3r6_replay_rerecord_see1695", "replace",
     "tests/unit/recordings/c3r6/template.json", '"role": "template"', '"role": "bad_role_probe"'),
    ("//tests/unit:test_mutation_eta_queue_see1754", "append",
     "tests/unit/fixtures/eta_timelines_see1754.json", "BAD_JSON", ""),
    ("//tests/unit:test_mutation_eta_see1754", "append",
     "tests/unit/fixtures/eta_holdout_see1736.json", "BAD_JSON", ""),
    ("//tests/unit:test_see1813_normalize_linear", "append",
     "tests/unit/recordings/c3r6/template.json", "BAD_JSON", ""),
    ("//tests/unit:test_see1813_replay_ledger_realign", "append",
     "tests/unit/recordings/c3r6/template.json", "BAD_JSON", ""),
    ("//tests/unit:test_see1594_shape_scan", "append", "tests/integration/check_see1594_shape.py", "RAISE", ""),
    ("//tests/unit:test_see1594_governance_scan", "append",
     "tests/integration/check_see1594_governance.py", "RAISE", ""),
    ("//tests/unit:test_see1594_s5_flags_semantics", "append",
     "tests/integration/run_see1594_mapping_perf.py", "RAISE", ""),
    ("//tests/unit:test_see1594_s81_progress", "append",
     "tests/unit/test_see1594_s63_lazy_baseline.py", "RAISE", ""),
    ("//tests/unit:test_qa_fix_d1d3_see1587", "append",
     "tests/integration/run_see1587_line_benchmark.py", "RAISE", ""),
    ("//tests/unit:test_see1619_gherkin_perf", "append",
     "tests/integration/run_see1619_gherkin_perf.py", "RAISE", ""),
    ("//tests/unit:test_see1654_structure_pin", "append",
     "tests/integration/check_see1654_structure.py", "RAISE", ""),
    ("//tests/unit:test_see1659_hardener_pins", "append",
     "tests/integration/check_see1659_renew_pin.py", "RAISE", ""),
    ("//tests/unit:test_see1564_bench_fixes", "append", "benchmarks/bench_ab_see1550.py", "RAISE", ""),
    ("//tests/unit:test_see1594_governance_semantics_gate", "append",
     "src/godot_qa_toolkit/fsprobe.py", "REUSE_FLAG", ""),
    ("//tests/unit:test_see1706_facade_removed", "new", "src/godot_qa_toolkit/mutation/inject.py",
     "# probe\n", ""),
    ("//tests/unit:test_see1720_wait_caps_sites", "append",
     "src/godot_qa_toolkit/gherkin/addon.py", "\n# GlobalGodotGate(probe_missing_cap=1)\n", ""),
    ("//tests/unit:test_see1756_bump_disclosure", "replace", "docs/runbook/mutation.md",
     "full rerun", "single pass probe"),
    ("//tests/unit:test_see1769_gd2py_gut_compat", "append",
     "tests/fixtures/see1769/gut/error_tracker_sample.gd", "GD_BAD_SYN", ""),
    ("//tests/unit:test_see1726_version", "replace", "pyproject.toml",
     'version = "0.4.5"', 'version = "0.4.5_probe"'),
    ("//tests/unit:test_see1771_scc_guard", "cyc_new", "", "", ""),
    ("//tests/unit:test_see1772_cli_split_pins", "append", "src/godot_qa_toolkit/cli.py",
     "zz_d014_top_assign = 1\n", ""),
    ("//tests/unit:test_see1594_digest_parity", "new", "src/godot_qa_toolkit/measurement/zz_d014_dig.py",
     "import hashlib\ndef _h(s):\n    return hashlib.sha256(s.encode()).hexdigest()\n", ""),
    ("//tests/unit:test_see1594_derived_cache_identity", "append",
     "src/godot_qa_toolkit/fsprobe.py", "CACHE_FN", ""),
    ("//tests/unit:test_see1623_qa_cli_subprocess", "new",
     "src/godot_qa_toolkit/measurement/zz_d014_firstimp.py", "RAISE_TOP", ""),
    ("//tests/unit:test_low_fixes_see1405", "append", "src/godot_qa_toolkit/fsprobe.py", "LOW_TOK", ""),
    ("//tests/unit:test_cli_semantic_cleanup_see1583", "append",
     "src/godot_qa_toolkit/fsprobe.py", "OLD_HDR", ""),
    ("//tests/unit:test_see1594_semantic_retirement", "append",
     "src/godot_qa_toolkit/fsprobe.py", "SCHEMA_V1", ""),
    ("//tests/unit:test_see1728_g_common_entry", "append",
     "src/godot_qa_toolkit/fsprobe.py", "ENG_FN", ""),
    ("//tests/unit:test_prb_hardener_see1546", "append", "src/godot_qa_toolkit/registry/__init__.py",
     "PRB_IMP", ""),
    ("//tests/unit:test_risk_hardener_see1546", "append", "src/godot_qa_toolkit/risk/__init__.py",
     "RISK_IMP", ""),
    ("//tests/unit:test_runplan_policy_guards", "new", "src/godot_qa_toolkit/runplan/zz_d014_pol.py",
     "from godot_qa_toolkit.mutation import runner\n", ""),
    ("//tests/unit:test_see1825_base_report_check", "replace",
     "tests/integration/check_see1825_base_report.py", "pr > 0", "pr >= 0"),
    ("//tests/bdd:test_migration_contract", "replace", "tests/bdd/test_see1405_gdself.py",
     "scenarios(", "scenarios_renamed_probe("),
    ('//tests/unit:test_cli', 'append', 'tests/fixtures/complex.gd', 'GD_BAD_SYN', ''),
    ('//tests/unit:test_cli_hierarchy_see1583', 'append', 'tests/fixtures/complex.gd', 'GD_BAD_SYN', ''),
    ('//tests/unit:test_complexity', 'append', 'tests/fixtures/complex.gd', 'GD_BAD_SYN', ''),
    ('//tests/unit:test_see1550_channel_router', 'delete', 'tests/fixtures/see1550_forms/project.godot', '', ''),
    ('//tests/unit:test_see1550_worker_channel', 'delete', 'tests/fixtures/see1550_forms/project.godot', '', ''),
    ('//tests/unit:test_see1594_crap_parity', 'append', 'src/godot_qa_toolkit/fsprobe.py', 'CRAP_DEF_MARK', ''),
    ('//tests/unit:test_see1825_tree_sentinel_guard', 'append', 'tests/support/lint_tree_guard.py', 'RAISE_TOP', ''),
    ('//tests/unit:test_see1825_scan_decl_guard', 'append', 'bazel/test_tables.bzl', 'SCAN_LIST_ADD', ''),
    ('//tests/unit:test_see1825_no_hand_input_registry', 'append', 'bazel/test_tables.bzl', 'SCAN_LIST_ADD', ''),
    ('//:scan_inputs_declared_test', 'append', 'tests/unit/test_complexity.py', 'AUDIT_VIOLATE', ''),
    ('//tests/unit:test_see1728_g_r7r8r9', 'append', 'tests/unit/test_btidy_char_run_measurement.py', 'SYNTAX', ''),
    ('//tests/unit:test_see1773_ledger_scopes', 'append', 'tests/unit/test_btidy_char_run_measurement.py', 'SYNTAX', ''),
    ('//tests/unit:test_see1811_spec23_perf', 'append', 'tests/unit/test_btidy_char_run_measurement.py', 'SYNTAX', ''),
    ('//tests/unit:test_see1825_real_godot_lane_consistency', 'replace', 'bazel/defs.bzl', '+ ["real_godot"]', '+ ["zz_probe_tag"]'),
    ("//tests/unit:test_see1825_pin_registration_validity", "replace",
     "tools/lint/see1825_pin_audit.py", "len(r) < 12", "len(r) < 2"),
    ("//tests/unit:test_see1825_gazelle_scope_census", "replace",
     "bazel/defs.bzl", '"//tests/unit:test_risk_see1546"', '"//tests/unit:test_risk_see1546_probe"'),
    ("//:gazelle_out_of_scope_lint_test", "append", "tests/unit/test_complexity.py", "AUDIT_VIOLATE", ""),
    # §SPEC-072④ 新增探针（表内目标标签唯一，其余两类反例已入根门自测
    # synthetic_audit_selftest r5/r6/r7）：审计器损坏 → 盲区判别测试导入即红
    ("//tests/unit:test_see1825_scan_audit_blind_spots", "append",
     "tools/lint/scan_input_decl_audit.py", "SYNTAX_D014_PROBE", ""),
]


def probe_ops(row: tuple, tok: str) -> list[dict]:
    label, mode, rel, a1, _ = row
    if a1 == "RAISE":
        if rel.rsplit("/", 1)[-1].startswith("test_"):
            fu = "from __future__ import annotations\n"
            return [{"op": "replace", "rel": rel, "old": fu,
                     "new": fu + f"\nraise RuntimeError('probe_{tok}')\n"}]
        guard = 'if __name__ == "__main__":'
        # 插在主守卫前，避免脚本尾部 sys.exit(main()) 提前退出跳过末尾追加行
        return [{"op": "replace", "rel": rel, "old": guard,
                 "new": f"raise RuntimeError('probe_{tok}')\n" + guard}]
    if mode == "cyc_new":
        return [
            {"op": "new", "rel": "src/godot_qa_toolkit/mutation/zz_d014_cyc_a.py",
             "text": "from godot_qa_toolkit.measurement.zz_d014_cyc_b import B\nA = 1\n"},
            {"op": "new", "rel": "src/godot_qa_toolkit/measurement/zz_d014_cyc_b.py",
             "text": "from godot_qa_toolkit.mutation.zz_d014_cyc_a import A\nB = 2\n"}]
    if mode == "delete":
        return [{"op": "delete", "rel": rel, "text": ""}]
    special = {
        "NEW_PKG": f"\nzz-d014-pkg-{tok}==0.0.1\n",
        "F821": f"\nzz_ruff_{tok} = zz_undefined_f821_{tok}\n",
        "SYNTAX": f"\ndef _zz_syn_{tok}(:\n",
        "S6_PATH": f"\n# {'/' + 'home' + '/' + 'jerry'} {tok}\n",
        "PAD_L3": "".join(f"# pad {i}\n" for i in range(815)),
        "ENV1": f"import os\nos.environ['GQT_ZZ_{tok.upper()}'] = '1'\n",
        "P1M": 'TXT = "/proc/' + 'meminfo"\n',
        "CLOSURE": f"\nfrom godot_qa_toolkit import cli  # {tok}\n",
        "BUILD_FRESH": f"\n# {'_build' + '_fresh'} {tok}\n",
        "BAD_JSON": f"\nZZ_BAD_JSON_{tok}\n",
        "RAISE": f"\nraise RuntimeError('probe_{tok}')\n",
        "RAISE_TOP": f"raise RuntimeError('top {tok}')\n",
        "GD_BAD_SYN": "\nfunc zz_d014_bad_syn(x:\n",
        "CRAP_DEF_MARK": "\n# def crap_line_score( probe\n",
        "SCAN_LIST_ADD": '\nSCAN_TEST_LABELS = ["//tests/unit:test_x"]\n',
        "AUDIT_VIOLATE": "\nfrom pathlib import Path\n_zz_extra_src_scan = list(Path('src').rglob('*.py'))\n",
        "gd_min_script": "extends RefCounted\n",
        "REUSE_FLAG": f"\n# {'--reuse' + '-coverage'} {tok}\n",
        "CACHE_FN": f"\n# {'load_reusable' + '_coverage'} {tok}\n",
        "LOW_TOK": f"\n# {'_target' + '_identities'} {tok}\n",
        "OLD_HDR": f"\n# {'gqt accept ' + 'compile'} {tok}\n",
        "SCHEMA_V1": f"\n# {'see1420-' + 'coverage/1'} {tok}\n",
        "ENG_FN": f"\n# {'engine_blocks' + '_from_stdout'} {tok}\n",
        "VER_PIN": f"\n# {'0.' + '4.4'} {tok}\n",
        "PRB_IMP": f"\ndef _zzp_{tok}():\n    from ..coverage.runner import _zz_{tok}\n",
        "RISK_IMP": f"\ndef _zzr_{tok}():\n    from ..coverage.runner import _node_line\n",
    }
    if mode == "complex_gd":
        body = ("\n\nfunc zz_cplx_probe(x):\n\tvar t = 0\n"
                + "".join(f"\tif x == {k}:\n\t\tt += 1\n" for k in range(16)) + "\treturn t\n")
        return [{"op": "append", "rel": rel, "text": body}]
    if mode == "replace":
        return [{"op": "replace", "rel": rel, "old": a1, "new": row[4]}]
    if mode == "new":
        return [{"op": "new", "rel": rel, "text": special.get(a1, a1)}]
    return [{"op": "append", "rel": rel, "text": special.get(a1, a1)}]


def eval_red_probe(bazel_rc: int, out_text: str, out_label: str,
                   mtime_before: int | None, mtime_after: int | None,
                   log_exists_after: bool) -> dict:
    """判一次「造违规后的 bazel test」是否满足「真执行且失败变红」。"""
    reasons = []
    line = None
    for ln in out_text.splitlines():
        s = ln.strip()
        if s.startswith(out_label + " ") and ("PASSED" in s or "FAILED" in s or "NO STATUS" in s):
            line = s
            break
    if line is None:
        return {"ok": False, "is_failed": False, "is_cached": False, "mtime_advanced": False,
                "reasons": ["no_test_result_line (bazel 构建/分析错误不算测试实跑变红)"], "line": None}
    is_failed = "FAILED" in line
    is_cached = "cached" in line.lower() or "remote cache hit" in line.lower()
    mtime_adv = bool(log_exists_after and (mtime_before is None or mtime_after > mtime_before))
    if bazel_rc == 0 or not is_failed:
        reasons.append(f"not_red (bazel_rc={bazel_rc}, line={line})")
    if is_cached:
        reasons.append(f"cached_result_not_allowed ({line})")
    if not mtime_adv:
        reasons.append(f"test_log_mtime_not_advanced (before={mtime_before}, after={mtime_after})")
    return {"ok": not reasons, "is_failed": is_failed, "is_cached": is_cached,
            "mtime_advanced": mtime_adv, "reasons": reasons, "line": line}


def pure_negative_selftest() -> dict:
    l = "//tests/unit:test_demo"
    fresh_fail = f"{l} FAILED in 1.2s"
    cached_fail = f"{l} (cached) FAILED in 0.1s"
    pass_line = f"{l} PASSED in 1.0s"
    checks = [
        ("passing_after_violation_rejected", not eval_red_probe(0, pass_line, l, 100, 200, True)["ok"]),
        ("cached_failed_rejected", not eval_red_probe(1, cached_fail, l, 100, 200, True)["ok"]),
        ("unchanged_log_mtime_rejected", not eval_red_probe(1, fresh_fail, l, 100, 100, True)["ok"]),
        ("fresh_noncached_failed_accepted", eval_red_probe(1, fresh_fail, l, 100, 200, True)["ok"]),
        ("analysis_error_without_test_line_rejected",
         not eval_red_probe(1, "ERROR: No test targets were found", l, 100, 200, False)["ok"]),
    ]
    return {"ok": all(v for _, v in checks), "cases": {k: v for k, v in checks}}
