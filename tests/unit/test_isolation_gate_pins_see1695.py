"""SEE-1695 §SPEC-028（M5 hardener）：运行态门 fail-loud 决策逻辑与 G5
探针写侧的负对照钉。

- 空切片（standalone / order 两分支）必须具名 EMPTY-SLICE 且 rc=2——
  静默 rc=0 是第七轮 CI 实证的覆盖缺口吞没通道；
- 收集进程 rc≠0 与空收集都必须具名 SystemExit（消息区分两分支）；
- G5 探针协议钩子必须把「用例内 env 直写」与「登记全局**原地**修改」
  都落进账本（写侧可见性：读侧汇总已由 test_isolation_runner_gate 钉）。
子进程边界用 CompletedProcess 测试替身——钉的是判定逻辑的契约面。
"""

from __future__ import annotations

import json
import subprocess
import types

import pytest

from tests.ci import isolation_runner as runner


def test_standalone_empty_slice_named_fail(capsys):
    """standalone 空切片：必须 EMPTY-SLICE 具名 + rc=2（不得静默 rc=0）。"""
    args = types.SimpleNamespace(slice="3:4")
    rc = runner._run_standalone_slice(args, None, [], "head", None)
    assert rc == 2, rc
    assert "EMPTY-SLICE" in capsys.readouterr().err


def test_order_empty_targets_named_fail(capsys):
    """order 空轮：与 standalone 同款 fail-loud——EMPTY-SLICE 具名 + rc=2。"""
    args = types.SimpleNamespace(slice="2:3")
    rc = runner._run_order_unit(args, None, "forward1", [], "head")
    assert rc == 2, rc
    err = capsys.readouterr().err
    assert "EMPTY-SLICE" in err and "forward1" in err


def test_collect_collection_error_named_with_stderr_tail(monkeypatch):
    """收集进程 rc≠0：必须具名携带退出码与 stderr 尾迹（静默短收集让
    位置分片切空、覆盖缺口被吞）。"""
    def _fake_run(*_a, **_k):
        return subprocess.CompletedProcess(args=[], returncode=2,
                                           stdout="", stderr="boom at line 1")
    monkeypatch.setattr(runner.subprocess, "run", _fake_run)
    with pytest.raises(SystemExit) as ei:
        runner.collect_marked_nodeids(None, {}, 60)
    assert "collection rc=2" in str(ei.value), str(ei.value)
    assert "boom at line 1" in str(ei.value), str(ei.value)


def test_collect_zero_nodeids_named(monkeypatch):
    """收集 rc=0 但零标记条目：必须具名（不得静默返回空切片来源）。"""
    def _fake_run(*_a, **_k):
        return subprocess.CompletedProcess(args=[], returncode=0,
                                           stdout="", stderr="")
    monkeypatch.setattr(runner.subprocess, "run", _fake_run)
    with pytest.raises(SystemExit) as ei:
        runner.collect_marked_nodeids(None, {}, 60)
    assert "no marked nodeids" in str(ei.value), str(ei.value)


def test_probe_hook_records_env_write_and_inplace_globals(tmp_path,
                                                          monkeypatch):
    """G5 探针写侧可见性：用例协议窗内的 env 直写与登记全局**原地**
    修改（不重新绑定）都必须进账本——快照取 _canonical 字符串（不可变
    形态），原地修改前后再比对仍见差异；引用形态快照会盲。"""
    import tests.ci.isolation_probe as probe_mod

    report = tmp_path / "probe.jsonl"
    probe_mod.probe = probe_mod._Probe(str(report))
    try:
        from godot_qa_toolkit.mutation import runner

        item = types.SimpleNamespace(
            nodeid="tests/unit/test_pins.py::test_inplace")
        gen = probe_mod.pytest_runtest_protocol(item, None)
        next(gen)  # before 快照（协议窗开）
        monkeypatch.setenv("GQT_PIN_PROBE", "1")
        runner._FACE_SCRIPT_BY_BASENAME["pin-inplace-key"] = "v"
        with pytest.raises(StopIteration):
            next(gen)  # after 快照 + 落账本
    finally:
        from godot_qa_toolkit.mutation import runner

        runner._FACE_SCRIPT_BY_BASENAME.pop("pin-inplace-key", None)
        probe_mod.probe = None
    recs = [json.loads(ln) for ln in
            report.read_text(encoding="utf-8").splitlines() if ln.strip()]
    cases = [r for r in recs if r.get("kind") == "case"]
    assert len(cases) == 1, recs
    assert cases[0]["nodeid"] == "tests/unit/test_pins.py::test_inplace"
    assert cases[0]["env_diff"].get("GQT_PIN_PROBE") == [None, "1"], cases[0]
    assert cases[0]["globals_diff"] == [
        "godot_qa_toolkit.mutation.runner._FACE_SCRIPT_BY_BASENAME"], \
        cases[0]
