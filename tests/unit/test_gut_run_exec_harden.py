"""test_gut_run_exec_see1706 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1706 M8 code-a——``gqt gut run`` 分片并行与失败形态钉（§SPEC-002 / §SPEC-004）。

判据面（快车道，假统一入口 / 假会话 / 假冷通道；§SPEC-002 ③ 的冷 argv
同形钉走真 ``run_legs`` → 真 ``run_once``，仅接缝注入 stub 引擎）：

- §SPEC-002 ① 选面按脚本枚举、排序后均衡切 ``min(jobs, 脚本数)`` 片，
  每脚本恰好一片、并集等于选面，计划披露；
- §SPEC-002 ② ``--jobs`` 缺省 ``max(2, cpu//2)``；``--jobs 1`` 单片串行；
- §SPEC-002 ③ 每片经 ``gutexec.run_legs`` 执行；只有一片且冷通道可表达
  （full / 显式目录 / 单脚本面）走冷通道（``Workspace.real`` +
  ``isolation="fresh"``）；其余每片经 ``open_session`` 槽工作区 +
  ``run_legs(session=...)`` 常驻执行；通道逐片披露不静默换道；
- §SPEC-002 ③ 冷 argv 与冷通道外壳逐字节同形（对拍锚）；
- §SPEC-004 ① 超时片 timeout + exit 1 具名；② 引擎缺失 exit 1 具名零
  拉起；③ 零测试片 not_run + exit 1 不记成通过；④ 单片失败其余片照常
  披露。
"""



from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import godot_qa_toolkit.gutrun as gutrun, godot_qa_toolkit.cli_preflight as cli_preflight

from godot_qa_toolkit.gutexec import (LegSpec, RunResult, Selection,
                                      Workspace)

def make_proj(tmp_path, scripts=("a", "b", "c"), subdir="unit",
              gutconfig=None, files=None):
    """替身工程：addons/gut + tests/<subdir>/test_*.gd（无 project.godot
    → 零配置导入引导与导入缓存门均不触发，快车道零引擎）。

    ``files`` 给定时按原文件名落盘（前缀/排除判据钉用），``scripts``
    忽略。"""
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    t = p / "tests" / subdir
    t.mkdir(parents=True)
    for name in (files if files is not None else
                 (f"test_{s}.gd" for s in scripts)):
        (t / name).write_text(f"# {name}\n", encoding="utf-8")
    if gutconfig is not None:
        (p / ".gutconfig.json").write_text(json.dumps(gutconfig),
                                           encoding="utf-8")
    return p

class FakeSession:
    """open_session 替身：记录构造与 run/close，逐会话脚本化结果。"""

    instances = []

    def __init__(self, workspace, leg_timeout_s=600, env_extra=None,
                 godot_bin=None):
        self.workspace = workspace
        self.leg_timeout_s = leg_timeout_s
        self.requests = []
        self.close_count = 0
        self.boot_s = 0.5
        self.next_result = None
        FakeSession.instances.append(self)

    def run(self, request):
        self.requests.append(request)
        return self.next_result

    def close(self):
        self.close_count += 1

class FakeLegs:
    """run_legs 替身：记录 (workspace, selection, legs, kw)，派发脚本化结果。

    派发语义（两种）：

    - ``results`` 是 **list** → 按调用次序弹出（单片场景用；多片场景下
      调用次序由线程调度决定，故多片用例不得用 list）；
    - ``results`` 是 **dict** → 按腿标签取（``legs[0].label``，形如
      ``shard-<i>``），缺席键 → 缺省绿结果。

    多片用例一律用 dict 键控：结果与分片**确定绑定**，不依赖线程调度
    次序（CI 上 ``--jobs 2`` 的两个片谁先取到脚本化结果本无保证）。
    """

    def __init__(self):
        self.calls = []
        self.results = []          # list（次序语义）或 dict（腿标签键控语义）
        self.default = lambda ws, sel, legs: RunResult(
            status="passed", rc=0, tail="", transport="resident",
            source="structured", tests_ran=1, pass_count=1, fail_count=0)

    def _wrap(self, r):
        return type("L", (), {"legs": [r], "transports": [r.transport],
                              "gate_events": []})()

    def _scripted(self, legs):
        """取本腿的脚本化结果（dict 按腿标签键控；list 按调用次序）。"""
        results = self.results
        if isinstance(results, dict):
            label = getattr(legs[0], "label", None) if legs else None
            return results.get(label)
        return results.pop(0) if results else None

    def __call__(self, workspace, selection, legs, **kw):
        self.calls.append({"workspace": workspace, "selection": selection,
                           "legs": legs, "kw": kw})
        r = self._scripted(legs)
        if isinstance(r, Exception):
            raise r
        if r is None:
            r = self.default(workspace, selection, legs)
        return self._wrap(r)

