"""SEE-1831② 零行为拆分：worker 通道逐轮细节——verdict 行交换、readline 超时、worker 轮异常归类（含 `_WorkerDead` 哨兵与 GUT/补全失败归类）。这些纯函数不触 patch 名与 E2/E3 登记 list。自 mutate_runner.py 物理迁出，逻辑逐语句不变。"""

from __future__ import annotations

from godot_qa_toolkit.gherkin import OPS_VERSION

from godot_qa_toolkit.gherkin.mutate import Mutant

import select

class _WorkerDead(Exception):
    """worker 进程意外退出 / verdict 流中断——通道级 run_error。"""


def _readline_with_timeout(proc, timeout_s: float) -> str:  # noqa: ANN001
    """带超时的行读（MEDIUM-1）：select/poll 不可用的假 fd 直接走阻塞
    readline（测试 fake 恒即时回包，不受影响）；真进程超时抛
    _WorkerDead——挂死是通道级失败，不是可等待的慢。"""
    fd = proc.stdout
    raw = getattr(fd, "fileno", None)
    if raw is None:
        return fd.readline()  # 测试 fake：StringIO 无 fileno
    try:
        selectable = raw()
        ready, _, _ = select.select([selectable], [], [], timeout_s)
    except (OSError, ValueError, AttributeError):
        return fd.readline()  # fd 不可 select（重定向等）：诚实降级阻塞
    if not ready:
        raise _WorkerDead(
            f"worker verdict timeout after {timeout_s}s — hung mutant "
            f"round (harness deadlock?), execution chain untrusted")
    return fd.readline()


def _verdict_run_error(verdict: dict) -> str | None:
    """worker verdict 的执行链失真检查：显式 run_error / 哨兵② / 版本。"""
    err = verdict.get("run_error")
    if err is not None:
        return str(err)
    if int(verdict.get("executed", 0)) == 0:
        return ("sentinel check failed — worker executed 0 cases; "
                "execution chain untrusted")
    if verdict.get("ops_version") != OPS_VERSION:
        return (f"worker ops_version mismatch: "
                f"{verdict.get('ops_version')!r} != {OPS_VERSION!r}")
    return None


def _worker_kill_attribution_error(verdict: dict, rc: int,
                                   mutant: Mutant) -> str | None:
    """DEF-2 worker 侧：failing 集合必须含该 mutant 的 case 测试名。"""
    if rc == 0:
        return None
    failing = [str(x) for x in verdict.get("failing", [])]
    if mutant.case_test_name in failing:
        return None
    return (f"kill attribution failed — worker failing set "
            f"{sorted(failing)} does not name the mutated case "
            f"test {mutant.case_test_name!r}; execution chain "
            f"untrusted")


def _verdict_of(round_error: str | None, rc: int) -> str:
    if round_error is not None:
        return "run_error"
    return "killed" if rc != 0 else "survived"
