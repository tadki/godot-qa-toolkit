"""SEE-1754 §SPEC-001～006：dry-run 静态 ETA 的契约 / 静态性 / 主导因素 /
校准回填 / stderr 披露 / 真实 hold-out 准确率。
"""


from __future__ import annotations

import json
import math
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

from godot_qa_toolkit.mutation import cost_priors, eta, runner as mrunner
from godot_qa_toolkit.mutation.identity import identity_pack
from godot_qa_toolkit.gutexec.engine import detect_binary_kind

import tests.unit.attribution_fixtures as fx

ETA_KEYS = {"schema", "scope", "status", "estimate_s", "range_s",
            "channel", "baseline_source", "calibration_source",
            "sample_count", "dominant_factors", "assumptions", "reasons"}

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"
IDENT = "test_x.gd::t1"

def _ident(proj):
    return identity_pack(str(proj), detect_binary_kind())

def _write_project(tmp_path, src):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    fx.install_recipe(proj)
    (proj / "tests" / "test_x.gd").write_text("extends GutTest\n")
    from godot_qa_toolkit.mutation import truth_select
    ams._fresh_recipe_hash.cache_clear()
    return proj, target

SRC = ("extends Node\n"
       "\n"
       "func damage(amount: int = 5 - 1) -> int:\n"
       "\treturn amount - 2 * 3\n")

@pytest.fixture
def dry_proj(tmp_path):
    proj, target = _write_project(tmp_path, SRC)
    fx.seed_projection(
        proj, target, {IDENT: {"calc.gd": [3]}},
        scripts=["res://tests/test_x.gd"],
        instrumentable={"calc.gd": [3]}, identity=_ident(proj))
    return proj, target

def _dry_run(proj, target, **kw):
    return mrunner.run_mutation(str(target), str(proj), budget=50,
                                dry_run=True, **kw)

# ---------------------------------------------------------------------------
# §SPEC-001：JSON 契约
# ---------------------------------------------------------------------------

