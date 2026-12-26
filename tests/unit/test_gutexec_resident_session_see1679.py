"""SEE-1679 M3 hardener——``ResidentSession`` 校验链/状态映射/投影与
``WorkerSession`` 会话协议行为钉（快车道，假宿主进程 + 假时钟）。

钉住定案语义：槽工作区强制、插桩腿 fail-loud 拒绝、spawn 一次定死的
字段逐项具名拒绝、校验次序、状态映射优先级（fatal > 哈希/编译拒绝 >
timeout > not_run > failed > passed）、结构化投影、会合协议（req/resp
文件、响应超时致命即停引擎、worker 早退带日志尾）——错误实现会让本
文件变红。
"""

import hashlib
import json
import subprocess
import sys
import time as time_mod
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.gutexec.engine as gengine
import godot_qa_toolkit.gutexec.resident as resident
from godot_qa_toolkit.gutexec import (
    GUT_SCRIPT_RES_PATH,
    InstrumentedLegColdOnlyError,
    ResidentSession,
    ResidentSlotRequiredError,
    ResidentUnsupportedRequestError,
    RunRequest,
    RunResult,
    Selection,
    Workspace,
    WorkspaceMismatchError,
    open_session,
)
from godot_qa_toolkit.gutexec.resident import WorkerLegResult, WorkerSession, _wc


# ---------------------------------------------------------------- 假件

class RecordingGate:
    entered = []

    def __init__(self, root):
        self.root = root

    def __enter__(self):
        RecordingGate.entered.append(self.root)
        return self

    def __exit__(self, *exc):
        return False


class FakePopen:
    """引擎替身：缺省 __init__ 时写 boot 标记（模拟宿主启动完成）。"""

    instances = []

    def __init__(self, argv, cwd=None, env=None, stdout=None, stderr=None,
                 text=True, write_boot=True, exit_immediately=False):
        self.argv = list(argv)
        self.env = dict(env or {})
        self.cwd = cwd
        # SEE-1802 2B 起 _stop_engine 对已存活进程读 VmHWM（perf 公开名
        # 经 /proc/<pid>）；假 pid=0 恒不存在 → 采样按「已退出」跳过。
        self.pid = 0
        self.killed = False
        self.wait_calls = []
        self._poll = 1 if exit_immediately else None
        self.returncode = self._poll
        self._wait_behavior = None  # callable(timeout) → 可抛 TimeoutExpired
        work = Path(cwd) / ".gqt-worker" if cwd else None
        if work is not None:
            work.mkdir(parents=True, exist_ok=True)
            if write_boot:
                (work / "boot").write_text("1", encoding="utf-8")
        FakePopen.instances.append(self)

    def poll(self):
        return self._poll

    def wait(self, timeout=None):
        self.wait_calls.append(timeout)
        if self._wait_behavior is not None:
            self._wait_behavior(timeout)
        return 0

    def kill(self):
        self.killed = True


class FakeSubprocessModule(types.ModuleType):
    STDOUT = subprocess.STDOUT
    TimeoutExpired = subprocess.TimeoutExpired
    Popen = FakePopen


class HostSimTime:
    """假宿主时钟：sleep 推进时间并模拟引擎侧动作。

    - ``boot_pending``：首次 sleep 落 boot 标记（boot 计时 > 0 可测）；
    - ``respond``：req.json 在场且 resp 缺席时按映射落 resp（leg 取自
      req——会合协议时序：引擎收到请求才应答）。
    """

    def __init__(self, slot_root, respond=None, boot_pending=False):
        self._t = 0.0
        self.slot_root = slot_root
        self.respond = dict(respond) if respond is not None else None
        self.boot_pending = boot_pending

    def monotonic(self):
        return self._t

    def sleep(self, s):
        self._t += s
        work = Path(self.slot_root) / ".gqt-worker"
        if self.boot_pending:
            work.mkdir(parents=True, exist_ok=True)
            (work / "boot").write_text("1", encoding="utf-8")
            self.boot_pending = False
            return
        if self.respond is None:
            return
        req, resp = work / "req.json", work / "resp.json"
        if req.exists() and not resp.exists():
            try:
                doc = json.loads(req.read_text(encoding="utf-8"))
            except ValueError:
                return
            body = dict(self.respond.get("default", {}))
            body["leg"] = int(doc.get("leg", -1))
            resp.write_text(json.dumps(body), encoding="utf-8")


