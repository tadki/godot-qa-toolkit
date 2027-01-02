"""test_mutation_eta_see1754 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1754 §SPEC-001～006：dry-run 静态 ETA 的契约 / 静态性 / 主导因素 /
校准回填 / stderr 披露 / 真实 hold-out 准确率。
"""



from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

from tests.unit.eta_fixtures import (  # noqa: F401
    _dry_run,
    _ident,
    _load_holdout,
    _write_project,
    dry_proj,
    HOLDOUT_FIXTURE,
)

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
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"

IDENT = "test_x.gd::t1"



SRC = ("extends Node\n"
       "\n"
       "func damage(amount: int = 5 - 1) -> int:\n"
       "\treturn amount - 2 * 3\n")



HOLDOUT_FIXTURE = Path(__file__).parent / "fixtures" / \
    "eta_holdout_see1736.json"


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
        runner_batch._record_eta_actual(s, 7.97, 8, str(proj), str(target))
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
            instrumentable={"calc.gd": [3]}, identity=_ident(proj))
        state = {"n": 0}

        def kill_all(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "baseline ok")
            return (1, KILL_TAIL)

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(kill_all))
        command_started = time.monotonic() - 3.79  # 模拟 CLI 已跑 3.79s
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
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


