"""SEE-1717 §SPEC-012 — 并发披露（GQT-008）。

显式 `--jobs` 高于生效并发时披露 `requested_jobs` 与契约词表内的
`jobs_limit_reason`；覆盖 cap 钳制、位点数不超过 jobs 的退串行与
`--lines` 卡尺串行。实际并发上限与 verdict 不变。
"""

from __future__ import annotations

from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import testscan


def test_cap_clamp_discloses_requested_and_reason():
    out = testscan.concurrency_disclosure(
        "line", groups=6, jobs=8, slices=12, requested_jobs=16, cap=8)
    assert out.get("requested_jobs") == 16
    assert out.get("jobs_limit_reason") == "jobs_cap"
    # 有效并发披露不变（真实并发面由 chunk_slices 承载）
    assert out.get("chunk_slices") == 12


def test_serial_fallback_reason():
    out = testscan.concurrency_disclosure(
        "full", groups=None, jobs=8, requested_jobs=16,
        serial_reason="serial_fallback")
    assert out.get("requested_jobs") == 16
    assert out.get("jobs_limit_reason") == "serial_fallback"
    assert out.get("jobs") == 1


def test_caliper_serial_reason():
    out = testscan.concurrency_disclosure(
        "lines", groups=None, jobs=1, requested_jobs=16,
        serial_reason="caliper_serial")
    assert out.get("requested_jobs") == 16
    assert out.get("jobs_limit_reason") == "caliper_serial"


def test_units_clamp_reasons_unchanged():
    """既有钳制词表（selection_groups / mutation_sites）不得被本批改写。"""
    out = testscan.concurrency_disclosure(
        "line", groups=2, jobs=8, slices=2, requested_jobs=16)
    assert out.get("jobs_limit_reason") == "selection_groups"
    out2 = testscan.concurrency_disclosure(
        "line", groups=2, jobs=8, slices=5, requested_jobs=16)
    assert out2.get("jobs_limit_reason") == "mutation_sites"


def test_unclamped_emits_nothing():
    assert testscan.concurrency_disclosure(
        "line", groups=8, jobs=8, slices=20, requested_jobs=8) == {}


def test_inject_selection_block_threads_requested_jobs():
    """汇总装配层：ctx 携带 raw requested_jobs 时，cap 钳制形态透出
    requested_jobs + jobs_limit_reason。"""
    r = {"summary": {"file": "x.gd", "jobs": 8}}
    ctx = {
        "selection_mode": "line",
        "selection_groups": [{"signature": ["a"], "tests": 1, "mutants": 1}],
        "requested_jobs": 16,
        "effective_jobs": 8,
        "chunk_slices": 12,
        "test_selection": {"source": "runtime_mapping"},
        "jobs_cap": 8,
    }
    executor._inject_selection_block(r["summary"], ctx)
    s = r["summary"]
    assert s.get("requested_jobs") == 16
    assert s.get("jobs_limit_reason") == "jobs_cap"