@pytest.fixture(autouse=True)
def _protocol_state_guard():
    """假件全局状态护栏：gate 录入与进程实例账逐测试清零；接缝命名空间
    由各测试经 monkeypatch 恢复。"""
    RecordingGate.entered.clear()
    FakePopen.instances.clear()
    yield
    RecordingGate.entered.clear()
    FakePopen.instances.clear()


@pytest.fixture
def channel(monkeypatch):
    """注入 stub 接缝命名空间（time/gate 可控）。SEE-1705 M7 起 worker
    拉起居 ``engine.spawn_resident_worker``，假进程经该原语补丁接住
    （``_wc.subprocess`` 仍供 ``_stop_engine`` 的 ``TimeoutExpired`` 解析）。"""
    ns = stub_namespace()
    monkeypatch.setattr(resident, "_channel_ns", ns)
    monkeypatch.setattr(
        gengine, "spawn_resident_worker",
        lambda argv, *, cwd, env, stdout_fh: FakePopen(
            argv, cwd=cwd, env=env, stdout=stdout_fh,
            stderr=subprocess.STDOUT, text=True))
    return ns


def stub_namespace(time=None):
    return types.SimpleNamespace(
        time=time if time is not None else time_mod,
        subprocess=FakeSubprocessModule("subprocess"),
        GlobalGodotGate=RecordingGate)


@pytest.fixture
def slot_ws(tmp_path):
    proj = tmp_path / "proj"
    slot = tmp_path / "slot1"
    proj.mkdir()
    slot.mkdir()
    return Workspace.slot(project_root=str(proj), slot_root=str(slot))


def _request(slot_ws, **kw):
    kw.setdefault("project_root", slot_ws.project_root)
    kw.setdefault("workspace", slot_ws)
    kw.setdefault("timeout_s", 600)
    return RunRequest(**kw)


def _leg_ok(leg=0, **kw):
    base = dict(hash_ok=True, gut_ran=True, pass_count=2, fail_count=0,
                tests_ran=2)
    base.update(kw)
    return WorkerLegResult(leg=leg, **base)


class FakeWorker:
    """WorkerSession 替身：ResidentSession 校验/投影面的承载。"""

    instances = []

    def __init__(self, slot_root, project_root, kind, godot_bin=None,
                 leg_timeout_s=600, env_extra=None):
        self.slot_root = slot_root
        self.project_root = project_root
        self.kind = kind
        self.godot_bin = godot_bin
        self.leg_timeout_s = leg_timeout_s
        self.env_extra = dict(env_extra or {})
        self.state = SimpleNamespace(legs_run=0)
        self.dead = False
        self.boot_s = 0.0
        self.close_count = 0
        self.canary_notes = 0
        self.leg_calls = []
        self.next_leg = _leg_ok()
        self.executed = {"res://tests/a.gd", "res://tests/b.gd"}
        # M1 输出回填面：替身默认无日志分段（与 start 前的真实会话同形）；
        # 输出断言用例可按腿注入分段文本。
        self.leg_segments = {}
        FakeWorker.instances.append(self)

    def run_leg(self, **kwargs):
        self.leg_calls.append(kwargs)
        self.state.legs_run += 1
        return self.next_leg

    def _leg_executed_scripts(self, leg):
        return set(self.executed)

    def _leg_log_segment(self, leg):
        return list(self.leg_segments.get(leg, []))

    def close(self):
        self.close_count += 1

    def invalidate_window(self):
        return 7

    def note_canary(self):
        self.canary_notes += 1


@pytest.fixture
def fake_worker(monkeypatch):
    FakeWorker.instances.clear()
    monkeypatch.setattr(resident, "WorkerSession", FakeWorker)
    yield
    FakeWorker.instances.clear()


# ---------------------------------------------------------------- 入口与校验

