"""SEE-1546 WP1a real-KOL-tree scenarios (Final Review HIGH-1 split).

The three real-tree scenarios live in their own module so the KOL guard can
be a *collection-time* module-level skip: a skip raised inside a step/fixture
is recorded by the BDD contract as a scenario failure (the SEE-1468 M5-a
lesson, see test_see1288_fork_cli.py). KOL tree resolution order — explicit
judgment variable, CI checkout, side-by-side workspace — keeps CI (SEE1288_REPO
set), the judgment harness (KOL_ROOT) and bare local runs working unchanged.

SEE-1756 R4：输入树冻结——场景不再直接读 KOL_ROOT 指向的活工作树，而是从
KOL 仓库按固定 SHA 用 `git archive` 取出只读快照到临时目录，后续
run_gate / collect_file / parity_report 全部对着快照跑。KOL 检出怎么前进或
回退都不影响这三条钉的读数；要换覆盖就改 `SNAPSHOT_SHA`（一次有意识的
改动）。
"""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

from godot_qa_toolkit.complexity.collector import collect_file
from godot_qa_toolkit.complexity.gate import run_gate
from godot_qa_toolkit.complexity.gd_ast_oracle import parity_report

from ._support import fail_step as _fail


def _kol_root() -> Path:
    for env in ("KOL_ROOT", "SEE1288_REPO"):
        value = os.environ.get(env)
        if value:
            return Path(value)
    # 本工作区双仓并排布局：gqt/../KingOfLikes-Godot（同 test_see1288_fork_cli）
    return Path(__file__).resolve().parents[3] / "KingOfLikes-Godot"


_KOL_TREE = _kol_root()
# SEE1288_SKIP_KOL=1 is the CI's explicit "no KOL today" signal; the path
# guards below are the structural equivalent for runs without that variable.
_KOL_READY = (
    os.environ.get("SEE1288_SKIP_KOL") != "1"
    and (_KOL_TREE / "systems").is_dir()
    and (_KOL_TREE / "scenes").is_dir()
    and (_KOL_TREE / "autoload").is_dir()
)
if not _KOL_READY:
    pytest.skip(
        "KOL tree not found (set KOL_ROOT or SEE1288_REPO to run these "
        "real-tree scenarios)",
        allow_module_level=True,
    )

# 冻结输入树的 SHA：KOL master 头 232a1580（2026-12-16 QA 失败时对着的那棵
# 树）。要更新覆盖（换一棵被钉的输入树）就改这个 SHA——一次有意识的改动：
# 改完用两条独立收集面对拍（collect_file 的 radon 块数 vs gdtoolkit 原生
# AST 的 func_def 节点数，parity mismatch 必须为 0）重算下面的计数钉。
SNAPSHOT_SHA = "232a158055fee6e17f7cb15cb2b62cb310f1090a"


def _git_archive(repo: Path, sha: str) -> "bytes | None":
    proc = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", sha],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return proc.stdout if proc.returncode == 0 else None


def materialize_kol_snapshot(repo: Path, dest: Path,
                             sha: str = SNAPSHOT_SHA) -> Path:
    """把 `repo` 里 pinned SHA 的树物化到只读快照 `dest`（git archive）。

    SHA 不在本地对象库（CI 浅克隆等）→ 按 SHA `git fetch origin <sha>`
    一次再取；仍取不到 → 具名失败（不退回活工作树、不静默 skip）。"""
    data = _git_archive(repo, sha)
    if data is None:
        subprocess.run(
            ["git", "-C", str(repo), "fetch", "origin", sha],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        data = _git_archive(repo, sha)
    if data is None:
        pytest.fail(
            f"KOL snapshot unavailable: pinned SHA {sha} not in {repo} and "
            f"`git fetch origin {sha}` did not provide it",
            pytrace=False,
        )
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 无 filter 参数
            tf.extractall(dest)
    return dest


@pytest.fixture(scope="module")
def kol_snapshot(tmp_path_factory) -> Path:
    dest = tmp_path_factory.mktemp("kol_snapshot")
    return materialize_kol_snapshot(_KOL_TREE, dest)


scenarios("features/see1546_wp1a_kol.feature")

SEVEN_VAR_DEF_FILES = [
    "systems/effect/effect_definition_factory.gd",
    "scenes/ui/sane/sane_effect_formatter.gd",
    "autoload/effect_manager.gd",
    "autoload/hardware_manager.gd",
    "autoload/hardware_multi_driver.gd",
    "autoload/sane_subsystem.gd",
    "autoload/shadowconsole_subsystem.gd",
]

# 计数依据（快照 SNAPSHOT_SHA = 232a1580）：
#   文件                                      collect/gate  原生 AST parity
#   effect_definition_factory.gd                 22          22 match
#   sane_effect_formatter.gd                      2           2 match
#   effect_manager.gd                            38          38 match
#   hardware_manager.gd                          32          31 match + 1 lambda_gap
#   hardware_multi_driver.gd                     11          11 match
#   sane_subsystem.gd                            45          44 match + 1 lambda_gap
#   shadowconsole_subsystem.gd                   36          35 match + 1 lambda_gap
# 合计 186 = match 183 + lambda_gap 3，mismatch 0；两条独立收集面逐文件一致。
SEVEN_FILE_COUNTS = {
    "systems/effect/effect_definition_factory.gd": 22,
    "scenes/ui/sane/sane_effect_formatter.gd": 2,
    "autoload/effect_manager.gd": 38,
    "autoload/hardware_manager.gd": 32,
    "autoload/hardware_multi_driver.gd": 11,
    "autoload/sane_subsystem.gd": 45,
    "autoload/shadowconsole_subsystem.gd": 36,
}

# 快照上的全部存量违规（三处复杂度超阈值；vendor_panel 的两处已在 KOL
# SEE-1721 Tidy 拆到阈值以下——旧锚的 5 处剩 3 处，身份逐项钉住）。
PREEXISTING_VIOLATIONS = {
    ("active_range_calculator.gd", "_compute", 19),
    ("fair_absorption_solver.gd", "solve", 25),
    ("debug_panel.gd", "_row_less", 19),
}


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
    if recovered != 186:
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
    if match != 183 or gap != 3:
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
    if total != 186:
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
