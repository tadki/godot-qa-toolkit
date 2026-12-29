"""B06d-1 §SPEC-034（RP-G4）：续新闭环并发/分片/预算参数真实生效并被如实汇报。

参数 > env > 默认 6/4 与 ``map_contract`` 同源；``shard_width``/``gherkin_shards``
传 1 恒串行；``renew_budget_s`` 总预算耗尽具名退出且不写回；``outcome["parallelism"]``
等于执行适配器实收生效值。全部假 runner 注入，零真机零私引。
"""

from __future__ import annotations

import pytest

from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapContractError

from tests.support import ledger_seed as seed


class _RecordingRunner:
    """记录 legs 收到的参数并按脚本产出绿 facts（可注入 facts 生效并发值）。"""

    def __init__(self, facts_gut_parallelism=None, facts_gh_parallelism=None,
                 gut_delay_s: float = 0.0):
        self.calls = {"inst": [], "uninst": [], "gh": []}
        self.facts_gut_parallelism = facts_gut_parallelism
        self.facts_gh_parallelism = facts_gh_parallelism
        self.gut_delay_s = gut_delay_s

    def _payload(self, script_res_list):
        t2l = {f"{s}::test_a": {"prod.gd": [2]} for s in script_res_list}
        return {"probe_measured": False, "test_to_lines": t2l, "script_to_lines": {},
                "test_to_functions": {}, "script_to_functions": {},
                "verdicts": {i: {"verdict": "green"} for i in t2l},
                "ran_idents": sorted(t2l),
                "executed_scripts": sorted({i.partition("::")[0] for i in t2l}),
                "not_run": [], "timed_out": []}

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, **kw):
        import time as _t

        _t.sleep(self.gut_delay_s)
        self.calls["inst"].append(dict(kw))
        p = self._payload(list(script_names))
        p["probe_measured"] = True
        p["leg_evidence"] = {"bundles": 1, "probes_fired": 3, "vacuous": False}
        if self.facts_gut_parallelism is not None:
            p["parallelism"] = self.facts_gut_parallelism
        return p

    def measure_gut_uninstrumented(self, project_root, script_rels,
                                   timeout_s, **kw):
        self.calls["uninst"].append(dict(kw))
        p = self._payload([s if s.startswith("res://") else "res://" + s
                           for s in script_rels])
        if self.facts_gut_parallelism is not None:
            p["parallelism"] = self.facts_gut_parallelism
        return p

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, **kw):
        self.calls["gh"].append(dict(kw))
        t2l = {f"gherkin://feature/{k}::s0": {"prod.gd": [2]} for k in feature_keys}
        return {"test_to_lines": t2l, "test_to_functions": {},
                "verdicts": {i: {"verdict": "green"} for i in t2l},
                "feature_keys": list(feature_keys), "feature_rels": {},
                "not_run": [], "leg_evidence": {"bundles": 1, "probes_fired": 2,
                                                "vacuous": False},
                "parallelism": self.facts_gh_parallelism}


def _proj(tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "res://tests/unit/test_a.gd::test_a", "res://tests/unit/test_a.gd",
        {"prod.gd": [2]})])
    return proj, root


def test_shard_width_controls_workers_and_reported_effective(tmp_path, monkeypatch):
    monkeypatch.delenv("GQT_MAP_SHARD_WIDTH", raising=False)
    monkeypatch.delenv("GQT_MAP_GHERKIN_SHARDS", raising=False)
    proj, root = _proj(tmp_path)
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")

    runner1 = _RecordingRunner()
    out1 = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                              shard_width=1, runner=runner1)
    assert runner1.calls["inst"][0]["workers"] == 1, "传 1 即恒串行（RP-G4）"
    assert out1["parallelism"]["gut_parallelism"] == 1
    assert out1["parallelism"]["shard_width_source"] == "parameter shard_width=1"

    runner4 = _RecordingRunner()
    lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                       shard_width=4, runner=runner4)
    assert runner4.calls["inst"][0]["workers"] == 4


def test_env_resolution_same_source_and_param_overrides_env(tmp_path, monkeypatch):
    proj, root = _proj(tmp_path)
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    monkeypatch.setenv("GQT_MAP_SHARD_WIDTH", "5")
    monkeypatch.setenv("GQT_MAP_GHERKIN_SHARDS", "3")

    runner_env = _RecordingRunner()
    out_env = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                                 runner=runner_env)
    assert runner_env.calls["inst"][0]["workers"] == 5
    assert out_env["parallelism"]["shard_width_source"] == \
        "explicit env GQT_MAP_SHARD_WIDTH=5"

    runner_param = _RecordingRunner()
    lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60, shard_width=2,
                       runner=runner_param)
    assert runner_param.calls["inst"][0]["workers"] == 2, "显式参数优先于 env"

    # 默认 6（无参数无 env）与 gherkin 默认 4
    monkeypatch.delenv("GQT_MAP_SHARD_WIDTH", raising=False)
    monkeypatch.delenv("GQT_MAP_GHERKIN_SHARDS", raising=False)
    runner_def = _RecordingRunner()
    out_def = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                                 runner=runner_def)
    assert runner_def.calls["inst"][0]["workers"] == 6
    assert out_def["parallelism"]["shard_width"] == 6
    assert out_def["parallelism"]["gherkin_shards"] == 4


def test_outcome_parallelism_equals_adapter_received_effective(tmp_path, monkeypatch):
    monkeypatch.delenv("GQT_MAP_SHARD_WIDTH", raising=False)
    proj, root = _proj(tmp_path)
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    # perf 预算把请求钳到 2（facts 如实回报生效值 2），outcome 必须等于实收 2（RP-G4）
    runner = _RecordingRunner(facts_gut_parallelism=2, facts_gh_parallelism=2)
    out = lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60,
                             shard_width=8, runner=runner)
    assert runner.calls["inst"][0]["workers"] == 8
    assert out["parallelism"]["gut_parallelism"] == 2
    # 本场景选测无 feature → 无 Gherkin 腿实收，回报请求默认值
    assert out["parallelism"]["gherkin_parallelism"] == 4
    assert runner.calls["gh"] == []


def test_renew_budget_exhaustion_named_exit_without_writeback(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "addons/gqt_gherkin/features/demo.feature": "Feature: demo\n  Scenario: s0\n"})
    root = str(proj)
    gh_rec = ls.make_record(root, lane="test", arm="gherkin",
                            identity="gherkin://feature/demo::t1",
                            script="res://addons/gqt_gherkin/features/demo.feature",
                            lines={"prod.gd": [2]}, feature_key="demo",
                            feature_path="addons/gqt_gherkin/features/demo.feature")
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        gh_rec])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    # GUT 腿烧掉全部预算 → Gherkin 腿开跑前预算耗尽具名退出
    runner = _RecordingRunner(gut_delay_s=1.1)
    with pytest.raises(MapContractError) as ei:
        lcyc.refresh_cycle(root, files=["prod.gd"], timeout_s=60, renew_budget_s=1,
                           runner=runner)
    assert "budget exhausted" in str(ei.value)
    # 不写回：账本保持改动前的记录与 stale 状态
    st = ls.current_records(root)
    assert any(r["identity"] == "res://tests/unit/test_a.gd::test_a" for r in st)
    assert le.freshness_state(root).get("fresh") is not True
