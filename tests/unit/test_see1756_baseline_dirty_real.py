"""SEE-1756 §SPEC-028 场景⑥（真机夹具）：基线不干净且红测试未被剔除 →
报错停下（ok=false、run_error=true、failures 里没有位点判定）。

面 = 显式 `--tests` 目录（冷通道无逐测试过滤原语的形态）——红基线在该面
上无法物理剔除，run 在基线段即具名中止（`baseline_skip_unsupported`），
零 mutant GUT。真机组：无真实 Godot/GUT 时 `require_real_godot` 具名
失败（不 skip）。
"""

import shutil  # gazelle:include_dep //:cat_tests_all_info
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
FORMS_TEMPLATE = REPO / "tests" / "fixtures" / "see1550_forms"

pytestmark = pytest.mark.real_godot  # SEE-1658 §SPEC-004

from tests.support.real_godot import (  # noqa: E402 — S6/S7 单源
    build_real_project_template,
    engine_subprocess_env,
    gut_addon_src,
    require_real_godot,
)

from godot_qa_toolkit.mutation import runner as runner_mod  # noqa: E402
from godot_qa_toolkit.mutation.runner import run_mutation  # noqa: E402

TARGET_SRC = (
    "extends RefCounted\n\n\n"
    "func sign(x: int) -> bool:\n"
    "\treturn x > 0\n"
)


def _build_project_files(proj: Path) -> None:
    shutil.copytree(FORMS_TEMPLATE, proj)
    shutil.copytree(gut_addon_src(), proj / "addons" / "gut")
    (proj / "calc_sign.gd").write_text(TARGET_SRC, encoding="utf-8")
    tests = proj / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    # 基线红（by design）；killer 在绿脚本（变异可被杀）。
    # 必须放 `res://tests/` 顶层：显式 --tests 目录面的 GUT `-gdir` 不递归
    # （SEE-1623 H1），子目录里的红测试收集不到 → 判定表无红 → 中止门的
    # 前提（基线脏）造不出来（R6 D-003 实证）。
    (tests / "test_red.gd").write_text(
        "extends GutTest\n\n\n"
        "func test_red_by_design() -> void:\n"
        "\tfail_test(\"baseline red by design\")\n", encoding="utf-8")
    (tests / "test_killer.gd").write_text(
        "extends GutTest\n\n\n"
        "func test_kills_sign() -> void:\n"
        "\tvar t := load(\"res://calc_sign.gd\")\n"
        "\tvar inst: RefCounted = t.new()\n"
        "\tassert_eq(inst.sign(0), false)\n", encoding="utf-8")


@pytest.fixture(scope="module")
def d28_template(tmp_path_factory):
    require_real_godot()
    root = tmp_path_factory.mktemp("see1756_d28_tpl") / "proj"
    _build_project_files(root)
    godot = require_real_godot()
    tpl = build_real_project_template(
        root, godot_bin=godot, timeout=300, cwd=root,
        env=engine_subprocess_env(godot_bin=godot,
                                  home_root=tmp_path_factory.mktemp(
                                      "see1756_tpl_home")))
    yield tpl
    tpl.release()


@pytest.fixture
def d28_project(d28_template, tmp_path):
    return d28_template.clone(tmp_path / "proj")


def test_dirty_baseline_unsupported_face_aborts_named(d28_project,
                                                      monkeypatch):
    """§SPEC-028：基线含红测试而宿主没有剔除 → ok=false、run_error=true、
    failures 里没有位点判定（中止在基线段，零 mutant GUT）。"""
    # G5（登记全局零差异）：基线段写入进程级 runner._BASELINE_RED_MAP
    # （per-run 全局，SEE-1610 同款）——快照恢复，避免用例进程残留登记
    # 全局（隔离门 probe 实证：红基线进程内 run 不恢复即 g5 违规）。
    monkeypatch.setattr(runner_mod, "_BASELINE_RED_MAP", set())
    target = str(d28_project / "calc_sign.gd")
    # 显式 `--tests` 目录面 + 冷通道（worker_channel=False 显式旗标，最高
    # 优先）= 无逐测试跳过原语：基线红无法物理剔除 → 具名中止。
    # （缺省常驻通道宿主会物理 skip_red——R6 D-003 实证 marked=1/1、
    # 不触发中止，与本用例钉的前提不同面。）
    r = run_mutation(target, str(d28_project), budget=10, timeout_s=120,
                     tests_glob="res://tests/", kill_bail=False,
                     mutate_all=True, worker_channel=False)
    assert r["ok"] is False
    s = r["summary"]
    assert s.get("run_error") is True
    assert s.get("baseline_dirty") is True
    assert s.get("baseline_failures", 0) >= 1
    # failures 里没有位点判定：中止信封只带中止原因一条
    site_verdicts = [f for f in r.get("failures", []) if "verdict" in f]
    assert site_verdicts == [], f"中止 run 不得有位点判定: {site_verdicts}"
    assert r["failures"], "中止原因信封在场"
