"""SEE-1728 J-R11 / SEE-1733 ①f（J-R13 改真断言）——归属 pre-hook 真机
回归：最小项目跑一次带归属的建图腿，钩子能加载、报错 sink 真写得出来
（按测试收集、含 handled 记录）；跑过且零报错的腿 sink 是已知空集
（[]）；sink 打不开时降级只打印、不记 error。

J-R11 回归背景：`_ATTR_PRE_HOOK_GD` 曾出现 `_on_end_test` 重复定义
（GDScript 解析错误，真引擎上钩子编译不过、地图路径全坏）。
J-R13/SEE-1733 背景：旧两条用例名不副实（没断言 sink 写出、没把 sink
弄成不可用）——本文件即真断言版；取数方式（end_run 按 tracker 的
`errors.items` 收集）由真机探针定性（end_test 信号时刻 tracker 的
`_current_test_id` 已被 GUT 重置，`get_current_test_errors()` 恒空）。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

from tests.support.real_godot import (  # noqa: E402
    engine_subprocess_env, require_gut_addon_src)


def _require_real_godot() -> str:
    from tests.support.real_godot import require_real_godot
    return require_real_godot()


def _project_files(root: Path, test_body: str) -> None:
    gut_src = require_gut_addon_src()
    (root / "addons" / "gut").mkdir(parents=True, exist_ok=False)
    shutil.copytree(gut_src, root / "addons" / "gut", dirs_exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        f"config/name=\"{root.name}\"\n", encoding="utf-8")
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_ok.gd").write_text(test_body, encoding="utf-8")


_ERR_HANDLING_BODY = (
    "extends GutTest\n"
    "func test_passes() -> void:\n"
    "\tpush_error(\"expected-for-baseline\")\n"
    "\tvar et = load(\"res://addons/gut/utils.gd\").get_error_tracker()\n"
    "\tfor e in et.get_current_test_errors():\n"
    "\t\te.handled = true\n"
    "\tassert_true(true)\n")

_CLEAN_BODY = (
    "extends GutTest\n"
    "func test_clean_passes() -> void:\n"
    "\tassert_eq(1 + 1, 2)\n")


def _render_hook(root: Path, run_uuid: str) -> str:
    """真实注入组合（instrument._hook_templates 同款）：attr 钩子 +
    attr flusher。返回隔离 user:// 里 errors sink 的目录。"""
    from godot_qa_toolkit.measurement.probe_templates import (
        _ATTR_FLUSHER_GD, _ATTR_PRE_HOOK_GD, _ATTR_RUN_UUID_PLACEHOLDER,
        _PRE_HOOK_RELPATH)
    hook_gd = _ATTR_PRE_HOOK_GD.replace(_ATTR_RUN_UUID_PLACEHOLDER,
                                        run_uuid)
    (root / "addons" / "gqt_cov_pre_hook.gd").write_text(
        hook_gd, encoding="utf-8")
    (root / "addons" / "gqt_cov_flusher.gd").write_text(
        _ATTR_FLUSHER_GD, encoding="utf-8")
    return run_uuid


def _run_leg(godot_bin: str, root: Path, home: Path,
             do_import: bool = True) -> tuple:
    """真机最小建图腿：gut_cmdln + -gpre_run_script=<归属钩子>。隔离
    HOME/XDG（真机取证约束；user:// 落隔离 XDG）。返回 (rc, combined,
    errors_sinks)。"""
    from godot_qa_toolkit.gutexec.engine import run_godot

    env = engine_subprocess_env(home_root=str(home))
    imp_out = ""
    if do_import:
        imp = run_godot([godot_bin, "--headless", "--path", str(root),
                         "--import"], timeout=240, env=env)
        imp_out = "\n--- import ---\n" + (imp.stdout or "") + \
            (imp.stderr or "")
    r = run_godot([godot_bin, "--headless", "--path", str(root),
                   "-s", "res://addons/gut/gut_cmdln.gd",
                   "-gpre_run_script=res://addons/gqt_cov_pre_hook.gd",
                   "-gdir=res://tests/", "-gexit"],
                  timeout=240, cwd=str(root), env=env)
    out = (r.stdout or "") + (r.stderr or "") + imp_out
    data_dir = home / "xdg" / "data"
    sinks = sorted(p for p in data_dir.rglob("qa-cov-attr-errors-*.txt")
                   if p.is_file())
    return (r.returncode, out, sinks)


def _user_app_dir(home: Path, project_name: str) -> Path:
    return home / "xdg" / "data" / "godot" / "app_userdata" / project_name


