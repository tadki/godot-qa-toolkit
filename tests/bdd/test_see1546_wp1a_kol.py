"""SEE-1546 WP1a real-KOL-tree scenarios (Final Review HIGH-1 split).

The three real-tree scenarios live in their own module so the KOL guard can
be a *collection-time* module-level skip: a skip raised inside a step/fixture
is recorded by the BDD contract as a scenario failure (the SEE-1468 M5-a
lesson, see test_see1288_fork_cli.py). KOL tree resolution order — explicit
judgment variable, CI checkout, side-by-side workspace — keeps CI (SEE1288_REPO
set), the judgment harness (KOL_ROOT) and bare local runs working unchanged.

SEE-1756 R4/R5：输入树冻结——场景不读活 KOL 工作树，而是从 KOL 仓库按固定
SHA 取只读快照（`tests/support/kol_snapshot.py` 单一出处），后续 run_gate /
collect_file / parity_report 全部对着快照跑。KOL 检出怎么前进或回退都不影响
这三条钉的读数；要换覆盖就改 `SNAPSHOT_SHA`（一次有意识的改动）。
"""


from __future__ import annotations


from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from godot_qa_toolkit.complexity.collector import collect_file
from godot_qa_toolkit.complexity.gate import run_gate
from godot_qa_toolkit.complexity.gd_ast_oracle import parity_report

from tests.support.kol_snapshot import (
    should_skip_without_kol,
    PREEXISTING_VIOLATIONS,
    SEVEN_FILE_COUNTS,
    SEVEN_PARITY_LAMBDA_GAP,
    SEVEN_PARITY_MATCH,
    SEVEN_TOTAL_FUNCTIONS,
    SEVEN_VAR_DEF_FILES,
    kol_snapshot,  # noqa: F401 — pytest fixture 注册缝（模块导入即注册）
)

from tests.bdd._support import fail_step as _fail

if should_skip_without_kol():
    pytest.skip(
        "KOL tree not found (set KOL_ROOT or SEE1288_REPO to run these "
        "real-tree scenarios; native lane keeps historical skip, "
        "Bazel lane fails loud)",
        allow_module_level=True,
    )

scenarios("features/see1546_wp1a_kol.feature")


@given("the real KOL worktree with systems scenes and autoload trees")
def given_kol_worktree(kol_snapshot: Path) -> None:
    return None


@when("the complexity gate runs over the three trees")
def when_gate(bdd_state: dict, kol_snapshot: Path) -> None:
    dirs = [str(kol_snapshot / d) for d in ("systems", "scenes", "autoload")]
    bdd_state["gate"] = run_gate(dirs)


@then("at least 1561 functions are reported with zero unparseable files")
def then_rebaseline(bdd_state: dict) -> None:
    # §SPEC-042 anti-regression: 1561 is the FLOOR — growth is allowed
    # (KOL master moves), only a drop below the floor fails the step
    summary = bdd_state["gate"]["summary"]
    if summary["functions"] < 1561 or summary["unparseable"] != 0:
        _fail(
            "baseline regression — functions dropped below the 1561 floor "
            "or unparseable files reappeared",
            f"functions={summary['functions']} unparseable={summary['unparseable']}",
        )


@then("the seven var def files contribute exactly 186 recovered functions")
def then_186(bdd_state: dict, kol_snapshot: Path) -> None:
    recovered = 0
    for rel in SEVEN_VAR_DEF_FILES:
        funcs, error = collect_file(kol_snapshot / rel)
        if error is not None:
            _fail(f"{rel} still unparseable", str(error))
        recovered += len(funcs)
    if recovered != SEVEN_TOTAL_FUNCTIONS:
        _fail("recovered function total mismatch", str(recovered))


@then(
    "mini parity over the 186 functions shows no mismatch beyond the disclosed lambda gaps"
)
def then_mini_parity(bdd_state: dict, kol_snapshot: Path) -> None:
    match = gap = mismatch = 0
    for rel in SEVEN_VAR_DEF_FILES:
        report = parity_report((kol_snapshot / rel).read_text(encoding="utf-8"))
        for row in report:
            if row["kind"] == "match":
                match += 1
            elif row["kind"] == "lambda_gap":
                gap += 1
            else:
                mismatch += 1
    if mismatch != 0:
        _fail("unexplained parity mismatches", str(mismatch))
    if match != SEVEN_PARITY_MATCH or gap != SEVEN_PARITY_LAMBDA_GAP:
        _fail(f"lane totals drifted: match={match} gap={gap}", "")


@given("the real KOL worktree with the seven var def files present")
def given_kol_seven_files(kol_snapshot: Path) -> None:
    for rel in SEVEN_VAR_DEF_FILES:
        if not (kol_snapshot / rel).exists():
            _fail("expected var def file missing from KOL snapshot", rel)


@when("the complexity gate runs on each of the seven files alone")
def when_gate_per_file(bdd_state: dict, kol_snapshot: Path) -> None:
    bdd_state["per_file_gate"] = {
        rel: run_gate([str(kol_snapshot / rel)]) for rel in SEVEN_VAR_DEF_FILES
    }


@then("every single-file gate verdict is ok=true")
def then_single_file_ok(bdd_state: dict) -> None:
    bad = {
        rel: result["failures"][:2]
        for rel, result in bdd_state["per_file_gate"].items()
        if result["ok"] is not True
    }
    if bad:
        _fail("some var def files still fail their own gate", str(bad))


@then("the per-file function counts are exactly 22 2 38 32 11 45 36 totalling 186")
def then_per_file_counts(bdd_state: dict) -> None:
    drifted = {
        rel: result["summary"]["functions"]
        for rel, result in bdd_state["per_file_gate"].items()
        if result["summary"]["functions"] != SEVEN_FILE_COUNTS[rel]
    }
    if drifted:
        _fail("per-file function counts drifted", str(drifted))
    total = sum(r["summary"]["functions"] for r in bdd_state["per_file_gate"].values())
    if total != SEVEN_TOTAL_FUNCTIONS:
        _fail("seven-file total is not 186", str(total))


@then(
    "exactly 3 violations remain with their exact file function and complexity identity"
)
def then_violations_pinned(bdd_state: dict) -> None:
    result = bdd_state["gate"]
    violations = {
        (Path(v["file"]).name, v["name"], v["complexity"])
        for v in result["failures"]
        if "complexity" in v
    }
    if len(result["failures"]) != 3:
        _fail("violation count is not 3", str(result["failures"]))
    if violations != PREEXISTING_VIOLATIONS:
        _fail("pre-existing violation identity drifted", str(violations))
