"""SEE-1720 M-2 余量 — 四个输出面消费具名状态，被上限拦下的腿可区分。

复核 M-2 余量：接缝上有了 `CompletedProcess.gqt_status` 与模块级
`_LAST_RUN_STATUS`，全仓没有一处读取；mutation / measure / gherkin run /
gherkin mutate 的输出里被上限拦下的腿仍是一般失败。contract 337 行还写
mutation 沿用 run_error。

判据：每条面（measure 分片问题、mutation 基线/逐 mutant、gherkin run、
gherkin mutate）的被上限腿各有一条可区分的具名原因，绝不落「正常/通过」。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine, parse
from godot_qa_toolkit.measurement import arms
from godot_qa_toolkit.mutation import runner

REPO = Path(__file__).resolve().parents[2]

ALLOC_STDERR = (
    'ERROR: Parameter "mem" is null.\n'
    "   at: alloc_static (core/os/memory.cpp:114)\n"
)


# ---- 共享分类器（单一出处）----

def test_resource_cap_status_named_for_alloc_death(monkeypatch):
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "4096")
    assert parse.resource_cap_status(-6, ALLOC_STDERR) == "mem_capped"


def test_resource_cap_status_none_without_cap(monkeypatch):
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "0")
    assert parse.resource_cap_status(-6, ALLOC_STDERR) is None
    assert parse.resource_cap_status(0, ALLOC_STDERR) is None


# ---- measure：分片问题分类器具名 ----

def test_arms_classifies_mem_capped_rep(monkeypatch):
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "4096")
    kind, rec = arms._classify_rep_problem(
        {"gqt_status": "mem_capped", "rc": -6, "out": ALLOC_STDERR,
         "timed_out": False}, "shard-1", 600, "src")
    assert kind == "capped"
    assert rec["reason"] == "mem_capped"


def test_arms_gate_wait_rep_is_not_counted_as_ok():
    """等槽超限的 rep rc=None——修前被归「正常」（最危险的方向）。"""
    kind, rec = arms._classify_rep_problem(
        {"gqt_status": "gate_wait_timeout", "rc": None, "out": "",
         "timed_out": False}, "shard-2", 600, "src")
    assert kind == "capped"
    assert rec["reason"] == "gate_wait_timeout"


# ---- mutation：基线/逐 mutant 消费 _LAST_RUN_STATUS ----

def test_runner_shell_raises_named_cap_exception(monkeypatch, tmp_path):
    """caps 走具名异常（不带全局量判定——跨腿泄漏的方向被堵死）。"""
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "4096")
    import subprocess as _sp
    monkeypatch.setattr(runner, "spawn_godot",
                        lambda argv, **k: _sp.CompletedProcess(
                            args=argv, returncode=-6, stdout="",
                            stderr=ALLOC_STDERR))
    monkeypatch.setattr(runner, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(runner, "_godot_project_path", lambda p, k=None: p)
    monkeypatch.setattr(runner, "_ACTIVE_ENV", None)
    monkeypatch.setattr(runner, "_ACTIVE_SCRIPT",
                        "res://addons/gut/gut_cmdln.gd")
    monkeypatch.setattr(runner, "_ACTIVE_GATE_ROOT", None)
    with pytest.raises(runner._GutResourceCap) as ei:
        runner._run_gut_on_project(str(root), timeout_s=600)
    assert ei.value.status == "mem_capped"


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
    res = runner._resource_cap_result("mem_capped", "path/to/a.gd",
                                      tail="")
    assert res is not None
    blob = str(res)
    assert "mem_capped" in blob


# ---- gherkin run / mutate：具名 GherkinRunError + 等槽捕获 ----

def test_gherkin_sites_catch_gate_timeout_and_name_caps():
    for rel in ("src/godot_qa_toolkit/gherkin/run.py",
                "src/godot_qa_toolkit/gherkin/mutate_runner.py"):
        text = (REPO / rel).read_text(encoding="utf-8")
        assert "except GateWaitTimeoutError" in text, rel
        assert "resource_cap_status" in text, rel
        assert "GherkinRunError" in text


# ---- contract 词表同步 ----

def test_contract_names_cap_vocabulary():
    text = (REPO / "docs/contract.md").read_text(encoding="utf-8")
    assert re.search(r"被上限拦下的腿", text), (
        "contract 词表需写明四条输出面的具名原因（M-2 余量）")
    assert "resource_capped" in text or "capped" in text
