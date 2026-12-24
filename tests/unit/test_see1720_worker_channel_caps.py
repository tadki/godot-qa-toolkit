"""SEE-1720 H-5/H-6/M-6（缩减版）— gherkin --worker 引擎与两条 worker
通道的进程形态、槽位占用与等槽超限具名。

- H-5：`_spawn_worker` 经 `engine.spawn_worker_engine` 拉起——独立进程组
  + PDEATHSIG（gqt 死则引擎随亡）；执行期间占槽位、等槽有上限。
- H-6：worker 在自己的进程组里，`_shutdown_worker` 的 killpg 只回收
  worker 组（CLI 不被连带）。
- M-6（缩减版）：mutation worker 通道等槽超限 → 具名 fatal
  `gate_wait_timeout`（不裸穿透）。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest

from godot_qa_toolkit.gutexec import engine, resident, resident


def test_spawn_worker_engine_runs_in_own_session(tmp_path):
    """H-5：spawn_worker_engine 的引擎进程在独立进程组（会话首）。"""
    proc = engine_worker(tmp_path)
    try:
        assert os.getpgid(proc.pid) != os.getpgid(0), (
            "worker engine must run in its own process group")
    finally:
        engine._kill_process_group(proc)
        proc.wait(timeout=10)


def test_worker_engine_dies_when_engine_handle_killed(tmp_path):
    """H-6 语义（引擎层）：killpg 打 worker 自己的组——自拉孙进程一并
    消亡，调用方 CLI 进程不受影响。"""
    marker = "see1720-h6-grandchild"
    script = textwrap.dedent(f"""
        import subprocess, sys, time
        subprocess.Popen([sys.executable, "-c",
                          "import time; time.sleep(30); #{marker}"])
        print("up", flush=True)
        time.sleep(30)
    """)
    src = tmp_path / "worker.py"
    src.write_text(script, encoding="utf-8")
    proc = engine_worker(tmp_path, [sys.executable, str(src), marker])
    try:
        time.sleep(0.6)  # 等孙进程起
        engine._kill_process_group(proc)
        proc.wait(timeout=10)
        deadline = time.monotonic() + 3
        gone = False
        while time.monotonic() < deadline:
            if _marker_pids(marker) == []:
                gone = True
                break
            time.sleep(0.1)
        assert gone, "worker 组内孙进程必须随组消亡"
        assert os.getpid() not in _marker_pids(marker)
    finally:
        for pid in _marker_pids(marker):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def test_pdeathsig_worker_engine(tmp_path):
    """M-4 语义（worker 引擎同享）：gqt 中间进程被 SIGKILL 后引擎随亡。"""
    marker = "see1720-h5-pdeath"
    for pid in _marker_pids(marker):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    driver = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, %r)
        from godot_qa_toolkit.gutexec import engine, resident
        engine.spawn_worker_engine(
            [sys.executable, "-c",
             "import time; time.sleep(20); #{marker}"],
            cwd=%r, env=dict(**{{**__import__("os").environ}}))
        print("up", flush=True)
        time.sleep(30)
    """ % (str(_SRC), str(tmp_path)))
    src = tmp_path / "driver.py"
    src.write_text(driver, encoding="utf-8")
    mid = subprocess.Popen([sys.executable, str(src)],
                           stdout=subprocess.PIPE, text=True)
    try:
        assert mid.stdout.readline().strip() == "up"
        time.sleep(0.5)
        before = _marker_pids(marker)
        assert before, "engine must be alive before kill"
        mid.kill()
        mid.wait(timeout=10)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and _marker_pids(marker):
            time.sleep(0.1)
        assert _marker_pids(marker) == [], (
            f"engine survived gqt SIGKILL: {_marker_pids(marker)}")
    finally:
        for pid in _marker_pids(marker):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


# ---- helpers ----

_SRC = str(__import__("pathlib").Path(__file__).resolve().parents[2] / "src")


def engine_worker(tmp_path, argv=None):
    """经 engine.spawn_worker_engine 拉起一个 bash shim（忽略参数、
    stdin EOF 即退）。"""
    shim = tmp_path / "shim.sh"
    shim.write_text("#!/bin/bash\nread -t 60 || exit 0\nsleep 25\n",
                    encoding="utf-8")
    shim.chmod(0o755)
    return engine.spawn_worker_engine(
        argv if argv is not None else [str(shim)],
        cwd=str(tmp_path), env=dict(os.environ))


def _marker_pids(marker: str) -> list:
    hits = []
    from pathlib import Path as _P
    for entry in _P("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\x00")
        except OSError:
            continue
        if any(marker.encode() in a for a in argv):
            hits.append(int(entry.name))
    return hits


def test_resident_gate_wait_timeout_named_fatal(monkeypatch, tmp_path):
    """M-6：mutation worker 通道等槽超限 → 具名 fatal
    `gate_wait_timeout`（修前 GateWaitTimeoutError 裸穿透 = 红）。"""

    class _FakeSession:
        dead = False
        dead_reason = ""
        leg_timeout_s = 60
        project_root = str(tmp_path)
        # SEE-1802 2B 返修高 4 起 run_leg 读写跨腿额度句柄（闸前取位）。
        _credit_handle = None

        def _mark_dead(self, reason):
            self.dead = True
            self.dead_reason = reason

    sess = _FakeSession()

    class _FakeGate:
        def __init__(self, root, wait_timeout_s=None):
            pass

        def __enter__(self):
            from godot_qa_toolkit.gutexec.engine import GateWaitTimeoutError
            raise GateWaitTimeoutError("gate wait exceeded 0.2s (test)",
                                       cap_s=0.2, source="test")

        def __exit__(self, *exc):
            return False

    import godot_qa_toolkit.mutation.worker_channel as wc
    monkeypatch.setattr(wc, "GlobalGodotGate", _FakeGate)
    # 闸在 run_leg 的 gate.__enter__ 处抛——不触引擎、不触会合协议
    result = resident.WorkerSession.run_leg(
        sess, 1, "res://t.gd", "abc", None, None)
    assert result.fatal is True
    assert "gate_wait_timeout" in result.fatal_reason
    # 残留卫生：run_leg 在闸前已取跨腿额度句柄，按产品 close 语义归还。
    from godot_qa_toolkit.gutexec import perf as _perf
    _perf.session_resident_slot_release(sess._credit_handle)
    sess._credit_handle = None
