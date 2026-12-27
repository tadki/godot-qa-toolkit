"""SEE-1667 编码第二批 S4（§SPEC-006 / D-002）：测量模式下没有任何合格
文件（eligible_files==0 且 negative_files>0）→ ok=false、exit 1、报告
仍落盘、stderr 同步；--skip-measure 静态干跑只披露、不改退出码。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main
from godot_qa_toolkit import cli_preflight


def _fixture(tmp_path, monkeypatch, eligible=0, negative=1):
    proj = tmp_path / "game"
    proj.mkdir()
    (proj / "project.godot").write_text("x", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "a.gd").write_text("extends RefCounted\nfunc f() -> int:\n"
                               "\treturn 1\n", encoding="utf-8")
    import godot_qa_toolkit.risk.shadow as shadow
    fake = {"ranking": {"top": []}, "records": [],
            "unknown": {"share": 0.0},
            "confidence": {"sample_files": eligible,
                           "negative_files": negative},
            "negatives": []}
    monkeypatch.setattr(shadow, "run_shadow_from_paths", lambda **k: fake)
    monkeypatch.setattr("godot_qa_toolkit.cli_preflight._apply_godot_bin_or_contract",
                        lambda *a, **k: None)
    return proj


def test_no_eligible_files_measurement_mode_named_failure(tmp_path,
                                                          monkeypatch,
                                                          capsys):
    proj = _fixture(tmp_path, monkeypatch)
    report = tmp_path / "risk.json"
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--report", str(report)])
    captured = capsys.readouterr()
    doc = json.loads(captured.out)
    assert rc == 1
    assert doc["ok"] is False
    assert doc["summary"]["reason"] == "no_eligible_files"
    assert doc["summary"]["eligible_files"] == 0
    assert doc["summary"]["negative_files"] == 1
    assert report.is_file(), "报告必须仍落盘供诊断"
    assert "no eligible files" in captured.err


def test_skip_measure_stays_ok_true(tmp_path, monkeypatch, capsys):
    proj = _fixture(tmp_path, monkeypatch)
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--skip-measure", "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True


def test_eligible_files_present_stays_ok_true(tmp_path, monkeypatch, capsys):
    proj = _fixture(tmp_path, monkeypatch, eligible=2, negative=1)
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True


def test_zero_negative_zero_eligible_stays_ok_true(tmp_path, monkeypatch,
                                                   capsys):
    proj = _fixture(tmp_path, monkeypatch, eligible=0, negative=0)
    rc = cli_main(["measure", "risk", "a.gd", "--project-root", str(proj),
                   "--report", str(tmp_path / "r.json")])
    doc = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert doc["ok"] is True
