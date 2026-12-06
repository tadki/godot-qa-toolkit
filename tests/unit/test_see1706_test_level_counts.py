"""SEE-1706 §SPEC-003 返修——常驻分片计数改测试级口径的钉。

宿主 GDScript 新增 `test_ran_count` / `test_pass_count` / `test_fail_count`
/ `test_pending_count`（与 GUT Run Summary 的 Tests / Passing Tests /
Failing Tests 同源）；既有 `pass` / `fail` / `tests_ran` 仍是断言级、
语义逐位不变（mutation 消费它们）。本文件钉住：

- `WorkerLegResult._interpret` 读取新字段；
- 标准会话 `RunResult` 投影优先取测试级字段；
- 新字段缺席时回落既有断言级字段（既有消费者零变化）；
- pending 档在 evidence `test_counts` 如实披露。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import (ResidentSession, RunRequest,
                                      WorkerLegResult, WorkerSession,
                                      Workspace)


def _slot_workspace(tmp_path):
    proj = tmp_path / "proj"
    slot = tmp_path / "slot"
    proj.mkdir()
    slot.mkdir()
    return Workspace.slot(project_root=str(proj), slot_root=str(slot))


def test_interpret_reads_test_level_fields(tmp_path):
    ws = _slot_workspace(tmp_path)
    worker = WorkerSession(ws.slot_root, ws.project_root, ws.kind)
    worker._target_res = ""  # 与 _run_leg_gated 的腿内赋值同形态
    resp = {
        "pass": 321, "fail": 1, "tests_ran": 322,
        "test_ran_count": 57, "test_pass_count": 56,
        "test_fail_count": 1, "test_pending_count": 0,
        "gut_ran": True, "hash_ok": True,
    }
    leg = worker._interpret(0, resp)
    assert leg.test_ran_count == 57
    assert leg.test_pass_count == 56
    assert leg.test_fail_count == 1
    assert leg.test_pending_count == 0
    # 既有断言级字段逐位不变（mutation 消费面）
    assert leg.pass_count == 321 and leg.fail_count == 1
    assert leg.tests_ran == 322


def test_projection_prefers_test_level_counts(tmp_path):
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          pass_count=321, fail_count=1, tests_ran=322,
                          test_ran_count=57, test_pass_count=56,
                          test_fail_count=1, test_pending_count=0)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.tests_ran == 57
    assert result.pass_count == 56
    assert result.fail_count == 1
    assert result.evidence["test_counts"] == {
        "ran": 57, "pass": 56, "fail": 1, "pending": 0}


def test_projection_falls_back_to_legacy_counts(tmp_path):
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          pass_count=321, fail_count=1, tests_ran=322)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.tests_ran == 322
    assert result.pass_count == 321
    assert result.fail_count == 1


def test_pending_gap_preserved_in_evidence(tmp_path):
    # GUT 汇总口径：tests_ran 可能比 pass+fail 大一个 pending/risky 档。
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          test_ran_count=10, test_pass_count=9,
                          test_fail_count=0, test_pending_count=1)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.tests_ran == 10
    assert result.pass_count + result.fail_count == 9
    assert result.evidence["test_counts"]["pending"] == 1


# -------------------------------- §SPEC-004 ① 腿级响应超时（QA D2）

def test_leg_response_timeout_maps_to_timeout(tmp_path):
    """腿级 response timeout → status="timeout"（与冷通道同义）、计数如实
    缺席（None，不填 0）、evidence 带超时语义；不是 run_error。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, fatal=True, timeout=True,
                          fatal_reason="leg 0 response timeout after 2s "
                                       "(worker hang unrecoverable)")
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "timeout"
    assert result.rc is None
    assert result.tests_ran is None
    assert result.pass_count is None
    assert result.fail_count is None
    assert result.evidence["timeout"] is True
    assert result.evidence["timeout_kind"] == "leg_response_timeout"


# ------------------------ §SPEC-004 ③ 常驻零测试片（QA 复验 D4）

def _stub_leg_view(session, executed, segment_lines):
    """替身腿视图：执行账与腿日志分段（不启引擎）。"""
    session._session._leg_executed_scripts = lambda leg: set(executed)
    session._session._leg_log_segment = lambda leg: list(segment_lines)


