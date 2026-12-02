"""SEE-1550 §SPEC-002 — 真实 Godot 加载形态矩阵（pytest-bdd，真实引擎跑）。

8 形态 fixture（tests/fixtures/see1550_forms/）：运行时 load、启动期/晚期
preload、autoload、class_name、内部类、PackedScene 场景脚本、启动组合根、
orphan 负对照。7 个目标形态 mutant 必须 killed；orphan survived 且披露
疑似孤儿（unreachable 不进 verdict——诊断披露面）。

真机组（SEE-1658 §SPEC-004）：本文件全部用例带 real_godot marker，默认
快车道自动反选；无引擎时 require_real_godot 具名失败（不 skip）。
- Godot 二进制：GQT_GODOT_BIN 或 PATH（tests/support.real_godot 单源探测）；
- GUT addon 源：``GQT_FORMS_GUT_DIR`` 或本机 KOL 检出约定路径（只读拷贝源）。
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.runner import run_mutation

scenarios("features/see1550_forms.feature")

REPO_ROOT = Path(__file__).parent.parent.parent
FIXTURE_TEMPLATE = REPO_ROOT / "tests" / "fixtures" / "see1550_forms"

pytestmark = pytest.mark.real_godot  # SEE-1658 §SPEC-004


from tests.support.real_godot import (  # noqa: E402 — S6/S7 单源
    build_real_project_template,
    engine_subprocess_env,
    gut_addon_src,
    require_real_godot,
)


@pytest.fixture(scope="session")
def forms_template(tmp_path_factory):
    """只读模板工厂（SEE-1684 A2/S3 白名单）：模板 + GUT + 引擎导入
    一次，冻结只读；每条场景以真拷贝克隆（A3，无硬链接）。"""
    require_real_godot()  # A1：显式选择真机组时引擎必须在场，不 skip
    root = tmp_path_factory.mktemp("see1550_forms_tpl") / "proj"
    shutil.copytree(FIXTURE_TEMPLATE, root)
    gut_src = gut_addon_src()
    assert gut_src is not None
    shutil.copytree(gut_src, root / "addons" / "gut")
    godot = require_real_godot()
    # 新建 fixture 上直接跑 GUT 会扫到 0 个测试（.godot 缓存未热，已知坑）——
    # 模板导入一次建立 uid/class 缓存；导入 env 用模板级独立 HOME 根。
    tpl = build_real_project_template(
        root, godot_bin=godot, timeout=300, cwd=root,
        env=engine_subprocess_env(godot_bin=godot,
                                  home_root=tmp_path_factory.mktemp(
                                      "see1550_forms_tpl_home")))
    yield tpl
    tpl.release()


@pytest.fixture
def forms_project(forms_template, tmp_path):
    """每条场景一份真拷贝（同文件场景互不共享可变状态）。"""
    return forms_template.clone(tmp_path / "proj")


@given("a real 8-form fixture project with the GUT addon")
def given_forms_project(forms_project):
    return forms_project


@when(parsers.parse('the default mutation command runs on "{target_res}"'),
      target_fixture="mutation_result")
def run_default_mutation(forms_project, target_res):
    """默认 gqt mutation 路径（disk-farm/1 影子注入），真实引擎每 mutant
    一个 Godot 子进程。timeout 取宽（QA 实机门由 §SPEC-010 基准另行锚定）。"""
    target_fs = forms_project / target_res.removeprefix("res://")
    return run_mutation(str(target_fs), str(forms_project), budget=30,
                        timeout_s=180)


@then("every mutant is killed with zero survivors")
def every_mutant_killed(mutation_result):
    result = mutation_result
    s = result["summary"]
    assert s["mutants"] > 0, "fixture 形态必须有可变异位点"
    assert s["survived"] == 0, f"全形态可达红线被破坏: {s}"
    assert s["run_errors"] == 0, f"beacon/影子基建失败: {s}"
    assert s["killed"] == s["mutants"]
    assert result["ok"] is True


@then("mutants survive with the suspected-orphan disclosure")
def orphan_survives_with_disclosure(mutation_result):
    result = mutation_result
    s = result["summary"]
    assert s["survived"] > 0, "orphan 负对照必须有幸存 mutant"
    assert s.get("suspected_orphans"), \
        f"orphan 负对照必须披露疑似孤儿: {s}"
    assert any(f.get("suspected_orphan") is True for f in result["failures"])
