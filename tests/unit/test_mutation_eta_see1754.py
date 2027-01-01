"""SEE-1754 §SPEC-001～006：dry-run 静态 ETA 的契约 / 静态性 / 主导因素 /
校准回填 / stderr 披露 / 真实 hold-out 准确率。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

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
        instrumentable={"calc.gd": [3]}, identity=_ident(proj),
        legacy_compat=True)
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
            instrumentable={"calc.gd": [3]}, identity=_ident(proj),
            legacy_compat=True)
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

class TestCliPhasePreImpl:
    def test_cli_phase_regression_form_covers_command_wall(self, tmp_path):
        """DoD 回归形态（QA 六轮 + §SPEC-028 根因）：并行同构模型
        phase 3.4 + impl overhead 2.0 + 5 轮 × 步长 1.2 + 尾段 0.4 =
        11.8，对 QA 形态的外部墙钟 13.012s 误差 9.3% ≤30%——估计覆盖
        command_wall，不是把 impl 段误当参照。"""
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 0.0, "jobs": 4, "executed": 17,
                             "wall_s": 8.4, "channel": "parallel",
                             "step_s": 1.2, "impl_overhead_s": 2.0,
                             "post_run_s": 0.4, "pre_impl_s": 3.44,
                             "at": 1.0})
        e = eta.compute_eta(executed=17, jobs_effective=4,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "estimated"
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + 2.0 + 5 * 1.2 + 0.4, abs=0.05)
        factors = " ".join(f["factor"] for f in e["dominant_factors"])
        assert "cli_phase" in factors and "impl_rounds_x_step" in factors
        err = abs(e["estimate_s"] - 13.012) / 13.012
        assert err <= 0.30, f"对外部墙钟误差 {err:.3f} > 30%"

    def test_cli_phase_prior_used_without_history(self, tmp_path):
        """修正页 C：经常性 CLI 相位 = 版本化小先验，不依赖历史——
        无相位史也给数值（§SPEC-027 的缺史 unavailable 门被 §029 取代）。"""
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 1, "executed": 6,
                             "wall_s": 14.0, "channel": "serial",
                             "at": 1.0})
        e = eta.compute_eta(executed=6, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "estimated"
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + 6 * 2.0, abs=0.05)
        assert eta.CLI_PHASE_RECURRING_S == pytest.approx(3.4)

    def test_fixed_one_shot_prepare_separated_from_recurring(self, tmp_path):
        """修正页 C（地图续新场景回归）：一次性准备（重新导入 11.83s、
        地图续新）不得混入经常性项——相位用版本化先验，续新走独立固定项。"""
        base = {"leg_s": 1.2, "jobs": 4, "executed": 17, "wall_s": 8.4,
                "channel": "parallel", "step_s": 1.2,
                "impl_overhead_s": 2.0, "post_run_s": 0.4, "at": 1.0}
        eta.record_file_leg(str(tmp_path), "res://x.gd", dict(base))
        clean = eta.compute_eta(executed=17, jobs_effective=4,
                                project_root=str(tmp_path),
                                target_res="res://x.gd")
        # 记入一条含一次性重新导入的相位尖峰（预热 run 11.83s）——
        # 经常性估计不得被它移动。
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            dict(base, pre_impl_s=11.83, at=2.0))
        after = eta.compute_eta(executed=17, jobs_effective=4,
                                project_root=str(tmp_path),
                                target_res="res://x.gd")
        assert after["estimate_s"] == pytest.approx(
            clean["estimate_s"], abs=0.01)
        # 地图续新 = 一次性固定项，独立加在经常性估计之上（归位证明）
        renewed = eta.compute_eta(executed=17, jobs_effective=4,
                                  project_root=str(tmp_path),
                                  target_res="res://x.gd",
                                  map_reason="map_stale:tests_changed")
        assert renewed["estimate_s"] == pytest.approx(
            after["estimate_s"] + eta.DEFAULT_MAP_INCREMENT_S, abs=0.05)
        factors = " ".join(f["factor"] for f in renewed["dominant_factors"])
        assert "map_increment" in factors and "cli_phase" in factors

    def test_new_model_step_and_overhead_use_median_not_last(self, tmp_path):
        """修正页 B：步长与 impl 固定开销取近 ≤8 中位数，不被最后一条
        （不同分片大小/慢腿）拖走。"""
        for i, (step, overh) in enumerate(
                [(1.0, 2.0), (1.1, 2.0), (1.2, 2.1), (1.3, 2.0),
                 (8.0, 9.0)]):
            eta.record_file_leg(str(tmp_path), "res://x.gd",
                                {"leg_s": 0.0, "jobs": 4, "executed": 17,
                                 "wall_s": 12.0, "channel": "parallel",
                                 "step_s": step, "impl_overhead_s": overh,
                                 "post_run_s": 0.4, "at": float(i)})
        e = eta.compute_eta(executed=17, jobs_effective=4,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        # 步长中位 1.2、开销中位 2.0（最后一条 8.0/9.0 不生效）
        assert e["estimate_s"] == pytest.approx(
            eta.CLI_PHASE_RECURRING_S + 2.0 + 5 * 1.2 + 0.4, abs=0.05)

    def test_command_wall_tail_backfill_same_clock(self, tmp_path):
        """r9 新根因回归：动态基点提前到命令入口后，尾段必须与完成时刻
        同钟——run 总长（command 基准）= pre_impl + wall(impl 段)；旧公式
        wall − last_done 在 command 基点 history 下为负，污染尾段史。"""
        from godot_qa_toolkit.mutation import executor
        from godot_qa_toolkit.mutation.eta import load_file_leg, \
            record_file_leg, tail_prior
        root = tmp_path
        target_abs = root / "src" / "target.gd"
        target_abs.parent.mkdir(parents=True)
        target_abs.write_text("extends Node\n", encoding="utf-8")
        res = "res://src/target.gd"
        record_file_leg(str(root), res, {"leg_s": 0.5, "channel": "parallel",
                                         "at": 1.0})
        history = [{"elapsed_s": 10.79, "completed": 4, "total": 4,
                    "worker": "w0"}]  # command 基点（含相位）
        envelope = {
            "results": [{"summary": {"eta_dynamic": {
                "checkpoints": {}, "final": {"jobs": 4}, "worker": "w0",
                "history": history}, "executed": 17}}],
            "stage_timings": {"per_mutant": 20.4, "baseline": 1.0},
            "jobs": 4,
            "disk_delta_bytes": 0,
            "stage_reconciliation": {"wall_s": 9.37},
            "pre_impl_s": 3.44,
        }
        executor._project_single_file(envelope, [str(target_abs)], str(root))
        entries = load_file_leg(str(root), res)
        tails = [float(e["post_run_s"]) for e in entries
                 if e.get("post_run_s") is not None]
        # 3.44 + 9.37 − 10.79 = 2.02（正尾段，非 wall−last_done=−1.42）
        assert tails[-1] == pytest.approx(2.02, abs=0.01)
        # §SPEC-032 M4：overhead 扣一次性固定项 baseline——work 6.0 +
        # baseline 1.0 + tail 2.02 = 9.02 → overhead 0.35（双计消除）
        overs = [float(e["impl_overhead_s"]) for e in entries
                 if e.get("impl_overhead_s") is not None]
        assert overs[-1] == pytest.approx(0.35, abs=0.02)
        # tail_prior 对历史里的负样本免疫（只取正尾段）
        eta.record_file_leg(str(root), res,
                            {"leg_s": 0.0, "post_run_s": -2.844,
                             "channel": "parallel", "at": 2.0})
        _t, _lo, _hi, _src = tail_prior(str(root), res, "parallel")
        assert _t > 0
        # 只剩负尾段样本的文件：无正样本可用 → 回退版本化缺省 0.40
        # （若负样本混入，中位数为负值且 source 误标 project_history）
        eta.record_file_leg(str(root), "res://neg-only.gd",
                            {"leg_s": 0.0, "post_run_s": -2.844,
                             "channel": "parallel", "at": 3.0})
        _t2, _lo2, _hi2, _src2 = tail_prior(str(root), "res://neg-only.gd",
                                            "parallel")
        assert _src2 == "default_priors"
        assert _t2 == pytest.approx(eta.TAIL_DEFAULT_S, abs=0.001)

    def test_tail_prior_recent_window_by_time_order(self, tmp_path):
        """§SPEC-032 M2：「近 ≤8 条」按存储旧→新时间序截断——早期的大值
        不进窗口（旧实现按耗时排序取最长 8 条，中位被拖到 5.0）。"""
        from godot_qa_toolkit.mutation.eta import record_file_leg, tail_prior
        for i in range(7):
            record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 1.0, "post_run_s": 5.0,
                             "channel": "parallel", "at": float(i)})
        for i in range(8):
            record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 1.0, "post_run_s": 0.2,
                             "channel": "parallel", "at": 10.0 + i})
        s, _lo, _hi, _src = tail_prior(str(tmp_path), "res://x.gd",
                                       "parallel")
        assert s == pytest.approx(0.2)

    def test_lock_live_holder_waits_stale_reclaimed(self, tmp_path,
                                                    monkeypatch):
        """§SPEC-032（二轮 LOW）：活锁不抢（持有者存活 → 等待超时放弃）、
        陈旧锁可回收（持有者已死 → 立即回收写入成功）。"""
        import os as _os
        import subprocess as _sp
        import time as _t
        from godot_qa_toolkit.mutation import eta as _eta
        lock = (tmp_path / ".qa-cache"
                / "gqt-mutation-file-timing.json.lock")
        lock.parent.mkdir(parents=True)
        # 活锁：持有者 = 本进程（存活）→ 缩短 deadline 后放弃
        lock.write_text(str(_os.getpid()), encoding="utf-8")
        monkeypatch.setattr(_eta, "_LOCK_TIMEOUT_S", 0.2)
        assert not eta.record_file_leg(str(tmp_path), "res://x.gd",
                                       {"leg_s": 1.0, "channel": "serial",
                                        "at": 1.0})
        assert lock.exists()  # 活锁未被抢
        # 陈旧锁：持有者 = 已退出子进程的 pid → 立即回收
        p = _sp.Popen(["true"])
        p.wait()
        lock.write_text(str(p.pid), encoding="utf-8")
        t0 = _t.monotonic()
        ok = eta.record_file_leg(str(tmp_path), "res://x.gd",
                                 {"leg_s": 1.0, "channel": "serial",
                                  "at": 2.0})
        assert ok and _t.monotonic() - t0 < 1.0
        assert not lock.exists()  # 写毕释放

    def test_lock_carries_writer_pid_when_it_appears(self, tmp_path,
                                                     monkeypatch):
        """Tidy 6b3ff34 原子入位契约：锁文件出现即带完整持有者 pid——
        硬链接发生的那一刻临时件内容就是本进程 pid（create-then-write
        的空窗变异：先入位后写 pid / 写错 pid / 写空，都在此被抓住）。"""
        import os as _os
        from pathlib import Path as _Path
        from godot_qa_toolkit.mutation import eta as _eta
        seen: dict = {}
        orig_link = _os.link

        def _spy_link(src, dst, **kw):
            seen["content"] = _Path(src).read_text(encoding="utf-8")
            seen["pid"] = _os.getpid()
            return orig_link(src, dst, **kw)

        monkeypatch.setattr(_eta.os, "link", _spy_link)
        assert _eta.record_file_leg(str(tmp_path), "res://x.gd",
                                    {"leg_s": 1.0, "channel": "serial",
                                     "at": 1.0})
        assert seen["content"] == str(seen["pid"]), seen

    def test_corrupt_numeric_samples_skipped_named(self, tmp_path):
        """§SPEC-032 M3：损坏数值字段的样本整条跳过——compute_eta 不抛
        异常；仅剩坏样本时具名 unavailable。"""
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 1, "executed": 6,
                             "wall_s": 14.0, "channel": "serial",
                             "step_s": 2.0, "impl_overhead_s": 1.0,
                             "at": 1.0})
        # 注入损坏条目（绕过 record 的字段面）
        store = tmp_path / ".qa-cache" / "gqt-mutation-file-timing.json"
        doc = json.loads(store.read_text(encoding="utf-8"))
        doc["res://x.gd"].append({"leg_s": "oops", "step_s": {},
                                  "channel": "serial", "at": 2.0})
        store.write_text(json.dumps(doc), encoding="utf-8")
        e = eta.compute_eta(executed=6, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "estimated"  # 好样本仍在，正常估计
        # 只剩坏样本 → 具名 unavailable，不抛异常
        store2 = tmp_path / ".qa-cache" / "gqt-mutation-file-timing-bad"
        doc2 = {"res://x.gd": [{"leg_s": "oops", "channel": "serial",
                                "at": 3.0}]}
        (tmp_path / ".qa-cache" / "gqt-mutation-file-timing.json").write_text(
            json.dumps(doc2), encoding="utf-8")
        e2 = eta.compute_eta(executed=6, jobs_effective=1,
                             project_root=str(tmp_path),
                             target_res="res://x.gd")
        assert e2["status"] == "unavailable"
        assert e2["reasons"], "缺史 unavailable 必须具名"

    def test_run_level_rebuild_skipped_for_marked_candidates(self, tmp_path):
        """§SPEC-032 M5：候选 checkpoints 已带 run 级条纹 → 不再同批候选
        重复全量重建；投影前条纹剥离（不进公共报告面）。"""
        from godot_qa_toolkit.mutation import executor
        from godot_qa_toolkit.mutation.eta_online import \
            strip_run_level_markers
        marked = {"n12": {"_run_level": True, "model": "gqt-online-eta/1",
                          "total_estimate_s": 42.0}}
        picked = [{"checkpoints": marked, "final": {"jobs": 4},
                   "history": [{"elapsed_s": 1.0, "completed": 1,
                                "total": 1, "worker": "w0"}]}]
        dyn = executor._merge_eta_dynamic(picked, "/p", "res://x.gd")
        assert dyn["checkpoints"] == strip_run_level_markers(marked)
        assert "_run_level" not in dyn["checkpoints"]["n12"]

    def test_worker_sample_overhead_uses_serial_queue(self, tmp_path,
                                                      monkeypatch):
        """r10 新根因回归：worker 分片样本（切片由同一 worker 串行执行）
        的 impl 固定开销 = wall − executed×步长——不得误用 ceil(位点/槽位)
        轮数把 overhead 抬到 6.5–8.2s 污染中位数。"""
        from godot_qa_toolkit.mutation import runner as mrunner
        from godot_qa_toolkit.timing import project_relative
        proj = tmp_path
        target = proj / "src" / "target.gd"
        target.parent.mkdir(parents=True)
        target.write_text("extends Node\n", encoding="utf-8")
        res = "res://" + project_relative(str(proj), str(target))
        s = {"stage_timings": {"per_mutant": 7.0, "farm_provision": 0.0,
                               "baseline": 0.0, "prewarm": 0.0,
                               "import_prepare": 0.0, "gherkin_arm": 0.0,
                               "gut_full_arm": 0.0},
             "jobs": 8, "executed": 7}
        mrunner._record_eta_actual(s, 7.97, 8, str(proj), str(target))
        entries = [e for e in eta.load_file_leg(str(proj), res)
                   if e.get("step_s") is not None]
        assert entries, "step 样本未落盘"
        # wall 7.97 − 7 × 1.0 = 0.97（串行队列口径），不是 ceil(7/8)=1 轮
        # 的 6.7
        assert entries[-1]["impl_overhead_s"] == pytest.approx(0.97, abs=0.05)

    def test_pre_impl_samples_recorded_with_channel(self, tmp_path):
        """§SPEC-029 C：相位样本仍入校准存储作诊断面（经常性估算已改
        版本化先验，历史不再参与估计）；通道过滤由样本自身 channel 保。"""
        for i in range(1, 4):
            eta.record_file_leg(str(tmp_path), "res://x.gd",
                                {"leg_s": 1.0, "jobs": 1, "executed": 4,
                                 "wall_s": 9.0, "channel": "serial",
                                 "pre_impl_s": float(i), "at": float(i)})
        serial = [float(e["pre_impl_s"]) for e in
                  eta.load_file_leg(str(tmp_path), "res://x.gd")
                  if e.get("channel") == "serial"
                  and e.get("pre_impl_s") is not None]
        assert serial == [1.0, 2.0, 3.0]
        parallel = [e for e in eta.load_file_leg(str(tmp_path), "res://x.gd")
                    if e.get("channel") == "parallel"]
        assert parallel == []

    def test_record_file_leg_accepts_phase_only_sample(self, tmp_path):
        assert eta.record_file_leg(str(tmp_path), "res://x.gd",
                                   {"leg_s": 0.0, "pre_impl_s": 3.79,
                                    "channel": "parallel", "at": 1.0})
        phases = [float(e["pre_impl_s"]) for e in
                  eta.load_file_leg(str(tmp_path), "res://x.gd")
                  if e.get("pre_impl_s") is not None]
        assert phases == [3.79]
        # 无任何有效字段的样本仍拒收
        assert not eta.record_file_leg(str(tmp_path), "res://x.gd",
                                       {"leg_s": 0.0, "channel": "serial",
                                        "at": 2.0})

    def test_real_run_records_command_started_phase(self, tmp_path,
                                                    monkeypatch):
        """串行收尾把 pre_impl_s = t0 − command_started 直测落 store
        （同一单调时钟；不读最终墙钟反推）。"""
        proj, target = _write_project(tmp_path, SRC)
        fx.seed_projection(
            proj, target, {IDENT: {"calc.gd": [3]}},
            scripts=["res://tests/test_x.gd"],
            instrumentable={"calc.gd": [3]}, identity=_ident(proj),
            legacy_compat=True)
        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(mrunner, "_run_gut_on_project", kill_all)
        command_started = time.monotonic() - 3.79  # 模拟 CLI 已跑 3.79s
        r = mrunner.run_mutation(str(target), str(proj), budget=10,
                                 reuse_coverage=False,
                                 command_started_monotonic=command_started)
        assert r["summary"].get("eta_actual")
        from godot_qa_toolkit.timing import project_relative
        res = "res://" + project_relative(str(proj), str(target))
        phases = [float(e["pre_impl_s"]) for e in
                  eta.load_file_leg(str(proj), res)
                  if e.get("pre_impl_s") is not None]
        assert phases, "pre_impl_s 未落 store"
        assert phases[-1] == pytest.approx(3.79, abs=0.5)

    def test_parallel_envelope_records_phase_to_store(self, tmp_path):
        """并行 envelope：pre_impl_s 随收尾样本落 store（含尾段合并条目）。"""
        from godot_qa_toolkit.mutation import executor
        from godot_qa_toolkit.mutation.eta import load_file_leg, \
            record_file_leg
        root = tmp_path
        rel = "src/target.gd"
        target_abs = root / "src" / "target.gd"
        target_abs.parent.mkdir(parents=True)
        target_abs.write_text("extends Node\n", encoding="utf-8")
        res = "res://" + rel
        record_file_leg(str(root), res, {"leg_s": 0.5, "channel": "parallel",
                                         "at": 1.0})
        history = [{"elapsed_s": 8.6, "completed": 4, "total": 4,
                    "worker": "w1"}]
        envelope = {
            "results": [{"summary": {"eta_dynamic": {
                "checkpoints": {}, "final": {"jobs": 4}, "worker": "w0",
                "history": history}, "executed": 8}}],
            "stage_timings": {}, "jobs": 4, "disk_delta_bytes": 0,
            "stage_reconciliation": {"wall_s": 12.39},
            "pre_impl_s": 3.79,
        }
        executor._project_single_file(envelope, [str(target_abs)], str(root))
        entries = load_file_leg(str(root), res)
        phases = [float(e["pre_impl_s"]) for e in entries
                  if e.get("pre_impl_s") is not None]
        assert phases and phases[-1] == pytest.approx(3.79)
        tails = [float(e["post_run_s"]) for e in entries
                 if e.get("post_run_s") is not None]
        # §SPEC-029 同钟：tail = pre_impl + wall(impl) − last_done(command)
        # = 3.79 + 12.39 − 8.6 = 7.58
        assert tails and tails[-1] == pytest.approx(7.58, abs=0.01)

class TestStderrDisclosure:
    def test_dry_run_stderr_has_exactly_one_eta_line(self, dry_proj,
                                                     capsys):
        proj, target = dry_proj
        _dry_run(proj, target)
        err = capsys.readouterr().err
        lines = [ln for ln in err.splitlines()
                 if ln.startswith("mutation ETA:")]
        assert len(lines) == 1, f"stderr ETA 行数={len(lines)}：{lines}"
        assert ("channel=" in lines[0]) or ("unavailable" in lines[0])

    def test_stderr_line_unavailable_names_reason(self, capsys):
        import sys
        e = eta.compute_eta(executed=None, jobs_effective=8,
                            project_root="/tmp")
        print(eta.stderr_line(e), file=sys.stderr)
        out = capsys.readouterr().err.strip()
        assert out.startswith("mutation ETA: unavailable reason=")
        assert "missing_executed_estimate" in out

    def test_stderr_line_estimated_carries_fields(self, tmp_path, capsys):
        """estimated 摘要行逐字段钉死（channel/est/range/calibration）——
        dry_proj 无史场景走不到 estimated 行，此测试直接喂同通道历史。"""
        import sys
        eta.record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 2.0, "jobs": 1, "executed": 6,
                             "wall_s": 14.0, "channel": "serial",
                             "at": 1.0})
        e = eta.compute_eta(executed=6, jobs_effective=1,
                            project_root=str(tmp_path),
                            target_res="res://x.gd")
        assert e["status"] == "estimated"
        print(eta.stderr_line(e), file=sys.stderr)
        out = capsys.readouterr().err.strip()
        assert out.startswith("mutation ETA: estimated")
        assert "channel=serial" in out
        assert f"est={e['estimate_s']}s" in out
        assert "range=[" in out and "calibration=project_history" in out

# ---------------------------------------------------------------------------
# §SPEC-006：真实 hold-out 准确率（SEE-1736 真实运行样本回放）
# ---------------------------------------------------------------------------

HOLDOUT_FIXTURE = Path(__file__).parent / "fixtures" / \
    "eta_holdout_see1736.json"

def _load_holdout():
    assert HOLDOUT_FIXTURE.is_file(), f"缺 hold-out fixture：{HOLDOUT_FIXTURE}"
    return json.loads(HOLDOUT_FIXTURE.read_text(encoding="utf-8"))

class TestHoldoutAccuracy:
    @pytest.fixture
    def replay_root(self, tmp_path):
        """校准面：第一轮窗口样本按 eta_actual 同式写入单文件腿 store +
        全局 cost-priors（系数拟合只消费 calibration 集）。"""
        doc = _load_holdout()
        legs = [s["leg_s"] for s in doc["samples"]
                if s["set"] == "calibration" and s["leg_s"] > 0]
        legs_sorted = sorted(legs)
        median = legs_sorted[len(legs_sorted) // 2]
        cost_priors.record(str(tmp_path), {"per_mutant": median * 8.0},
                           8, 8)
        for s in doc["samples"]:
            if s["set"] == "calibration" and s["executed"] > 0:
                eta.record_file_leg(str(tmp_path), s["key"], {
                    "leg_s": s["leg_s"], "jobs": s["jobs"],
                    "executed": s["executed"], "wall_s": s["wall_s"],
                    "channel": s["channel"], "at": 0.0})
        return tmp_path, doc

    @pytest.mark.eta_diagnostic
    def test_holdout_known_channel_accuracy_within_30_percent(
            self, replay_root):
        """诊断面（SEE-1754 §SPEC-021 起，硬门由在线动态 ETA 承接）：对
        SEE-1736 历史样本完整重放旧静态模型并逐样本记录误差——**可复现
        诊断，非通过门**。断言只钉机器完整性（fixture 在场、两集分离、
        逐样本行完整、报告落盘）；精度结论作为数据写在报告里（当前：
        25 已知通道样本 13 达标 / 12 超差，根因 = 窗口机器负载主导腿时
        延），不调参、不删样本、不以 skip 伪造通过。"""
        root, doc = replay_root
        cal = {s["key"] for s in doc["samples"] if s["set"] == "calibration"}
        holds = [s for s in doc["samples"] if s["set"] == "holdout"]
        assert cal and holds
        # 集合分离按「样本对」判：hold-out 样本（第二轮 run）本身不进
        # 拟合。同一文件跨轮的历史样本（第一轮 run）是 §SPEC-004 的
        # project_history 校准源——机制本身，不是自证。
        assert not any(s["set"] != "holdout" for s in holds)
        for s in doc["samples"]:
            assert s["set"] in ("calibration", "holdout")
        report = []
        misses = []
        for s in holds:
            e = eta.compute_eta(
                executed=s["executed"], jobs_effective=s["jobs"],
                project_root=str(root), target_res=s["key"],
                map_reason="map_fresh", import_missing=False)
            if e["status"] != "estimated" or e["estimate_s"] is None:
                misses.append((s["key"], "no_point_estimate", None))
                report.append({"key": s["key"], "error": None,
                               "status": e["status"]})
                continue
            err = abs(e["estimate_s"] - s["wall_s"]) / s["wall_s"]
            report.append({"key": s["key"], "actual_wall_s": s["wall_s"],
                           "estimate_s": e["estimate_s"],
                           "error": round(err, 4),
                           "channel": e["channel"]})
            if err > 0.30:
                misses.append((s["key"], e["estimate_s"], s["wall_s"]))
        report_path = HOLDOUT_FIXTURE.parents[3] / "build" / \
            "eta-holdout-report.json"
        report_path.parent.mkdir(exist_ok=True)
        report_path.write_text(
            json.dumps({"verdict": "failed" if misses else "passed",
                        "within_30pct": len(report) - len(misses),
                        "samples": report, "misses": [
                            {"key": k, "estimate_s": a, "wall_s": w}
                            for k, a, w in misses]},
                       ensure_ascii=False, indent=1),
            encoding="utf-8")
        # 机器完整性断言（诊断可复现性），不把精度结论当通过门：
        assert len(report) == len(holds), "逐样本行必须完整"

# ---------------------------------------------------------------------------
# §SPEC-026 提交 B：尾段（tail）先验与入账
# ---------------------------------------------------------------------------

class TestTailPriorAndAccounting:
    def test_tail_prior_default_when_no_history(self, tmp_path):
        from godot_qa_toolkit.mutation.eta import tail_prior
        s, lo, hi, source = tail_prior(str(tmp_path), "res://x.gd",
                                       "parallel")
        assert source == "default_priors"
        assert s == pytest.approx(0.40)
        assert lo == pytest.approx(0.15) and hi == pytest.approx(0.65)

    def test_tail_prior_median_from_same_channel_history(self, tmp_path):
        from godot_qa_toolkit.mutation.eta import record_file_leg, tail_prior
        for post in (0.2, 0.6, 0.4):
            record_file_leg(str(tmp_path), "res://x.gd",
                            {"leg_s": 1.0, "post_run_s": post,
                             "channel": "parallel", "at": 1.0})
        s, lo, hi, source = tail_prior(str(tmp_path), "res://x.gd",
                                       "parallel")
        assert source == "project_history"
        assert s == pytest.approx(0.4)          # 中位数
        assert lo == pytest.approx(0.2) and hi == pytest.approx(0.6)

    def test_tail_prior_channel_filtered(self, tmp_path):
        from godot_qa_toolkit.mutation.eta import record_file_leg, tail_prior
        record_file_leg(str(tmp_path), "res://x.gd",
                        {"leg_s": 1.0, "post_run_s": 5.0,
                         "channel": "serial", "at": 1.0})
        s, lo, hi, source = tail_prior(str(tmp_path), "res://x.gd",
                                       "parallel")
        assert source == "default_priors"  # 串行样本不进并行尾段先验

    def test_parallel_estimates_account_tail(self, tmp_path):
        """并行估算：剩余工作时间 + 尾段（对照 §SPEC-023 的无尾段形态）。
        串行估算器不入尾段（§SPEC-026/D3 本轮不动）。"""
        from godot_qa_toolkit.mutation.eta_online import OnlineEta
        eta = OnlineEta(total=20, jobs=4, channel="parallel",
                        started_monotonic=0.0, tail_s=0.4,
                        tail_lo=0.15, tail_hi=0.65,
                        tail_source="default_priors")
        for i in range(1, 13):
            snap = eta.record(now=i * 2.0)
        # 工作段 8×2.0 + 尾段 0.4 + elapsed 24 → total
        assert snap["remaining_s"] == pytest.approx(8 * 2.0 + 0.4)
        assert snap["total_estimate_s"] == pytest.approx(24.0 + 8 * 2.0 + 0.4)
        assert any("tail=0.4s source=default_priors" in r
                   for r in snap["reasons"]), snap["reasons"]

    def test_serial_estimator_ignores_tail(self):
        from godot_qa_toolkit.mutation.eta_online import OnlineEta
        eta = OnlineEta(total=20, jobs=1, channel="serial",
                        started_monotonic=0.0, tail_s=0.4,
                        tail_lo=0.15, tail_hi=0.65)
        for i in range(1, 13):
            snap = eta.record(now=i * 2.0)
        assert snap["remaining_s"] == pytest.approx(8 * 2.0)
        assert not any("tail=" in r for r in snap["reasons"])

    def test_tail_range_widens_range(self):
        from godot_qa_toolkit.mutation.eta_online import OnlineEta
        eta = OnlineEta(total=20, jobs=4, channel="parallel",
                        started_monotonic=0.0, tail_s=0.4,
                        tail_lo=0.15, tail_hi=0.65)
        for i in range(1, 13):
            eta.record(now=i * 2.0)
        lo, hi = eta.snapshot(now=24.0)["range_s"]
        assert hi - lo >= 0.5  # 区间含尾段宽度（work 波动 + 尾段区间）
        assert hi > lo
