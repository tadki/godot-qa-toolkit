"""SEE-1679 Final Review 返修——``Selection`` 冷通道投影契约（H1）、
冷通道权威计数（M2）与常驻腿输出回填（M1）行为钉（快车道，stub 引擎）。

钉住定案语义：冷 argv 与常驻 req 由同一 ``Selection`` 投影——``scripts``
单脚本面走 ``-gselect`` 词干、**多脚本精确面 GUT gut_cmdln 不可表达 →
``ColdSelectionUnsupportedError`` 具名拒绝**（``-gtest`` 会在装满收集后仍
全量跑，静默跑整个 ``res://tests/`` 属禁止的降级）；``recurse`` 显式覆盖
只作用于显式目录面，full 审计面降递归具名拒绝（SEE-1623 H1）；``run_legs``
冷腿透传同一投影；冷通道计数来自 GUT Run Summary ``Totals`` 块权威解析
（``parse_gut_totals`` 单源，缺席如实 None + evidence 披露）；常驻腿
``stdout`` / ``tail`` 回填腿日志分段。错误实现会让本文件变红。
"""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


import godot_qa_toolkit.gutexec.engine as gengine
from godot_qa_toolkit.gutexec import (
    ColdSelectionUnsupportedError,
    LegSpec,
    ResidentSession,
    RoutePolicy,
    RunRequest,
    Selection,
    Workspace,
    open_session,
    run_legs,
    run_once,
)
from godot_qa_toolkit.gutexec.cold import _cold_face_argv
from godot_qa_toolkit.gutexec.parse import parse_gut_totals
from godot_qa_toolkit.gutexec.resident import WorkerLegResult


def _spy_spawn(captured, returncode=0, stdout="", stderr=""):
    def _spawn(argv, **kwargs):
        captured.append({"argv": list(argv),
                         "env": dict(kwargs.get("env") or {})})
        return SimpleNamespace(returncode=returncode, stdout=stdout,
                               stderr=stderr)
    return _spawn


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    (p / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    g = p / ".godot"
    g.mkdir()
    for name in ("uid_cache.bin", "imported",
                 "global_script_class_cache.cfg"):
        (g / name).write_text("x", encoding="utf-8")
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n",
                                                       encoding="utf-8")
    return p


PASS_SUMMARY = (
    "res://tests/test_a.gd\n"
    "* test_x\n    [Passed]: ok\n"
    "\n"
    "==============================================\n"
    "= Run Summary\n"
    "==============================================\n"
    "\n"
    "Totals\n"
    "------\n"
    "Warnings              0\n"
    "\n"
    "Scripts               2\n"
    "Tests                 9\n"
    "Passing Tests         9\n"
    "Asserts              10\n"
    "Time              0.435s\n"
    "\n"
    "\n"
    "---- All tests passed! ----\n"
)

FAIL_SUMMARY = (
    "res://tests/test_red.gd\n"
    "- test_deliberate_red\n"
    "    [Failed]:  [1] expected to equal [2]\n"
    "\n"
    "Totals\n"
    "------\n"
    "Warnings              1\n"
    "\n"
    "Scripts               3\n"
    "Tests                10\n"
    "Passing Tests         9\n"
    "Failing Tests         1\n"
    "Asserts           10/11\n"
    "Time              0.436s\n"
    "\n"
    "---- 1 failing tests ----\n"
)


class TestColdFaceProjection:
    """H1：``Selection`` → 冷 argv 投影（与 ``_gut_extra_args`` 契约一致）。"""

    def test_full_face_unchanged(self):
        assert _cold_face_argv(Selection()) == [
            "-gdir=res://tests/", "-ginclude_subdirs"]

    def test_explicit_dir_face_unchanged(self):
        assert _cold_face_argv(
            Selection(tests_glob="res://tests/unit")) == ["-gdir=res://tests/unit"]

    def test_single_script_face_projects_gselect(self):
        assert _cold_face_argv(
            Selection(scripts=("res://tests/test_a.gd",))) == [
            "-gdir=res://tests/", "-gselect=test_a", "-ginclude_subdirs"]

    def test_multi_script_face_fail_loud(self):
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="file-level subset"):
            _cold_face_argv(Selection(scripts=("res://tests/test_a.gd",
                                               "res://tests/test_b.gd")))

    def test_single_script_requires_gd(self):
        with pytest.raises(ColdSelectionUnsupportedError, match=r"\.gd path"):
            _cold_face_argv(Selection(scripts=("res://tests/test_a.tscn",)))

    def test_dir_face_recurse_true_appends_flag(self):
        argv = _cold_face_argv(
            Selection(tests_glob="res://tests/unit", recurse=True))
        assert argv == ["-gdir=res://tests/unit", "-ginclude_subdirs"]

    def test_full_face_recurse_false_fail_loud(self):
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="SEE-1623 H1"):
            _cold_face_argv(Selection(recurse=False))

    def test_full_face_recurse_true_is_noop(self):
        assert _cold_face_argv(Selection(recurse=True)) == [
            "-gdir=res://tests/", "-ginclude_subdirs"]


