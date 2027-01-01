"""Mutation runner unit tests (SEE-1268 M2, TDD)."""

import sys
from pathlib import Path

import pytest


from godot_qa_toolkit.mutation.runner import (
    Mutant,
    _apply_mutation,
    _collect_mutations,
    run_mutation,
)

from godot_qa_toolkit.mutation import worker_channel as _wc_mod
from godot_qa_toolkit.mutation import runner as _runner_mod
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake


def _pin_cold(monkeypatch):
    from godot_qa_toolkit.mutation.identity import COLD_SCHEME
    monkeypatch.setattr(_wc_mod, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))
    monkeypatch.setattr(_runner_mod, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))


@pytest.fixture(autouse=True)
def _pin_cold_auto(monkeypatch):
    _pin_cold(monkeypatch)

GD_WITH_OPS = """extends Node

func add(a: int, b: int) -> int:
	return a + b

func is_positive(a: int) -> bool:
	return a > 0

func negate(a: int) -> int:
	return -a
"""


class TestCollectMutations:
    def test_arith_and_comparison_and_unary_found(self):
        ms = _collect_mutations(GD_WITH_OPS, "x.gd")
        kinds = {m.kind for m in ms}
        assert "AOR" in kinds
        assert "ROR" in kinds

    def test_aor_covers_all_arith_ops(self):
        ms = _collect_mutations(GD_WITH_OPS, "x.gd")
        aor = {m.original for m in ms if m.kind == "AOR"}
        assert "+" in aor

    def test_ror_has_comparison_ops(self):
        ms = _collect_mutations(GD_WITH_OPS, "x.gd")
        ror = {m.original for m in ms if m.kind == "ROR"}
        assert ">" in ror

    def test_positions_are_nonzero(self):
        ms = _collect_mutations(GD_WITH_OPS, "x.gd")
        assert all(m.line > 0 for m in ms)

    def test_no_sites_returns_empty(self):
        ms = _collect_mutations("extends Node\nfunc f():\n\tpass\n", "x.gd")
        assert ms == []


class TestApplyMutation:
    def test_replaces_operator_at_position(self):
        src = "func add(a, b):\n\treturn a + b\n"
        m = Mutant(file="x.gd", line=2, column=11, operator="+", original="+",
                   mutated="-", kind="AOR")
        out = _apply_mutation(src, m)
        assert "return a - b" in out

    def test_preserves_rest_of_source(self):
        src = "func add(a, b):\n\treturn a + b\nfunc sub(a, b):\n\treturn a - b\n"
        m = Mutant(file="x.gd", line=2, column=11, operator="+", original="+",
                   mutated="*", kind="AOR")
        out = _apply_mutation(src, m)
        assert "return a * b" in out
        assert "return a - b" in out


