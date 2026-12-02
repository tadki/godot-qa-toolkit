"""SEE-1667 §SPEC-007（B-BUG-013）：risk 地图宇宙外目标具名失败。

crap.md 语义：`target_not_in_map_universe` + 重建指引，先于任何 GUT
（不烧插桩臂）；越界文件不进 warm-up、零 GUT 腿。修前经
CoverageMappingError → run_error → tool_chain_gap 静默 ok=true（B-056）。
--skip-measure 与 mode=off 不走预检；宇宙内目标照常进入 warm-up 与
车道（对照 B-052b 形态不变）。
"""

from __future__ import annotations

import json

import pytest

from godot_qa_toolkit.cli import main as cli_main


def _fixture(tmp_path, monkeypatch, bound=("src/a.gd",)):
    """scope 宇宙 = src/ 全目录；预存映射只绑 bound。测量链 boom——
    预检必须在任何 GUT/车道之前拦下。"""
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from attribution_fixtures import write_map

    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    for name in ("a.gd", "other.gd"):
        (root / "src" / name).write_text("extends RefCounted\n",
                                         encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
        encoding="utf-8")
    write_map(root, {b: [] for b in bound})

    def _boom(*_a, **_k):
        raise AssertionError("lanes/warm-up must not run after the "
                             "universe precheck")

    monkeypatch.setattr("godot_qa_toolkit.cli._measure_risk_map_warmup",
                        _boom)
    return root


def test_outside_universe_named_failure_before_any_gut(tmp_path, monkeypatch,
                                                       capsys):
    root = _fixture(tmp_path, monkeypatch)
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["reason"] == "target_not_in_map_universe"
    assert doc["summary"]["targets_outside_universe"] == ["src/other.gd"]
    assert "map-update" in doc["summary"]["suggested_action"]
    assert not (tmp_path / "r.json").exists(), "no report before lanes"
    assert "target_not_in_map_universe" in captured.err, \
        "stderr must disclose"


def test_virgin_no_map_uses_scope_universe(tmp_path, monkeypatch, capsys):
    root = tmp_path / "proj2"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                       encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.gd").write_text("extends GutTest\n",
                                              encoding="utf-8")
    (root / ".gqt-scope.json").write_text(json.dumps(
        {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
        encoding="utf-8")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")

    def _boom(*_a, **_k):
        raise AssertionError("map build must not start for an "
                             "out-of-universe target")

    monkeypatch.setattr("godot_qa_toolkit.cli._measure_risk_map_warmup",
                        _boom)
    rc = cli_main(["measure", "risk", "tests/test_x.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert doc["summary"]["reason"] == "target_not_in_map_universe"


def test_in_universe_target_passes_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    warmed = []
    monkeypatch.setattr(
        "godot_qa_toolkit.cli._measure_risk_map_warmup",
        lambda *a, **k: warmed.append(a))
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/a.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
    assert warmed, "in-universe target must reach the warm-up"


def test_skip_measure_bypasses_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root), "--skip-measure",
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
    assert (tmp_path / "r.json").is_file()


def test_mode_off_bypasses_precheck(tmp_path, monkeypatch, capsys):
    root = _fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "off")
    monkeypatch.setattr("godot_qa_toolkit.cli._measure_risk_map_warmup",
                        lambda *a, **k: None)
    monkeypatch.setattr(
        "godot_qa_toolkit.risk.shadow.run_shadow_from_paths",
        lambda **k: {"ranking": {"top": []}, "records": [],
                     "unknown": {"share": 0.0},
                     "confidence": {"sample_files": 0, "negative_files": 0},
                     "negatives": [], "files": []})
    rc = cli_main(["measure", "risk", "src/other.gd",
                   "--project-root", str(root),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