class TestRunOnceConsumesSelection:
    def test_single_script_selection_reaches_argv(self, project):
        seen = []
        res = run_once(RunRequest(
            project_root=str(project),
            selection=Selection(scripts=("res://tests/test_a.gd",)),
            spawn=_spy_spawn(seen)))
        assert res.status in ("passed", "not_run")
        assert "-gselect=test_a" in seen[0]["argv"]
        assert seen[0]["argv"][-1] == "-gexit", "extra_argv 位之外以 -gexit 收尾"

    def test_multi_script_selection_fails_loud_without_spawn(self, project):
        seen = []
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="file-level subset"):
            run_once(RunRequest(
                project_root=str(project),
                selection=Selection(scripts=("res://tests/test_a.gd",
                                             "res://tests/test_b.gd")),
                spawn=_spy_spawn(seen)))
        assert seen == [], "具名拒绝必须先于任何引擎拉起"

    def test_dir_face_recurse_true_reaches_argv(self, project):
        seen = []
        run_once(RunRequest(
            project_root=str(project),
            selection=Selection(tests_glob="res://tests/unit", recurse=True),
            spawn=_spy_spawn(seen)))
        assert "-gdir=res://tests/unit" in seen[0]["argv"]
        assert "-ginclude_subdirs" in seen[0]["argv"]


class TestRunLegsColdLegPassthrough:
    def test_scripts_leg_hard_routed_cold_projects_argv(self, project,
                                                        monkeypatch):
        seen = []
        monkeypatch.setattr(gengine, "spawn_godot", _spy_spawn(seen))
        ws = Workspace.slot(str(project), str(project))
        legs = run_legs(
            ws, Selection(),
            [LegSpec(scripts=("res://tests/test_a.gd",),
                     env_extra={"GQT_PROBE": "1"})],
            policy=RoutePolicy(allow_resident=lambda s: False))
        assert legs.transports == ["cold"]
        assert "-gselect=test_a" in seen[0]["argv"], \
            "冷腿必须透传 Selection.scripts（不得静默跑整个 res://tests/）"
        assert seen[0]["env"].get("GQT_PROBE") == "1"

    def test_multi_script_leg_policy_cold_fails_loud(self, project,
                                                     monkeypatch):
        seen = []
        monkeypatch.setattr(gengine, "spawn_godot", _spy_spawn(seen))
        ws = Workspace.slot(str(project), str(project))
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="file-level subset"):
            run_legs(
                ws, Selection(),
                [LegSpec(scripts=("res://tests/test_a.gd",
                                  "res://tests/test_b.gd"))],
                policy=RoutePolicy(allow_resident=lambda s: False))
        assert seen == [], "具名拒绝先于引擎拉起"


