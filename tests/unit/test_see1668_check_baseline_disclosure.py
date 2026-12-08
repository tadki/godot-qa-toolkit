"""SEE-1668 §SPEC-004（R-BUG-9）：`--check-baseline` 的披露位置统一。

R-039 起点（42cc467 复现）：新鲜图 dry-run 形态跑了恰好一次未插桩基线 GUT，
但 `baseline_health` 只嵌在 `summary.execution_plan_meta.static_preconditions`
下——help / runbook / contract 与 plan-only 形态写的文档位置是
`summary.static_preconditions.baseline_health`，照文档读就看不到。

判据：新鲜图形态在 `summary.static_preconditions.baseline_health` 披露；
既有嵌套键（`summary.execution_plan_meta.static_preconditions.baseline_health`）
不删不改语义；plan-only 形态不变；不带该旗标时仍是零基线运行（not_checked）。

自包含：快车道（基线健康探测打桩，不拉真引擎）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import pytest

from godot_qa_toolkit.mutation import runner as mrunner

SRC = ("func add(a, b):\n"
       "\treturn a + b\n"
       "\n"
       "func sub(a, b):\n"
       "\treturn a - b\n")


def _write_project(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(SRC)
    (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
    return proj, target


@pytest.fixture(autouse=True)
def _pin_cold(monkeypatch):
    from godot_qa_toolkit.mutation.identity import COLD_SCHEME
    from godot_qa_toolkit.mutation import worker_channel as wc
    monkeypatch.setattr(wc, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))
    monkeypatch.setattr(mrunner, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))


_FAKE_GREEN = {"status": "green", "count": 0, "face": "res://tests/",
               "wall_s": 1.25}
_FAKE_RED = {"status": "red", "count": 1, "top": ["s::t"], "face": "f",
             "wall_s": 2.0}


def _dry_run_with_baseline(tmp_path, monkeypatch, health) -> dict:
    """新鲜图 dry-run 形态（库级 run_mutation 直接进 _core_dry_run），
    基线健康探测打桩为给定 health。"""
    proj, target = _write_project(tmp_path)
    monkeypatch.setattr(mrunner, "_baseline_health_precondition",
                        lambda root, timeout_s: dict(health))
    monkeypatch.setenv("GQT_MUTATION_CHECK_BASELINE", "1")
    r = mrunner.run_mutation(str(target), str(proj), budget=5,
                             dry_run=True)
    return r


class TestFreshGraphDryRunDisclosure:
    def test_baseline_health_disclosed_at_documented_position(self, tmp_path,
                                                              monkeypatch):
        """R-039 判据：新鲜图形态在 summary.static_preconditions.baseline_health
        披露（文档所述位置）。"""
        r = _dry_run_with_baseline(tmp_path, monkeypatch, _FAKE_GREEN)
        s = r["summary"]
        assert s["static_preconditions"]["baseline_health"] == _FAKE_GREEN

    def test_existing_nested_key_unchanged(self, tmp_path, monkeypatch):
        """既有嵌套键不删不改语义：execution_plan_meta.static_preconditions
        下仍有同一 baseline_health。"""
        r = _dry_run_with_baseline(tmp_path, monkeypatch, _FAKE_GREEN)
        s = r["summary"]
        nested = s["execution_plan_meta"]["static_preconditions"]
        assert nested["baseline_health"] == _FAKE_GREEN

    def test_red_baseline_also_disclosed_at_documented_position(
            self, tmp_path, monkeypatch):
        """基线红（健康情况披露语义）：红形态同样在文档位置在场。"""
        r = _dry_run_with_baseline(tmp_path, monkeypatch, _FAKE_RED)
        s = r["summary"]
        assert s["static_preconditions"]["baseline_health"]["status"] == "red"
        assert s["execution_plan_meta"]["static_preconditions"][
            "baseline_health"]["status"] == "red"


class TestNotRequestedZeroBaseline:
    def test_without_flag_not_checked_no_baseline_leg(self, tmp_path,
                                                      monkeypatch):
        """不带 --check-baseline：仍是零基线运行——请求判定为 False 时
        not_checked 先于任何基线探测返回，探测体不被调用。"""
        proj, target = _write_project(tmp_path)
        probe_calls = []

        def probe_body(root, timeout_s):
            probe_calls.append(1)
            return dict(_FAKE_GREEN)

        def patched(root, timeout_s):
            if not mrunner._check_baseline_requested():
                return {"status": "not_checked",
                        "reason": "check_baseline_not_requested"}
            return probe_body(root, timeout_s)

        monkeypatch.setattr(mrunner, "_baseline_health_precondition", patched)
        monkeypatch.delenv("GQT_MUTATION_CHECK_BASELINE", raising=False)
        r2 = mrunner.run_mutation(str(target), str(proj), budget=5,
                                  dry_run=True)
        s = r2["summary"]
        assert s["static_preconditions"]["baseline_health"] == {
            "status": "not_checked",
            "reason": "check_baseline_not_requested"}
        assert probe_calls == []  # 零基线：探测体一次都没跑
