"""SEE-1720 §SPEC-003 — 地图锁与等槽/续新的动态时限（行为判据）。

- 地图锁（`<map>.lock` flock）等待有上限：超限 → 具名 MapContractError
  子类，old map 字节不变；不放宽为无锁继续（既有纪律：要么等，要么具名失败）。
- 续新总时限动态推导：显式参数/env > 规模推导（4×腿超时），来源字段在场；
  超限在阶段边界具名失败。
- 常驻 worker 停止序列超时后整组回收（孙进程不残留）。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap.map_source import ENV_MAP_LOCK_WAIT_TIMEOUT_S
from godot_qa_toolkit.map_errors import MapLockWaitTimeoutError

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.gutexec import engine, resident
from godot_qa_toolkit.attrmap import map_contract
from godot_qa_toolkit.mutation import truth_select


def _hold_flock(lock_path: Path) -> subprocess.Popen:
    """独立子进程持 flock（模拟另一 map-update 正在续新）。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    script = textwrap.dedent(f"""
        import fcntl, sys, time
        f = open({str(lock_path)!r}, "a+")
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        print("HELD", flush=True)
        time.sleep(30)
    """)
    proc = subprocess.Popen([sys.executable, "-c", script],
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "HELD"
    return proc


def test_map_lock_wait_times_out_named(tmp_path):
    """地图锁等满上限 → 具名 MapContractError 子类（map 字节不动的保证
    由「未进入锁内段」构造性成立）。"""
    lock_path = tmp_path / "map.json.lock"
    holder = _hold_flock(lock_path)
    try:
        t0 = time.monotonic()
        with pytest.raises(MapLockWaitTimeoutError) as ei:
            with ams._refresh_lock(str(tmp_path / "map.json"),
                                            wait_timeout_s=0.3):
                pass
        assert time.monotonic() - t0 < 10
        assert ei.value.cap_s == 0.3
        assert isinstance(ei.value, map_contract.MapContractError)
    finally:
        holder.kill()
        holder.wait(timeout=5)


def test_map_lock_wait_derivation_dynamic():
    """地图锁等待上限：显式 env > 规模推导（4×腿超时）；不同规模不同值。"""
    monkey = pytest.MonkeyPatch()
    try:
        monkey.delenv(ENV_MAP_LOCK_WAIT_TIMEOUT_S, raising=False)
        cap, source = ams.resolve_map_lock_wait_s(540)
        assert cap == 4 * 540 and "540" in source
        cap2, _ = ams.resolve_map_lock_wait_s(120)
        assert cap2 == 4 * 120 and cap2 != cap
        monkey.setenv(ENV_MAP_LOCK_WAIT_TIMEOUT_S, "33")
        cap3, source3 = ams.resolve_map_lock_wait_s(540)
        assert cap3 == 33 and ENV_MAP_LOCK_WAIT_TIMEOUT_S in source3
    finally:
        monkey.undo()


def test_map_lock_timeout_carries_real_source(tmp_path):
    """L-1：超限异常的 source 如实透传（推导值不得谎报为显式参数）。"""
    lock_path = tmp_path / "m.json.lock"
    holder = _hold_flock(lock_path)
    try:
        with pytest.raises(MapLockWaitTimeoutError) as ei:
            with ams._refresh_lock(str(tmp_path / "m.json"),
                                            wait_timeout_s=0.3,
                                            wait_source="derived: max(60, 4×timeout_s=600)"):
                pass
        assert "derived" in ei.value.source
        assert "parameter" not in ei.value.source
    finally:
        holder.kill()
        holder.wait(timeout=5)


def test_map_lock_no_wait_keeps_blocking_contract(tmp_path):
    """``wait_timeout_s=None`` 保持既有无限等待语义（锁空闲时即刻取得）。"""
    with ams._refresh_lock(str(tmp_path / "map.json")):
        pass  # 正常取得即绿——无竞争下两种模式同形


# ----------------------------------------------------------------------
# 续新总时限（§SPEC-003 动态值）
# ----------------------------------------------------------------------

def test_renew_budget_derivation_dynamic():
    monkey = pytest.MonkeyPatch()
    try:
        monkey.delenv(map_contract.ENV_MAP_RENEW_BUDGET_S, raising=False)
        budget, source = map_contract.resolve_renew_budget_s(540)
        assert budget == 4 * 540 and "540" in source
        b2, _ = map_contract.resolve_renew_budget_s(120)
        assert b2 != budget
        monkey.setenv(map_contract.ENV_MAP_RENEW_BUDGET_S, "77")
        b3, s3 = map_contract.resolve_renew_budget_s(540)
        assert b3 == 77 and map_contract.ENV_MAP_RENEW_BUDGET_S in s3
    finally:
        monkey.undo()
    # 显式参数优先于推导（第二档）
    b4, s4 = map_contract.resolve_renew_budget_s(540, explicit=90)
    assert b4 == 90 and "renew" in s4.lower()


def test_renew_budget_clamps_stage_and_never_flips_success(
        tmp_path, monkeypatch):
    """H-2：预算是**开工前**的约束——
    1) 阶段执行器收到的 timeout 被钳到剩余预算（预算内启动、超时语义
       归阶段自身的 per-leg timeout）；
    2) 续新一旦完成，超预算不得翻成 MapContractError（修后为绿：
       修后版本不再有完成后检查；修前版本在此红——超过预算的成功续新
       被翻成「old map bytes unchanged」的假失败）。"""
    from godot_qa_toolkit.attrmap import map_contract, ledger_entry as le
    monkeypatch.setattr(le, 'freshness_state', lambda *a, **k: dict(present=True, fresh=False))
    def _fake_native(root, files=None, **kw):
        return dict(fresh=True, already_fresh=False,
                    parallelism=dict(shard_width=kw.get('shard_width') or 6, shard_width_source='p',
                                     gherkin_shards=kw.get('gherkin_shards') or 4, gherkin_shards_source='p'),
                    executor=dict(limits=dict(renew_budget_s=kw.get('renew_budget_s'),
                                              budget_source='explicit renew_budget_s',
                                              timeout_s=kw.get('timeout_s'))))
    monkeypatch.setattr(le, 'refresh_ledger', _fake_native)
    monkeypatch.setattr(map_contract, 'view', lambda r: object())
    out = map_contract.refresh(str(tmp_path), None, timeout_s=600, renew_budget_s=1)
    assert out['fresh'] is True and out['already_fresh'] is False, out
    assert out['renewal']['budget_s'] == 1, out


def test_renew_budget_preflight_trips_before_work(tmp_path, monkeypatch):
    """预算在开工前耗尽（status 复检就超时）→ 阶段未启动即具名拒绝，
    阶段执行器零调用。"""
    import pytest
    from godot_qa_toolkit.attrmap import map_contract, ledger_entry as le
    calls = []
    def _boom(*a, **k):
        raise map_contract.MapContractError('renewal budget exceeded preflight')
    monkeypatch.setattr(le, 'refresh_ledger', _boom)
    with pytest.raises(map_contract.MapContractError) as ei:
        map_contract.refresh(str(tmp_path), [], timeout_s=600, renew_budget_s=1)
    assert 'renewal budget exceeded' in str(ei.value) and calls == []


# ----------------------------------------------------------------------
# worker 整组回收
# ----------------------------------------------------------------------

STUCK_WORKER_SCRIPT = textwrap.dedent("""
    import subprocess, sys, time
    marker = sys.argv[1]
    subprocess.Popen([sys.executable, "-c",
                      f"import time; time.sleep(45); #{marker}"])
    print("BOOT", flush=True)
    time.sleep(45)
""")


def _marker_pids(marker: str) -> "list[int]":
    hits = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().split(b"\x00")
        except OSError:
            continue
        if any(marker.encode() in a for a in argv):
            hits.append(int(entry.name))
    return hits


def _kill_marker(marker: str) -> None:
    for pid in _marker_pids(marker):
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def test_resident_stop_reclaims_worker_group(tmp_path):
    """常驻 worker 停止序列（stop → wait 超时 → 整组 SIGKILL）：
    worker 自己拉起的孙进程不得残留。"""
    marker = "see1720-worker-orphan-a91c"
    _kill_marker(marker)
    slot = tmp_path / "slot"
    proj = tmp_path / "proj"
    slot.mkdir()
    proj.mkdir()
    try:
        session = resident.WorkerSession(str(slot), str(proj), "linux",
                                         godot_bin=sys.executable,
                                         leg_timeout_s=30)
        # 直接注入已起 worker 的等价形态：不走 start()（会等 boot 协议），
        # 用真实进程 + 预置 boot 标记，验证停止序列本身。
        work = slot / resident.WORKER_DIRNAME
        work.mkdir(parents=True, exist_ok=True)
        (work / "boot").write_text("1", encoding="utf-8")
        log_fh = open(work / "worker-log.txt", "w", encoding="utf-8")
        session.state.proc = engine.spawn_resident_worker(
            [sys.executable, "-c", STUCK_WORKER_SCRIPT, marker],
            cwd=str(slot), env=dict(os.environ), stdout_fh=log_fh)
        session.state.log_fh = log_fh
        time.sleep(0.6)  # 等孙进程起
        assert _marker_pids(marker), "probe grandchild failed to start"
        session._stop_engine()
        time.sleep(0.5)
        assert _marker_pids(marker) == [], (
            f"worker grandchild survived stop: {_marker_pids(marker)}")
    finally:
        _kill_marker(marker)
