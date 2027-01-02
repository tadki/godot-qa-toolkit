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

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import sys
from pathlib import Path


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
    """新鲜图 dry-run 形态（库级 run_mutation 直接进 _core_dry_run）；
    基线健康由真身 _baseline_health_precondition 在真实 recipe + cold.run_once
    腿替身下产生 green/red（status 由 health 指定）。"""
    from tests.unit.attribution_fixtures import install_recipe
    from tests.support.baseline_stage_conditions import install_lazy_probe_leg

    proj, target = _write_project(tmp_path)
    (proj / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    install_recipe(proj)
    install_lazy_probe_leg(monkeypatch, red=(health.get("status") == "red"))
    monkeypatch.setenv("GQT_MUTATION_CHECK_BASELINE", "1")
    r = runner_batch.run_mutation(str(target), str(proj), budget=5,
                             dry_run=True)
    return r


class TestFreshGraphDryRunDisclosure:
    def test_baseline_health_disclosed_at_documented_position(self, tmp_path,
                                                              monkeypatch):
        """R-039 判据：新鲜图形态在 summary.static_preconditions.baseline_health
        披露（文档所述位置）。"""
        r = _dry_run_with_baseline(tmp_path, monkeypatch, _FAKE_GREEN)
        s = r["summary"]
        bh = s["static_preconditions"]["baseline_health"]
        assert bh["status"] == "green" and bh["count"] == 0, bh
        assert set(bh) == {"status", "count", "face", "wall_s"}

    def test_existing_nested_key_unchanged(self, tmp_path, monkeypatch):
        """既有嵌套键不删不改语义：execution_plan_meta.static_preconditions
        下仍有同一 baseline_health。"""
        r = _dry_run_with_baseline(tmp_path, monkeypatch, _FAKE_GREEN)
        s = r["summary"]
        nested = s["execution_plan_meta"]["static_preconditions"]
        assert nested["baseline_health"] == s["static_preconditions"]["baseline_health"]
        assert nested["baseline_health"]["status"] == "green"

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
        """不带 --check-baseline：仍是零基线运行——请求门由产品代码判定，
        替身只打在更底层的探测体（`acquire_lazy_baseline`）上：未请求
        时 not_checked 且探测体零调用（CR-6：不测替身自己重写的请求
        判定）。"""
        proj, target = _write_project(tmp_path)
        probe_calls = []

        def sentinel(root, face_args, timeout_s):
            probe_calls.append(1)
            return set(), {}

        monkeypatch.setattr(
            "godot_qa_toolkit.measurement.baseline.acquire_lazy_baseline",
            sentinel)
        monkeypatch.delenv("GQT_MUTATION_CHECK_BASELINE", raising=False)
        r = runner_batch.run_mutation(str(target), str(proj), budget=5,
                                 dry_run=True)
        s = r["summary"]
        assert s["static_preconditions"]["baseline_health"] == {
            "status": "not_checked",
            "reason": "check_baseline_not_requested"}
        assert probe_calls == []  # 零基线：探测体一次都没跑
