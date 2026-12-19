"""SEE-1769 §SPEC-010：mutation dry-run 的 `stage_timings` 覆盖
runtime-mapping selection 成本并披露 map 规模；dry-run 零 GUT 不变。

判据（J-010）：
- `summary.stage_timings.selection` 在场并计入
  `stage_reconciliation` 归因和（`unexplained_s` 不再吞掉 selection）；
- summary 披露 map 规模（至少 map 字节数或文件数）与选面命中的测试脚本数；
- dry-run 的 baseline/per_mutant 为 0、零引擎拉起；既有 dry-run 行为不变。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from attribution_fixtures import write_map

TARGET_SRC = (
    "func add(a, b):\n"
    "\treturn a + b\n"
    "\n"
    "func sub(a, b):\n"
    "\treturn a - b\n"
)


def test_dry_run_reports_selection_stage_and_map_scale(
        tmp_path: Path, monkeypatch, capsys) -> None:
    from godot_qa_toolkit import cli
    from godot_qa_toolkit.mutation import planner, runner as mrunner

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    project = tmp_path / "proj"
    (project / "tests" / "unit").mkdir(parents=True)
    (project / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok():\n\tpass\n", encoding="utf-8")
    target = project / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    write_map(project, {"calc.gd": ["test_hit.gd::test_ok"]})

    real_site_granularity = planner.site_granularity

    def _slow_selection(*args, **kwargs):
        time.sleep(0.12)
        return real_site_granularity(*args, **kwargs)

    monkeypatch.setattr(planner, "site_granularity", _slow_selection)

    def _no_gut(*args, **kwargs):
        raise AssertionError("dry-run must not launch GUT")

    monkeypatch.setattr(mrunner, "_run_gut_on_project", _no_gut)

    rc = cli.main(["mutation", str(target), "--project-root", str(project),
                   "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0, (rc, captured.err)
    doc = json.loads(captured.out)
    s = doc["summary"]
    assert s["dry_run"] is True
    assert s["stage_timings"]["baseline"] == 0.0
    assert s["stage_timings"]["per_mutant"] == 0.0
    selection_s = s["stage_timings"].get("selection", 0.0)
    assert selection_s >= 0.1, s["stage_timings"]
    rec = s["stage_reconciliation"]
    assert rec["attributed_s"] >= selection_s - 0.01, rec
    assert rec["unexplained_s"] <= max(
        0.0, rec["wall_s"] - selection_s) + 0.02, rec
    scale = s.get("selection_scale") or {}
    assert scale.get("map_bytes", 0) > 0, scale
    assert scale.get("selected_test_scripts") == 1, scale
