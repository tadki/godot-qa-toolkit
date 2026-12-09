"""SEE-1720 §SPEC-003 — 引擎资源硬上限与进程组回收（行为判据）。

机器判据（§SPEC-003）：
- 内存上限内失控引擎被回收、按具名状态上报、不计通过——先用**非 Godot
  进程**（sys.executable）证明上限生效（issue 约束：上限验证不依赖引擎）；
- 超时后**整组回收**——孤儿孙进程不得残留（修前只杀直接子进程）；
- 正常运行 spawn 契约逐位不变（rc/stdout/CompletedProcess 形态）。

上限机制本身是被测行为：本文件用真实进程，不走 spawn 接缝 mock。
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import cold, engine, parse


def _marker_pid(cmdline_marker: str) -> "list[int]":
    """/proc 全表扫描：cmdline 含 marker 的存活 pid 列表（只读探测）。"""
    hits: list[int] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\x00")
        except OSError:
            continue
        if any(cmdline_marker.encode() in a for a in argv):
            hits.append(int(entry.name))
    return hits


def _kill_marker(cmdline_marker: str) -> None:
    for pid in _marker_pid(cmdline_marker):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass



STUCK_PARENT_SCRIPT = textwrap.dedent("""
    import subprocess, sys, time
    marker = sys.argv[1]
    child = subprocess.Popen([sys.executable, "-c",
                              f"import time; time.sleep(30); #{marker}"])
    print(child.pid, flush=True)
    time.sleep(60)
