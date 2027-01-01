"""SEE-1754 §SPEC-034：summary.eta_actual 键集一致性（串行/并行/卡尺）。

并行编排 envelope 与卡尺的 ``summary.eta_actual`` 至少含
``scope/wall_s/channel/jobs/executed/baseline_source/calibration_recorded``
（串行由 ``runner_batch._record_eta_actual`` 同源产出）；字段来自真实 run；
``calibration_recorded`` 取 ``record_file_leg`` 真实返回（成功/失败两向）；
``merging._PASSTHROUGH_KEYS`` 含 ``eta_actual``（合并不丢键）。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import json

import pytest

from godot_qa_toolkit.mutation import executor, merging, runner
from godot_qa_toolkit.mutation.eta import load_file_leg, record_file_leg

FULL_KEYS = {"scope", "wall_s", "channel", "jobs", "executed",
             "baseline_source", "calibration_recorded"}


def test_parallel_envelope_eta_actual_full_keys(tmp_path):
    """并行 envelope：eta_actual 键集齐全，字段来自真实 run（执行数、
    基线复用、校准落盘成功 → calibration_recorded=True）。"""
    root = tmp_path
    target_abs = root / "src" / "target.gd"
    target_abs.parent.mkdir(parents=True)
    target_abs.write_text("extends Node\n", encoding="utf-8")
    res = "res://src/target.gd"
    record_file_leg(str(root), res, {"leg_s": 0.5, "channel": "parallel",
                                     "at": 1.0})
    history = [{"elapsed_s": 10.79, "completed": 4, "total": 4,
                "worker": "w0"}]
    envelope = {
        "results": [{"summary": {"eta_dynamic": {
            "checkpoints": {}, "final": {"jobs": 4}, "worker": "w0",
            "history": history}, "executed": 17,
            "baseline_reused": True}}],
        "stage_timings": {"per_mutant": 20.4, "baseline": 1.0},
        "jobs": 4,
        "disk_delta_bytes": 0,
        "stage_reconciliation": {"wall_s": 9.37},
        "pre_impl_s": 3.44,
    }
    executor._project_single_file(envelope, [str(target_abs)], str(root))
    ea = envelope["results"][0]["summary"]["eta_actual"]
    assert FULL_KEYS <= set(ea)
    assert "dynamic" in ea
    assert ea["scope"] == "command_wall"
    assert ea["wall_s"] == pytest.approx(9.37)
    assert ea["channel"] == "parallel"
    assert ea["jobs"] == 4
    assert ea["executed"] == 17
    assert ea["baseline_source"] == "reused"  # 与实际复用一致
    assert ea["calibration_recorded"] is True  # 落盘成功 → 真实返回


def test_parallel_envelope_calibration_failure_false(tmp_path, monkeypatch):
    """校准落盘失败（record_file_leg 返回 False）→
    calibration_recorded=False——不恒 true、不猜测。"""
    root = tmp_path
    target_abs = root / "src" / "target.gd"
    target_abs.parent.mkdir(parents=True)
    target_abs.write_text("extends Node\n", encoding="utf-8")
    history = [{"elapsed_s": 10.79, "completed": 4, "total": 4,
                "worker": "w0"}]
    envelope = {
        "results": [{"summary": {"eta_dynamic": {
            "checkpoints": {}, "final": {"jobs": 4}, "worker": "w0",
            "history": history}, "executed": 17,
            "baseline_reused": False}}],
        "stage_timings": {"per_mutant": 20.4}, "jobs": 4,
        "disk_delta_bytes": 0,
        "stage_reconciliation": {"wall_s": 9.37},
        "pre_impl_s": 3.44,
    }
    monkeypatch.setattr(
        "godot_qa_toolkit.mutation.eta.record_file_leg",
        lambda *a, **k: False)
    executor._project_single_file(envelope, [str(target_abs)], str(root))
    ea = envelope["results"][0]["summary"]["eta_actual"]
    assert FULL_KEYS <= set(ea)
    assert ea["calibration_recorded"] is False
    assert ea["baseline_source"] == "cold"  # 与实际（未复用）一致


def test_serial_eta_actual_full_keys(tmp_path):
    """串行（runner_batch._record_eta_actual，卡尺经同函数）：键集与并行一致。"""
    from godot_qa_toolkit.timing import project_relative
    proj = tmp_path
    target = proj / "src" / "target.gd"
    target.parent.mkdir(parents=True)
    target.write_text("extends Node\n", encoding="utf-8")
    res = "res://src/target.gd"
    s = {"stage_timings": {"per_mutant": 7.0, "farm_provision": 0.0,
                           "baseline": 0.0, "prewarm": 0.0,
                           "import_prepare": 0.0, "gherkin_arm": 0.0,
                           "gut_full_arm": 0.0},
         "jobs": 8, "executed": 7, "baseline_reused": True,
         "eta_dynamic": {"checkpoints": {"n12": {"total_estimate_s": 8.0}},
                         "final": {"jobs": 8}}}
    runner_batch._record_eta_actual(s, 7.97, 8, str(proj), str(target),
                              pre_impl_s=3.44)
    ea = s["eta_actual"]
    assert FULL_KEYS <= set(ea)
    assert "dynamic" in ea
    assert ea["channel"] == "parallel"  # jobs_eff=8 → 并行通道
    assert ea["executed"] == 7
    assert ea["baseline_source"] == "reused"
    assert ea["calibration_recorded"] is True
    # 落盘样本（同文件）确实在场
    assert load_file_leg(str(proj), res)


def test_merging_passthrough_keeps_eta_actual():
    """§SPEC-034：分片 eta_actual 经合并不丢键（passthrough 含该键）。"""
    assert "eta_actual" in merging._PASSTHROUGH_KEYS
    cr = {"ok": True,
          "summary": {"eta_actual": {"scope": "command_wall",
                                     "wall_s": 8.1}}}
    # agg 初值用 merging._new_file_agg（与 _merge_results 同形）
    agg = merging._new_file_agg("x.gd")
    merging._accumulate_chunk(agg, cr, merging._PASSTHROUGH_KEYS)
    assert agg["eta_actual"] == {"scope": "command_wall", "wall_s": 8.1}
