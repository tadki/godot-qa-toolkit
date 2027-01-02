"""SEE-1807 B06d-1：账本闭环腿门面（薄适配 runplan，measurement 域内）。

执行本体在 ``measurement/ledger_gut_leg.py``（插桩/非插桩 GUT 腿）与
``measurement/ledger_gherkin_leg.py``（Gherkin 腿）；本模块只保留
``LedgerLegRunner`` 公开门面（``ledger_cycle`` 注入面签名不变）与
``ran_test_pairs`` 公开解析原语。旧的逐脚本循环、``_auto_gut_workers``
自适应并发与裸线程扇出已删除（§SPEC-032：一进程一批，进程数==批数）。
"""

from __future__ import annotations

import re

from godot_qa_toolkit.gutexec.parse import strip_ansi
from godot_qa_toolkit.measurement import increment_runner as increment_runner
from godot_qa_toolkit.measurement import ledger_gherkin_leg, ledger_gut_leg
from godot_qa_toolkit.measurement.renew_runtime import (
    RenewCheckpoint as RenewCheckpoint,
    measure_machine_snapshot as measure_machine_snapshot,
)

__all__ = [
    "LedgerLegRunner",
    "ran_test_pairs",
]

_TEST_LINE_RE = re.compile(r"^[*-]\s+(test_\S+)")


def ran_test_pairs(gut_output: str) -> list:
    """剥 ANSI 后从 GUT 运行流解析 ``(script_res, test_name)`` 失败对去重排序列表。"""
    from godot_qa_toolkit.measurement.ledger_gut_leg import _scan_output_lines

    out: set = set()
    for current_script, stripped in _scan_output_lines("" if gut_output is None else str(gut_output)):
        m = _TEST_LINE_RE.match(stripped)
        if m and stripped.startswith("*") and current_script:
            out.add((current_script, m.group(1)))
    return sorted(out)


class LedgerLegRunner:
    """默认真实执行原语实现（闭环测试可传入实现同名方法的假 `runner` 替换）。"""

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, *,
                                 gut_dirs=None, run_uuid=None, recipe=None,
                                 env_extra=None, workers=None,
                                 renew_budget_s=None, machine_snapshot=None,
                                 slot_executor=None, xdg_factory=None,
                                 no_timeout=False, stall_s=60.0, templates=None,
                                 num_batches=None, leg_checkpoint=None,
                                 explicit_batch_sizes=None,
                                 measured_params=None):
        """插桩 GUT 腿（薄适配 runplan）：一次插桩一槽、每腿一冷进程精确批。

        ``workers`` 为并发宽（§SPEC-034：经统一计划控制实际批数与并发，传 1 恒串行）；
        ``no_timeout=True`` 时不施加墙钟超时（进展判定挂死）；``leg_checkpoint``
        为续跑断点（None 时无续跑）。
        """
        return ledger_gut_leg.run_instrumented(
            project_root, instrument_rels, script_names, timeout_s,
            gut_dirs=gut_dirs, run_uuid=run_uuid, recipe=recipe,
            env_extra=env_extra, shard_width=workers,
            num_batches=num_batches,
            renew_budget_s=renew_budget_s, machine_snapshot=machine_snapshot,
            slot_executor=slot_executor, xdg_factory=xdg_factory,
            no_timeout=no_timeout, stall_s=stall_s, templates=templates,
            leg_checkpoint=leg_checkpoint, explicit_batch_sizes=explicit_batch_sizes,
            measured_params=measured_params)

    def measure_gut_uninstrumented(self, project_root, script_rels,
                                   timeout_s, *, csv_log_path=None,
                                   gut_dirs=None, mark_current_test=True,
                                   workers=None, renew_budget_s=None,
                                   machine_snapshot=None, no_timeout=False,
                                   stall_s=60.0, leg_checkpoint=None):
        """非插桩腿：runplan 冷通道精确批（``test_mark`` 钩子、显式
        ``mark_current_test=True`` 语义保持 P9），不再逐脚本串行。"""
        return ledger_gut_leg.run_uninstrumented(
            project_root, script_rels, timeout_s, csv_log_path=csv_log_path,
            gut_dirs=gut_dirs, mark_current_test=mark_current_test,
            shard_width=workers, renew_budget_s=renew_budget_s,
            machine_snapshot=machine_snapshot, no_timeout=no_timeout,
            stall_s=stall_s, leg_checkpoint=leg_checkpoint)

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, *, run_uuid=None, recipe=None, shards=None,
                        renew_budget_s=None, machine_snapshot=None,
                        no_timeout=False, stall_s=60.0, templates=None,
                        num_batches=None, leg_checkpoint=None, leg_executor=None,
                        explicit_batch_sizes=None, measured_params=None):
        """Gherkin 腿（薄适配 runplan）：默认共享套件一次编译一次插桩按批并发，
        判定按 feature 精确归属（§SPEC-033）；注入假 runner 时走既有分 feature 口。"""
        return ledger_gherkin_leg.run_gherkin_legs(
            project_root, feature_keys, instrument_rels, timeout_s,
            run_uuid=run_uuid, recipe=recipe, shards=shards,
            renew_budget_s=renew_budget_s, machine_snapshot=machine_snapshot,
            no_timeout=no_timeout, stall_s=stall_s, templates=templates,
            num_batches=num_batches, leg_checkpoint=leg_checkpoint,
            leg_executor=leg_executor, explicit_batch_sizes=explicit_batch_sizes,
            measured_params=measured_params)