class TestOpenSessionEntry:
    def test_real_workspace_rejected(self, tmp_path):
        with pytest.raises(ResidentSlotRequiredError):
            open_session(Workspace.real(str(tmp_path)))

    def test_slot_workspace_builds_worker_session(self, slot_ws, fake_worker):
        s = open_session(slot_ws, leg_timeout_s=42,
                         env_extra={"E": "1"}, godot_bin="/bin/g")
        assert isinstance(s, ResidentSession)
        w = FakeWorker.instances[0]
        assert w.slot_root == slot_ws.slot_root
        assert w.project_root == slot_ws.project_root
        assert w.kind == slot_ws.kind
        assert w.leg_timeout_s == 42
        assert w.env_extra == {"E": "1"}
        assert w.godot_bin == "/bin/g"

    def test_run_without_workspace_field_accepted(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        r = s.run(RunRequest(project_root=slot_ws.project_root,
                             timeout_s=600))
        assert r.status == "passed"
        assert r.transport == "resident"


class TestFailLoudChain:
    def test_instrumented_pre_run_scripts_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(InstrumentedLegColdOnlyError):
            s.run(_request(slot_ws, pre_run_scripts=(lambda: None,)))

    def test_instrumented_extra_argv_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(InstrumentedLegColdOnlyError):
            s.run(_request(slot_ws, extra_argv=("--x",)))

    def test_workspace_mismatch_rejected(self, slot_ws, tmp_path, fake_worker):
        s = open_session(slot_ws)
        other = Workspace.slot(project_root=slot_ws.project_root,
                               slot_root=str(tmp_path / "slotX"))
        with pytest.raises(WorkspaceMismatchError):
            s.run(_request(slot_ws, workspace=other))

    def test_isolation_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, isolation="fresh"))
        assert "isolation" in str(ei.value)

    def test_leg_env_extra_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, env_extra={"K": "1"}))
        assert "env_extra" in str(ei.value)

    def test_timeout_mismatch_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws, leg_timeout_s=600)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, timeout_s=99))
        assert "timeout" in str(ei.value)

    def test_gate_root_reanchor_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, gate_root="/qa/other"))
        assert "gate_root" in str(ei.value)

    def test_project_root_mismatch_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, project_root="/elsewhere"))
        assert "project_root" in str(ei.value)

    def test_foreign_script_rejected(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, script="res://other_entry.gd"))
        assert "script" in str(ei.value)

    def test_raw_gut_args_rejected_zero_launch(self, slot_ws, fake_worker):
        """SEE-1705 §SPEC-001④（Code Review MEDIUM）：原样 GUT 参数是建
        图冷通道形态，常驻腿必须具名拒绝（ResidentUnsupportedRequestError）
        且零拉起——静默丢弃会按缺省 Selection 跑成全量审计面。"""
        s = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei:
            s.run(_request(slot_ws, raw_gut_args=("-gdir=res://tests/",)))
        assert "raw_gut_args" in str(ei.value)
        assert "cold channel" in str(ei.value)
        # 空元组也是「非 None」的原样形态：拒绝判据是 is not None，
        # 真值判断会把空参数通道漏成缺省选面（QA P2 反例钉）。
        s2 = open_session(slot_ws)
        with pytest.raises(ResidentUnsupportedRequestError) as ei2:
            s2.run(_request(slot_ws, raw_gut_args=()))
        assert "raw_gut_args" in str(ei2.value)
        assert "cold channel" in str(ei2.value)
        assert FakePopen.instances == [], "拒绝路径必须零拉起"

    def test_instrumented_checked_before_workspace(self, slot_ws, tmp_path,
                                                   fake_worker):
        """校验次序：插桩拒绝最先（硬性路由规则优先于一致性校验）。"""
        s = open_session(slot_ws)
        other = Workspace.slot(project_root=slot_ws.project_root,
                               slot_root=str(tmp_path / "slotX"))
        with pytest.raises(InstrumentedLegColdOnlyError):
            s.run(RunRequest(project_root=slot_ws.project_root,
                             workspace=other, timeout_s=600,
                             extra_argv=("--x",)))

    def test_workspace_checked_before_timeout(self, slot_ws, tmp_path,
                                               fake_worker):
        """校验次序：工作区一致性先于超时一致性（r3 定案）。"""
        s = open_session(slot_ws)
        other = Workspace.slot(project_root=slot_ws.project_root,
                               slot_root=str(tmp_path / "slotX"))
        with pytest.raises(WorkspaceMismatchError):
            s.run(RunRequest(project_root=slot_ws.project_root,
                             workspace=other, timeout_s=99))

    def test_compatible_request_passes_chain(self, slot_ws, fake_worker):
        s = open_session(slot_ws, leg_timeout_s=600)
        r = s.run(_request(slot_ws, gate_root=slot_ws.project_root,
                           script=GUT_SCRIPT_RES_PATH))
        assert r.status == "passed"


