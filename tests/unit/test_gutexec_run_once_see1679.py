"""SEE-1679 M3 hardener——``gutexec.run_once`` 冷通道行为钉（快车道，stub 引擎）。

M3 抽取后的新接口面在快车道无行为覆盖（tidy 登记 coverage 回退根因）。
本文件用 stub spawn/闸把 ``run_once`` 的状态映射（passed / not_run /
failed / launch_error / timeout / run_error 前置拒绝）、超时两态语义、
插桩钩子时序、extra_argv 投影、env 合并、闸锚与接缝注入逐一钉住——
错误实现会让本文件变红（kill 矩阵见变异台账）。
"""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.gutexec.engine as gengine
from godot_qa_toolkit.gutexec import (
    RunRequest,
    Selection,
    SlotProvisionError,
    UnknownIsolationModeError,
    run_once,
)
# SEE-1772 §SPEC-003：私有名不再入包 `__all__`，消费方从定义模块导入
from godot_qa_toolkit.gutexec.cold import _gut_extra_args

GUT_EVIDENCE = "* test_a_ok\n[Passed]\n"


class FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class RecordingGate:
    """记录 __enter__ 收到锚的假并发闸。"""

    entered = []

    def __init__(self, root):
        self.root = root

    def __enter__(self):
        RecordingGate.entered.append(self.root)
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _gate_recorder():
    RecordingGate.entered.clear()
    yield
    RecordingGate.entered.clear()


@pytest.fixture
def spawn_calls(monkeypatch):
    """engine.spawn_godot 接缝换成记录型 stub（缺省接缝链的调用时读取面）。"""
    calls = []

    def _spawn(argv, capture_output=True, text=True, timeout=None, cwd=None,
               env=None):
        calls.append({"argv": list(argv), "env": dict(env or {}),
                      "cwd": cwd, "timeout": timeout})
        return FakeCompleted(stdout=GUT_EVIDENCE, stderr="", returncode=0)

    monkeypatch.setattr(gengine, "spawn_godot", _spawn)
    return calls


def _request(proj, **kw):
    kw.setdefault("project_root", str(proj))
    kw.setdefault("timeout_s", 30)
    kw.setdefault("command", lambda: "stub-godot")
    kw.setdefault("project_path", lambda p: p)
    kw.setdefault("gate", RecordingGate)
    return RunRequest(**kw)


class TestStatusMapping:
    def test_rc0_with_gut_evidence_is_passed(self, proj, spawn_calls):
        r = run_once(_request(proj))
        assert r.status == "passed"
        assert r.rc == 0
        assert r.transport == "cold"
        assert r.source == "text"
        assert r.elapsed_s >= 0.0

    def test_rc0_without_gut_evidence_is_not_run(self, proj, monkeypatch):
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(stdout="hello world\n", stderr="",
                                            returncode=0))
        r = run_once(_request(proj))
        assert r.status == "not_run"
        assert r.rc == 0

    def test_rc1_plain_failure_is_failed(self, proj, monkeypatch):
        """SEE-1769 §SPEC-002：有 GUT 运行证据的失败仍是 failed；无证据的
        rc≠0（立即退出/拉起失败）改归 launch_error（由 §SPEC-002 套件钉）。"""
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(
                stdout="* test_a_fail\n[Failed]\n", stderr="",
                returncode=1))
        r = run_once(_request(proj))
        assert r.status == "failed"
        assert r.rc == 1

    def test_rc1_launch_failure_is_launch_error(self, proj, monkeypatch):
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(
                stdout="error: failed to load script res://qa.gd\n",
                stderr="", returncode=1))
        r = run_once(_request(proj))
        assert r.status == "launch_error"
        assert r.rc == 1

    def test_launch_marker_with_gut_evidence_stays_failed(self, proj,
                                                          monkeypatch):
        """启动失败特征被 GUT 测试流证据否证 → 按 failed 分类（不得升格
        launch_error；判据面对截断窗口不敏感的既有契约）。"""
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(
                stdout="error: failed to load script res://x\n"
                       "* test_a_ok\n[Passed]\n",
                stderr="", returncode=1))
        r = run_once(_request(proj))
        assert r.status == "failed"

    def test_stderr_carries_into_tail_and_evidence(self, proj, monkeypatch):
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(stdout=GUT_EVIDENCE,
                                            stderr="eng: warning\n",
                                            returncode=1))
        r = run_once(_request(proj))
        assert "--- gqt: stderr ---" in r.tail
        assert "eng: warning" in r.tail
        assert r.stderr == "eng: warning\n"
        assert r.evidence["rc"] == 1

    def test_executed_scripts_and_failing_pairs_from_full_output(
            self, proj, monkeypatch):
        out = ("res://tests/a.gd\n* test_a_ok\n[Passed]\n"
               "res://tests/b.gd\n* test_b_fail\n[Failed]\n")
        monkeypatch.setattr(
            gengine, "spawn_godot",
            lambda argv, **k: FakeCompleted(stdout=out, stderr="",
                                            returncode=1))
        r = run_once(_request(proj))
        assert sorted(r.executed_scripts) == ["res://tests/a.gd",
                                              "res://tests/b.gd"]
        assert r.failing_tests == ["test_b_fail"]
        assert [list(p) for p in r.failing_pairs] == [
            ["res://tests/b.gd", "test_b_fail"]]
        assert r.evidence["failing"] == ["test_b_fail"]


