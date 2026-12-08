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


HOG_SCRIPT = textwrap.dedent("""
    import sys, time
    ceiling = int(sys.argv[1])
    chunks = []
    # 自带 1.5 GiB 自保顶：无 gqt 上限时红而不危机器（不重演 OOM 事故）。
    safe_top = min(ceiling, 1536)
    deadline = time.monotonic() + 12
    try:
        while time.monotonic() < deadline:
            if sum(len(c) for c in chunks) >= safe_top * 1024 * 1024:
                print("HOG_SELF_CAPPED")
                sys.exit(0)
            chunks.append(b"x" * (8 * 1024 * 1024))
        print("HOG_TIMEOUT")
        sys.exit(0)
    except MemoryError:
        print("HOG_MEMORY_ERROR")
        sys.exit(3)
""")

MMAP_VA_SCRIPT = textwrap.dedent("""
    import mmap, os, sys, tempfile
    # H-1 口径判别：文件后端 mmap 撑大虚拟地址空间、匿名内存很小。
    # AS 口径把 VA 计入 → 256MiB 上限下 mmap 直接失败；DATA 口径只算
    # 私有匿名 → 放行（正常引擎的 VA 峰值大头正是这类映射）。
    path = sys.argv[1]
    target = int(sys.argv[2]) * 1024 * 1024
    with open(path, "w+b") as f:
        f.truncate(target)
        try:
            m = mmap.mmap(f.fileno(), 0)
        except (OSError, ValueError) as e:
            print("MMAP_REFUSED", flush=True)
            sys.exit(4)
        m[0:1024] = b"x" * 1024
    print("MMAP_OK", flush=True)
    sys.exit(0)
""")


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
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "256")


def test_mem_cap_bounds_runaway_process(mem_cap_env):
    """失控进程在上限内被拦（非 Godot 证明）：MemoryError 退出而非吃满。"""
    with tempfile.TemporaryDirectory() as td:
        hog = Path(td) / "hog.py"
        hog.write_text(HOG_SCRIPT, encoding="utf-8")
        r = engine.spawn_godot(
            [sys.executable, str(hog), "256"],
            capture_output=True, text=True, timeout=25)
    assert r.returncode == 3, f"hog exit={r.returncode} out={r.stdout!r}"
    assert "HOG_MEMORY_ERROR" in (r.stdout or "")


def test_mem_cap_counts_anonymous_not_virtual(mem_cap_env):
    """H-1 口径：上限 = 匿名内存（RLIMIT_DATA）。文件后端 1.5GiB mmap
    在 256MiB 上限下必须放行（AS 口径计入 VA → 红）。"""
    with tempfile.TemporaryDirectory() as td:
        script = Path(td) / "va_hog.py"
        script.write_text(MMAP_VA_SCRIPT, encoding="utf-8")
        backing = Path(td) / "backing.bin"
        r = engine.spawn_godot(
            [sys.executable, str(script), str(backing), "1536"],
            capture_output=True, text=True, timeout=25)
    assert r.returncode == 0, (
        f"VA-only mapping must not trip the anonymous-memory cap: "
        f"rc={r.returncode} out={r.stdout!r} err={r.stderr!r}")
    assert "MMAP_OK" in (r.stdout or "")


def test_mem_cap_env_zero_disables_cap(monkeypatch):
    """0 = 显式关闭上限（D-001 契约）：进程按自身顶自停，退出 0。"""
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "0")
    with tempfile.TemporaryDirectory() as td:
        hog = Path(td) / "hog.py"
        hog.write_text(HOG_SCRIPT, encoding="utf-8")
        r = engine.spawn_godot(
            [sys.executable, str(hog), "32"],
            capture_output=True, text=True, timeout=25)
    assert r.returncode == 0
    assert "HOG_SELF_CAPPED" in (r.stdout or "")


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


def test_alloc_failure_signature_detection():
    assert parse._looks_like_alloc_failure(ALLOC_FAILURE_STDERR)
    assert not parse._looks_like_alloc_failure("normal godot output")
    assert not parse._looks_like_alloc_failure("alloc_static alone")
    assert not parse._looks_like_alloc_failure("")


def _run_once_with(rc: int, stderr: str) -> "cold.RunResult":
    req = cold.RunRequest(
        project_root="/tmp/see1720-nonexistent", timeout_s=600,
        raw_gut_args=("-gdir=res://tests/",),
        spawn=lambda argv, **k: subprocess.CompletedProcess(
            args=["godot"], returncode=rc, stdout="", stderr=stderr),
        command=lambda: "godot", project_path=lambda root: root,
        gate=engine.GlobalGodotGate)
    return cold.run_once(req)


def test_run_once_reports_mem_capped_not_passed(mem_cap_env):
    """上限内击杀：具名 mem_capped、evidence 带上限值、绝不计通过。"""
    monkey = pytest.MonkeyPatch()
    monkey.setattr(cold, "_require_std_preconditions", lambda req: None)
    try:
        res = _run_once_with(rc=-6, stderr=ALLOC_FAILURE_STDERR)
    finally:
        monkey.undo()
    assert res.status == "mem_capped", f"got {res.status}"
    assert res.rc == -6
    assert res.evidence.get("mem_capped") is True
    assert res.evidence.get("mem_cap_mib") == 256
    assert res.status != "passed"


def test_alloc_failure_without_cap_stays_failed(monkeypatch):
    """上限关闭（0）时同一崩面保持既有 failed 判定，不误具名。"""
    monkeypatch.setenv(engine.ENV_ENGINE_MEM_CAP_MIB, "0")
    monkeypatch.setattr(cold, "_require_std_preconditions", lambda req: None)
    res = _run_once_with(rc=-6, stderr=ALLOC_FAILURE_STDERR)
    assert res.status == "failed"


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


def test_engine_dies_with_gqt_process(mem_cap_env):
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
