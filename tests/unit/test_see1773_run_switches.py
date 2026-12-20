"""SEE-1773 A3：CLI 旗标开关的会话上下文通道（run_switches）行为钉。

旧通道是入口层写 ``os.environ``、域消费点直读环境变量（SEE-1768 A3）；
结构化后旗标经 :class:`godot_qa_toolkit.run_switches.RunSwitches` 会话槽
直达消费点，None 字段回退读环境变量（用户 shell 设置与测试注入的用户
配置面保留）。删掉任一消费点的会话槽优先读取、或删掉 dispatch 的
set/finally reset 注入，本文件对应用例即红。
"""

import json
import os

import pytest

from godot_qa_toolkit import run_switches as rs
from godot_qa_toolkit.cli import main as cli_main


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


# ─────────── cmd_mutation 级三开关注入守护（返修4） ───────────

def _toy_repo(tmp_path):
    """建图腿驱动的最小玩具仓（与 test_see1667_intolerant_wiring_u2 同
    形态独立副本——S4 禁测试互 import）。"""
    import subprocess

    root = tmp_path / "toy"
    root.mkdir()
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\n\nconfig/name="toy"\n',
        encoding="utf-8")
    (root / "calc.gd").write_text(
        "extends RefCounted\n\n\nfunc add(a: int, b: int) -> int:\n"
        "\treturn a + b\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}), encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_add() -> void:\n\tassert_eq(1, 1)\n",
        encoding="utf-8")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n", encoding="utf-8")
    from gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    for argv in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@l",
                  "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *argv], check=True,
                       capture_output=True)
    return root


def test_cmd_mutation_injects_all_three_switches(tmp_path, monkeypatch,
                                                 capsys):
    """cmd_mutation 级三开关注入钉（返修4，Atlas 发现 4）：
    --check-baseline / --fail-on-red-baseline / --intolerant-tests 三旗标
    全部经会话槽到达建图腿消费点。摘除 cmd_mutation 注入体的任一字段，
    本例即红——首版迁移钉只护 intolerant_tests，实测摘除
    check_baseline/fail_on_red_baseline 注入无任何测试红（见交付评论），
    本例补齐守护面。"""
    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    from godot_qa_toolkit import projectroot as pr_mod
    from godot_qa_toolkit import run_switches as rs

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda root, **kw: None)
    captured: dict = {}

    def fake_run_measurement(root, targets, recipe, **kw):
        captured["check"] = rs.session_check_baseline()
        captured["fail_on_red"] = rs.session_fail_on_red_baseline()
        captured["intolerant"] = rs.session_intolerant_tests()
        return None

    monkeypatch.setattr(orch_mod, "run_measurement", fake_run_measurement)
    monkeypatch.setattr(
        "godot_qa_toolkit.cli_preflight._apply_godot_bin_or_contract",
        lambda *a, **k: None)
    root = _toy_repo(tmp_path)
    draft = tmp_path / "decl.json"
    draft.write_text('{"tests": [{"name": "t", "reason": "r"}]}',
                     encoding="utf-8")
    rc = cli_main(["mutation", "calc.gd", "--jobs", "1", "--auto-prepare",
                   "--project-root", str(root), "--check-baseline",
                   "--fail-on-red-baseline", "--intolerant-tests",
                   str(draft), "--budget", "5", "--timeout", "60"])
    assert captured == {"check": True, "fail_on_red": True,
                        "intolerant": str(draft)}, (
            "cmd_mutation 必须把三个旗标全部注入会话槽（任一注入摘除即红）")
    assert rc != 0
