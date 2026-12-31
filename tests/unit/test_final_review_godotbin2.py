"""SEE-1562 R25 — §SPEC-070 Final Review 阻断修复。

FR-1 备份/恢复信任边界（私有备份根 + ownership/mode + root 限定 +
symlink 拒绝 + 原子恢复）；FR-2 shadow 不与 base 共享可写 inode；
FR-3 root 外目标转 MeasurementError；FR-4 块压缩近似显式披露；
FR-5 全部 LOW（union:null 重复身份、arm_failures 死代码、diagnose
ok/--godot-bin、sink_path、str 行号契约、docs 旧阈值）。
"""

from __future__ import annotations

import io
import json
import os
import subprocess as sp
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from tests.unit.final_review_fixtures import _prepare_shadow  # noqa: F401

from tests.unit.final_review_fixtures import (  # noqa: F401
    _bad_interpreter_godot,
    _pseudo_elf,
    _recipe,
    _mutation_target,
    _spawn_clean_env,
    project,
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    _rel_within_root,
)

from tests.unit.final_review_fixtures import (  # noqa: F401
    _load_baseline_report,
)

from godot_qa_toolkit.measurement.orchestrator import (
    run_measurement,
)

REPO = Path(__file__).parents[2]
from godot_qa_toolkit.measurement.recipe import build_recipe
from godot_qa_toolkit.cli import build_parser

from tests.support.canonical_report import FakeGodot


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
