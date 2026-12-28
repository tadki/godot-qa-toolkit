"""SEE-1820 Harden：真机适配逻辑的纯进程内快车道测试钉。

覆盖 §SPEC-H1 三个纯 Python 适配对象：
- tests/conftest.py `_see1820_resolve_real_input_paths` 的 runfiles
  相对 rootpath 解析、环境变量优先级、候选顺序与边界；
- tests/support/real_godot.py `gut_addon_src` 的候选优先级
  （GQT_FORMS_GUT_DIR > GQT_FORMS_GUT_CMDLN 父目录 > 家目录回退）与
  `engine_subprocess_env` 的 GQT_PERF_BUDGET_DIR 预算透传；
- tests/support/r6_child_env.py `_child_env` 的预算透传与边界。

全部用例不派生子进程、不拉起 Godot、不读取主检出或真实用户目录。
"""

from __future__ import annotations

import os
from pathlib import Path

from tests import conftest as root_conftest
from tests.support import real_godot as rg
from tests.support.r6_child_env import _child_env


def _write_file(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _isolate_gut_env(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("GQT_FORMS_GUT_DIR", raising=False)
    monkeypatch.delenv("GQT_FORMS_GUT_CMDLN", raising=False)
    return home


def _make_addon(path: Path) -> Path:
    _write_file(path / "gut_cmdln.gd", "#extends SceneTree\n")
    return path


def _env_value(key: str) -> str:
    return os.environ.get(key, "")


# ── tests/conftest.py :: _see1820_resolve_real_input_paths ──


def test_resolver_resolves_rootpath_under_main_for_both_keys(monkeypatch,
                                                             tmp_path):
    runfiles = tmp_path / "runfiles"
    real_bin = _write_file(tmp_path / "engine" / "Godot_v4.6.2", "#!/bin/sh\n")
    main_bin = runfiles / "_main" / "bin" / "godot"
    main_bin.parent.mkdir(parents=True)
    main_bin.symlink_to(real_bin)
    _write_file(runfiles / "bin" / "godot", "root candidate\n")
    gut_cmdln = _write_file(
        runfiles / "_main" / "addons" / "gut" / "gut_cmdln.gd",
        "#extends SceneTree\n")
    monkeypatch.setenv("RUNFILES_DIR", str(runfiles))
    monkeypatch.delenv("TEST_SRCDIR", raising=False)
    monkeypatch.setenv("GQT_GODOT_BIN", "bin/godot")
    monkeypatch.setenv("GQT_FORMS_GUT_CMDLN", "addons/gut/gut_cmdln.gd")

    root_conftest._see1820_resolve_real_input_paths()

    assert _env_value("GQT_GODOT_BIN") == str(real_bin.resolve())
    assert _env_value("GQT_FORMS_GUT_CMDLN") == str(gut_cmdln.resolve())


def test_resolver_test_srcdir_fallback_and_runfiles_dir_precedence(
        monkeypatch, tmp_path):
    rf_a = tmp_path / "rf_a"
    file_a = _write_file(rf_a / "_main" / "tool")
    rf_b = tmp_path / "rf_b"
    file_b = _write_file(rf_b / "_main" / "tool")

    monkeypatch.delenv("RUNFILES_DIR", raising=False)
    monkeypatch.setenv("TEST_SRCDIR", str(rf_a))
    monkeypatch.setenv("GQT_GODOT_BIN", "tool")
    root_conftest._see1820_resolve_real_input_paths()
    assert _env_value("GQT_GODOT_BIN") == str(file_a.resolve())

    monkeypatch.setenv("RUNFILES_DIR", str(rf_b))
    monkeypatch.setenv("TEST_SRCDIR", str(rf_a))
    monkeypatch.setenv("GQT_GODOT_BIN", "tool")
    root_conftest._see1820_resolve_real_input_paths()
    assert _env_value("GQT_GODOT_BIN") == str(file_b.resolve())


def test_resolver_uses_workspace_root_candidate_when_main_missing(
        monkeypatch, tmp_path):
    runfiles = tmp_path / "runfiles"
    target = _write_file(runfiles / "bin" / "godot")
    monkeypatch.setenv("RUNFILES_DIR", str(runfiles))
    monkeypatch.delenv("TEST_SRCDIR", raising=False)
    monkeypatch.setenv("GQT_GODOT_BIN", "bin/godot")

    root_conftest._see1820_resolve_real_input_paths()

    assert _env_value("GQT_GODOT_BIN") == str(target.resolve())


def test_resolver_noop_without_runfiles_root_even_if_cwd_has_relative_target(
        monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _write_file(tmp_path / "relbin")
    monkeypatch.delenv("RUNFILES_DIR", raising=False)
    monkeypatch.delenv("TEST_SRCDIR", raising=False)
    monkeypatch.setenv("GQT_GODOT_BIN", "relbin")

    root_conftest._see1820_resolve_real_input_paths()

    assert _env_value("GQT_GODOT_BIN") == "relbin"


def test_resolver_leaves_absolute_paths_untouched(monkeypatch, tmp_path):
    runfiles = tmp_path / "runfiles"
    runfiles.mkdir()
    target = _write_file(tmp_path / "real_engine")
    link = tmp_path / "link_engine"
    link.symlink_to(target)
    monkeypatch.setenv("RUNFILES_DIR", str(runfiles))
    monkeypatch.delenv("TEST_SRCDIR", raising=False)
    monkeypatch.setenv("GQT_GODOT_BIN", str(link))

    root_conftest._see1820_resolve_real_input_paths()

    assert _env_value("GQT_GODOT_BIN") == str(link)


def test_resolver_skips_directory_candidates(monkeypatch, tmp_path):
    runfiles = tmp_path / "runfiles"
    (runfiles / "_main" / "dirbin").mkdir(parents=True)
    monkeypatch.setenv("RUNFILES_DIR", str(runfiles))
    monkeypatch.delenv("TEST_SRCDIR", raising=False)
    monkeypatch.setenv("GQT_GODOT_BIN", "dirbin")

    root_conftest._see1820_resolve_real_input_paths()

    assert _env_value("GQT_GODOT_BIN") == "dirbin"


# ── tests/support/real_godot.py :: gut_addon_src ──


def test_gut_addon_src_uses_cmdln_parent_when_gut_dir_absent(
        monkeypatch, tmp_path):
    _isolate_gut_env(monkeypatch, tmp_path)
    addon = _make_addon(tmp_path / "addons" / "gut")
    monkeypatch.setenv("GQT_FORMS_GUT_CMDLN", str(addon / "gut_cmdln.gd"))

    assert rg.gut_addon_src() == addon


def test_gut_addon_src_prefers_gut_dir_over_cmdln_parent(monkeypatch,
                                                         tmp_path):
    _isolate_gut_env(monkeypatch, tmp_path)
    gut_dir = _make_addon(tmp_path / "explicit-gut")
    cmd_addon = _make_addon(tmp_path / "cmdln-gut")
    monkeypatch.setenv("GQT_FORMS_GUT_DIR", str(gut_dir))
    monkeypatch.setenv("GQT_FORMS_GUT_CMDLN", str(cmd_addon / "gut_cmdln.gd"))

    assert rg.gut_addon_src() == gut_dir


def test_gut_addon_src_prefers_cmdln_parent_over_home_fallback(
        monkeypatch, tmp_path):
    home = _isolate_gut_env(monkeypatch, tmp_path)
    _make_addon(home / "tools" / "KingOfLikes-Godot" / "addons" / "gut")
    cmd_addon = _make_addon(tmp_path / "cmdln-gut")
    monkeypatch.setenv("GQT_FORMS_GUT_CMDLN", str(cmd_addon / "gut_cmdln.gd"))

    assert rg.gut_addon_src() == cmd_addon


def test_gut_addon_src_falls_back_to_home_klol_addon(monkeypatch, tmp_path):
    home = _isolate_gut_env(monkeypatch, tmp_path)
    home_addon = _make_addon(
        home / "tools" / "KingOfLikes-Godot" / "addons" / "gut")

    assert rg.gut_addon_src() == home_addon


def test_gut_addon_src_rejects_empty_or_invalid_candidates(monkeypatch,
                                                           tmp_path):
    _isolate_gut_env(monkeypatch, tmp_path)
    cwd = tmp_path / "cwd"
    _write_file(cwd / "gut_cmdln.gd", "#extends SceneTree\n")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("GQT_FORMS_GUT_CMDLN", "")
    assert rg.gut_addon_src() is None

    monkeypatch.chdir(tmp_path)
    empty = tmp_path / "empty-addon"
    empty.mkdir()
    monkeypatch.setenv("GQT_FORMS_GUT_DIR", str(empty))
    assert rg.gut_addon_src() is None

    dir_entry_addon = tmp_path / "dir-entry-addon"
    (dir_entry_addon / "gut_cmdln.gd").mkdir(parents=True)
    monkeypatch.setenv("GQT_FORMS_GUT_DIR", str(dir_entry_addon))
    assert rg.gut_addon_src() is None


# ── tests/support/real_godot.py :: engine_subprocess_env ──


def test_engine_subprocess_env_passes_through_perf_budget_dir(
        monkeypatch, tmp_path):
    budget = str(tmp_path / "budget")
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR", budget)
    monkeypatch.setenv("GQT_SEE1820_LEAK", "1")

    env = rg.engine_subprocess_env(home_root=tmp_path / "home1")
    assert env["GQT_PERF_BUDGET_DIR"] == budget
    assert "GQT_SEE1820_LEAK" not in env

    keep = rg.engine_subprocess_env(keep_gqt_switches=True,
                                    home_root=tmp_path / "home2")
    assert keep["GQT_PERF_BUDGET_DIR"] == budget
    assert keep["GQT_SEE1820_LEAK"] == "1"


def test_engine_subprocess_env_perf_budget_absent_and_empty_boundaries(
        monkeypatch, tmp_path):
    monkeypatch.delenv("GQT_PERF_BUDGET_DIR", raising=False)
    env = rg.engine_subprocess_env(home_root=tmp_path / "home1")
    assert "GQT_PERF_BUDGET_DIR" not in env

    monkeypatch.setenv("GQT_PERF_BUDGET_DIR", "")
    env2 = rg.engine_subprocess_env(home_root=tmp_path / "home2")
    assert "GQT_PERF_BUDGET_DIR" not in env2


# ── tests/support/r6_child_env.py :: _child_env ──


def test_child_env_passes_through_perf_budget_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("GQT_G6_LEDGER", raising=False)
    budget = str(tmp_path / "budget")
    base = {"PATH": "/usr/bin:/bin", "GQT_PERF_BUDGET_DIR": budget,
            "GQT_SEE1820_LEAK": "1"}

    env = _child_env(base, tmp_path / "home")

    assert env["GQT_PERF_BUDGET_DIR"] == budget
    assert "GQT_SEE1820_LEAK" not in env


def test_child_env_perf_budget_absent_and_empty_boundaries(tmp_path):
    env = _child_env({"PATH": "/usr/bin:/bin"}, tmp_path / "home1")
    assert "GQT_PERF_BUDGET_DIR" not in env

    env2 = _child_env({"PATH": "/usr/bin:/bin", "GQT_PERF_BUDGET_DIR": ""},
                      tmp_path / "home2")
    assert "GQT_PERF_BUDGET_DIR" not in env2
