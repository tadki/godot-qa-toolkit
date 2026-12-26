"""SEE-1720 H-7 — measure diagnose stage 腿的引擎超时/异常路径回归。

M-2 余量② 在 `_diagnose_run_flags_leg` 的 try/except **之后**读了
`r`（leg_cap_status），引擎腿抛 MeasurementError（超时、二进制不可用）
时 `r` 未绑定 → UnboundLocalError，stage 腿不再返回 `timed_out=True`。
master 契约：引擎腿超时 → `(True, 文案, None, 墙钟)`，不向上抛。
"""


from __future__ import annotations

import subprocess

from godot_qa_toolkit.measurement import diagnose


def test_diagnose_stage_leg_timeout_returns_named_tuple(tmp_path,
                                                        monkeypatch):
    """引擎腿抛 MeasurementError（超时形态）→ 返回
    (True, 含超时文案的输出, None, 墙钟)，不向上抛。"""
    (tmp_path / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")

    def _timeout_leg(root, args, timeout_s):
        raise diagnose.MeasurementError(
            "GUT timed out after 60s (args: -gdir=res://tests/)")

    monkeypatch.setattr(diagnose, "_run_one_gut", _timeout_leg)
    timed_out, out, rc, wall = diagnose._diagnose_run_flags_leg(
        tmp_path, [], 60, backup_dir=tmp_path,
        started={"files": {}, "project_godot": "config_version=5\n"},
        instrumented={})
    assert timed_out is True
    assert rc is None
    assert "timed out" in out
    assert wall >= 0.0


def test_diagnose_stage_leg_binary_failure_returns_named_tuple(
        tmp_path, monkeypatch):
    """二进制不可用形态（MeasurementError 带因）→ 同契约不抛。"""
    import subprocess as _sp

    (tmp_path / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")

    cause = _sp.CalledProcessError(1, ["godot"])

    class _GutTimeout(diagnose.MeasurementError):
        pass

    def _dead_binary(root, args, timeout_s):
        raise _GutTimeout(
            "GUT runner unusable") from _sp.SubprocessError(cause)

    monkeypatch.setattr(diagnose, "_run_one_gut", _dead_binary)
    timed_out, out, rc, wall = diagnose._diagnose_run_flags_leg(
        tmp_path, [], 60, backup_dir=tmp_path,
        started={"files": {}, "project_godot": "config_version=5\n"},
        instrumented={})
    assert timed_out is True
    assert rc is None
