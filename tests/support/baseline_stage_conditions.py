"""阶段二基线类测试的外部条件辅助（只造文件系统/env/腿替身条件，不补丁任何 src 符号）。"""

from __future__ import annotations

from pathlib import Path

from tests.support.gut_leg_fake import make_leg_result

GUT_GREEN_OUT = "res://tests/unit/test_x.gd\n* test_a\n\t[Passed]\nRun Summary\n"
GUT_RED_OUT = "res://tests/unit/test_x.gd\n* test_a\n[Failed] test_a\nRun Summary\n"


def set_map_source(monkeypatch, source: str) -> None:
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", source)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")


def write_fresh_map_project(tmp_path: Path):
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project, _write_map

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    _write_map(proj, doc)
    return proj, proj / "prod.gd"


def install_lazy_probe_leg(monkeypatch, red: bool, calls: list | None = None) -> list:
    """在 cold.run_once 上装懒基线探测腿：返回带 stdout 运行流的 GUT 结果，并记录请求。"""
    seen = calls if calls is not None else []
    out = GUT_RED_OUT if red else GUT_GREEN_OUT

    def _leg(req):
        seen.append(req)
        return make_leg_result(1 if red else 0, out, stdout=out,
                               status="failed" if red else "passed")

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    return seen