class TestRunMutation:
    def _write_project(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
        return proj, target

    def test_all_killed_returns_ok_true(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        # First call = baseline (clean pass); each mutant call fails on a NEW
        # test name — baseline-diff kill semantics.
        calls = {"n": 0}
        def fake_run(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "all pass [passed]")
            return (1, f"* test_kill_{calls['n']}\n    [Failed]: caught\n")
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=5)
        assert result["ok"] is True
        assert result["summary"]["killed"] == result["summary"]["mutants"]
        assert result["summary"]["survived"] == 0

    def test_survived_returns_ok_false(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        # Baseline and every mutant run: tests pass → mutants survive.
        # SEE-1550 L4 beacon：survived 必须有 GUT 运行流证据（[passed]）。
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")),
        )
        result = run_mutation(str(target), str(proj), budget=5)
        assert result["ok"] is False
        assert result["summary"]["survived"] == result["summary"]["mutants"]
        assert len(result["failures"]) == result["summary"]["mutants"]

    def test_original_file_restored(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        before = target.read_text()
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")),
        )
        run_mutation(str(target), str(proj), budget=3)
        assert target.read_text() == before

    def test_timeout_counted_as_nontermination_kill(self, tmp_path, monkeypatch):
        """§SPEC-023（Owner 2026-12-12 裁决，取代 2026-11-08 的「卡住不能
        默认算击杀」）：同一位点两次未被判成瞬时的卡住（此处为两次
        TimeoutExpired 的腿）→ 判击杀（变异体导致不终止），不再落 timeout
        档，且满足 ok 门。"""
        proj, target = self._write_project(tmp_path)

        def timeout_run(root, timeout_s=60, tests_glob=None):
            import subprocess
            if timeout_run.calls == 0:
                timeout_run.calls = 1
                return (0, "baseline pass")
            raise subprocess.TimeoutExpired(cmd="godot", timeout=timeout_s)

        timeout_run.calls = 0
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(timeout_run)
        )
        result = run_mutation(str(target), str(proj), budget=3)
        assert result["ok"] is True, "两次卡住的位点判击杀 → 满足 ok 门"
        assert result["summary"]["nontermination_killed"] \
            == result["summary"]["mutants"], result["summary"]
        assert result["summary"].get("timeout", 0) == 0, result["summary"]

    def test_no_sites_ok(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "noop.gd"
        target.write_text("extends Node\nfunc f():\n\tpass\n")
        result = run_mutation(str(target), str(proj))
        assert result["ok"] is True
        assert result["summary"]["mutants"] == 0

    def test_kill_rate_computed(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        calls = {"n": 0}

        def mixed(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            return (1, "fail [Failed]") if calls["n"] % 2 == 0 \
                else (0, "pass [passed]")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(mixed)
        )
        result = run_mutation(str(target), str(proj), budget=4)
        s = result["summary"]
        assert s["kill_rate"] == round(s["killed"] / s["mutants"], 4)

    def test_godot_launch_failure_is_not_counted_as_killed(self, tmp_path, monkeypatch):
        # Revy QA FAIL: godot's "Attempt to open script ... File not found" also
        # exits non-zero, which the runner misread as "mutant killed". A launch
        # failure must surface as a run_error in the contract — not a kill —
        # because it says nothing about whether tests caught the mutant. The
        # baseline run hits the same failure, so run_mutation aborts early.
        proj, target = self._write_project(tmp_path)
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (1, "ERROR: Attempt to open script 'res://addons/gut/gut_cmdln.gd' resulted in error 'File not found'")),
        )
        result = run_mutation(str(target), str(proj), budget=3)
        assert result["ok"] is False
        s = result["summary"]
        # Baseline run hits the same launch failure → early abort, no mutant
        # verdicts at all (killed key absent from the abort contract).
        assert s.get("run_error") is True
        assert s.get("killed", 0) == 0, "launch failure must never count as a kill"
        assert any("launch failed" in f["reason"] for f in result["failures"])

    def test_baseline_timeout_returns_run_error_json_not_crash(self, tmp_path, monkeypatch):
        # Revy QA retest HIGH: baseline run on a slow project (KOL baseline
        # ~108s) exceeds the default --timeout 60 → TimeoutExpired propagated as
        # a raw traceback with stdout 0 bytes and no JSON contract. It must be
        # captured into the unified run_error JSON like the launch-failure case.
        proj, target = self._write_project(tmp_path)

        def timeout_run(root, timeout_s=60, tests_glob=None):
            import subprocess
            raise subprocess.TimeoutExpired(cmd="godot", timeout=timeout_s)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(timeout_run)
        )
        result = run_mutation(str(target), str(proj), budget=2, timeout_s=60)
        assert result["ok"] is False
        assert result["summary"].get("run_error") is True, result["summary"]
        assert "timed out" in result["failures"][0]["reason"]
        assert set(result) >= {"tool", "ok", "summary", "failures"}

    def test_invokes_gut_via_res_path(self, tmp_path, monkeypatch):
        # The runner must ask godot to load GUT via res:// — an absolute -s path
        # makes godot fail to load the script regardless of its existence.
        proj, target = self._write_project(tmp_path)
        captured = {}

        def fake_run(root, timeout_s=60, tests_glob=None):
            captured["root"] = root
            return (1, "fail")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        run_mutation(str(target), str(proj), budget=1)
        # _run_gut_on_project itself constructs the command; assert indirectly by
        # checking the module constant the real implementation derives from.
        from godot_qa_toolkit.mutation import runner as m
        assert m.GUT_SCRIPT_RES_PATH == "res://addons/gut/gut_cmdln.gd"


    def _materialize_selection(self, proj, names):
        sel_dir = Path(proj) / ".gqt-attr-select" / "testsel"
        sel_dir.mkdir(parents=True, exist_ok=True)
        for n in names:
            (sel_dir / n).write_text(f'extends "res://tests/{n}"\n', encoding="utf-8")
        return "res://.gqt-attr-select/testsel/"

    def test_preexisting_failures_do_not_count_as_killed(self, tmp_path, monkeypatch):
        # KOL baseline GUT has pre-existing failures (headless virtual-cursor
        # E2E): rc=1 even with the ORIGINAL file. Kill must be decided by the
        # FAILING-TEST-NAME DIFF vs baseline, not by the exit code — otherwise
        # every mutant on such a project is falsely "killed".
        proj, target = self._write_project(tmp_path)
        glob = self._materialize_selection(proj, ["test_a.gd"])
        baseline = (1, "---- 2 failing tests ----\n* test_old_flaky\n    [Failed]: boom\n")
        mutant_same = (1, "---- 2 failing tests ----\n* test_old_flaky\n    [Failed]: boom\n")

        calls = {"n": 0}
        def fake_run(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            return baseline if calls["n"] == 1 else mutant_same

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=2, tests_glob=glob)
        s = result["summary"]
        assert s["killed"] == 0, f"pre-existing failures must not be kills: {s}"
        # SEE-1312 suspect：baseline 脏 ∧ 差集空 → suspect（不再归 survived）
        assert s.get("suspect", 0) + s["survived"] == s["mutants"]

    def test_new_failure_counts_as_killed(self, tmp_path, monkeypatch):
        # Baseline fails on test_old_flaky; the mutant additionally fails
        # test_add — that NEW failure is a genuine kill.
        proj, target = self._write_project(tmp_path)
        calls = {"n": 0}
        def fake_run(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (1, "---- 1 failing tests ----\n* test_old_flaky\n    [Failed]: boom\n")
            return (1, "---- 2 failing tests ----\n* test_old_flaky\n    [Failed]: boom\n* test_add\n    [Failed]: new\n")
        glob = self._materialize_selection(proj, ["test_a.gd"])

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=2, tests_glob=glob)
        s = result["summary"]
        assert s["killed"] == s["mutants"]
        assert s["survived"] == 0


