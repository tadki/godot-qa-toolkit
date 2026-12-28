"""perf 快照夹具（纯移动自 test_see1717_gut_diagnostics）。"""

from __future__ import annotations

from godot_qa_toolkit.gutexec import perf


def fix_abundant_snapshot(monkeypatch):
    """SEE-1809 R4：真机例固定充足快照（公开缝）——显式 `--jobs 4` 的
    通道/分片形态不再随门内负载波动（钳制契约本身由「动态上限+具名
    披露」用例另行钉）。断言面零变化。
    SEE-1822：核数与 conftest §SPEC-024 同口径**钉常量 16**（宿主无关）
    ——核数随 `os.cpu_count()` 时 4 核宿主的 CPU 维预算会把 4 片钳成
    单片退冷通道（scripts_dropped 消失）；小核数公式验证走
    `conftest.pin_perf_cores` 换缝，不在此处。"""
    import time as _time

    def _abundant():
        return {"sampled_at": _time.time(), "mem_total_mib": 262144,
                "mem_available_mib": 245760,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0,
                "cores": 16}
    monkeypatch.setattr(perf, "sample_snapshot", _abundant)
    perf.reset_snapshot_cache()
