"""SEE-1769 §SPEC-002：`gut run` 冷通道引擎拉起失败必须具名 `launch_error`。

判据（J-002）：
- `GQT_GODOT_BIN=/bin/false`（无输出、立即非零退出）→ rc=1、stdout 单 JSON、
  `.ok == false`、全部 `shards[].status == "launch_error"`、`failures[].reason`
  含 `launch_error` 且绝不出现 `tests_failed`。
- wrapper 脚本非零退出并写 stderr → 同样 `launch_error`。
- 有 GUT 运行证据的真实测试失败不误判 → `failed` / `tests_failed`。
- 多分片里拉起失败的片：`shards[].status` 与 `failures[].reason` 同词。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import subprocess
import sys
from pathlib import Path

from godot_qa_toolkit.gutexec import RunResult
from godot_qa_toolkit import cli_preflight

REPO = Path(__file__).parents[2]
SRC = REPO / "src"



def _make_project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text(
        "# gut\n", encoding="utf-8")
    tests = proj / "tests" / "unit"
    tests.mkdir(parents=True)
    for name in ("ok", "other"):
        (tests / f"test_{name}.gd").write_text(
            "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n",
            encoding="utf-8")
    return proj


def _run_cli(proj: Path, *, env_extra: dict, args: list[str]) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "gut", "run",
         "--project-root", str(proj), *args],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def _single_script_args() -> list[str]:
    return ["--tests", "res://tests/unit/test_ok.gd", "--timeout", "30"]


def test_bin_false_reports_launch_error(tmp_path: Path) -> None:
    proj = _make_project(tmp_path)
    rc, out, err = _run_cli(proj, env_extra={"GQT_GODOT_BIN": "/bin/false"},
                            args=_single_script_args())
    assert rc == 1, (rc, out, err)
    assert "Traceback" not in err
    payload = json.loads(out)
    assert payload["tool"] == "gut.run"
    assert payload["ok"] is False
    shards = payload["summary"]["shards"]
    assert shards and all(s["status"] == "launch_error" for s in shards), shards
    assert any(f.get("reason") == "launch_error"
               for f in payload["failures"]), payload["failures"]
    assert all(f.get("reason") != "tests_failed"
               for f in payload["failures"]), payload["failures"]


def test_wrapper_failure_with_stderr_reports_launch_error(
        tmp_path: Path) -> None:
    proj = _make_project(tmp_path)
    wrapper = tmp_path / "godot-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n"
        "echo 'godot wrapper: libgodot failed to load' >&2\n"
        "exit 127\n",
        encoding="utf-8")
    wrapper.chmod(0o755)
    rc, out, err = _run_cli(
        proj, env_extra={"GQT_GODOT_BIN": str(wrapper)},
        args=_single_script_args())
    assert rc == 1, (rc, out, err)
    payload = json.loads(out)
    assert payload["ok"] is False
    assert all(s["status"] == "launch_error"
               for s in payload["summary"]["shards"])
    failures = payload["failures"]
    assert any(f.get("reason") == "launch_error" for f in failures), failures
    assert all(f.get("reason") != "tests_failed" for f in failures), failures
    assert any("libgodot failed to load" in (f.get("detail") or "")
               for f in failures), failures


def test_real_failing_run_keeps_tests_failed_attribution(
        tmp_path: Path) -> None:
    proj = _make_project(tmp_path)
    fake_gut = tmp_path / "godot-failing-gut"
    fake_gut.write_text(
        "#!/bin/sh\n"
        "cat <<'EOF'\n"
        "res://tests/unit/test_ok.gd\n"
        "* test_ok\n"
        "    [Failed]: expected true\n"
        "Totals\n"
        "------\n"
        "Tests 1\n"
        "Passing Tests 0\n"
        "Failing Tests 1\n"
        "---- 1 failing tests ----\n"
        "EOF\n"
        "exit 1\n",
        encoding="utf-8")
    fake_gut.chmod(0o755)
    rc, out, err = _run_cli(
        proj, env_extra={"GQT_GODOT_BIN": str(fake_gut)},
        args=_single_script_args())
    assert rc == 1, (rc, out, err)
    payload = json.loads(out)
    assert payload["ok"] is False
    shard = payload["summary"]["shards"][0]
    assert shard["status"] == "failed", shard
    assert shard["reason"] == "tests_failed", shard
    assert any(f.get("test") == "test_ok" for f in payload["failures"]), \
        payload["failures"]
    assert all(f.get("reason") != "launch_error"
               for f in payload["failures"]), payload["failures"]


def test_multi_shard_launch_failure_uses_same_reason(
        tmp_path: Path, monkeypatch, capsys) -> None:
    """多分片：拉起失败片的 shards[].status 与 failures[].reason 都是
    launch_error；其余片照常披露，ok=false。"""
    import godot_qa_toolkit.gutrun as gutrun
    from godot_qa_toolkit.cli import main

    proj = _make_project(tmp_path)
    monkeypatch.setattr(
        "godot_qa_toolkit.gutrun.detect_binary_kind", lambda: "linux")
    monkeypatch.setattr(
        "godot_qa_toolkit.cli_preflight._godot_bin_ready",
        lambda root, cmd=None: ("stub-godot", True, ""))

    def _fake_resident(index, shard, root, kind, timeout):
        if index == 0:
            return (RunResult(status="launch_error", rc=1, tail="",
                              stdout="", stderr=""), "resident", {})
        return (RunResult(status="passed", rc=0, tail="", stdout="",
                          stderr="", tests_ran=1, pass_count=1,
                          fail_count=0), "resident", {})

    monkeypatch.setattr(gutrun, "_run_resident_shard", _fake_resident)
    rc = main(["gut", "run", "--project-root", str(proj), "--jobs", "2"])
    captured = capsys.readouterr()
    assert rc == 1, captured
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    shards = payload["summary"]["shards"]
    assert len(shards) == 2
    bad = [s for s in shards if s["status"] == "launch_error"]
    assert len(bad) == 1 and bad[0]["reason"] == "launch_error", shards
    assert any(f.get("shard") == bad[0]["shard"]
               and f.get("reason") == "launch_error"
               for f in payload["failures"]), payload["failures"]
    assert all(f.get("reason") != "tests_failed"
               for f in payload["failures"]), payload["failures"]
