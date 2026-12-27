"""Unified CLI for godot-qa-toolkit (SEE-1268 M1; SEE-1583 hierarchy).

Every subcommand emits the unified JSON contract:
    {"tool": ..., "ok": bool, "summary": {...}, "failures": [...]}

Exit code is 0 on ok, 1 on any failure — the machine verdict consumers rely on.
SEE-1583 groups the surface into four top-level entries — `gherkin`,
`mutation`, `measure` (all measurement/scoring/diagnostics faces) and
`doctor`. Old top-level entries are gone without aliases or deprecation
shims: unknown names exit 2 via argparse. SEE-1624 D-n3：旧 acceptance
前缀 flags 全量改 `--gherkin-*`，旧 CLI 别名不恢复，旧 flag exit 2。"""

from __future__ import annotations

import argparse
import json  # noqa: F401 — 既有属性面：测试经 cli.json 取解析器（拆分前顶层 import）
import os
import sys

from godot_qa_toolkit.doctor import cmd_doctor
from godot_qa_toolkit.grammar_override import GrammarDriftError
from godot_qa_toolkit.gutrun import cmd_gut_run, gutrun_jobs_type
# complexity/coverage/mutation are imported lazily inside their cmd_* handlers:
# they pull in gdtoolkit, so a gdtoolkit-less environment (e.g. a minimal CI
# runner) must still start the CLI (§SPEC-114, SEE-1367).



# ── SEE-1772 §SPEC-001 拆分再导出面：域 handler 与共享契约符号在本
# 命名空间按名可见——main/build_parser 经本模块全局读取 cmd_*（patch
# cli.cmd_* 仍生效），既有测试对 cli 符号的直接调用/导入面不变。patch
# 点已迁至各定义模块（patch 定义模块命名空间）。
from godot_qa_toolkit.cli_envelope import (  # noqa: F401 — 再导出（patch 缝在 cli_envelope）
    _emit, _emit_godot_unavailable, _error_envelope, _usage_exit, emit_error,
    read_json_document, write_json_report,
)
from godot_qa_toolkit.cli_preflight import (  # noqa: F401 — 再导出（patch 缝在 cli_preflight）
    _apply_godot_bin_or_contract, _bootstrap_import_or_contract, _godot_bin_ready, _resolve_project_root_or_contract,
)
from godot_qa_toolkit.cli_mutation_targets import (  # noqa: F401 — 再导出
    MutationTargetsUnavailable, _FILE_LINES_RE, _dry_run_no_targets_plan,
    _git_diff_changed_names, _git_diff_targets, _mutation_target_hint,
    _normalize_mutation_targets, _scope_universe_or_fail,
)
from godot_qa_toolkit.cli_gherkin import (  # noqa: F401 — 再导出
    _gherkin_compile, _gherkin_domain_precheck,
    _gherkin_import_cache_gate, cmd_gherkin,
)
from godot_qa_toolkit.cli_mutation import (  # noqa: F401 — 再导出
    _MUTATION_PREPARE_OUTCOMES, _map_source_prepare_early,
    _mapping_face_gate,
    _mutation_entry_gates, _mutation_failure_envelope,
    _mutation_intolerant_disclosure, _mutation_numeric_arg_error,
    _mutation_single_target_check, _p1_gate_continues, _p1_gate_notice,
    _p1_map_source_auto, _p1_prepare_gate, _plan_gate_mutation,
    _plan_only_baseline_health, _prepare_map_fresh, _prepare_mapping_face,
    _project_last_outcome, _project_mutation_parallelism,
    _selection_error_payload, cmd_mutation,
)
from godot_qa_toolkit.cli_mutation_run import (  # noqa: F401 — 再导出
    _baseline_break_config, _dispatch_mutation, _kill_bail_flag,
    _parsed_select_lines, _reuse_coverage_flag, _warn_mutation_timeout,
)
from godot_qa_toolkit.cli_measure_risk import (  # noqa: F401 — 再导出
    _load_performance_input, _measure_risk_map_warmup, _risk_core_tests_error,
    _risk_gen_error_gate, _risk_map_warmup, _risk_report_persist,
    _risk_target_paths, _risk_targets_outside_map_universe,
    _risk_universe_precheck, cmd_measure_risk,
)
from godot_qa_toolkit.cli_measure_static import (  # noqa: F401 — 再导出
    cmd_measure_arch, cmd_measure_complexity, cmd_measure_parity,
    cmd_measure_registry_diff, cmd_measure_scope,
)
from godot_qa_toolkit.cli_measure_coverage import (  # noqa: F401 — 再导出
    _lark_unexpected_input, cmd_measure_coverage,
)
from godot_qa_toolkit.cli_measure_map import (  # noqa: F401 — 再导出
    _map_update_invalid_payload, _map_update_success_summary,
    _project_map_parallelism, cmd_measure_map_update,
)
from godot_qa_toolkit.cli_measure_run import (  # noqa: F401 — 再导出
    _acceptance_paused_single_arm, _all_arms_valid, _attribution_args,
    _attribution_usable, _diagnose_gate, _diagnose_summary,
    _disclose_dual_arm_unmeasurable, _dual_arm_uncertified,
    _gd_targets_under_roots,
    _load_baseline_failures, _load_run_recipe, _measure_causal_arg_error,
    _measure_run_inputs, _measure_run_launch_ready, _measure_run_summary,
    _measure_run_targets, _measure_timeout_arg_error,
    _run_measurement_or_emit, _write_measurement_report, cmd_measure_diagnose,
    cmd_measure_run, cmd_measure_suite, union_certified,
)


