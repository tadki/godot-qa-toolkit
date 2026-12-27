"""SEE-1691 §SPEC-005 — risk 非生产目标入口范围门回归钉。

D002 定案（Owner 2026-12-03）：`addons/gqt_gherkin/` 是验收规格与测试
适配层，不进入生产 CRAP；`measure risk` 对非生产目标在任何 GUT、插桩、
warm-up 之前以 exit 1 + `target_not_in_map_universe` 具名失败并列出
`targets_non_production`，不写测量报告；生产目标对照正常；`--skip-measure`
与 map-off 旁路语义不变。

既有实现由 SEE-1667（`93caad4`）合入（cli._risk_universe_precheck，
B-BUG-013）；SEE-1667 自带判据在 tests/unit/test_see1667_risk_universe_gate.py
（tests/ 目标形态）。本位补 SEE-1683 事故的具名回归钉：事故实靶
`addons/gqt_gherkin/*.gd`（无项目配置时按 classify 通用默认排除）与
`.gqt-scope.json` exclude `addons/`（KOL 实际配置形态）两路；本文件
零产品代码改动（既有实现已满足，不重复实现）。
"""


from __future__ import annotations

import json

import pytest

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit import cli_measure_risk


def _boom_warmup(monkeypatch):
    """warm-up 哨兵：范围门必须先于任何 GUT / 插桩 / warm-up 拦下。"""

    def _boom(*_a, **_k):
        raise AssertionError("lanes/warm-up must not run after the "
                             "universe precheck")

    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        _boom)


def _virgin_project(tmp_path) -> object:
    """无 .gqt-scope.json 的工程：classify 通用默认把 addons/gqt_gherkin
    排除出生产宇宙（GQT 自身插件面不算生产）。"""
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "src" / "game.gd").write_text("extends RefCounted\n",
                                          encoding="utf-8")
    addon = root / "addons" / "gqt_gherkin"
    addon.mkdir(parents=True)
    (addon / "harness.gd").write_text("extends RefCounted\n",
                                      encoding="utf-8")
    return root


def test_gqt_gherkin_addon_target_named_failure_before_any_gut(
        tmp_path, monkeypatch, capsys):
    """SEE-1683 事故实靶：addons/gqt_gherkin/harness.gd 在 virgin 工程
    （无项目配置，通用默认排除）上必须具名失败——exit 1、
    target_not_in_map_universe、targets_non_production 在场、零报告、
    warm-up 不启动、stderr 披露。"""
    root = _virgin_project(tmp_path)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    _boom_warmup(monkeypatch)
    rc = cli_main(["measure", "risk", "addons/gqt_gherkin/harness.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_outside_universe"] == \
        ["addons/gqt_gherkin/harness.gd"]
    assert doc["summary"]["targets_non_production"] == \
        ["addons/gqt_gherkin/harness.gd"]
    assert not (tmp_path / "r.json").exists(), "no report before lanes"
    assert "target_not_in_map_universe" in captured.err, \
        "stderr must disclose"


def test_scope_config_excluding_addons_pins_addon_non_production(
        tmp_path, monkeypatch, capsys):
    """KOL 实际配置形态：.gqt-scope.json include src + exclude addons/
    （带 reason）——addon 目标同样具名失败并列 targets_non_production。"""
    root = _virgin_project(tmp_path)
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {
            "include": [{"kind": "dir", "value": "src"}],
            "exclude": [{"kind": "dir", "value": "addons",
                         "reason": "不属于 KOL 游戏生产代码"}],
        }}), encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    _boom_warmup(monkeypatch)
    rc = cli_main(["measure", "risk", "addons/gqt_gherkin/harness.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_non_production"] == \
        ["addons/gqt_gherkin/harness.gd"]
    assert not (tmp_path / "r.json").exists()


def test_production_target_in_same_tree_passes_precheck(
        tmp_path, monkeypatch, capsys):
    """对照：同树生产目标通过预检、进入 warm-up（范围门不误伤生产面）。"""
    root = _virgin_project(tmp_path)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    warmed = []
    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        lambda *a, **k: warmed.append(a))
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/game.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0 and doc["ok"] is True
    assert warmed, "in-universe target must reach the warm-up"


def test_mixed_targets_fail_before_gut_listing_addon_only(
        tmp_path, monkeypatch, capsys):
    """混合目标（生产 + addon）：整条命令在起 GUT 前具名失败，越界面只
    列 addon；生产目标不进 targets_non_production。"""
    root = _virgin_project(tmp_path)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    _boom_warmup(monkeypatch)
    rc = cli_main(["measure", "risk", "src/game.gd",
                   "addons/gqt_gherkin/harness.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_outside_universe"] == \
        ["addons/gqt_gherkin/harness.gd"]
    assert doc["summary"]["targets_non_production"] == \
        ["addons/gqt_gherkin/harness.gd"]
    assert "target_not_in_map_universe" in captured.err
    assert not (tmp_path / "r.json").exists()


def test_skip_measure_and_map_off_bypass_precheck(tmp_path, monkeypatch,
                                                  capsys):
    """既有旁路语义不变：--skip-measure 与 map=off 不走预检（对照 SEE-1667
    判据在本位不回归）。"""
    root = _virgin_project(tmp_path)
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "addons/gqt_gherkin/harness.gd",
                   "--project-root", str(root), "--skip-measure",
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0 and doc["ok"] is True
    assert (tmp_path / "r.json").is_file()

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "off")
    monkeypatch.setattr("godot_qa_toolkit.cli_measure_risk._measure_risk_map_warmup",
                        lambda *a, **k: None)
    rc = cli_main(["measure", "risk", "addons/gqt_gherkin/harness.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r2.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0 and doc["ok"] is True