# ---------------------------------------------------------------- 状态映射

class TestStatusMapping:
    @staticmethod
    def _run(slot_ws, fake_worker, leg):
        s = open_session(slot_ws)
        s._session.next_leg = leg
        return s.run(_request(slot_ws))

    def test_fatal_maps_run_error_even_when_leg_would_pass(self, slot_ws,
                                                           fake_worker):
        """优先级：fatal > 跑完面（fatal+gut_ran=True+零失败 ≠ passed）。"""
        r = self._run(slot_ws, fake_worker,
                      _leg_ok(fatal=True, fatal_reason="closure reload"))
        assert r.status == "run_error"
        assert r.rc == 1

    def test_fatal_outranks_dir_capped(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker,
                      _leg_ok(fatal=True, fatal_reason="x", dir_capped=True))
        assert r.status == "run_error"
        assert r.rc == 1

    def test_hash_gate_mismatch_maps_run_error(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker, _leg_ok(hash_ok=False))
        assert r.status == "run_error"
        assert r.rc == 1

    def test_target_compile_invalid_maps_run_error(self, slot_ws,
                                                   fake_worker):
        r = self._run(slot_ws, fake_worker,
                      _leg_ok(target_compile_invalid=True))
        assert r.status == "run_error"
        assert r.rc == 1

    def test_dir_capped_maps_timeout_with_rc_none(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker,
                      _leg_ok(gut_ran=False, dir_capped=True,
                              dir_wait_ms=1000))
        assert r.status == "timeout"
        assert r.rc is None

    def test_no_gut_run_maps_not_run(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker, _leg_ok(gut_ran=False))
        assert r.status == "not_run"
        assert r.rc == 0

    def test_failures_map_failed(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker,
                      _leg_ok(fail_count=1,
                              failing_tests={"test_x"},
                              failing_scripts={("res://t.gd", "test_x")}))
        assert r.status == "failed"
        assert r.rc == 1

    def test_clean_pass_maps_passed(self, slot_ws, fake_worker):
        r = self._run(slot_ws, fake_worker, _leg_ok())
        assert r.status == "passed"
        assert r.rc == 0


