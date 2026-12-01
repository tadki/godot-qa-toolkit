"""SEE-1679 M3 hardener——``gutexec.run_legs`` 路由/等价门/生命周期行为钉
（快车道，假会话 + 假冷通道）。

钉住定案语义：fail-closed 缺省恒冷、插桩/进程形态字段硬路由冷、等价门
拒绝降冷并如实落 gate_events、冷腿闸锚 = ``workspace.gate_anchor``、
自建会话任何退出路径都 close、注入会话生命周期归调用方、工作区不一致
具名拒绝——错误实现会让本文件变红。
"""

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.gutexec as gutexec
from godot_qa_toolkit.gutexec import (
    EquivalenceGate,
    LegSpec,
    LegsResult,
    RoutePolicy,
    RunRequest,
    RunResult,
    Selection,
    Workspace,
    WorkspaceMismatchError,
    run_legs,
)


class FakeResident:
    """open_session 替身：记录构造与 run/close。"""

    instances = []

    def __init__(self, workspace, leg_timeout_s=600, env_extra=None):
        self.workspace = workspace
        self.leg_timeout_s = leg_timeout_s
        self.env_extra = env_extra
        self.requests = []
        self.close_count = 0
        self.next_result = RunResult(status="passed", rc=0, tail="",
                                     transport="resident",
                                     source="structured")
        FakeResident.instances.append(self)

    def run(self, request):
        self.requests.append(request)
        return self.next_result

    def close(self):
        self.close_count += 1


