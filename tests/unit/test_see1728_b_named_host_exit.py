"""SEE-1728 ①a 工作项 B — 宿主致命退出具名（§SPEC-004 / GQT-021）。

判据面（快车道）：宿主未回写响应就退出 → fatal 非 timeout、具名
host_exit_no_response、elapsed_s 如实（< 等待上限）；真等满上限的腿级
超时仍是 timeout。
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

from godot_qa_toolkit.gutexec.resident import (  # noqa: E402
    WorkerLegResult, WorkerSession)


# ------------------------------------------------------- §SPEC-004 B：具名


class TestSpec004NamedHostExit:
    def test_host_exit_without_resp_is_named_run_error(
            self, tmp_path, monkeypatch):
        """宿主退出未回写响应 → fatal 但**非 timeout**，具名
        host_exit_no_response，elapsed_s < 等待上限（真机宿主 quit(5) 形态
        的 Python 侧投影修复面）。"""
        s = WorkerSession(str(tmp_path), str(tmp_path), "linux",
                          godot_bin="stub", leg_timeout_s=5)
        monkeypatch.setattr(s, "start", lambda: None)
        s.state.proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.exit(5)"])

        class _Path:
            def exists(self):
                return False

        assert s._await_resp(_Path(), 0) is None
        assert s._host_exit_without_resp(_Path()) is True

        monkeypatch.setattr(s, "_leg_request",
                            lambda *a, **k: tmp_path / "no-resp.json")
        monkeypatch.setattr(s, "_stop_engine", lambda: None)
        leg = s._run_leg_gated(0, "", "", [], None, tests_scripts=None,
                               baseline_failures=None, skip_red_tests=None,
                               allow_tests=None, tests_recurse=None)
        assert leg.fatal is True
        assert leg.timeout is False, "宿主退出不得投影成 timeout"
        assert "host_exit_no_response" in leg.fatal_reason
        assert leg.wait_s is not None and leg.wait_s < 5

    def test_real_leg_timeout_still_timeout(self, tmp_path, monkeypatch):
        """真等满上限（进程健在、无响应）→ timeout 语义不变。"""
        import time as _time

        s = WorkerSession(str(tmp_path), str(tmp_path), "linux",
                          godot_bin="stub", leg_timeout_s=1)
        monkeypatch.setattr(s, "start", lambda: None)
        s.state.proc = subprocess.Popen([sys.executable, "-c", "import time;"
                                         " time.sleep(5)"])
        monkeypatch.setattr(s, "_leg_request",
                            lambda *a, **k: tmp_path / "no-resp.json")
        monkeypatch.setattr(s, "_stop_engine", lambda: None)
        t0 = _time.monotonic()
        leg = s._run_leg_gated(0, "", "", [], None, tests_scripts=None,
                               baseline_failures=None, skip_red_tests=None,
                               allow_tests=None, tests_recurse=None)
        assert leg.fatal is True and leg.timeout is True
        assert leg.wait_s >= 0.9
        assert _time.monotonic() - t0 < 4, "等满 leg_timeout_s 即返回"

    def test_project_elapsed_is_wait_s_when_no_gut_timings(self):
        """无 resp 的腿 elapsed_s 如实取等待时长（< 等待上限），不再恒 0。"""
        from godot_qa_toolkit.gutexec._resident_std import ResidentSession

        class _Sess:
            def _leg_log_segment(self, leg):
                return []

            def _leg_executed_scripts(self, leg):
                return set()

        rs = ResidentSession.__new__(ResidentSession)
        rs._session = _Sess()
        leg = WorkerLegResult(leg=0, fatal=True,
                              fatal_reason="leg 0 host exited without "
                                           "response (rc=5) — "
                                           "host_exit_no_response",
                              wait_s=1.25)
        req = type("R", (), {"label": "x"})()
        out = rs._project(leg, req)
        assert out.status == "run_error"
        assert "timeout" not in (out.evidence.get("fatal_reason") or "")
        assert out.elapsed_s == 1.25


