"""SEE-1668 §SPEC-005（SEE-1660 原 #8）：基线脏中止触发旗标显式传参。

判据：`grep -rn _BASELINE_BREAK_TRIGGER src/` 零命中（模块级可变全局与
其写入函数物理移除）；`--break-on-baseline-failure` /
`--fail-on-red-baseline` 的中止文案经显式传参保持原语义；同一进程里
连跑原先互相干扰的两个用例仍 exit 0（触发旗标名不跨 run 泄漏）。

自包含：快车道（_run_mutant_loop 打桩抛基线脏异常，零 GUT）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import runner as runner_mod
from godot_qa_toolkit.mutation.reporting import _break_on_baseline_result
from godot_qa_toolkit.mutation.runhelp import _BaselineDirtyFailure


class TestGlobalRemoved:
    def test_module_global_and_writer_are_gone(self):
        """§SPEC-005 判据：模块级全局 `_BASELINE_BREAK_TRIGGER` 与
        `set_baseline_break_trigger` 物理移除。"""
        assert not hasattr(runner_mod, "_BASELINE_BREAK_TRIGGER")
        assert not hasattr(runner_mod, "set_baseline_break_trigger")

    def test_default_constant_is_immutable_named_default(self):
        """显式传参的默认值（具名常量）保留旧默认文案语义。"""
        assert runner_mod.DEFAULT_BASELINE_DIRTY_TRIGGER \
            == "--break-on-baseline-failure"


class TestExplicitTriggerThreading:
    @staticmethod
    def _abort_result(trigger_kwarg) -> dict:
        """打桩 _run_mutant_loop 抛基线脏异常，走中止出口转统一 JSON。"""
        real_loop = runner_mod._run_mutant_loop

        def raise_dirty(*args, **kwargs):
            raise _BaselineDirtyFailure(["tests/test_x.gd::test_red"])

        runner_mod._run_mutant_loop = raise_dirty
        try:
            kwargs = {
                "path": None, "project_root": ".", "original_src": "",
                "backup": "", "executed_list": [], "tests_glob": None,
                "timeout_s": 60,
            }
            if trigger_kwarg is not None:
                kwargs["baseline_break_trigger"] = trigger_kwarg
            return runner_mod._run_mutant_loop_with_aborts(**kwargs)
        finally:
            runner_mod._run_mutant_loop = real_loop

    def test_explicit_trigger_names_real_flag(self):
        """显式传入 `--fail-on-red-baseline`：中止文案指向真实触发者。"""
        r = self._abort_result("--fail-on-red-baseline")
        assert "--fail-on-red-baseline" in r["summary"]["error"]
        assert r["summary"]["break_on_baseline_failure"] is True

    def test_default_trigger_unchanged(self):
        """不传触发旗标：默认文案与旧语义逐字一致。"""
        r = self._abort_result(None)
        assert "--break-on-baseline-failure" in r["summary"]["error"]

    def test_back_to_back_runs_do_not_leak_trigger(self):
        """同一进程连跑两个用例（原顺序依赖根因场景）：先带显式旗标，
        再用默认——第二个用例不得拿到前者的旗标名。"""
        first = self._abort_result("--fail-on-red-baseline")
        second = self._abort_result(None)
        assert "--fail-on-red-baseline" in first["summary"]["error"]
        assert "--break-on-baseline-failure" in second["summary"]["error"]
        assert "--fail-on-red-baseline" not in second["summary"]["error"]


class TestCliConfigSingleSource:
    def test_fail_on_red_baseline_returns_its_name(self):
        """CLI 派发单源：仅 `--fail-on-red-baseline` 时触发名指向它。"""
        import argparse

        from godot_qa_toolkit.cli import _baseline_break_config

        args = argparse.Namespace(break_on_baseline_failure=False,
                                  fail_on_red_baseline=True)
        flag, trigger = _baseline_break_config(args)
        assert flag is True
        assert trigger == "--fail-on-red-baseline"
        out = _break_on_baseline_result("f", ["t"], trigger=trigger)
        assert "--fail-on-red-baseline" in out["failures"][0]["reason"]

    def test_break_flag_keeps_default_name(self):
        """`--break-on-baseline-failure` 通道：默认旗标名不变。"""
        import argparse

        from godot_qa_toolkit.cli import _baseline_break_config

        args = argparse.Namespace(break_on_baseline_failure=True,
                                  fail_on_red_baseline=False)
        flag, trigger = _baseline_break_config(args)
        assert flag is True
        assert trigger == "--break-on-baseline-failure"

    def test_neither_flag_is_off(self):
        """两个旗标都没给：关闭 + 默认名（不触发中止通道）。"""
        import argparse

        from godot_qa_toolkit.cli import _baseline_break_config

        args = argparse.Namespace(break_on_baseline_failure=False,
                                  fail_on_red_baseline=False)
        flag, trigger = _baseline_break_config(args)
        assert flag is False
        assert trigger == "--break-on-baseline-failure"