class FakeCold:
    """run_once 替身：记录 RunRequest，返回可脚本化结果。"""

    def __init__(self):
        self.requests = []
        self.next_result = RunResult(status="passed", rc=0, tail="",
                                     transport="cold")
        self.error = None

    def __call__(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.next_result


@pytest.fixture
def slot_ws(tmp_path):
    proj = tmp_path / "proj"
    slot = tmp_path / "slot1"
    proj.mkdir()
    slot.mkdir()
    return Workspace.slot(project_root=str(proj), slot_root=str(slot))


@pytest.fixture
def fakes(monkeypatch, slot_ws):
    """把 open_session / run_once 换成记录型替身（统一入口的接缝面）。"""
    FakeResident.instances.clear()
    resident_calls = []
    cold = FakeCold()

    def _open_session(workspace, leg_timeout_s=600, env_extra=None,
                      godot_bin=None):
        resident_calls.append({"workspace": workspace,
                               "timeout": leg_timeout_s,
                               "env": env_extra})
        return FakeResident(workspace, leg_timeout_s=leg_timeout_s,
                            env_extra=env_extra)

    monkeypatch.setattr(gutexec, "open_session", _open_session)
    monkeypatch.setattr(gutexec, "run_once", cold)
    return SimpleNamespace(resident_calls=resident_calls, cold=cold,
                           cold_result=cold.next_result)


ALLOW = RoutePolicy(allow_resident=lambda spec: True)


class TestWorkspaceShapes:
    def test_real_and_slot_constructors(self, tmp_path):
        proj = str(tmp_path / "p")
        w = Workspace.real(proj)
        assert w.project_root == proj
        assert w.slot_root is None
        assert w.exec_root == proj
        assert w.gate_anchor == proj

        s = Workspace.slot(project_root=proj, slot_root=str(tmp_path / "s"),
                           kind="win64")
        assert s.kind == "win64"
        assert s.exec_root == str(tmp_path / "s")

    def test_gate_anchor_explicit_wins_over_real_root(self, tmp_path):
        proj = str(tmp_path / "p")
        w = Workspace(project_root=proj, slot_root=str(tmp_path / "s"),
                      gate_root="/qa/explicit")
        assert w.gate_anchor == "/qa/explicit"

    def test_slot_gate_anchor_defaults_to_real_root(self, slot_ws):
        assert slot_ws.gate_anchor == slot_ws.project_root
        assert slot_ws.gate_anchor != slot_ws.exec_root

    def test_workspace_equality_by_value(self, tmp_path):
        a = Workspace.slot("/p", "/s")
        b = Workspace.slot("/p", "/s")
        c = Workspace.slot("/p", "/s2")
        assert a == b
        assert a != c


class TestRouting:
    def test_default_policy_is_fail_closed_all_cold(self, slot_ws, fakes):
        lr = run_legs(slot_ws, Selection(), [LegSpec(label="a"),
                                             LegSpec(label="b")])
        assert lr.transports == ["cold", "cold"]
        assert fakes.resident_calls == []
        assert lr.gate_events == []

    def test_policy_allow_routes_resident(self, slot_ws, fakes):
        lr = run_legs(slot_ws, Selection(tests_glob="res://tests/"),
                      [LegSpec(label="r1")], policy=ALLOW, timeout_s=9)
        assert lr.transports == ["resident"]
        assert len(fakes.resident_calls) == 1
        assert fakes.resident_calls[0]["workspace"] == slot_ws
        assert fakes.resident_calls[0]["timeout"] == 9
        req = FakeResident.instances[0].requests[0]
        assert req.project_root == slot_ws.project_root
        assert req.workspace == slot_ws
        assert req.selection.tests_glob == "res://tests/"
        assert req.label == "r1"
        assert req.timeout_s == 9

    def test_instrumented_leg_hard_routes_cold(self, slot_ws, fakes):
        """pre_run_scripts / extra_argv / 腿级 env / isolation 任一在场 →
        恒冷（fail-loud 语义的路由面：不给常驻补通道，不静默丢弃）。"""
        legs = [
            LegSpec(label="hook", pre_run_scripts=(lambda: None,)),
            LegSpec(label="argv", extra_argv=("--x",)),
            LegSpec(label="env", env_extra={"K": "1"}),
            LegSpec(label="iso", isolation="fresh"),
        ]
        lr = run_legs(slot_ws, Selection(), legs, policy=ALLOW)
        assert lr.transports == ["cold", "cold", "cold", "cold"]
        assert fakes.resident_calls == []

    def test_policy_deny_routes_cold(self, slot_ws, fakes):
        deny = RoutePolicy(allow_resident=lambda spec: False)
        lr = run_legs(slot_ws, Selection(), [LegSpec()], policy=deny)
        assert lr.transports == ["cold"]
        assert fakes.resident_calls == []

    def test_policy_sees_leg_spec(self, slot_ws, fakes):
        seen = []

        def policy(spec):
            seen.append(spec.label)
            return False

        run_legs(slot_ws, Selection(), [LegSpec(label="z")],
                 policy=RoutePolicy(allow_resident=policy))
        assert seen == ["z"]

    def test_gate_rejection_falls_back_cold_with_event(self, slot_ws, fakes):
        seen_ws = []

        def before(ws, spec):
            seen_ws.append(ws)
            return "parity-window-closed"

        lr = run_legs(slot_ws, Selection(), [LegSpec()],
                      policy=ALLOW,
                      equivalence=EquivalenceGate(before_resident=before))
        assert lr.transports == ["cold"]
        assert any("parity-window-closed" in e for e in lr.gate_events)
        assert seen_ws == [slot_ws]
        assert fakes.resident_calls == []

    def test_gate_pass_then_after_leg_event_recorded(self, slot_ws, fakes):
        after_args = []

        def after(spec, result):
            after_args.append((spec.label, result.status))
            return "verdict-disproved"

        lr = run_legs(slot_ws, Selection(), [LegSpec(label="v")],
                      policy=ALLOW,
                      equivalence=EquivalenceGate(after_leg=after))
        assert lr.transports == ["resident"]
        assert lr.gate_events == ["verdict-disproved"]
        assert after_args == [("v", "passed")]

    def test_transports_mirror_leg_results(self, slot_ws, fakes):
        fakes.cold.next_result = RunResult(status="failed", rc=1, tail="",
                                           transport="cold")
        lr = run_legs(slot_ws, Selection(),
                      [LegSpec(label="r"), LegSpec(env_extra={"K": "1"})],
                      policy=ALLOW)
        assert isinstance(lr, LegsResult)
        assert [r.status for r in lr.legs] == ["passed", "failed"]
        assert lr.transports == ["resident", "cold"]


class TestProjection:
    def test_leg_fields_override_common_selection(self, slot_ws, fakes):
        """腿级 tests_glob/scripts 覆盖公共缺省；recurse 由公共 Selection
        透传；两路由共用同一投影（先证常驻腿，再证硬路由冷腿）。"""
        common = Selection(tests_glob="res://tests/", scripts=(),
                           recurse=True)
        run_legs(slot_ws, common,
                 [LegSpec(tests_glob="res://unit/test_a.gd",
                          scripts=("res://s1.gd",)),
                  LegSpec()],
                 policy=ALLOW)
        overridden = FakeResident.instances[0].requests[0].selection
        assert overridden.tests_glob == "res://unit/test_a.gd"
        assert overridden.scripts == ("res://s1.gd",)
        assert overridden.recurse is True
        inherited = FakeResident.instances[0].requests[1].selection
        assert inherited.tests_glob == "res://tests/"
        assert inherited.scripts == ()
        assert inherited.recurse is True

    def test_cold_leg_selection_same_projection(self, slot_ws, fakes):
        run_legs(slot_ws, Selection(tests_glob="res://tests/"),
                 [LegSpec(tests_glob="res://unit/test_a.gd",
                          env_extra={"K": "1"})],
                 policy=ALLOW)
        cold_sel = fakes.cold.requests[0].selection
        assert cold_sel.tests_glob == "res://unit/test_a.gd"

    def test_leg_env_merges_over_common_env(self, slot_ws, fakes):
        run_legs(slot_ws, Selection(),
                 [LegSpec(env_extra={"B": "2"})],
                 policy=ALLOW, env_extra={"A": "1", "B": "1"})
        assert fakes.cold.requests[0].env_extra == {"A": "1", "B": "2"}

    def test_no_env_at_all_projects_none(self, slot_ws, fakes):
        run_legs(slot_ws, Selection(), [LegSpec()])
        assert fakes.cold.requests[0].env_extra is None

    def test_cold_leg_gate_anchor_is_real_root(self, slot_ws, fakes):
        run_legs(slot_ws, Selection(), [LegSpec()])
        assert fakes.cold.requests[0].gate_root == slot_ws.project_root

    def test_cold_leg_gate_anchor_uses_explicit_gate_root(self, tmp_path,
                                                          fakes):
        w = Workspace(project_root=str(tmp_path / "p"),
                      slot_root=str(tmp_path / "s"),
                      gate_root="/qa/explicit")
        run_legs(w, Selection(), [LegSpec()])
        assert fakes.cold.requests[0].gate_root == "/qa/explicit"

    def test_cold_leg_carries_instrumentation_and_isolation(self, slot_ws,
                                                            fakes):
        hooks = (lambda: None,)
        run_legs(slot_ws, Selection(),
                 [LegSpec(pre_run_scripts=hooks, extra_argv=("--x",),
                          isolation="fresh", label="L9")])
        req = fakes.cold.requests[0]
        assert req.pre_run_scripts == hooks
        assert req.extra_argv == ("--x",)
        assert req.isolation == "fresh"
        assert req.label == "L9"
        assert req.project_root == slot_ws.exec_root


class TestSessionLifecycle:
    def test_own_session_opened_once_and_closed(self, slot_ws, fakes):
        lr = run_legs(slot_ws, Selection(),
                      [LegSpec(label="a"), LegSpec(label="b")],
                      policy=ALLOW, timeout_s=5,
                      env_extra={"C": "1"})
        assert lr.transports == ["resident", "resident"]
        assert len(fakes.resident_calls) == 1
        assert fakes.resident_calls[0]["env"] == {"C": "1"}
        assert FakeResident.instances[0].close_count == 1
        assert len(FakeResident.instances[0].requests) == 2

    def test_own_session_closed_when_cold_leg_raises(self, slot_ws, fakes):
        """首腿常驻开会话，次腿冷通道抛异常 → 异常如实传播且会话必 close。"""
        fakes.cold.error = RuntimeError("cold boom")
        with pytest.raises(RuntimeError, match="cold boom"):
            run_legs(slot_ws, Selection(),
                     [LegSpec(label="r"), LegSpec(env_extra={"K": "1"})],
                     policy=ALLOW)
        assert FakeResident.instances[0].close_count == 1

    def test_no_session_opened_when_all_legs_cold(self, slot_ws, fakes):
        fakes.cold.error = RuntimeError("cold boom")
        with pytest.raises(RuntimeError, match="cold boom"):
            run_legs(slot_ws, Selection(), [LegSpec(env_extra={"K": "1"})])
        assert FakeResident.instances == []

    def test_own_session_closed_when_after_leg_raises(self, slot_ws, fakes):
        def boom(spec, result):
            raise RuntimeError("after boom")

        with pytest.raises(RuntimeError, match="after boom"):
            run_legs(slot_ws, Selection(), [LegSpec()], policy=ALLOW,
                     equivalence=EquivalenceGate(after_leg=boom))
        assert FakeResident.instances[0].close_count == 1

    def test_injected_session_reused_and_not_closed(self, slot_ws, fakes):
        mine = FakeResident(slot_ws)
        lr = run_legs(slot_ws, Selection(),
                      [LegSpec(label="a"), LegSpec(label="b")],
                      policy=ALLOW, session=mine)
        assert lr.transports == ["resident", "resident"]
        assert fakes.resident_calls == []
        assert len(mine.requests) == 2
        assert mine.close_count == 0

    def test_injected_session_mismatch_rejected_before_legs(self, slot_ws,
                                                            fakes):
        other = Workspace.slot(project_root=slot_ws.project_root,
                               slot_root="/other/slot")
        mine = FakeResident(other)
        with pytest.raises(WorkspaceMismatchError):
            run_legs(slot_ws, Selection(), [LegSpec()], policy=ALLOW,
                     session=mine)
        assert mine.requests == []
        assert fakes.cold.requests == []
        assert mine.close_count == 0

    def test_matching_injected_session_accepted(self, slot_ws, fakes):
        mine = FakeResident(replace(slot_ws))
        lr = run_legs(slot_ws, Selection(), [LegSpec()], policy=ALLOW,
                      session=mine)
        assert lr.transports == ["resident"]
        assert len(mine.requests) == 1
