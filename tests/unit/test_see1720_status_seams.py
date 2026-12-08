"""SEE-1720 M-2 — mem_capped / gate_wait_timeout 在接缝处的具名透传。

复核 M-2：两个具名状态只存在于 RunResult.status。`gut run` 把它们报成
run_error（原因表缺项）；shadowio._run_one_gut 与 mutation runner 外壳
在接缝处只取 rc/tail，具名状态丢失。
"""

from __future__ import annotations

import os
import subprocess

import pytest

from godot_qa_toolkit import gutrun
from godot_qa_toolkit.gutexec import engine
from godot_qa_toolkit.mutation import runner
from godot_qa_toolkit.measurement import shadowio

ALLOC_STDERR = (
    'ERROR: Parameter "mem" is null.\n'
    "   at: alloc_static (core/os/memory.cpp:114)\n"
)


def test_status_reasons_cover_resource_caps():
    """`gut run` 原因表必须承载两个具名状态（缺项会落 run_error）。"""
    assert gutrun._STATUS_REASONS.get("mem_capped") == "mem_capped"
    assert gutrun._STATUS_REASONS.get("gate_wait_timeout") == \
        "gate_wait_timeout"


def _mk_proj(tmp_path):
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                        encoding="utf-8")
    return root


def test_shadowio_run_one_gut_attaches_named_status(tmp_path, monkeypatch):
    """shadowio 接缝把 RunResult.status 以 ``gqt_status`` 附着到
    CompletedProcess（消费方只取 rc/tail 不受影响，新消费方可具名）。"""
    root = _mk_proj(tmp_path)
    monkeypatch.setattr(shadowio, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(shadowio, "spawn_godot",
                        lambda argv, **k: subprocess.CompletedProcess(
                            args=argv, returncode=-6, stdout="", stderr=""))
    r, _w = shadowio._run_one_gut(root, ("-gdir=res://tests/",), 600)
    assert getattr(r, "gqt_status", None) == "failed"


def test_shadowio_run_one_gut_names_mem_capped(tmp_path, monkeypatch):
    """上限激活 + alloc 签名 → 接缝处具名 mem_capped（不再只有 rc=-6）。"""
    root = _mk_proj(tmp_path)
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "4096")
    monkeypatch.setattr(shadowio, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(shadowio, "spawn_godot",
                        lambda argv, **k: subprocess.CompletedProcess(
                            args=argv, returncode=-6,
                            stdout="", stderr=ALLOC_STDERR))
    r, _w = shadowio._run_one_gut(root, ("-gdir=res://tests/",), 600)
    assert getattr(r, "gqt_status", None) == "mem_capped"


def test_runner_shell_records_named_status(tmp_path, monkeypatch):
    """mutation 旧外壳在模块级记录最近一次腿的具名状态（rc/tail 契约
    不变，新增 _LAST_RUN_STATUS 供判定面具名披露）。"""
    root = _mk_proj(tmp_path)
    GUT_EVIDENCE = "* test_x\n[Passed]\n"
    monkeypatch.setattr(runner, "spawn_godot",
                        lambda argv, **k: subprocess.CompletedProcess(
                            args=argv, returncode=-6,
                            stdout="", stderr=ALLOC_STDERR))
    monkeypatch.setattr(runner, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(runner, "_godot_project_path", lambda p, k=None: p)
    monkeypatch.setattr(runner, "_ACTIVE_ENV", None)
    monkeypatch.setattr(runner, "_ACTIVE_SCRIPT", "res://addons/gut/gut_cmdln.gd")
    monkeypatch.setattr(runner, "_ACTIVE_GATE_ROOT", None)
    # M-2 余量：caps 走具名异常通道（全局量仅信息性记录，不承载判定）
    import pytest as _pytest
    with _pytest.raises(runner._GutResourceCap) as ei:
        runner._run_gut_on_project(str(root), timeout_s=600)
    assert ei.value.status == "mem_capped"
    assert runner._LAST_RUN_STATUS == "mem_capped"