class TestTimeoutSemantics:
    @staticmethod
    def _timeout_spawn(argv, capture_output=True, text=True, timeout=None,
                       cwd=None, env=None):
        raise subprocess.TimeoutExpired(cmd="godot", timeout=1,
                                        output=b"partial-out",
                                        stderr=b"partial-err")

    def test_standard_entry_maps_timeout_result(self, proj, monkeypatch):
        monkeypatch.setattr(gengine, "spawn_godot", self._timeout_spawn)
        r = run_once(_request(proj, timeout_s=7, label="L1"))
        assert r.status == "timeout"
        assert r.rc is None
        assert r.stdout == "partial-out"
        assert r.stderr == "partial-err"
        assert "--- gqt: stderr ---" in r.tail
        assert r.label == "L1"
        assert r.evidence["timeout"] is True
        assert r.evidence["timeout_s"] == 7
        assert r.transport == "cold"

    def test_raise_on_timeout_true_reraises(self, proj, monkeypatch):
        monkeypatch.setattr(gengine, "spawn_godot", self._timeout_spawn)
        with pytest.raises(subprocess.TimeoutExpired):
            run_once(_request(proj, raise_on_timeout=True))


class TestRejectionsBeforeSideEffects:
    def test_unknown_isolation_rejected_before_hooks(self, proj):
        ran = []

        def hook():
            ran.append(1)

        with pytest.raises(UnknownIsolationModeError) as ei:
            run_once(_request(proj, isolation="bogus",
                              pre_run_scripts=(hook,)))
        assert "bogus" in str(ei.value)
        assert ran == [], "具名校验必须先于插桩钩子（零副作用前置拒绝）"

    def test_unknown_isolation_rejected_before_import_cache_gate(self,
                                                                 tmp_path):
        """带 project.godot 但无 .godot 的工程：isolation 校验必须先于
        require_import_cache——否则会先炸 SlotProvisionError。"""
        p = tmp_path / "projgate"
        (p / "addons" / "gut").mkdir(parents=True)
        (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                           encoding="utf-8")
        (p / "project.godot").write_text("config_version=5\n",
                                         encoding="utf-8")
        with pytest.raises(UnknownIsolationModeError):
            run_once(_request(p, isolation="bogus"))

    def test_missing_gut_runner_fails_loud(self, tmp_path):
        p = tmp_path / "nogut"
        p.mkdir()
        with pytest.raises(FileNotFoundError):
            run_once(_request(p))

    def test_incomplete_import_cache_rejected(self, tmp_path):
        p = tmp_path / "projimp"
        (p / "addons" / "gut").mkdir(parents=True)
        (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                           encoding="utf-8")
        (p / "project.godot").write_text("config_version=5\n",
                                         encoding="utf-8")
        with pytest.raises(SlotProvisionError):
            run_once(_request(p))


