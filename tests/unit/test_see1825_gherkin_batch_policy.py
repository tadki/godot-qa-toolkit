"""§SPEC-063：Gherkin 批数同源——不再固定为每个 feature 一个进程（≤18 条）。"""
from __future__ import annotations

from godot_qa_toolkit.measurement.ledger_gherkin_leg import gherkin_run_options

KEYS_4 = ["f_a", "f_b", "f_c", "f_d"]


def test_auto_width_multi_feature_per_batch():
    """§SPEC-063①：无实测计划无显式宽度 → 交统一计划自动分组。"""
    opts, src = gherkin_run_options(KEYS_4, shards=None, num_batches=None,
                                    renew_budget_s=None)
    assert opts.gherkin_num_batches is None
    assert src == "auto_width"


def test_explicit_width_batches_keys_by_width():
    """§SPEC-063①：显式宽度 → 批数 = min(宽度, 键数)。"""
    opts, src = gherkin_run_options(KEYS_4, shards=2, num_batches=None,
                                    renew_budget_s=None)
    assert src == "explicit_width"
    assert opts.gherkin_num_batches == 2


def test_measured_plan_batch_count_still_prioritised():
    opts, src = gherkin_run_options(KEYS_4, shards=None, num_batches=3,
                                    renew_budget_s=None)
    assert src == "measured_plan"
    assert opts.gherkin_num_batches == 3


def test_public_entry_width_two_runs_two_cold_batches_all_features_accounted(tmp_path):
    """R5 判别（公开入口）：四个 feature、显式宽二 → 恰两个冷进程（每批
    多 feature），批数来源如实披露；测试缝（leg_executor）每腿只跑一个
    feature 时，批内其余 feature 如实进 not_run，绝不静默丢。"""
    from godot_qa_toolkit.measurement.ledger_gherkin_leg import run_gherkin_legs

    calls: list = []

    def seam(root, key, templates, recipe, timeout_s, leg_id):
        calls.append(str(key))
        return {"fresh": {}, "executions": [], "comparison": None}

    facts = run_gherkin_legs(str(tmp_path), KEYS_4, [], 60, run_uuid="u_r5",
                             leg_executor=seam, shards=2)
    assert facts["gherkin_batch_source"] == "explicit_width", (
        f"批数来源披露必须为真值: {facts.get('gherkin_batch_source')!r}")
    assert facts["gherkin_num_batches"] == 2, facts.get("gherkin_num_batches")
    assert sorted(facts["leg_sizes"].values()) == [2, 2], facts["leg_sizes"]
    assert len(calls) == 2, f"宽二 → 恰两个冷进程: {calls}"
    ran = set(calls)
    not_run = set(facts.get("not_run") or ())
    accounted = ran | {n.partition("::")[0].removeprefix("gherkin://feature/")
                       for n in not_run}
    assert accounted == set(KEYS_4), (
        f"批内其余 feature 必须进 not_run，不得静默丢: ran={ran} not_run={not_run}")
