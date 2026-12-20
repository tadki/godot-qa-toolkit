"""SEE-1773 A3：CLI 旗标开关的会话上下文通道（run_switches）行为钉。

旧通道是入口层写 ``os.environ``、域消费点直读环境变量（SEE-1768 A3）；
结构化后旗标经 :class:`godot_qa_toolkit.run_switches.RunSwitches` 会话槽
直达消费点，None 字段回退读环境变量（用户 shell 设置与测试注入的用户
配置面保留）。删掉任一消费点的会话槽优先读取、或删掉 dispatch 的
set/finally reset 注入，本文件对应用例即红。
"""

import os

import pytest

from godot_qa_toolkit import run_switches as rs


@pytest.fixture(autouse=True)
def _reset_slot():
    rs.set_active_switches(None)
    yield
    rs.set_active_switches(None)


def test_slot_set_get_roundtrip():
    s = rs.RunSwitches(check_baseline=True, intolerant_tests="/p/x.json",
                       fail_on_red_baseline=True)
    rs.set_active_switches(s)
    assert rs.get_active_switches() is s
    assert rs.session_check_baseline() is True
    assert rs.session_intolerant_tests() == "/p/x.json"
    assert rs.session_fail_on_red_baseline() is True


def test_slot_reset_returns_none_helpers():
    rs.set_active_switches(rs.RunSwitches(check_baseline=True))
    rs.set_active_switches(None)
    assert rs.get_active_switches() is None
    assert rs.session_check_baseline() is None
    assert rs.session_intolerant_tests() is None
    assert rs.session_fail_on_red_baseline() is None


def test_unset_slot_helpers_are_none_without_env():
    assert rs.session_check_baseline() is None
    assert rs.session_intolerant_tests() is None
    assert rs.session_fail_on_red_baseline() is None


def test_check_baseline_slot_priority_over_env(monkeypatch):
    monkeypatch.setenv("GQT_MUTATION_CHECK_BASELINE", "")
    from godot_qa_toolkit.mutation.runner_dryrun import (
        _check_baseline_requested)
    rs.set_active_switches(rs.RunSwitches(check_baseline=True))
    assert _check_baseline_requested() is True


def test_check_baseline_env_fallback_when_slot_empty(monkeypatch):
    monkeypatch.setenv("GQT_MUTATION_CHECK_BASELINE", "1")
    from godot_qa_toolkit.mutation.runner_dryrun import (
        _check_baseline_requested)
    assert _check_baseline_requested() is True
    monkeypatch.delenv("GQT_MUTATION_CHECK_BASELINE")
    assert _check_baseline_requested() is False


def test_intolerant_tests_slot_priority_over_env(monkeypatch, tmp_path):
    p = tmp_path / "decl.json"
    p.write_text('{"tests": [{"name": "t", "reason": "r"}]}',
                 encoding="utf-8")
    env_path = tmp_path / "env_decl.json"
    env_path.write_text('{"tests": [{"name": "from_env", "reason": "r"}]}',
                        encoding="utf-8")
    monkeypatch.setenv("GQT_MEASUREMENT_INTOLERANT_TESTS", str(env_path))
    from godot_qa_toolkit.mutation.truth_select import _intolerant_tests_config
    rs.set_active_switches(rs.RunSwitches(intolerant_tests=str(p)))
    cfg = _intolerant_tests_config()
    assert cfg["tests"][0]["name"] == "t"
    rs.set_active_switches(None)
    # 槽空回退 env：env 路径照常生效（用户配置面保留）。
    cfg_env = _intolerant_tests_config()
    assert cfg_env["tests"][0]["name"] == "from_env"


def test_intolerant_tests_unset_returns_none(monkeypatch):
    monkeypatch.delenv("GQT_MEASUREMENT_INTOLERANT_TESTS", raising=False)
    from godot_qa_toolkit.mutation.truth_select import _intolerant_tests_config
    assert _intolerant_tests_config() is None


def test_fail_on_red_slot_priority_over_env(monkeypatch):
    monkeypatch.setenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE", "")
    from godot_qa_toolkit.measurement.orchestrator import fail_on_red_baseline
    rs.set_active_switches(rs.RunSwitches(fail_on_red_baseline=True))
    assert fail_on_red_baseline() is True


def test_fail_on_red_env_fallback_when_slot_empty(monkeypatch):
    from godot_qa_toolkit.measurement.orchestrator import fail_on_red_baseline
    monkeypatch.setenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE", "1")
    assert fail_on_red_baseline() is True
    monkeypatch.delenv("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE")
    assert fail_on_red_baseline() is False


def test_slot_never_touches_process_env(monkeypatch):
    """会话槽是自有黑板：set/reset 全程不写 os.environ（结构化目标本身）。"""
    sentinel_keys = ("GQT_MUTATION_CHECK_BASELINE",
                     "GQT_MEASUREMENT_INTOLERANT_TESTS",
                     "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE")
    for key in sentinel_keys:
        monkeypatch.delenv(key, raising=False)
    rs.set_active_switches(rs.RunSwitches(
        check_baseline=True, intolerant_tests="/p/x.json",
        fail_on_red_baseline=True))
    assert all(k not in os.environ for k in sentinel_keys)
    rs.set_active_switches(None)
    assert all(k not in os.environ for k in sentinel_keys)
