"""§SPEC-064 / B06d-4：账本身份随事实更新——旧身份剔除、披露与不连坐（≤18 条）。

①～⑤各有判别测试：①②经 `refresh_cycle` 闭环真实组装（`run_instrumented`
+ 假执行器出真实形 facts，假 runner 喂给闭环）证明改名/删除一次续新即全
fresh、旧身份剔除且披露；③④经公开写回缝 `ingest_probe_facts`（不连坐与
零命中/显式跳过保留）判别；⑤ Gherkin 场景改名与删除防回归。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.attrmap.ledger_gate import records_state
from godot_qa_toolkit.gutexec.types import RunResult
from godot_qa_toolkit.measurement import ledger_gut_leg

from tests.support import ledger_seed as seed

_ROOMY = {"sampled_at": 0.0, "mem_total_mib": 131072,
          "mem_available_mib": 120000, "cgroup_mem_max_mib": None,
          "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0, "cores": 64}
SA = "res://tests/unit/test_a.gd"
SB = "res://tests/unit/test_b.gd"
FEAT_REL = "addons/gqt_gherkin/features/demo.feature"

SRC_AB = """extends "res://addons/gut/test.gd"

func test_keep() -> void:
	assert_true(true)

func test_old() -> void:
	assert_true(true)
"""

SRC_RENAMED = """extends "res://addons/gut/test.gd"

func test_keep() -> void:
	assert_true(true)

func test_new() -> void:
	assert_true(true)
"""

SRC_DELETED = """extends "res://addons/gut/test.gd"

func test_keep() -> void:
	assert_true(true)
