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
import time
from contextlib import nullcontext
from pathlib import Path

from . import engine
from .parse import _looks_like_godot_launch_failure, script_evidence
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


def run_once(request: RunRequest) -> RunResult:
    """在项目里 headless 跑一批 GUT（冷通道，一次进程，权威）。

    argv 形态、env 组装、闸与 tail 组帧与搬移前的
    ``runner._run_gut_on_project`` 逐字节一致；spawn/command/project_path/gate
    经 ``RunRequest`` 注入（缺省用 engine 的权威对象），供旧外壳保持其
    命名空间的动态补丁语义。

    接口增量（仅新消费者可见，既有路径零行为）：
    - ``pre_run_scripts``：插桩钩子（callable），spawn 前顺序调用、异常
      原样上抛（sink 布线属调用方契约）；
    - ``extra_argv``：附加 GUT argv（``-gexit`` 之后追加）；
    - ``isolation``：``None`` = 继承宿主 env（现状形态）；``"fresh"`` =
      ``engine.isolated_godot_env()`` 一次性 HOME/XDG/TMPDIR（退出即毁，
      禁止用于需要事后读盘的腿）；其余取值具名拒绝。
    """
    root = request.project_root
    require_import_cache(root)
    gut_fs = os.path.join(root, "addons", "gut", "gut_cmdln.gd")
    if not os.path.isfile(gut_fs):
        raise FileNotFoundError(f"GUT runner not found: {gut_fs}")
    extra = _gut_extra_args(request.selection.tests_glob)
    if request.extra_argv:
        extra = [*extra, *request.extra_argv]
    for hook in request.pre_run_scripts:
        hook()
    spawn = request.spawn if request.spawn is not None else engine.spawn_godot
    command = (request.command if request.command is not None
               else engine.godot_command)
    project_path = (request.project_path if request.project_path is not None
                    else engine.godot_project_path)
    gate_cls = request.gate if request.gate is not None else engine.GlobalGodotGate

    if request.isolation is not None and request.isolation != "fresh":
        raise UnknownIsolationModeError(
            f"unknown isolation mode: {request.isolation!r} — expected "
            f"None (inherit host env) or 'fresh' (one-shot HOME/XDG/TMPDIR)")
    t0 = time.monotonic()
    iso_cm = (engine.isolated_godot_env() if request.isolation == "fresh"
              else nullcontext(None))
    with iso_cm as iso_env:
        if iso_env is not None:
            env = dict(iso_env)
            if request.env_extra:
                env.update(request.env_extra)
        else:
            env = dict(os.environ)
            if request.env_extra:
                env.update(request.env_extra)
        with gate_cls(request.gate_root or root):
            r = spawn(
                [command(), "--headless", "--path",
                 project_path(root),
                 "-s", request.script, *extra, "-gexit"],
                capture_output=True,
                text=True,
                timeout=request.timeout_s,
                cwd=root,
                env=env,
            )
    tail = (r.stdout[-200000:] if r.stdout else "") + \
        "\n--- gqt: stderr ---\n" + r.stderr[-10000:]
    blob = (r.stdout or "") + "\n" + (r.stderr or "")
    elapsed = round(time.monotonic() - t0, 6)
    if r.returncode == 0:
        status = "passed"
    elif _looks_like_godot_launch_failure(blob):
        status = "launch_error"
    else:
        status = "failed"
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