def test_zero_test_resident_leg_is_not_run(tmp_path):
    """常驻零测试片 → not_run（与冷通道同义）：GUT 跑过但零测试、无执行
    账、无测试流证据 → 不得记成 passed（QA D4 假绿回归钉）。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    _stub_leg_view(session, executed=(), segment_lines=[])
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          pass_count=0, fail_count=0, tests_ran=None,
                          test_ran_count=0, test_pass_count=0,
                          test_fail_count=0, test_pending_count=0)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "not_run"
    assert result.rc == 0


def test_passing_resident_leg_still_passed(tmp_path):
    """正常通过的片（有执行账 + 测试流证据 + 计数 > 0）仍 passed。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    _stub_leg_view(session, executed={"res://tests/unit/x.gd"},
                   segment_lines=["GQT_WORKER_LEG_BEGIN 0", "* test_x\n"
                                  "[Passed]\nScripts 1\nTotals"])
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          test_ran_count=3, test_pass_count=3,
                          test_fail_count=0)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "passed"


def test_execution_account_without_counts_not_zero_test(tmp_path):
    """有执行账、只是计数缺席的形态不误伤（不得判 not_run）。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    _stub_leg_view(session, executed={"res://tests/unit/x.gd"},
                   segment_lines=["GQT_WORKER_LEG_BEGIN 0"])
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          pass_count=0, fail_count=0, tests_ran=None)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "passed"


def test_other_fatal_still_run_error(tmp_path):
    """非超时的会话致命（哈希门失配 / 状态漂移等）仍报 run_error。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, fatal=True, hash_ok=True,
                          fatal_reason="user:// tree drift at leg 0")
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "run_error"
    assert result.rc == 1
    assert result.evidence["timeout"] is False
    assert result.evidence["timeout_kind"] is None


# -------------------- 硬化补充钉（§SPEC-009 变异对照，只增断言）

def test_projection_prefers_test_level_fail_count(tmp_path):
    """测试级 fail_count 与断言级 fail_count 不同值时，投影取测试级；
    断言级只在测试级缺席时回落（A3 变异点：删掉测试级优先会改变失败数）。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          pass_count=321, fail_count=7, tests_ran=328,
                          test_ran_count=322, test_pass_count=320,
                          test_fail_count=2)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.fail_count == 2
    assert result.pass_count == 320
    assert result.tests_ran == 322


def test_zero_test_uses_test_level_counts(tmp_path):
    """零测试判定以测试级计数为准：测试级 tests_ran > 0（即使断言级计数
    缺席、无执行账、无运行证据）→ 不是零测试片（C4 变异点：把测试级计数
    从零测试判据里剔掉会把真实跑过的腿误判成 not_run）。"""
    ws = _slot_workspace(tmp_path)
    session = ResidentSession(ws)
    _stub_leg_view(session, executed=(), segment_lines=[])
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          test_ran_count=5, test_pass_count=5,
                          test_fail_count=0)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "passed"


def test_leg_response_timeout_sets_timeout_flag(tmp_path, monkeypatch):
    """会话等不到 resp（腿级响应超时）→ 返回的腿带 timeout=True，与其它
    会话致命（哈希门失配 / 状态漂移）区分（B2 变异点：不置 timeout 会被
    投影成 run_error）。"""
    ws = _slot_workspace(tmp_path)
    worker = WorkerSession(ws.slot_root, ws.project_root, ws.kind)
    worker.dead = False
    monkeypatch.setattr(worker, "start", lambda: None)
    monkeypatch.setattr(worker, "_leg_request",
                        lambda *a, **k: tmp_path / "resp.json")
    monkeypatch.setattr(worker, "_await_resp", lambda *a, **k: None)
    monkeypatch.setattr(worker, "_stop_engine", lambda: None)
    leg = worker._run_leg_gated(
        0, "", "", [], None, tests_scripts=None,
        baseline_failures=None, skip_red_tests=None, allow_tests=None)
    assert leg.fatal is True
    assert leg.timeout is True
