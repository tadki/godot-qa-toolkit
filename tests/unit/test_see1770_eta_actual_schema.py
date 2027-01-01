"""SEE-1770 §SPEC-003：eta_actual 键集 schema 单源的防回归钉。

- schema 常量（``eta.ETA_ACTUAL_KEYS`` / ``ETA_ACTUAL_OPTIONAL_KEYS``）
  与 §SPEC-034 的 FULL_KEYS 逐键一致；
- ``make_eta_actual`` 是唯一构造点：base 键恒在、可选 dynamic 缺省不写键；
- 丢键场景：串行/并行写点的键面符合 schema；并行写点对分片透传的
  eta_actual 保原地变更语义（chunk 级 dynamic 在 run 级缺位时保留、
  缺 eta_actual 时补齐全键）；passthrough 对部分键 dict 不补造键。
"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

from godot_qa_toolkit.mutation import executor, merging, runner
from godot_qa_toolkit.mutation.eta import (ETA_ACTUAL_KEYS,
                                           ETA_ACTUAL_OPTIONAL_KEYS,
                                           make_eta_actual)

SPEC034_FULL_KEYS = {"scope", "wall_s", "channel", "jobs", "executed",
                     "baseline_source", "calibration_recorded"}


def test_schema_constant_matches_spec034():
    assert set(ETA_ACTUAL_KEYS) == SPEC034_FULL_KEYS
    assert set(ETA_ACTUAL_OPTIONAL_KEYS) == {"dynamic"}


def test_make_eta_actual_shape():
    ea = make_eta_actual(scope="command_wall", wall_s=1.0, channel="serial",
                         jobs=1, executed=2, baseline_source="cold",
                         calibration_recorded=True)
    assert set(ea) == set(ETA_ACTUAL_KEYS)
    ea_dyn = make_eta_actual(scope="command_wall", wall_s=1.0,
                             channel="serial", jobs=1, executed=2,
                             baseline_source="cold",
                             calibration_recorded=False,
                             dynamic={"final": {}})
    assert set(ea_dyn) == set(ETA_ACTUAL_KEYS) | {"dynamic"}
    assert ea_dyn["dynamic"] == {"final": {}}


def test_serial_writer_matches_schema(tmp_path):
    """串行写点：有在线快照 → 含 dynamic；无 → 不写该键（丢键场景）。"""
    proj = tmp_path
    target = proj / "src" / "target.gd"
    target.parent.mkdir(parents=True)
    target.write_text("extends Node\n", encoding="utf-8")
    base = {"stage_timings": {"per_mutant": 7.0, "farm_provision": 0.0,
                              "baseline": 0.0, "prewarm": 0.0,
                              "import_prepare": 0.0, "gherkin_arm": 0.0,
                              "gut_full_arm": 0.0},
            "jobs": 8, "executed": 7, "baseline_reused": True}
    s_dyn = dict(base, eta_dynamic={"checkpoints": {}, "final": {"jobs": 8}})
    runner_batch._record_eta_actual(s_dyn, 7.97, 8, str(proj), str(target))
    assert set(s_dyn["eta_actual"]) == (set(ETA_ACTUAL_KEYS)
                                        | set(ETA_ACTUAL_OPTIONAL_KEYS))
    s_plain = dict(base)
    runner_batch._record_eta_actual(s_plain, 7.97, 8, str(proj), str(target))
    assert set(s_plain["eta_actual"]) == set(ETA_ACTUAL_KEYS)
    assert "dynamic" not in s_plain["eta_actual"]


def _envelope(summary_extra: dict) -> dict:
    return {
        "results": [{"summary": dict({"executed": 17,
                                      "baseline_reused": True},
                                     **summary_extra)}],
        "stage_timings": {"per_mutant": 20.4, "baseline": 1.0},
        "jobs": 4,
        "disk_delta_bytes": 0,
        "stage_reconciliation": {"wall_s": 9.37},
        "pre_impl_s": 3.44,
    }


def test_parallel_writer_no_dynamic_key_when_dyn_none(tmp_path):
    """丢键场景：dyn=None（投影层未产出快照）→ eta_actual 不含 dynamic，
    其余全键；calibration_recorded 取 record_file_leg 真实返回。"""
    root = tmp_path
    target_abs = root / "src" / "target.gd"
    target_abs.parent.mkdir(parents=True)
    target_abs.write_text("extends Node\n", encoding="utf-8")
    envelope = _envelope({})
    executor._record_eta_actual_and_tail(envelope, envelope["results"],
                                         str(root), [str(target_abs)],
                                         None, [])
    ea = envelope["results"][0]["summary"]["eta_actual"]
    assert set(ea) == set(ETA_ACTUAL_KEYS)
    assert ea["channel"] == "parallel"
    assert ea["executed"] == 17


def test_parallel_writer_preserves_chunk_dynamic(tmp_path):
    """原地变更语义：chunk 透传的 eta_actual 只带 dynamic、dyn=None →
    dynamic 保留、run 级键补齐（不被整体替换丢弃）。"""
    root = tmp_path
    target_abs = root / "src" / "target.gd"
    target_abs.parent.mkdir(parents=True)
    target_abs.write_text("extends Node\n", encoding="utf-8")
    chunk_dynamic = {"checkpoints": {"n1": {"total_estimate_s": 3.0}}}
    envelope = _envelope({"eta_actual": {"dynamic": chunk_dynamic}})
    executor._record_eta_actual_and_tail(envelope, envelope["results"],
                                         str(root), [str(target_abs)],
                                         None, [])
    ea = envelope["results"][0]["summary"]["eta_actual"]
    assert set(ea) == set(ETA_ACTUAL_KEYS) | set(ETA_ACTUAL_OPTIONAL_KEYS)
    assert ea["dynamic"] == chunk_dynamic
    assert ea["channel"] == "parallel"
    assert ea["executed"] == 17


def test_passthrough_partial_eta_actual_not_augmented():
    """丢键场景：分片 eta_actual 部分键（如 {scope, wall_s}）经合并
    原样透传——passthrough 不补造键、不丢不增。"""
    cr = {"ok": True,
          "summary": {"eta_actual": {"scope": "command_wall",
                                     "wall_s": 8.1}}}
    agg = merging._new_file_agg("x.gd")
    merging._accumulate_chunk(agg, cr, merging._PASSTHROUGH_KEYS)
    assert agg["eta_actual"] == {"scope": "command_wall", "wall_s": 8.1}
