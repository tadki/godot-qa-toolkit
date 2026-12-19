"""SEE-1769 §SPEC-014：ETA 固定项扣除用对阶段键 `instrument_prepare`，
`runner._record_eta_actual` 与 `executor._impl_overhead` 两处扣除键集一致。

判据（J-023）：
- `stage_timings` 带 `instrument_prepare` 耗时时，这段耗时在 ETA 固定项
  里被扣除（不抬 leg_s / impl_overhead）；
- 两处扣除键集一致（单源常量）；
- 修前红：键名写成 `import_prepare` 时用例失败。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import executor, runner
from godot_qa_toolkit.mutation.stagetiming import ETA_FIXED_STAGE_KEYS


def test_fixed_stage_keys_single_source():
    """两处扣除键集引用同一单源常量，且含 `instrument_prepare`、不含
    `import_prepare`。"""
    assert "instrument_prepare" in ETA_FIXED_STAGE_KEYS
    assert "import_prepare" not in ETA_FIXED_STAGE_KEYS
    src_runner = Path(runner.__file__).read_text(encoding="utf-8")
    src_executor = Path(executor.__file__).read_text(encoding="utf-8")
    assert "ETA_FIXED_STAGE_KEYS" in src_runner
    assert "ETA_FIXED_STAGE_KEYS" in src_executor


def test_record_eta_actual_deducts_instrument_prepare(tmp_path):
    """`instrument_prepare` 在场时被扣除：leg_s 不再抬到含该段耗时。"""
    from godot_qa_toolkit.mutation.eta import load_file_leg

    proj = tmp_path
    target = proj / "src" / "target.gd"
    target.parent.mkdir(parents=True)
    target.write_text("extends Node\n", encoding="utf-8")
    res = "res://src/target.gd"
    # wall 10s，其中 instrument_prepare 占 6s，per_mutant 覆盖其余 4s
    # （7 个位点 × step 0.5 = 3.5，fixed = prepare 6 + 其他 0.5）。
    s = {"stage_timings": {"per_mutant": 3.5, "farm_provision": 0.5,
                           "baseline": 0.0, "prewarm": 0.0,
                           "instrument_prepare": 6.0, "gherkin_arm": 0.0,
                           "gut_full_arm": 0.0},
         "jobs": 8, "executed": 7, "baseline_reused": True}
    runner._record_eta_actual(s, 10.0, 8, str(proj), str(target))
    # 腿样本 leg_s = (10 - 6.5) / 7 ≈ 0.5——不含 prepare 段（若键名错写成
    # import_prepare，leg_s 会抬到 (10 - 0.5) / 7 ≈ 1.36）。
    assert s["eta_actual"]["scope"] == "command_wall"
    assert s["eta_actual"]["executed"] == 7
    doc = load_file_leg(str(proj), res)
    assert doc, "腿样本必须落盘"
    leg = doc[-1]
    assert leg["leg_s"] < 1.0, leg
    assert leg.get("step_s") == pytest.approx(0.5), leg
    # impl_overhead = wall - (executed×step + fixed) = 10 - (3.5+6.5) = 0
    assert leg.get("impl_overhead_s") == pytest.approx(0.0, abs=1e-6), leg


def test_impl_overhead_deducts_instrument_prepare():
    """executor 的 overhead 扣除同样消费 `instrument_prepare`。"""
    from godot_qa_toolkit.mutation.executor import _impl_overhead
    stage = {"per_mutant": 3.5, "baseline": 0.0, "farm_provision": 0.5,
             "prewarm": 0.0, "instrument_prepare": 6.0, "gherkin_arm": 0.0,
             "gut_full_arm": 0.0}
    envelope = {"stage_timings": stage}
    # wall 10 = work(ceil(7/8)=1×step 3.5) + fixed 6.5 → overhead 0
    out = _impl_overhead(envelope, wall=10.0, executed=7, jobs_eff=8,
                         step=3.5, tail=None)
    assert out == pytest.approx(0.0, abs=1e-6), out
