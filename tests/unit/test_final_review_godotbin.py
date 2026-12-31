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

from tests.unit.final_review_fixtures import _prepare_shadow  # noqa: F401

from tests.unit.final_review_fixtures import (  # noqa: F401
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

from godot_qa_toolkit.measurement.recipe import build_recipe

from godot_qa_toolkit.cli import build_parser

from tests.support.canonical_report import FakeGodot



REPO = Path(__file__).parents[2]

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""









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









