"""§SPEC-063：Gherkin 批数同源——不再固定为每个 feature 一个进程（≤18 条）。"""
from __future__ import annotations

from godot_qa_toolkit.measurement.ledger_gherkin_leg import _gherkin_run_options

KEYS_4 = ["f_a", "f_b", "f_c", "f_d"]


def test_auto_width_multi_feature_per_batch():
    """§SPEC-063①：无实测计划无显式宽度 → 交统一计划自动分组。"""
    opts, src = _gherkin_run_options(KEYS_4, shards=None, num_batches=None,
                                     renew_budget_s=None)
    assert opts.gherkin_num_batches is None
    assert src == "auto_width"


def test_explicit_width_batches_keys_by_width():
    """§SPEC-063①：显式宽度 → 批数 = min(宽度, 键数)。"""
    opts, src = _gherkin_run_options(KEYS_4, shards=2, num_batches=None,
                                     renew_budget_s=None)
    assert src == "explicit_width"
    assert opts.gherkin_num_batches == 2


def test_measured_plan_batch_count_still_prioritised():
    opts, src = _gherkin_run_options(KEYS_4, shards=None, num_batches=3,
                                     renew_budget_s=None)
    assert src == "measured_plan"
    assert opts.gherkin_num_batches == 3
