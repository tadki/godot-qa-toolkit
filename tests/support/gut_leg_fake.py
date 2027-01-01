"""SEE-1838 第④批共享腿替身适配器（方案 §3.2：登记接缝 ``cold.run_once``）。

为什么放这里：改写一/二/三批都把「GUT 腿替身」装在登记接缝
``godot_qa_toolkit.gutexec.cold.run_once`` 上（登记表免判，不进补丁门），
替身只消费 ``RunRequest``、产出 ``RunResult`` 或抛出与真实 ``run_once``
一致的异常（``TimeoutExpired`` 当 ``request.raise_on_timeout=True``）；
不 spawn 任何进程、不写任何生产内部私有缝。存量 ``_run_gut_on_project``
三元参数 ``(project_root, timeout_s, tests_glob) -> (rc, tail)`` 假函数由
``wrap_gut_fake`` 转接成 ``RunRequest -> RunResult``，签名不匹配时只用
``inspect.signature`` 试绑定（不捕获被调函数体内的 TypeError）。
"""
from __future__ import annotations

import inspect
import subprocess
from collections.abc import Callable

from godot_qa_toolkit.gutexec.types import RunRequest, RunResult


def status_for_rc(rc: int | None, default: str | None = None) -> str:
    if default is not None:
        return default
    if rc is None:
        return "timeout"
    return "passed" if rc == 0 else "failed"


def make_leg_result(rc: int | None, tail: str = "", *,
                    status: str | None = None,
                    stdout: str | None = None, stderr: str = "",
                    tests_ran: int | None = None,
                    pass_count: int | None = None,
                    fail_count: int | None = None,
                    label: str | None = None) -> RunResult:
    """构造 ``RunResult``：``tail`` 与旧 ``(rc, tail)`` 契约逐位一致，
    ``stdout`` 缺省同步 tail 以便诊断面读到同一输出流。"""
    text = tail if tail is not None else ""
    # stdout 默认留空：旧假函数绕过外壳的 note_shell_diagnostics（读 stdout/stderr
    # 落诊断台账），只有 tail 旧契约需要逐位保持；需测诊断面的用例显式传 stdout。
    return RunResult(
        status=status_for_rc(rc, status), rc=rc, tail=text,
        stdout=(stdout or ""), stderr=stderr or "",
        transport="cold", source="text", tests_ran=tests_ran,
        pass_count=pass_count, fail_count=fail_count, label=label)


def coerce_result(value, request: RunRequest | None = None) -> RunResult:
    """把旧假函数返回值（RunResult / (rc, tail) / (rc, tail, status) /
    CompletedProcess / int）规整为 RunResult；异常不由这里吞。"""
    if isinstance(value, RunResult):
        return value
    label = request.label if request is not None else None
    if isinstance(value, subprocess.CompletedProcess):
        text = (value.stdout or "") + (value.stderr or "")
        return make_leg_result(value.returncode, text,
                               stdout=value.stdout or "",
                               stderr=value.stderr or "", label=label)
    if isinstance(value, int) and not isinstance(value, bool):
        return make_leg_result(value, "", label=label)
    if isinstance(value, (tuple, list)):
        if len(value) == 2:
            rc, tail = value
            return make_leg_result(rc, tail, label=label)
        if len(value) == 3:
            rc, tail, st = value
            return make_leg_result(rc, tail, status=st, label=label)
    raise TypeError(f"leg fake returned unsupported shape: {type(value)!r}")


def _call_legacy(fn: Callable, project_root, timeout_s, tests_glob):
    """按签名试绑定参数——只用 bind 判定（不执行函数体），因此函数体内
    抛出的 TypeError 原样上抛，绝不因参数试错被吞掉。"""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(project_root, timeout_s, tests_glob)
    candidates = (
        ((project_root, timeout_s, tests_glob), {}),
        ((project_root, timeout_s), {"tests_glob": tests_glob}),
        ((project_root,), {"timeout_s": timeout_s, "tests_glob": tests_glob}),
        ((), {"project_root": project_root, "timeout_s": timeout_s,
              "tests_glob": tests_glob}),
        ((project_root, timeout_s), {}),
        ((), {"timeout_s": timeout_s, "tests_glob": tests_glob}),
        ((project_root,), {"tests_glob": tests_glob}),
        ((), {"tests_glob": tests_glob}),
        ((), {"timeout_s": timeout_s}),
        ((), {}),
    )
    for args, kwargs in candidates:
        try:
            sig.bind(*args, **kwargs)
        except TypeError:
            continue
        return fn(*args, **kwargs)
    raise TypeError(f"leg fake signature cannot bind: {sig}")


def run_hooks(request: RunRequest) -> None:
    """真实 ``run_once`` 在拉起前顺序执行 ``pre_run_scripts``；腿替身
    保留这一副作用契约，让插桩/布线类测试走到同一时序点。"""
    for hook in request.pre_run_scripts:
        hook()


def wrap_gut_fake(fn: Callable) -> Callable[[RunRequest], RunResult]:
    """把旧 ``_run_gut_on_project`` 假函数转接成 ``cold.run_once`` 腿替身。"""
    def leg_fake(request: RunRequest):
        run_hooks(request)
        tg = request.selection.tests_glob if request.selection is not None else None
        out = _call_legacy(fn, request.project_root, request.timeout_s, tg)
        return coerce_result(out, request)
    return leg_fake


class LegScript:
    """脚本化腿替身：按序消费给定的返回项（元组或 ``RunResult``）或异常实例，
    记录收到的 ``RunRequest`` 供结果断言；序列耗尽后重放最后一项（与
    「基线一次、mutant 多次」常见假函数行为对齐，亦可用 repeat_last=False
    让越界显式 AssertionError 报错）。"""

    def __init__(self, items: list, *, repeat_last: bool = True,
                 timeout_exception: bool = True):
        self.items = list(items)
        self.repeat_last = repeat_last
        self.timeout_exception = timeout_exception
        self.requests: list[RunRequest] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    def __call__(self, request: RunRequest):
        self.requests.append(request)
        run_hooks(request)
        idx = min(len(self.requests) - 1, len(self.items) - 1)
        if not self.items or (not self.repeat_last and
                              len(self.requests) > len(self.items)):
            raise AssertionError(
                f"LegScript exhausted at call {len(self.requests)}")
        item = self.items[idx]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, type) and issubclass(item, BaseException):
            raise item()
        return coerce_result(item, request)


def timeout_error(project_root: str = "", timeout_s: float = 1.0):
    """构造与真实 ``cold.run_once`` 在 ``raise_on_timeout=True`` 时相同的
    ``subprocess.TimeoutExpired`` 异常实例。"""
    return subprocess.TimeoutExpired(cmd=["godot"], timeout=timeout_s)