""")


@pytest.fixture
def mem_cap_env(monkeypatch):
    # SEE-1720：内存上限已撤销（Owner 2026-12-09 09:05）——保留空 fixture
    # 以维持其余用例签名；引擎不设内存上限。
    yield


def test_timeout_reclaims_whole_process_group():
    """超时整组回收：孙进程不得残留（修前只杀直接子进程 → 红）。"""
    marker = "see1720-orphan-probe-7f3d"
    _kill_marker(marker)  # 前次红跑残留兜底
    try:
        with tempfile.TemporaryDirectory() as td:
            parent = Path(td) / "stuck_parent.py"
            parent.write_text(STUCK_PARENT_SCRIPT, encoding="utf-8")
            with pytest.raises(subprocess.TimeoutExpired):
                engine.spawn_godot(
                    [sys.executable, str(parent), marker],
                    capture_output=True, text=True, timeout=3)
            time.sleep(0.5)
        assert _marker_pid(marker) == [], (
            f"orphan grandchildren survived timeout: {_marker_pid(marker)}")
    finally:
        _kill_marker(marker)


def test_normal_spawn_contract_unchanged():
    """正常完成形态逐位不变：CompletedProcess/rc/stdout 透传。"""
    r = engine.spawn_godot(
        [sys.executable, "-c", "print('ok')"],
        capture_output=True, text=True, timeout=15)
    assert isinstance(r, subprocess.CompletedProcess)
    assert r.returncode == 0
    assert r.stdout == "ok\n"


def test_run_godot_contract_unchanged():
    """run_godot（查版本/导入原语）正常形态不变。"""
    r = engine.run_godot([sys.executable, "-c", "print('v')"], timeout=15)
    assert isinstance(r, subprocess.CompletedProcess)
    assert r.returncode == 0
    assert r.stdout == "v\n"


# ----------------------------------------------------------------------
# 等槽上限（D-002 动态值）
# ----------------------------------------------------------------------

def test_gate_wait_timeout_named_exception(tmp_path):
    """等槽超限 → 具名 GateWaitTimeoutError（携带上限与来源），不无限等。"""
    gate1 = engine.GlobalGodotGate(str(tmp_path), capacity=1)
    gate1.__enter__()
    try:
        gate2 = engine.GlobalGodotGate(str(tmp_path), capacity=1,
                                       wait_timeout_s=0.3)
        t0 = time.monotonic()
        with pytest.raises(engine.GateWaitTimeoutError) as ei:
            gate2.__enter__()
        assert time.monotonic() - t0 < 5
        assert ei.value.cap_s == 0.3
    finally:
        gate1.__exit__(None, None, None)


def test_gate_reentrancy_after_timeout_error(tmp_path):
    """超限异常后闸不残留半持状态：首个闸仍可正常退出。"""
    holder = engine.GlobalGodotGate(str(tmp_path), capacity=1)
    holder.__enter__()
    try:
        waiter = engine.GlobalGodotGate(str(tmp_path), capacity=1,
                                        wait_timeout_s=0.2)
        with pytest.raises(engine.GateWaitTimeoutError):
            waiter.__enter__()
        assert waiter._fd is None  # 异常路径不泄漏 fd
    finally:
        holder.__exit__(None, None, None)


def test_gate_wait_cap_derivation_dynamic():
    """等槽上限动态推导：显式 env > 规模推导（4×腿超时，地板 60），
    规模不同推出不同上限且来源在场。"""
    monkey = pytest.MonkeyPatch()
    try:
        monkey.delenv(engine.ENV_GATE_WAIT_TIMEOUT_S, raising=False)
        cap, source = engine.resolve_gate_wait_s(540)
        assert cap == 4 * 540 and "540" in source
        cap2, _ = engine.resolve_gate_wait_s(120)
        assert cap2 == 4 * 120 and cap2 != cap
        monkey.setenv(engine.ENV_GATE_WAIT_TIMEOUT_S, "99")
        cap3, source3 = engine.resolve_gate_wait_s(540)
        assert cap3 == 99 and "GQT_GATE_WAIT_TIMEOUT_S" in source3
    finally:
        monkey.undo()


# ----------------------------------------------------------------------
# 冷通道具名状态映射（mem_capped / gate_wait_timeout 不计通过）
# ----------------------------------------------------------------------

ALLOC_FAILURE_STDERR = (
    'ERROR: Parameter "mem" is null.\n'
    "   at: alloc_static (core/os/memory.cpp:114)\n"
)


def _run_once_with(rc: int, stderr: str) -> "cold.RunResult":
    req = cold.RunRequest(
        project_root="/tmp/see1720-nonexistent", timeout_s=600,
        raw_gut_args=("-gdir=res://tests/",),
        spawn=lambda argv, **k: subprocess.CompletedProcess(
            args=["godot"], returncode=rc, stdout="", stderr=stderr),
        command=lambda: "godot", project_path=lambda root: root,
        gate=engine.GlobalGodotGate)
    return cold.run_once(req)


def test_run_once_maps_gate_wait_timeout(mem_cap_env):
    """等槽超限在冷通道转具名状态：rc=None、evidence 带上限与来源。"""
    monkey = pytest.MonkeyPatch()
    monkey.setattr(cold, "_require_std_preconditions", lambda req: None)
    try:
        req = cold.RunRequest(
            project_root="/tmp/see1720-nonexistent", timeout_s=600,
            raw_gut_args=("-gdir=res://tests/",),
            spawn=lambda argv, **k: pytest.fail("must not spawn"),
            command=lambda: "godot", project_path=lambda root: root,
            gate=_TimedOutGate)
        res = cold.run_once(req)
    finally:
        monkey.undo()
    assert res.status == "gate_wait_timeout", f"got {res.status}"
    assert res.rc is None
    assert res.evidence.get("gate_wait_timeout_s") == 7.0
    assert "gate" in res.evidence.get("gate_wait_source", "").lower() or \
        res.evidence.get("gate_wait_source")


class _TimedOutGate:
    """进闸即抛具名等槽超限的假闸（验证冷通道映射，不验证闸本体）。"""

    def __init__(self, project_root, wait_timeout_s=None):
        self.project_root = project_root

    def __enter__(self):
        raise engine.GateWaitTimeoutError(
            "gate wait exceeded 7.0s (test)", cap_s=7.0,
            source="test-fixed")

    def __exit__(self, *exc):
        return False


# ----------------------------------------------------------------------
# 常驻 worker 拉起：独立进程组（可整组回收）
# ----------------------------------------------------------------------

MIDDLE_SPAWNER = textwrap.dedent("""
    import sys, threading, time
    sys.path.insert(0, %r)
    from godot_qa_toolkit.gutexec import engine
    marker = sys.argv[1]

    def _run():
        try:
            engine.spawn_godot(
                [sys.executable, "-c",
                 "import time; time.sleep(15); #%%s" %% marker],
                capture_output=True, text=True, timeout=60)
        except Exception:
            pass

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        hits = []
        for e in __import__("pathlib").Path("/proc").iterdir():
            if not e.name.isdigit():
                continue
            try:
                if any(marker.encode() in a for a in
                       (e / "cmdline").read_bytes().split(b"\\x00")):
                    hits.append(e.name)
            except OSError:
                pass
        if len(hits) >= 1:
            print("ENGINE_UP", flush=True)
            break
        time.sleep(0.05)
    time.sleep(30)