@pytest.fixture
def no_engine(monkeypatch):
    """引擎前置校验替身（不依赖宿主机 godot）。"""
    from godot_qa_toolkit import cli

    monkeypatch.setattr(
        cli_preflight, "_godot_bin_ready",
        lambda root, cmd=None: ("stub-godot", True, ""))


@pytest.fixture
def fakes(monkeypatch, no_engine):
    """统一入口接缝整体换假：open_session / run_legs / create_slot。"""
    FakeSession.instances = []
    legs = FakeLegs()
    slots = []

    def _fake_create_slot(project_root, kind, slot_dir=None):
        import tempfile

        d = Path(tempfile.mkdtemp(prefix="gqt-fake-slot-"))
        slots.append({"root": project_root, "kind": kind, "dir": d,
                      "removed": False})
        return d, {"linked": 0, "copied": 0, "slot_id": d.name,
                   "root": str(d)}

    monkeypatch.setattr(gutrun, "run_legs", legs)
    monkeypatch.setattr(gutrun, "open_session", FakeSession)
    monkeypatch.setattr(gutrun, "create_slot", _fake_create_slot)
    import shutil
    orig_rm = shutil.rmtree

    def _tracking_rmtree(path, *a, **k):
        for s in slots:
            if str(s["dir"]) == str(path):
                s["removed"] = True
        return orig_rm(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", _tracking_rmtree)
    return {"legs": legs, "sessions": FakeSession, "slots": slots}

def _argv(proj, *extra):
    return ["gut", "run", "--project-root", str(proj), *extra]

def _run(argv):
    from godot_qa_toolkit.cli import main

    class Cap:
        pass

    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(argv)
    return rc, json.loads(buf.getvalue())

class TestSpec001ReworkOrderAndReasons:
    def test_selection_validation_precedes_import_bootstrap(self, tmp_path,
                                                            monkeypatch):
        # 选面不合法时不得先跑一次导入（--tests 校验排在导入引导之前）。
        import godot_qa_toolkit.projectroot as projectroot

        calls = []
        monkeypatch.setattr(
            projectroot, "ensure_import_cache",
            lambda *a, **k: calls.append(a))
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                               encoding="utf-8")
        (proj / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")
        rc, out = _run(_argv(proj, "--tests", "/outside/root.gd"))
        assert rc == 1
        assert out["ok"] is False
        assert calls == []  # 导入引导未被触发

    def test_shard_gut_missing_reason_named(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            FileNotFoundError(
                "GUT runner not found: /p/addons/gut/gut_cmdln.gd")]
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 1
        assert out["summary"]["shards"][0]["reason"] == "gut_missing"

    def test_shard_engine_spawn_failure_reason_named(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            FileNotFoundError("godot: No such file or directory")]
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 1
        assert out["summary"]["shards"][0]["reason"] == "engine_unavailable"

    def test_shard_generic_runtime_error_not_boot_reason(self, tmp_path,
                                                          fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RuntimeError("leg 0 response timeout after 600s")]
        rc, out = _run(_argv(proj, "--jobs", "1"))
        assert rc == 1
        assert out["summary"]["shards"][0]["reason"] == "run_error"

class TestSpec004FailureShapes:
    def test_timeout_shard_named_exit1(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        fakes["legs"].results = [
            RunResult(status="timeout", rc=None, tail="", transport="cold",
                      source="text"),
            RunResult(status="passed", rc=0, tail="", transport="cold",
                      source="text", tests_ran=1, pass_count=1,
                      fail_count=0)]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        assert out["ok"] is False
        shard0 = out["summary"]["shards"][0]
        assert shard0["status"] == "timeout"
        assert shard0["reason"] == "timeout"
        assert any(f.get("shard") == 0 and f.get("reason") == "timeout"
                   for f in out["failures"])

    def test_zero_test_shard_not_run_exit1_never_pass(self, tmp_path,
                                                      fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        fakes["legs"].results = [
            RunResult(status="not_run", rc=0, tail="", transport="cold",
                      source="text"),
            RunResult(status="passed", rc=0, tail="", transport="cold",
                      source="text", tests_ran=1, pass_count=1,
                      fail_count=0)]
        rc, out = _run(_argv(proj, "--jobs", "1",
                             "--tests", "res://tests/unit/test_a.gd"))
        assert rc == 1
        assert out["ok"] is False  # not_run 片不记成通过
        assert out["summary"]["shards"][0]["status"] == "not_run"
        assert any(f.get("shard") == 0 and f.get("reason") == "no_tests_ran"
                   for f in out["failures"])

    def test_one_shard_failure_others_still_disclosed(self, tmp_path,
                                                      fakes):
        proj = make_proj(tmp_path, scripts=("a", "b", "c"))
        # 键控（按腿标签）：失败片固定是 shard-0，其余片缺省绿
        fakes["legs"].results = {
            "shard-0": RunResult(
                status="failed", rc=1, tail="", transport="resident",
                source="structured", tests_ran=2, pass_count=1,
                fail_count=1,
                failing_pairs=[("res://tests/unit/test_a.gd", "test_x")])}
        rc, out = _run(_argv(proj, "--jobs", "3"))
        assert rc == 1
        assert out["ok"] is False
        assert len(out["summary"]["shards"]) == 3  # 其余片照常披露
        statuses = {s["shard"]: s["status"]
                    for s in out["summary"]["shards"]}
        assert statuses == {0: "failed", 1: "passed", 2: "passed"}
        failing = [f for f in out["failures"]
                   if f.get("shard") == 0 and "test" in f]
        assert failing == [{"shard": 0, "script":
                            "res://tests/unit/test_a.gd",
                            "test": "test_x"}]
        # 总计：三片的权威计数求和（失败片 2/1/1 + 两片 1/1/0）
        assert out["summary"]["totals"] == {"tests_ran": 4,
                                            "pass_count": 3,
                                            "fail_count": 1}

    def test_shard_spawn_exception_named_run_error(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a", "b"))
        # 键控（按腿标签）：异常固定落在 shard-0，不受调度次序影响
        fakes["legs"].results = {
            "shard-0": RuntimeError("worker exited before boot (rc=1)")}
        rc, out = _run(_argv(proj, "--jobs", "2"))
        assert rc == 1
        assert out["ok"] is False
        bad = out["summary"]["shards"][0]
        assert bad["status"] == "run_error"
        assert bad["reason"] == "session_boot_failed"
        assert any(f.get("shard") == 0 and f.get("reason") ==
                   "session_boot_failed" for f in out["failures"])
        assert out["summary"]["shards"][1]["status"] == "passed"

    def test_wildcard_pair_deduped_by_concrete_script(self, tmp_path,
                                                      fakes):
        # D2 语义：运行流归属（具体脚本）与 Run Summary 通配归属（"*"）
        # 是同一失败的两条账——failures[] 去重保留具体脚本条目，通配仅在
        # 无具体归属时保留（fail-close 回退不丢）。
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RunResult(status="failed", rc=1, tail="", transport="cold",
                      source="text", tests_ran=2, pass_count=1, fail_count=1,
                      failing_pairs=[("res://tests/unit/test_a.gd",
                                      "test_dup"), ("*", "test_dup")],
                      failing_tests=["test_dup"])]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        dup_entries = [f for f in out["failures"] if f.get("test") ==
                       "test_dup"]
        assert dup_entries == [{"shard": 0,
                                "script": "res://tests/unit/test_a.gd",
                                "test": "test_dup"}]

    def test_wildcard_only_pair_kept(self, tmp_path, fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RunResult(status="failed", rc=1, tail="", transport="cold",
                      source="text", tests_ran=1, pass_count=0, fail_count=1,
                      failing_pairs=[("*", "test_summary_only")])]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        assert out["failures"] == [{"shard": 0, "script": "*",
                                    "test": "test_summary_only"}]

    def test_totals_none_when_no_authoritative_counts(self, tmp_path,
                                                      fakes):
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RunResult(status="timeout", rc=None, tail="", transport="cold",
                      source="text")]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        assert out["summary"]["totals"]["tests_ran"] is None

class TestSpec002PlanHarden:
    def test_jobs_exceeds_scripts_no_empty_shards(self, tmp_path, fakes):
        # --jobs 大于脚本数 → 片数 = 脚本数（不出空片；E3 变异点：
        # min(jobs, n+1) 会多切出空片）。
        proj = make_proj(tmp_path, scripts=("a", "b"))
        rc, out = _run(_argv(proj, "--jobs", "8"))
        assert rc == 0
        shards = out["summary"]["plan"]["shards"]
        assert len(shards) == 2
        assert all(s["scripts"] for s in shards)

class TestSpec004FailureDedupHarden:
    def test_wildcard_before_concrete_keeps_concrete(self, tmp_path, fakes):
        # 通配归属排在具体归属之前时，具体脚本条目仍胜出（G1 变异点：
        # 不跳过通配会把具体归属挤出）。
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RunResult(status="failed", rc=1, tail="", transport="cold",
                      source="text", tests_ran=1, pass_count=0, fail_count=1,
                      failing_pairs=[("*", "test_dup"),
                                     ("res://tests/unit/test_a.gd",
                                      "test_dup")])]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        dup = [f for f in out["failures"] if f.get("test") == "test_dup"]
        assert dup == [{"shard": 0,
                        "script": "res://tests/unit/test_a.gd",
                        "test": "test_dup"}]

    def test_empty_named_pair_dropped(self, tmp_path, fakes):
        # 无用例名的 (脚本, "") 对丢弃，只保留具名对（G3 变异点：不滤空名
        # 会往 failures[] 塞一条空用例名条目）。
        proj = make_proj(tmp_path, scripts=("a",))
        fakes["legs"].results = [
            RunResult(status="failed", rc=1, tail="", transport="cold",
                      source="text", tests_ran=1, pass_count=0, fail_count=1,
                      failing_pairs=[("res://tests/unit/test_a.gd", ""),
                                     ("res://tests/unit/test_a.gd",
                                      "test_real")])]
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/test_a.gd"))
        assert rc == 1
        tests = [f.get("test") for f in out["failures"]]
        assert "" not in tests
        assert {"shard": 0, "script": "res://tests/unit/test_a.gd",
                "test": "test_real"} in out["failures"]

class TestSpec004InterruptHarden:
    """§SPEC-004 ⑤ 中断出口（SIGINT）。"""

    def test_execute_shards_sigint_named_json_exit1(self, tmp_path,
                                                    monkeypatch, capsys):
        # 片内 KeyboardInterrupt → 收尾后给具名 JSON、退出码 1，不外溢
        # traceback（I1 变异点：直接 raise 会让中断变成未具名崩溃）。
        def _boom(*a, **k):
            raise KeyboardInterrupt()

        monkeypatch.setattr(gutrun, "_run_shard", _boom)
        monkeypatch.setattr(gutrun, "_abort_running_sessions", lambda: None)
        try:
            rc = gutrun._execute_shards(
                [{"shard": 0, "scripts": ["res://tests/unit/test_a.gd"]}],
                root=tmp_path, kind="linux", timeout=10, face="full",
                entry_res=[], cold=True)
        except KeyboardInterrupt:
            pytest.fail("SIGINT must not propagate out of _execute_shards "
                        "(must be a named JSON exit, not a crash)")
        out = json.loads(capsys.readouterr().out)
        assert rc == 1
        assert out["tool"] == "gut.run"
        assert out["ok"] is False
        assert out["failures"] == [{"reason": "interrupted"}]

    def test_abort_running_sessions_closes_and_clears(self):
        # 信号收尾关闭所有在跑的会话并清空登记表（I2 变异点：不 close 则
        # 引擎留成孤儿）。
        class _S:
            def __init__(self):
                self.closed = 0

            def close(self):
                self.closed += 1

        a, b = _S(), _S()
        gutrun._LIVE_SESSIONS.update({a, b})
        try:
            gutrun._abort_running_sessions()
            assert a.closed == 1 and b.closed == 1
            assert gutrun._LIVE_SESSIONS == set()
        finally:
            gutrun._LIVE_SESSIONS.clear()

    def test_interrupt_handlers_cover_sigint_and_sigterm(self):
        # SIGINT 与 SIGTERM 都装；还原后恢复原处理器（I3/I4 变异点）。
        import signal

        before_int = signal.getsignal(signal.SIGINT)
        before_term = signal.getsignal(signal.SIGTERM)
        prev = gutrun._install_interrupt_handlers()
        try:
            assert signal.getsignal(signal.SIGINT) is not before_int
            assert signal.getsignal(signal.SIGTERM) is not before_term
            assert signal.SIGINT in prev and signal.SIGTERM in prev
        finally:
            gutrun._restore_interrupt_handlers(prev)
        assert signal.getsignal(signal.SIGINT) is before_int
        assert signal.getsignal(signal.SIGTERM) is before_term

class TestSpec001SelectionBoundaryHarden:
    """--tests 边界：存在但越界 / 存在但非目录非 .gd。"""

    def test_existing_path_outside_root_named_exit1(self, tmp_path, no_engine):
        # 路径存在但不属于项目根 → 具名拒绝（K5 变异点：删越界检查会放行
        # 或崩成 traceback）。
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text(
            "# gut\n", encoding="utf-8")
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "test_x.gd").write_text("# x\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests", str(outside)))
        assert rc == 1
        assert out["ok"] is False
        assert "outside the project root" in json.dumps(out)

    def test_existing_non_gd_file_named_exit1(self, tmp_path, fakes):
        # 存在但不是目录也不是 .gd → 具名拒绝（K6 变异点：把非目录一律当
        # 单脚本放行会绕过形态校验）。
        proj = make_proj(tmp_path, scripts=("a",))
        (proj / "tests" / "unit" / "notes.txt").write_text(
            "x\n", encoding="utf-8")
        rc, out = _run(_argv(proj, "--jobs", "1", "--tests",
                             "res://tests/unit/notes.txt"))
        assert rc == 1
        assert out["ok"] is False
        assert "must be a directory or a .gd script" in json.dumps(out)
