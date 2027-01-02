"""SEE-1770 §SPEC-003 B3：单腿 headless 运行共享原语的防回归钉。

- ``run._spawn_headless_once`` 行为钉：隔离 → 闸 → spawn 的顺序与参数、
  ``env_extra`` 在隔离环境之后并入、未传时隔离环境原样进 spawn；
- 三处消费方（``run_suite`` / ``run_suite_dir`` / ``_run_gut``）的超时
  转译文案逐字不变（提取边界：文案主体 = generated suite /
  private suite dir / mutant round）；
- 按消费方模块属性打补丁的 seam 保持有效（spawn 假体经各消费方模块
  命名空间传入共享原语）；
- ``except GateWaitTimeoutError`` 转译路径（run 代表钉）文案含等槽上限
  与来源。
"""

import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from godot_qa_toolkit.gherkin import mutate_runner, run, suite
from godot_qa_toolkit.gutexec.engine import GateWaitTimeoutError


class _FakeGateWaitTimeout(GateWaitTimeoutError):
    """带 cap_s/source 的等槽超限替身（绕过基类构造签名）。"""

    def __init__(self):
        self.cap_s = 9.0
        self.source = "test-slot-wait"


def _timeout_raiser(*a, **k):
    raise subprocess.TimeoutExpired(cmd="godot", timeout=7)


class _Captured(Exception):
    """spawn 假体抓包后抛出的哨兵：止于 argv 捕获点，不进入结果解析。"""


def _capture_argv(seen: list):
    def _spawn(argv, **k):
        seen.append(list(argv))
        raise _Captured()
    return _spawn


def test_spawn_headless_once_order_env_and_args():
    """行为钉：iso → gate(等待上限) → spawn(argv/kwargs/env) 逐参数钉住；
    env_extra 在隔离环境之后并入。"""
    events: list[str] = []
    iso_env = {"GQT_ISO": "1", "HOME": "/iso-home"}

    @contextmanager
    def fake_iso():
        events.append("iso")
        yield dict(iso_env)

    gates = []

    def fake_gate(root, wait_timeout_s):
        events.append("gate")
        gates.append((root, wait_timeout_s))

        @contextmanager
        def _c():
            yield

        return _c()

    spawns = []

    def fake_spawn(argv, **kwargs):
        events.append("spawn")
        spawns.append((argv, kwargs))
        return "COMPLETED"

    def fake_cmd():
        return "godot-cmd"

    def fake_gate_wait(timeout_s):
        return (timeout_s * 4, "derived")

    r = run._spawn_headless_once(
        Path("/proj"), 7, ["res://addons/gut/gut_cmdln.gd", "-gtest=x"],
        env_extra={"GQT_ISO": "2", "EXTRA": "1"},
        iso=fake_iso, gate=fake_gate, spawn=fake_spawn, cmd=fake_cmd,
        gate_wait=fake_gate_wait)
    assert r == "COMPLETED"
    assert events == ["iso", "gate", "spawn"]
    assert gates == [(str(Path("/proj")), 28)]
    argv, kwargs = spawns[0]
    assert argv == ["godot-cmd", "--headless", "--path", "/proj",
                    "-s", "res://addons/gut/gut_cmdln.gd", "-gtest=x"]
    assert kwargs == {"capture_output": True, "text": True, "timeout": 7,
                      "cwd": "/proj",
                      "env": {"GQT_ISO": "2", "HOME": "/iso-home",
                              "EXTRA": "1"}}


def test_spawn_headless_once_without_env_extra_keeps_iso_env():
    """未传 env_extra → 隔离环境原样进 spawn（不拷贝、不改写）。"""
    iso_env = {"GQT_ISO": "1"}

    @contextmanager
    def fake_iso():
        yield iso_env

    seen = {}

    def fake_spawn(argv, **kwargs):
        seen.update(kwargs)
        return "COMPLETED"

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    run._spawn_headless_once(
        Path("/proj"), 5, ["res://x"], iso=fake_iso, gate=fake_gate,
        spawn=fake_spawn, cmd=lambda: "c", gate_wait=lambda t: (20, "s"))
    assert seen["env"] is iso_env