class TestRunMutationInterruptRecovery:
    """SEE-1319 缺陷1：外层 run_mutation 在任何异常/中断路径均须恢复原文件。

    per-mutant 的 finally 已恢复；但 SIGTERM/SIGINT/未知异常发生在循环外层
    （baseline 或 record 拼装阶段）时，工作树会遗留活跃变异体——外部
    TaskStop 实证 count+=1 → count+=0 遗留进 git diff。
    """

    def _write_project(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        return proj, target

    def test_run_mutation_restores_on_exception(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        before = target.read_text()

        def crash_run(root, timeout_s=60, tests_glob=None):
            raise RuntimeError("simulated SIGTERM mid-loop")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(crash_run)
        )
        with pytest.raises(RuntimeError):
            run_mutation(str(target), str(proj), budget=2)
        assert target.read_text() == before, (
            "外层异常路径必须恢复原文件，不得遗留变异体"
        )

    def test_run_mutation_restores_on_sigterm(self, tmp_path, monkeypatch):
        # KeyboardInterrupt（SIGINT 的 Python 映射）也必须走兜底恢复。
        proj, target = self._write_project(tmp_path)
        before = target.read_text()

        def crash_run(root, timeout_s=60, tests_glob=None):
            raise KeyboardInterrupt

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(crash_run)
        )
        with pytest.raises(KeyboardInterrupt):
            run_mutation(str(target), str(proj), budget=2)
        assert target.read_text() == before


