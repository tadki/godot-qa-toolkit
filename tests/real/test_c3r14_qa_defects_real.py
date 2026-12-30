"""真机车道：由 tests/unit/test_c3r14_qa_defects.py 搬入的真机用例。"""

from __future__ import annotations

from pathlib import Path  # gazelle:include_dep //:cli_subproc_py_info

import pytest


@pytest.mark.real_godot
def test_two_real_processes_concurrent_coverage(tmp_path, monkeypatch):
    """R16 退回项 1：两个**真进程** + 干净 gdtoolkit 缓存并发 coverage
    ——进程级预热（cli.main 分发前 + Parser._get_parser wrap）兜住任何
    路径的第一次 parse()。双线程测试里 `_WARMED` 让第二次调用直接返回，
    测不到进程级竞争。"""
    import os as _os
    import shutil as _sh
    import subprocess as _sp
    import sys as _sys

    home = tmp_path / "home"
    home.mkdir()
    # 干净 gdtoolkit 缓存（竞争前提）
    cache = home / ".cache" / "gdtoolkit"
    if cache.exists():
        _sh.rmtree(cache)
    from tests.support.real_godot import (engine_import_project,
                                          engine_subprocess_env,
                                          require_real_godot)
    godot = require_real_godot()
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "tests" / "a").mkdir(parents=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "src" / "calc.gd").write_text(
        "extends RefCounted\nfunc f(a):\n\treturn a\n")
    (proj / "tests" / "a" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a():\n\tpass\n")
    (proj / ".gutconfig.json").write_text(
        '{"dirs": ["res://tests/a"], "include_subdirs": false,'
        ' "prefix": "test_"}')
    import sys as _sys2
    _sys2.path.insert(0, str(Path(__file__).parents[1] / "unit"))
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata

    install_recipe(proj)
    ensure_addon_metadata(proj)
    gut = _os.environ.get("GQT_FORMS_GUT_DIR", "")
    if gut and (Path(gut) / "gut_cmdln.gd").is_file():
        _sh.copytree(gut, proj / "addons" / "gut")
    src_root = Path(__file__).parents[2] / "src"
    env = engine_subprocess_env(
        extra={"XDG_CACHE_HOME": str(home / ".cache"),
               "XDG_DATA_HOME": str(home / ".data"),
               "TMPDIR": str(tmp_path),
               "PYTHONPATH": str(src_root),
               "GQT_GODOT_BIN": godot},
        home_root=str(home.parent))
    engine_import_project(proj, godot_bin=godot, env=env, timeout=300)
    # 竞争目标 = gdtoolkit 语法缓存目录（任意触发 parse 的命令同源）；
    # measure complexity 触发 gdtoolkit parse 且无 map 依赖——最小夹具
    # （无 gherkin 臂）上 coverage 必然 no_attribution_map，故用
    # complexity 承载真进程并发竞争；coverage ×10 轮形态在 KOL 判据跑。
    if cache.exists():
        _sh.rmtree(cache)  # 竞争前提：干净 gdtoolkit 缓存
    procs = [
        _sp.Popen(
            [_sys.executable, "-m", "godot_qa_toolkit.cli", "measure",
             "complexity", str(proj / "src")],
            stdout=_sp.PIPE, stderr=_sp.PIPE, text=True, env=env)
        for _ in range(2)]
    errs: list = []
    outs: list = []
    for i, pr in enumerate(procs):
        o, e = pr.communicate(timeout=300)
        errs.append(e or "")
        outs.append(o or "")
        assert pr.returncode == 0, (
            f"process {i} rc={pr.returncode}: stderr={errs[i][-400:]} "
            f"stdout={outs[i][-400:]}")
    joined = "\n".join(errs)
    assert "FileExistsError" not in joined, joined[-800:]
    assert "proceeding WITHOUT" not in joined
