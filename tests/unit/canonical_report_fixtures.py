"""SEE-1831② test_canonical_report_* 拆分文件的共享夹具与替身
（自原 test_canonical_report_see1546.py 逐字搬移；非 pytest 收集
模块——S4 允许测试导入非 test_ 前缀的共享 helper 模块）。"""
from __future__ import annotations

from pathlib import Path

import json

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc


func probe_only() -> int:
\treturn 7
"""

TARGET_SRC_2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""



import pytest

from tests.support.canonical_report import FakeGodot


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="canon-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    (game / "node.gd").write_text(TARGET_SRC_2)
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


class FailingConfigFaceGodot(FakeGodot):
    """H-1 反例注入：gut_full 臂（无 .gqt-run-）的 GUT 输出带一个普通
    测试失败（rc=1 + Run Summary 段 [Failed] 形态，非启动失败）。

    S6.3 §SPEC-060a：失败只注入**插桩**运行（-gpre_run_script 在场），
    无插桩懒基线运行保持绿——该失败相对基线是**真新增**，门控语义
    按新口径成立。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if ("gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd
                and "-gpre_run_script=" in cmd):
            r.returncode = 1
            # SEE-1623 M10：注入失败置于 Run Summary 段（真实引擎的
            # 回显形态）——脚本归属不可知 → 裸名身份与基线/声明匹配。
            r.stderr = ("= Run Summary\n"
                        "- test_font_row_height\n"
                        "  [Failed] Expected row height 12 got 13\n")
        return r


class TwoFailuresConfigFaceGodot(FakeGodot):
    """§SPEC-061b 反例注入：gut_full 臂两个普通失败——字体族（基线内）+
    一个「插桩不容忍」契约测试（原文匹配撞探针行）。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            # SEE-1623 M10：注入失败置于 Run Summary 段（真实回显形态，
            # 脚本归属不可知 → 裸名身份与基线/声明匹配）。
            r.stderr = ("= Run Summary\n"
                        "- test_font_row_height\n"
                        "  [Failed] Expected row height 12 got 13\n"
                        "- test_intolerant_probe_shape\n"
                        "  [Failed] byte-exact source contract sees probe "
                        "lines\n")
        return r


class UnparseableFaceGodot(FakeGodot):
    """§SPEC-063a 反例注入：gut_full 臂 rc=1 但输出只有通过行（无可解析
    失败名、非启动失败形态）——不可归因失败必须 fail-closed 门控。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            r.stderr = "* test_seen\n  [Passed] all fine\n" \
                       "POST-RUN ENGINE ANOMALY: something odd happened\n"
        return r


class ReconcileBreakerGodot(FakeGodot):
    """§SPEC-063b 反例注入：acceptance 臂输出多执行一个未声明脚本
    （全部 [Passed]）→ 对账 R2 失败。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" in cmd:
            r.stdout = r.stdout + "\nres://somewhere/undeclared_extra.gd" \
                                  "\n* test_undeclared_extra"
        return r


class CrossScriptDuplicateGodot(FakeGodot):
    """§SPEC-063c 反例注入：gut_full 臂两个脚本同名失败 test_duplicate
    （脚本头 + `* test_duplicate` + [Failed] 双段）。

    S6.3 §SPEC-060a：失败只注入**插桩**运行——懒基线运行保持绿，
    两个同名失败相对基线都是真新增，身份豁免语义按新口径成立。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if ("gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd
                and "-gpre_run_script=" in cmd):
            r.returncode = 1
            r.stderr = (
                "res://tests/unit/test_game.gd\n"
                "* test_duplicate\n"
                "  [Failed] script one instance\n"
                "res://tests/unit/test_other.gd\n"
                "* test_duplicate\n"
                "  [Failed] script two instance\n")
        return r


class MixedSummaryGodot(FakeGodot):
    """§SPEC-064a 反例注入（Revy 新 N-H-1）：gut_full 臂 rc=1，输出含
    已归因基线失败（运行流）+ Run Summary 段新失败（未归因）——混合形态
    必须门控，Summary 失败不得静默丢弃。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            r.stderr = (
                "res://tests/unit/test_game.gd\n"
                "* test_known_baseline\n"
                "  [Failed] known pre-existing\n"
                "Run Summary\n"
                "- test_summary_secret\n"
                "  [Failed] hidden new failure\n")
        return r
