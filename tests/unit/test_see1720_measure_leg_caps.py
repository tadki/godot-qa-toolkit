"""SEE-1720 M-2 余量② — measure 六处引擎腿消费具名上限状态。

复核 M-2 余量②：增量的逐脚本腿、feature 臂、未插桩对照腿、诊断两条腿、
feature 对照、懒基线——被内存/等槽上限拦下时是一般失败（fail-closed 但
无可区分具名原因）。判据：每条腿的输出形态里都有具名原因（gqt_status
字段 / 前缀标记 / 具名 MeasurementError），不计通过。
"""

from __future__ import annotations

import subprocess

import pytest

from godot_qa_toolkit.measurement import (arms, diagnose, increment_runner,
                                          baseline, orchestrator,
                                          shadowio)

ALLOC_STDERR = (
    'ERROR: Parameter "mem" is null.\n'
    "   at: alloc_static (core/os/memory.cpp:114)\n"
)


def _capped_proc(rc=-6):
    return subprocess.CompletedProcess(args=["godot"], returncode=rc,
                                       stdout="", stderr=ALLOC_STDERR)


def _patch_leg(monkeypatch, module, name="CompletedProcess"):
    def _fake(root, args, timeout_s, env=None, gate_root=None):
        p = _capped_proc()
        p.gqt_status = "gate_wait_timeout"
        return p, 0.0
    monkeypatch.setattr(module, "_run_one_gut", _fake)


def test_increment_per_script_leg_carries_status(tmp_path, monkeypatch):
    """逐脚本腿：record 带 gqt_status=mem_capped（rc≠0 已 fail-closed）。"""
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")
    _patch_leg(monkeypatch, increment_runner)  # 模块级绑定：patch 消费方命名空间
    rec = increment_runner._rerun_one(root, "s-0001", [], 60,
                                      str(tmp_path / "xdg"))
    assert rec.get("gqt_status") == "gate_wait_timeout", rec


def test_increment_compare_leg_names_cap(tmp_path, monkeypatch):
    """未插桩对照腿：error 具名（修前 None，rc=-6 只按一般红处理）。"""
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")
    _patch_leg(monkeypatch, shadowio)
    out = increment_runner.run_uninstrumented_gut_scripts(
        root, [], ["x"], 60)
    assert "gate_wait_timeout" in (out["x"].get("error") or ""), out


def test_diagnose_baseline_leg_carries_status(tmp_path, monkeypatch):
    """诊断基线腿：记录带 gqt_status。"""
    _patch_leg(monkeypatch, diagnose)
    rec = diagnose._diagnose_baseline_leg(tmp_path, [], 60, None, "k")
    assert rec.get("gqt_status") == "gate_wait_timeout"


def test_diagnose_stage_leg_marks_cap_in_output(tmp_path, monkeypatch):
    """诊断 stage 腿（4 元组契约不变）：输出前缀具名标记。"""
    def _fake(root, args, timeout_s):
        p = _capped_proc()
        p.gqt_status = "gate_wait_timeout"
        return p, 0.0
    (tmp_path / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")
    monkeypatch.setattr(diagnose, "_run_one_gut", _fake)
    started = {"files": {}, "project_godot": "config_version=5\n"}
    timed_out, out, rc, wall = diagnose._diagnose_run_flags_leg(
        tmp_path, [], 60, backup_dir=tmp_path, started=started,
        instrumented={})
    assert rc < 0
    assert "[gate_wait_timeout]" in out


def test_arms_feature_compare_leg_names_cap(tmp_path, monkeypatch):
    """arms feature 对照：executions 记录带 error 具名 + gqt_status。"""
    root = tmp_path / "proj"
    gh = root / "addons" / "gqt_gherkin"
    (gh / "features").mkdir(parents=True)
    (gh / "features" / "probe.feature").write_text(
        "Feature: probe\n"
        "  Scenario: probe hits cap\n"
        "    Given the game boots\n"
        "    When the player likes a heart\n"
        "    Then likes increase by one\n", encoding="utf-8")
    (gh / "schema.json").write_text(
        '{"schema": "gqt-gherkin-addon/1.0", "requires_gqt": "v0.4.3", '
        '"testing_api": "see1468-gherkin/2"}', encoding="utf-8")
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")

    def _fake(project_root, args, timeout_s, env=None, gate_root=None):
        p = _capped_proc()
        p.gqt_status = "gate_wait_timeout"
        return p, 0.0
    monkeypatch.setattr(shadowio, "_run_one_gut", _fake)
    import godot_qa_toolkit.measurement.arms as arms_mod
    src_fn = None
    src_fn = getattr(arms_mod, "_gherkin_uninstrumented_comparison")
    result = src_fn(root, ["probe"], 60)
    executions = result.get("executions") or []
    assert executions and executions[-1].get("gqt_status") == "gate_wait_timeout"
    assert "gate_wait_timeout" in (executions[-1].get("error") or "")


def test_lazy_baseline_names_cap(tmp_path, monkeypatch):
    """懒基线：被上限拦下 → 具名 MeasurementError（修前为一般
    no-run-stream 文案）。"""
    def _fake(project_root, args, timeout_s):
        p = _capped_proc()
        p.gqt_status = "gate_wait_timeout"
        return p, 0.0
    # P4b（r2.7）：acquire_lazy_baseline 唯一实现迁 measurement/baseline
    # ——替身打点随迁到被调方真实查找的 baseline 命名空间（直调经
    # orchestrator 再导出命中同一函数对象）。
    monkeypatch.setattr(baseline, "_run_one_gut", _fake)
    with pytest.raises(Exception) as ei:
        orchestrator.acquire_lazy_baseline(tmp_path, [], 60)
    assert "gate_wait_timeout" in str(ei.value)
