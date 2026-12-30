"""B06c §SPEC-028：独立冷多脚本精确批原语、标准会话 allow_bail 与 perf Gherkin 画像。

全部经构造/参数依赖注入（RunRequest.spawn / gate、ResidentSession 注入会话），
零 monkeypatch 补丁缝（E4a 零新增）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit.gutexec import cold as cold_mod
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.gutexec.resident import ResidentSession, WorkerLegResult, WorkerSession
from godot_qa_toolkit.gutexec.types import (
    ColdSelectionUnsupportedError, RunRequest, Selection, UnknownIsolationModeError,
)

_A = "res://tests/unit/test_alpha.gd"
_AB = "res://tests/unit/test_alpha_extra.gd"
_B = "res://tests/e2e/test_beta.gd"
_TARGETS = (_A, _AB, _B)

_SUMMARY = (
    "\n==============================================\n"
    "= Run Summary\n==============================================\n"
    "Scripts               3\nTests                9\n"
    "Passing Tests         8\nFailing Tests         1\n"
    "Time              0.120s\n---- 1 failing tests ----\n"
)


def _gut_out(scripts=_TARGETS) -> str:
    body = "".join(
        f"{s}\n* test_one\n    [Passed]\n* test_bad\n    [Failed]:  [1] expected [2]\n"
        if s == _AB else f"{s}\n* test_one\n    [Passed]\n"
        for s in scripts
    )
    return body + _SUMMARY


def _completed(argv, rc=1, out=None):
    return subprocess.CompletedProcess(argv, rc, out if out is not None else _gut_out(), "")


def _spy_spawn(seen, out=None, rc=1):
    def _spawn(argv, **kw):
        seen.append({"argv": list(argv), "kw": kw})
        return _completed(argv, rc=rc, out=out)
    return _spawn


def _project(tmp_path: Path) -> Path:
    p = tmp_path / "proj"
    p.mkdir()
    (p / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    g = p / ".godot"
    g.mkdir()
    for name in ("uid_cache.bin", "imported", "global_script_class_cache.cfg"):
        (g / name).write_text("x", encoding="utf-8")
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n", encoding="utf-8")
    return p


def test_script_batch_argv_clears_dirs_and_lists_exact_paths():
    argv = cold_mod.script_batch_argv(_TARGETS)
    assert argv == ["-gdir=", "-gtest=" + ",".join(_TARGETS)]
    assert all(a != "-gselect" and not a.startswith("-gselect=") for a in argv)
    one = cold_mod.script_batch_argv((_A,))
    assert one == ["-gdir=", f"-gtest={_A}"]


def test_run_script_batch_one_process_standard_account_and_exact_executed(tmp_path):
    proj = _project(tmp_path)
    seen = []
    out = _gut_out(_TARGETS)
    req = RunRequest(project_root=str(proj), spawn=_spy_spawn(seen, out=out, rc=1))
    res = cold_mod.run_script_batch(req, list(_TARGETS))
    assert len(seen) == 1, "一进程跑一批脚本"
    argv = seen[0]["argv"]
    assert argv.count("-gexit") == 1 and argv[-1] == "-gexit"
    assert "-gdir=" in argv and f"-gtest={','.join(_TARGETS)}" in argv
    assert sum(1 for a in argv if a.startswith("-gtest")) == 1
    assert set(res.executed_scripts) == set(_TARGETS)
    assert len(res.executed_scripts) == len(_TARGETS)
    assert res.status == "failed" and res.rc == 1
    assert (_AB, "test_bad") in [tuple(p) for p in res.failing_pairs]


def test_run_once_consumes_script_batch_and_single_pre_hook(tmp_path):
    proj = _project(tmp_path)
    hook = "res://hooks/custom_probe_hook.gd"
    for mark, explicit, expect_one_hook in (
        (False, hook, True), (True, None, True), (False, None, False),
    ):
        seen = []
        req = RunRequest(
            project_root=str(proj), script_batch=_TARGETS,
            pre_run_hook_res=explicit, mark_current_test=mark,
            spawn=_spy_spawn(seen, out=_gut_out(), rc=0))
        res = cold_mod.run_once(req)
        assert res.status == "passed" and set(res.executed_scripts) == set(_TARGETS)
        assert len(res.executed_scripts) == len(_TARGETS)
        argv = seen[0]["argv"]
        hooks = [a for a in argv if a.startswith("-gpre_run_script")]
        assert len(hooks) == (1 if expect_one_hook else 0)
        assert argv.count("-gexit") == 1
        assert argv.index("-gtest=" + ",".join(_TARGETS)) < argv.index("-gexit")
        assert not list((proj / "addons").glob("gqt_test_mark_*.gd")), "mark 临时钩子用后即清"


def test_script_batch_mutual_exclusion_fails_before_spawn(tmp_path):
    proj = _project(tmp_path)
    bad_cases = [
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   selection=Selection(scripts=(_A,))),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   selection=Selection(tests_glob="res://tests/unit")),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   raw_gut_args=("-gdir=res://tests",)),
        RunRequest(project_root=str(proj), script_batch=(_A, "res://tests/a.tscn")),
        RunRequest(project_root=str(proj), script_batch=()),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   pre_run_hook_res="res://h.gd", mark_current_test=True),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   extra_argv=("-gpre_run_script=res://other.gd",)),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   extra_argv=("-gexit",)),
        RunRequest(project_root=str(proj), script_batch=_TARGETS,
                   pre_run_scripts=(lambda: None,)),
    ]
    for req in bad_cases:
        seen = []
        req.spawn = _spy_spawn(seen)
        with pytest.raises(ColdSelectionUnsupportedError):
            cold_mod.run_script_batch(req, req.script_batch)
        assert seen == [], f"具名拒绝必须先于 spawn: {req}"
        if req.script_batch:
            req2 = RunRequest(project_root=str(proj), spawn=_spy_spawn(seen), **{
                k: getattr(req, k) for k in
                ("script_batch", "selection", "raw_gut_args", "pre_run_hook_res",
                 "mark_current_test", "extra_argv", "pre_run_scripts")})
            with pytest.raises(ColdSelectionUnsupportedError):
                cold_mod.run_once(req2)
            assert seen == []


def test_script_batch_unknown_isolation_and_timeout_mapping(tmp_path):
    proj = _project(tmp_path)
    with pytest.raises(UnknownIsolationModeError):
        cold_mod.run_script_batch(
            RunRequest(project_root=str(proj), isolation="weird",
                       spawn=_spy_spawn([])),
            _TARGETS)

    def _hang(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw.get("timeout", 1), output=b"res://tests/unit/test_alpha.gd\n")

    res = cold_mod.run_script_batch(
        RunRequest(project_root=str(proj), timeout_s=3, spawn=_hang), _TARGETS)
    assert res.status == "timeout" and res.rc is None
    assert res.tests_ran is None and res.pass_count is None


class _FakeWorker:
    def __init__(self, slot_root, project_root, kind, **kw):
        self.leg_timeout_s = kw["leg_timeout_s"]
        self.state = SimpleNamespace(legs_run=0)
        self.dead = False
        self.boot_s = 0.0
        self.calls = []
        self.next_leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=True, pass_count=2, fail_count=0, tests_ran=2)

    def run_leg(self, **kw):
        self.calls.append(kw)
        return self.next_leg

    def _leg_log_segment(self, leg):
        return ["BEGIN", f"{_A}\n* test_one\n"]

    def _leg_executed_scripts(self, leg):
        return {_A}

    def close(self):
        pass


def _make_session(tmp_path, allow_bail=True):
    ws = SimpleNamespace(slot_root=str(tmp_path / "slot"), project_root=str(tmp_path), kind="slot")
    captured = {}

    def _factory(*args, **kw):
        w = _FakeWorker(*args, **kw)
        captured["w"] = w
        return w

    s = ResidentSession(ws, leg_timeout_s=45, allow_bail=allow_bail, worker_factory=_factory)
    return s, captured["w"]


def test_resident_session_allow_bail_false_passes_host_flag_and_default_unchanged(tmp_path):
    s_no, w_no = _make_session(tmp_path, allow_bail=False)
    s_def, w_def = _make_session(tmp_path, allow_bail=True)
    req = RunRequest(project_root=s_no.workspace.project_root,
                     selection=Selection(scripts=(_A, _AB)), timeout_s=45)
    res_no = s_no.run(req)
    res_def = s_def.run(req)
    assert w_no.calls[0].get("allow_bail") is False
    assert "allow_bail" not in w_def.calls[0], "默认路径 run_leg kwargs 逐字节不变"
    assert w_def.calls[0].get("baseline_failures") is None
    assert res_no.tests_ran == 2 and res_no.transport == "resident"
    assert s_def.run is not None and res_def.status == "passed"


def test_resident_session_allow_bail_false_chunk_timeout_maps_timeout(tmp_path):
    s_no, w_no = _make_session(tmp_path, allow_bail=False)
    w_no.next_leg = WorkerLegResult(
        leg=0, hash_ok=True, gut_ran=False, dir_capped=True, tests_ran=0)
    s_def, w_def = _make_session(tmp_path, allow_bail=True)
    w_def.next_leg = WorkerLegResult(
        leg=0, hash_ok=True, gut_ran=False, dir_capped=False, tests_ran=0)
    req = RunRequest(project_root=s_no.workspace.project_root,
                     selection=Selection(scripts=(_A, _AB)), timeout_s=45)
    assert s_no.run(req).status == "timeout"
    assert s_no.run(req).rc is None
    assert s_def.run(req).status == "not_run"


def test_resident_rejects_batch_fields_and_batch_input_hardening(tmp_path):
    """N5.1/N7：标准常驻会话具名拒绝 ``script_batch``/``pre_run_hook_res``；
    冷批原语对 None 输入具名拒绝、重复脚本路径按首次出现去重。"""
    from godot_qa_toolkit.gutexec.types import ResidentUnsupportedRequestError

    s, _w = _make_session(tmp_path, allow_bail=False)
    for req in (
        RunRequest(project_root=s.workspace.project_root, timeout_s=45,
                   script_batch=(_A, _AB), selection=Selection()),
        RunRequest(project_root=s.workspace.project_root, timeout_s=45,
                   pre_run_hook_res="res://hooks/h.gd", selection=Selection()),
    ):
        seen = []
        req.spawn = _spy_spawn(seen)
        with pytest.raises(ResidentUnsupportedRequestError):
            s.run(req)
        assert seen == [], "拒绝必须发生在任何引擎拉起之前"
    # 默认 mutation WorkerSession.run_leg 不受影响：不带新字段的请求照常投影
    s2, w2 = _make_session(tmp_path, allow_bail=True)
    req2 = RunRequest(project_root=s2.workspace.project_root, timeout_s=45,
                      selection=Selection(scripts=(_A,)))
    res2 = s2.run(req2)
    assert res2.transport == "resident" and "allow_bail" not in w2.calls[0]

    with pytest.raises(ColdSelectionUnsupportedError):
        cold_mod.run_script_batch(RunRequest(project_root=str(_project(tmp_path))), None)
    argv_dup = cold_mod.script_batch_argv((_A, _AB, _A))
    assert argv_dup == ["-gdir=", "-gtest=" + ",".join((_A, _AB))]


def test_worker_leg_request_allow_bail_key_only_on_new_path(tmp_path):
    work = tmp_path / ".gqt-worker"
    work.mkdir()
    s = WorkerSession.__new__(WorkerSession)
    s.slot_root = str(tmp_path)
    s.project_root = str(tmp_path)
    s.leg_timeout_s = 60
    s._host_wait_resolver = None
    s._leg_request(0, "", "", [], "res://tests", tests_scripts=[_A, _AB],
                   baseline_failures=[], skip_red_tests=None, allow_tests=None,
                   tests_recurse=None, allow_bail=False)
    data_no = json.loads((work / "req.json").read_text(encoding="utf-8"))
    assert data_no["allow_bail"] is False
    s._leg_request(1, "", "", [], "res://tests", tests_scripts=[_A, _AB],
                   baseline_failures=[], skip_red_tests=None, allow_tests=None,
                   tests_recurse=None)
    data_def = json.loads((work / "req.json").read_text(encoding="utf-8"))
    assert "allow_bail" not in data_def
    from godot_qa_toolkit.gutexec import host_gd
    assert "allow_bail" in host_gd.WORKER_HOST_GD


def _roomy_snapshot(cores=16, mem_mib=65536):
    return {"sampled_at": 1.0, "mem_total_mib": mem_mib, "mem_available_mib": mem_mib,
            "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
            "load1": 0.0, "load5": 0.0, "cores": cores}


def test_perf_gherkin_multi_shard_profile_valid_and_legacy_profiles_untouched():
    prof = perf.PROFILES["gherkin_shards"]
    assert "gherkin_shard" in prof["units"] and not prof.get("force_k1")
    unit = prof["units"]["gherkin_shard"]
    legacy_gh = perf.PROFILES["map_update"]["units"]["gherkin_shard"]
    assert unit["mib"] == legacy_gh["mib"] and unit["weight"] == legacy_gh["weight"]
    assert perf.PROFILES["gherkin_run"].get("force_k1") is True
    assert perf.PROFILES["gherkin_mutate"].get("force_k1") is True
    assert perf.PROFILES["gut_run"]["units"]["shard"]["mib"] == 2688
    req = {"entry": "gherkin_shards", "units": {"gherkin_shard": 3},
           "requested_jobs": 3, "timeout_s": 60}
    wide = perf.build_plan(req, _roomy_snapshot(), {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0})  # pin: implementation-behavior: wide 宽松机器档位请求无额外内存权重诉求全 0
    perf.validate_plan(wide)
    assert wide["run"]["shards"]["gherkin_shard"] == 3
    tight = perf.build_plan(req, _roomy_snapshot(cores=2, mem_mib=8192), {"mem_mib": 0, "u_mib": 0, "cpu_weight": 0})  # pin: implementation-behavior: tight 紧约束分支权重参数对比快照也全填 0
    assert tight["run"]["shards"]["gherkin_shard"] <= 3


class _GateBase:
    exc = None
    seen_init = None

    def __init__(self, root, **kw):
        type(self).seen_init = list(kw)
        self.root = root

    def __enter__(self):
        if type(self).exc is not None:
            raise type(self).exc
        return self

    def __exit__(self, *a):
        return False


def _gate_class(exc=None, with_wait=True):
    if with_wait:
        return type("GWait", (_GateBase,), {"exc": exc})
    class _NoWait:
        def __init__(self, root):
            self.root = root
        def __enter__(self):
            if exc is not None:
                raise exc
            return self
        def __exit__(self, *a):
            return False
    return _NoWait


def test_cold_legacy_faces_hooks_and_gate_error_paths(tmp_path):
    from godot_qa_toolkit.gutexec import engine, perf as perf_mod

    proj = _project(tmp_path)
    out = _gut_out((_A,))
    seen = []
    # 单脚本 Selection 面、显式目录 recurse=True 面、raw_gut_args 面 + pre_run_scripts 回调
    hook_calls = []
    for req in (
        RunRequest(project_root=str(proj), selection=Selection(scripts=(_A,)), spawn=_spy_spawn(seen, out=out, rc=0)),
        RunRequest(project_root=str(proj), selection=Selection(tests_glob="res://tests/unit", recurse=True),
                   spawn=_spy_spawn(seen, out=out, rc=0)),
        RunRequest(project_root=str(proj), raw_gut_args=("-gdir=res://tests/x",),
                   pre_run_scripts=(lambda: hook_calls.append("pre"),),
                   extra_argv=("-gpost_run_script=res://h.gd",), spawn=_spy_spawn(seen, out=out, rc=0)),
    ):
        cold_mod.run_once(req)
    assert hook_calls == ["pre"]
    assert seen[0]["argv"][-1] == "-gexit" and "-gselect=test_alpha" in seen[0]["argv"]
    assert seen[2]["argv"][-2] == "-gexit" and "-gpost_run_script=res://h.gd" in seen[2]["argv"]

    # 非法 pre_run_hook_res 与已存在 -gpre_run_script 冲突均在 spawn 前拒绝
    for req in (
        RunRequest(project_root=str(proj), pre_run_hook_res="bad_local.py", spawn=_spy_spawn([])),
        RunRequest(project_root=str(proj), pre_run_hook_res="res://ok.gd",
                   extra_argv=("-gpre_run_script=res://x.gd",), spawn=_spy_spawn([])),
        RunRequest(project_root=str(proj), pre_run_hook_res="res://ok.gd",
                   raw_gut_args=("-gpre_run_script", "res://x.gd"), spawn=_spy_spawn([])),
    ):
        s_seen = []
        req.spawn = _spy_spawn(s_seen)
        with pytest.raises(ColdSelectionUnsupportedError):
            cold_mod.run_once(req)
        assert s_seen == []

    # 非递归显式目录在配置 include_subdirs=true 下拒绝：此处 .gutconfig 无配置走默认 false 也通过；直接测 recurse 冲突
    with pytest.raises(ColdSelectionUnsupportedError):
        cold_mod.run_once(RunRequest(project_root=str(proj), selection=Selection(recurse=False),
                                     spawn=_spy_spawn([])))

    # 隔离 fresh 冷批通过隔离 env spawn
    iso_seen = []
    cold_mod.run_script_batch(
        RunRequest(project_root=str(proj), isolation="fresh",
                   spawn=_spy_spawn(iso_seen, out=_gut_out(), rc=0)), _TARGETS)
    assert len(iso_seen) == 1 and "HOME" in iso_seen[0]["kw"]["env"]

    # 闸超限 / 引擎额度拒绝 / 超时 raise_on_timeout=True 原样上抛
    g1 = _gate_class(engine.GateWaitTimeoutError("cap", cap_s=2.0, source="unit"), with_wait=False)
    r1 = cold_mod.run_once(RunRequest(project_root=str(proj), gate=g1, spawn=_spy_spawn([])))
    assert r1.status == "gate_wait_timeout" and r1.evidence["gate_wait_timeout_s"] == 2.0
    g2 = _gate_class(perf_mod.EngineSlotDenied("denied"), with_wait=True)
    r2 = cold_mod.run_once(RunRequest(project_root=str(proj), gate=g2, spawn=_spy_spawn([])))
    assert r2.status == "engine_slot_denied" and r2.evidence["budget_reason"] == "engine_slot_denied"
    with pytest.raises(subprocess.TimeoutExpired):
        cold_mod.run_script_batch(
            RunRequest(project_root=str(proj), timeout_s=2, raise_on_timeout=True,
                       spawn=lambda argv, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 2))),
            _TARGETS)


def _bare_worker(tmp_path):
    w = WorkerSession.__new__(WorkerSession)
    w.project_root = str(tmp_path)
    w.slot_root = str(tmp_path)
    w.leg_timeout_s = 45
    w._credit_handle = object()
    w.dead = False
    w.dead_reason = ""
    w.state = SimpleNamespace(proc=SimpleNamespace(returncode=3), legs_run=0)
    marks = []
    w._marks = marks
    def _md(reason):
        w.dead = True
        w.dead_reason = reason
        marks.append(reason)
    w._mark_dead = _md
    w._stop_engine = lambda: marks.append("stop_engine")
    return w


def test_worker_run_leg_instance_di_all_branches(tmp_path):
    from godot_qa_toolkit.gutexec import engine, perf as perf_mod
    from godot_qa_toolkit.gutexec import resident as res_mod

    # 直接测试公开辅助 open_leg_gate：三类具名闸异常与正常进门全覆盖
    for exc, needle in (
        (engine.GateWaitTimeoutError("cap", cap_s=1.0, source="t"), "gate_wait_timeout"),
        (perf_mod.EngineSlotDenied("slot"), "engine_slot_denied"),
        (perf_mod.BudgetWaitTimeoutError("b", cap_s=1.0, source="t"), "budget_wait_timeout"),
    ):
        w = _bare_worker(tmp_path)
        fake_gate = _gate_class(exc)("unused", wait_timeout_s=None)
        r = res_mod.open_leg_gate(fake_gate, w, 7)
        assert r.fatal and r.leg == 7 and needle in r.fatal_reason
    w_ok = _bare_worker(tmp_path)
    g_ok = _gate_class(None)("unused")
    assert res_mod.open_leg_gate(g_ok, w_ok, 8) is None

    # run_leg 真身（走真实 GlobalGodotGate flock 于 tmp_path）：happy 与异常放槽分支
    w = _bare_worker(tmp_path)
    got_kw = []
    sentinel = WorkerLegResult(leg=0, pass_count=1)
    w._run_leg_gated = lambda *a, **kw: (got_kw.append(kw) or sentinel)
    assert w.run_leg(0, "", "", [], None, allow_bail=False) is sentinel
    assert got_kw[-1].get("allow_bail") is False
    assert w.run_leg(1, "", "", [], None, allow_bail=True) is sentinel
    assert "allow_bail" not in got_kw[-1]

    stops = []
    def _stop_flaky():
        stops.append(1)
        if len(stops) == 1:
            raise RuntimeError("stop failed")
    w._stop_engine = _stop_flaky
    w._run_leg_gated = lambda *a, **kw: (_ for _ in ()).throw(ValueError("leg boom"))
    for _ in range(2):
        with pytest.raises(ValueError, match="leg boom"):
            w.run_leg(4, "", "", [], None)
    assert len(stops) == 2


def test_worker_run_leg_gated_and_request_flags_di_coverage(tmp_path):
    w = _bare_worker(tmp_path)
    p_resp = tmp_path / "resp.json"

    # dead 已在起点 / start 后变 dead 两种短路
    w.dead = True
    w.dead_reason = "already dead"
    assert w._run_leg_gated(0, "", "", [], None, tests_scripts=None, baseline_failures=None,
                            skip_red_tests=None, allow_tests=None).fatal is True
    w.dead = False
    w.start = lambda: setattr(w, "dead", True)
    w.dead_reason = "boot died"
    r_boot = w._run_leg_gated(1, "", "", [], None, tests_scripts=None, baseline_failures=None,
                              skip_red_tests=None, allow_tests=None)
    assert r_boot.fatal and r_boot.leg == 1

    # 准备后续非 dead 分支所需实例级替换
    w.dead = False
    w.start = lambda: None
    w._leg_request = lambda *a, **kw: p_resp
    w._host_exit_without_resp = lambda rp: True
    w._await_resp = lambda rp, leg: None
    r_exit = w._run_leg_gated(2, "", "", [], None, tests_scripts=[_A], baseline_failures=[],
                              skip_red_tests=None, allow_tests=None, allow_bail=False)
    assert r_exit.fatal and not r_exit.timeout
    w.dead = False
    w._host_exit_without_resp = lambda rp: False
    w.state.proc = None
    r_to = w._run_leg_gated(3, "", "", [], None, tests_scripts=None, baseline_failures=None,
                            skip_red_tests=None, allow_tests=None)
    assert r_to.fatal and r_to.timeout

    # 正常 resp 路径 fatal True / False + 空/非空 segment
    w.dead = False
    w.state.proc = SimpleNamespace(returncode=0)
    w._await_resp = lambda rp, leg: {"leg": leg}
    w._leg_log_segment = lambda leg: ["BEGIN", "out"]
    w._interpret = lambda leg, resp: WorkerLegResult(leg=leg, fatal=False, fatal_reason="")
    r_ok = w._run_leg_gated(4, "", "", [], None, tests_scripts=None, baseline_failures=None,
                            skip_red_tests=None, allow_tests=None)
    assert r_ok.fatal is False and w.state.legs_run == 1
    w._leg_log_segment = lambda leg: []
    w._interpret = lambda leg, resp: WorkerLegResult(leg=leg, fatal=True, fatal_reason="fatal x")
    r_fat = w._run_leg_gated(5, "", "", [], None, tests_scripts=None, baseline_failures=None,
                             skip_red_tests=None, allow_tests=None)
    assert r_fat.fatal and "fatal x" in w._marks

    # 真实 _leg_request：tests_scripts=None 早退、flags 全真、resp.json 已存在分支
    real_w = WorkerSession.__new__(WorkerSession)
    real_w.slot_root = str(tmp_path)
    real_w.project_root = str(tmp_path)
    real_w.leg_timeout_s = 60
    real_w._host_wait_resolver = None
    work = tmp_path / ".gqt-worker"
    work.mkdir(parents=True, exist_ok=True)
    (work / "resp.json").write_text("old", encoding="utf-8")
    real_w._leg_request(9, "", "", [], None, tests_scripts=None, baseline_failures=None,
                        skip_red_tests=[(_A, "t")], allow_tests=[(_A,)], tests_recurse=False,
                        drop_unloadable=True, mark_current_test=True, allow_bail=False)
    j = json.loads((work / "req.json").read_text(encoding="utf-8"))
    assert j["drop_unloadable"] is True and j["mark_current_test"] is True and j["allow_bail"] is False
    assert "tests_scripts" not in j and j["tests_recurse"] is False
    assert not (work / "resp.json").exists()

    # _counts_of 回落到断言级字段（宿主未回测试级新字段）覆盖三元表达式
    s_def, w_def = _make_session(tmp_path, allow_bail=True)
    w_def.next_leg = WorkerLegResult(leg=0, hash_ok=True, gut_ran=True, pass_count=3,
                                     fail_count=1, tests_ran=4, test_ran_count=None)
    req = RunRequest(project_root=s_def.workspace.project_root, timeout_s=45)
    res_fb = s_def.run(req)
    assert (res_fb.tests_ran, res_fb.pass_count, res_fb.fail_count) == (4, 3, 1)
