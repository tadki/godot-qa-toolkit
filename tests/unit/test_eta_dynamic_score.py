"""SEE-1754 §SPEC-021/023：动态 ETA 评分逻辑的单元契约。

评分是纯函数面（score_evidence / checkpoint_estimates）：真机 run 由
eta_dynamic_acceptance 采集证据，本文件用合成证据行钉评分判据——
- checkpoint 误差 = 产品内单调首跨快照 total_estimate_s vs
  真实退出外部墙钟 wall_external_s（§SPEC-023②/§SPEC-029：不受外部
  1s 采样粒度影响，参照与初始估计同为 command_wall）；
- 初始数值覆盖每通道 ≥2、数值全部 ≤30%（§SPEC-023①）；
- unavailable 初始是合规形态（不入数值覆盖、不罚）；
- run 级 timeline 由外部采样经读侧折叠 F 得出（只披露，不判分）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.integration.eta_dynamic_acceptance import dry_run_command, \
    run_level_timeline, score_evidence, _checkpoint_errors


def _internal_checkpoints(total_estimate: "dict[str, float]") -> dict:
    return {k: {"total_estimate_s": v, "checkpoint": k}
            for k, v in total_estimate.items()}


def _record(name: str, set_name: str, *, executed=20, wall=60.0,
            initial=55.0, cps: "dict[str, float] | None" = None,
            load=0.5, channel="serial", jobs=1) -> dict:
    cps = cps if cps is not None else {
        "n12": wall * 0.95, "p50": wall * 0.97, "p75": wall * 0.99}
    return {"name": name, "set": set_name, "channel": channel,
            "jobs": jobs, "executed": executed,
            "wall_external_s": wall,
            "code_head": "abc123",
            "initial_estimate_s": initial,
            "cal_snapshot_digest": "cc" * 8,
            "cal_priors_digest": "dd" * 8,
            # §SPEC-031 M7（二轮 #3）：初始 None = 原始具名 unavailable
            # （dry_eta.status=unavailable 且 reasons 非空——score 只认
            # 原始字段，派生标记不再豁免）
            "dry_eta": ({"status": "unavailable",
                         "reasons": ["no same-channel history"]}
                        if initial is None else {"status": "estimated"}),
            "initial_unavailable_named": initial is None,
            "checkpoints_internal": _internal_checkpoints(cps),
            "eta_actual": {"wall_s": wall,
                           "dynamic": {"checkpoints":
                                       _internal_checkpoints(cps)}},
            "loadavg_start": load, "loadavg_end": load}


class TestScoreHappyPath:
    def test_passing_set_both_channels_numeric(self):
        ev = []
        for i in range(3):
            ev.append(_record(f"cal-s-{i}", "calibration", channel="serial"))
            ev.append(_record(f"cal-p-{i}", "calibration",
                              channel="parallel", jobs=4))
        for i in range(3):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout",
                              channel="parallel", jobs=4))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "passed", result["failures"]
        assert result["numeric_initial_by_channel"] == {"serial": 3,
                                                        "parallel": 3}

    def test_one_unavailable_row_per_channel_is_compliant(self):
        """每通道 2 个数值 + 1 个 unavailable 初始 → 合规（§SPEC-023①）；
        unavailable 行的 checkpoints 照常评分（动态模型不受初始先验影响）。"""
        ev = [_record(f"cal-{i}", "calibration") for i in range(6)]
        for i in range(2):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout",
                              channel="parallel", jobs=4))
        unav_s = _record("hold-s-unav", "holdout", channel="serial",
                         initial=None)
        unav_p = _record("hold-p-unav", "holdout", channel="parallel",
                         jobs=4, initial=None)
        ev += [unav_s, unav_p]
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "passed", result["failures"]
        assert result["numeric_initial_by_channel"] == {"serial": 2,
                                                        "parallel": 2}


class TestScoreFailures:
    def test_numeric_coverage_below_two_per_channel(self):
        ev = []
        for i in range(3):
            unav = _record(f"hold-p-{i}", "holdout", channel="parallel",
                           jobs=4)
            unav["initial_estimate_s"] = None
            unav["checkpoints_internal"] = {}
            ev.append(unav)
        for i in range(3):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("numeric initial estimates for parallel: 0 < 2" in f
                   for f in result["failures"])

    def test_single_checkpoint_overrun_fails_without_mean_masking(self):
        """5/6 run 全绿，第 6 个只有 p75 单点超差 → failed（单点不达标即
        不通过；不被其余 run 的均值掩盖）。"""
        ev = [_record(f"hold-{i}", "holdout") for i in range(5)]
        bad_cps = {"n12": 60.0, "p50": 60.0, "p75": 90.0}  # p75: 50% 超差
        ev.append(_record("hold-5", "holdout", wall=60.0, initial=58.0,
                          cps=bad_cps))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("checkpoint p75" in f for f in result["failures"])
        assert not any("checkpoint n12" in f for f in result["failures"])

    def test_missing_checkpoint_fails(self):
        ev = [_record(f"hold-{i}", "holdout") for i in range(5)]
        ev.append(_record("hold-5", "holdout", wall=60.0, initial=58.0,
                          cps={"n12": 58.0, "p50": 59.0, "p75": None}))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("checkpoint p75 missing" in f
                   for f in result["failures"])

    def test_single_natural_load_window_reported_unmet(self):
        ev = [_record(f"hold-{i}", "holdout", load=0.5) for i in range(6)]
        result = score_evidence(ev, require_runs=6)
        assert result["verdict"] == "failed"
        assert any("natural load windows 1" in f for f in result["failures"])


class TestRunLevelTimeline:
    def test_parallel_shards_aggregate_completed_and_estimate(self):
        """分片 eta → run 级时间线：completed = Σ分片；total_estimate 由
        读侧折叠 F 给出（§SPEC-026 修正页 E，与产品 read_progress 同式），
        learning 期也用分片窗口实测速率外推剩余（learning 状态由 F 的
        status 披露，不冒充收敛）。"""
        shard = lambda w, e, c, r: {
            "elapsed_s": e, "completed": c, "total": 5,
            "remaining_s": r, "rate_sites_per_s": round(1.0 / 2.0, 3),
            "channel": "parallel", "worker": w}
        record = {
            "executed": 16, "wall_external_s": 60.0,
            "progress_samples": [
                {"observed_wall_s": 10.0, "eta": shard("w0", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w1", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w2", 10, 1, 8)},
                {"observed_wall_s": 10.0, "eta": shard("w3", 10, 1, 8)},
                {"observed_wall_s": 30.0, "eta": shard("w0", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w1", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w2", 30, 2, 6)},
                {"observed_wall_s": 30.0, "eta": shard("w3", 30, 2, 6)},
                {"observed_wall_s": 45.0, "eta": shard("w0", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w1", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w2", 45, 4, 2)},
                {"observed_wall_s": 45.0, "eta": shard("w3", 45, 4, 2)},
            ],
        }
        tl = run_level_timeline(record)
        assert [p["completed"] for p in tl] == [4, 8, 16]
        # F 每个采样 tick 都有值（learning 期用分片速率外推，如实披露）：
        # 速率 0.5 sites/s → 步频 2s；每 shard 剩 4/3/1 位点，排空取
        # 最大队列 + 尾段 0.4。
        assert tl[0]["total_estimate_s"] == pytest.approx(
            10.0 + 2.0 + 3 * 2.0 + 0.4, abs=0.3)
        assert tl[2]["total_estimate_s"] == pytest.approx(
            45.0 + 2.0 + 0.4, abs=0.3)
        assert tl[2]["total_estimate_s"] > 45.0


# ---------------------------------------------------------------------------
# §SPEC-029 修正页 A：同工作量 dry-run + 真实退出外部墙钟 + 统一参照
# ---------------------------------------------------------------------------

class TestSpec029CommandWall:
    def test_budget_parity_dry_run_uses_formal_budget(self):
        """验收 dry-run 与正式 run 完全相同的 --budget/位点集——不再按
        全量位点估、正式 run 预算截断（工作量错配抵消被拆除）。"""
        cmd = dry_run_command("/p/src/target.gd", "/p", jobs=4, budget=17)
        assert "--budget" in cmd
        assert cmd[cmd.index("--budget") + 1] == "17"
        assert "--dry-run" in cmd
        # 与正式 run 命令同形的其余参数
        assert cmd[cmd.index("--jobs") + 1] == "4"
        assert cmd[cmd.index("--select") + 1] == "full"

    def test_command_wall_reference_for_checkpoints(self):
        """初始与动态 checkpoint 统一 command_wall 参照：checkpoint 误差
        分母取真实退出外部墙钟，不再用 impl 段 eta_actual.wall_s。"""
        rec = {"wall_external_s": 13.012,
               "eta_actual": {"wall_s": 9.226},
               "checkpoints_internal": {
                   "n12": {"total_estimate_s": 12.7},
                   "p50": {"total_estimate_s": 12.8},
                   "p75": {"total_estimate_s": 12.9}}
               }
        cps = _checkpoint_errors(rec)
        for key, est in (("n12", 12.7), ("p50", 12.8), ("p75", 12.9)):
            expect = abs(est - 13.012) / 13.012
            assert cps[key] == pytest.approx(expect, abs=1e-6)
            # 若错用 impl 段分母，误差会 >10%（如 n12: 3.5/9.226=38%）
            assert cps[key] <= 0.10

    def test_initial_none_without_named_unavailable_fails(self):
        """§SPEC-031 M7（二轮 #3 修正）：豁免只认**原始 dry_eta**
        （status=unavailable 且 reasons 非空）——派生标记不再作为依据。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        r = _record("hold-p-bad", "holdout", channel="parallel", jobs=4,
                    initial=None)
        r["initial_unavailable_named"] = True   # 派生标记 true
        r.pop("dry_eta", None)                  # 但原始 dry_eta 缺失
        ev.append(r)
        for i in range(2):
            ev.append(_record(f"hold-s-{i}", "holdout",
                              channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout", channel="parallel",
                              jobs=4))
        ev.append(_record("hold-s-x", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("without named unavailable" in f
                   for f in result["failures"])

    def test_initial_none_raw_dry_eta_not_named_fails(self):
        """原始 dry_eta 在场但 status != unavailable（或 reasons 空）
        → failed；派生标记 true 也不豁免。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        r = _record("hold-p-bad", "holdout", channel="parallel", jobs=4,
                    initial=None)
        r["initial_unavailable_named"] = True
        r["dry_eta"] = {"status": "estimated", "reasons": []}
        ev.append(r)
        r2 = _record("hold-s-bad", "holdout", channel="serial",
                     initial=None)
        r2["dry_eta"] = {"status": "unavailable", "reasons": []}  # 空 reasons
        ev.append(r2)
        for i in range(3):
            ev.append(_record(f"hold-p-x{i}", "holdout", channel="parallel",
                              jobs=4))
            ev.append(_record(f"hold-s-x{i}", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        named_failures = [f for f in result["failures"]
                          if "without named unavailable" in f]
        assert len(named_failures) == 2, named_failures

    def test_initial_none_raw_named_passes_without_derived_flag(self):
        """原始具名在场（派生标记缺失）→ 仍豁免（只认原始）。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        r = _record("hold-p-ok", "holdout", channel="parallel", jobs=4,
                    initial=None)
        r.pop("initial_unavailable_named", None)  # 派生标记缺失
        ev.append(r)
        for i in range(2):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
            ev.append(_record(f"hold-p-{i}", "holdout", channel="parallel",
                              jobs=4))
        ev.append(_record("hold-s-ok", "holdout", channel="serial",
                          initial=None))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert not any("without named unavailable" in f
                       for f in result["failures"])

    def test_holdout_snapshot_digest_mismatch_fails(self):
        """§SPEC-031 H5：hold-out 各 run 消费的 calibration 快照摘要不一致
        = 污染 → failed。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        for i, snap in enumerate(("aa" * 8, "aa" * 8, "bb" * 8,
                                  "aa" * 8, "aa" * 8, "aa" * 8)):
            r = _record(f"hold-p-{i}", "holdout", channel="parallel",
                        jobs=4)
            r["cal_snapshot_digest"] = snap
            r["cal_priors_digest"] = "dd" * 8
            ev.append(r)
        for i in range(6):
            r = _record(f"hold-s-{i}", "holdout", channel="serial")
            r["cal_snapshot_digest"] = "aa" * 8
            ev.append(r)
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("differing calibration snapshots" in f
                   for f in result["failures"])

    def test_holdout_uniform_snapshot_passes(self):
        """§SPEC-031 H5 正例：全部 hold-out 同一冻结快照摘要 → 不因快照
        判 failed。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        for i in range(3):
            r = _record(f"hold-s-{i}", "holdout", channel="serial")
            r["cal_snapshot_digest"] = "cc" * 8
            r["cal_priors_digest"] = "dd" * 8
            ev.append(r)
        for i in range(3):
            r = _record(f"hold-p-{i}", "holdout", channel="parallel",
                        jobs=4)
            r["cal_snapshot_digest"] = "cc" * 8
            r["cal_priors_digest"] = "dd" * 8
            ev.append(r)
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "passed", result["failures"]

    def test_missing_or_partial_digests_fail(self):
        """§SPEC-031（二轮 #3）：快照摘要全缺或部分缺一律 failed；
        cost-priors 摘要缺失同样 failed。"""
        ev = [_record(f"cal-{i}", "calibration") for i in range(6)]
        for i in range(6):
            r = _record(f"hold-p-{i}", "holdout", channel="parallel",
                        jobs=4)
            if i < 3:
                r["cal_snapshot_digest"] = "ee" * 8
                r["cal_priors_digest"] = "ff" * 8
            else:
                r.pop("cal_snapshot_digest")
                r.pop("cal_priors_digest")
            ev.append(r)
        for i in range(6):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert any("快照摘要缺失" in f for f in result["failures"])

    def test_code_head_missing_or_mixed_fails(self):
        """§SPEC-031（二轮 #3）：code_head unknown/缺失/混合 → failed。"""
        ev = []
        for i in range(6):
            ev.append(_record(f"cal-{i}", "calibration"))
        r = _record("hold-p-0", "holdout", channel="parallel", jobs=4)
        r["code_head"] = "unknown"
        ev.append(r)
        variants = [None, "", "missing-digest-case"]
        for k, head in enumerate(variants):
            rr = _record(f"hold-p-x{k}", "holdout", channel="parallel",
                         jobs=4)
            if head == "missing-digest-case":
                rr.pop("code_head")
            else:
                rr["code_head"] = head
            ev.append(rr)
        for i in range(2):
            ev.append(_record(f"hold-p-{i}", "holdout", channel="parallel",
                              jobs=4))
        for i in range(6):
            ev.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert any("code_head" in f for f in result["failures"])
        # 混合头
        ev2 = [_record(f"cal-{i}", "calibration") for i in range(6)]
        h1 = _record("hold-p-0", "holdout", channel="parallel", jobs=4)
        h2 = _record("hold-p-1", "holdout", channel="parallel", jobs=4)
        h2["code_head"] = "different"
        ev2 += [h1, h2]
        for i in range(6):
            ev2.append(_record(f"hold-s-{i}", "holdout", channel="serial"))
        result2 = score_evidence(ev2, require_runs=6,
                                 require_load_windows=False)
        assert any("code_head" in f for f in result2["failures"])

    def test_code_head_all_missing_fails(self):
        """Atlas 探针形态的确定性回归（二轮 #3 的 str() 包装缺陷会把缺失
        变成字符串 "None" 混过全同检查）：**全部**证据（含校准集）缺
        code_head 时，heads={None} 不是「一个非空非 unknown 字符串」→
        必须 failed；str() 包装的回归会得到 {"None"} 均匀集合而误放行
        （verdict=passed）。"""
        ev = []
        for i in range(6):
            r = _record(f"cal-{i}", "calibration")
            r.pop("code_head")
            ev.append(r)
        for i in range(3):
            r = _record(f"hold-s-{i}", "holdout", channel="serial")
            r.pop("code_head")
            ev.append(r)
        for i in range(3):
            r = _record(f"hold-p-{i}", "holdout", channel="parallel",
                        jobs=4)
            r.pop("code_head")
            ev.append(r)
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed", result["failures"]
        assert any("code_head" in f for f in result["failures"])

    def test_holdout_gates_sites_and_run_count(self):
        """数量门逐项钉死：hold-out 有效位点 <16 具名失败；条数不足
        require_runs 具名失败——两道门各自被关掉时对应失败行消失。"""
        ev = [_record(f"cal-{i}", "calibration") for i in range(6)]
        short = _record("hold-short", "holdout")
        short["executed"] = 10
        ev.append(short)
        result = score_evidence(ev, require_runs=6,
                                require_load_windows=False)
        assert result["verdict"] == "failed"
        assert any("valid sites 10 < 16" in f for f in result["failures"])
        assert any("hold-out runs 1 < require_runs 6" in f
                   for f in result["failures"])


# ---------------------------------------------------------------------------
# §SPEC-033 最小修复：_cli_score 命令级回归（tuple 键 → json.dumps
# TypeError 曾使 score rc=1 且不产出 score 文件）
# ---------------------------------------------------------------------------

def test_cli_score_json_serializable_and_rc(tmp_path):
    """齐套可通过证据 → _cli_score rc=0 且 score 文件实际产出、json.load
    可读（单组摘要：tuple 键修复的确定性回归）。"""
    import subprocess
    import sys
    ev_dir = tmp_path / "ev"
    ev_dir.mkdir()
    schema = "gqt-eta-dynamic-evidence/1"
    for i in range(6):
        (ev_dir / f"cal-{i}.json").write_text(json.dumps(
            dict(_record(f"cal-{i}", "calibration"),
                 schema=schema)), encoding="utf-8")
    for i in range(3):
        (ev_dir / f"hold-s-{i}.json").write_text(json.dumps(
            dict(_record(f"hold-s-{i}", "holdout", channel="serial",
                         load=0.5), schema=schema)), encoding="utf-8")
        (ev_dir / f"hold-p-{i}.json").write_text(json.dumps(
            dict(_record(f"hold-p-{i}", "holdout", channel="parallel",
                         jobs=4, load=4.5), schema=schema)),
            encoding="utf-8")
    repo = Path(__file__).resolve().parents[2]
    schema = "gqt-eta-dynamic-evidence/1"
    proc = subprocess.run(
        [sys.executable, "-m", "tests.integration.eta_dynamic_acceptance",
         "score", "--evidence", str(ev_dir), "--require-runs", "6",
         "--max-initial-error", "0.30", "--max-online-error", "0.10"],
        capture_output=True, text=True, cwd=str(tmp_path),
        env={"PYTHONPATH": str(repo / "src") + ":" + str(repo),
             "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out_file = tmp_path / "build" / "eta-dynamic-score.json"
    assert out_file.is_file(), "score 文件未产出"
    doc = json.loads(out_file.read_text(encoding="utf-8"))  # json.load 可读
    assert doc["verdict"] == "passed"
    keys = list(doc["calibration_snapshot_digests"])
    assert keys and all("file-timing=" in k and "cost-priors=" in k
                        for k in keys)  # 两类摘要可辨识


def test_cli_score_multi_digest_groups_and_failure_rc(tmp_path):
    """多组摘要（键可辨识、不合并）+ 失败证据 → rc=1；两组摘要键均可
    JSON 序列化（多组回归）。"""
    import subprocess
    import sys
    ev_dir = tmp_path / "ev"
    ev_dir.mkdir()
    schema = "gqt-eta-dynamic-evidence/1"
    for i in range(6):
        (ev_dir / f"cal-{i}.json").write_text(json.dumps(
            dict(_record(f"cal-{i}", "calibration"),
                 schema=schema)), encoding="utf-8")
    # 多组摘要：3 条一组、3 条另一组（校准集单档 → 自然负载窗不触发）
    for i, snap in enumerate(("aa" * 8, "aa" * 8, "aa" * 8,
                              "bb" * 8, "bb" * 8, "bb" * 8)):
        r = _record(f"hold-s-{i}", "holdout", channel="serial")
        r["cal_snapshot_digest"] = snap
        r["cal_priors_digest"] = "dd" * 8
        r["schema"] = schema
        (ev_dir / f"hold-s-{i}.json").write_text(json.dumps(r),
                                                 encoding="utf-8")
    for i in range(6):
        r = _record(f"hold-p-{i}", "holdout", channel="parallel", jobs=4,
                    initial=None)
        r["dry_eta"] = {"status": "unavailable", "reasons": ["no hist"]}
        r["schema"] = schema
        (ev_dir / f"hold-p-{i}.json").write_text(json.dumps(r),
                                                 encoding="utf-8")
    repo = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-m", "tests.integration.eta_dynamic_acceptance",
         "score", "--evidence", str(ev_dir), "--require-runs", "6",
         "--max-initial-error", "0.30", "--max-online-error", "0.10"],
        capture_output=True, text=True, cwd=str(tmp_path),
        env={"PYTHONPATH": str(repo / "src") + ":" + str(repo),
             "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    # 初始并行数值覆盖 0 < 2 → failed rc=1；但 score 文件仍产出且可读
    assert proc.returncode == 1, proc.stdout + proc.stderr
    out_file = tmp_path / "build" / "eta-dynamic-score.json"
    assert out_file.is_file()
    doc = json.loads(out_file.read_text(encoding="utf-8"))
    assert doc["verdict"] == "failed"
    keys = list(doc["calibration_snapshot_digests"])
    # 三组摘要（aa/bb 来自 serial、cc 为 _record 默认）各自成键、可辨识
    assert len(keys) == 3
    assert all("file-timing=" in k and "cost-priors=" in k for k in keys)


def test_run_all_skip_existing_refuses_head_mismatch_and_force_resamples(
        tmp_path, monkeypatch, capsys):
    """§SPEC-031 证据绑定代码头（run-all 命令级）：skip-existing 只接受
    **头一致**的存量证据——头不一致 → REFUSE rc=2；``--force`` 必须绕过
    skip-existing 真重采（prepare_set 被触达）。rev-parse 以替身提供假头
    （副本无 .git；本测试只探 refusal 判定逻辑，不触引擎）。"""
    import subprocess
    import types
    from tests.integration import eta_dynamic_acceptance as acc
    ev = tmp_path / "ev"
    ev.mkdir()
    names = ["calibration-serial-00", "calibration-serial-01",
             "calibration-serial-02", "calibration-parallel-03",
             "calibration-parallel-04", "calibration-parallel-05",
             "holdout-serial-06", "holdout-parallel-07",
             "holdout-serial-08", "holdout-parallel-09",
             "holdout-serial-10", "holdout-parallel-11"]
    schema = "gqt-eta-dynamic-evidence/1"
    for name in names:
        set_name = "calibration" if name.startswith("cal") else "holdout"
        (ev / f"{name}.json").write_text(json.dumps(
            dict(_record(name, set_name), schema=schema,
                 code_head="cafehead")), encoding="utf-8")
    monkeypatch.setattr(
        acc, "prepare_set",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("skip 路径不得触发 prepare_set")))
    fake = subprocess.CompletedProcess(args=[], returncode=0,
                                       stdout="cafehead\n", stderr="")
    monkeypatch.setattr(
        acc, "subprocess",
        types.SimpleNamespace(
            run=lambda *a, **k: fake,
            TimeoutExpired=subprocess.TimeoutExpired))

    def _args(force=False):
        return types.SimpleNamespace(workroot=str(tmp_path / "w"),
                                     evidence=str(ev), godot="godot-dummy",
                                     gut_dir=None, force=force)

    assert acc._cli_run_all(_args()) == 0  # 头全部一致：12 条 skip，零重采
    bad = ev / "holdout-serial-06.json"
    doc = json.loads(bad.read_text(encoding="utf-8"))
    doc["code_head"] = "olderhead"
    bad.write_text(json.dumps(doc), encoding="utf-8")
    assert acc._cli_run_all(_args()) == 2
    assert "REFUSE skip-existing" in capsys.readouterr().out
    doc["code_head"] = "cafehead"
    bad.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(AssertionError):
        acc._cli_run_all(_args(force=True))  # force 绕过 skip → 真重采
