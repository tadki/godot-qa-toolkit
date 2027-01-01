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
import sys
import time
import weakref
from collections.abc import Callable

from pathlib import Path

import godot_qa_toolkit.gutexec.cold as _cold_mod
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


def _call_baseline_legacy(fn: Callable, root, tests_glob, timeout_s):
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(root, tests_glob, timeout_s)
    candidates = (
        ((root, tests_glob, timeout_s), {}),
        ((root, tests_glob), {"timeout_s": timeout_s}),
        ((root,), {"tests_glob": tests_glob, "timeout_s": timeout_s}),
        ((), {"project_root": root, "tests_glob": tests_glob,
              "timeout_s": timeout_s}),
        ((), {"root": root, "tests_glob": tests_glob,
              "timeout_s": timeout_s}),
        ((root, timeout_s), {}),
        ((), {}),
    )
    for args, kwargs in candidates:
        try:
            sig.bind(*args, **kwargs)
        except TypeError:
            continue
        return fn(*args, **kwargs)
    raise TypeError(f"baseline fake signature cannot bind: {sig}")


def install_logical_clock(mp, start: float = 1_000_000.0) -> dict:
    """时钟外部能力接缝（方案 §3.2）：替换标准库 ``time.monotonic`` 为逻辑钟，
    只在 ``clock["now"]`` 被显式推进时走字（整数起点保证 float 差精确）。
    经 monkeypatch 安装，测试结束自动还原标准库，不进任何 src 补丁门。"""
    state = {"now": float(start)}

    def mono():
        return state["now"]

    mp.setattr(time, "monotonic", mono)
    return state


def wrap_baseline_fake(fn: Callable, clock: dict | None = None) -> Callable[[RunRequest], RunResult]:
    """把旧 ``_run_baseline`` 假函数转接成 ``cold.run_once`` 腿替身。

    旧假返回 ``(rc, tail, elapsed)`` 时取前两项作为腿结果；``elapsed`` 由真身
    ``_run_baseline`` 实测——若调用方安装了逻辑钟 ``clock``，腿结束时把逻辑钟
    精确推进 ``elapsed``，使真身测得的耗时恰为 ``elapsed``。"""
    def leg_fake(request: RunRequest):
        run_hooks(request)
        tg = request.selection.tests_glob if request.selection is not None else None
        out = _call_baseline_legacy(fn, request.project_root, tg,
                                    request.timeout_s)
        if isinstance(out, tuple) and len(out) == 3:
            if clock is not None:
                clock["now"] += float(out[2])
            out = (out[0], out[1])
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


class _LegRouter:
    """单测试内的分角色腿路由器：基线腿与默认腿（变异体/直调）并存时互不覆盖。"""

    def __init__(self, mp):
        self.mp = mp
        self.roles: dict[str, Callable] = {}
        self._cold_run_once = _cold_mod.run_once

    def install(self) -> None:
        # 经 monkeypatch 安装一次；同 mp 后续角色写入复用同一 router
        if self._cold_run_once is _cold_mod.run_once:
            self.mp.setattr(_cold_mod, "run_once", self)

    def __call__(self, request: RunRequest):
        role = "baseline" if ("baseline" in self.roles and
                              in_baseline_context()) else "gut"
        fn = self.roles.get(role) or self.roles.get("gut") or self.roles.get("baseline")
        if fn is None:
            return self._cold_run_once(request)
        return fn(request)


_ROUTERS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _baseline_codes() -> tuple:
    """真身 ``_run_baseline`` 的代码对象集合（身份比对用，不读源码文本）。"""
    codes = []
    for modname in ("godot_qa_toolkit.mutation.runner_plan",
                    "godot_qa_toolkit.mutation.runner"):
        m = sys.modules.get(modname)
        if m is None:
            continue
        fn = m.__dict__.get("_run_baseline")
        if fn is not None and getattr(fn, "__code__", None) is not None:
            if fn.__code__ not in codes:
                codes.append(fn.__code__)
    return tuple(codes)


def in_baseline_context() -> bool:
    """调用栈里是否处于真身基线包装函数的调用上下文。"""
    codes = _baseline_codes()
    if not codes:
        return False
    f = sys._getframe(1)
    while f is not None:
        if f.f_code in codes:
            return True
        f = f.f_back
    return False