class TestEtaContract:
    def test_full_dry_run_has_eta_object_with_fixed_keys(self, dry_proj):
        proj, target = dry_proj
        r = _dry_run(proj, target)
        plan = r["summary"]["plan"]
        e = plan["eta"]
        assert ETA_KEYS <= set(e), f"缺固定键：{ETA_KEYS - set(e)}"
        assert e["schema"] == "gqt-mutation-eta/1"
        assert e["scope"] == "command_wall"
        assert e["status"] in ("estimated", "unavailable")
        # 既有 plan 键不删不改
        for key in ("problems", "estimated_costs", "budget_s",
                    "elapsed_s", "exhaustive"):
            assert key in plan, f"既有 plan 键 {key} 消失"

    def test_estimated_shape_when_channel_known(self, dry_proj):
        proj, target = dry_proj
        from godot_qa_toolkit.timing import project_relative
        res = "res://" + project_relative(str(proj), str(target))
        eta.record_file_leg(str(proj), res,
                            {"leg_s": 1.0, "jobs": 1, "executed": 6,
                             "wall_s": 8.0, "channel": "serial",
                             "pre_impl_s": 0.5, "at": 1.0})
        r = _dry_run(proj, target, jobs=1)
        e = r["summary"]["plan"]["eta"]
        assert e["status"] == "estimated"
        assert e["estimate_s"] is not None
        assert e["channel"] == "serial"
        lo, hi = e["range_s"]
        assert 0 <= lo <= hi
        # 区间乘子契约（§SPEC-001 range_s=[乐观,保守]）：已知通道区间
        # 逐值钉死——hi 折叠成 lo（或乘子漂移）在此暴露
        assert lo == pytest.approx(
            e["estimate_s"] * eta.RANGE_LO_KNOWN, abs=0.05)
        assert hi == pytest.approx(
            e["estimate_s"] * eta.RANGE_HI_KNOWN, abs=0.05)
        assert e["reasons"] == []

    def test_no_same_channel_history_is_unavailable_named(self, dry_proj):
        """§SPEC-023①：缺同通道 per-file 历史 → unavailable（null 时长 +
        具名 reasons），禁止跨通道/全局先验假点估（串并两通道）。"""
        proj, target = dry_proj
        r = _dry_run(proj, target, jobs=1)
        e = r["summary"]["plan"]["eta"]
        assert e["status"] == "unavailable"
        assert e["estimate_s"] is None and e["range_s"] is None
        assert any("no same-channel (serial)" in x for x in e["reasons"])
        r2 = _dry_run(proj, target, jobs=4)
        e2 = r2["summary"]["plan"]["eta"]
        assert e2["status"] == "unavailable"
        assert any("no same-channel (parallel)" in x
                   for x in e2["reasons"])

    def test_unavailable_shape_when_no_estimate(self):
        e = eta.compute_eta(executed=None, jobs_effective=8,
                            project_root="/tmp")
        assert e["status"] == "unavailable"
        assert e["estimate_s"] is None and e["range_s"] is None
        assert e["reasons"]

    def test_zero_sites_is_unavailable_named(self):
        e = eta.compute_eta(executed=0, jobs_effective=8,
                            project_root="/tmp")
        assert e["status"] == "unavailable"
        assert "zero_executable_sites" in e["reasons"]

    def test_missing_jobs_gives_envelope_not_fake_point(self):
        """通道不可判定的保守包络：数值精确钉住串/并全跨度（lo = 位点×
        并行下限×0.25，hi = 位点×串行上限×4.0）——不因 hi=lo 折叠或
        常数缩水而静默变窄（区间变宽面必须有判别力）。"""
        executed = 10
        e = eta.compute_eta(executed=executed, jobs_effective=None,
                            project_root="/tmp")
        assert e["status"] == "estimated"
        assert e["estimate_s"] is None
        assert e["channel"] is None
        lo, hi = e["range_s"]
        assert 0 <= lo <= hi
        assert lo == pytest.approx(
            executed * eta.DEFAULT_PER_MUTANT_S / 8.0
            * eta.RANGE_LO_ENVELOPE, abs=0.05)
        assert hi == pytest.approx(
            executed * eta.DEFAULT_PER_MUTANT_S * eta.RANGE_HI_ENVELOPE,
            abs=0.05)

# ---------------------------------------------------------------------------
# §SPEC-002：静态且快（无执行入口、<1s）
# ---------------------------------------------------------------------------

class TestStaticAndFast:
    def test_pure_compute_under_one_second_for_50_sites(self, tmp_path):
        # 50 位点合成计划：纯 ETA 计算 <1s（常数级文件读取 + 算术）。
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 8, "executed": 50,
                             "wall_s": 300.0, "channel": "parallel",
                             "pre_impl_s": 0.5, "at": 1.0})
        t0 = time.perf_counter()
        e = eta.compute_eta(executed=50, jobs_effective=8,
                            project_root=str(tmp_path),
                            target_res="res://x.gd",
                            map_reason="map_missing", import_missing=True,
                            farm_warm=True)
        elapsed = time.perf_counter() - t0
        assert e["status"] == "estimated"
        assert elapsed < 1.0, f"ETA 计算耗时 {elapsed:.3f}s ≥ 1s"

    def test_dry_run_makes_no_execution_change_or_calibration_calls(
            self, dry_proj, monkeypatch):
        proj, target = dry_proj
        # spy：任何执行入口 / 校准写入都算违例（dry-run 零 GUT、零写校准）。
        def _boom(*a, **k):
            raise AssertionError("dry-run ETA 不得触发执行/校准入口")
        import subprocess
        monkeypatch.setattr(subprocess, "run", _boom)
        monkeypatch.setattr(subprocess, "Popen", _boom)
        monkeypatch.setattr(cost_priors, "record", _boom)
        monkeypatch.setattr(eta, "record_file_leg", _boom)
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _boom)
        r = _dry_run(proj, target)
        assert r["summary"]["plan"]["eta"]["schema"] == "gqt-mutation-eta/1"