class TestProjection:
    def test_structured_projection_fields(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        s._session.next_leg = _leg_ok(
            fail_count=1, failing_tests={"test_b", "test_a"},
            failing_scripts={("res://b.gd", "test_b"),
                             ("res://a.gd", "test_a")},
            timings={"gut_ms": 1500})
        r = s.run(_request(slot_ws, label="L5"))
        assert r.transport == "resident"
        assert r.source == "structured"
        assert r.tests_ran == 2
        assert r.pass_count == 2
        assert r.fail_count == 1
        assert r.failing_tests == ["test_a", "test_b"]
        assert [list(p) for p in r.failing_pairs] == [
            ["res://a.gd", "test_a"], ["res://b.gd", "test_b"]]
        assert sorted(r.executed_scripts) == ["res://tests/a.gd",
                                              "res://tests/b.gd"]
        assert r.elapsed_s == 1.5
        assert r.label == "L5"
        assert r.evidence["hash_ok"] is True
        assert r.evidence["fatal"] is False
        assert "reload" in r.evidence and "timings" in r.evidence
        assert r.evidence["dir_capped"] is False

    def test_executed_scripts_come_from_leg_log_not_failure_set(
            self, slot_ws, fake_worker):
        """通过腿（零失败）也必须报完整执行集——执行账不得以失败集冒充。"""
        s = open_session(slot_ws)
        s._session.next_leg = _leg_ok()  # fail_count=0
        s._session.executed = {"res://tests/full.gd"}
        r = s.run(_request(slot_ws))
        assert r.status == "passed"
        assert r.executed_scripts == ["res://tests/full.gd"]


class TestDelegation:
    def test_lifecycle_surface_delegates_to_worker(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        w = FakeWorker.instances[0]
        assert s.dead is False
        assert s.boot_s == 0.0
        assert s.invalidate_window() == 7
        s.note_canary()
        assert w.canary_notes == 1
        s.run(_request(slot_ws))
        assert s.dead is False
        with s:
            pass
        assert w.close_count == 1

    def test_close_closes_worker_session(self, slot_ws, fake_worker):
        s = open_session(slot_ws)
        s.close()
        assert FakeWorker.instances[0].close_count == 1


# ---------------------------------------------------------------- 接缝命名空间

class TestChannelNamespaceSeam:
    def test_unregistered_falls_back_to_leaf_authority(self, monkeypatch):
        monkeypatch.setattr(resident, "_channel_ns", None)
        import subprocess as subprocess_mod
        assert _wc.time is time_mod
        assert _wc.subprocess is subprocess_mod
        assert _wc.GlobalGodotGate is gengine.GlobalGodotGate
        with pytest.raises(AttributeError):
            _wc.nonexistent_seam

    def test_registered_namespace_resolved_at_access(self):
        """注册必须经 ``bind_channel_namespace`` 生效（注册函数自身被钉）：
        注册后属性访问即时读取，重绑定即时生效；卸下后恢复原命名空间。"""
        original = resident._channel_ns
        marker = object()
        ns = SimpleNamespace(marker=marker)
        resident.bind_channel_namespace(ns)
        try:
            assert resident._channel_ns is ns
            assert _wc.marker is marker
            rebinding = object()
            ns.marker = rebinding
            assert _wc.marker is rebinding, "属性访问即时读取（补丁即时生效）"
        finally:
            resident.bind_channel_namespace(original)
        assert resident._channel_ns is original, "护栏：注册态必须可恢复"


# ---------------------------------------------------------------- 会话协议

class TestWorkerSessionProtocol:
    @staticmethod
    def _session(tmp_path):
        slot = tmp_path / "slotp"
        slot.mkdir()
        return WorkerSession(str(slot), str(tmp_path / "proj"), "linux",
                             godot_bin="/bin/stub", leg_timeout_s=2,
                             env_extra={"E": "1"})

    def test_start_spawns_host_with_env_and_clears_stale(self, tmp_path,
                                                         channel,
                                                         monkeypatch):
        s = self._session(tmp_path)
        work = Path(s.slot_root) / ".gqt-worker"
        work.mkdir(parents=True)
        for stale in ("boot", "stop", "resp.json", "req-1-aa.json"):
            (work / stale).write_text("stale", encoding="utf-8")
        sim = HostSimTime(s.slot_root, boot_pending=True)
        channel.time = sim
        monkeypatch.setattr(
            gengine, "spawn_resident_worker",
            lambda argv, *, cwd, env, stdout_fh: FakePopen(
                argv, cwd=cwd, env=env, stdout=stdout_fh,
                stderr=subprocess.STDOUT, text=True, write_boot=False))
        s.start()
        proc = FakePopen.instances[-1]
        assert "--headless" in proc.argv
        assert "res://.gqt_worker_host.gd" in proc.argv
        assert proc.env.get("E") == "1"
        assert not (work / "req-1-aa.json").exists(), "陈旧会合文件必须清场"
        assert not (work / "resp.json").exists()
        assert (Path(s.slot_root) / ".gqt_worker_host.gd").is_file()
        assert s.boot_s > 0, "boot 计时必须走接缝时钟"
        s.close()
        assert (work / "stop").exists()
        assert s.state.proc is None

    def test_worker_exit_before_boot_raises_and_leg_stops_engine(
            self, tmp_path, channel, monkeypatch):
        """worker 启动即退：boot 等待期发现进程已死 → RuntimeError；
        异常发生在 gated 腿体内 → 放槽前必须停引擎（§SPEC-018）。"""
        s = self._session(tmp_path)
        work = Path(s.slot_root) / ".gqt-worker"
        work.mkdir(parents=True)
        (work / "worker-log.txt").write_text("Godot v4.6 crashed\n",
                                             encoding="utf-8")
        monkeypatch.setattr(
            gengine, "spawn_resident_worker",
            lambda argv, *, cwd, env, stdout_fh: FakePopen(
                argv, cwd=cwd, env=env, stdout=stdout_fh,
                stderr=subprocess.STDOUT, text=True, write_boot=False,
                exit_immediately=True))
        with pytest.raises(RuntimeError, match="exited before boot"):
            s.run_leg(0, "res://t.gd", "sha", [], "res://tests/")
        assert (work / "stop").exists(), "腿异常路径必须先停引擎再放槽"
        s.close()

    def test_boot_timeout_raises(self, tmp_path, channel, monkeypatch):
        s = self._session(tmp_path)
        channel.time = HostSimTime(s.slot_root)  # 永不落 boot
        monkeypatch.setattr(
            gengine, "spawn_resident_worker",
            lambda argv, *, cwd, env, stdout_fh: FakePopen(
                argv, cwd=cwd, env=env, stdout=stdout_fh,
                stderr=subprocess.STDOUT, text=True, write_boot=False))
        try:
            with pytest.raises(RuntimeError, match="boot timeout"):
                s.start()
        finally:
            # start() 已打开日志句柄；boot 超时路径必须不泄漏（测试卫生）
            log_fh = getattr(s.state, "log_fh", None)
            if log_fh is not None:
                log_fh.close()

    def test_leg_roundtrip_writes_request_and_consumes_response(
            self, tmp_path, channel):
        s = self._session(tmp_path)
        target = Path(s.slot_root) / "res_t.gd"
        target.write_text("extends RefCounted\n", encoding="utf-8")
        sha = hashlib.sha1(target.read_bytes()).hexdigest()
        respond = {"default": {"hash_ok": True, "gut_ran": True, "pass": 2,
                               "fail": 1, "tests_ran": 3,
                               "reload": {"res://res_t.gd": 0},
                               "source_sha": {"res://res_t.gd": sha}}}
        channel.time = HostSimTime(s.slot_root, respond=respond)
        s.start()
        result = s.run_leg(0, "res://res_t.gd", "sha", [], "res://tests/")
        assert result.ok is True
        assert result.hash_ok is True
        assert result.pass_count == 2
        assert result.fail_count == 1
        assert result.tests_ran == 3
        assert result.fatal is False
        assert s.state.legs_run == 1
        work = Path(s.slot_root) / ".gqt-worker"
        assert not (work / "resp.json").exists(), "响应文件必须被消费"
        req_doc = json.loads((work / "req.json").read_text(encoding="utf-8"))
        assert req_doc["leg"] == 0
        assert req_doc["target_res"] == "res://res_t.gd"
        assert req_doc["tests_glob"] == "res://tests/"
        # 显式目录面：递归复刻项目 .gutconfig.json（本夹具无配置 → false）
        assert req_doc["tests_recurse"] is False
        assert "dir_wait_ms" in req_doc
        s.close()

    def test_response_timeout_marks_dead_and_stops_engine(self, tmp_path,
                                                           channel):
        s = self._session(tmp_path)
        channel.time = HostSimTime(s.slot_root)  # 引擎不应答
        s.start()
        work = Path(s.slot_root) / ".gqt-worker"
        result = s.run_leg(3, "res://t.gd", "sha", [], "res://tests/")
        assert result.fatal is True
        assert "response timeout" in result.fatal_reason
        assert s.dead is True
        assert (work / "stop").exists(), "超时腿必须先停引擎再放槽"
        s.close()

    def test_worker_exit_during_leg_is_fatal(self, tmp_path, channel):
        s = self._session(tmp_path)
        channel.time = HostSimTime(s.slot_root)
        s.start()
        FakePopen.instances[-1]._poll = 0  # 腿中退出
        result = s.run_leg(1, "res://t.gd", "sha", [], "res://tests/")
        assert result.fatal is True
        assert s.dead is True
        s.close()

    def test_dead_session_returns_fatal_without_start(self, tmp_path,
                                                      channel):
        s = self._session(tmp_path)
        s.dead = True
        s.dead_reason = "prior fatal"
        result = s.run_leg(2, "res://t.gd", "sha", [], "res://tests/")
        assert result.fatal is True
        assert result.fatal_reason == "prior fatal"
        assert FakePopen.instances == []

    def test_hash_gate_mismatch_is_session_fatal(self, tmp_path, channel):
        s = self._session(tmp_path)
        (Path(s.slot_root) / "res_t.gd").write_text(
            "extends RefCounted\n", encoding="utf-8")
        respond = {"default": {"hash_ok": True, "gut_ran": True,
                               "reload": {},
                               "source_sha": {"res://res_t.gd": "deadbeef"}}}
        channel.time = HostSimTime(s.slot_root, respond=respond)
        s.start()
        result = s.run_leg(0, "res://res_t.gd", "sha", [], "res://tests/")
        assert result.fatal is True
        assert "hash gate" in result.fatal_reason
        assert s.dead is True
        s.close()

    def test_gate_entry_exception_propagates_and_engine_kept(
            self, tmp_path, channel):
        """闸入口失败发生在 gated 腿体外：异常如实上抛，会话引擎归调用方
        close（spawn 一次的会话所有权语义），不在此路径就地停引擎。"""
        s = self._session(tmp_path)
        channel.time = HostSimTime(s.slot_root)
        s.start()

        class BoomGate:
            def __init__(self, root):
                pass

            def __enter__(self):
                raise RuntimeError("gate boom")

            def __exit__(self, *exc):
                return False

        channel.GlobalGodotGate = BoomGate
        with pytest.raises(RuntimeError, match="gate boom"):
            s.run_leg(0, "res://t.gd", "sha", [], "res://tests/")
        assert FakePopen.instances[-1].wait_calls == [], \
            "闸入口失败不触发停引擎序列（引擎归会话持有）"
        s.close()
        assert FakePopen.instances[-1].wait_calls, "close 必须停引擎"

    def test_stop_engine_kills_on_wait_timeout(self, tmp_path, channel):
        s = self._session(tmp_path)
        channel.time = HostSimTime(s.slot_root)
        s.start()
        proc = FakePopen.instances[-1]

        def _wait_hang(timeout=None):
            if timeout == 10:
                raise subprocess.TimeoutExpired(cmd="godot", timeout=10)
            return 0

        proc._wait_behavior = _wait_hang
        s.close()
        assert proc.killed is True
        assert s.state.proc is None

    def test_log_segment_guards(self, tmp_path):
        s = self._session(tmp_path)
        assert s._leg_log_segment(0) == [], "start 前投影必须安全（空分段）"
        s._log_path = tmp_path / "missing-log.txt"
        assert s._leg_log_segment(0) == []

    def test_executed_scripts_from_leg_log_segment(self, tmp_path):
        s = self._session(tmp_path)
        log = tmp_path / "worker-log.txt"
        log.write_text(
            "GQT_WORKER_LEG_BEGIN 0\n"
            "res://tests/a.gd\n"
            "* test_a_ok\n"
            "[Passed]\n"
            "res://tests/b.gd\n"
            "* test_b_fail\n"
            "[Failed]\n"
            "GQT_WORKER_LEG_END 0 ok\n"
            "GQT_WORKER_LEG_BEGIN 1\n"
            "res://tests/other.gd\n"
            "GQT_WORKER_LEG_END 1 ok\n",
            encoding="utf-8")
        s._log_path = log
        assert s._leg_executed_scripts(0) == {"res://tests/a.gd",
                                              "res://tests/b.gd"}
        assert s._leg_executed_scripts(1) == {"res://tests/other.gd"}
        assert s._leg_log_segment(0) != s._leg_log_segment(1)

    def test_invalidate_window_counts_legs_since_canary(self, tmp_path,
                                                        channel):
        """canary 锚定在 note 时的腿计数：其后每完成一腿窗口 +1（调用方
        `_apply_canary` 在 canary 腿核验后 note——窗口 = 其后新增腿数）。"""
        s = self._session(tmp_path)
        respond = {"default": {"hash_ok": True, "gut_ran": True,
                               "reload": {}, "source_sha": {}}}
        channel.time = HostSimTime(s.slot_root, respond=respond)
        s.start()
        for leg in (-1, 0, 1):
            s.run_leg(leg, "res://t.gd", "sha", [], "res://tests/")
        assert s.invalidate_window() == 3, "无 canary 锚 → 全部腿在窗口内"
        s.note_canary()
        s.run_leg(2, "res://t.gd", "sha", [], "res://tests/")
        assert s.invalidate_window() == 0
        s.run_leg(3, "res://t.gd", "sha", [], "res://tests/")
        assert s.invalidate_window() == 1
        s.close()
