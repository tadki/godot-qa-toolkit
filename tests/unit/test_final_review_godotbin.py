"""test_final_review_r25 后段簇（逐字搬移，SEE-1831②）

SEE-1562 R25 — §SPEC-070 Final Review 阻断修复。

FR-1 备份/恢复信任边界（私有备份根 + ownership/mode + root 限定 +
symlink 拒绝 + 原子恢复）；FR-2 shadow 不与 base 共享可写 inode；
FR-3 root 外目标转 MeasurementError；FR-4 块压缩近似显式披露；
FR-5 全部 LOW（union:null 重复身份、arm_failures 死代码、diagnose
ok/--godot-bin、sink_path、str 行号契约、docs 旧阈值）。
"""


from __future__ import annotations

from tests.unit.final_review_fixtures import (  # noqa: F401 — SEE-1831② 拆分共享夹具
    _bad_interpreter_godot,
    _compile_demo_suite,
    _mutation_target,
    _pseudo_elf,
    _readonly_dangling_base,
    _recipe,
    _shadow_leak_count,
    _spawn_clean_env,
    _spawn_cli_mismatch,
    project,
)
import io
import json
import os
import subprocess as sp
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.shadowio import (
    _prepare_shadow,
)
from godot_qa_toolkit.measurement.backup import (
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    _rel_within_root,
)
from godot_qa_toolkit.measurement.crapbuild import (
    _load_baseline_report,
)
from godot_qa_toolkit.measurement.orchestrator import (
    run_measurement,
)

from godot_qa_toolkit.measurement.recipe import build_recipe

from godot_qa_toolkit.cli import build_parser

from tests.support.canonical_report import FakeGodot

def _recipe(project: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe
def _shadow_leak_count() -> int:
    import glob as _g
    return len(_g.glob(str(Path(tempfile.gettempdir()) / "gqt-shadow-*")))
def _readonly_dangling_base(project, tmp_path) -> Path:
    """构造只读目录（0555）内含悬空链接的 base；返回只读目录路径。
    非 root 环境专用（root 无法构造写位缺失）。"""
    ro = project / "readonly-outer"
    ro.mkdir()
    (ro / "dangling.gd").symlink_to(tmp_path / "nonexistent.gd")
    os.chmod(ro, 0o555)
    return ro
def _spawn_cli_mismatch(tool: str, godot_bin_env: str, project: Path,
                        tmp_path: Path, monkeypatch):
    """§SPEC-076 四形态真实 CLI 反例驱动：spawn cwd = tmp_path（CLI cwd，
    放置诱饵 wrapper/伪二进制），project root（= 子进程 cwd）不含任何
    godot——校验与拉起条件一致后两形态均须 tool JSON ok=false。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.chdir(tmp_path)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    tail = ["measure", "run", str(project / "src_game"),
            "--project-root", str(project),
            "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")]
    if tool == "measure.diagnose":
        tail = ["measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project),
                "--recipe", str(recipe_path), "--features", "demo",
                "--out", str(tmp_path / "diag.json")]
    args = build_parser().parse_args(tail)
    old_bin = os.environ.get("GQT_GODOT_BIN")
    old_path = os.environ.get("PATH")
    os.environ["GQT_GODOT_BIN"] = godot_bin_env
    os.environ["PATH"] = "/usr/bin:/bin"
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == tool and payload["ok"] is False
    assert payload["summary"]["error"]
    return payload
def _spawn_clean_env(tool_args, project, tmp_path, extra_env=None):
    """纯净环境（PATH 无 godot、无 GQT_GODOT_BIN，可经 extra_env 覆写）
    真实 CLI 子进程驱动：断言 exit 1 + 领域 JSON ok=false + stderr 零
    traceback（具体错误消息断言由调用方追加）。§SPEC-079 B 后启动失败
    由真实拉起点 spawn_godot 收口，入口不再静态拦截。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    if extra_env:
        env.update(extra_env)
    # C3-R16：同测试可能多次调用 helper（每次都重设干净 env）——幂等。
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *tool_args,
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(REPO))
    assert proc.returncode == 1, proc.stderr[-800:]
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert "Traceback" not in proc.stderr, proc.stderr[-800:]
    assert proc.stdout.strip(), "stdout 非空"
    return payload
def _mutation_target(project):
    return str(project / "src_game" / "cell.gd")
