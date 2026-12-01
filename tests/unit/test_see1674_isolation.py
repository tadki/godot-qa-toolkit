"""SEE-1674 M2 §SPEC-019 — 隔离回退口：一次性 user:// 目录建不出 → 具名失败。

判据（秒级、无引擎）：
- worker 路径：make_user_dir 失败 → WorkerSession（经 run_leg 惰性启动）
  抛具名 IsolationProvisionError；Popen 零调用（引擎拉起前失败）；闸未
  持有（放槽完成）；
- 不标成 slot provisioning failed（具名 headline 独立）。
"""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import inject as inject_mod
from godot_qa_toolkit.mutation import worker_channel
from godot_qa_toolkit.mutation.inject import IsolationProvisionError
from godot_qa_toolkit.mutation.worker_session import WorkerSession


class TestWorkerStartNamedFailure:
    def test_run_leg_raises_named_error_no_popen_gate_released(
            self, tmp_path, monkeypatch):
        """worker 路径：mkdtemp(gqt-user-) 失败 → 具名异常；引擎零拉起；
        闸退出（未持有）。注入打在真 mkdtemp 调用点。"""
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text("config_version=5\n")
        slot_root = tmp_path / "slot"
        slot_root.mkdir()
        real_mkdtemp = inject_mod.tempfile.mkdtemp

        def boom(prefix=None, *a, **k):
            if prefix == "gqt-user-":
                raise OSError("simulated: no space left on device")
            return real_mkdtemp(prefix, *a, **k)

        monkeypatch.setattr(inject_mod.tempfile, "mkdtemp", boom)
        gate_events = []

        class _GateSpy:
            def __init__(self, *a, **k):
                gate_events.append("init")

            def __enter__(self):
                gate_events.append("enter")
                return self

            def __exit__(self, *a):
                gate_events.append("exit")
                return False

        monkeypatch.setattr(worker_channel, "GlobalGodotGate", _GateSpy)
        popen_calls = []
        monkeypatch.setattr(worker_channel.subprocess, "Popen",
                            lambda *a, **k: popen_calls.append(a))
        monkeypatch.setattr(inject_mod, "mutant_env",
                            lambda cfg_fs, user_dir: ({}, cfg_fs))
        sess = WorkerSession(str(slot_root), str(proj), "linux",
                             leg_timeout_s=30)
        with pytest.raises(IsolationProvisionError) as exc:
            sess.run_leg(0, "res://x.gd", "sha", [], "res://tests/")
        assert "isolation" in str(exc.value)
        assert "slot provisioning" not in str(exc.value).lower()
        assert popen_calls == [], "引擎拉起必须为 0（失败先于 Popen）"
        assert gate_events.count("enter") == gate_events.count("exit"), \
            "闸必须退出（未持有）"
        assert sess.state.proc is None

    def test_cold_headline_is_not_slot_provisioning(self, monkeypatch):
        """具名 headline 独立于 SlotProvisionError——异常类型与文案分离。"""
        monkeypatch.setattr(inject_mod.tempfile, "mkdtemp",
                            lambda *a, **k: (_ for _ in ()).throw(
                                OSError("boom")))
        with pytest.raises(IsolationProvisionError) as exc:
            inject_mod.make_user_dir()
        msg = str(exc.value)
        assert "user:// isolation provisioning failed" in msg
        assert "slot provisioning" not in msg.lower()
        assert "shared user://" in msg, "文案必须说明拒绝共享目录"
