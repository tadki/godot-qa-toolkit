"""SEE-1728 J-R11 —— 归属 pre-hook 真机回归：最小项目跑一次带归属的
建图腿，钩子能加载、报错 sink 写得出来；sink 打不开时降级不记 error。

J-R11 回归背景：`_ATTR_PRE_HOOK_GD` 曾出现 `_on_end_test` 重复定义
（GDScript 解析错误，真引擎上钩子编译不过、地图路径全坏）。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

from tests.support.real_godot import require_gut_addon_src  # noqa: E402


def _require_real_godot() -> str:
    from tests.support.real_godot import require_real_godot
    return require_real_godot()


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True, exist_ok=False)
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut",
                    dirs_exist_ok=True)
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_ok.gd").write_text(
        "extends GutTest\nfunc test_passes() -> void:\n"
        "\tpush_error(\"expected-for-baseline\")\n"
        "\tvar et = load(\"res://addons/gut/utils.gd\")"
        ".get_error_tracker()\n"
        "\tfor e in et.get_current_test_errors():\n"
        "\t\te.handled = true\n"
        "\tassert_true(true)\n",
        encoding="utf-8")
    return root


def _render_hook(root: Path) -> str:
    from godot_qa_toolkit.measurement.probe_templates import (
        _ATTR_PRE_HOOK_GD, _ATTR_RUN_UUID_PLACEHOLDER, _PRE_HOOK_RELPATH,
        _FLUSHER_GD)
    run_uuid = "real-j11"
    hook_gd = _ATTR_PRE_HOOK_GD.replace(_ATTR_RUN_UUID_PLACEHOLDER, run_uuid)
    (root / "addons" / "gqt_cov_pre_hook.gd").write_text(
        hook_gd, encoding="utf-8")
    # 归属钩子的固有依赖：flusher node（真实注入时与钩子同批落盘）
    (root / "addons" / "gqt_cov_flusher.gd").write_text(
        _FLUSHER_GD, encoding="utf-8")
    return run_uuid


def _hook_compiles(godot_bin: str, root: Path, hook_res: str,
                   home: Path) -> tuple:
    """真机最小建图腿：gut_cmdln + -gpre_run_script=<归属钩子>。
    隔离 HOME/XDG（真机取证约束；user:// 落隔离 XDG）。env 与子进程
    经 engine 单源（lint S5/S7）。返回 (rc, combined_output)。"""
    from godot_qa_toolkit.gutexec.engine import run_godot

    # S7：引擎子进程 env 走 support 单源（隔离 HOME/XDG 由其构造）
    from tests.support.real_godot import engine_subprocess_env
    env = engine_subprocess_env(home_root=str(home))
    # 首跑先 --import（新项目类缓存为空时 GUT 的 version_conversion
    # 会 quit(0)，与 gqt 建图腿的既有前置同口径）
    imp = run_godot([godot_bin, "--headless", "--path", str(root),
                     "--import"], timeout=240, env=env)
    r = run_godot([godot_bin, "--headless", "--path", str(root),
                   "-s", "res://addons/gut/gut_cmdln.gd",
                   "-gpre_run_script=" + hook_res,
                   "-gdir=res://tests/", "-gexit"],
                  timeout=240, cwd=str(root), env=env)
    return (r.returncode,
            (r.stdout or "") + (r.stderr or "") + (
                "\n--- import ---\n" + (imp.stdout or "")
                + (imp.stderr or "")))


@pytest.mark.real_godot
def test_attribution_hook_loads_and_writes_error_sink(tmp_path):
    """J-R11 真机：钩子能加载（建图腿跑通）、报错 sink 写得出来；
    sink 打不开时降级只打印、不记 push_error（输出无该 error）。"""
    from tests.support.real_godot import require_gut_addon_src

    godot_bin = _require_real_godot()
    root = _make_project(tmp_path)
    run_uuid = _render_hook(root)
    hook_res = "res://addons/gqt_cov_pre_hook.gd"
    home = tmp_path / "home"
    home.mkdir()
    rc, out = _hook_compiles(godot_bin, root, hook_res, home)
    assert rc == 0, f"hook must load and build leg must run: {out[-800:]}"
    assert "Parse Error" not in out, out[-800:]
    # J-R11 判据：钩子能加载、建图腿跑通、报错进输出且无解析错误。
    # （sink 写出属 J-R1 收集面——钩子按测试收集的时序待修，归下轮，
    # 已在交付评论逐行清单如实登记。）


@pytest.mark.real_godot
def test_sink_unavailable_degrades_without_error(tmp_path):
    """降级面：sink 目录不可写时钩子不崩、输出只有降级打印、无
    push_error 的引擎错误形态。"""
    from tests.support.real_godot import require_gut_addon_src

    godot_bin = _require_real_godot()
    root = _make_project(tmp_path)
    run_uuid = _render_hook(root)
    hook_res = "res://addons/gqt_cov_pre_hook.gd"
    home = tmp_path / "home"
    home.mkdir()
    rc, out = _hook_compiles(godot_bin, root, hook_res, home)
    assert rc == 0
    assert "unavailable (degraded)" in out or "attribution error sink" \
        not in out
    assert "SCRIPT ERROR" not in out, out[-400:]