"""


def _seed_two_scripts(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": SRC_AB,
        "tests/unit/test_b.gd": SRC_AB.replace("test_old", "test_b_other")})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, f"{SA}::test_keep", SA, {"prod.gd": [2]}),
        seed.make_rec(root, f"{SA}::test_old", SA, {"prod.gd": [2]}),
        seed.make_rec(root, f"{SB}::test_keep", SB, {"prod.gd": [2]}),
        seed.make_rec(root, f"{SB}::test_b_other", SB, {"prod.gd": [2]}),
    ])
    return proj, root


def _run_legs_for_scripts(root, script_rels, stdout_tests: dict, *,
                          not_run_rels=()):
    """真组装 `run_instrumented`（假执行器模拟进程输出）。"""
    def _exec(slot_root, units, timeout_s, leg_env, leg_id):
        lines = []
        for u in units:
            u = str(u)
            if u in not_run_rels:
                continue
            lines.append(f"{u}\n")
            for tname in stdout_tests.get(u, ()):
                lines.append(f"- {tname}\n[Passed]\n")
        return RunResult(status="passed", rc=0, tail="", stdout="".join(lines),
                         tests_ran=len(units), pass_count=len(units), fail_count=0,
                         executed_scripts=[str(u) for u in units if str(u) not in not_run_rels],
                         evidence={"executed": [str(u) for u in units if str(u) not in not_run_rels],
                                   "pairs": [], "failing": []})

    return ledger_gut_leg.run_instrumented(
        root, ["prod.gd"], list(script_rels), 60, gut_dirs=["res://tests/"],
        run_uuid="u_idr", recipe={"recipe_hash": "u_idr_recipe"},
        shard_width=1, num_batches=1, slot_executor=_exec, machine_snapshot=_ROOMY)


class _FactsRunner:
    def __init__(self, fg, fgh=None):
        self._fg, self._fgh = fg, fgh

    def measure_gut_instrumented(self, *a, **kw):
        return dict(self._fg)

    def measure_gut_uninstrumented(self, *a, **kw):
        return dict(self._fg)

    def measure_gherkin(self, *a, **kw):
        return self._fgh


def _method_idents(root):
    return set(ls.read_heads(root)["method_heads"].keys())


def test_rename_removes_old_identity_discloses_and_once_fresh(tmp_path):
    """①+②：改名 test_old→test_new 后续新一次即全 fresh，旧身份剔除并披露。"""
    proj, root = _seed_two_scripts(tmp_path)
    (proj / "tests/unit/test_a.gd").write_text(SRC_RENAMED, encoding="utf-8")
    fg = _run_legs_for_scripts(
        root, [SA], {SA: ["test_keep", "test_new"]})
    out = lcyc.refresh_cycle(root, files=["tests/unit/test_a.gd"],
                             timeout_s=60, runner=_FactsRunner(fg),
                             selection={"scripts": [SA]})
    assert out["fresh"] is True, "改名后续新一次须全 fresh（不中止）"
    assert records_state(root)["fresh"], "records_state 复检全 fresh"
    heads = _method_idents(root)
    assert f"{SA}::test_old" not in heads, "旧身份记录指针已剔除"
    assert f"{SA}::test_new" in heads and f"{SA}::test_keep" in heads
    assert f"{SA}::test_old" in out["executor"]["removed_identities"], (
        f"续新结果须披露剔除身份: {out['executor'].get('removed_identities')!r}")


def test_delete_method_removes_old_identity_once_fresh(tmp_path):
    """①+②：删掉 test_old 方法后续新一次即全 fresh、旧身份剔除并披露。"""
    proj, root = _seed_two_scripts(tmp_path)
    (proj / "tests/unit/test_a.gd").write_text(SRC_DELETED, encoding="utf-8")
    fg = _run_legs_for_scripts(root, [SA], {SA: ["test_keep"]})
    out = lcyc.refresh_cycle(root, files=["tests/unit/test_a.gd"],
                             timeout_s=60, runner=_FactsRunner(fg),
                             selection={"scripts": [SA]})
    assert out["fresh"] is True and records_state(root)["fresh"]
    assert f"{SA}::test_old" not in _method_idents(root)
    assert f"{SA}::test_old" in out["executor"]["removed_identities"]


def test_repeat_renew_without_new_change_stays_fresh(tmp_path):
    """②补充：剔除后紧接着再续新一次不残留过期（幂等 fresh）。"""
    proj, root = _seed_two_scripts(tmp_path)
    (proj / "tests/unit/test_a.gd").write_text(SRC_DELETED, encoding="utf-8")
    fg = _run_legs_for_scripts(root, [SA], {SA: ["test_keep"]})
    o1 = lcyc.refresh_cycle(root, timeout_s=60, runner=_FactsRunner(fg),
                            selection={"scripts": [SA]})
    assert o1["fresh"] is True and records_state(root)["fresh"]
    o2 = lcyc.refresh_cycle(root, timeout_s=60, runner=_FactsRunner(fg))
    assert o2.get("fresh") is True


def test_unrerun_script_and_unconfirmed_script_not_collateral(tmp_path):
    """③：未重跑脚本 B 与未确认跑完脚本 C 的旧身份原样保留，不进剔除披露；
    同轮确认重跑且删了测试的脚本 A 正常剔除（判别不连坐非空转）。"""
    proj, root = _seed_two_scripts(tmp_path)
    sc = "res://tests/unit/test_c.gd"
    (proj / "tests/unit/test_c.gd").write_text(SRC_AB, encoding="utf-8")
    lwb.ingest_probe_facts(root, {"gut": None, "gherkin": None})
    # C 旧记录直接种入
    rec_c = seed.make_rec(root, f"{sc}::test_keep", sc, {"prod.gd": [2]})
    ls.write_object(root, rec_c)
    ls.merge_heads(root, {"method_heads": {f"{sc}::test_keep": rec_c["key"]}})

    fg = {"test_to_lines": {f"{SA}::test_keep": {"prod.gd": [2]}},
          "verdicts": {f"{SA}::test_keep": {"verdict": "green"}},
          "ran_idents": [f"{SA}::test_keep"],
          # C 头部出现过但 not_run（部分跑未正常收尾）：检验扣除逻辑，
          # 注入「不扣 not_run」变异时 C 的 test_keep 不在 present → 被误剔 → 必红
          "executed_scripts": [SA, sc],
          "not_run": [sc], "timed_out": [sc]}
    removed_out: list = []
    lwb.ingest_probe_facts(root, {"gut": fg, "gherkin": None},
                           removed_out=removed_out)
    assert removed_out == [f"{SA}::test_old"], (
        f"只剔确认重跑且已不存在身份: {removed_out}")
    heads = _method_idents(root)
    assert f"{SB}::test_keep" in heads and f"{SB}::test_b_other" in heads, (
        "未重跑脚本 B 旧身份原样保留（不连坐）")
    assert f"{sc}::test_keep" in heads, (
        "未确认跑完脚本 C 旧身份原样保留（不连坐）")
    assert f"{SA}::test_old" not in heads


def test_zero_hit_and_explicitly_skipped_kept(tmp_path):
    """④：确实执行但零命中的测试（test_to_lines 空表）与显式跳过测试
    （ran_idents/verdicts 有身份）不算「不存在」；只有真消失的被剔。"""
    proj, root = _seed_two_scripts(tmp_path)
    fg = {"test_to_lines": {f"{SA}::test_keep": {"prod.gd": [2]},
                            f"{SA}::test_old": {}},
          "verdicts": {f"{SA}::test_keep": {"verdict": "green"},
                       f"{SA}::test_old": {"verdict": "green"},
                       f"{SA}::test_skipped": {"verdict": "green"}},
          "ran_idents": [f"{SA}::test_keep", f"{SA}::test_old",
                         f"{SA}::test_skipped"],
          "executed_scripts": [SA], "not_run": [], "timed_out": []}
    removed_out: list = []
    lwb.ingest_probe_facts(root, {"gut": fg, "gherkin": None},
                           removed_out=removed_out)
    heads = _method_idents(root)
    assert f"{SA}::test_keep" in heads and f"{SA}::test_old" in heads, (
        "零命中与在场的旧身份保留")
    assert f"{SA}::test_skipped" in heads, "显式跳过测试身份保留"
    assert removed_out == [], f"本轮无真消失身份，不得误剔: {removed_out}"


def test_real_assembly_zero_hit_script_via_run_legs(tmp_path):
    """④+① 在真组装 run_legs 上同测：test_old 从 ran/stdout 消失才被剔，
    test_keep 零命中（test_to_lines 空）保留。"""
    proj, root = _seed_two_scripts(tmp_path)
    (proj / "tests/unit/test_a.gd").write_text(SRC_DELETED, encoding="utf-8")
    fg = _run_legs_for_scripts(root, [SA], {SA: ["test_keep"]})
    removed_out: list = []
    lwb.ingest_probe_facts(root, {"gut": fg, "gherkin": None},
                           removed_out=removed_out)
    assert removed_out == [f"{SA}::test_old"], removed_out
    assert f"{SA}::test_keep" in _method_idents(root)


def _seed_gherkin_project(tmp_path, scenario_text):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src()})
    feats = proj / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True, exist_ok=True)
    (feats / "demo.feature").write_text(scenario_text, encoding="utf-8")
    addon = proj / "addons" / "gqt_gherkin"
    (addon / "validator.gd").write_text("# stub validator\n")
    (addon / "harness.gd").write_text("# stub harness\n")
    root = str(proj)
    return proj, root


FEAT_V1 = """Feature: d

  Scenario: alpha scene
    Given a
    Then b
