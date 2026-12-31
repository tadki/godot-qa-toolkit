"""SEE-1706 O1 返修——运行证据判定先剥 ANSI（四格钉）。

根因：``cold._status_for`` 用**未剥 ANSI** 的 blob 匹配 ``_GUT_RUN_EVIDENCE``
（``(?mi)^[*-]\\s+test_\\S+|\\[(?:passed|failed|pending|risky)\\]``），而同一
blob 到 ``parse_gut_totals`` 会先剥 ANSI——GUT 测试行带颜色前缀
（``\\x1b[0m* test_fast``）时，冷腿把真实跑过的面误判成 ``not_run``
（Totals 已解析出 ``1/1/0``）。

四格：
1. 带 ANSI 前缀的真实冷腿 → ``passed``（Totals 在场）；
2. 零测试冷片仍 → ``not_run``；
3. 常驻腿的证据检查用同一个剥除后的匹配（ANSI 测试行在场 → 不判零测试）；
   零测试常驻片仍 ``not_run``（D4 的钉，不动）；
4. 拉起失败分类不变 → ``launch_error``。
"""


from __future__ import annotations

from godot_qa_toolkit.gutexec import paths  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_exec  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_gate  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_plan  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_batch  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）


import sys
from pathlib import Path


import godot_qa_toolkit.gutexec.engine as gengine
from godot_qa_toolkit.gutexec import (ResidentSession, RunRequest,
                                      WorkerLegResult, Workspace, run_once)

ANSI = "\x1b[0m"
BOLD = "\x1b[1m"


class FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class RecordingGate:
    def __init__(self, root):
        self.root = root

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _project(tmp_path):
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    return p


def _run_once(proj, monkeypatch, stdout, returncode=0):
    monkeypatch.setattr(
        gengine, "spawn_godot",
        lambda argv, **k: FakeCompleted(stdout=stdout, stderr="",
                                        returncode=returncode))
    monkeypatch.setattr(gengine, "godot_command", lambda: "stub-godot")
    monkeypatch.setattr(paths, "godot_project_path", lambda p, k=None: p)
    monkeypatch.setattr(gengine, "GlobalGodotGate", RecordingGate)
    from godot_qa_toolkit.gutexec import RunRequest, Selection
    return run_once(RunRequest(project_root=str(proj), timeout_s=30,
                               selection=Selection(tests_glob=None)))


def test_ansi_prefixed_cold_leg_is_passed(tmp_path, monkeypatch):
    """带 ANSI 前缀的真实冷腿 → passed（Totals 1/1/0 在场）。"""
    proj = _project(tmp_path)
    blob = (f"{ANSI}res://tests/unit/test_fast.gd\n"
            f"{ANSI}* test_fast\n{ANSI}[Passed]\n\n"
            f"{BOLD}Totals\n------\nTests 1\nPassing Tests 1\n")
    result = _run_once(proj, monkeypatch, blob)
    assert result.status == "passed"
    assert result.tests_ran == 1
    assert result.pass_count == 1
    assert result.fail_count == 0


def test_zero_test_cold_leg_still_not_run(tmp_path, monkeypatch):
    """零测试冷片仍 not_run（无测试流证据）。"""
    proj = _project(tmp_path)
    blob = ("Godot Engine v4.6.2.stable\n--- GUT ---\n"
            f"{BOLD}Totals\n------\nScripts 1\n")
    result = _run_once(proj, monkeypatch, blob)
    assert result.status == "not_run"


def test_resident_evidence_check_strips_ansi(tmp_path):
    """常驻腿的证据检查用同一个剥除后的匹配：ANSI 测试行在场 → 该腿不是
    零测试（执行账缺席也不误判）。"""
    proj = tmp_path / "proj"
    slot = tmp_path / "slot"
    proj.mkdir()
    slot.mkdir()
    ws = Workspace.slot(project_root=str(proj), slot_root=str(slot))
    session = ResidentSession(ws)
    session._session._leg_executed_scripts = lambda leg: set()
    session._session._leg_log_segment = lambda leg: [
        "GQT_WORKER_LEG_BEGIN 0", f"{ANSI}* test_fast\n{ANSI}[Passed]\n"]
    leg = WorkerLegResult(leg=0, gut_ran=True, hash_ok=True,
                          test_ran_count=1, test_pass_count=1,
                          test_fail_count=0)
    result = session._project(leg, RunRequest(
        project_root=ws.project_root, workspace=ws))
    assert result.status == "passed"


def test_launch_failure_classification_unchanged(tmp_path, monkeypatch):
    """拉起失败分类不变 → launch_error（无运行证据）。"""
    proj = _project(tmp_path)
    blob = ("ERROR: attempt to open script 'res://missing.gd' failed.\n"
            "file not found\n")
    result = _run_once(proj, monkeypatch, blob, returncode=1)
    assert result.status == "launch_error"


def test_ansi_test_line_without_fate_token_is_passed(tmp_path, monkeypatch):
    """运行证据也先剥 ANSI：只有 ANSI 前缀的 test 行、没有 ``[Passed]`` 类
    fate token 的真实冷腿 → passed（D1 变异点：has_run_evidence 不剥色时，
    行首被颜色前缀挡住，真实跑过的面会误判成 not_run）。"""
    proj = _project(tmp_path)
    blob = (f"{ANSI}res://tests/unit/test_fast.gd\n"
            f"{ANSI}* test_fast\n")
    result = _run_once(proj, monkeypatch, blob)
    assert result.status == "passed"
