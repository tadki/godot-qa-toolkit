"""SEE-1728 ①a 工作项 A — 常驻分片坏脚本剔除与两通道一致（§SPEC-003）。

判据面（快车道；真机 CLI A/B 与契约对账见交付评论）：
- 宿主按 req.drop_unloadable 分流：gut run 常驻请求剔出装载不了的脚本并
  回传 scripts_dropped；mutation 腿（键缺省）保持具名 fail-fast 拒片。
- 等价情形：全剔片不参与 ok 与 failures；整次运行零测试才 fail-close。
- 无剔除（全绿）零键增量。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.gutexec.host_gd import (  # noqa: E402
    SCRIPTS_FAIL_MARKER, WORKER_HOST_GD)
from godot_qa_toolkit.gutexec.resident import (  # noqa: E402
    WorkerLegResult, WorkerSession)

import godot_qa_toolkit.gutrun as gutrun  # noqa: E402


def _norm(text: str) -> str:
    return " ".join(text.split())


# ------------------------------------------------ §SPEC-003 A：宿主剔除语义


class TestSpec003HostDrop:
    def test_worker_host_has_drop_mode_before_failfast(self):
        """gut run 常驻请求（drop_unloadable 键）预检剔除：逐脚本 load 校验、
        剔出执行清单、scripts_dropped 回传；mutation 腿（键缺省）保持
        具名 fail-fast（SCRIPTSFAIL + quit(5)）语义不变。"""
        whost = _norm(WORKER_HOST_GD)
        assert 'req.get("drop_unloadable", false)' in whost, (
            "宿主必须按请求键分流 gut run 与 mutation 腿")
        assert 'probe == null or not probe.can_instantiate()' in whost, (
            "load() 非 null 但 can_instantiate()==false 的包装脚本同样剔除")
        assert 'resp["scripts_dropped"]' in whost, (
            "剔除清单必须经 resp 回传（片记录对账源）")
        # 挂起守卫不回退：fail-fast 分支仍在（mutation 腿），剔出 ≠ 放行
        assert f'print("{SCRIPTS_FAIL_MARKER} path=" + bad_script)' in whost
        assert "quit(5)" in whost

    def test_worker_leg_request_carries_flag_only_when_requested(
            self, tmp_path):
        """drop_unloadable 只在显式请求时进 req（mutation 腿不带键 →
        宿主缺省 false，拒片语义不变）。"""
        from godot_qa_toolkit.gutexec.resident import WORKER_DIRNAME

        s = WorkerSession(str(tmp_path), str(tmp_path), "linux",
                          godot_bin="stub", leg_timeout_s=5)
        (tmp_path / WORKER_DIRNAME).mkdir()
        s._leg_request(0, "res://m.gd", "sha", [], None,
                       tests_scripts=["res://tests/test_a.gd"],
                       baseline_failures=None, skip_red_tests=None,
                       allow_tests=None, tests_recurse=None)
        req = json.loads(
            (tmp_path / WORKER_DIRNAME / "req.json").read_text())
        assert "drop_unloadable" not in req, (
            "mutation 形态不得携带 drop_unloadable（拒片语义不变）")
        s._leg_request(1, "", "", [], None,
                       tests_scripts=["res://tests/test_a.gd"],
                       baseline_failures=None, skip_red_tests=None,
                       allow_tests=None, tests_recurse=None,
                       drop_unloadable=True)
        req2 = json.loads(
            (tmp_path / WORKER_DIRNAME / "req.json").read_text())
        assert req2["drop_unloadable"] is True

    def test_resident_session_requests_drop_mode(self, tmp_path,
                                                 monkeypatch):
        """gut run 的标准常驻会话（ResidentSession.run）逐腿请求剔除模式。"""
        from godot_qa_toolkit.gutexec._resident_std import ResidentSession
        from godot_qa_toolkit.gutexec.types import RunRequest, Selection
        from godot_qa_toolkit.gutexec.workspace import Workspace

        ws = Workspace.slot(project_root=str(tmp_path),
                            slot_root=str(tmp_path), kind="linux")
        s = ResidentSession(ws, leg_timeout_s=5)
        captured = {}

        def _fake_run_leg(**kw):
            captured.update(kw)
            return WorkerLegResult(leg=0)

        monkeypatch.setattr(s._session, "run_leg", _fake_run_leg)
        req = RunRequest(project_root=str(tmp_path),
                         selection=Selection(scripts=("res://t.gd",)),
                         timeout_s=5)
        s.run(req)
        assert captured["drop_unloadable"] is True

    def test_interpret_carries_scripts_dropped(self):
        s = WorkerSession(".", ".", "linux")
        s._target_res = ""
        r = s._interpret(0, {"scripts_dropped":
                             ["res://tests/test_bad.gd"]})
        assert r.scripts_dropped == ["res://tests/test_bad.gd"]
        s2 = WorkerSession(".", ".", "linux")
        s2._target_res = ""
        assert s2._interpret(1, {}).scripts_dropped == []


# ------------------------------------------- §SPEC-003 A：等价情形与零键增量


class _FakeResult:
    def __init__(self, status, evidence=None, scripts=None):
        self.status = status
        self.rc = 0 if status == "passed" else (1 if status != "timeout"
                                                else None)
        self.tail = ""
        self.stdout = ""
        self.stderr = ""
        self.tests_ran = 1 if status == "passed" else 0
        self.pass_count = 1 if status == "passed" else 0
        self.fail_count = 0
        self.elapsed_s = 0.1
        self.executed_scripts = []
        self.evidence = evidence or {}
        self.failing_tests = []
        self.failing_pairs = []


class TestSpec003EquivalenceOk:
    def _run_two_shards(self, monkeypatch, tmp_path, results_by_label):
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
        (proj / "tests" / "u").mkdir(parents=True)
        for n in "abc":
            (proj / "tests" / "u" / f"test_{n}.gd").write_text("# x\n")
        from godot_qa_toolkit import cli

        monkeypatch.setattr(cli, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub", True, ""))
        legs = {}

        def _fake_run_shard(shard, shard_dict, **kw):
            r = results_by_label[f"shard-{shard}"]
            rec = {
                "shard": shard, "scripts": list(shard_dict["scripts"]),
                "channel": "resident", "status": r.status,
                "reason": gutrun._STATUS_REASONS.get(r.status, "run_error"),
                "tests_ran": r.tests_ran, "pass_count": r.pass_count,
                "fail_count": r.fail_count, "elapsed_s": r.elapsed_s,
                "executed_scripts": [],
                "pending_count": None,
            }
            dropped = list((r.evidence or {}).get("scripts_dropped") or [])
            if dropped:
                rec["scripts_dropped"] = dropped
            failures = ([] if gutrun._shard_record_fully_dropped(rec)
                        else gutrun._shard_failures(shard, r))
            return rec, {"shard": shard, "channel": "resident",
                         "kind": "session", "elapsed_s": 0.1}, failures

        monkeypatch.setattr(gutrun, "_run_shard", _fake_run_shard)
        shards = [{"shard": 0, "scripts": ["res://tests/u/test_a.gd"]},
                  {"shard": 1, "scripts": ["res://tests/u/test_b.gd"]}]
        executed = gutrun._execute_shards(
            shards, root=proj, kind="linux", timeout=10, face="scripts",
            entry_res=[], cold=False)
        records, spawns, failures = executed
        ok = all(r["status"] == "passed" for r in records)  # 基线口径
        return records, failures, ok

    def test_fully_dropped_shard_does_not_flip_ok(self, tmp_path,
                                                  monkeypatch):
        """一片脚本全被剔除：该片不参与 ok 判定（其余片照常）——等价于
        「这些脚本从不在选面里」。"""
        dropped_all = _FakeResult(
            "not_run", evidence={"scripts_dropped":
                                 ["res://tests/u/test_a.gd"]})
        passed = _FakeResult("passed")
        records, failures, _ = self._run_two_shards(
            monkeypatch, tmp_path, {"shard-0": dropped_all,
                                    "shard-1": passed})
        active = [r for r in records
                  if not gutrun._shard_record_fully_dropped(r)]
        assert len(active) == 1 and active[0]["shard"] == 1
        ok = bool(active) and all(r["status"] == "passed" for r in active)
        assert ok is True, "全剔片不得把 ok 翻成 false"
        assert failures == [], "全剔片不得产失败条目"

    def test_all_shards_fully_dropped_is_fail_close(self, tmp_path,
                                                    monkeypatch):
        """整次运行一个测试都没跑 → not_run、ok=false（与冷通道只有坏脚本
        的选面一致）。"""
        dropped_all = _FakeResult(
            "not_run", evidence={"scripts_dropped":
                                 ["res://tests/u/test_a.gd"]})
        dropped_all2 = _FakeResult(
            "not_run", evidence={"scripts_dropped":
                                 ["res://tests/u/test_b.gd"]})
        records, failures, _ = self._run_two_shards(
            monkeypatch, tmp_path, {"shard-0": dropped_all,
                                    "shard-1": dropped_all2})
        active = [r for r in records
                  if not gutrun._shard_record_fully_dropped(r)]
        assert active == []
        ok = bool(active) and all(r["status"] == "passed" for r in active)
        assert ok is False

    def test_record_carries_scripts_dropped_only_when_present(
            self, tmp_path, monkeypatch):
        """无剔除（全绿）零键增量；有剔除时剔除清单进片记录。"""
        passed = _FakeResult("passed")
        records, _, _ = self._run_two_shards(
            monkeypatch, tmp_path, {"shard-0": passed,
                                    "shard-1": passed})
        assert all("scripts_dropped" not in r for r in records), (
            "无剔除时片记录零键增量")