def _add_godot_bin_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--godot-bin", default=None,
                        help="per-command Godot binary override; priority: this flag > "
                             "GQT_GODOT_BIN env > PATH")




def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gqt", description="QA toolchain for Godot / GDScript — Gherkin acceptance, mutation "
                                                             "testing, coverage and CRAP risk scoring in one independent CLI "
                                                             "that prints one machine-readable JSON verdict per command.")
    sub = parser.add_subparsers(dest="command", required=True)

    # --- gherkin（原 accept；SEE-1583 名称回归领域标准，管线不变）---
    gh = sub.add_parser("gherkin", help="acceptance pipeline: compile .feature files to a versioned IR + "
                                        "generated GUT tests, run them, contract-mutate the IR")
    ghsub = gh.add_subparsers(dest="gherkin_command", required=True)

    acc = ghsub.add_parser("compile", help=".feature -> versioned IR + generated GUT tests")
    acc.add_argument("feature", nargs="?", default=None,
                     help="path to the .feature file (omit when --keys selects the "
                          "private-suite set)")
    acc.add_argument("--project-root", required=True,
                     help="target Godot project root (writes gherkin/ir + gherkin/generated)")
    acc.add_argument("--write", action="store_true",
                     help="opt-in: write ir/generated into the project (contract §6 "
                          "whitelist dirs; omitted = dry compile, summary only)")
    acc.add_argument("--no-clean", action="store_true",
                     help="keep existing generated artifacts (skip the "
                          "default cleanup, which removes only tool-owned "
                          "top-level gherkin artifacts — gherkin/ir + "
                          "gherkin/generated items gqt can attribute to "
                          "itself)")
    acc.add_argument("--keys", default=None,
                     help="comma-separated feature keys — compile the selected set into a "
                          "private suite dir (dir = selection set); pairs with --out-dir, or "
                          "creates a fresh .gqt-run-<uuid> dir")
    acc.add_argument("--out-dir", default=None,
                     help="private suite dir to write into instead of "
                          "gherkin/ir + gherkin/generated")
    acc.set_defaults(func=cmd_gherkin)

    acr = ghsub.add_parser("run", help="replay-check + headless-run the generated suite; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    acr.add_argument("directory", nargs="?", default=None,
                     help="alternative project root (default: --project-root)")
    acr.add_argument("--project-root", required=True,
                     help="target Godot project root containing addons/gut/")
    acr.add_argument("--key", default=None,
                     help="feature key the suite was compiled under "
                          "(required without --suite-dir/--gherkin-probe-keys)")
    acr.add_argument("--suite-dir", default=None,
                     help="private suite dir — run the whole dir (dir = selection set) with "
                          "gherkin-suite/1 reconciliation")
    acr.add_argument("--gherkin-probe-keys", nargs="?",
                     const="aidomain_integration", default=None,
                     help="gherkin cost probe: compile+run these comma-separated keys via the "
                          "private-dir pipeline and emit a performance.gherkin_probe record "
                          "(default: aidomain_integration)")
    acr.add_argument("--timeout", type=int, default=120,
                     help="GUT timeout seconds (default 120)")
    _add_godot_bin_arg(acr)
    acr.set_defaults(func=cmd_gherkin)

    acm = ghsub.add_parser("mutate", help="full-matrix contract mutation over the compiled IR; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    acm.add_argument("directory", nargs="?", default=None,
                     help="alternative project root (default: --project-root)")
    acm.add_argument("--project-root", required=True,
                     help="target Godot project root containing addons/gut/")
    acm.add_argument("--key", required=True,
                     help="feature key the suite was compiled under")
    acm.add_argument("--timeout", type=int, default=120,
                     help="GUT timeout seconds per mutant round (default 120)")
    acm.add_argument("--worker", action="store_true",
                     help="opt-in resident-worker channel: the generated gherkin_worker.gd "
                          "artifact serves one godot process for the whole matrix via stdin "
                          "NDJSON + ir_file transfer, with per-mutant hard discipline "
                          "(release+rebuild+smoke probe, failure = run_error) and a per-round "
                          "verdict timeout")
    _add_godot_bin_arg(acm)
    acm.set_defaults(func=cmd_gherkin)

    # --- mutation（名称与语义准确，保持一级）---
    m = sub.add_parser("mutation", help="mutation test one or more .gd files; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it) "
                                        "(diagnostics land in the single-file output only)")
    m.add_argument("files", nargs="*",
                   help="the .gd file(s) to mutate, or '<file>.gd#<lines>' "
                        "line-level address; omitted = derive targets from "
                        "git diff HEAD (tracked changes + untracked .gd)")
    m.add_argument("--project-root", default=None,
                   help="project root containing addons/gut/; omitted = "
                        "discover the nearest project.godot walking up from "
                        "the target (or CWD)")
    m.add_argument("--budget", type=int, default=50, help="max mutants (default 50); exceeding sites are disclosed as summary.budget_truncated with total_sites")
    # SEE-1606 P1（Owner 2026-11-19 已决）：默认值 = BUDGET_CAP_S。旧 60s
    # 短于 autoload 项目的文件级并集面（KOL 159 脚本实测 ~77s），必然触发
    # baseline 快照超时→串行降级；600s 给全量面 4-8 倍余量。
    m.add_argument("--timeout", type=int, default=600,
                   help="GUT timeout seconds (default 600); values below the default are disclosed (stderr line + summary.timeout_below_default)")
    m.add_argument("--dry-run", action="store_true",
                   help="plan only — list mutation sites and the static plan's problems "
                        "without running GUT; a missing or stale attribution map is a "
                        "warning, not an error")
    m.add_argument("--check-baseline", action="store_true",
                   help="with --dry-run, run one uninstrumented baseline GUT (no map write) "
                        "and name failing tests under static_preconditions.baseline_health; "
                        "default not_checked")
    m.add_argument("--auto-prepare", action="store_true",
                   help="automatically prepare the prepare-blockers the tool can build "
                        "itself (the import cache); the attribution map is renewed by "
                        "preparation regardless of this flag, and without this flag a "
                        "remaining blocker stops the run as prepare_required")
    m.add_argument("--intolerant-tests", default=None,
                   help="JSON declaration for structurally instrumentation-intolerant tests "
                        "and coverage limitations; the attribution-map build interruption "
                        "report provides a ready-to-save draft. Also readable from "
                        "GQT_MEASUREMENT_INTOLERANT_TESTS")
    m.add_argument("--fail-on-red-baseline", action="store_true",
                   help="fail fast when the verdict baseline has failing tests (default "
                        "OFF: red tests are excluded by name, the mapping is marked partial "
                        "and the run continues; under the default map source the red set "
                        "comes from the map and no baseline run is spent)")
    m.add_argument("--tests", default=None,
                   help="scoped GUT dir override, e.g. res://tests/save/; a face narrower than the target's attribution face is disclosed (test_selection.explicit_tests_narrower); omitted = "
                        "line-level attribution-map selection (a fresh map picks the "
                        "touching test set; zero-ref is a terminal short-circuit, no "
                        "fallback; an unusable map fails the run). Under the default map "
                        "source the verdict baseline still comes from the map")
    m.add_argument("--jobs", type=int, default=None,
                   help="worker pool size for per-file AND per-mutant slicing (a single "
                        "file is sliced per-mutant too); default = the dynamic cap from "
                        "the performance budget (free memory and CPU load; env "
                        "GQT_MUTATION_JOBS_CAP can only lower it); --jobs 1 forces "
                        "serial; values above the effective concurrency are disclosed "
                        "(requested_jobs + jobs_limit_reason)")
    m.add_argument("--select", dest="select_mode", default="line",
                   choices=["line", "fn", "file", "full"],
                   help="test-selection granularity: line (default — mutants grouped by "
                        "their line's test-set signature; line facts are the primary "
                        "truth), fn (explicit calibration/fallback view, grouped by "
                        "enclosing function), file (explicit calibration/fallback view, "
                        "per-file set), full (the only explicit full-face audit; bypasses "
                        "the attribution map)")
    m.add_argument("--mutation-warning", type=int, default=50,
                   help="warn on stderr + summary.attention when the pre-truncation "
                        "mutation site count exceeds N (default 50, aligned with the "
                        "default budget)")
    m.add_argument("--timeout-factor", type=float, default=2.0,
                   help="adaptive per-mutant timeout = max(timeout, baseline*F+1); default "
                        "2.0 (overrides the built-in scale only, never tightens)")
    m.add_argument("--mutate-all", action="store_true",
                   help="disable differential skipping for this run: diff is ON by default "
                        "when a v2 resume manifest exists (unchanged killed sites are "
                        "reused, survived/timeout always re-run); this flag forces full "
                        "execution (only turns off differential reuse; the equivalence "
                        "ledger is unaffected)")
    # SEE-1606 P2（对齐 Stryker break-on-initial-test-failure，默认 false）。
    m.add_argument("--break-on-baseline-failure", action="store_true",
                   help="abort when the baseline run has failing tests, "
                        "instead of continuing (default: continue; failing "
                        "baseline tests are excluded from kill determination "
                        "and disclosed in summary.baseline_failures/names)")
    # SEE-1606 P3（对齐 Stryker disableBail，默认 false = kill 即退默认开启）。
    m.add_argument("--no-kill-bail", action="store_true",
                   help="disable script-granularity kill bail: with bail on "
                        "(default) each mutant's selection face runs script "
                        "by script in one engine process and stops at the "
                        "first script whose failures are NEW vs baseline; "
                        "env GQT_MUTATION_KILL_BAIL=0 also disables")
    m.add_argument("--mutation", default=None, metavar="ID",
                   help="single-site rerun: '<file>#<scope_id>#<n>' — forces fresh "
                        "execution of that one site (1 baseline + 1 mutant), bypassing diff "
                        "reuse; single-file only")
    m.add_argument("--lines", type=str, default=None, metavar="SPEC",
                   help="caliper rerun of all mutation sites on the requested source lines: "
                        "single line '42', range '10-20', or multi-segment "
                        "'10-20,30,35-40'; intersected with actual mutation sites "
                        "(requested/hit/skipped_no_site disclosed; no site at all fails "
                        "loud); the selected sites run under the union of their lines' test "
                        "sets (discloses no_mapped_tests); single-file only")
    m.add_argument("--no-reuse-coverage", action="store_true",
                   help="disable the coverage prefilter: the prefilter is ON by default and "
                        "consumes the line-level attribution map (its /2 derived cache "
                        "bound to the map content and execution evidence, then live "
                        "projection); uncovered sites never enter the ok gate")
    m.add_argument("--worker-channel", action="store_true",
                   help="force the resident worker channel (worker-reset/1): eligible "
                        "targets run in a persistent GUT-direct-drive worker under "
                        "equivalence gates (parity/state-drift/canary disqualification with "
                        "automatic cold degrade); worker is DEFAULT-ON — static routing "
                        "sends autoload/GUT-domain/scene-held targets to the cold channel; "
                        "env GQT_MUTATION_WORKER=0 opts out (cold) and is honored on every "
                        "execution path (serial, auto-serial, parallel sharding)")
    _add_godot_bin_arg(m)
    m.set_defaults(func=cmd_mutation)

    # --- measure（SEE-1583：测量/评分/诊断功能面收敛）---
    ms = sub.add_parser("measure", help="measurement, scoring and diagnostics")
    mssub = ms.add_subparsers(dest="measure_command", required=True)

    cr = mssub.add_parser(
        "suite",
        help="build the measurement suite definition (measurement-suite/3, "
             "read-only)",
    )
    cr.add_argument("--project-root", default=None,
                    help="target Godot project root; omitted = discover from CWD")
    cr.add_argument("--out", default="recipe.json",
                    help="where to write the recipe JSON (default ./recipe.json)")
    cr.add_argument("--exclude", action="append", default=[],
                    help="exclusion as scope:entry:reason (repeatable; reason required)")
    cr.set_defaults(func=cmd_measure_suite)

    scp = mssub.add_parser("scope", help="print the project's scope resolution: per-dir counts and excluded "
                                         "entries with reasons (read-only, zero write)")
    scp.add_argument("--project-root", default=None,
                     help="Godot project root; omitted = discover from CWD "
                          "upward (nearest project.godot); discovery "
                          "failure fails loudly")
    scp.set_defaults(func=cmd_measure_scope)

    can = mssub.add_parser("run", help="dual-arm batch coverage orchestration: full GUT face + gherkin "
                                       "suite over the roots, line sets unioned; error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it)")
    can.add_argument("roots", nargs="+",
                     help="target .gd roots (recursive glob); arms run the "
                          "full gutconfig face + gherkin suite over them")
    can.add_argument("--project-root", default=None,
                     help="Godot project root (addons/gut + .gutconfig.json); "
                          "omitted = discover from roots/CWD")
    can.add_argument("--recipe", required=True,
                     help="measurement-suite/3 JSON (from `gqt measure suite --out`)")
    can.add_argument("--out", required=True,
                     help="measurement-report/3 output JSON path")
    can.add_argument("--baseline-failures", default=None,
                     help="JSON file with pre-existing (un-instrumented) failing (script, "
                          "test) pairs ([[..],..] or {\"pairs\": [[..],..]}) — new failing "
                          "pairs gate the arm; bare names are identity-ambiguous and rejected")
    can.add_argument("--intolerant-tests", default=None,
                     help="JSON file declaring instrumentation-intolerant tests ({\"tests\": "
                          "[{\"name\", \"reason\"}]}) and coverage_limitations ([{\"file\", "
                          "\"reason\"}]) — declared tests bypass failure gating by name and "
                          "are disclosed as coverage blind spots; limitation files name why "
                          "unstable lanes cannot be deterministic")
    can.add_argument("--gherkin-probe-keys", nargs="?",
                     const="aidomain_integration", default=None,
                     help="gherkin cost-probe keys (default: aidomain_integration)")
    can.add_argument("--timeout", type=int, default=180,
                     help="GUT timeout seconds per arm (default 180)")
    can.add_argument("--stability-baseline", default=None,
                     help="prior measurement report path: fids whose covered lines differ are "
                          "routed to the unstable lane (no score)")
    can.add_argument("--shard-width", type=int, default=6,
                     help="gut_full parallel shard count (1 = sequential); the effective "
                          "value is capped by the performance budget")
    can.add_argument("--gherkin-repeats", type=int, default=3,
                     help="gherkin arm repetition cap, used only with --gherkin-adaptive "
                          "(default 3, floor 1); without it the arm runs one round per shard "
                          "group")
    can.add_argument("--gherkin-shards", type=int, default=4,
                     help="gherkin parallel shard count; the effective value is capped "
                          "by the performance budget")
    can.add_argument("--shard-log-dir", default=None,
                     help="retain per-shard full logs and raw sink copies")
    can.add_argument("--evidence-dir", default=None,
                     help="optional coverage-evidence/2 output dir for "
                          "per-arm bundles")
    can.add_argument("--test-attribution", action="store_true",
                     help="attribute probe hits to the GUT test that was running and emit a "
                          "line-level test-attribution/7 artifact (per-test/per-script "
                          "covered lines, a test_verdicts table, identity_collisions "
                          "disclosure and execution evidence); default off, the default path "
                          "is byte-identical")
    can.add_argument("--attribution-causal", action="store_true",
                     help="also wrap call_deferred/create_timer creation sites in "
                          "instrumented files so their callbacks are attributed to the test "
                          "that created them; requires --test-attribution")
    can.add_argument("--gherkin-adaptive", action="store_true",
                     help="repeat gherkin rounds until two consecutive rounds add no new "
                          "lines to the line-set union, capped at --gherkin-repeats; default "
                          "off = one round per shard group")
    can.add_argument("--arms-parallel", action="store_true",
                     help="run gut_full and gherkin arms concurrently (gherkin is "
                          "instrumented inside its shard shadows); default off — the timing "
                          "baseline must be redefined when enabled")
    _add_godot_bin_arg(can)
    can.set_defaults(func=cmd_measure_run)

    cd = mssub.add_parser(
        "diagnose",
        help="diagnostic-only per-feature gherkin timing under flag "
             "instrumentation",
    )
    cd.add_argument("roots", nargs="+",
                    help="directories whose .gd files are instrumented")
    cd.add_argument("--project-root", default=None,
                    help="target Godot project root; omitted = discover from roots/CWD")
    cd.add_argument("--recipe", required=True,
                    help="measurement suite json (verify + feature lookup)")
    cd.add_argument("--features", required=True,
                    help="comma-separated gherkin feature keys")
    cd.add_argument("--out", required=True,
                    help="diagnostic report json path (progress written "
                         "after each feature)")
    cd.add_argument("--timeout", type=int, default=480,
                    help="per-leg GUT timeout seconds (default 480)")
    _add_godot_bin_arg(cd)
    cd.set_defaults(func=cmd_measure_diagnose)

    inc = mssub.add_parser(
        "map-update",
        help="refresh the project's unique test-attribution map (create / "
             "increment / full, or report already-fresh; the map location is "
             "decided by code); error-level engine diagnostics from GUT legs are disclosed in the output's gut_diagnostics key (disclosure only; ok/exit/verdict never consume it) "
             "when this run actually ran legs (already-fresh output unchanged)")
    inc.add_argument("--project-root", default=None,
                     help="project root (defaults to CWD discovery)")
    inc.add_argument("--timeout", type=int, default=600,
                     help="refresh timeout in seconds")
    inc.add_argument("--renew-budget", type=int, default=None,
                     help="total renewal wall-clock budget in seconds "
                          "(default: derived max(60, 4×--timeout); env "
                          "GQT_MAP_RENEW_BUDGET_S overrides the derivation; "
                          "checked at stage boundaries)")
    inc.add_argument("--shard-width", type=str, default=None,
                     help="gut_full parallel shard count for map renewal "
                          "(1 = sequential; default 6; env "
                          "GQT_MAP_SHARD_WIDTH overrides the default); the effective "
                          "value is capped by the performance budget")
    inc.add_argument("--gherkin-shards", type=str, default=None,
                     help="gherkin parallel shard count for map renewal "
                          "(1 = sequential; default 4; env "
                          "GQT_MAP_GHERKIN_SHARDS overrides the default); the effective "
                          "value is capped by the performance budget")
    inc.add_argument("--godot-bin", default=None,
                     help="explicit godot binary for the toolchain probe")
    inc.set_defaults(func=cmd_measure_map_update)

    v = mssub.add_parser(
        "coverage",
        help="line coverage of a single .gd file, projected from the project's "
             "test-attribution map")
    v.add_argument("file", nargs="?", default=None,
                   help="the .gd file to measure (required unless --prune-sinks)")
    v.add_argument("--project-root", default=None,
                   help="project root containing addons/gut/; omitted = "
                        "discover from the target file or CWD")
    v.add_argument("--min-percent", type=float, default=80.0,
                   help="min coverage percent (default 80)")
    v.add_argument("--timeout", type=int, default=120,
                   help="GUT timeout seconds for the map build / incremental refresh phases "
                        "(default 120); a fresh projection runs no process")
    v.add_argument("--tests", default=None,
                   help="restrict the mapped selection to test scripts under this "
                        "res:// dir/file (e.g. res://tests/unit/); omitted = the "
                        "full mapped test face")
    v.add_argument("--evidence-out", default=None,
                   help="write a coverage-evidence/2 bundle generated from the "
                        "line map (hits_lines from projection; probes_fired from "
                        "the map arms_state — no second GUT run)")
    v.add_argument("--prune-sinks", action="store_true",
                   help="delete leftover legacy qa-coverage-hits-* sink files "
                        "older than --retain-days (cleanup only; never a coverage "
                        "source)")
    v.add_argument("--retain-days", type=int, default=7,
                   help="retention period for --prune-sinks (default 7)")
    _add_godot_bin_arg(v)
    v.set_defaults(func=cmd_measure_coverage)

    c = mssub.add_parser("complexity", help="cyclomatic complexity of .gd files with warn / fail thresholds")
    c.add_argument("paths", nargs="+",
                   help=".gd/.py files or directories to scan; under a "
                        "directory, hidden and dependency directories "
                        "(.venv, node_modules, .git, .godot, .qa-cache) "
                        "are pruned")
    c.add_argument("--warn", type=int, default=10, help="warn threshold (default 10)")
    c.add_argument("--max", type=int, default=15, help="fail threshold (default 15)")
    c.set_defaults(func=cmd_measure_complexity)

    a = mssub.add_parser("arch", help="Pure Core architecture guard over .gd files")
    a.add_argument("paths", nargs="+",
                   help=".gd files or directories to scan; under a "
                        "directory, hidden and dependency directories "
                        "(.venv, node_modules, .git, .godot, .qa-cache) "
                        "are pruned")
    a.set_defaults(func=cmd_measure_arch)

    p = mssub.add_parser(
        "parity",
        help="full per-function CC parity between the neutral registry and radon "
             "(diagnostic-only)",
    )
    p.add_argument(
        "paths",
        nargs="+",
        help="directories or .gd files to scan (same roots as the complexity gate)",
    )
    p.add_argument("--project-root", default=None,
                   help="project root for relative fids; omitted = discover from paths/CWD")
    p.add_argument(
        "--report",
        default="parity.json",
        help="where to write the parity report JSON (default ./parity.json)",
    )
    p.add_argument(
        "--registry-out",
        default=None,
        help="optionally write the multi-file registry snapshot JSON",
    )
    p.set_defaults(func=cmd_measure_parity)

    rd = mssub.add_parser("registry-diff", help="diff two registry snapshots (func-registry-diff/1)")
    rd.add_argument("old", help="old snapshot JSON path")
    rd.add_argument("new", help="new snapshot JSON path")
    rd.add_argument("--out", default=None, help="optionally write the diff JSON")
    rd.set_defaults(func=cmd_measure_registry_diff)

    r = mssub.add_parser(
        "risk",
        help="CRAP-Line shadow risk ranking over the selected files "
             "(diagnostic-only)",
    )
    r.add_argument(
        "files",
        nargs="+",
        help="candidate .gd files (eligible ones are measured; lambda/inner-class/"
        "var-def files route to the measurement-gap lanes)",
    )
    r.add_argument("--project-root", default=None,
                   help="target Godot project root; omitted = discover from "
                        "the candidate files or CWD")
    r.add_argument(
        "--core-tests",
        default="res://tests/unit/",
        help="unit-face GUT dir feeding the coverage_diagnostic block only "
             "(diagnostic, not scored; default res://tests/unit/)",
    )
    r.add_argument(
        "--full-tests",
        default=None,
        help="GUT dir the score lane's GUT arm is filtered to (default: "
             "whole gut_full arm); the score is the two-arm union "
             "(gut_full + gherkin, union_file verdict) either way",
    )
    r.add_argument(
        "--report",
        default="shadow-report.json",
        help="where to write the shadow report JSON (default ./shadow-report.json)",
    )
    r.add_argument(
        "--performance-file",
        default=None,
        help="optional JSON carrying the `performance` block of a prior "
             "`measure risk` report (complexity / coverage medians, "
             "gherkin_cost)",
    )
    r.add_argument(
        "--skip-measure",
        action="store_true",
        help="static-only dry run: no GUT rounds executed",
    )
    _add_godot_bin_arg(r)
    r.set_defaults(func=cmd_measure_risk)

    # --- doctor（保持一级，契约不变）---
    d = sub.add_parser("doctor", help="self-check that the editable gqt install points at the checkout "
                                      "you expect; reports that checkout and its HEAD")
    d.set_defaults(func=cmd_doctor)

    # --- gut（SEE-1706 M8：第五个一级入口，下面只有 run；tool 值 gut.run）---
    g = sub.add_parser("gut", help="run GUT tests on a Godot project via the unified execution entry")
    gsub = g.add_subparsers(dest="gut_command", required=True)
    gr = gsub.add_parser("run", help="run a GUT test selection — full audit face by default, "
                                     "default sharded parallel over the enumerated scripts; "
                                     "error-level diagnostics are passed through verbatim "
                                     "on every channel: GUT's own [ERROR]: lines with "
                                     "source=GUT, Godot engine error lines with "
                                     "source=godot; [WARNING]/[INFO] are not passed; "
                                     "gqt neither re-levels nor interrupts — ok and exit "
                                     "follow GUT; load-failed test scripts are dropped "
                                     "from the run and named in gut_diagnostics while the "
                                     "remaining tests still run and count")
    gr.add_argument("--project-root", required=True,
                    help="target Godot project root containing addons/gut/")
    gr.add_argument("--tests", action="append", default=None,
                    metavar="DIR_OR_GD",
                    help="selection entries: res:// path or in-project filesystem path, "
                         "a directory or a .gd script; repeatable and comma-separated; "
                         "omitted = the full audit face (res://tests/ recursive); "
                         "paths outside the project root are named-rejected")
    gr.add_argument("--jobs", type=gutrun_jobs_type, default=None,
                    help="shard count upper bound; default = max(2, cpu//2) requested "
                         "(same formula as the engine concurrency gate), capped by the "
                         "performance budget; --jobs 1 is a single serial shard; values "
                         "below 1 are a usage error")
    gr.add_argument("--timeout", type=int, default=600,
                    help="per-shard GUT timeout seconds (default 600, same as gqt mutation)")
    _add_godot_bin_arg(gr)
    gr.set_defaults(func=cmd_gut_run)

    return parser