# ---------------------------------------------------------------------------
# §SPEC-003：主导因素与工作量、串并仲裁同源
# ---------------------------------------------------------------------------

class TestDominantFactors:
    def test_serial_channel_uses_linear_formula(self, tmp_path):
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 1, "executed": 6,
                             "wall_s": 14.0, "channel": "serial",
                             "pre_impl_s": 0.5, "at": 1.0})
        e = eta.compute_eta(executed=6, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["channel"] == "serial"
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + 6 * 2.0, abs=0.05)

    def test_parallel_uses_effective_jobs_and_rounds(self, tmp_path):
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 8, "executed": 50,
                             "wall_s": 300.0, "channel": "parallel",
                             "pre_impl_s": 0.5, "at": 1.0})
        e = eta.compute_eta(executed=50, jobs_effective=8,
                            project_root=str(tmp_path),
                            target_res="res://x.gd", farm_warm=True)
        rounds = math.ceil(50 / 8)
        assert e["channel"] == "parallel"
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + rounds * 2.0, abs=0.05)
        detail = " ".join(f["detail"] for f in e["dominant_factors"])
        assert f"ceil(50/8)={rounds}" in detail

    def test_map_create_and_import_fixed_terms(self, tmp_path):
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 1, "executed": 10,
                             "wall_s": 22.0, "channel": "serial",
                             "pre_impl_s": 0.5, "at": 1.0})
        kw = dict(executed=10, jobs_effective=1,
                  project_root=str(tmp_path), target_res="res://x.gd")
        base = eta.compute_eta(**kw)
        create = eta.compute_eta(**kw, map_reason="map_missing")
        stale = eta.compute_eta(**kw, map_reason="map_stale:tests_changed")
        imported = eta.compute_eta(**kw, import_missing=True)
        assert create["estimate_s"] == pytest.approx(
            base["estimate_s"] + eta.DEFAULT_MAP_CREATE_S)
        assert stale["estimate_s"] == pytest.approx(
            base["estimate_s"] + eta.DEFAULT_MAP_INCREMENT_S)
        assert imported["estimate_s"] == pytest.approx(
            base["estimate_s"] + eta.DEFAULT_IMPORT_S)

    def test_serial_arbitration_matches_real_run_gate(self, tmp_path):
        # 先验偏慢槽（模型判串行）+ 小规模域 → 串行；大规模域 → 永不降级。
        priors = {"prewarm_s": 0.0, "baseline_s": 0.0,
                  "per_mutant_s": 100.0, "slot_fixed_s": 100.0}
        assert cost_priors.prefers_serial_quiet(priors, 5, 8) is True
        assert cost_priors.prefers_serial_quiet(priors, 17, 8) is False
        assert cost_priors.prefers_serial_quiet(None, 5, 8) is False
        # 无先验文件 → 并行缺省（fail-safe）
        e_small = eta.compute_eta(executed=5, jobs_effective=8,
                                  project_root=str(tmp_path),
                                  target_res="res://x.gd")
        assert e_small["channel"] == "parallel"

    def test_budget_truncation_feeds_executed_estimate(self, dry_proj):
        proj, target = dry_proj
        from godot_qa_toolkit.timing import project_relative
        res = "res://" + project_relative(str(proj), str(target))
        eta.record_file_leg(str(proj), res,
                            {"leg_s": 1.0, "jobs": 1, "executed": 6,
                             "wall_s": 8.0, "channel": "serial",
                             "pre_impl_s": 0.5, "at": 1.0})
        r = mrunner.run_mutation(str(target), str(proj), budget=1,
                                 dry_run=True, jobs=1)
        s = r["summary"]
        assert s["budget_truncated"] or s["executed_estimate"] <= 1
        eta_obj = s["plan"]["eta"]
        # 估算按截断后的 executed_estimate 线性（同通道历史 leg=1.0s +
        # fixture 的 import 缺失固定项 60s）
        assert eta_obj["channel"] == "serial"
        assert eta_obj["estimate_s"] == pytest.approx(
            s["executed_estimate"] * 1.0 + eta.DEFAULT_IMPORT_S
            + eta.CLI_PHASE_RECURRING_S, abs=0.05)