class TestColdAuthoritativeCounts:
    """M2：冷通道计数来自 GUT Run Summary ``Totals`` 块权威解析。"""

    def test_pass_summary_counts(self, project):
        seen = []
        res = run_once(RunRequest(
            project_root=str(project),
            spawn=_spy_spawn(seen, returncode=0, stdout=PASS_SUMMARY)))
        assert res.status == "passed"
        assert res.tests_ran == 9
        assert res.pass_count == 9
        assert res.fail_count == 0
        assert res.evidence["summary_present"] is True

    def test_fail_summary_counts(self, project):
        res = run_once(RunRequest(
            project_root=str(project),
            spawn=_spy_spawn(seen := [], returncode=1, stdout=FAIL_SUMMARY)))
        assert res.status == "failed"
        assert res.tests_ran == 10
        assert res.pass_count == 9
        assert res.fail_count == 1
        assert res.evidence["summary_present"] is True

    def test_no_summary_is_honest_none_with_disclosure(self, project):
        res = run_once(RunRequest(
            project_root=str(project),
            spawn=_spy_spawn(seen := [], returncode=0, stdout="")))
        assert res.status == "not_run"

    def test_totals_fail_close_without_block_header(self, project):
        """无 ``Totals`` 块头时，孤立的键值形文本行不得冒充权威计数
        （fail-close：无权威源 → 三键 None + ``summary_present=False``）。
        去掉块头守卫 / 越过缺席早退的扫描都会被本用例咬住。"""
        headerless = ("res://tests/test_a.gd\n"
                      "* test_x\n    [Passed]: ok\n"
                      "Tests                 7\n"
                      "Passing Tests         7\n"
                      "Failing Tests         0\n")
        assert parse_gut_totals(headerless) == {
            "tests_ran": None, "pass_count": None, "fail_count": None}
        res = run_once(RunRequest(
            project_root=str(project),
            spawn=_spy_spawn(seen := [], returncode=0,
                             stdout=headerless + "\n[Passed]\n")))
        assert res.status == "passed"
        assert (res.tests_ran, res.pass_count, res.fail_count) == \
            (None, None, None)
        assert res.evidence["summary_present"] is False
        assert res.tests_ran is None and res.pass_count is None \
            and res.fail_count is None
        assert res.evidence["summary_present"] is False, \
            "缺席必须机器可对账（不得静默缺省）"

    def test_totals_parser_single_source(self):
        assert parse_gut_totals(PASS_SUMMARY) == {  # pin: implementation-behavior: parse_gut_totals 解析全过摘要测试 9 跑 9 过
            "tests_ran": 9, "pass_count": 9, "fail_count": 0}
        assert parse_gut_totals(FAIL_SUMMARY) == {  # pin: implementation-behavior: parse_gut_totals 解析一败摘要共 10 跑 1 失败
            "tests_ran": 10, "pass_count": 9, "fail_count": 1}
        assert parse_gut_totals("no summary here") == {
            "tests_ran": None, "pass_count": None, "fail_count": None}


class TestResidentLegOutputBackfill:
    """M1：常驻 ``RunResult`` 回填腿日志输出（stdout/tail 非固定空串）。"""

    def _session(self):
        return open_session(Workspace.slot("/real-root", "/slot-root"),
                            leg_timeout_s=30)

    def test_leg_output_backfilled_from_log_segment(self, tmp_path):
        sess = self._session()
        sess._session._log_path = tmp_path / "worker-log.txt"
        sess._session._log_path.write_text(
            "GQT_WORKER_LEG_BEGIN 0\n"
            "* test_x\n    [Passed]: ok\n"
            "* test_y\n    [Failed]: boom\n"
            "GQT_WORKER_LEG_END 0 pass=1 fail=1 gut_ran=True hash_ok=True\n",
            encoding="utf-8")
        leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=True,
                              pass_count=1, fail_count=1, tests_ran=2)
        res = sess._project(leg, RunRequest(project_root="/real-root"))
        assert res.stdout == "* test_x\n    [Passed]: ok\n* test_y\n    [Failed]: boom"
        assert "test_x" in res.tail and "--- gqt: stderr ---" in res.tail
        assert res.stderr == "", "腿日志经 STDOUT 合流，stderr 空串是如实形态"

    def test_pre_start_projection_is_honest_empty(self):
        sess = self._session()
        leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=False)
        res = sess._project(leg, RunRequest(project_root="/real-root"))
        assert res.stdout == "" and res.status == "not_run"