def test_run_suite_timeout_label_verbatim(tmp_path, monkeypatch):
    """文案钉：run_suite 超时 → 「generated suite」主体逐字不变。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    monkeypatch.setattr(run, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(run, "run_validator_preflight", lambda *a, **k: None)
    monkeypatch.setattr(run, "plan_key_selection",
                        lambda *a, **k: ([], False, None))

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "spawn_godot", _timeout_raiser)
    monkeypatch.setattr(run, "spawn_godot", _timeout_raiser)
    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "GlobalGodotGate", fake_gate)
    monkeypatch.setattr(run, "GlobalGodotGate", fake_gate)
    with pytest.raises(run.GherkinRunError) as ei:
        run.run_suite(str(tmp_path), "demo", timeout_s=7)
    assert str(ei.value) == "GUT timed out after 7s on generated suite"


def test_run_suite_gate_wait_label_verbatim(tmp_path, monkeypatch):
    """等槽超限转译（run 代表钉）：真实 runplan+adapter+cold 链路，文案逐字不变且只等闸 1 次。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    monkeypatch.setattr(run, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(run, "run_validator_preflight", lambda *a, **k: None)
    monkeypatch.setattr(run, "plan_key_selection",
                        lambda *a, **k: ([], False, None))

    import godot_qa_toolkit.gutexec.engine as _engine
    gate_calls = []

    @contextmanager
    def fake_gate(root, wait_timeout_s=None):
        gate_calls.append(root)
        raise GateWaitTimeoutError(
            "godot gate wait exceeded (9.0s, test-slot-wait)",
            cap_s=9.0, source="test-slot-wait")
        yield

    monkeypatch.setattr(_engine, "GlobalGodotGate", fake_gate)
    with pytest.raises(run.GherkinRunError) as ei:
        run.run_suite(str(tmp_path), "demo", timeout_s=7)
    assert str(ei.value) == (
        "gate_wait_timeout: godot gate wait exceeded (9.0s, test-slot-wait) "
        "on generated suite — engine never started (named, not a pass)")
    assert len(gate_calls) == 1


def test_run_suite_dir_timeout_label_verbatim(tmp_path, monkeypatch):
    """文案钉：run_suite_dir 超时 → 「private suite dir」主体逐字不变。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    suite_dir = tmp_path / "gherkin" / "generated" / ".gqt-run-x"
    (suite_dir / "generated").mkdir(parents=True)
    (suite_dir / "generated" / "k.manifest.json").write_text("{}")
    monkeypatch.setattr(suite, "snapshot_main", lambda *a, **k: {})
    monkeypatch.setattr(suite, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(suite, "run_validator_preflight",
                        lambda *a, **k: None)

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "spawn_godot", _timeout_raiser)
    monkeypatch.setattr(suite, "spawn_godot", _timeout_raiser)
    monkeypatch.setattr(suite, "GlobalGodotGate", fake_gate)
    with pytest.raises(suite.GherkinRunError) as ei:
        suite.run_suite_dir(str(tmp_path), suite_dir, timeout_s=7)
    assert str(ei.value) == "GUT timed out after 7s on private suite dir"


def test_run_suite_dir_gate_wait_label_verbatim(tmp_path, monkeypatch):
    """等槽超限转译（suite_dir 钉）：真实 runplan+adapter+cold 链路，文案逐字不变且只等闸 1 次。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    suite_dir = tmp_path / "gherkin" / "generated" / ".gqt-run-x"
    (suite_dir / "generated").mkdir(parents=True)
    (suite_dir / "generated" / "k.manifest.json").write_text("{}")
    monkeypatch.setattr(suite, "snapshot_main", lambda *a, **k: {})
    monkeypatch.setattr(suite, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(suite, "run_validator_preflight",
                        lambda *a, **k: None)

    import godot_qa_toolkit.gutexec.engine as _engine
    gate_calls = []

    @contextmanager
    def fake_gate(root, wait_timeout_s=None):
        gate_calls.append(root)
        raise GateWaitTimeoutError(
            "godot gate wait exceeded (9.0s, test-slot-wait)",
            cap_s=9.0, source="test-slot-wait")
        yield

    monkeypatch.setattr(_engine, "GlobalGodotGate", fake_gate)
    with pytest.raises(suite.GherkinRunError) as ei:
        suite.run_suite_dir(str(tmp_path), suite_dir, timeout_s=7)
    assert str(ei.value) == (
        "gate_wait_timeout: godot gate wait exceeded (9.0s, test-slot-wait) "
        "on private suite dir — engine never started (named, not a pass)")
    assert len(gate_calls) == 1


def test_run_suite_engine_slot_denied_label(tmp_path, monkeypatch):
    """perf 引擎门 EngineSlotDenied 拒绝：按旧原语转换规则给具名等槽文案且只跑 1 次。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    monkeypatch.setattr(run, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(run, "run_validator_preflight", lambda *a, **k: None)
    monkeypatch.setattr(run, "plan_key_selection",
                        lambda *a, **k: ([], False, None))

    import godot_qa_toolkit.gutexec.engine as _engine
    from godot_qa_toolkit.gutexec import perf as _perf

    @contextmanager
    def ok_gate(root, wait_timeout_s=None):
        yield

    spawn_calls = []

    def denied_spawn(*a, **k):
        spawn_calls.append(a)
        raise _perf.EngineSlotDenied("engine credit/slot short-wait denied")

    monkeypatch.setattr(_engine, "GlobalGodotGate", ok_gate)
    monkeypatch.setattr(_engine, "spawn_godot", denied_spawn)
    with pytest.raises(run.GherkinRunError) as ei:
        run.run_suite(str(tmp_path), "demo", timeout_s=7)
    assert str(ei.value) == (
        "gate_wait_timeout: godot gate wait exceeded (Nones, "
        "perf engine gate: credit/slot) on generated suite — "
        "engine never started (named, not a pass)")
    assert len(spawn_calls) == 1


def test_run_gut_timeout_label_verbatim(tmp_path, monkeypatch):
    """文案钉：_run_gut 超时 → 「mutant round」主体逐字不变；spawn 假体
    经 mutate_runner 模块命名空间传入共享原语（seam 保持）。"""
    (tmp_path / "gherkin" / "generated").mkdir(parents=True)
    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "spawn_godot", _timeout_raiser)
    monkeypatch.setattr(mutate_runner, "spawn_godot", _timeout_raiser)

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    monkeypatch.setattr(mutate_runner, "GlobalGodotGate", fake_gate)
    with pytest.raises(mutate_runner.GherkinRunError) as ei:
        mutate_runner._run_gut(tmp_path, 7, "demo")
    assert str(ei.value) == "GUT timed out after 7s on mutant round"


def test_run_suite_spawns_mark_hook_argv(tmp_path, monkeypatch):
    """SEE-1806 §SPEC-007 M25：run_suite 开启点 spawn argv 带当前测试
    标记键（``-gpre_run_script=res://addons/gqt_test_mark_*.gd`` 恰 1 个；
    去掉 argv_with_hook 即 0 个 → 红）。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    monkeypatch.setattr(run, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(run, "run_validator_preflight", lambda *a, **k: None)
    monkeypatch.setattr(run, "plan_key_selection",
                        lambda *a, **k: ([], False, None))

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    seen: list = []
    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "spawn_godot", _capture_argv(seen))
    monkeypatch.setattr(_engine, "GlobalGodotGate", fake_gate)
    monkeypatch.setattr(run, "spawn_godot", _capture_argv(seen))
    monkeypatch.setattr(run, "GlobalGodotGate", fake_gate)
    with pytest.raises(_Captured):
        run.run_suite(str(tmp_path), "demo", timeout_s=7)
    marks = [a for a in seen[0]
             if a.startswith("-gpre_run_script=res://addons/"
                              "gqt_test_mark_")
             and a.endswith(".gd")]
    assert len(marks) == 1, seen[0]


def test_run_suite_dir_spawns_mark_hook_argv(tmp_path, monkeypatch):
    """SEE-1806 §SPEC-007 M26：run_suite_dir 开启点 spawn argv 带标记键
    恰 1 个，且插在 ``-gexit`` 之前（argv_with_hook 位置契约）。"""
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("#")
    suite_dir = tmp_path / "gherkin" / "generated" / ".gqt-run-x"
    (suite_dir / "generated").mkdir(parents=True)
    (suite_dir / "generated" / "k.manifest.json").write_text(
        '{"attribution": []}')
    monkeypatch.setattr(suite, "snapshot_main", lambda *a, **k: {})
    monkeypatch.setattr(suite, "replay_check", lambda *a, **k: {})
    monkeypatch.setattr(suite, "run_validator_preflight",
                        lambda *a, **k: None)

    @contextmanager
    def fake_gate(root, wait_timeout_s):
        yield

    seen: list = []
    import godot_qa_toolkit.gutexec.engine as _engine
    monkeypatch.setattr(_engine, "spawn_godot", _capture_argv(seen))
    monkeypatch.setattr(_engine, "GlobalGodotGate", fake_gate)
    monkeypatch.setattr(suite, "spawn_godot", _capture_argv(seen))
    monkeypatch.setattr(suite, "GlobalGodotGate", fake_gate)
    with pytest.raises(_Captured):
        suite.run_suite_dir(str(tmp_path), suite_dir, timeout_s=7)
    argv = seen[0]
    idx = [i for i, a in enumerate(argv)
           if a.startswith("-gpre_run_script=res://addons/"
                           "gqt_test_mark_")
           and a.endswith(".gd")]
    assert len(idx) == 1, argv
    assert idx[0] < argv.index("-gexit"), argv