# ---------------------------------------------------------------------------
# §SPEC-004：校准来源与实测回填
# ---------------------------------------------------------------------------

class TestCalibration:
    def test_default_priors_without_history_is_unavailable(self, tmp_path):
        """§SPEC-023①：全局/缺省先验不再给数值点估（不可辨识）——
        unavailable 具名。"""
        e = eta.compute_eta(executed=4, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "unavailable"
        assert e["estimate_s"] is None
        assert e["calibration_source"] is None

    def test_project_priors_alone_do_not_give_point_estimate(
            self, tmp_path):
        """§SPEC-023①：全局 cost-priors 不可辨识（无同通道 per-file 史）
        → unavailable。"""
        cost_priors.record(str(tmp_path), {"per_mutant": 240.0}, 1, 4)
        e = eta.compute_eta(executed=4, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "unavailable"
        assert e["estimate_s"] is None

    def test_per_file_history_wins_with_sample_count(self, tmp_path):
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 12.0, "jobs": 8, "executed": 50,
                             "wall_s": 200.0, "channel": "parallel",
                             "pre_impl_s": 0.5, "at": 1.0})
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 30.0, "jobs": 8, "executed": 50,
                             "wall_s": 500.0, "channel": "parallel",
                             "pre_impl_s": 0.5, "at": 2.0})
        e = eta.compute_eta(executed=50, jobs_effective=8,
                            project_root=str(tmp_path),
                            target_res="res://x.gd", farm_warm=True)
        assert e["calibration_source"] == "project_history"
        assert e["sample_count"] == 2
        rounds = math.ceil(50 / 8)
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + rounds * 30.0, abs=0.05)

    def test_real_run_backfills_eta_actual_and_file_store(self, tmp_path,
                                                          monkeypatch):
        proj, target = _write_project(tmp_path, SRC)
        fx.seed_projection(
            proj, target, {IDENT: {"calc.gd": [3]}},
            scripts=["res://tests/test_x.gd"],
            instrumentable={"calc.gd": [3]}, identity=_ident(proj))
        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", kill_all)
        r = mrunner.run_mutation(str(target), str(proj), budget=10,
                                 reuse_coverage=False)
        actual = r["summary"].get("eta_actual")
        assert actual, "正式 run 缺 summary.eta_actual"
        assert actual["scope"] == "command_wall"
        assert actual["wall_s"] > 0
        assert actual["channel"] in ("serial", "parallel")
        assert actual["jobs"] >= 1
        assert actual["executed"] >= 1
        assert actual["baseline_source"] in ("reused", "cold")
        assert actual["calibration_recorded"] is True
        # 单写者回填：同文件腿样本已落 store（下次 dry-run 用作校准）
        from godot_qa_toolkit.timing import project_relative
        res = "res://" + project_relative(str(proj), str(target))
        history = eta.load_file_leg(str(proj), res)
        assert history and history[-1]["leg_s"] > 0
        assert history[-1]["executed"] == actual["executed"]

# ---------------------------------------------------------------------------
# §SPEC-005：stderr 恰好一行
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# §SPEC-027/D-013：初始静态 ETA 的 CLI 相位校准
# ---------------------------------------------------------------------------



# ---------------------------------------------------------------------------
# §SPEC-006：真实 hold-out 准确率（SEE-1736 真实运行样本回放）
# ---------------------------------------------------------------------------

HOLDOUT_FIXTURE = Path(__file__).parent / "fixtures" / \
    "eta_holdout_see1736.json"

def _load_holdout():
    assert HOLDOUT_FIXTURE.is_file(), f"缺 hold-out fixture：{HOLDOUT_FIXTURE}"
    return json.loads(HOLDOUT_FIXTURE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# §SPEC-026 提交 B：尾段（tail）先验与入账
# ---------------------------------------------------------------------------