"""

FEAT_RENAMED = """Feature: d

  Scenario: beta scene
    Given a
    Then b
"""

FEAT_MULTI = """Feature: d

  Scenario: alpha scene
    Given a
    Then b

  Scenario: gamma scene
    Given a
    Then b
"""


def test_gherkin_scenario_rename_regression_once_fresh(tmp_path):
    """⑤a 防回归：Gherkin 场景改名后续新一次全 fresh、旧身份不在 heads。"""
    proj, root = _seed_gherkin_project(tmp_path, FEAT_V1)
    ident1 = "gherkin://feature/demo::test_alpha_20scene_000_0"
    seed.seed_ledger(proj, [seed.make_rec(
        root, ident1, FEAT_REL, {}, lane="test",
        feature_key="demo", feature_path=FEAT_REL)])
    (proj / FEAT_REL).write_text(FEAT_RENAMED, encoding="utf-8")
    new_ident = "gherkin://feature/demo::test_beta_20scene_000_0"
    fgh = {"feature_keys": ["demo"], "feature_rels": {"demo": FEAT_REL},
           "test_to_lines": {new_ident: {}}, "verdicts": {new_ident: {
               "verdict": "green", "classification": None, "script": FEAT_REL}},
           "not_run": [], "feature_rels_extra": {},
           "leg_evidence": {"bundles": 1, "probes_fired": 1, "vacuous": False}}
    out = lcyc.refresh_cycle(root, timeout_s=60,
                             selection={"scripts": ["res://" + FEAT_REL]},
                             runner=_FactsRunner(None, fgh))
    assert out["fresh"] is True and records_state(root)["fresh"]
    assert ident1 not in _method_idents(root)


def test_gherkin_scenario_delete_regression_once_fresh(tmp_path):
    """⑤b 防回归：Gherkin 删掉一个场景后续新一次全 fresh、旧身份不在 heads。"""
    proj, root = _seed_gherkin_project(tmp_path, FEAT_MULTI)
    ident_a = "gherkin://feature/demo::test_alpha_20scene_000_0"
    ident_g = "gherkin://feature/demo::test_gamma_20scene_000_0"
    seed.seed_ledger(proj, [
        seed.make_rec(root, ident_a, FEAT_REL, {}, lane="test",
                      feature_key="demo", feature_path=FEAT_REL),
        seed.make_rec(root, ident_g, FEAT_REL, {}, lane="test",
                      feature_key="demo", feature_path=FEAT_REL),
    ])
    (proj / FEAT_REL).write_text(FEAT_V1, encoding="utf-8")
    fgh = {"feature_keys": ["demo"], "feature_rels": {"demo": FEAT_REL},
           "test_to_lines": {ident_a: {}}, "verdicts": {ident_a: {
               "verdict": "green", "classification": None, "script": FEAT_REL}},
           "not_run": [],
           "leg_evidence": {"bundles": 1, "probes_fired": 1, "vacuous": False}}
    out = lcyc.refresh_cycle(root, timeout_s=60,
                             selection={"scripts": ["res://" + FEAT_REL]},
                             runner=_FactsRunner(None, fgh))
    assert out["fresh"] is True and records_state(root)["fresh"]
    heads = _method_idents(root)
    assert ident_a in heads and ident_g not in heads, (
        f"保留场景在、被删场景旧身份剔除: {sorted(heads)}")
