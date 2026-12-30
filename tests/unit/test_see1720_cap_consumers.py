"""SEE-1720 M-2 余量② — 四个输出面消费具名状态，被上限拦下的腿可区分。

Owner 2026-12-09 09:05 裁决：内存上限整线撤销，等槽/超时线保留。本文件
只钉**等槽上限**（`gate_wait_timeout`）在各输出面的具名消费；被等槽拦下
的腿在 mutation / measure / gherkin run / gherkin mutate 的输出里各有可
区分的具名原因，绝不落「正常/通过」。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_docs_all_info,//:cat_root_all_info,//:cat_src_all_info

import re
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine
from godot_qa_toolkit.measurement import arms
from godot_qa_toolkit.mutation import runner

REPO = Path(__file__).parents[2]


# ---- measure：分片问题分类器具名 ----

def test_arms_gate_wait_rep_is_not_counted_as_ok():
    """等槽超限的 rep rc=None——修前被归「正常」（最危险的方向）。"""
    kind, rec = arms._classify_rep_problem(
        {"gqt_status": "gate_wait_timeout", "rc": None, "out": "",
         "timed_out": False}, "shard-2", 600, "src")
    assert kind == "capped"
    assert rec["reason"] == "gate_wait_timeout"


def test_arms_mem_capped_status_not_classified():
    """内存上限已撤销——mem_capped 状态不得再进分类词表。"""
    kind, _rec = arms._classify_rep_problem(
        {"gqt_status": "mem_capped", "rc": -6, "out": "",
         "timed_out": False}, "shard-3", 600, "src")
    assert kind in ("unattributed", "launch"), kind


# ---- mutation：基线/逐 mutant 消费具名异常 ----

def test_runner_shell_raises_named_cap_exception(monkeypatch, tmp_path):
    """等槽超限走具名异常 `_GutResourceCap`（全局量仅信息性）。"""
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")
    from godot_qa_toolkit.gutexec.types import RunResult

    def _fake_run_once(request):
        return RunResult(status="gate_wait_timeout", rc=None,
                         tail="", label=request.label)

    monkeypatch.setattr(runner, "_gutexec_run_once", _fake_run_once)
    monkeypatch.setattr(runner, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(runner, "_godot_project_path", lambda p, k=None: p)
    monkeypatch.setattr(runner, "_ACTIVE_ENV", None)
    monkeypatch.setattr(runner, "_ACTIVE_SCRIPT",
                        "res://addons/gut/gut_cmdln.gd")
    monkeypatch.setattr(runner, "_ACTIVE_GATE_ROOT", None)
    with pytest.raises(runner._GutResourceCap) as ei:
        runner._run_gut_on_project(str(root), timeout_s=600)
    assert ei.value.status == "gate_wait_timeout"
    assert runner._LAST_RUN_STATUS == "gate_wait_timeout"


def test_cap_consumption_sites_present():
    """消费点接线钉：基线大循环与逐 mutant 各有一段 _GutResourceCap 消费。"""
    text = (REPO / "src/godot_qa_toolkit/mutation/runner.py").read_text(
        encoding="utf-8")
    assert text.count("except _GutResourceCap") >= 2, (
        "基线与逐 mutant 都必须消费具名上限异常")
    armed = (REPO / "src/godot_qa_toolkit/measurement/arms.py").read_text(
        encoding="utf-8")
    assert '"capped"' in armed and "resource_capped_shards" in armed


def test_runner_cap_verdict_helper_names_status():
    res = runner._resource_cap_result("gate_wait_timeout", "path/to/a.gd",
                                      tail="")
    assert res is not None
    blob = str(res)
    assert "gate_wait_timeout" in blob


# ---- gherkin run / mutate：等槽超限具名捕获 ----

def test_gherkin_sites_catch_gate_timeout():
    for rel in ("src/godot_qa_toolkit/gherkin/run.py",
                "src/godot_qa_toolkit/gherkin/mutate_runner.py",
                "src/godot_qa_toolkit/gherkin/suite.py"):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "except GateWaitTimeoutError" in text, rel
        assert "GherkinRunError" in text


# ---- contract 词表同步 ----

def test_contract_names_gate_wait_vocabulary():
    text = (REPO / "docs/contracts/envelope.md").read_text(encoding="utf-8")
    assert "被等槽上限拦下的腿有可区分的具名原因" in text, (
        "contract 词表需写明等槽上限的具名原因（M-2 余量②）")
    assert "gate_wait_timeout" in text
    assert "mem_capped" not in text, (
        "内存上限已撤销——mem_capped 不得留在 contract 词表")