_CLI_PROC_ENV_KEYS = (
    # SEE-1773 A3：mutation 旗标开关（CHECK_BASELINE/INTOLERANT_TESTS，
    # 以及从不在枚举的 FAIL_ON_RED_BASELINE）已上收 run_switches 会话槽，
    # cli 不再写 os.environ。枚举仅保留仍有 src 写点的 GQT_GODOT_BIN
    # （gutexec 解析链写回）与无写点的防御性恢复键 GQT_ATTRIBUTION_MAP_MODE
    # （module-map §4.1 登记口径）。新增 os.environ 写点必须登记进本枚举
    # ——lint E1（tests/unit/lint_rules_see1773.py）强制双向一致：src 写点
    # ⊆ 枚举，且枚举条目须有写点或在 _DEFENSIVE_RESTORE_KEYS 防御登记。
    "GQT_ATTRIBUTION_MAP_MODE",
    "GQT_GODOT_BIN",
)


def _drift_tool_name(args: argparse.Namespace) -> str:
    """漂移信封的 tool 命名：组合现有子命令 dest（measure.complexity 等），
    取不到时回退 `gqt`。"""
    parts = [str(v) for v in (getattr(args, "command", None),
                              getattr(args, "measure_command", None),
                              getattr(args, "gherkin_command", None))
             if v]
    return ".".join(parts) or "gqt"