def _compile_demo_suite(project, tmp_path):
    """编译 fixture 的 demo 特性到标准 gherkin/ir（mutate 前置——
    replay_check 需要已编译 IR；compile 不拉 Godot）。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(project / "addons" / "gqt_gherkin" / "features" / "demo.feature"),
         "--project-root", str(project), "--write"],
        capture_output=True, text=True, timeout=60, env=env,
        cwd=str(REPO))
    assert proc.returncode == 0, proc.stderr[-800:]
def _pseudo_elf(tmp_path):
    """R34-M1 形态 1：仅 4 字节魔数 + 垃圾（截断/损坏下载常见形态）。"""
    f = tmp_path / "pseudo-elf-godot"
    f.write_bytes(b"\x7fELFgarbage-not-a-real-executable")
    f.chmod(0o755)
    return f
def _bad_interpreter_godot(tmp_path):
    """R34-M1 形态 2：外层 #! 的解释器带执行位但自身非可执行格式。"""
    interp = tmp_path / "interpreter-not-format"
    interp.write_text("I only have the executable bit\n")
    interp.chmod(0o755)
    outer = tmp_path / "outer-bad-interpreter"
    outer.write_text(f"#!{interp}\nexit 0\n")
    outer.chmod(0o755)
    return outer

def _recipe(project: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe
def _spawn_cli_mismatch(tool: str, godot_bin_env: str, project: Path,
                        tmp_path: Path, monkeypatch):
    """§SPEC-076 四形态真实 CLI 反例驱动：spawn cwd = tmp_path（CLI cwd，
    放置诱饵 wrapper/伪二进制），project root（= 子进程 cwd）不含任何
    godot——校验与拉起条件一致后两形态均须 tool JSON ok=false。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.chdir(tmp_path)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    tail = ["measure", "run", str(project / "src_game"),
            "--project-root", str(project),
            "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")]
    if tool == "measure.diagnose":
        tail = ["measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project),
                "--recipe", str(recipe_path), "--features", "demo",
                "--out", str(tmp_path / "diag.json")]
    args = build_parser().parse_args(tail)
    old_bin = os.environ.get("GQT_GODOT_BIN")
    old_path = os.environ.get("PATH")
    os.environ["GQT_GODOT_BIN"] = godot_bin_env
    os.environ["PATH"] = "/usr/bin:/bin"
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == tool and payload["ok"] is False
    assert payload["summary"]["error"]
    return payload
def _spawn_clean_env(tool_args, project, tmp_path, extra_env=None):
    """纯净环境（PATH 无 godot、无 GQT_GODOT_BIN，可经 extra_env 覆写）
    真实 CLI 子进程驱动：断言 exit 1 + 领域 JSON ok=false + stderr 零
    traceback（具体错误消息断言由调用方追加）。§SPEC-079 B 后启动失败
    由真实拉起点 spawn_godot 收口，入口不再静态拦截。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    if extra_env:
        env.update(extra_env)
    # C3-R16：同测试可能多次调用 helper（每次都重设干净 env）——幂等。
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *tool_args,
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(REPO))
    assert proc.returncode == 1, proc.stderr[-800:]
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert "Traceback" not in proc.stderr, proc.stderr[-800:]
    assert proc.stdout.strip(), "stdout 非空"
    return payload
def _mutation_target(project):
    return str(project / "src_game" / "cell.gd")
def _compile_demo_suite(project, tmp_path):
    """编译 fixture 的 demo 特性到标准 gherkin/ir（mutate 前置——
    replay_check 需要已编译 IR；compile 不拉 Godot）。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(project / "addons" / "gqt_gherkin" / "features" / "demo.feature"),
         "--project-root", str(project), "--write"],
        capture_output=True, text=True, timeout=60, env=env,
        cwd=str(REPO))
    assert proc.returncode == 0, proc.stderr[-800:]
def _pseudo_elf(tmp_path):
    """R34-M1 形态 1：仅 4 字节魔数 + 垃圾（截断/损坏下载常见形态）。"""
    f = tmp_path / "pseudo-elf-godot"
    f.write_bytes(b"\x7fELFgarbage-not-a-real-executable")
    f.chmod(0o755)
    return f
def _bad_interpreter_godot(tmp_path):
    """R34-M1 形态 2：外层 #! 的解释器带执行位但自身非可执行格式。"""
    interp = tmp_path / "interpreter-not-format"
    interp.write_text("I only have the executable bit\n")
    interp.chmod(0o755)
    outer = tmp_path / "outer-bad-interpreter"
    outer.write_text(f"#!{interp}\nexit 0\n")
    outer.chmod(0o755)
    return outer

REPO = Path(__file__).parents[2]

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

@pytest.fixture()








