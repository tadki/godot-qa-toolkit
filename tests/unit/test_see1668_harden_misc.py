"""test_see1668_harden_threading 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1668 §SPEC-009 hardener：新增/改动 Python 代码的判别力补充钉。

硬化范围 = `a857f28..c8a283e -- src/` 的全部改动。既有 7 个 SEE-1668
判据文件已钉住的主路径之外，本文件补齐变异判别力盲区：

1. 续新预算三元组（renew_deadline / renew_budget_s / renew_budget_source）
   在每一层转发的逐点钉——refresh→阶梯、refresh→阶梯第一级（缺失与
   不可装载两处）、阶梯→全量重建 / 增量、三个 prepare 的内转发、
   orchestrator 内部两级转发、_ensure_generate→run_measurement；
   插桩段边界的**精确等值钉**（deadline == now 时 `>=` 必须触发，
   杀死边界比较从 `>=` 退化成 `>` 的变异）。
2. baseline_break_trigger 显式传参在 CLI→executor→chunks→worker→
   runner 全链每一层的逐点钉（含红基线中止端到端的真实路径）。
3. CR-4 窄收口的负向钉：`require_import_cache` 的意外异常不得被
   gherkin 导入门吞掉。
4. A-BUG-10 空 env 值形态（GQT_TOOLKIT_ROOT="" 视同未设置）。
5. §SPEC-012 的 suggested_action 文案钉（measure risk，非 measure run）。

自包含：替身打桩，零引擎；无第二套预算、无上下文或模块级全局。
"""

from godot_qa_toolkit.attrmap import (map_build as amb, map_fresh as mf_mod,
                                      map_source as ams)

import argparse
import sys
import time
from pathlib import Path
from types import SimpleNamespace


import pytest


from godot_qa_toolkit import cli
from godot_qa_toolkit import doctor
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.doctor import check_install
from godot_qa_toolkit.measurement import orchestrator as orch_mod
from godot_qa_toolkit.mutation import executor as exec_mod
from godot_qa_toolkit.attrmap import map_contract as mc_mod
from godot_qa_toolkit.mutation import merging as merging_mod
from godot_qa_toolkit.mutation import runner as runner_mod
from godot_qa_toolkit.mutation import truth_select as ts_mod
from godot_qa_toolkit.attrmap import map_build as amb_mod
from godot_qa_toolkit.attrmap import verdict_source as vs_mod
from godot_qa_toolkit.map_errors import MapContractError
from godot_qa_toolkit.stagetiming import StageClock

class TestGherkinGateNarrowExcept:
    def test_unexpected_exception_from_require_import_cache_propagates(
            self, tmp_path, monkeypatch):
        """`require_import_cache` 的非 SlotProvisionError 异常必须原样
        上抛——不得被导入门吞成「导入缓存失败」信封（CR-4 回退变异）。"""
        import godot_qa_toolkit.gutexec as shadow_mod

        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text("config_version=5\n")
        godot_dir = proj / ".godot"
        godot_dir.mkdir()
        for name in ("uid_cache.bin", "imported",
                     "global_script_class_cache.cfg"):
            (godot_dir / name).write_text("")
        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.ensure_import_cache",
            lambda root_, **k: None)

        def boom(root_):
            raise RuntimeError("unexpected boom")

        monkeypatch.setattr(shadow_mod, "require_import_cache", boom)
        argv = ["gherkin", "run", "--project-root", str(proj),
                "--key", "hotkey_h_toggle"]
        with pytest.raises(RuntimeError, match="unexpected boom"):
            cli.cmd_gherkin(build_parser().parse_args(argv))

class TestDoctorEmptyEnvValue:
    def test_empty_env_value_treated_as_unset(self, tmp_path, monkeypatch):
        """`GQT_TOOLKIT_ROOT=""`：视同未设置——在非 gqt 目录里不得被误判
        成「环境变量指向非 gqt 检出」的具名形态。"""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", "")
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: None)
        ok, detail = check_install()
        assert ok is True
        assert detail["status"] == "skipped"
        assert "toolkit_root_not_gqt_checkout" != detail["status"]

class TestPerformanceInputSuggestedAction:
    def test_unparseable_file_suggested_action_names_risk(self, tmp_path):
        """坏 JSON performance 文件的具名信封：修复指引指向 measure risk
        报告，不得回退成 measure run（§SPEC-012 回退变异）。"""
        bad = tmp_path / "perf.json"
        bad.write_text("{not json")
        payload, perf = cli._load_performance_input(
            argparse.Namespace(performance_file=str(bad)))
        assert payload is not None and perf is None
        action = payload["summary"]["suggested_action"]
        assert "measure risk" in action, action
        assert "measure run" not in action, action

class TestEnvMissingPathFixHint:
    def test_missing_path_fix_hint_names_env_var(self, tmp_path,
                                                 monkeypatch):
        """形态②（指向不存在的路径）的修复指引同样指向环境变量本身。"""
        missing = tmp_path / "no-such-checkout-xyz"
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(missing))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path))
        ok, detail = check_install(cwd=tmp_path)
        assert ok is True
        assert detail["status"] == "skipped"
        assert "GQT_TOOLKIT_ROOT" in detail["fix_hint"]
