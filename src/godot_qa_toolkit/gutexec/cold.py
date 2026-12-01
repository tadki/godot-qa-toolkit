"""gutexec 冷通道（SEE-1679 M3 零行为抽取的物理落点）。

选面 → GUT argv 投影、``run_once()``（一次进程跑一批，权威）与 tail 组帧。
原 ``mutation/runner.py`` 的 ``_gut_extra_args`` 本体逐字节搬移；
``runner._run_gut_on_project`` 的 3 参外壳留在 runner（旧命名空间动态补丁
``runner._run_gut_on_project`` / ``runner.spawn_godot`` / ``runner.GlobalGodotGate``
/ 模块级 ``_ACTIVE_*`` 的消费点不变），经 ``RunRequest`` 把外壳命名空间在
调用时读取到的接缝值传入本层。

失败语义（与搬移前逐位一致）：``TimeoutExpired`` / ``FileNotFoundError`` /
``SlotProvisionError`` / ``BinaryConfigError`` 原样上抛；``RunResult.status``
只覆盖跑完的形态（passed / failed / launch_error），超时映射权在调用方。
带插桩钩子（``pre_run_scripts`` / ``extra_argv``）不影响冷通道——它只拒绝
常驻 backend（见 ``resident.ResidentSession.run`` 的 fail-loud 与
``run_legs`` 的硬路由）。
"""

from __future__ import annotations

import os
import subprocess
import time
from contextlib import nullcontext
from pathlib import Path

from . import engine
from .parse import (_GUT_RUN_EVIDENCE, _looks_like_godot_launch_failure,
                    script_evidence)
from .types import RunRequest, RunResult, UnknownIsolationModeError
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


def _seam_chain(request: RunRequest) -> tuple:
    """接缝注入链（调用时读取，不做顶层直接绑定短路）：``RunRequest``
    显式注入优先——runner 旧外壳命名空间在调用时读到的绑定经此进入执行
    层；缺省回落 ``engine`` 的权威对象，模块全局补丁逐条命中。"""
    spawn = request.spawn if request.spawn is not None else engine.spawn_godot
    command = (request.command if request.command is not None
               else engine.godot_command)
    project_path = (request.project_path if request.project_path is not None
                    else engine.godot_project_path)
    gate_cls = request.gate if request.gate is not None else engine.GlobalGodotGate
    return spawn, command, project_path, gate_cls


def _isolation_cm(request: RunRequest):
    """隔离上下文：``"fresh"`` = 一次性 HOME/XDG/TMPDIR（退出即毁，禁止
    用于需要事后读盘的腿）；``None`` = 继承宿主 env。其余取值已在入口
    具名拒绝。"""
    return (engine.isolated_godot_env() if request.isolation == "fresh"
            else nullcontext(None))


def _spawn_env(request: RunRequest, iso_env: dict | None) -> dict:
    """引擎子进程 env：隔离形态基底（一次性环境或宿主 env）叠加
    ``env_extra``（键覆盖语义与搬移前一致）。"""
    env = dict(iso_env) if iso_env is not None else dict(os.environ)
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
    单源）；rc≠0 且引擎拉起失败证据 → ``launch_error``；其余 →
    ``failed``。"""
    if returncode == 0:
        return "passed" if _GUT_RUN_EVIDENCE.search(blob) else "not_run"
    if _looks_like_godot_launch_failure(blob):
        return "launch_error"
    return "failed"


def _final_result(request: RunRequest, r, t0: float) -> RunResult:
    """跑完形态的结果组装：tail 组帧 + 截断前全量输出判定 + 执行账。"""
    tail = _frame_tail(r.stdout, r.stderr)
    blob = (r.stdout or "") + "\n" + (r.stderr or "")
    elapsed = round(time.monotonic() - t0, 6)
    status = _status_for(r.returncode, blob)
    account = (script_evidence(blob) if blob.strip()
               else {"executed": [], "pairs": [], "failing": []})
    return RunResult(
        status=status, rc=r.returncode, tail=tail,
        stdout=r.stdout or "", stderr=r.stderr or "",
        elapsed_s=elapsed, transport="cold", source="text",
        failing_tests=list(account["failing"]),
        failing_pairs=[(s, n) for s, n in account["pairs"]],
        executed_scripts=list(account["executed"]),
        evidence={"transport": "cold", "rc": r.returncode,
                  "elapsed_s": elapsed, **account},
        label=request.label,
    )


def run_once(request: RunRequest) -> RunResult:
    """在项目里 headless 跑一批 GUT（冷通道，一次进程，权威）。

    argv 形态、env 组装、闸与 tail 组帧与搬移前的
    ``runner._run_gut_on_project`` 逐字节一致；spawn/command/project_path/gate
    经 ``RunRequest`` 注入（缺省用 engine 的权威对象），供旧外壳保持其
    命名空间的动态补丁语义。

    接口增量（仅新消费者可见，既有路径零行为）：
    - ``pre_run_scripts``：插桩钩子（callable），spawn 前顺序调用、异常
      原样上抛（sink 布线属调用方契约）；
    - ``extra_argv``：附加 GUT argv（追加在 ``-gexit`` **之后**，不进
      ``_gut_extra_args`` 的选面投影）；
    - ``isolation``：``None`` = 继承宿主 env（现状形态）；``"fresh"`` =
      ``engine.isolated_godot_env()`` 一次性 HOME/XDG/TMPDIR（退出即毁，
      禁止用于需要事后读盘的腿）；其余取值具名拒绝（**校验先于任何副
      作用**，含插桩钩子）；
    - ``raise_on_timeout``：``False``（缺省，标准入口语义）= 腿超时映射为
      ``RunResult(status="timeout", rc=None)``；``True`` = ``TimeoutExpired``
      原样上抛——``runner._run_gut_on_project`` 旧外壳经此保持既有异常
      语义（调用方按超时分类，行为逐位不变）。
    """
    if request.isolation is not None and request.isolation != "fresh":
        # 具名校验先于任何副作用（含 require_import_cache 与插桩钩子）。
        raise UnknownIsolationModeError(
            f"unknown isolation mode: {request.isolation!r} — expected "
            f"None (inherit host env) or 'fresh' (one-shot HOME/XDG/TMPDIR)")
    root = request.project_root
    require_import_cache(root)
    gut_fs = os.path.join(root, "addons", "gut", "gut_cmdln.gd")
    if not os.path.isfile(gut_fs):
        raise FileNotFoundError(f"GUT runner not found: {gut_fs}")
    extra = _gut_extra_args(request.selection.tests_glob)
    for hook in request.pre_run_scripts:
        hook()
    spawn, command, project_path, gate_cls = _seam_chain(request)

    t0 = time.monotonic()
    try:
        with _isolation_cm(request) as iso_env:
            env = _spawn_env(request, iso_env)
            with gate_cls(request.gate_root or root):
                r = spawn(
                    [command(), "--headless", "--path",
                     project_path(root),
                     "-s", request.script, *extra, "-gexit",
                     *request.extra_argv],
                    capture_output=True,
                    text=True,
                    timeout=request.timeout_s,
                    cwd=root,
                    env=env,
                )
    except subprocess.TimeoutExpired as e:
        if request.raise_on_timeout:
            raise  # 旧外壳契约：TimeoutExpired 原样上抛（调用方按超时分类）
        return _timeout_result(request, e, t0)
    return _final_result(request, r, t0)
