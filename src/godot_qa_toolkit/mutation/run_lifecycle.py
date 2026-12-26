"""SEE-1772 §SPEC-007 I17：mutation run 生命周期公开单源。

reset_run_state：串行入口与 executor 共用的"run 从零"（清诊断累积面、
绑定 hang_registry、重置并装载 host_wait）——串行入口自 SEE-1814 起
即 executor.run_mutation_serial（CLI 层不再自带串行编排）。
project_run_diagnostics：串行入口与 executor 共用的尾投影（gut_diagnostics、
hang_events、host_wait 三键写入 summary）。
"""
from __future__ import annotations


def reset_run_state(project_root: str) -> None:
    """清诊断累积面、绑定 hang_registry、重置并装载 host_wait。

    串行入口（executor.run_mutation_serial）与并行入口
    （executor.run_mutation_files）共用；操作序列逐字一致。"""
    from godot_qa_toolkit.gutexec.diagnostics_ledger import clear as _ledger_clear
    _ledger_clear("mutation")
    import uuid
    from godot_qa_toolkit.mutation import hang_registry
    hang_registry.configure(project_root, uuid.uuid4().hex)
    from godot_qa_toolkit.mutation.host_wait import configure, reset_history
    reset_history()
    configure(project_root)


def project_run_diagnostics(summary: dict) -> None:
    """将 gut_diagnostics、hang_events、host_wait 三键投影进 summary。

    无诊断 / 无解析零键增量（与并行投影同口径）。"""
    from godot_qa_toolkit.gutexec.diagnostics_ledger import snapshot as _ledger_snapshot
    _diag = _ledger_snapshot("mutation")
    if _diag:
        summary["gut_diagnostics"] = _diag
    from godot_qa_toolkit.mutation import hang_registry
    _hrows = hang_registry.rows_this_run()
    if _hrows:
        summary["hang_events"] = _hrows
    from godot_qa_toolkit.mutation.host_wait import last_resolution
    _hw = last_resolution()
    if _hw:
        summary["host_wait"] = dict(_hw)
