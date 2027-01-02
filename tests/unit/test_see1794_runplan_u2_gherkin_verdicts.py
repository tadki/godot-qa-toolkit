"""B06d-1 §SPEC-033：Gherkin 腿判定按 feature 精确归属——同名 scenario 不串、
无执行证据不判红、不插桩对照不丢弃（R-8/G-24）。全部依赖注入，零真机零私引。
"""

from __future__ import annotations

from godot_qa_toolkit.measurement.ledger_gherkin_leg import (
    GherkinFeatureLegAdapter, build_gherkin_leg_verdicts, run_gherkin_legs,
)

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
          "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
          "load1": 0.0, "load5": 0.0, "cores": 64}


def _fresh(key: str, scen: list) -> dict:
    return {"test_to_lines": {f"gherkin://feature/{key}::{s}": {"prod.gd": [2]}
                              for s in scen},
            "gherkin_scenarios": {f"gherkin://feature/{key}::{s}": {} for s in scen},
            "test_to_functions": {},
            "leg_evidence": {"bundles": 1, "probes_fired": 2, "vacuous": False},
            "durations": {}}


def test_same_name_scenarios_across_features_do_not_cross():
    """不同 feature 同名 test_name 一红一绿：判定按腿（=feature）隔离，互不误伤。"""
    recs = [
        {"key": "fa", "scenarios": ["gherkin://feature/fa::same_name"],
         "failing": ["same_name"], "launched": True},
        {"key": "fb", "scenarios": ["gherkin://feature/fb::same_name"],
         "failing": [], "launched": True},
    ]
    verdicts, not_run = build_gherkin_leg_verdicts(recs)
    assert verdicts["gherkin://feature/fa::same_name"]["verdict"] == "red"
    assert verdicts["gherkin://feature/fb::same_name"]["verdict"] == "green"
    assert not_run == []


def test_no_execution_evidence_goes_not_run_not_red():
    """腿未确认拉起 → 身份进 not_run、verdicts 不伪造（不再一律判红）。"""
    recs = [{"key": "fk", "scenarios": ["gherkin://feature/fk::s0",
                                        "gherkin://feature/fk::s1"],
             "failing": [], "launched": False}]
    verdicts, not_run = build_gherkin_leg_verdicts(recs)
    assert verdicts == {}
    assert sorted(not_run) == ["gherkin://feature/fk::s0", "gherkin://feature/fk::s1"]


def test_per_feature_legs_precise_and_comparison_kept(tmp_path):
    """端到端（假 leg_executor）：两 feature 同名一红一绿各自判定精确；
    红 feature 的不插桩对照（_cmp）进领域证据不丢弃。"""
    calls = []

    def _leg_exec(root, key, templates, recipe, timeout_s, leg_id):
        calls.append(key)
        if key == "fa":
            return (_fresh("fa", ["same_name"]),
                    [{"rc": 1, "failing_tests": ["same_name"]}],
                    {"fa": {"uninstrumented": "red"}})
        return (_fresh("fb", ["same_name"]),
                [{"rc": 0, "failing_tests": []}], None)

    out = run_gherkin_legs(str(tmp_path), ["fa", "fb"], [], 30,
                           run_uuid="u_gh", shards=2, leg_executor=_leg_exec,
                           machine_snapshot=_ROOMY)
    assert sorted(calls) == ["fa", "fb"], "每腿恰一个 feature"
    assert out["verdicts"]["gherkin://feature/fa::same_name"]["verdict"] == "red"
    assert out["verdicts"]["gherkin://feature/fb::same_name"]["verdict"] == "green"
    assert out["not_run"] == []
    assert out.get("intolerant_comparison") == {"fa": {"uninstrumented": "red"}}
    assert out["feature_keys"] == ["fa", "fb"]
    assert out["parallelism"] == 2


def test_adapter_run_leg_records_wave_and_collect_merges(tmp_path):
    adapter = GherkinFeatureLegAdapter(str(tmp_path), [], None, "u_w",
                                       leg_executor=lambda *a, **k: (
                                           _fresh("fk", ["s0"]),
                                           [{"rc": 0, "failing_tests": []}], None))
    from types import SimpleNamespace

    leg = SimpleNamespace(leg_id="leg-0003", units=["fk"], hooks="none", reps=1)
    wave = {}
    adapter.run_leg(None, leg, wave, 30)
    assert wave["gherkin_legs"]["leg-0003"]["key"] == "fk"
    collected = adapter.collect_wave(None, wave, [])
    assert collected["domain_evidence"]["test_to_lines"]["gherkin://feature/fk::s0"]
    assert collected["verdicts"]["gherkin://feature/fk::s0"]["verdict"] == "green"