@pytest.mark.real_godot
def test_attribution_hook_loads_and_writes_error_sink(tmp_path):
    """J-R11/J-R13 真机：钩子能加载（建图腿跑通、无解析错误），报错
    sink 真写得出来——内容是 JSON 数组、含被置 handled 的那条记录、
    test 身份是 tracker 的 test_id。"""
    godot_bin = _require_real_godot()
    root = tmp_path / "proj"
    root.mkdir()
    _project_files(root, _ERR_HANDLING_BODY)
    run_uuid = _render_hook(root, "j11-sink")
    home = tmp_path / "home"
    home.mkdir()
    rc, out, sinks = _run_leg(godot_bin, root, home)
    assert rc == 0, f"hook must load and build leg must run: {out[-800:]}"
    assert "Parse Error" not in out, out[-800:]
    assert len(sinks) == 1, f"exactly one errors sink expected: {sinks}"
    recs = json.loads(sinks[0].read_text(encoding="utf-8"))
    assert isinstance(recs, list) and len(recs) >= 1, recs
    pushed = [r for r in recs
              if "expected-for-baseline" in str(r.get("msg", ""))]
    assert pushed, f"push_error 记录必须在 sink 里：{recs}"
    rec = pushed[0]
    assert "test_passes" in str(rec.get("test", "")), rec
    # sink 记录不看 handled（收集面全量），契约键形态 type|msg|loc|test
    assert set(rec) >= {"test", "type", "msg", "loc"}, rec


@pytest.mark.real_godot
def test_clean_leg_writes_empty_sink_array(tmp_path):
    """§SPEC-003 真机面：钩子跑过且零报错 → sink 在场且是空数组
    `[]`（已知空基线）；sink 缺席才是不可得。"""
    godot_bin = _require_real_godot()
    root = tmp_path / "proj"
    root.mkdir()
    _project_files(root, _CLEAN_BODY)
    _render_hook(root, "j-clean-sink")
    home = tmp_path / "home"
    home.mkdir()
    rc, out, sinks = _run_leg(godot_bin, root, home)
    assert rc == 0, out[-500:]
    assert len(sinks) == 1, f"干净腿也必须写 sink（已知空集）：{sinks}"
    assert json.loads(sinks[0].read_text(encoding="utf-8")) == []


def _block_sink_with_dir_collision(home: Path, project_name: str,
                                   run_uuid: str,
                                   project_root: Path) -> threading.Event:
    """真机降级触发器：监视 /proc 找到本腿的引擎进程（cmdline 含项目
    路径），在 end_run 写 sink 之前抢先创建与 sink 同名的**目录**——
    FileAccess.open 对目录路径必败（降级打印路径），引擎其余 user://
    写面（日志/快照）不受影响。返回停止事件。"""
    stop = threading.Event()
    app_dir = _user_app_dir(home, project_name)
    app_dir.mkdir(parents=True, exist_ok=True)

    def _watch() -> None:
        root_bytes = str(project_root).encode()
        while not stop.is_set():
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                try:
                    cmdline = (Path("/proc") / entry / "cmdline").read_bytes()
                except OSError:
                    continue
                if root_bytes in cmdline and b"godot" in \
                        (Path("/proc") / entry / "comm").read_bytes().lower():
                    (app_dir / f"qa-cov-attr-errors-{run_uuid}-"
                     f"{entry}.txt").mkdir(parents=True, exist_ok=True)
                    return

    t = threading.Thread(target=_watch, daemon=True)
    t.start()
    return stop


@pytest.mark.real_godot
def test_sink_unavailable_degrades_without_error(tmp_path):
    """降级面（J-R13 真断言版）：sink 打不开（同名目录占位）时钩子不
    崩、输出有降级打印 `unavailable (degraded)`、不记引擎 error（无
    push_error 的 SCRIPT ERROR 形态）、sink 文件缺席、腿照常通过。"""
    godot_bin = _require_real_godot()
    root = tmp_path / "proj"
    root.mkdir()
    _project_files(root, _ERR_HANDLING_BODY)
    run_uuid = _render_hook(root, "j-degrade-sink")
    home = tmp_path / "home"
    home.mkdir()
    # 导入先行——监视线程按项目路径认进程，导入与腿同路径，先启动
    # 监视会把导入进程的 pid 当成腿的 pid（碰撞目录建错、降级不触发）。
    from godot_qa_toolkit.gutexec.engine import run_godot

    env = engine_subprocess_env(home_root=str(home))
    run_godot([godot_bin, "--headless", "--path", str(root), "--import"],
              timeout=240, env=env)
    stop = _block_sink_with_dir_collision(home, root.name, run_uuid, root)
    try:
        rc, out, sinks = _run_leg(godot_bin, root, home, do_import=False)
    finally:
        stop.set()
    assert rc == 0, f"降级不改变腿的通过语义：{out[-600:]}"
    assert "unavailable (degraded)" in out, \
        f"必须有降级打印：{out[-800:]}"
    assert not [p for p in sinks if p.is_file()], \
        "sink 打不开时 sink 文件不得存在"
    assert "SCRIPT ERROR" not in out, out[-400:]