class TestRequestProjection:
    def test_pre_run_hooks_run_in_order_before_spawn(self, proj, spawn_calls):
        order = []
        run_once(_request(proj, pre_run_scripts=(
            lambda: order.append("h1"), lambda: order.append("h2"))))
        assert order == ["h1", "h2"]
        assert len(spawn_calls) == 1

    def test_extra_argv_appended_after_gexit(self, proj, spawn_calls):
        run_once(_request(proj, extra_argv=("--qa-opt", "v")))
        argv = spawn_calls[0]["argv"]
        assert "-gexit" in argv
        assert argv.index("-gexit") < argv.index("--qa-opt")
        assert argv[-2:] == ["--qa-opt", "v"]

    def test_selection_faces_drive_gut_args(self, proj, spawn_calls):
        run_once(_request(proj))
        argv = spawn_calls[0]["argv"]
        gi = argv.index("-gexit")
        assert argv[gi - 2:gi] == ["-gdir=res://tests/", "-ginclude_subdirs"]

        run_once(_request(proj, selection=Selection(
            tests_glob="res://tests/unit/test_x.gd")))
        argv = spawn_calls[1]["argv"]
        gi = argv.index("-gexit")
        assert argv[gi - 3:gi] == ["-gdir=res://tests/",
                                   "-gselect=test_x", "-ginclude_subdirs"]

        run_once(_request(proj, selection=Selection(
            tests_glob="res://tests/unit")))
        argv = spawn_calls[2]["argv"]
        gi = argv.index("-gexit")
        assert argv[gi - 1:gi] == ["-gdir=res://tests/unit"]

    def test_env_extra_merged_over_host_env(self, proj, spawn_calls,
                                            monkeypatch):
        monkeypatch.setenv("GQT_HOST_MARK", "host")
        run_once(_request(proj, env_extra={"GQT_PROBE": "1"}))
        env = spawn_calls[0]["env"]
        assert env.get("GQT_PROBE") == "1"
        assert env.get("GQT_HOST_MARK") == "host"

    def test_spawn_receives_cwd_root_and_timeout(self, proj, spawn_calls):
        run_once(_request(proj, timeout_s=9))
        assert spawn_calls[0]["cwd"] == str(proj)
        assert spawn_calls[0]["timeout"] == 9

    def test_gate_uses_explicit_gate_root_then_project_root(self, proj,
                                                            spawn_calls):
        run_once(_request(proj, gate_root="/qa/anchor"))
        assert RecordingGate.entered == ["/qa/anchor"]
        run_once(_request(proj))
        assert RecordingGate.entered[-1] == str(proj)

    def test_label_propagates_to_result(self, proj, spawn_calls):
        r = run_once(_request(proj, label="leg-7"))
        assert r.label == "leg-7"

    def test_isolation_fresh_wires_one_shot_env(self, proj, monkeypatch):
        """isolation="fresh"：spawn env 换成一次性环境基底（env_extra 仍
        叠加其上）。"""
        import contextlib

        @contextlib.contextmanager
        def fake_iso():
            yield {"GQT_FRESH_MARK": "1", "PATH": "/iso/bin"}

        monkeypatch.setattr(gengine, "isolated_godot_env", fake_iso)
        seen = {}

        def _spawn(argv, capture_output=True, text=True, timeout=None,
                   cwd=None, env=None):
            seen.update(env or {})
            return FakeCompleted(stdout=GUT_EVIDENCE, stderr="",
                                 returncode=0)

        monkeypatch.setattr(gengine, "spawn_godot", _spawn)
        run_once(_request(proj, isolation="fresh",
                          env_extra={"GQT_PROBE": "1"}))
        assert seen.get("GQT_FRESH_MARK") == "1"
        assert seen.get("GQT_PROBE") == "1"


class TestSeamChain:
    def test_default_seam_reads_engine_at_call_time(self, proj, spawn_calls):
        """缺省接缝回落 engine 权威对象（调用时读取，模块补丁逐条命中）：
        engine.GlobalGodotGate 换 RecordingGate 后缺省链必须命中它。"""
        monkey = pytest.MonkeyPatch()
        try:
            monkey.setattr(gengine, "GlobalGodotGate", RecordingGate)
            r = run_once(RunRequest(
                project_root=str(proj), timeout_s=30,
                command=lambda: "stub-godot", project_path=lambda p: p))
            assert r.status == "passed"
            assert RecordingGate.entered == [str(proj)]
        finally:
            monkey.undo()

    def test_explicit_injection_overrides_engine_seam(self, proj):
        seen = {}

        def my_spawn(argv, capture_output=True, text=True, timeout=None,
                     cwd=None, env=None):
            seen["argv"] = list(argv)
            return FakeCompleted(stdout=GUT_EVIDENCE, stderr="",
                                 returncode=0)

        def engine_spawn(*a, **k):
            raise AssertionError("显式注入必须优先生效，不得回落 engine")

        old = gengine.spawn_godot
        gengine.spawn_godot = engine_spawn
        try:
            r = run_once(_request(proj, spawn=my_spawn))
            assert r.status == "passed"
            assert "-gexit" in seen["argv"]
        finally:
            gengine.spawn_godot = old


class TestGutExtraArgs:
    @staticmethod
    def test_full_face_is_recursive_root():
        assert _gut_extra_args(None) == ["-gdir=res://tests/",
                                         "-ginclude_subdirs"]

    @staticmethod
    def test_script_face_selects_single_script():
        args = _gut_extra_args("res://tests/unit/test_x.gd")
        assert args == ["-gdir=res://tests/", "-gselect=test_x",
                        "-ginclude_subdirs"]

    @staticmethod
    def test_dir_face_is_exact_dir():
        assert _gut_extra_args("res://tests/unit") == ["-gdir=res://tests/unit"]