class TestDirFaceRecurseFalseNamedRejection:
    """复审 MEDIUM-1 余格：显式目录面 ``recurse=False`` 时，冷通道无法强制
    非递归（GUT 9.6 选项优先级 命令行 > ``.gutconfig`` > 缺省，且无强制
    关闭旗标；递归随项目 ``.gutconfig.json#include_subdirs``，配置开 true
    的项目——KOL 即是——会与常驻 ``tests_recurse=False`` 跑出不同集合）。
    项目配置 真/假/缺席 三态下都必须具名拒绝（拒绝在 argv 投影期，与项目
    配置无关），不留静默分歧格。"""

    def test_rejection_holds_regardless_of_project_config(
            self, project, monkeypatch):
        seen = []
        monkeypatch.setattr(gengine, "spawn_godot", _spy_spawn(seen))
        req = RunRequest(
            project_root=str(project),
            selection=Selection(tests_glob="res://tests/unit",
                                recurse=False),
            spawn=_spy_spawn(seen))
        for include_subdirs in (True, False, None):
            if include_subdirs is None:
                (project / ".gutconfig.json").unlink(missing_ok=True)
            else:
                (project / ".gutconfig.json").write_text(
                    json.dumps({"include_subdirs": include_subdirs}),
                    encoding="utf-8")
            with pytest.raises(ColdSelectionUnsupportedError,
                               match="non-recursive explicit-dir"):
                run_once(req)
        assert seen == [], "具名拒绝先于引擎拉起（三态配置下零拉起）"

    def test_rejection_via_run_legs_cold_route(self, project, monkeypatch):
        seen = []
        monkeypatch.setattr(gengine, "spawn_godot", _spy_spawn(seen))
        (project / ".gutconfig.json").write_text(
            json.dumps({"include_subdirs": True}), encoding="utf-8")
        ws = Workspace.slot(str(project), str(project))
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="non-recursive explicit-dir"):
            run_legs(ws, Selection(tests_glob="res://tests/unit",
                                   recurse=False),
                     [LegSpec(label="cold-dir")],
                     policy=RoutePolicy(allow_resident=lambda s: False))
        assert seen == []


class TestRejectionOrdering:
    """复审 LOW-2 之一：选面具名拒绝必须先于插桩钩子（零副作用拒绝）——
    把拒绝挪到钩子之后，本用例变红。"""

    def test_selection_rejection_precedes_instrumentation_hooks(
            self, project):
        hook_calls = []
        with pytest.raises(ColdSelectionUnsupportedError,
                           match="file-level subset"):
            run_once(RunRequest(
                project_root=str(project),
                selection=Selection(scripts=("res://tests/test_a.gd",
                                             "res://tests/test_b.gd")),
                pre_run_scripts=[lambda: hook_calls.append("hook")],
                spawn=_spy_spawn([])))
        assert hook_calls == [],             "选面具名拒绝必须先于任何插桩钩子副作用"


class TestTotalsLastBlockAuthoritative:
    """复审 LOW-2 之二：计数以**最后一个** ``Totals`` 块为准——进程终态
    权威（例如输出前面残留上一轮的旧汇总时，不得取首个块）。把解析改成
    取首块，本用例变红。"""

    def test_counts_from_last_totals_block(self, project):
        stale_first = (
            "Totals\n------\nWarnings              0\n\n"
            "Scripts               1\nTests                 3\n"
            "Passing Tests         3\nAsserts              3\n"
            "Time              0.100s\n\n"
            "---- All tests passed! ----\n\n")
        final_second = (
            "res://tests/test_red.gd\n"
            "- test_deliberate_red\n"
            "    [Failed]:  [1] expected to equal [2]\n\n"
            "Totals\n------\nWarnings              1\n\n"
            "Scripts               3\nTests                10\n"
            "Passing Tests         9\nFailing Tests         1\n"
            "Asserts           10/11\nTime              0.436s\n\n"
            "---- 1 failing tests ----\n")
        blob = stale_first + final_second
        res = run_once(RunRequest(
            project_root=str(project),
            spawn=_spy_spawn([], returncode=1, stdout=blob)))
        assert res.status == "failed"
        assert (res.tests_ran, res.pass_count, res.fail_count) == (10, 9, 1), \
            "计数必须取最后一个 Totals 块（进程终态权威）"
        assert parse_gut_totals(blob) == {  # pin: implementation-behavior: counts 末段汇总块优先取值样本 10 跑 9 过
            "tests_ran": 10, "pass_count": 9, "fail_count": 1}


# =====================================================================
# 27 格投影对照清单（交付矩阵的代码形态）：tests_glob 三形态 × scripts
# 空/单/多 × recurse 三态——冷侧断言最终 argv 或具名拒绝，常驻侧断言
# 下发给会话的 tests_glob / tests_scripts / tests_recurse。「两侧要么
# 同一集合、要么具名拒绝」由测试而不只是文档保证。
# =====================================================================

_GD_FACE_ARGV = ["-gdir=res://tests/", "-gselect=test_a", "-ginclude_subdirs"]
_FULL_FACE_ARGV = ["-gdir=res://tests/", "-ginclude_subdirs"]


