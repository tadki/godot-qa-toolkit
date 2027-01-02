"""SEE-1769 §SPEC-010：mutation dry-run 的 `stage_timings` 覆盖
runtime-mapping selection 成本并披露 map 规模；dry-run 零 GUT 不变。

判据（J-010）：
- `summary.stage_timings.selection` 在场并计入
  `stage_reconciliation` 归因和（`unexplained_s` 不再吞掉 selection）；
- summary 披露 map 规模（至少 map 字节数或文件数）与选面命中的测试脚本数；
- dry-run 的 baseline/per_mutant 为 0、零引擎拉起；既有 dry-run 行为不变。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_status as ms

import json
from pathlib import Path

from tests.unit.attribution_fixtures import write_map
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

TARGET_SRC = (
    "func add(a, b):\n"
    "\treturn a + b\n"
    "\n"
    "func sub(a, b):\n"
    "\treturn a - b\n"
)


class _FakeStageTime:
    """Deterministic stand-in for `stagetiming.time`：阶段耗时只在接缝
    包装器调用 advance 时增长——计时断言不再依赖真实 sleep（C13）。"""

    def __init__(self) -> None:
        self._now = 1000.0

    def monotonic(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


def _patch_fake_stage_time(monkeypatch) -> _FakeStageTime:
    from godot_qa_toolkit import stagetiming

    fake = _FakeStageTime()
    monkeypatch.setattr(stagetiming, "time", fake)
    return fake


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

    fake_time = _patch_fake_stage_time(monkeypatch)
    real_site_granularity = planner.site_granularity

    def _slow_selection(*args, **kwargs):
        fake_time.advance(0.12)
        return real_site_granularity(*args, **kwargs)

    monkeypatch.setattr(planner, "site_granularity", _slow_selection)

    def _no_gut(*args, **kwargs):
        raise AssertionError("dry-run must not launch GUT")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(_no_gut))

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


def test_dry_run_planning_covers_map_preview(
        tmp_path: Path, monkeypatch, capsys) -> None:
    """①f（§SPEC-010 QA 返修）：dry-run 的 plan 组装计入 planning——映射
    预览（真实大地图上即 `load_map` 装载）不得留成 `unexplained_s`；
    零 GUT 不变。①g 后 static_plan 全 run 恰一次（plan 门计算、per-file
    复用，见 test_dry_run_static_plan_computed_once_reused_in_planning）。"""
    from godot_qa_toolkit import cli
    from godot_qa_toolkit.mutation import planner, runner as mrunner
    from godot_qa_toolkit.mutation import truth_select

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    project = tmp_path / "proj"
    (project / "tests" / "unit").mkdir(parents=True)
    (project / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok():\n\tpass\n", encoding="utf-8")
    target = project / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    write_map(project, {"calc.gd": ["test_hit.gd::test_ok"]})

    fake_time = _patch_fake_stage_time(monkeypatch)
    real_preview = ms.map_preview_state

    def _slow_preview(*args, **kwargs):
        fake_time.advance(0.09)
        return real_preview(*args, **kwargs)

    monkeypatch.setattr(ms, "map_preview_state", _slow_preview)

    real_site_granularity = planner.site_granularity

    def _advancing_selection(*args, **kwargs):
        fake_time.advance(0.05)
        return real_site_granularity(*args, **kwargs)

    monkeypatch.setattr(planner, "site_granularity", _advancing_selection)

    def _no_gut(*args, **kwargs):
        raise AssertionError("dry-run must not launch GUT")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(_no_gut))

    rc = cli.main(["mutation", str(target), "--project-root", str(project),
                   "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0, (rc, captured.err)
    doc = json.loads(captured.out)
    s = doc["summary"]
    planning_s = s["stage_timings"].get("planning", 0.0)
    # 映射预览注入延迟必须落在 planning 键内
    assert planning_s >= 0.08, s["stage_timings"]
    rec = s["stage_reconciliation"]
    assert rec["unexplained_s"] <= 0.5, rec
    assert s["stage_timings"]["baseline"] == 0.0
    assert s["stage_timings"]["per_mutant"] == 0.0
    assert s["stage_timings"]["selection"] > 0.0


def test_dry_run_static_plan_computed_once_reused_in_planning(
        tmp_path: Path, monkeypatch, capsys) -> None:
    """①g（§SPEC-010 QA 二次归因）：dry-run 的 static_plan 全 run 恰一次
    （plan 门计算、per-file planning 复用同一对象）；复用不改变 plan
    内容。"""
    from godot_qa_toolkit import cli
    from godot_qa_toolkit.mutation import plancheck, runner as mrunner

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    project = tmp_path / "proj"
    (project / "tests" / "unit").mkdir(parents=True)
    (project / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok():\n\tpass\n", encoding="utf-8")
    target = project / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    write_map(project, {"calc.gd": ["test_hit.gd::test_ok"]})

    real_static_plan = plancheck.static_plan
    calls = []
    plan_obj = {}

    def _counting_static_plan(*args, **kwargs):
        result = real_static_plan(*args, **kwargs)
        calls.append(args)
        plan_obj["value"] = result
        return result

    monkeypatch.setattr(plancheck, "static_plan", _counting_static_plan)

    def _no_gut(*args, **kwargs):
        raise AssertionError("dry-run must not launch GUT")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(_no_gut))

    rc = cli.main(["mutation", str(target), "--project-root", str(project),
                   "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0, (rc, captured.err)
    assert len(calls) == 1, calls
    doc = json.loads(captured.out)
    # summary.plan 即门计算的那一份（复用不改变内容）
    s = doc["summary"]
    assert s["plan"]["problems"] == plan_obj["value"]["problems"]
    assert s["plan"]["estimated_costs"] == \
        plan_obj["value"]["estimated_costs"]
    assert s["stage_timings"]["baseline"] == 0.0
    assert s["stage_timings"]["per_mutant"] == 0.0


def test_dry_run_resolve_selection_in_selection_stage(
        tmp_path: Path, monkeypatch, capsys) -> None:
    """①g（§SPEC-010 QA 二次归因）：runtime-mapping 选面本体
    （resolve_selection，大地图装载 + 过滤）计入单元级 selection——
    test_scan 是父层编排阶段（单元恒 0）。"""
    from godot_qa_toolkit import cli
    from godot_qa_toolkit.mutation import runner as mrunner
    from godot_qa_toolkit.mutation import truth_select

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    project = tmp_path / "proj"
    (project / "tests" / "unit").mkdir(parents=True)
    (project / "tests" / "unit" / "test_hit.gd").write_text(
        "extends GutTest\nfunc test_ok():\n\tpass\n", encoding="utf-8")
    target = project / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    write_map(project, {"calc.gd": ["test_hit.gd::test_ok"]})

    fake_time = _patch_fake_stage_time(monkeypatch)
    real_resolve = truth_select.resolve_selection

    def _slow_resolve(*args, **kwargs):
        fake_time.advance(0.09)
        return real_resolve(*args, **kwargs)

    monkeypatch.setattr(truth_select, "resolve_selection", _slow_resolve)

    def _no_gut(*args, **kwargs):
        raise AssertionError("dry-run must not launch GUT")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(_no_gut))

    rc = cli.main(["mutation", str(target), "--project-root", str(project),
                   "--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0, (rc, captured.err)
    doc = json.loads(captured.out)
    s = doc["summary"]
    assert s["stage_timings"]["test_scan"] == 0.0, s["stage_timings"]
    assert s["stage_timings"]["selection"] >= 0.08, s["stage_timings"]
    rec = s["stage_reconciliation"]
    assert rec["unexplained_s"] <= 0.5, rec
    assert s["stage_timings"]["baseline"] == 0.0
    assert s["stage_timings"]["per_mutant"] == 0.0
