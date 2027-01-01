"""SEE-1831② test_final_review_* 拆分文件的共享夹具与替身
（自原 test_final_review_r25.py 逐字搬移；非 pytest 收集模块）。"""
from __future__ import annotations

from pathlib import Path

import json
import os
import sys

REPO = Path(__file__).parents[2]

from godot_qa_toolkit.measurement.recipe import build_recipe

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

import pytest
import shutil

from tests.support.canonical_report import FakeGodot

# SEE-1831② 拆分适配：tests→src 私有符号 import 单源化到本模块，
# 各拆分文件经此处转发引用（E4a 聚合不因拆分上升）。
from godot_qa_toolkit.measurement.shadowio import (  # noqa: F401
    _prepare_shadow,
)
from godot_qa_toolkit.measurement.backup import (  # noqa: F401
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    _rel_within_root,
)
from godot_qa_toolkit.measurement.crapbuild import (  # noqa: F401
    _load_baseline_report,
)
import subprocess as sp
import tempfile



@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="fr25-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    # §SPEC-079 引用面：运行时映射归属只认 preload/load(...) 调用
    # 字面量——fixture 以真实 preload 引用 cell.gd，避免 zero-ref 短路在
    # 启动反例中先于真实拉起点返回（mutation 反例须到达 spawn_godot）。
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nconst TARGET := preload(\"res://src_game/cell.gd\")\n"
        "func test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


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