def _matrix_cases():
    """27 格：每格 (tests_glob, scripts, recurse, 冷侧期望 argv 或 None=具
    名拒绝, 常驻侧下发 (tests_glob, tests_scripts, tests_recurse))。"""
    cases = []
    for tg in (None, "res://tests/unit", "res://tests/test_a.gd"):
        for scripts in ((), ("res://tests/test_a.gd",),
                        ("res://tests/test_a.gd", "res://tests/test_b.gd")):
            for rec in (None, True, False):
                sent_scripts = list(scripts) or None
                if scripts:  # scripts 权威：tests_glob 两侧都不消费
                    cold = (None if len(scripts) > 1 else _GD_FACE_ARGV)
                elif tg is None:  # full 审计面：恒递归契约
                    cold = (None if rec is False else _FULL_FACE_ARGV)
                elif tg.endswith(".gd"):  # .gd 精确面：recurse 不消费
                    cold = _GD_FACE_ARGV
                else:  # 显式目录面：None 随项目配置 / True 强制 / False 拒绝
                    if rec is False:
                        cold = None
                    else:
                        cold = ["-gdir=" + tg] + (
                            ["-ginclude_subdirs"] if rec else [])
                cases.append((tg, scripts, rec, cold,
                              (tg, sent_scripts, rec)))
    assert len(cases) == 27  # pin: implementation-behavior: cases 选择矩阵全组合条数固定为 27 组输入
    return cases


def _matrix_id(c):
    tg, scripts, rec, cold, _sent = c
    face = "FULL" if tg is None else ("DIR" if tg and not tg.endswith(".gd")
                                      else "GD")
    return (f"{face}-scripts-{len(scripts)}-recurse-{rec}-"
            f"{'reject' if cold is None else 'argv'}")


class TestProjectionMatrixColdSide:
    """冷侧 27 格：等价格断言最终 argv（spawn spy 捕获），拒绝格断言具名
    异常且零引擎拉起。"""

    @pytest.mark.parametrize("case", _matrix_cases(), ids=_matrix_id)
    def test_cold_side(self, project, case):
        tg, scripts, rec, cold, _sent = case
        seen = []
        req = RunRequest(project_root=str(project),
                         selection=Selection(tests_glob=tg,
                                             scripts=scripts, recurse=rec),
                         spawn=_spy_spawn(seen))
        if cold is None:
            with pytest.raises(ColdSelectionUnsupportedError):
                run_once(req)
            assert seen == [], "拒绝格必须零引擎拉起"
            return
        res = run_once(req)
        assert res.rc == 0
        argv = seen[0]["argv"]
        assert argv[-1] == "-gexit"
        assert argv[6:-1] == cold, f"最终 argv 投影不符: {argv[6:-1]}"


class _RecordingWorker:
    """会话下发捕获替身：记录 run_leg 下发值（tests_glob / tests_scripts /
    tests_recurse），投影面返回诚实空。"""

    def __init__(self):
        self.state = SimpleNamespace(legs_run=0)
        self.leg_timeout_s = 30
        self.calls = []

    def run_leg(self, **kwargs):
        self.calls.append(kwargs)
        self.state.legs_run += 1
        return WorkerLegResult(leg=kwargs.get("leg", 0), hash_ok=True,
                               gut_ran=True)

    def _leg_log_segment(self, leg):
        return []

    def _leg_executed_scripts(self, leg):
        return set()


class TestProjectionMatrixResidentSide:
    """常驻侧 27 格：断言下发给会话的 tests_glob / tests_scripts /
    tests_recurse（含冷侧具名拒绝格——常驻按自身语义如实下发）。"""

    @pytest.mark.parametrize("case", _matrix_cases(), ids=_matrix_id)
    def test_resident_side(self, case):
        _tg, scripts, rec, _cold, sent = case
        want_glob, want_scripts, want_recurse = sent
        sess = open_session(Workspace.slot("/real-root", "/slot-root"),
                            leg_timeout_s=30)
        sess._session = _RecordingWorker()
        res = sess.run(RunRequest(project_root="/real-root", timeout_s=30,
                                  workspace=Workspace.slot("/real-root",
                                                           "/slot-root"),
                                  selection=Selection(tests_glob=_tg,
                                                      scripts=scripts,
                                                      recurse=rec)))
        call = sess._session.calls[0]
        assert call["tests_glob"] == want_glob
        assert call["tests_scripts"] == want_scripts
        assert call["tests_recurse"] == want_recurse
        assert res.transport == "resident"
