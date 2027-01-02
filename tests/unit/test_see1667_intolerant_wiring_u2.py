"""SEE-1667 编码第四批 U2（§SPEC-016(1)）：入口接线三形态常驻钉。

删掉 cmd_mutation 入口设置 `GQT_MEASUREMENT_INTOLERANT_TESTS` 的两行，
本文件三例即红——这正是并入项最初的缺陷形态（旗标到不了消费点）。

三形态各经 cli.main 驱动到建图腿（map 缺失 → 自动建图 → 消费点
`amb._intolerant_tests_config()` 读 env → `run_measurement`
收到非 None 的 `intolerant_config`）：默认编排、`--jobs 1`、卡尺串行
`--tests`。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info

import pytest

from godot_qa_toolkit.attrmap import map_build as amb

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit import cli_preflight


def _toy_repo(tmp_path):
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
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    import subprocess

    for argv in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@l",
                  "commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *argv], check=True,
                       capture_output=True)
    return root


def _draft(tmp_path):
    p = tmp_path / "draft.json"
    p.write_text(json.dumps({
        "tests": [{"name": "test_add", "script": "res://calc.gd",
                   "reason": "confirmed intolerance"}],
        "coverage_limitations": [],
    }), encoding="utf-8")
    return p


def _drive_build_leg(tmp_path, monkeypatch, capsys, extra):
    """驱动 cli.main 到自动建图腿：map 缺失 → auto build → 捕获
    run_measurement 收到的 intolerant_config。返回 (captured, doc, rc)。"""
    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    from godot_qa_toolkit import projectroot as pr_mod

    # conftest autouse 把 map mode 钉成 off（单元面缺省）；本钉要驱动到
    # 建图腿，改回 auto。
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda root, **kw: None)
    captured: dict = {}

    def fake_run_measurement(root, targets, recipe, **kw):
        captured["intolerant_config"] = kw.get("intolerant_config")
        return None  # 应出产物未落盘 → 具名失败（消费点断言已成立）

    monkeypatch.setattr(orch_mod, "run_measurement", fake_run_measurement)
    from tests.support.ledger_seed import bridge_warm_to_legacy_refresh
    bridge_warm_to_legacy_refresh(monkeypatch)
    monkeypatch.setattr("godot_qa_toolkit.cli_preflight._apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    root = _toy_repo(tmp_path)
    draft = _draft(tmp_path)
    argv = ["mutation", "calc.gd", "--project-root", str(root),
            "--intolerant-tests", str(draft), "--budget", "5",
            "--timeout", "60"] + extra
    rc = cli_main(argv)
    doc = json.loads(capsys.readouterr().out)
    return captured, doc, rc


@pytest.mark.parametrize("extra,form", [
    (["--auto-prepare"], "default orchestration"),
    (["--auto-prepare", "--jobs", "1"], "jobs 1"),
    (["--auto-prepare", "--tests", "res://tests/test_calc.gd"],
     "caliper serial --tests"),
])
def test_flag_reaches_build_leg_consumption(tmp_path, monkeypatch, capsys,
                                            extra, form):
    captured, doc, rc = _drive_build_leg(tmp_path, monkeypatch, capsys,
                                         extra)
    assert captured.get("intolerant_config") is not None, (
        f"{form}: declaration must reach the map-build leg consumption "
        "point (intolerant_config kwarg)")
    assert captured["intolerant_config"]["tests"][0]["name"] == "test_add"
    assert rc != 0 and doc["ok"] is False  # 产物未落盘的具名失败照常


def test_wiring_breaks_without_entry_switch(tmp_path, monkeypatch, capsys):
    """变异核验对照（SEE-1773 A3 迁移：开关经 run_switches 会话槽，不再
    写 os.environ）；本例断言 `_intolerant_tests_config` 读到入口注入的
    会话槽（删 cmd_mutation 的槽注入即红），且进程环境全程零接触。"""
    import os

    import godot_qa_toolkit.measurement.orchestrator as orch_mod
    from godot_qa_toolkit import projectroot as pr_mod
    from godot_qa_toolkit import run_switches as rs

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda root, **kw: None)
    seen: dict = {}

    def fake_run_measurement(root, targets, recipe, **kw):
        seen["switches_at_consumption"] = rs.get_active_switches()
        seen["intolerant_config"] = kw.get("intolerant_config")
        return None

    monkeypatch.setattr(orch_mod, "run_measurement", fake_run_measurement)
    from tests.support.ledger_seed import bridge_warm_to_legacy_refresh
    bridge_warm_to_legacy_refresh(monkeypatch)
    monkeypatch.setattr("godot_qa_toolkit.cli_preflight._apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    root = _toy_repo(tmp_path)
    draft = _draft(tmp_path)
    cli_main(["mutation", "calc.gd", "--jobs", "1", "--auto-prepare",
              "--project-root", str(root),
              "--intolerant-tests", str(draft), "--budget", "5",
              "--timeout", "60"])
    switches = seen["switches_at_consumption"]
    assert switches is not None and switches.intolerant_tests == str(draft)
    assert seen["intolerant_config"] is not None
    # 命令全程零 env 写：消费点与命令出口后该键都不在进程环境。
    assert "GQT_MEASUREMENT_INTOLERANT_TESTS" not in os.environ
    assert rs.get_active_switches() is None