class TestSpec017InjectionFailureVisibility:
    """§SPEC-017：注入失败不得吞成 survived。

    实证（SEE-1348 §SPEC-016，godot-mcp tests/gd fixture）：注入宿主的
    printerr 全落 stderr，而旧 _run_gut_on_project 在 stdout 非空时丢弃
    stderr——rc==3 注入失败时 stdout 只有 73 字节引擎 banner，
    "GQT_INJECT_FAIL in tail" 守卫永不命中，7 个变异（l82/l90/l97）被吞成
    "only pre-existing failures" 的假 survived。修复两半：
      1. tail = stdout 运行流 + stderr 尾部拼接（两类输出都进判定窗口）；
      2. 注入失败细分：Parse Error → invalid_mutant（操作符 bug 类），
         其余 → run_error（基础设施类）——两者都不是 survived。
    """

    def _write_project(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        return proj, target

    def test_inject_fail_with_parse_error_is_invalid_mutant_not_survived(self, tmp_path, monkeypatch):
        # SEE-1550 beacon 契约：rc=3 + GQT_BEACON_FAIL（load-null/parse 类，
        # stderr 拼接进 tail）→ invalid_mutant。beacon 宿主没把变异送进
        # 引擎时绝不产出 survived。
        proj, target = self._write_project(tmp_path)

        def fake_run(root, timeout_s=60, tests_glob=None):
            stdout = "Godot Engine v4.6.2.stable.official.71f334935\n\n"
            stderr = ('SCRIPT ERROR: Parse Error: Invalid operands "String" and '
                      '"String" for "-" operator.\n'
                      "GQT_BEACON_FAIL: mutant failed to compile/load: res://calc.gd")
            return (3, stdout + "\n--- gqt: stderr ---\n" + stderr)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=1)
        s = result["summary"]
        assert s["survived"] == 0, f"injection failure must not be survived: {s}"
        assert s["invalid_mutants"] >= 1, "parse-rejected mutant must be invalid_mutant"
        # invalid_mutant 走静态预检同档（操作符 bug，不进 gate）——但绝不是
        # survived；failures 留逐条明细。
        verdicts = [r["verdict"] for r in result["failures"]]
        assert "invalid_mutant" in verdicts
        assert "survived" not in verdicts

    def test_inject_fail_without_parse_error_is_run_error_not_survived(self, tmp_path, monkeypatch):
        # SEE-1550 beacon 契约：rc=4 + GQT_BEACON_FAIL（哈希不符/实例不同源/
        # 基础设施类）→ run_error。
        proj, target = self._write_project(tmp_path)

        def fake_run(root, timeout_s=60, tests_glob=None):
            stdout = "Godot Engine v4.6.2.stable.official.71f334935\n\n"
            stderr = "GQT_BEACON_FAIL: GQT_MUTATION_CFG env missing"
            return (4, stdout + "\n--- gqt: stderr ---\n" + stderr)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=1)
        s = result["summary"]
        assert s["survived"] == 0, f"injection failure must not be survived: {s}"
        assert s["run_errors"] >= 1
        assert result["ok"] is False

    def test_tail_merges_stdout_runflow_and_stderr(self, tmp_path, monkeypatch):
        # 修复核心：tail 必须同时携带 stdout 运行流与 stderr（拼接，非二选一）
        # ——注入失败与 GUT 运行流互斥出现，拼接不会互相挤出。
        proj, target = self._write_project(tmp_path)
        captured = {}

        def fake_run(root, timeout_s=60, tests_glob=None):
            stdout = "* test_running\n    [Passed]\n"
            stderr = "GQT_BEACON_FAIL: disk hash mismatch for res://calc.gd"
            merged = stdout + "\n--- gqt: stderr ---\n" + stderr
            captured["tail"] = merged
            return (4, merged)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        run_mutation(str(target), str(proj), budget=1)
        assert "test_running" in captured["tail"]
        assert "GQT_BEACON_FAIL" in captured["tail"]

    def test_runtime_invalid_mutant_counts_into_invalid_mutants(self, tmp_path, monkeypatch):
        # runtime invalid 与静态预检 invalid 同档合并计数——summary 的
        # invalid_mutants 必须反映两类之和，failures 留逐条明细。
        proj, target = self._write_project(tmp_path)
        # 用一个静态可解析但引擎解析拒绝的源（预检放行 → 走 GUT → rc=3 路径）
        target.write_text("func add(a, b):\n\tvar s := a + b\n\treturn s\n")

        def fake_run(root, timeout_s=60, tests_glob=None):
            stdout = "Godot Engine v4.6.2.stable.official.71f334935\n\n"
            stderr = ('SCRIPT ERROR: Parse Error: Invalid operands "String" and '
                      '"String" for "-" operator.\n'
                      "GQT_BEACON_FAIL: mutant failed to compile/load: res://calc.gd")
            return (3, stdout + "\n--- gqt: stderr ---\n" + stderr)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake_run)
        )
        result = run_mutation(str(target), str(proj), budget=5)
        s = result["summary"]
        # 多个 mutant 全部注入失败 → 全部归 invalid_mutant，无 survived
        assert s["survived"] == 0
        assert s["invalid_mutants"] >= 2