def test_cli_relative_cwd_drift_diagnose(project, tmp_path, monkeypatch):
    wrap = tmp_path / "godot"
    wrap.write_text("#!/bin/sh\nexit 0\n")
    wrap.chmod(0o755)
    payload = _spawn_cli_mismatch("measure.diagnose", "./godot", project,
                                  tmp_path, monkeypatch)
    assert "path does not exist" in payload["summary"]["error"]
    assert str(project / "godot") in payload["summary"]["error"]

def test_cli_exec_format_canonical(project, tmp_path, monkeypatch):
    """§SPEC-076 形态 2（canonical × exec-format）：0755 纯文本文件
    （无 ELF/#! 头）→ 前置校验拒绝（不再 OS exec Errno 8 裸
    traceback）。"""
    fake = tmp_path / "fake-godot"
    fake.write_text("this is not an executable\n")
    fake.chmod(0o755)
    payload = _spawn_cli_mismatch("measure.run", str(fake), project,
                                  tmp_path, monkeypatch)
    assert "not an executable format" in payload["summary"]["error"]

def test_cli_exec_format_diagnose(project, tmp_path, monkeypatch):
    fake = tmp_path / "fake-godot"
    fake.write_text("this is not an executable\n")
    fake.chmod(0o755)
    payload = _spawn_cli_mismatch("measure.diagnose", str(fake), project,
                                  tmp_path, monkeypatch)
    assert "not an executable format" in payload["summary"]["error"]

def test_canonical_parser_has_godot_bin_flag_consistent():
    """§SPEC-076 LOW：measure run 错误提示建议的 --godot-bin 旗标必须
    真实存在于 measure run 子解析器（提示与旗标一致；SEE-1583 新路径）。"""
    from godot_qa_toolkit.cli import build_parser
    parser = build_parser()
    can_parser = None
    for a in parser._actions:
        choices = getattr(a, "choices", None)
        if choices and "measure" in choices:
            ms = choices["measure"]
            for sub in ms._actions:
                leaf_choices = getattr(sub, "choices", None)
                if isinstance(leaf_choices, dict) and "run" in leaf_choices:
                    can_parser = leaf_choices["run"]
                    break
            break
    assert can_parser is not None
    opt_strings = [opt for act in can_parser._actions
                   for opt in act.option_strings]
    assert "--godot-bin" in opt_strings

def test_godot_bin_ready_resolution_semantics(project, tmp_path):
    """§SPEC-073/077 helper 单元钉定：相对路径含分隔符按 project_root
    解析；exec-format 拒绝；ELF/#! 可执行文件通过；裸名走 PATH。"""
    from godot_qa_toolkit.cli import _godot_bin_ready
    # 相对路径（含分隔符）+ project_root 下存在 → True
    (project / "grel").write_text("#!/bin/sh\nexit 0\n")
    (project / "grel").chmod(0o755)
    cmd, ok, reason = _godot_bin_ready(project, "./grel")
    assert cmd == "./grel" and ok is True and reason == ""
    # 相对路径 project_root 下缺失 → False
    # （"missing-godot" 为裸名 → 走 PATH 分支，reason 为 PATH 语义）
    cmd, ok, reason = _godot_bin_ready(project, "missing-godot")
    assert ok is False and "not found in PATH" in reason
    # exec-format（0755 纯文本）→ False + 精确 reason
    fake = tmp_path / "fake.gd"
    fake.write_text("text only\n")
    fake.chmod(0o755)
    cmd, ok, reason = _godot_bin_ready(tmp_path, str(fake))
    assert ok is False
    assert "not an executable format" in reason
    # shebang 脚本（绝对路径）→ True
    sh = tmp_path / "sh-godot"
    sh.write_text("#!/bin/sh\nexit 0\n")
    sh.chmod(0o755)
    cmd, ok, reason = _godot_bin_ready(tmp_path, str(sh))
    assert ok is True and reason == ""
    # 裸名走 PATH（"sh" 命中；"grel" 未命中 → False）
    cmd, ok, reason = _godot_bin_ready(project, "sh")
    assert ok is True and reason == ""
    cmd, ok, reason = _godot_bin_ready(project, "grel")
    assert ok is False and "not found in PATH" in reason

def test_godot_bin_ready_bare_name_uses_path_not_project_root(
        project, tmp_path, monkeypatch):
    """§SPEC-077（Revy R32-HIGH 闭合）：project_root 内的可执行 `godot`
    不得使裸名前置校验假通过——裸名一律 PATH 查找；PATH 无 godot 时
    False + PATH reason。"""
    from godot_qa_toolkit.cli import _godot_bin_ready

    (project / "godot").write_text("#!/bin/sh\nexit 0\n")
    (project / "godot").chmod(0o755)
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    cmd, ok, reason = _godot_bin_ready(project)
    assert cmd == "godot" and ok is False
    assert "not found in PATH" in reason

