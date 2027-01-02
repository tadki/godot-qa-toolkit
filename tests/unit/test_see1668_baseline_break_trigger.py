"""SEE-1668 §SPEC-005（SEE-1660 原 #8）：基线脏中止触发旗标显式传参。

判据：`grep -rn _BASELINE_BREAK_TRIGGER src/` 零命中（模块级可变全局与
其写入函数物理移除）；`--break-on-baseline-failure` /
`--fail-on-red-baseline` 的中止文案经显式传参保持原语义；同一进程里
连跑原先互相干扰的两个用例仍 exit 0（触发旗标名不跨 run 泄漏）。

自包含：快车道（_run_mutant_loop 打桩抛基线脏异常，零 GUT）。
"""

from godot_qa_toolkit.mutation import runner_plan  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import sys
import types
from pathlib import Path


from godot_qa_toolkit.mutation import runner as runner_mod
from godot_qa_toolkit.mutation.reporting import _break_on_baseline_result
from godot_qa_toolkit.mutation.runhelp import _BaselineDirtyFailure
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake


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
        """外部腿条件：基线腿返回脏输出（rc=1 带失败测试）+ 显式 break 开关，
        由真身 _loop_baseline 抛 _BaselineDirtyFailure 走真实中止出口。"""
        import tempfile
        import godot_qa_toolkit.gutexec.cold as _cold
        from tests.support.gut_leg_fake import make_leg_result

        root = tempfile.mkdtemp()
        target = Path(root) / "x.gd"
        src = "func f():\n\treturn 1\n"
        target.write_text(src, encoding="utf-8")
        orig_leg = _cold.run_once
        _cold.run_once = lambda req: make_leg_result(
            1, "* test_red\n\t\ttest_red [Failed]\n", status="failed")
        try:
            kwargs = {
                "path": str(target), "project_root": root, "original_src": src,
                "backup": "", "executed_list": [], "tests_glob": None,
                "timeout_s": 60, "break_on_baseline_failure": True,
            }
            if trigger_kwarg is not None:
                kwargs["baseline_break_trigger"] = trigger_kwarg
            return runner_mod._run_mutant_loop_with_aborts(**kwargs)
        finally:
            _cold.run_once = orig_leg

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