class TestLaunchFailureGuard:
    """§SPEC-012（Revy KOL 实测 CRITICAL）：启动失败守卫不得被项目既有
    资源加载告警污染——含无关 ERROR 告警但 GUT 真实跑完的轮继续走
    kill/survive 分类；真启动失败仍被捕获（SEE-1268 守卫语义不回退）。"""

    # KOL 无头环境既有告警形态（item_container_visual.tscn，干净 baseline 也在报）
    NOISE = ("ERROR: Failed loading resource: "
             "res://scenes/ui/container/item_container_visual.tscn\n")
    # SEE-1268 实证的真启动失败形态（-s 脚本没加载起来，输出仅此一行）
    LAUNCH_FAIL = ("ERROR: Attempt to open script "
                   "'res://addons/gut/gut_cmdln.gd' resulted in error "
                   "'File not found'")

    def _write_project(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        return proj, target

    def test_guard_matrix(self):
        """守卫单元矩阵：标记 × 测试流证据四象限。"""
        from godot_qa_toolkit.mutation.runner import (
            _looks_like_godot_launch_failure as guard)
        # 真启动失败：标记在场、零测试流证据 → True
        assert guard(self.LAUNCH_FAIL) is True
        assert guard("ERROR: Failed loading resource: res://x.tscn\n"
                     "SCRIPT ERROR: boom") is True
        # 噪声形态：标记在场但测试流证据在场 → False（KOL 误判形态）
        assert guard(self.NOISE + "* test_kill\n  [Failed] x\n") is False
        assert guard(self.NOISE + "---- Run Summary ----\n- test_kill\n"
                     "  [Failed] x\n") is False
        assert guard(self.NOISE + "[passed]\n") is False
        # 无标记 → False
        assert guard("* test_x\n  [Failed] boom\n") is False
        assert guard("all green") is False

    def test_noisy_round_is_not_a_launch_failure(
            self, tmp_path, monkeypatch):
        """形态①（判据钉死）：输出含无关 failed-loading-resource 告警，
        GUT 正常跑完且 rc=1、失败差集真实 → killed（非 run_error）。"""
        proj, target = self._write_project(tmp_path)
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                # 干净 baseline 同样携带既有告警（rc=0）
                return (0, self.NOISE + "* test_x\n  [passed]\n")
            return (1, self.NOISE + "* test_new\n  [Failed] boom\n"
                    "---- Run Summary ----\n- test_new\n  [Failed] boom\n")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake))
        result = run_mutation(str(target), str(proj), budget=3)
        s = result["summary"]
        assert s["run_errors"] == 0, "含无关告警的正常轮不得被吞成 run_error"
        assert s["killed"] == s["mutants"] > 0
        assert result["ok"] is True

    def test_true_launch_failure_still_run_error(self, tmp_path, monkeypatch):
        """形态②（判据钉死）：真启动失败（无 GUT banner/测试流）→ 仍 run_error。"""
        proj, target = self._write_project(tmp_path)
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "* test_x\n  [passed]\n")
            return (1, self.LAUNCH_FAIL)

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake))
        result = run_mutation(str(target), str(proj), budget=3)
        s = result["summary"]
        assert s["killed"] == 0, "启动失败绝不能计入 kill"
        assert s["run_errors"] == s["mutants"] > 0
        assert result["ok"] is False

    def _materialize_selection(self, proj, names):
        sel_dir = Path(proj) / ".gqt-attr-select" / "testsel"
        sel_dir.mkdir(parents=True, exist_ok=True)
        for n in names:
            (sel_dir / n).write_text(f'extends "res://tests/{n}"\n', encoding="utf-8")
        return "res://.gqt-attr-select/testsel/"

    def test_dirty_baseline_with_noise_proceeds_not_launch_abort(
            self, tmp_path, monkeypatch):
        """baseline 侧一致性：baseline rc=1（既有失败）+ 告警噪声 + 测试流
        在场 → 不得走 godot-launch-failure 中止（噪声不冒充启动失败）。
        SEE-1756 A6 改钉：失败 ⊆ 基线红且整面执行完且红测未被剔除 →
        具名 baseline 中止（不再是免跑幸存）；中止原因是 baseline 脏，
        不是启动失败。"""
        proj, target = self._write_project(tmp_path)
        glob = self._materialize_selection(proj, ["test_a.gd"])

        def fake(root, timeout_s=60, tests_glob=None):
            return (1, self.NOISE + "* test_old\n  [Failed] pre-existing\n"
                    "Run Summary\n")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake))
        result = run_mutation(str(target), str(proj), budget=3,
                              tests_glob=glob)
        s = result["summary"]
        assert s.get("run_error") is True
        # 中止归因基线脏（launch-failure 守卫未被噪声触发）
        assert s.get("baseline_dirty") is True
        assert "godot launch failed" not in str(s.get("error", ""))

    def test_dirty_baseline_no_summary_stays_suspect(
            self, tmp_path, monkeypatch):
        """反例：失败 ⊆ 基线红但无收尾汇总（腿中止）→ suspect。"""
        proj, target = self._write_project(tmp_path)
        glob = self._materialize_selection(proj, ["test_a.gd"])

        def fake(root, timeout_s=60, tests_glob=None):
            return (1, self.NOISE + "* test_old\n  [Failed] pre-existing\n")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake))
        result = run_mutation(str(target), str(proj), budget=3,
                              tests_glob=glob)
        s = result["summary"]
        assert s["suspect"] == s["mutants"] > 0
        assert s.get("survived", 0) == 0