def install_role_leg(mp, role: str, fake: Callable, clock: dict | None = None) -> _LegRouter:
    """在给定 monkeypatch 生命周期上登记一个角色的腿替身。

    role="baseline" 对应原 ``_run_baseline`` 假函数（包成基线路由），
    role="gut" 对应原 ``_run_gut_on_project`` 假函数（默认腿路由）。
    同一角色重复安装按 monkeypatch 语义覆盖同角色；不同角色并存不互踩。
    非 monkeypatch 场景（直接传 None 或自定义对象）走其 ``setattr`` 契约。
    """
    if mp is None or not hasattr(mp, "setattr"):
        raise TypeError(f"install_role_leg requires a monkeypatch-like object, got {type(mp)!r}")
    router = _ROUTERS.get(mp)
    if router is None:
        router = _LegRouter(mp)
        _ROUTERS[mp] = router
        router.install()
    wrapped = (wrap_baseline_fake(fake, clock=clock) if role == "baseline"
               else wrap_gut_fake(fake))
    router.roles[role] = wrapped
    return router


# GUT 流证据标记与差集失败标记（满足 has_run_evidence 与 _parse_failing_tests）
KILL_TAIL_STD = "* test_mutant_probe\n\t\ttest_mutant_probe [Failed]\n"
SURVIVE_TAIL_STD = "* test_mutant_probe\n\t\ttest_mutant_probe [Passed]\n"


def _mutated_text_for(src: str, m) -> str:
    """与 ``_apply_mutation`` 对齐的期望变异后文本（仅用于本地匹配表）。"""
    sp = getattr(m, "start_pos", -1)
    ep = getattr(m, "end_pos", -1)
    if sp >= 0 and ep >= sp:
        return src[:sp] + m.mutated + src[ep:]
    lines = src.splitlines(keepends=True)
    tline = lines[m.line - 1]
    col = getattr(m, "column", 1) or 1
    orig = m.original
    if tline[col - 1:col - 1 + len(orig)] != orig:
        idx = tline.find(orig)
        if idx < 0:
            raise ValueError(f"cannot locate {orig!r} on line {m.line}")
        col = idx + 1
    lines[m.line - 1] = tline[:col - 1] + m.mutated + tline[col - 1 + len(orig):]
    return "".join(lines)


def resolve_leg_out(out, request: RunRequest) -> RunResult:
    """统一腿结果解析：``"timeout"`` 抛 TimeoutExpired；``"killed"``/``"survived"``
    给带 GUT 流证据的标准输出；``"tail:<原文>"`` 或 ``(rc, tail)`` 自定义尾；
    异常实例/类上抛；RunResult 原样返回。"""
    if isinstance(out, BaseException):
        raise out
    if isinstance(out, type) and issubclass(out, BaseException):
        raise out()
    if out == "timeout":
        raise subprocess.TimeoutExpired(cmd=["godot"],
                                        timeout=request.timeout_s)
    if out == "killed":
        return make_leg_result(1, KILL_TAIL_STD, status="failed",
                               label=request.label)
    if out == "survived":
        return make_leg_result(0, SURVIVE_TAIL_STD, status="passed",
                               label=request.label)
    if isinstance(out, str) and out.startswith("tail:"):
        return make_leg_result(1, out[5:], status="failed",
                               label=request.label)
    return coerce_result(out, request)


class SlotLegPlan:
    """按影子槽内真实注入后的目标文件内容识别 mutant 的腿替身。

    真身 ``_run_single_mutant`` 已把变异写进 ``request.project_root``（即影子槽
    目录）下的目标文件；本替身只读这个外部落盘产物映射回 mutant 对象，调用
    ``outcome_fn(m, nth_for_m, nth_total, request)`` 得到该腿外部结果。
    注入未发生（如基线腿，文件仍是原文）时 ``m=None`` 传给回调。"""

    def __init__(self, mutants, original_src: str, target_rel: str, outcome_fn):
        self.target_rel = target_rel
        self.original_src = original_src
        self.outcome_fn = outcome_fn
        self.by_text: dict[str, object] = {}
        for m in mutants:
            if not hasattr(m, "start_pos"):
                m.start_pos = -1
                m.end_pos = -1
            self.by_text[_mutated_text_for(original_src, m)] = m
        self.calls: list = []
        self._per_m: dict = {}

    def __call__(self, request: RunRequest):
        run_hooks(request)
        f = Path(str(request.project_root)) / self.target_rel
        text = f.read_text(encoding="utf-8") if f.is_file() else None
        m = self.by_text.get(text) if text is not None else None
        key = getattr(m, "stable_id", None) if m is not None else "__nonmutant__"
        nth_m = self._per_m.get(key, 0) + 1
        self._per_m[key] = nth_m
        self.calls.append(getattr(m, "stable_id", None))
        return resolve_leg_out(self.outcome_fn(m, nth_m, len(self.calls), request),
                               request)


