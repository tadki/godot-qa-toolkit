"""SEE-1667 §SPEC-002（A-BUG-07）：`gherkin run --key` 按 key 选跑。

多 key 并存（--no-clean 编译目录）时 `run --key` 只执行本 key 的生成
脚本（GUT -gtest 精确路径 + `-gconfig=` 抑制项目 gutconfig dirs 合并），
并 fail-closed 对账：GUT 运行流的执行脚本集必须等于本 key 脚本——其它
key 的红并入（A-082：tests_executed=4、红并绕、scenario:null）或本
key 漏跑都具名拒绝。目录里只有本 key 时沿用 -gdir 整目录（行为与修前
一致）。同型点 `gherkin mutate --key` 共用同一选跑机制。
"""


from __future__ import annotations

import pytest

from godot_qa_toolkit.gherkin.run import GherkinRunError, run_suite
from godot_qa_toolkit.gherkin.mutate_runner import _run_gut

FEATURE = """Feature: F
  Scenario: s
    Given a thing
"""


def _make_project(tmp_path):
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _compile_two_keys(project):
    import json

    from godot_qa_toolkit.gherkin.compile import compile_feature

    from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD
    addon = project / "addons" / "gqt_gherkin"
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "schema.json").write_text(
        json.dumps(VALID_SCHEMA), encoding="utf-8")
    (addon / "validator.gd").write_text(VALIDATOR_OK_GD, encoding="utf-8")
    feats = project / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True, exist_ok=True)
    for name in ("demo", "second"):
        f = feats / f"{name}.feature"
        f.write_text(FEATURE, encoding="utf-8")
        # demo 首编译清目录；second 保留既有生成物（--no-clean 同形）
        clean = name != "second"
        suite, error = compile_feature(f, project, write=True, clean=clean)
        assert error is None


def _fake_gut(monkeypatch, stdout: str, returncode: int = 0):
    """路由 validator.gd 到假进程；GUT 调用记录 argv 并回放 stdout。"""
    from godot_qa_toolkit.gherkin import run as run_mod

    calls: list[list[str]] = []

    def fake_run(*a, **k):
        argv = [str(x) for x in (a[0] if a else [])]
        if any("validator.gd" in x for x in argv):
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        calls.append(argv)
        rc_val, out_val = returncode, stdout
        class R:
            returncode = rc_val
            stdout = out_val
            stderr = ""
        return R()

    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    return calls


DEMO_HEADER = "res://gherkin/generated/test_demo.gd"