class TestSurvivorSummarySEE1416:
    """§SPEC-1416-1：summary.survivors 自足——切片 .summary 也携带定位明细。"""

    def _write_project(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        return proj, target

    def test_one_survivor_appears_in_summary(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")))
        result = run_mutation(str(target), str(proj), budget=2)
        s = result["summary"]
        assert "survivors" in s
        assert len(s["survivors"]) == s["survived"] == 2
        for item in s["survivors"]:
            assert set(item) == {"file", "line", "column", "kind",
                                 "original", "mutated", "verdict", "reason",
                                 "id"}
            assert item["verdict"] == "survived"
            assert item["file"].endswith("calc.gd")

    def test_zero_survivors_keeps_empty_list_key(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        calls = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (0, "baseline ok")
            return (1, "* test_kill\n    [Failed]: caught\n")

        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once", _wrap_gut_fake(fake))
        result = run_mutation(str(target), str(proj), budget=3)
        assert result["summary"]["survivors"] == []
        assert "survivors_truncated" not in result["summary"]

    def test_more_than_five_survivors_truncated(self, tmp_path, monkeypatch):
        proj, target = self._write_project(tmp_path)
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")))
        src = ("func add(a, b):\n"
               "\treturn a + b\n"
               "\treturn a - b\n"
               "\treturn a * b\n"
               "\treturn a / b\n")
        target.write_text(src)
        result = run_mutation(str(target), str(proj), budget=6)
        s = result["summary"]
        assert len(s["survivors"]) == 5
        assert s["survivors_truncated"] is True
        assert s["survived"] == 6


class TestMutantRecordColumnsSEE1416:
    """§SPEC-1416-2：全部 verdict 记录扩列 column/operator/line_text。"""

    def test_survived_record_has_extended_columns(self, tmp_path, monkeypatch):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        src = "func add(a, b):\n\treturn a + b\n"
        target = proj / "calc.gd"
        target.write_text(src)
        monkeypatch.setattr(
            "godot_qa_toolkit.gutexec.cold.run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")))
        result = run_mutation(str(target), str(proj), budget=3)
        for f in result["failures"]:
            assert "column" in f and "operator" in f and "line_text" in f
            # line_text 与被测源文件对应行一致
            assert f["line_text"] == src.splitlines()[f["line"] - 1]
            assert f["operator"] in ("+", "-", "*", "/")
            assert f["column"] > 0
