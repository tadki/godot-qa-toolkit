"""SEE-1705 M7 code-b §SPEC-004：G6 账本对账合同用例（快车道）。

对账正反面（对上、引擎账多一条、统一层多一条、错位）、拉起失败豁免、
聚合行与退出门含 g6、shim 五列格式、统一层接缝足迹（开关不在零写入、
拉起失败不留假违规、超时按已启动）、env 构造的开关放行。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.gutexec.engine as gengine
from tests.ci.isolation_contracts import (aggregate_standalone,
                                          reconcile_g6,
                                          shim_script_text)
from tests.support.real_godot import engine_subprocess_env

ENGINE_RECORD = ("\t".join(["1700000000000000000", "20001", "20000",
                            "/tmp/runroot", "godot --headless --path p"]))


def _attempt(pid=20000, argv=None, module="tests.unit.some_test", id_="1-1"):
    # argv[0] = shim 自身（引擎账 `$*` 不含它，统一层扣掉 argv[0] 后匹配）
    return json.dumps({"event": "attempt", "id": id_,
                       "argv": argv or ["/tmp/gate/godot-accounting-sa",
                                        "godot", "--headless", "--path", "p"],
                       "pid": pid, "ppid": 42, "module": module})


def _result(id_="1-1", launched=True):
    return json.dumps({"event": "result", "id": id_, "launched": launched})


def test_reconcile_matched_pair_has_no_violations():
    unified = [_attempt(pid=20000), _result(launched=True)]
    assert reconcile_g6([ENGINE_RECORD], unified) == []


def test_reconcile_engine_extra_record_named():
    hits = reconcile_g6([ENGINE_RECORD,
                         "\t".join(["1700000000000000001", "20002", "20000",
                                    "/tmp/runroot", "godot --version"])],
                        [_attempt(pid=20000), _result()])
    assert len(hits) == 1
    assert "engine launch without unified-layer record" in hits[0]
    assert "engine pid=20002" in hits[0]
    assert "launcher pid=20000" in hits[0]


def test_reconcile_unified_extra_record_named():
    unified = [_attempt(pid=20000), _result(),
               _attempt(pid=20000, argv=["godot", "--version"],
                        module="tests.unit.other", id_="1-2"),
               _result(id_="1-2")]
    hits = reconcile_g6([ENGINE_RECORD], unified)
    assert len(hits) == 1
    assert "unified-layer launch without engine account" in hits[0]
    assert "module=tests.unit.other" in hits[0]


def test_reconcile_pid_mismatch_is_two_violations():
    unified = [_attempt(pid=99999), _result()]
    hits = reconcile_g6([ENGINE_RECORD], unified)
    assert len(hits) == 2
    assert any("engine launch" in h for h in hits)
    assert any("unified-layer launch" in h for h in hits)


def test_reconcile_launch_failure_attempt_exempt():
    # 进程没起来（launched=false）：引擎账无对应、统一层不留假违规
    unified = [_attempt(pid=20000), _result(launched=False)]
    assert reconcile_g6([], unified) == []


def test_reconcile_same_argv_launches_match_by_count_not_dedupe():
    # 同 (pid, argv) 的多次拉起（逐 mutant 同面 beacon 腿）按计数匹配：
    # 三条同面腿对三条引擎账 → 零违规；少一条引擎账 → 恰一条统一层违规
    shim = "/tmp/gate/godot-accounting-sa"
    argv = [shim, "--headless", "--path", "/p", "-s", "res://b.gd"]
    unified = []
    for i in range(3):
        unified.append(_attempt(pid=20000, argv=argv, id_=f"1-{i}"))
        unified.append(_result(id_=f"1-{i}"))
    engine = ["\t".join(["1700000000000000000", "30001", "20000",
                          "/tmp/runroot",
                          " ".join(argv[1:])]) for _ in range(3)]
    assert reconcile_g6(engine, unified) == []
    assert len(reconcile_g6(engine[:2], unified)) == 1
    assert "unified-layer launch without engine account" in \
        reconcile_g6(engine[:2], unified)[0]


def test_reconcile_timeout_launch_counts_as_launched():
    unified = [_attempt(pid=20000), _result(launched=True)]
    assert reconcile_g6([ENGINE_RECORD], unified) == []


def test_shim_ledger_line_has_five_columns():
    text = shim_script_text("/real/engine/godot", "/tmp/led.jsonl")
    assert "#exec" in text and "/real/engine/godot" in text
    assert "$PPID" in text and "$(pwd)" in text


def test_aggregate_summary_and_exit_gate_carry_g6(tmp_path):
    shard = tmp_path / "out.sa-0.json"
    rec = {"nodeid": "tests/unit/x.py::test_a", "red": [], "rc": 0,
           "wall_s": 1.0, "timeout": False, "run_error": None,
           "collected": True,
           "engine": {"total": 1, "real": 1, "version_only": False},
           "g5_violations": [], "g4_violations": [],
           "g6_violations": ["engine launch without unified-layer "
                             "record: ppid=1 argv=godot"]}
    shard.write_text(json.dumps({"doc": "see1695-standalone-shard/1",
                                 "shard_id": 0, "head_sha": "h",
                                 "records": [rec]}), encoding="utf-8")
    doc, err = aggregate_standalone(["tests/unit/x.py::test_a"], [shard])
    assert err is None
    assert doc["summary"]["g6_violations"] == 1
    assert doc["g6_violation_list"][0].startswith("tests/unit/x.py::test_a")


def test_engine_ledger_switch_off_writes_nothing(tmp_path, monkeypatch):
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_GODOT_BIN", "/nonexistent/godot-for-g6-test")
    monkeypatch.delenv("GQT_G6_LEDGER", raising=False)
    calls = []
    monkeypatch.setattr(gengine.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or
                        subprocess.CompletedProcess(argv, 0))
    gengine.spawn_godot(["godot", "--version"])
    assert calls and not led.exists()


def test_engine_ledger_records_attempt_and_result(tmp_path, monkeypatch):
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))
    from godot_qa_toolkit.gutexec import _launch_ledger

    monkeypatch.setattr(_launch_ledger, "_caller_module",
                        lambda: "tests.unit.pin")
    monkeypatch.setattr(gengine.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(
                            argv, 0))
    gengine.spawn_godot(["shim", "godot", "--headless"])
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[0]["argv"] == ["shim", "godot", "--headless"]
    assert lines[0]["module"] == "tests.unit.pin"
    assert lines[0]["pid"] == os.getpid()
    assert lines[0]["ppid"] == os.getppid()
    assert lines[1]["launched"] is True


def test_engine_ledger_failed_launch_not_marked_launched(
        tmp_path, monkeypatch):
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))
    monkeypatch.setenv("GQT_GODOT_BIN", "/nonexistent/godot-for-g6-test")

    def boom(argv, **kw):
        raise FileNotFoundError(2, "no such file")

    monkeypatch.setattr(gengine.subprocess, "run", boom)
    with pytest.raises(gengine.BinaryConfigError):
        gengine.spawn_godot(["/nonexistent/godot-for-g6-test", "--version"])
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[1]["launched"] is False


def test_engine_ledger_timeout_counts_as_launched(tmp_path, monkeypatch):
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))

    def timeout(argv, **kw):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=1)

    monkeypatch.setattr(gengine.subprocess, "run", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        gengine.run_godot(["godot", "--version"], timeout=1)
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert lines[-1]["launched"] is True


def test_reconcile_missing_result_counts_as_launched():
    """result 缺席（进程被硬杀、结果账丢失）按已启动处理：attempt 必须
    对上引擎账；对不上即统一层多一条违规。"""
    assert reconcile_g6([ENGINE_RECORD], [_attempt()]) == []
    violations = reconcile_g6([], [_attempt()])
    assert len(violations) == 1
    assert "unified-layer launch without engine account" in violations[0]


def test_spawn_godot_timeout_ledger_counts_as_launched(tmp_path,
                                                       monkeypatch):
    """spawn_godot 腿：超时是「进程已起、被杀」——launched=true。"""
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))

    def timeout(argv, **kw):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=1)

    monkeypatch.setattr(gengine.subprocess, "run", timeout)
    with pytest.raises(subprocess.TimeoutExpired):
        gengine.spawn_godot(["godot", "--headless"])
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[-1]["launched"] is True


def test_run_godot_oserror_ledger_not_launched(tmp_path, monkeypatch):
    """run_godot 腿：OSError（进程没起来）launched=false，异常原样上抛。"""
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))

    def boom(argv, **kw):
        raise FileNotFoundError(2, "no such file")

    monkeypatch.setattr(gengine.subprocess, "run", boom)
    with pytest.raises(FileNotFoundError):
        gengine.run_godot(["godot", "--version"], timeout=1)
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[-1]["launched"] is False


def test_resident_worker_ledger_attempt_and_result(tmp_path, monkeypatch):
    """spawn_resident_worker 成功腿：attempt + result(launched=true)。"""
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))
    from godot_qa_toolkit.gutexec import _launch_ledger

    monkeypatch.setattr(_launch_ledger, "_caller_module",
                        lambda: "tests.unit.pin")

    class FakeProc:
        pid = 4242

    def fake_popen(argv, **kw):
        return FakeProc()

    monkeypatch.setattr(gengine.subprocess, "Popen", fake_popen)
    proc = gengine.spawn_resident_worker(
        ["godot", "--headless", "--path", "p"], cwd=str(tmp_path),
        env={"K": "V"}, stdout_fh=None)
    assert isinstance(proc, FakeProc)
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[0]["argv"] == ["godot", "--headless", "--path", "p"]
    assert lines[0]["module"] == "tests.unit.pin"
    assert lines[1]["launched"] is True


def test_resident_worker_ledger_failed_launch(tmp_path, monkeypatch):
    """spawn_resident_worker 失败腿：Popen 异常原样上抛，且 attempt 不留
    「已启动」假账（result(launched=false)，对账豁免）。"""
    led = tmp_path / "g6.jsonl"
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))

    def boom(argv, **kw):
        raise RuntimeError("popen boom")

    monkeypatch.setattr(gengine.subprocess, "Popen", boom)
    with pytest.raises(RuntimeError, match="popen boom"):
        gengine.spawn_resident_worker(
            ["godot", "--headless"], cwd=str(tmp_path),
            env={"K": "V"}, stdout_fh=None)
    lines = [json.loads(x) for x in led.read_text().splitlines()]
    assert [d["event"] for d in lines] == ["attempt", "result"]
    assert lines[1]["launched"] is False


def test_ledger_write_failure_discloses_on_stderr(tmp_path, monkeypatch,
                                                  capsys):
    """账本写失败：stderr 点名路径与原因、不上抛、拉起行为不变（tidy
    收口的披露面）。"""
    led = tmp_path / "g6.jsonl"
    led.mkdir()  # 目录路径：open() 必然 OSError
    monkeypatch.setenv("GQT_G6_LEDGER", str(led))
    calls = []
    monkeypatch.setattr(gengine.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or
                        subprocess.CompletedProcess(argv, 0))
    gengine.spawn_godot(["godot", "--version"])
    assert calls, "写失败不得改变拉起行为"
    err = capsys.readouterr().err
    assert f"gqt: G6 launch ledger write failed ({led})" in err


def test_env_builders_forward_g6_switch_only_when_present(tmp_path,
                                                          monkeypatch):
    monkeypatch.delenv("GQT_G6_LEDGER", raising=False)
    env = engine_subprocess_env()
    assert "GQT_G6_LEDGER" not in env
    monkeypatch.setenv("GQT_G6_LEDGER", "/tmp/see1705-g6.jsonl")
    env = engine_subprocess_env()
    assert env["GQT_G6_LEDGER"] == "/tmp/see1705-g6.jsonl"

    from tests.unit.test_c3r6_fakekill_see1631 import _child_env

    env2 = _child_env(dict(os.environ), tmp_path)
    assert env2["GQT_G6_LEDGER"] == "/tmp/see1705-g6.jsonl"
    monkeypatch.delenv("GQT_G6_LEDGER")
    env3 = _child_env(dict(os.environ), tmp_path)
    assert "GQT_G6_LEDGER" not in env3
