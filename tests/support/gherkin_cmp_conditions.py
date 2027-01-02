"""gherkin 对照/阶段函数外部条件辅助：真实临时项目 + cold.run_once 对照腿替身。"""

from __future__ import annotations

from pathlib import Path

from tests.support.gut_leg_fake import make_leg_result

_GREEN = "res://tests/test_a.gd\n* test_a\n\t[Passed]\nRun Summary\n"
_RED = "res://tests/unit/test_x.gd\n* test_a\n[Failed] test_a\nRun Summary\n"
_NOEV = "Run Summary\n"


def make_cmp_project(tmp_path: Path, keys=("cmp",)) -> Path:
    """带真实 feature 源文件、gut_cmdln 与 harness 契约位的最小项目（零打桩可编译/预检/重放）。"""
    from tests.unit.map_contract_fixtures import _make_project

    proj = _make_project(tmp_path)
    gut = proj / "addons" / "gut"
    gut.mkdir(parents=True, exist_ok=True)
    (gut / "gut_cmdln.gd").write_text("# stub\n", encoding="utf-8")
    harness = proj / "addons" / "gqt_gherkin" / "harness.gd"
    harness.parent.mkdir(parents=True, exist_ok=True)
    harness.write_text("extends Node\n", encoding="utf-8")
    fdir = proj / "addons" / "gqt_gherkin" / "features"
    fdir.mkdir(parents=True, exist_ok=True)
    for k in keys:
        (fdir / f"{k}.feature").write_text(
            f"Feature: {k}\n  Scenario: s\n    Then hp is 1\n", encoding="utf-8")
    return proj


def install_cmp_leg(monkeypatch, kind: str, calls: list | None = None) -> list:
    """cold.run_once 对照腿：kind ∈ {green, red, no_evidence}，返回带 stdout 的运行流。"""
    seen = calls if calls is not None else []
    out = {"green": _GREEN, "red": _RED, "no_evidence": _NOEV}[kind]
    rc = {"green": 0, "red": 1, "no_evidence": 3}[kind]

    def _leg(req):
        seen.append(req)
        return make_leg_result(rc, out, stdout=out,
                               status="passed" if rc == 0 else "failed")

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    return seen
