"""真机车道：由 tests/unit/test_see1717_gut_diagnostics.py 搬入的真机用例。"""

from __future__ import annotations

import json
import os
import shutil

import pytest

from godot_qa_toolkit.gutrun import cmd_gut_run
from tests.support.perf_fixtures import fix_abundant_snapshot as _fix_abundant_snapshot


@pytest.mark.real_godot
def test_gut_run_load_failure_diagnostics_passthrough_real_godot(
        tmp_path, capsys, monkeypatch):
    """§SPEC-027 真机端到端（Owner 终裁只传 error 级）：解析失败脚本在
    场时 `gut run` 的 ok 与退出码跟 GUT 走（GUT 9.6 不中断 → ok=true、
    rc=0）；GUT 的 [WARNING] 行不透传；Godot 的两条 error 原话（含
    at: 位置行）以 source=Godot 透传；壳侧失败（failures=[]）与 GUT/
    Godot 诊断可区分。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_ok.gd").write_text(
        "extends GutTest\n\n\nfunc test_passes() -> void:\n"
        "\tassert_true(true)\n", encoding="utf-8")
    (root / "tests" / "unit" / "test_broken.gd").write_text(
        "extends GutTest\n\n\nfunc test_broken(:\n"
        "\tthis line is not valid gdscript +++\n", encoding="utf-8")
    monkey_env = {"GQT_GODOT_BIN": godot_bin}
    old = {k: os.environ.get(k) for k in monkey_env}
    os.environ.update(monkey_env)
    from godot_qa_toolkit.cli import build_parser

    try:
        args = build_parser().parse_args(
            ["gut", "run", "--project-root", str(root),
             "--jobs", "1", "--timeout", "120"])
        rc = cmd_gut_run(args)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    # ok 与退出码跟 GUT 走：不中断 → ok=true、rc=0
    assert rc == 0 and out["ok"] is True, out
    diags = out["summary"]["gut_diagnostics"]
    assert diags, "Godot 的 error 原话应透传出场"
    assert all(d["level"] == "error" for d in diags)
    sources = {d["source"] for d in diags}
    assert sources == {"godot"}, sources
    texts = "\n".join(d["text"] for d in diags)
    assert "Parse Error: Expected parameter name." in texts
    assert "at: GDScript::reload" in texts
    assert 'Failed to load script "res://tests/unit/test_broken.gd"' in texts
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    assert not any("does not extend GutTest" in d["text"] for d in diags), \
        "低于 error 的 GUT [WARNING] 行不透传"
    # 壳侧失败与诊断可区分：ok=true 时 failures=[]（壳无失败）
    assert out["failures"] == []
def _write_min_project(root, gut_src, files):
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut")
    (root / "tests" / "unit").mkdir(parents=True)
    for name, body in files.items():
        (root / "tests" / "unit" / name).write_text(body, encoding="utf-8")
def _run_gut_real(root, godot_bin, *extra):
    """真机调用封装：GQT_GODOT_BIN 注入 → cmd_gut_run → (rc, JSON)。"""
    monkey_env = {"GQT_GODOT_BIN": godot_bin}
    old = {k: os.environ.get(k) for k in monkey_env}
    os.environ.update(monkey_env)
    from godot_qa_toolkit.cli import build_parser
    import io
    import contextlib

    try:
        args = build_parser().parse_args(
            ["gut", "run", "--project-root", str(root), *extra])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cmd_gut_run(args)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return rc, json.loads(buf.getvalue())
GREEN_GD = ("extends GutTest\n\n\nfunc test_passes() -> void:\n"
            "\tassert_true(true)\n")
BROKEN_GD = ("extends GutTest\n\n\nfunc test_broken(:\n"
             "\tthis line is not valid gdscript +++\n")
WRAPPER_GD = ("extends \"res://tests/unit/does_not_exist_base.gd\"\n\n\n"
              "func test_wrapper() -> void:\n\tassert_true(true)\n")
def _godot_diag_texts(out):
    diags = out["summary"].get("gut_diagnostics") or []
    return [d for d in diags if d["source"] == "godot"], "\n".join(
        d["text"] for d in diags if d["source"] == "godot")
@pytest.mark.real_godot
def test_gut_run_resident_load_failure_diagnostics_real_godot(
        tmp_path, capsys, monkeypatch):
    """SEE-1728 §SPEC-003(a) 真机（常驻通道，旧用例改钉）：jobs=4 两份脚本
    （绿测 + 解析坏测）→ 坏测片被宿主预检剔出执行清单（scripts_dropped），
    其余片照跑 → ok=true、rc=0、failures=[]；Godot 的 Parse Error 原话经
    gut_diagnostics（source=godot）点名，坏脚本不在 executed_scripts。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    _fix_abundant_snapshot(monkeypatch)
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_broken.gd": BROKEN_GD})
    rc, out = _run_gut_real(root, godot_bin, "--jobs", "4",
                            "--timeout", "120")
    # 改钉（SEE-1728）：旧断言 rc==1 / ok=False / failures 非空是 A 生效前的
    # 拒片形态；A 之后坏脚本被剔除、其余照跑 → 与冷通道等价。
    assert rc == 0 and out["ok"] is True, out
    assert out["failures"] == []
    bad_shard = next(s for s in out["summary"]["shards"]
                     if "res://tests/unit/test_broken.gd" in s["scripts"])
    assert bad_shard["scripts_dropped"] == ["res://tests/unit/test_broken.gd"]
    assert bad_shard["status"] == "not_run"
    godot_diags, texts = _godot_diag_texts(out)
    assert godot_diags, "Godot 的 error 原话应经合流腿日志透传"
    assert all(d["level"] == "error" for d in godot_diags)
    assert "Parse Error" in texts
    assert "res://tests/unit/test_broken.gd" in texts
    assert not any("res://tests/unit/test_broken.gd" in s.get(
        "executed_scripts") or [] for s in out["summary"]["shards"])
    # GUT 的 [WARNING]/[INFO] 不透传（低于 error）
    assert not any("does not extend GutTest" in d["text"]
                   for d in out["summary"].get("gut_diagnostics") or [])
