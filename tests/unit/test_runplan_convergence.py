"""RP-G1～G3 跑法收敛门禁与负对照（U3 建立骨架；U4 清零剩余豁免）。"""

from __future__ import annotations

import ast  # gazelle:include_dep //:cat_src_all_info
from pathlib import Path

from tests.unit import lint_rules_runplan_convergence as rules

G = Path(__file__).resolve().parents[2]

# 过渡豁免只减不增：本批 U3 迁移已消项须同批摘除；剩余项移交 U4 清零。
ALLOWANCES: dict[tuple[str, str], int] = {
    ("src/godot_qa_toolkit/gherkin/addon.py", "G1:godot_qa_toolkit.gherkin.run._spawn_headless_once"): 1,
    ("src/godot_qa_toolkit/gherkin/mutate_runner.py", "G1:godot_qa_toolkit.gherkin.run._spawn_headless_once"): 1,
    ("src/godot_qa_toolkit/gherkin/run.py", "G1:_spawn_headless_once"): 1,
    ("src/godot_qa_toolkit/gherkin/suite.py", "G1:godot_qa_toolkit.gherkin.run._spawn_headless_once"): 1,
    ("src/godot_qa_toolkit/gutrun.py", "G1:godot_qa_toolkit.gutexec.open_session"): 1,
    ("src/godot_qa_toolkit/gutrun.py", "G1:godot_qa_toolkit.gutexec.run_legs"): 2,
    ("src/godot_qa_toolkit/measurement/arms.py", "G1:godot_qa_toolkit.measurement.shadowio._run_one_gut"): 1,
    ("src/godot_qa_toolkit/measurement/arms_exec.py", "G1:godot_qa_toolkit.measurement.shadowio._run_one_gut"): 1,
    ("src/godot_qa_toolkit/measurement/baseline.py", "G1:godot_qa_toolkit.measurement.shadowio._run_one_gut"): 1,
    ("src/godot_qa_toolkit/measurement/diagnose.py", "G1:godot_qa_toolkit.measurement.shadowio._run_one_gut"): 2,
    ("src/godot_qa_toolkit/measurement/increment_runner.py", "G1:godot_qa_toolkit.measurement.shadowio._run_one_gut"): 3,
    ("src/godot_qa_toolkit/measurement/shadowio.py", "G1:godot_qa_toolkit.gutexec.cold.run_once"): 1,
    ("src/godot_qa_toolkit/mutation/runner.py", "G1:godot_qa_toolkit.gutexec.cold.run_once"): 1,
    ("src/godot_qa_toolkit/gutrun.py", "G2:godot_qa_toolkit.gutexec.perf.plain_thread_pool"): 1,
    ("src/godot_qa_toolkit/measurement/arms.py", "G2:ThreadPoolExecutor"): 1,
    ("src/godot_qa_toolkit/measurement/arms_exec.py", "G2:ThreadPoolExecutor"): 1,
    ("src/godot_qa_toolkit/gherkin/run.py", "G3:argv_literal"): 2,
    ("src/godot_qa_toolkit/gherkin/suite.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/gutrun.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/arms.py", "G3:argv_fstring"): 1,
    ("src/godot_qa_toolkit/measurement/arms.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/arms_exec.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/arms_stage.py", "G3:argv_literal"): 4,
    ("src/godot_qa_toolkit/measurement/baseline.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/diagnose.py", "G3:argv_fstring"): 1,
    ("src/godot_qa_toolkit/measurement/diagnose.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/exclusion_face.py", "G3:argv_literal"): 5,
    ("src/godot_qa_toolkit/measurement/increment_runner.py", "G3:argv_fstring"): 3,
    ("src/godot_qa_toolkit/measurement/increment_runner.py", "G3:argv_literal"): 5,
    ("src/godot_qa_toolkit/measurement/ledger_gut_leg.py", "G3:argv_literal"): 1,
    ("src/godot_qa_toolkit/measurement/shadowio.py", "G3:raw_gut_args"): 1,
    ("src/godot_qa_toolkit/mutation/shadowpool.py", "G3:argv_literal"): 1,
}


def _real_tree():
    return [(str(p.relative_to(G)), ast.parse(p.read_text(encoding="utf-8")))
            for p in sorted((G / "src").rglob("*.py"))]


def test_rp_g1_real_tree_zero_nonallowlisted():
    assert rules.rp_g1_call_offenders(_real_tree(), ALLOWANCES) == []


def test_rp_g2_real_tree_zero_nonallowlisted():
    assert rules.rp_g2_pool_offenders(_real_tree(), ALLOWANCES) == []


def test_rp_g3_real_tree_zero_nonallowlisted():
    assert rules.rp_g3_argv_offenders(_real_tree(), ALLOWANCES) == []


def test_rp_g1_negative_alias_call_detected():
    src = ("from godot_qa_toolkit.gutexec import cold as c\n"
           "def f():\n    return c.run_once(None)\n")
    hits = rules.rp_g1_call_offenders(
        [("src/godot_qa_toolkit/gutrun.py", ast.parse(src))], {})
    assert any("run_once" in h for h in hits), hits


def test_rp_g1_negative_from_alias_detected():
    src = ("from godot_qa_toolkit.gutexec import open_session as os_\n"
           "def f():\n    return os_(None)\n")
    hits = rules.rp_g1_call_offenders(
        [("src/godot_qa_toolkit/gutrun.py", ast.parse(src))], {})
    assert any("open_session" in h for h in hits), hits


def test_rp_g2_negative_pool_detected():
    src = ("from concurrent.futures import ThreadPoolExecutor\n"
           "def f():\n    return ThreadPoolExecutor(max_workers=2)\n")
    hits = rules.rp_g2_pool_offenders(
        [("src/godot_qa_toolkit/measurement/arms.py", ast.parse(src))], {})
    assert any("ThreadPoolExecutor" in h for h in hits), hits


def test_rp_g3_negative_argv_literal_and_fstring_detected():
    src = ("def f(d):\n    a = '-gdir=res://'\n"
           "    b = f'-gtest={d}'\n    return c(raw_gut_args=[a, b])\n")
    hits = rules.rp_g3_argv_offenders(
        [("src/godot_qa_toolkit/measurement/arms.py", ast.parse(src))], {})
    assert all(any(f"::{sym} " in h for h in hits)
               for sym in ("argv_literal", "argv_fstring", "raw_gut_args")), hits


def test_rp_g_positive_runplan_call_not_flagged():
    src = ("from godot_qa_toolkit import runplan\n"
           "def f(req, opts):\n    return runplan.execute_run(req, opts)\n")
    files = [("src/godot_qa_toolkit/gutrun.py", ast.parse(src))]
    assert rules.rp_g1_call_offenders(files, {}) == []
    assert rules.rp_g2_pool_offenders(files, {}) == []
    assert rules.rp_g3_argv_offenders(files, {}) == []


def test_rp_g_allowlist_only_shrinks():
    baseline = {
        "G1": 13, "G2": 3, "G3": 16,
    }
    for rule, expected in baseline.items():
        assert sum(1 for (_r, k) in ALLOWANCES if k.startswith(rule + ":")) <= expected