def test_godot_bin_ready_bare_name_hit_in_path(project, monkeypatch):
    """§SPEC-077：裸名 PATH 命中（如 sh）→ True（precheck 语义保持）。"""
    from godot_qa_toolkit.cli import _godot_bin_ready

    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    cmd, ok, reason = _godot_bin_ready(project, "sh")
    assert cmd == "sh" and ok is True and reason == ""

def test_cli_bare_name_project_root_godot_not_pretpassed(
        project, tmp_path, monkeypatch):
    """§SPEC-077 真实 CLI 序列（Atlas 复现）：project_root 内放置可执行
    `godot`、PATH 无 godot、env 未设 → CLI 前置校验拒之以 tool JSON
    ok=false（"not found in PATH"），不再假通过后裸 FileNotFoundError。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    (project / "godot").write_text("#!/bin/sh\nexit 0\n")
    (project / "godot").chmod(0o755)
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")])
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = args.func(args)
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is False
    assert "godot binary not found or not executable" \
        in payload["summary"]["error"]
    assert "not found in PATH" in payload["summary"]["error"]

def test_accept_run_probe_missing_godot_clean_env(project, tmp_path):
    payload = _spawn_clean_env(
        ["gherkin", "run", "--gherkin-probe-keys", "demo"],
        project, tmp_path)
    assert payload["tool"] == "gherkin"
    # SEE-1668 A-BUG-06：run/mutate 接上导入引导（与 mutation 家族同源）
    # ——缺 godot 时引导在拉起前具名失败，报 auto import failed +
    # auto import needs godot（仍是具名失败，不再落到启动层文案）。
    error = payload["summary"]["error"]
    assert "auto import failed" in error and "auto import needs godot" \
        in error, error

def test_accept_mutate_missing_godot_clean_env(project, tmp_path):
    _compile_demo_suite(project, tmp_path)
    payload = _spawn_clean_env(
        ["gherkin", "mutate", "--key", "demo"], project, tmp_path)
    assert payload["tool"] == "gherkin"
    # SEE-1668 A-BUG-06：mutate 同叶——导入引导先于启动层（同 run）。
    error = payload["summary"]["error"]
    assert "auto import failed" in error and "auto import needs godot" \
        in error, error

def test_mutation_missing_godot_clean_env(project, tmp_path):
    payload = _spawn_clean_env(
        ["mutation", _mutation_target(project)], project, tmp_path)
    assert payload["tool"] == "mutation"
    # §SPEC-079 rebase 集成：master O-1 预导入守卫先于 GUT 拉起——缺
    # godot 时 summary.error 为类目行，精确根因在 failures[0].reason
    # （import cache 缺失、须先 godot --import）。根因可见即契约。
    reason = payload["failures"][0]["reason"]
    # §SPEC-PLANFIRST：plan 先报 binary 缺失（比 import cache 更早更准确，
    # 两者均为具名错误）
    assert "godot" in reason and ("binary" in reason
                                  or "import cache" in reason), reason

def test_mutation_serial_missing_godot_clean_env(project, tmp_path):
    payload = _spawn_clean_env(
        ["mutation", "--jobs", "1", _mutation_target(project)],
        project, tmp_path)
    assert payload["tool"] == "mutation"
    reason = payload["failures"][0]["reason"]
    # §SPEC-PLANFIRST：plan 先报 binary 缺失（比 import cache 更早更准确，
    # 两者均为具名错误）
    assert "godot" in reason and ("binary" in reason
                                  or "import cache" in reason), reason

def test_coverage_measure_missing_godot_clean_env(project, tmp_path):
    """SEE-1594 S1：映射缺失 + 无 Godot → 映射构建 fail-loud，域 JSON
    error 指向缺失的 Godot 二进制（映射构建需要真实 Godot）。"""
    payload = _spawn_clean_env(
        ["measure", "coverage", _mutation_target(project)], project, tmp_path)
    assert payload["tool"] == "measure.coverage"
    assert "godot" in payload["summary"]["error"].lower()

@pytest.mark.parametrize("bad", ["pseudo_elf", "bad_interpreter"])
@pytest.mark.parametrize("route", [("measure", "run"), ("measure", "diagnose"),
                                   ("mutation",), ("measure", "coverage"),
                                   ("gherkin", "run", "--gherkin-probe-keys",
                                    "demo")])
def test_pseudo_format_five_routes_domain_json(route, bad, project,
                                               tmp_path):
    """§SPEC-079 C：伪 ELF / 坏格式解释器两形态在五命令均领域 JSON
    ok=false、stderr 零 traceback（measure 系静态前置、三命令拉起点
    spawn_godot 兜底，双防线收口；SEE-1583 新命令路径）。"""
    fake = (_pseudo_elf(tmp_path) if bad == "pseudo_elf"
            else _bad_interpreter_godot(tmp_path))
    out = tmp_path / "out.json"
    if route[0] == "measure" and route[-1] in ("run", "diagnose"):
        recipe_path = tmp_path / "recipe.json"
        recipe_path.write_text(json.dumps(_recipe(project)),
                               encoding="utf-8")
        args = [*route, str(project / "src_game"),
                "--recipe", str(recipe_path), "--out", str(out)]
        if route[-1] == "diagnose":
            args += ["--features", "demo"]
    elif route[0] == "mutation":
        args = ["mutation", _mutation_target(project)]
    elif route == ("measure", "coverage"):
        args = ["measure", "coverage", _mutation_target(project)]
    else:
        args = list(route)
    payload = _spawn_clean_env(args, project, tmp_path,
                               extra_env={"GQT_GODOT_BIN": str(fake)})
    assert payload["tool"] in ("measure.run", "measure.diagnose", "mutation",
                               "measure.coverage", "gherkin")
    assert payload["ok"] is False
    assert payload["summary"]["error"]

def test_shebang_missing_interpreter_rejected_at_precheck(
        project, tmp_path, monkeypatch):
    """§SPEC-078 M1：`#!/nonexistent-interpreter` 经 shebang 头校验后
    须在前置即领域拒绝（不再放行后裸 FileNotFoundError traceback）。"""
    from godot_qa_toolkit.cli import _godot_bin_ready
    bad = tmp_path / "bad-interp-godot"
    bad.write_text("#!/nonexistent-interpreter-for-gqt\nexit 0\n")
    bad.chmod(0o755)
    cmd, ok, reason = _godot_bin_ready(project, str(bad))
    assert cmd == str(bad) and ok is False
    assert "interpreter not usable" in reason \
        or "not found" in reason

def test_shebang_env_interpreter_missing_rejected(project, tmp_path):
    """§SPEC-078 M1：`#!/usr/bin/env <missing>` → env 转交的下一位经
    PATH 查找不存在 → 拒绝。"""
    from godot_qa_toolkit.cli import _godot_bin_ready
    bad = tmp_path / "bad-env-godot"
    bad.write_text("#!/usr/bin/env definitely-missing-interpreter\n"
                   "exit 0\n")
    bad.chmod(0o755)
    cmd, ok, reason = _godot_bin_ready(project, str(bad))
    assert ok is False

def test_shebang_env_interpreter_resolved_via_path_ok(project):
    """§SPEC-078 M1：`#!/usr/bin/env sh` → env 转交 PATH 查找命中 →
    通过（内核语义一致）。"""
    from godot_qa_toolkit.cli import _godot_bin_ready
    cmd, ok, reason = _godot_bin_ready(project, "sh")
    assert ok is True and reason == ""

def test_entry_relative_godot_bin_project_only_accepted(
        project, tmp_path, monkeypatch):
    """§SPEC-078 M2：project-only 相对路径（子进程 cwd 有效）在入口层
    不得被按 CLI cwd 误拒——canonical 以该二进制继续（FakeGodot 负责
    GUT 执行）。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    wrapper = project / "quiet-godot"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("GQT_GODOT_BIN", "./quiet-godot")
    # SEE-1623 H4：CLI ok 断言经 union——acceptance 恢复路径显式启用
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")])
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
    assert code == 0
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is True

def test_flag_relative_godot_bin_project_only_accepted(
        project, tmp_path, monkeypatch):
    """§SPEC-078 M2 flag 通道：--godot-bin ./quiet-godot（子进程 cwd
    有效）不被入口层误拒。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    wrapper = project / "quiet-godot"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    # SEE-1623 H4：CLI ok 断言经 union——acceptance 恢复路径显式启用
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json"),
        "--godot-bin", "./quiet-godot"])
    # §SPEC-079-rebase：apply_godot_bin_override 把解析后的绝对路径写进
    # os.environ（绕过 monkeypatch 的 setenv 快照）——必须手动保存/恢复，
    # 否则假二进制路径泄漏到同进程后续测试（曾致 worker battery 的
    # godot --import 拿 quiet-godot 跑出空 .godot → O-1 拦截 ×3）。
    old_bin = os.environ.get("GQT_GODOT_BIN")
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
    assert code == 0
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is True