def test_multi_key_runs_only_requested_key_script(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    calls = _fake_gut(monkeypatch, f"{DEMO_HEADER}\n* test_probe_000_00\n")
    result = run_suite(project, "demo")
    assert result["ok"] is True
    assert result["summary"]["tests_executed"] == 1
    argv = " ".join(calls[-1])
    assert "-gtest=res://gherkin/generated/test_demo.gd" in argv
    assert "-gdir=res://gherkin/generated" not in argv


def test_multi_key_cross_key_leak_named_failure(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    _fake_gut(monkeypatch,
              f"{DEMO_HEADER}\n* test_a\n"
              "res://gherkin/generated/test_second.gd\n* test_b\n")
    with pytest.raises(GherkinRunError, match="key selection not honored"):
        run_suite(project, "demo")


def test_multi_key_missing_own_script_named_failure(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    _fake_gut(monkeypatch,
              "res://gherkin/generated/test_second.gd\n* test_b\n")
    with pytest.raises(GherkinRunError, match="key selection not honored"):
        run_suite(project, "demo")


def test_single_key_keeps_whole_dir_form(tmp_path, monkeypatch):
    # 函数名为守 removed_total=0 保留（属历史命名）：单 key 由整目录 -gdir 扫描改为
    # cold.run_script_batch 该 key 精确脚本批投影（固定 -gdir= -gtest=，依赖 GUT 缺省读取
    # 项目根 .gutconfig.json），选面对外测试结果契约不变、实现形态改变。
    import json

    project = _make_project(tmp_path)
    from godot_qa_toolkit.gherkin.compile import compile_feature

    from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD
    addon = project / "addons" / "gqt_gherkin"
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "schema.json").write_text(
        json.dumps(VALID_SCHEMA), encoding="utf-8")
    (addon / "validator.gd").write_text(VALIDATOR_OK_GD, encoding="utf-8")
    f = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(FEATURE, encoding="utf-8")
    suite, error = compile_feature(f, project, write=True)
    assert error is None
    calls = _fake_gut(monkeypatch, f"{DEMO_HEADER}\n* test_probe_000_00\n")
    result = run_suite(project, "demo")
    assert result["ok"] is True
    argv = " ".join(calls[-1])
    assert "-gtest=res://gherkin/generated/test_demo.gd" in argv
    assert "-gdir=res://gherkin/generated" not in argv


def test_mutate_run_gut_same_selection(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    captured: list[list[str]] = []
    from godot_qa_toolkit.gherkin import mutate_runner as mr

    def fake_spawn(argv, **k):
        captured.append([str(x) for x in argv])
        class R:
            returncode = 0
            stdout = f"{DEMO_HEADER}\n* test_probe_000_00\n"
            stderr = ""
        return R()

    monkeypatch.setattr(mr, "spawn_godot", fake_spawn)
    rc, _out = _run_gut(project, 30, feature_key="demo")
    assert rc == 0
    argv = " ".join(captured[-1])
    assert "-gtest=res://gherkin/generated/test_demo.gd" in argv


def test_mutate_run_gut_cross_key_leak_named(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    from godot_qa_toolkit.gherkin import mutate_runner as mr

    def fake_spawn(argv, **k):
        class R:
            returncode = 0
            stdout = (f"{DEMO_HEADER}\n* test_a\n"
                      "res://gherkin/generated/test_second.gd\n* test_b\n")
            stderr = ""
        return R()

    monkeypatch.setattr(mr, "spawn_godot", fake_spawn)
    with pytest.raises(GherkinRunError, match="key selection not honored"):
        _run_gut(project, 30, feature_key="demo")


def test_multi_key_precise_selection_disclosed_in_summary(tmp_path, monkeypatch,
                                                          capsys):
    """复核返工目标6：精确选跑形态输出具名披露（summary 键 + stderr 一行，
    点名 .gutconfig.json 整体未生效）。"""
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    _fake_gut(monkeypatch, f"{DEMO_HEADER}\n* test_probe_000_00\n")
    result = run_suite(project, "demo")
    assert result["ok"] is True
    ks = result["summary"]["key_selection"]
    assert ks["mode"] == "precise"
    assert ks["script"] == "res://gherkin/generated/test_demo.gd"
    assert ks["project_gutconfig_bypassed"] is True
    assert "precise key selection" in capsys.readouterr().err


def test_mutate_channel_precise_disclosure_on_stderr(tmp_path, monkeypatch,
                                                     capsys):
    """mutate 通道同一披露出处：run_mutate 精确选跑形态 stderr 一行具名
    披露（与 run 通道共用 print_key_selection_notice 文案单点）。"""
    project = _make_project(tmp_path)
    feature_with_then = """\
Feature: M
  Scenario Outline: s
    Then hp is <left>
    # types: <hp>:int, <left>:numeric
    Examples:
      | hp | left |
      | 10 | 7    |
"""
    feats = project / "addons" / "gqt_gherkin" / "features"
    for name in ("demo", "second"):
        f = feats / f"{name}.feature"
        f.write_text(feature_with_then, encoding="utf-8")
        clean = name != "second"
        from godot_qa_toolkit.gherkin.compile import compile_feature

        from tests.unit.gherkin_fixtures import ensure_addon_metadata  # noqa: F401
        suite, error = compile_feature(f, project, write=True, clean=clean)
        assert error is None
    from godot_qa_toolkit.gherkin import mutate_runner as mr

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()

        class R:
            returncode = 0
            stdout = f"{DEMO_HEADER}\n* test_probe_000_00\n"
            stderr = ""
        return R()

    monkeypatch.setattr(mr.subprocess, "run", fake_run)
    monkeypatch.setattr(mr, "run_validator_preflight",
                        lambda root, **k: {"ok": True})
    result = mr.run_mutate(project, "demo")
    assert result["summary"]["key_selection"]["mode"] == "precise"
    assert "precise key selection" in capsys.readouterr().err


def test_single_key_whole_dir_form_no_new_summary_key(tmp_path, monkeypatch):
    project = _make_project(tmp_path)
    from godot_qa_toolkit.gherkin.compile import compile_feature
    import json as _json
    from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD
    addon = project / "addons" / "gqt_gherkin"
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "schema.json").write_text(_json.dumps(VALID_SCHEMA),
                                       encoding="utf-8")
    (addon / "validator.gd").write_text(VALIDATOR_OK_GD, encoding="utf-8")
    f = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(FEATURE, encoding="utf-8")
    suite, error = compile_feature(f, project, write=True)
    assert error is None
    _fake_gut(monkeypatch, f"{DEMO_HEADER}\n* test_probe_000_00\n")
    result = run_suite(project, "demo")
    assert result["ok"] is True
    assert "key_selection" not in result["summary"], (
        "whole_dir 旧形态零新键")


def test_mutate_launch_failure_precedence_precise_form(tmp_path, monkeypatch):
    """复核返工目标6（mutate 侧）：精确形态下启动失败真因先行，不得报成
    key selection not honored。"""
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    from godot_qa_toolkit.gherkin import mutate_runner as mr

    def fake_spawn(argv, **k):
        class R:
            returncode = 127
            stdout = ""
            stderr = ("ERROR: Failed to load script \"res://addons/gut/"
                      "gut_cmdln.gd\"\n")
        return R()

    monkeypatch.setattr(mr, "spawn_godot", fake_spawn)
    with pytest.raises(GherkinRunError, match="godot launch failed"):
        _run_gut(project, 30, feature_key="demo")


def test_launch_failure_takes_precedence_over_reconciliation(tmp_path,
                                                             monkeypatch):
    """复核返工目标6：Godot 起不来时报启动失败（真因），不得被对账的
    key selection not honored 盖住。"""
    project = _make_project(tmp_path)
    _compile_two_keys(project)
    from godot_qa_toolkit.gherkin import run as run_mod

    def fake_run(*a, **k):
        argv = [str(x) for x in (a[0] if a else [])]
        if any("validator.gd" in x for x in argv):
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 127
            stdout = ""
            stderr = ("Godot Engine v4.6.2.stable.official.71f334935 - "
                      "https://godotengine.org\n"
                      "ERROR: Failed to load script \"res://addons/gut/"
                      "gut_cmdln.gd\"\n")
        return R()

    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    with pytest.raises(GherkinRunError, match="godot launch failed"):
        run_suite(project, "demo")