@pytest.mark.real_godot
def test_gut_run_channels_agree_on_load_failure_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：同一选面（绿测 + 解析坏测）三种形态——`--jobs 1`
    （冷通道单片）、`--jobs 4`（常驻分片）、显式两脚本 `--jobs 1`（常驻单片）
    ——ok、退出码、summary.totals 三项一致；坏脚本每次经 gut_diagnostics
    （source=godot，含 Parse Error 与路径）点名且不在 executed_scripts。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_broken.gd": BROKEN_GD})
    forms = [
        ("--jobs", "1"),
        ("--jobs", "4"),
        ("--jobs", "1", "--tests",
         "res://tests/unit/test_ok.gd,res://tests/unit/test_broken.gd"),
    ]
    readings = []
    for form in forms:
        rc, out = _run_gut_real(root, godot_bin, *form, "--timeout", "120")
        readings.append((form, rc, out))
        godot_diags, texts = _godot_diag_texts(out)
        assert godot_diags, form
        assert "Parse Error" in texts, form
        assert "res://tests/unit/test_broken.gd" in texts, form
        assert not any("res://tests/unit/test_broken.gd" in s.get(
            "executed_scripts") or [] for s in out["summary"]["shards"]), form
    ok_rc = {(rc, out["ok"]) for _, rc, out in readings}
    totals = {json.dumps(out["summary"]["totals"], sort_keys=True)
              for _, _, out in readings}
    assert ok_rc == {(0, True)}, readings
    assert len(totals) == 1, [t for t in totals]
@pytest.mark.real_godot
def test_gut_run_only_bad_scripts_fail_close_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：只有坏脚本的选面——冷通道单片（`--jobs 1`）与
    常驻形态（显式两个坏脚本 `--jobs 1`）都是 not_run、ok=false、退出码 1、
    failures 逐片带 no_tests_ran（R-3 自洽），坏脚本被点名。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(), {
        "test_bad1.gd": BROKEN_GD,
        "test_bad2.gd": BROKEN_GD.replace("test_broken(", "test_bad2("),
    })
    forms = [
        ("--jobs", "1"),
        ("--jobs", "1", "--tests",
         "res://tests/unit/test_bad1.gd,res://tests/unit/test_bad2.gd"),
    ]
    for form in forms:
        rc, out = _run_gut_real(root, godot_bin, *form, "--timeout", "120")
        assert rc == 1 and out["ok"] is False, (form, out)
        statuses = {s["status"] for s in out["summary"]["shards"]}
        assert statuses == {"not_run"}, (form, statuses)
        assert any(f.get("reason") == "no_tests_ran"
                   for f in out["failures"]), (form, out["failures"])
        _godot_diags, texts = _godot_diag_texts(out)
        assert "Parse Error" in texts, form
@pytest.mark.real_godot
def test_gut_run_wrapper_script_dropped_not_timeout_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：`load()` 非 null 但 `can_instantiate()==false` 的
    包装脚本（extends 目标缺失）同样被剔除；该片不是 timeout，绿测片照常
    passed，ok=true。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    _fix_abundant_snapshot(monkeypatch)
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_wrapper.gd": WRAPPER_GD})
    rc, out = _run_gut_real(root, godot_bin, "--jobs", "4",
                            "--timeout", "120")
    assert rc == 0 and out["ok"] is True, out
    wrapper_shard = next(
        s for s in out["summary"]["shards"]
        if "res://tests/unit/test_wrapper.gd" in s["scripts"])
    assert wrapper_shard["scripts_dropped"] == [
        "res://tests/unit/test_wrapper.gd"]
    assert wrapper_shard["status"] != "timeout"