class TestSerialFinishThreading:
    """HB-1（SEE-1668，硬化登记项）：差分后零执行的串行收尾路径
    （`_plan_file_chunks` → `_plan_serial_finish` → `run_mutation`）也要
    拿到用户实际给出的触发旗标名——SEE-1660 原 #8 移除模块级全局后，该
    路径缺省回退到 `DEFAULT_BASELINE_DIRTY_TRIGGER`，与 `--fail-on-red-
    baseline` 的中止文案不同文。修前：该路径收到缺省名（红）；修后：
    收到 `--fail-on-red-baseline`（绿）。零执行路径走 budget=0，零引擎。
    """

    SRC = ("func add(a, b):\n"
           "\treturn a + b\n"
           "\n"
           "func sub(a, b):\n"
           "\treturn a - b\n")

    def _drive_serial_finish(self, tmp_path, monkeypatch, trigger_name):
        from godot_qa_toolkit.mutation import executor as ex_mod
        from godot_qa_toolkit.mutation import planning as planning_mod

        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text(self.SRC)

        captured = {}

        def fake_run_mutation(f, project_root, **kwargs):
            captured.update(kwargs)
            return {"tool": "mutation", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(ex_mod, "run_mutation", fake_run_mutation)
        # 差分后零执行（全 reused）：budget 用正值过 no_sites 门，
        # budget_on_retry 缝桩返回空执行面——串行收尾路径的真实触发条件。
        monkeypatch.setattr(ex_mod, "budget_on_retry", lambda pool, b: ([], []))
        # SEE-1756 A7：prefilter/budget 并入 sitegate（_plan_diff_phase
        # 返回 gate）；baseline 相位独立成 _shared_baseline_phase。
        monkeypatch.setattr(planning_mod, "_plan_diff_phase",
                            lambda *a, **k: (
                                "h", [], {}, None, None,
                                type("P", (), {"reused": {}, "executed": [],
                                               "triggers": {}})(),
                                None, None,
                                types.SimpleNamespace(matches={},
                                                      registered=[],
                                                      ineffective=[],
                                                      system_pruned={},
                                                      system_counts={}),
                                types.SimpleNamespace(
                                    executed=[], reused={}, triggers={},
                                    uncovered=[], uncovered_reasons={},
                                    untouched=[], budget_truncated=False,
                                    diff_plan=None)))
        monkeypatch.setattr(planning_mod, "_shared_baseline_phase",
                            lambda *a, **k: None)
        chunks, ctx, settled = planning_mod._plan_file_chunks(
            str(target), str(proj), 10, 60, None, 1,
            None, None, None, False, False, {}, None, run_id="r",
            identity=None, worker_channel=None, clock=None,
            auto_selection=None, select_mode="full",
            break_on_baseline_failure=True,
            baseline_break_trigger=trigger_name, kill_bail=None)
        return captured, chunks, ctx, settled

    def test_serial_finish_receives_explicit_trigger_name(
            self, tmp_path, monkeypatch):
        """HB-1 判据：零执行串行收尾把 `--fail-on-red-baseline` 原名穿到
        run_mutation，不再回退缺省旗标名（修前红：收到的是
        `--break-on-baseline-failure`）。"""
        captured, chunks, ctx, settled = self._drive_serial_finish(
            tmp_path, monkeypatch, "--fail-on-red-baseline")
        assert captured.get("break_on_baseline_failure") is True
        assert captured.get("baseline_break_trigger") == \
            "--fail-on-red-baseline"
        assert settled is not None
        assert settled["summary"]["jobs"] == 1
        assert chunks == []

    def test_serial_finish_default_name_unchanged_without_explicit(
            self, tmp_path, monkeypatch):
        """缺省调用（不传触发名）：保持既有行为逐字不变——run_mutation
        收到缺省名 `--break-on-baseline-failure`（参数缺省值语义）。"""
        from godot_qa_toolkit.mutation import executor as ex_mod
        from godot_qa_toolkit.mutation import planning as planning_mod

        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text(self.SRC)

        captured = {}

        def fake_run_mutation(f, project_root, **kwargs):
            captured.update(kwargs)
            return {"tool": "mutation", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(ex_mod, "run_mutation", fake_run_mutation)
        monkeypatch.setattr(ex_mod, "budget_on_retry", lambda pool, b: ([], []))
        # SEE-1756 A7：prefilter/budget 并入 sitegate（_plan_diff_phase
        # 返回 gate）；baseline 相位独立成 _shared_baseline_phase。
        monkeypatch.setattr(planning_mod, "_plan_diff_phase",
                            lambda *a, **k: (
                                "h", [], {}, None, None,
                                type("P", (), {"reused": {}, "executed": [],
                                               "triggers": {}})(),
                                None, None,
                                types.SimpleNamespace(matches={},
                                                      registered=[],
                                                      ineffective=[],
                                                      system_pruned={},
                                                      system_counts={}),
                                types.SimpleNamespace(
                                    executed=[], reused={}, triggers={},
                                    uncovered=[], uncovered_reasons={},
                                    untouched=[], budget_truncated=False,
                                    diff_plan=None)))
        monkeypatch.setattr(planning_mod, "_shared_baseline_phase",
                            lambda *a, **k: None)
        chunks, ctx, settled = planning_mod._plan_file_chunks(
            str(target), str(proj), 10, 60, None, 1,
            None, None, None, False, False, {}, None, run_id="r",
            identity=None, worker_channel=None, clock=None,
            auto_selection=None, select_mode="full",
            break_on_baseline_failure=True, kill_bail=None)
        assert captured.get("baseline_break_trigger") == \
            "--break-on-baseline-failure"


class TestBuildChunksSerialAbortText:
    """HB-1-R1（SEE-1668，Atlas 三层转发删除对照）：从 `_build_chunks`
    入口驱动、经**真实的** `_plan_file_chunks` → `_plan_serial_finish` →
    `run_mutation`（只打桩引擎 GUT：红基线 tail）——红基线中止时
    `summary.error` 与 `failures[].reason` 必须指向显式给出的触发旗标
    （`--fail-on-red-baseline`）、不含缺省旗标名；不给触发名时文案是
    缺省旗标名。修前（44b1ad6）红：executor 调用点没把触发名穿进
    `_plan_file_chunks`，文案退回缺省旗标名（或签名缺失 TypeError）。
    零引擎：GUT 全走桩，mutant 腿在基线中止前不会启动。"""

    SRC = ("func add(a, b):\n"
           "\treturn a + b\n"
           "\n"
           "func sub(a, b):\n"
           "\treturn a - b\n")

    RED_TAIL = "* test_x\n\t\ttest_x [Failed]"

    def _build(self, tmp_path, monkeypatch, trigger_name):
        """从 `_build_chunks` 入口驱动的红基线中止信封。"""
        from godot_qa_toolkit.mutation import executor as ex_mod
        from godot_qa_toolkit.mutation import runner as runner_mod

        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text(self.SRC)

        # 引擎 GUT 桩：基线红（test_x 失败）——串行收尾路径的 run_mutation
        # 实测基线即中止，mutant 腿不会启动。
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root_, timeout_s=600, tests_glob=None: (1, self.RED_TAIL)))
        # 差分后零执行（budget_on_retry 缝桩返回空执行面）——到达
        # `_plan_serial_finish`（HB-1 修的路径）。SEE-1756 A7：父层预算
        # 仍经 executor 命名空间解析（patch seam 不变）。
        monkeypatch.setattr(ex_mod, "budget_on_retry",
                            lambda pool, b: ([], list(pool)))
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")

        kwargs = dict(break_on_baseline_failure=True)
        if trigger_name is not None:
            kwargs["baseline_break_trigger"] = trigger_name
        chunks, settled, v2ctx = ex_mod._build_chunks(
            [str(target)], str(proj), 10, 60, None, 1,
            binary_kind=None, mutation_warning=None, timeout_factor=None,
            mutate_all=False, reuse_coverage=False, identity=None,
            worker_channel=None, clock=None, knob_state=None,
            selection_meta=None, select_mode="full", **kwargs)
        return chunks, settled, v2ctx

    def test_explicit_trigger_names_the_abort_text(self, tmp_path,
                                                   monkeypatch):
        """显式触发名：中止文案（summary.error 与 failures[].reason）指向
        `--fail-on-red-baseline`，不含缺省旗标名。"""
        chunks, settled, _v2ctx = self._build(
            tmp_path, monkeypatch, "--fail-on-red-baseline")
        assert chunks == []
        assert settled, "红基线中止信封应落在 settled（零执行收尾）"
        env = settled[0]
        assert env["ok"] is False
        assert env["summary"]["run_error"] is True
        err = env["summary"]["error"]
        reason = env["failures"][0]["reason"]
        assert "--fail-on-red-baseline" in err
        assert "--break-on-baseline-failure" not in err
        assert "--fail-on-red-baseline" in reason
        assert "--break-on-baseline-failure" not in reason

    def test_default_trigger_text_without_explicit_name(self, tmp_path,
                                                        monkeypatch):
        """不给触发名：中止文案是缺省旗标名（既有行为逐字不变）。"""
        chunks, settled, _v2ctx = self._build(tmp_path, monkeypatch, None)
        assert settled, "红基线中止信封应落在 settled（零执行收尾）"
        env = settled[0]
        err = env["summary"]["error"]
        assert "--break-on-baseline-failure" in err
        assert "--fail-on-red-baseline" not in err