""" % str(Path(__file__).resolve().parents[2] / "src"))


def test_engine_dies_with_gqt_process():
    """M-4：gqt 进程被 SIGKILL 后引擎不得残留（独立 session 反而使
    调用方按组杀不再连带引擎 → 引擎挂 PR_SET_PDEATHSIG 随父消亡）。"""
    marker = "see1720-m4-pdeath-red"
    _kill_marker(marker)
    try:
        with tempfile.TemporaryDirectory() as td:
            middle = Path(td) / "middle.py"
            middle.write_text(MIDDLE_SPAWNER, encoding="utf-8")
            proc = subprocess.Popen(
                [sys.executable, str(middle), marker],
                stdout=subprocess.PIPE, text=True)
            line = proc.stdout.readline().strip()
            assert line == "ENGINE_UP", line
            time.sleep(0.3)
            os.kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and _marker_pid(marker):
                time.sleep(0.1)
        assert _marker_pid(marker) == [], (
            f"engine survived gqt SIGKILL: {_marker_pid(marker)}")
    finally:
        _kill_marker(marker)


def test_resident_worker_runs_in_own_process_group(tmp_path):
    """spawn_resident_worker 的引擎在自己会话/进程组（可 killpg 整组回收）。"""
    out_fh = open(tmp_path / "worker-log.txt", "w", encoding="utf-8")
    try:
        proc = engine.spawn_resident_worker(
            [sys.executable, "-c",
             "import time,sys; time.sleep(4); print('w', flush=True)"],
            cwd=str(tmp_path), env=dict(os.environ), stdout_fh=out_fh)
        try:
            own = os.getpgid(0)
            child_pg = os.getpgid(proc.pid)
            assert child_pg != own, (
                "resident worker must run in its own process group")
        finally:
            # 修前 worker 与本进程同组：killpg 会自杀——仅独立组才整组回收。
            child_pg_now = os.getpgid(proc.pid)
            if child_pg_now != os.getpgid(0):
                try:
                    os.killpg(child_pg_now, signal.SIGKILL)
                except OSError:
                    pass
            else:
                proc.kill()
            proc.wait(timeout=10)
    finally:
        out_fh.close()


def test_pdeathsig_handle_prepared_outside_preexec():
    """M-5：prctl 句柄必须在模块导入期预备（preexec 里 import 在多线程
    父进程下可能死锁）；glibc 环境该位必须就绪，且 preexec 源内不再 import。"""
    import inspect
    assert engine._PDEATHSIG_READY is True
    assert engine._LIBC is not None
    src = inspect.getsource(engine._engine_spawn_preexec)
    assert "import ctypes" not in src and "CDLL" not in src, (
        "preexec 内不得 import/取句柄（fork 安全，SEE-1720 M-5）")
