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

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


from godot_qa_toolkit.gutexec.host_gd import (  # noqa: E402
    SCRIPTS_FAIL_MARKER, WORKER_HOST_GD)
from godot_qa_toolkit.gutexec.resident import (  # noqa: E402
    WorkerLegResult, WorkerSession)
from godot_qa_toolkit.gutexec.types import RunResult  # noqa: E402

import godot_qa_toolkit.gutrun as gutrun  # noqa: E402
from godot_qa_toolkit import cli_preflight


def _norm(text: str) -> str:
    return " ".join(text.split())


# ------------------------------------------------ §SPEC-003 A：宿主剔除语义


class TestSpec003HostDrop:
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


# ------------------------------- §SPEC-003 A：等价情形与零键增量（CLI 行为用例，R-2）


class TestSpec003EquivalenceCliBehavior:
    """§SPEC-003「等价情形」走 CLI 入口的行为用例（R-2 复核返修）：替身放在
    统一入口接缝层（run_legs 按腿标签派发脚本化结果），断言 stdout JSON 的
    ok / 退出码 / failures / summary.shards[] / totals——产品代码把 ok 改回
    旧式 all(passed)、把全剔失败条目删掉或把具名原因退回泛化词时，
    这些用例会红。"""

    def _proj(self, tmp_path, names=("a", "b")):
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
        (proj / "tests" / "u").mkdir(parents=True)
        for n in names:
            (proj / "tests" / "u" / f"test_{n}.gd").write_text("# x\n")
        return proj

    def _fakes(self, monkeypatch, results_by_label):
        import tempfile
        from godot_qa_toolkit import cli

        monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub-godot", True, ""))

        class _Legs:
            def __call__(self, workspace, selection, legs, **kw):
                r = results_by_label[legs[0].label]
                return type("L", (), {"legs": [r],
                                      "transports": [r.transport],
                                      "gate_events": []})()

        def _fake_create_slot(project_root, kind, slot_dir=None):
            d = Path(tempfile.mkdtemp(prefix="gqt-fake-slot-"))
            return d, {"linked": 0, "copied": 0, "slot_id": d.name,
                       "root": str(d)}

        monkeypatch.setattr(gutrun, "run_legs", _Legs())
        monkeypatch.setattr(gutrun, "create_slot", _fake_create_slot)

    def _run(self, proj, *extra):
        import contextlib
        import io as _io
        from godot_qa_toolkit.cli import main

        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["gut", "run", "--project-root", str(proj), *extra])
        return rc, json.loads(buf.getvalue())

    def test_partially_dropped_shard_keeps_ok_true(self, tmp_path,
                                                   monkeypatch):
        """一片脚本全被剔除（status=not_run）、其余片照常通过 → ok=true、
        exit 0、failures=[]；全剔片不产失败条目，剔除清单进片记录。"""
        proj = self._proj(tmp_path, names=("a", "b", "c", "d"))
        self._fakes(monkeypatch, {
            "shard-0": RunResult(status="not_run", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=0, pass_count=0, fail_count=0,
                                 evidence={"scripts_dropped":
                                           ["res://tests/u/test_a.gd",
                                            "res://tests/u/test_b.gd"]}),
            "shard-1": RunResult(status="passed", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=2, pass_count=2, fail_count=0),
        })
        rc, out = self._run(proj, "--jobs", "2")
        assert rc == 0 and out["ok"] is True, out
        assert out["failures"] == []
        s0 = out["summary"]["shards"][0]
        assert s0["status"] == "not_run"
        assert s0["scripts_dropped"] == ["res://tests/u/test_a.gd",
                                         "res://tests/u/test_b.gd"]
        assert out["summary"]["totals"] == {"tests_ran": 2,  # pin: implementation-behavior: 部分丢弃分片仍判 ok 的 totals 跑 2 过 2
                                            "pass_count": 2,
                                            "fail_count": 0}

    def test_all_shards_fully_dropped_fail_close_with_reason(
            self, tmp_path, monkeypatch):
        """整次运行零测试（所有片被剔空）→ not_run、ok=false、exit 1 且
        failures[] 逐片带 no_tests_ran 条目（R-3：输出自洽，读得到原因）。"""
        proj = self._proj(tmp_path, names=("a", "b"))
        self._fakes(monkeypatch, {
            "shard-0": RunResult(status="not_run", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=0, pass_count=0, fail_count=0,
                                 evidence={"scripts_dropped":
                                           ["res://tests/u/test_a.gd"]}),
            "shard-1": RunResult(status="not_run", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=0, pass_count=0, fail_count=0,
                                 evidence={"scripts_dropped":
                                           ["res://tests/u/test_b.gd"]}),
        })
        rc, out = self._run(proj, "--jobs", "2")
        assert rc == 1 and out["ok"] is False, out
        assert out["failures"] == [{"shard": 0, "reason": "no_tests_ran"},
                                   {"shard": 1, "reason": "no_tests_ran"}]
        assert out["summary"]["totals"]["tests_ran"] == 0

    def test_named_host_exit_reason_reaches_output(self, tmp_path,
                                                   monkeypatch):
        """宿主未回写响应就退出的片（R-4）：shards[].reason 与
        failures[].reason 都是具名 host_exit_no_response，不再是泛化
        run_error。"""
        proj = self._proj(tmp_path, names=("a", "b"))
        self._fakes(monkeypatch, {
            "shard-0": RunResult(
                status="run_error", rc=1, tail="worker-log tail",
                transport="resident", source="structured",
                evidence={"fatal_reason": "leg 0 host exited without "
                         "response (rc=5) — host_exit_no_response"}),
            "shard-1": RunResult(status="passed", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=1, pass_count=1, fail_count=0),
        })
        rc, out = self._run(proj, "--jobs", "2")
        assert rc == 1 and out["ok"] is False
        assert out["summary"]["shards"][0]["reason"] == "host_exit_no_response"
        failed = [f for f in out["failures"] if f.get("shard") == 0]
        assert failed and failed[0]["reason"] == "host_exit_no_response"

    def test_no_drops_zero_key_increment(self, tmp_path, monkeypatch):
        """全绿（无剔除）：片记录零键增量（无 scripts_dropped），ok=true。"""
        proj = self._proj(tmp_path, names=("a", "b"))
        self._fakes(monkeypatch, {
            "shard-0": RunResult(status="passed", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=1, pass_count=1, fail_count=0),
            "shard-1": RunResult(status="passed", rc=0, tail="",
                                 transport="resident", source="structured",
                                 tests_ran=1, pass_count=1, fail_count=0),
        })
        rc, out = self._run(proj, "--jobs", "2")
        assert rc == 0 and out["ok"] is True
        assert all("scripts_dropped" not in r
                   for r in out["summary"]["shards"])
