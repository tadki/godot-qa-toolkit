"""gutexec 冷通道（SEE-1679 M3 零行为抽取的物理落点）。

选面 → GUT argv 投影、``run_once()``（一次进程跑一批，权威）与 tail 组帧。
原 ``mutation/runner.py`` 的 ``_gut_extra_args`` 本体逐字节搬移；
``runner._run_gut_on_project`` 的 3 参外壳留在 runner（旧命名空间动态补丁
``runner._run_gut_on_project`` / ``runner.spawn_godot`` / ``runner.GlobalGodotGate``
/ 模块级 ``_ACTIVE_*`` 的消费点不变），经 ``RunRequest`` 把外壳命名空间在
调用时读取到的接缝值传入本层。

失败语义：``TimeoutExpired``（经 ``raise_on_timeout=True``，旧外壳契约）/
``FileNotFoundError`` / ``SlotProvisionError`` / ``BinaryConfigError`` 原样
上抛；标准入口缺省把超时映射为 ``RunResult(status="timeout", rc=None)``。
``RunResult.status`` ∈ {passed, failed, launch_error, not_run, timeout,
gate_wait_timeout}——
``not_run`` = rc=0 且无 GUT 测试流证据（fail-close 判据单源）。
带插桩钩子（``pre_run_scripts`` / ``extra_argv``）不影响冷通道——它只拒绝
常驻 backend（见 ``resident.ResidentSession.run`` 的 fail-loud 与
``run_legs`` 的硬路由）。冷通道选面由 ``Selection`` 同源投影
（``_cold_face_argv``）：``scripts`` 多脚本精确面 GUT 不可表达 → 具名拒绝；
``recurse`` 显式覆盖只作用于显式目录面。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from . import engine
from . import perf as _perf
from .test_mark import MARK_ARGV_KEY, stage
from .parse import (_looks_like_godot_launch_failure,
                    has_run_evidence, parse_gut_totals, script_evidence)
from .types import (ColdSelectionUnsupportedError, RunRequest, RunResult,
                    UnknownIsolationModeError)
from .workspace import require_import_cache

def _gut_extra_args(tests_glob: str | None) -> list[str]:
    """tests_glob → GUT 附加参数。

    -gtest 接受的是「脚本完整路径列表」，但会在装满所有收集脚本后仍全量跑
    （GUT 9.6 实测：单脚本 -gtest 展开 251 scripts/2718 tests）——不能作
    文件级子集。文件路径改走 -gselect=脚本名（GUT 按 -select_script 子集
    过滤收集结果，实测精确 1 script），目录仍走 -gdir（SEE-1316 实测）。"""
    gdir = tests_glob if tests_glob else "res://tests/"
    if gdir.endswith(".gd"):
        script_stem = Path(gdir).stem
        # SEE-1623 H1：文件形态回落的根目录扫描同样不递归（tests 在子目录
        # 时收集 0 个脚本 → 全腿无测试流）；-gselect 仍按名单过滤。
        return [
            "-gdir=res://tests/",
            f"-gselect={script_stem}",
            "-ginclude_subdirs",
        ]
    if tests_glob is None:
        # SEE-1623 H1：full 审计面（tests_glob=None）的缺省根扫描必须递归
        # ——GUT 9.6 add_directory「Does not look in sub directories」，
        # 标准布局（tests/unit/ 等）下 0 脚本 → L4 门全腿 run_error。
        # 显式目录 glob（上方 return）语义逐字不变。
        return ["-gdir=res://tests/", "-ginclude_subdirs"]
    return [f"-gdir={gdir}"]


def _cold_face_argv(selection) -> list[str]:
    """``Selection`` → 冷通道 argv 投影（与常驻 req 同一选面源，定案）。

    - ``tests_glob`` 面（full / 显式目录 / ``.gd`` 精确）与
      ``_gut_extra_args`` 逐字节一致——旧外壳契约不变；
    - ``scripts`` 非空：**单脚本**按既有 ``-gselect`` 精确词干投影（GUT 按
      basename 过滤收集，实测精确 1 script）；**多脚本精确面 GUT
      gut_cmdln 不可表达**（``-gtest`` 会在装满收集后仍全量跑——GUT 9.6
      实测 251 scripts/2718 tests，不能作文件级子集）→
      ``ColdSelectionUnsupportedError`` 具名拒绝，绝不静默跑整个
      ``res://tests/``（精确脚本面属于常驻直驱的 ``add_script`` 通道）；
    - ``recurse`` 显式覆盖：显式目录面 ``True`` 追加 ``-ginclude_subdirs``
      （命令行 > 项目 ``.gutconfig.json`` > 缺省的 GUT 优先级）；full 审计
      面 ``False`` 拒绝（审计面递归是单源契约，静默降级会收集 0 脚本——
      SEE-1623 H1）；**显式目录面 ``False`` 同样具名拒绝**——GUT 9.6 没有
      强制关闭递归的旗标，不追加旗标时是否递归由项目
      ``.gutconfig.json#include_subdirs`` 决定（配置开了 true 的项目——
      KOL 即是——会跑出递归集合，与常驻 ``tests_recurse=False`` 静默分歧）；
      full/``.gd`` 面的 ``True`` 无-op（已递归/单脚本选取）。
    """
    if selection.scripts:
        if len(selection.scripts) > 1:
            raise ColdSelectionUnsupportedError(
                f"cold channel cannot express a {len(selection.scripts)}"
                "-script precise face (GUT gut_cmdln has no file-level "
                "subset: -gtest expands to the full collection — GUT 9.6 "
                "measured 251 scripts/2718 tests). Route this leg to the "
                "resident channel (add_script precise face) or narrow the "
                "selection to tests_glob")
        script = selection.scripts[0]
        if not str(script).endswith(".gd"):
            raise ColdSelectionUnsupportedError(
                f"cold single-script face requires a .gd path, got "
                f"{script!r}")
        return _gut_extra_args(str(script))
    extra = _gut_extra_args(selection.tests_glob)
    is_full = selection.tests_glob is None
    is_dir = (selection.tests_glob is not None
              and not selection.tests_glob.endswith(".gd"))
    if selection.recurse is not None:
        if is_full and selection.recurse is False:
            raise ColdSelectionUnsupportedError(
                "the full audit face is recursive by single-source contract "
                "(SEE-1623 H1) — recurse=False would silently collect 0 "
                "scripts; use an explicit directory face instead")
        if is_dir and selection.recurse is False:
            # GUT 9.6 选项优先级 = 命令行 > .gutconfig > 缺省，且没有强制
            # 关闭递归的旗标：不追加旗标时是否递归由项目
            # .gutconfig.json#include_subdirs 决定（SEE-1627；配置开 true
            # 的项目——KOL 即是——会跑出递归集合，与常驻 tests_recurse=False
            # 静默分歧）。两侧不留任何静默分歧格：要么同集合，要么具名拒绝。
            raise ColdSelectionUnsupportedError(
                "the cold channel cannot force a non-recursive explicit-dir "
                "face: recursion follows the project .gutconfig.json"
                "#include_subdirs (GUT 9.6 precedence cmdline > gutconfig > "
                "default, and no flag forces it off — e.g. KOL sets true), "
                "which would diverge from the resident tests_recurse=False "
                "face; omit recurse to follow the project config identically "
                "on both sides, or route this leg to the resident channel")
        if is_dir and selection.recurse:
            extra = [*extra, "-ginclude_subdirs"]
    return extra


def _bad_script_path(p: str) -> bool:
    return not (p.startswith("res://") and p.endswith(".gd")
                and "," not in p and ".." not in p.split("/"))


def _assert_valid_script_path(p: str) -> None:
    if _bad_script_path(p):
        raise ColdSelectionUnsupportedError(
            "script_batch entries must be full res:// .gd paths without "
            f"commas or '..', got {p!r}")


def _validate_batch_scripts(scripts) -> list[str]:
    # N7：None/空/非法输入在此具名拒绝（不裸抛 TypeError）；重复路径按
    # 首次出现去重（与 -gtest 不重复执行同语义，单测钉住）。
    paths = list(dict.fromkeys(str(s) for s in (scripts or ())))
    if not paths:
        raise ColdSelectionUnsupportedError(
            "script_batch requires at least one res:// .gd script path")
    for p in paths:
        _assert_valid_script_path(p)
    return paths


def script_batch_argv(scripts) -> list[str]:
    """独立多脚本精确冷批 argv 投影（不动 ``Selection`` 27 格契约）。

    GUT ``optparse`` 把 ``-gdir=`` 解析为空列表 ``[]`` 并在命令行层覆盖
    ``.gutconfig`` 的 ``dirs``（零目录收集），``-gtest=<res:// 路径逗号列表>``
    逐项走 ``gut.add_script`` 精确装载；不经过 ``-gselect`` 子串匹配。
    """
    paths = _validate_batch_scripts(scripts)
    return ["-gdir=", "-gtest=" + ",".join(paths)]


def _has_pre_run_argv(tokens) -> bool:
    return any(t == "-gpre_run_script" or t.startswith("-gpre_run_script=")
               for t in (tokens or ()))


def _validate_pre_hook_res(pre_run_hook_res: str | None) -> None:
    if pre_run_hook_res is None:
        return
    if not (str(pre_run_hook_res).startswith("res://")
            and str(pre_run_hook_res).endswith(".gd")):
        raise ColdSelectionUnsupportedError(
            f"pre_run_hook_res must be a res:// .gd path, got {pre_run_hook_res!r}")


def _non_default_selection(sel) -> bool:
    if sel is None:
        return False
    return (sel.tests_glob is not None or bool(sel.scripts)
            or sel.recurse is not None)


def _reject_batch_selection_conflicts(request: RunRequest) -> None:
    if _non_default_selection(request.selection):
        raise ColdSelectionUnsupportedError(
            "script_batch is mutually exclusive with a non-default selection "
            f"face (got {request.selection!r}) — omit selection when passing script_batch")


def _reject_batch_io_overrides(request: RunRequest) -> None:
    if request.raw_gut_args is not None:
        raise ColdSelectionUnsupportedError(
            "script_batch projects standard cold argv and never uses raw_gut_args")
    if request.pre_run_scripts:
        raise ColdSelectionUnsupportedError(
            "script_batch forbids pre_run_scripts callables; use pre_run_hook_res")
    if request.extra_argv:
        raise ColdSelectionUnsupportedError(
            "script_batch forbids extra_argv so -gexit stays last and unique")


def _validate_batch_request(request: RunRequest, scripts) -> list[str]:
    paths = _validate_batch_scripts(scripts)
    _reject_batch_selection_conflicts(request)
    _reject_batch_io_overrides(request)
    return paths


def _has_explicit_hook_conflict(request: RunRequest) -> bool:
    if request.pre_run_hook_res is None:
        return False
    return (_has_pre_run_argv(request.extra_argv)
            or _has_pre_run_argv(request.raw_gut_args))


def _validate_pre_hook_combos(request: RunRequest) -> None:
    _validate_pre_hook_res(request.pre_run_hook_res)
    if request.pre_run_hook_res and request.mark_current_test:
        raise ColdSelectionUnsupportedError(
            "pre_run_hook_res and mark_current_test are mutually exclusive "
            "(GUT -gpre_run_script is a single scalar option)")
    if _has_explicit_hook_conflict(request):
        raise ColdSelectionUnsupportedError(
            "pre_run_hook_res conflicts with an existing -gpre_run_script "
            "in extra_argv/raw_gut_args")


def _validate_isolation_mode(request: RunRequest) -> None:
    if request.isolation is not None and request.isolation != "fresh":
        raise UnknownIsolationModeError(
            f"unknown isolation mode: {request.isolation!r} — expected "
            f"None (inherit host env) or 'fresh' (one-shot HOME/XDG/TMPDIR)")


def _cold_extra_for(request: RunRequest) -> tuple[list[str], bool]:
    if request.script_batch:
        _validate_batch_request(request, request.script_batch)
        return script_batch_argv(request.script_batch), False
    if request.raw_gut_args is not None:
        return list(request.raw_gut_args), True
    return _cold_face_argv(request.selection), False


def _mark_cm_for(request: RunRequest):
    return nullcontext(None) if not request.mark_current_test else _mark_stage(request)


def _mark_argv_for(mark_res) -> tuple:
    return (f"{MARK_ARGV_KEY}={mark_res}",) if mark_res else ()


def _hook_argv_for(request: RunRequest, mark_res) -> tuple:
    if request.pre_run_hook_res:
        return (f"-gpre_run_script={request.pre_run_hook_res}",)
    return _mark_argv_for(mark_res)


def _gate_kwargs(gate_cls, timeout_s: int) -> dict:
    if not engine.gate_accepts_wait(gate_cls):
        return {}
    return {"wait_timeout_s": engine.resolve_gate_wait_s(timeout_s)[0]}


def _cold_argv(command, project_path, root: str, script: str, extra: list,
               hook_argv: tuple, extra_argv) -> list:
    return [command(), "--headless", "--path", project_path(root),
            "-s", script, *extra, *hook_argv, "-gexit", *extra_argv]


def _cold_spawn(request: RunRequest, extra: list, hook_argv: tuple, gate_cls,
                spawn, command, project_path):
    root = request.project_root
    gate_kwargs = _gate_kwargs(gate_cls, request.timeout_s)
    with _isolation_cm(request) as iso_env:
        env = _spawn_env(request, iso_env)
        with gate_cls(request.gate_root or root, **gate_kwargs):
            return spawn(_cold_argv(command, project_path, root, request.script,
                                    extra, hook_argv, request.extra_argv),
                         capture_output=True, text=True, timeout=request.timeout_s,
                         cwd=root, env=env)


def _gate_wait_result(request: RunRequest, e, t0: float) -> RunResult:
    return RunResult(
        status="gate_wait_timeout", rc=None,
        tail=_frame_tail("", str(e)), stdout="", stderr=str(e),
        elapsed_s=round(time.monotonic() - t0, 6),
        transport="cold", source="text",
        evidence={"transport": "cold",
                  "gate_wait_timeout_s": e.cap_s,
                  "gate_wait_source": e.source},
        label=request.label)


def _engine_denied_result(request: RunRequest, e, t0: float) -> RunResult:
    print("mutation worker: engine extra denied "
          "(budget_engine_slot_denied) — cold leg named-failed", file=sys.stderr)
    return RunResult(
        status="engine_slot_denied", rc=None,
        tail=_frame_tail("", f"budget_engine_slot_denied: {e} (short-wait denied)"),
        stdout="", stderr=str(e), elapsed_s=round(time.monotonic() - t0, 6),
        transport="cold", source="text",
        evidence={"transport": "cold", "budget_reason": "engine_slot_denied"},
        label=request.label)


def _timeout_or_raise(request: RunRequest, e, t0: float) -> RunResult:
    if request.raise_on_timeout:
        raise e
    return _timeout_result(request, e, t0)


def _run_pre_hooks(request: RunRequest) -> None:
    for hook in request.pre_run_scripts:
        hook()


def record_py_worker_sample(project_root=None, dry_run: bool = False) -> float:
    """SEE-1802 2B 返修（先验采样点 1 统一入口，设计 §309）：自身 VmHWM
    经 perf 记入 pool_worker 先验桶（dry-run 只读不写账本）；返回 MiB
    （`rss_peak_mb` 披露语义沿用）。薄转发——实现单源 perf（runner 经
    既有 cold import 行零增行引用）。"""
    return _perf.record_py_worker_sample(project_root, dry_run)


def _seam_chain(request: RunRequest) -> tuple:
    """接缝注入链（调用时读取，不做顶层直接绑定短路）：``RunRequest``
    显式注入优先——runner 旧外壳命名空间在调用时读到的绑定经此进入执行
    层；缺省回落 ``engine`` 的权威对象，模块全局补丁逐条命中。"""
    spawn = request.spawn if request.spawn is not None else engine.spawn_godot
    command = (request.command if request.command is not None
               else engine.godot_command)
    project_path = (request.project_path if request.project_path is not None
                    else engine.godot_project_path)
    # SEE-1802 2B（G4 §2.5）：缺省闸换 perf 组合引擎门——先过
    # `Hold.engine("cold")` 引擎额度再进原 GlobalGodotGate；无活动租约
    # （池 worker 等无 perf 上下文进程）直通内闸，行为与改前一致。
    gate_cls = (request.gate if request.gate is not None
                else _perf.engine_gate("cold", engine.GlobalGodotGate))
    return spawn, command, project_path, gate_cls


def _isolation_cm(request: RunRequest):
    """隔离上下文：``"fresh"`` = 一次性 HOME/XDG/TMPDIR（退出即毁，禁止
    用于需要事后读盘的腿）；``None`` = 继承宿主 env。其余取值已在入口
    具名拒绝。"""
    return (engine.isolated_godot_env() if request.isolation == "fresh"
            else nullcontext(None))


def _spawn_env(request: RunRequest, iso_env: dict | None) -> dict | None:
    """引擎子进程 env：隔离形态基底（一次性环境或宿主 env）叠加
    ``env_extra``（键覆盖语义与搬移前一致）。原样通道（``raw_gut_args``）
    且无隔离时 ``env_extra`` 原样透传（含 None = 继承进程 env——建图腿的
    spawn env 形态与迁移前逐字节一致）。"""
    if iso_env is None and request.raw_gut_args is not None:
        return request.env_extra
    env = dict(iso_env) if iso_env is not None else dict(os.environ)
    # SEE-1836-s3 §SPEC-010：无隔离分支也走 godot 派生 → 会话槽并入 env
    from . import godot_bin_slot  # noqa: PLC0415
    godot_bin_slot.merge_into_env(env)
    if request.env_extra:
        env.update(request.env_extra)
    return env


def _decoded_stream(value) -> str:
    """超时异常携带流的解码：字节流按 utf-8 replace 解码（真实 Popen 在
    capture_output 下 stderr 恒非 None，与搬移前组帧假设一致）。"""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def _frame_tail(out: str, err: str) -> str:
    """tail 组帧（SPEC-017）：运行流尾部 + stderr 尾部拼接，注入失败与
    GUT 运行流互斥出现，拼接不互相挤出。"""
    return (out[-200000:] if out else "") + \
        "\n--- gqt: stderr ---\n" + err[-10000:]


def _timeout_result(request: RunRequest, e: subprocess.TimeoutExpired,
                    t0: float) -> RunResult:
    """超时映射（标准入口语义）：``status="timeout"``、``rc=None``（超时
    无权威退出码）；旧外壳经 ``raise_on_timeout=True`` 在调用方原样上抛。"""
    out = _decoded_stream(e.stdout)
    err = _decoded_stream(e.stderr)
    return RunResult(
        status="timeout", rc=None, tail=_frame_tail(out, err),
        stdout=out, stderr=err,
        elapsed_s=round(time.monotonic() - t0, 6),
        transport="cold", source="text",
        evidence={"transport": "cold", "timeout": True,
                  "timeout_s": request.timeout_s},
        label=request.label)


def _status_for(returncode: int, blob: str) -> str:
    """跑完形态的判定：rc=0 且无任何 GUT 测试流证据 = 选面收集为空/没跑
    → ``not_run``（判定面 fail-close 同一证据判据 ``_GUT_RUN_EVIDENCE``
    单源）；rc≠0 且无 GUT 运行证据 → ``launch_error``（与 coverage runner
    的 no-evidence 口径一致：二进制拉不起、立即退出、wrapper 失败与加载
    失败同归此态，不能包装成测试失败）；rc≠0 且有运行证据 → ``failed``。"""
    if returncode == 0:
        # 先剥 ANSI 再匹配（与 parse_gut_totals 同源）：GUT 的测试行带
        # 颜色前缀，未剥色时行首匹配失效会把真实跑过的面误判成 not_run。
        return "passed" if has_run_evidence(blob) else "not_run"
    if _looks_like_godot_launch_failure(blob) or not has_run_evidence(blob):
        return "launch_error"
    return "failed"


def _parse_account(blob: str) -> "tuple[dict, dict]":
    """执行账 + GUT Run Summary 权威计数（``parse_gut_totals`` 单源）：
    汇总块缺席 → 三键 None，evidence 带 ``summary_present`` 供机器对账。"""
    account = (script_evidence(blob) if blob.strip()
               else {"executed": [], "pairs": [], "failing": []})
    return account, parse_gut_totals(blob)


def _empty_evidence_fields() -> "tuple[dict, dict]":
    """原样通道（建图腿）的空证据账面：执行账与 Run Summary 计数解析
    跳过——消费方只取 rc/stdout/stderr，解析被丢弃（Code Review LOW）。"""
    return ({"executed": [], "pairs": [], "failing": []},
            {"tests_ran": None, "pass_count": None, "fail_count": None})


def _final_result(request: RunRequest, r, t0: float,
                  parse_evidence: bool = True) -> RunResult:
    """跑完形态的结果组装：tail 组帧 + 截断前全量输出判定 + 执行账 +
    GUT Run Summary 权威计数（``parse_gut_totals`` 单源；汇总块缺席 →
    三键 None，evidence 带 ``summary_present`` 供机器对账）。
    ``parse_evidence=False``（原样通道）不做多余解析。"""
    tail = _frame_tail(r.stdout, r.stderr)
    blob = (r.stdout or "") + "\n" + (r.stderr or "")
    elapsed = round(time.monotonic() - t0, 6)
    status = _status_for(r.returncode, blob)
    account, totals = (_parse_account(blob) if parse_evidence
                       else _empty_evidence_fields())
    summary_present = totals["tests_ran"] is not None
    evidence = {"transport": "cold", "rc": r.returncode,
                "elapsed_s": elapsed, "summary_present": summary_present,
                **account}
    return RunResult(
        status=status, rc=r.returncode, tail=tail,
        stdout=r.stdout or "", stderr=r.stderr or "",
        elapsed_s=elapsed, transport="cold", source="text",
        tests_ran=totals["tests_ran"],
        pass_count=totals["pass_count"],
        fail_count=totals["fail_count"],
        failing_tests=list(account["failing"]),
        failing_pairs=[(s, n) for s, n in account["pairs"]],
        executed_scripts=list(account["executed"]),
        evidence={"transport": "cold", "rc": r.returncode,
                  "elapsed_s": elapsed, "summary_present": summary_present,
                  **account},
        label=request.label,
    )


def _require_std_preconditions(request: RunRequest) -> None:
    """标准入口前置；原样通道（``raw_gut_args``，建图腿）整体跳过：导入
    缓存前置与 GUT 入口脚本存在性归调用方（建图原语自带领域错误，且不
    新增导入缓存前置——SEE-1705 §SPEC-001④）。检查项与消息同拆分前。"""
    if request.raw_gut_args is not None:
        return
    root = request.project_root
    require_import_cache(root)
    gut_fs = os.path.join(root, "addons", "gut", "gut_cmdln.gd")
    if not os.path.isfile(gut_fs):
        raise FileNotFoundError(f"GUT runner not found: {gut_fs}")


def _mark_stage(request: RunRequest):
    """当前测试标记的挂载上下文：写唯一钩子 → yield argv 段 → 清理。"""
    return stage(request.project_root)


def run_once(request: RunRequest) -> RunResult:
    """在项目里 headless 跑一次冷进程 GUT（权威冷入口）。

    argv/env/闸/tail 与旧 ``runner._run_gut_on_project`` 逐字节一致；``spawn`` /
    ``command`` / ``project_path`` / ``gate`` 经 ``RunRequest`` 注入（缺省取 ``engine``）。
    - ``pre_run_scripts``（spawn 前 Python callable）与 ``extra_argv``（置于 ``-gexit`` 后）
      保持既有接缝语义；``isolation`` 仅允许 ``None`` 或 ``"fresh"``（先于副作用校验）；
    - ``raise_on_timeout=False``（缺省）映射 ``status="timeout", rc=None``；``True`` 原样上抛
      ``TimeoutExpired``；``raw_gut_args`` 原样参数通道跳过前置与执行账解析（旧建图契约）。
    - ``script_batch`` / ``pre_run_hook_res``（B06c U1）：多脚本精确批走
      ``-gdir= -gtest=<完整 res:// 路径列表>``，至多一个 pre-hook、一个 ``-gexit``，
      不走 ``raw_gut_args``，走标准执行账解析；互斥冲突在 spawn 前具名拒绝。
    """
    _validate_isolation_mode(request)
    _validate_pre_hook_combos(request)
    root = request.project_root
    _require_std_preconditions(request)
    extra, raw = _cold_extra_for(request)
    _run_pre_hooks(request)
    spawn, command, project_path, gate_cls = _seam_chain(request)
    mark_cm = _mark_cm_for(request)
    t0 = time.monotonic()
    try:
        with mark_cm as mark_res:
            r = _cold_spawn(request, extra, _hook_argv_for(request, mark_res),
                            gate_cls, spawn, command, project_path)
    except engine.GateWaitTimeoutError as e:
        return _gate_wait_result(request, e, t0)
    except _perf.EngineSlotDenied as e:
        return _engine_denied_result(request, e, t0)
    except subprocess.TimeoutExpired as e:
        return _timeout_or_raise(request, e, t0)
    return _final_result(request, r, t0, parse_evidence=not raw)


def run_script_batch(request: RunRequest, scripts,
                     *, pre_run_hook_res: str | None = None) -> RunResult:
    """独立多脚本精确冷批原语：一次冷进程精确跑 ``scripts`` 清单。

    走标准冷通道前置检查、引擎闸与完整 ``stdout`` 执行账/Run Summary 解析
    （不使用 ``raw_gut_args``、不跳过 ``_parse_account``）；投影固定为
    ``-gdir= -gtest=<完整 res:// 路径列表>``，至多一个 pre-hook 与一个 ``-gexit``。
    纯复制入参 ``RunRequest`` 后复用 ``run_once`` 主路径，不修改调用方对象。
    ``scripts`` 为 None/空/非法路径时先具名拒绝（不裸抛 ``TypeError``）；
    重复路径按首次出现去重（与 ``-gtest`` 不重复执行同语义）。
    """
    hook = (pre_run_hook_res if pre_run_hook_res is not None
            else request.pre_run_hook_res)
    batch_scripts = _validate_batch_scripts(scripts)
    batch_req = replace(request, script_batch=tuple(batch_scripts),
                        pre_run_hook_res=hook)
    _validate_batch_request(batch_req, batch_req.script_batch)
    return run_once(batch_req)
