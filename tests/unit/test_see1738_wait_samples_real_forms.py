"""SEE-1738 §SPEC-024 —— 等待上限样本跨进程保存（真机用例）。

Owner 2026-12-12 裁决：样本落盘在项目 `.qa-cache` 下、按选面键区分，跨
进程与跨次运行共享；同一选面跨进程累计满 5 个样本后，请求里的等待上限
等于推导值、`summary.host_wait.source=derived` 且样本数在场。

夹具（最小工程，真 GUT）：`src/pair.gd` 的 `same` 未被测试调用——它上面
的 3 个变异点全部存活（test 不看它），每次运行留下 3 条**完整腿**样本。
第 1 次运行：3 条 < 5 → 仍走缺省；第 2 次运行（同进程内第二个 CLI 入口，
样本经盘表共享）：第 3 条腿的请求能看到 5 条样本 → `source=derived`。

修前读数（`c896783`）：样本只在进程内存、每次运行清零——两次运行各 3 条，
永远攒不满 5，`source` 恒为 default；交付头：第二次运行 derived。
"""


from __future__ import annotations

import contextlib  # gazelle:include_dep //:cli_subproc_py_info
import io
import json
import shutil
import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


from tests.support.real_godot import (  # noqa: E402
    engine_import_project, engine_subprocess_env, require_gut_addon_src,
    require_real_godot)

PAIR_GD = (
    "extends RefCounted\n"
    "\n"
    "func used(x: int) -> int:\n"
    "\treturn x + 1\n"
    "\n"
    "func idle(a: int, b: int) -> bool:\n"
    "\treturn a == b\n")

PAIR_TEST_GD = (
    "extends GutTest\n"
    "\n"
    "func test_used() -> void:\n"
    "\tvar p = load(\"res://src/pair.gd\").new()\n"
    "\tassert_eq(p.used(1), 2)\n")


def _make_project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut",
                    dirs_exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        f"config/name=\"{root.name}\"\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests"], "include_subdirs": True,
         "should_exit": True}) + "\n", encoding="utf-8")
    gk = root / "addons" / "gqt_gherkin"
    (gk / "features").mkdir(parents=True)
    (gk / "features" / "probe.feature").write_text(
        "Feature: probe\n  Scenario: trivial\n    Given nothing\n",
        encoding="utf-8")
    (gk / "harness.gd").write_text("extends Node\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "pair.gd").write_text(PAIR_GD, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_pair.gd").write_text(PAIR_TEST_GD,
                                                 encoding="utf-8")
    return root


def _run_main(root: Path) -> dict:
    from godot_qa_toolkit.cli import main
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(
            io.StringIO()):
        main(["mutation", "src/pair.gd", "--project-root", str(root),
              "--lines", "7", "--jobs", "1", "--timeout", "120"])
    return json.loads(buf.getvalue())


@pytest.mark.real_godot
def test_wait_samples_shared_across_runs(tmp_path, monkeypatch):
    """§SPEC-024：同选面跨次运行累计满 5 个样本后，等待上限读回推导值
    （`summary.host_wait.source=derived`、样本数在场）。"""
    root = _make_project(tmp_path)
    env = engine_subprocess_env(home_root=str(tmp_path / "isol"),
                                godot_bin=require_real_godot())
    engine_import_project(root, godot_bin=env["GQT_GODOT_BIN"], env=env)
    for key in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME",
                "TMPDIR", "GQT_GODOT_BIN"):
        if key in env:
            monkeypatch.setenv(key, env[key])
    from godot_qa_toolkit.mutation import truth_select
    monkeypatch.delenv(ams.ENV_MODE, raising=False)
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)
    monkeypatch.delenv("GQT_MUTATION_WORKER", raising=False)
    # 最小夹具无 Gherkin addon 声明（schema/validator 缺席，臂必 invalid）；
    # 账本读门不豁免 invalid 臂的盘上 feature，故显式停用该臂对齐账本契约。
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    monkeypatch.delenv("GQT_MUTATION_HOST_WAIT_MS", raising=False)
    # §SPEC-031 D-2：本用例经 CLI 走到 runner 的选面路径，产品代码会对
    # 模块全局 `_FACE_SCRIPT_BY_BASENAME` 赋值——用既有 monkeypatch 复原
    # 手法在收尾还原（§SPEC-002 的 g5 门要求用例前后全局零差异）。
    from godot_qa_toolkit.mutation import runner as _runner_mod
    monkeypatch.setattr(_runner_mod, "_FACE_SCRIPT_BY_BASENAME",
                        dict(_runner_mod._FACE_SCRIPT_BY_BASENAME))

    first = _run_main(root)
    hw1 = (first.get("summary") or {}).get("host_wait") or {}
    assert hw1.get("source") != "derived", (
        f"首轮 3 条样本不足 5 → 缺省：{hw1}")
    samples_file = root / ".qa-cache" / "host-wait-samples.json"
    assert samples_file.is_file(), "样本必须落盘在 .qa-cache 下"
    doc = json.loads(samples_file.read_text(encoding="utf-8"))
    assert sum(len(v) for v in doc.values()) >= 3, doc

    second = _run_main(root)
    hw2 = (second.get("summary") or {}).get("host_wait") or {}
    assert hw2.get("source") == "derived", (
        f"跨次运行累计满 5 条后必须读回推导值：{hw2}")
    assert int(hw2.get("samples") or 0) >= 5, hw2
    # 样本耗时很小（~1 秒级）→ 推导值落在 30 秒下限（口径不变）。
    assert hw2.get("ms") == 30000, hw2