def main(argv: list[str] | None = None) -> int:
    """C3-R9 退回4（§SPEC-034）CLI 入口层收口：一次 CLI 调用写入的进程
    环境开关（--check-baseline / --godot-bin 的落点）
    在调用结束（含异常）后恢复到调用前——同一进程里默认调用与显式调用
    交错时，各自行为与在新进程里一致。"""
    # C3-R16：gdtoolkit 语法缓存目录并发预热——进程级唯一入口（任何
    # 子命令的第一次 parse() 之前），消除库内裸 makedirs 的并发竞争。
    try:
        from godot_qa_toolkit.gdtoolkit_compat import ensure_parser_cache_dir
        ensure_parser_cache_dir()
    except Exception:  # noqa: BLE001 — 预热失败不阻断命令分发
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    saved = {k: os.environ.get(k) for k in _CLI_PROC_ENV_KEYS}
    from godot_qa_toolkit.gutexec import perf as _perf
    try:
        gated = _perf.cli_entry_gate(args)  # SEE-1802 2B：统一入口门
        if gated is not None:
            from godot_qa_toolkit.cli_envelope import _emit
            return _emit(gated)
        return args.func(args)
    except GrammarDriftError as e:
        # SEE-1769 §SPEC-003：语法覆盖层锚点漂移在 CLI 边界转单 JSON 信封
        # （库直调保持具名上抛）——不裸 traceback、不静默放行。
        return emit_error(_drift_tool_name(args), str(e))
    finally:
        _perf.release_entry_plan()  # 2B 返修高 1：早退未消费租约兜底释放
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


if __name__ == "__main__":
    sys.exit(main())