def _current_leg_tail() -> str:
    m = sys.modules.get("godot_qa_toolkit.mutation.runner")
    v = m.__dict__.get("_LAST_LEG_TAIL") if m is not None else None
    return v if isinstance(v, str) else ""


def mutant_fake_to_leg(fake_fn, *, baseline_out: str = "survived"):
    """把旧 mutant 级假函数桥成腿判定来源（不补丁任何生产函数）。

    回调拿到由槽文件内容识别出的 mutant ``m`` 后调用 ``fake_fn(m)``——旧假函数
    内部的闭包计数、``_LAST_LEG_TAIL`` 写入、领域异常抛出都在真实腿时序上发生；
    再按它给出的 verdict 转成 ``cold.run_once`` 的外部返回/异常。"""

    def outcome(m, *_):
        if m is None:
            return baseline_out
        rec = fake_fn(m)
        if isinstance(rec, dict):
            v = rec.get("verdict")
            if v == "timeout":
                return "timeout"
            if v == "killed":
                return (1, _current_leg_tail() + "\n" + KILL_TAIL_STD)
            if v == "survived":
                return (0, _current_leg_tail() + "\n" + SURVIVE_TAIL_STD)
            if v == "run_error":
                return (1, "GQT_BEACON_FAIL: simulated run_error\n")
        return rec

    return outcome


def make_loop_fixture(mp, fake_fn, mutants, root_dir, *,
                      target_rel: str = "calc.gd",
                      baseline_out: str = "survived"):
    """为 ``_run_cold_legs`` 直调测试构造真身可跑的外部槽环境并装上桥接腿。

    返回 ``(path_abs, project_root, original_src, slot_ns, target_rel)`` 供测试
    传给 ``_run_cold_legs``。mutant 行内容按各 ``m.line`` 与 ``m.original`` 生成，
    使真身注入器在同一行同一 token 上落变异。"""
    from types import SimpleNamespace
    mutants = list(mutants)
    n_lines = max([getattr(m, "line", 1) or 1 for m in mutants] + [4]) + 2
    lines = ["value = 9"] * n_lines
    for m in mutants:
        lines[(m.line or 1) - 1] = f"value = {m.original}"
    src = "\n".join(lines) + "\n"
    slot_dir = Path(str(root_dir)) / "slot_legs"
    slot_dir.mkdir(parents=True, exist_ok=True)
    slot_root = str(slot_dir)
    rel_path = Path(target_rel)
    abs_target = Path(str(root_dir)) / target_rel
    abs_target.parent.mkdir(parents=True, exist_ok=True)
    abs_target.write_text(src, encoding="utf-8")
    plan = SlotLegPlan(mutants, src, target_rel,
                       mutant_fake_to_leg(fake_fn, baseline_out=baseline_out))
    mp.setattr(_cold_mod, "run_once", plan)
    slot_ns = SimpleNamespace(root=slot_root)
    slot_target = Path(slot_root) / target_rel
    slot_target.parent.mkdir(parents=True, exist_ok=True)
    slot_target.write_text(src, encoding="utf-8")
    # 槽内目标文件与真实槽路径对齐（slot.root = slot_root，target_rel 指向同一文件）
    return str(slot_target), slot_root, src, slot_ns, target_rel


def install_e2e_bridge(mp, fake_fn, original_src: str, token: str,
                       replacements: list[str], *,
                       baseline_out=(0, "baseline ok")):
    """端到端 ``run_mutation`` 用例的桥：按 token 精确 span 构造候选 mutant
    供槽文件内容匹配，再用旧 mutant 级假函数 ``fake_fn`` 的判定驱动腿结果。"""
    from godot_qa_toolkit.mutation.runner import Mutant
    pos = original_src.index(token)
    ms = []
    for n, rep in enumerate(replacements):
        ms.append(Mutant(
            file="calc.gd", line=2,
            column=pos - original_src.rindex("\n", 0, pos) + 1,
            operator="AOR", original=token, mutated=rep, kind="AOR",
            start_pos=pos, end_pos=pos + len(token),
            scope_id="func:add", n=n, stable_id=f"calc.gd#func:add#{n}"))
    plan = SlotLegPlan(
        ms, original_src, "calc.gd",
        mutant_fake_to_leg(fake_fn, baseline_out=baseline_out))
    mp.setattr("godot_qa_toolkit.gutexec.cold.run_once", plan)
    return plan


def timeout_error(project_root: str = "", timeout_s: float = 1.0):
    """构造与真实 ``cold.run_once`` 在 ``raise_on_timeout=True`` 时相同的
    ``subprocess.TimeoutExpired`` 异常实例。"""
    return subprocess.TimeoutExpired(cmd=["godot"], timeout=timeout_s)
