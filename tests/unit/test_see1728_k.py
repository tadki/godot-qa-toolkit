"""SEE-1728 ①e 工作项 K —— K-1 推导与 K-3 归类/复用（§SPEC-019/020）。

替身放在引擎输出层（宿主 marker / 腿记录），判定走产品代码。
"""


from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


_K_FACE = "res://.gqt-attr-select/f1/"

_K_SCRIPTS = [_K_FACE + "w%02d.gd" % i for i in range(21)]

from godot_qa_toolkit.mutation import (  # noqa: E402
    hang_registry, host_wait, killbail, runner)
from godot_qa_toolkit.mutation.diffengine import (  # noqa: E402
    DiffPlan, _classify_by_verdict, plan_diff)


@pytest.fixture(autouse=True)
def _reset_mutation_run_globals():
    """每条用例收尾还原触达的产品模块全局（timing history、腿尾输出、
    诊断累积面）——不再留跨用例残留。"""
    yield
    runner._LAST_LEG_TAIL = None
    runner._LAST_GUT_DIAGNOSTICS.clear()
    host_wait.reset_history()


class TestK1Derivation:
    def test_derived_after_min_samples(self):
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        for ms in (10000, 11000, 12000, 13000, 14000):
            host_wait.record_normal_run(key, ms)
        ms, source, samples = host_wait.resolve_for_face(key)
        assert source == "derived" and samples == 5
        # P90（ceil(0.9×5)-1 = 4 → 14000）× 4 = 56000 → cap 120s 内推导生效
        assert ms == 56000
        host_wait.reset_history()
        for ms in (10000, 11000, 12000, 13000, 14000, 15000, 16000, 17000):
            host_wait.record_normal_run(key, ms)
        ms, source, samples = host_wait.resolve_for_face(key)
        assert source == "derived" and samples == 8
        # P90（ceil(0.9×8)-1 = 7 → 17000）× 4 = 68000 → cap 内推导生效
        assert ms == 4 * 17000

    def test_floor_30s_and_cap_120s(self):
        """K-1：推导上下限钉住——4×P90 低于下限取 30 秒、高于上限取
        120 秒；改这两个常量本用例即红。"""
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        for _ in range(5):
            host_wait.record_normal_run(key, 1000)
        assert host_wait.derive_wait_ms(key) == (30000, 5), \
            "4×1000ms 低于下限 → 30 秒下限"
        host_wait.reset_history()
        for _ in range(5):
            host_wait.record_normal_run(key, 60000)
        assert host_wait.derive_wait_ms(key) == (120000, 5), \
            "4×60000ms 高于上限 → 120 秒上限"

    def test_insufficient_samples_falls_back_to_default(self):
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        host_wait.record_normal_run(key, 10000)
        assert host_wait.derive_wait_ms(key) is None
        ms, source, samples = host_wait.resolve_for_face(key)
        assert ms == 120000 and source == "default"

    def test_priority_explicit_env_default(self):
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        assert host_wait.resolve_for_face(key, explicit_ms=5000)[1] == \
            "explicit"
        assert host_wait.resolve_for_face(key, env_ms=6000)[1] == "env"
        host_wait.record_normal_run(key, 10000)
        host_wait.record_normal_run(key, 10000)
        assert host_wait.derive_wait_ms(key) is None  # 样本不足
        assert host_wait.resolve_for_face(key)[1] == "default"

    def test_run_entry_resets_history(self, tmp_path):
        """行为断言：并行 run 入口（executor.run_mutation_files）清零
        timing history 与同族全局（同进程上一次 run 不沿用）。入口在 plan
        之前清零——用一个 error 级预计算 plan 让入口在 plan 门提前返回，
        清零段仍是真实产品代码（串行入口同族断言在 test_see1738_cr_
        repair.py::test_run_state_resets_at_entry）。"""
        from godot_qa_toolkit.mutation import executor, runhelp
        key = host_wait.face_key("res://tests/")
        host_wait.reset_history()
        for ms in (10000, 11000, 12000, 13000, 14000):
            host_wait.record_normal_run(key, ms)
        host_wait.resolve_for_face(key)
        assert host_wait.derive_wait_ms(key) is not None
        executor.run_mutation_files(
            ["res://x.gd"], str(tmp_path),
            precomputed_plan={"problems": [{"severity": "error",
                                            "code": "probe",
                                            "evidence": {}, "fix": ""}],
                              "elapsed_s": 0.0},
            tests_glob="res://tests/")
        assert host_wait.derive_wait_ms(key) is None, \
            "run 入口必须清零 timing history（清零后样本不足 → 缺省）"
        assert host_wait.last_resolution() is None


class TestK1DirectDriveTimingMarker:
    def test_marker_parsed_and_recorded(self, tmp_path, monkeypatch):
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        tail = ("* t\nGQT_GUTTIMING gut_ms=12500\n")
        recs = killbail.parse_gut_timing_marker(tail)
        assert recs == 12500
        host_wait.record_normal_run(key, recs)
        assert list(host_wait._HISTORY.get(key, []))[-1] == 12500, \
            "timing marker 解析出的样本必须真正入窗（替身恒真断言改行为断言）"

    def test_hung_leg_samples_not_recorded(self):
        """毒 run 样本不落库（行为断言）：挂起腿不入窗、正常腿入窗。"""
        import godot_qa_toolkit.mutation.host_wait as hw
        hw.reset_history()
        runner._record_normal_duration("res://tests/",
                                       {"verdict": "timeout"},
                                       "GQT_GUTTIMING gut_ms=135000")
        key = hw.face_key("res://tests/")
        assert key not in hw._HISTORY, "挂起腿的耗时不得入窗"
        runner._record_normal_duration("res://tests/",
                                       {"verdict": "killed"},
                                       "GQT_GUTTIMING gut_ms=12500")
        assert key in hw._HISTORY, "正常腿耗时入窗"
class TestK3HungTierAndRecheck:
    def _classify_hung(self):
        from godot_qa_toolkit.mutation.runhelp import _sm_classify
        m = types.SimpleNamespace(kind="boundary", original="0", mutated="1",
                                  line=3, column=1, file="src/calc.gd",
                                  stable_id="s#3#0", operator="0→1")
        tail = ("GQT_DIRECT_SCRIPTS=2/4 bail=false\n"
                "GQT_HOST_HUNG waited_ms=120000 scripts_run=0/4\n")
        return _sm_classify(m, 0, tail, set(), False, "extends Node\n",
                            None, "t.gd")

    def test_host_hung_is_timeout_tier(self):
        v = self._classify_hung()
        assert v["verdict"] == "timeout", v["verdict"]
        assert "host_hung" in v["reason"]

    def test_poison_trend_boundary_retired_with_d5(self):
        """SEE-1756 A5 改钉：D5 毒窗口判据随超时钉死档退役——毒窗口
        判定不再存在于 diffengine；卡住判定唯一来源是卡住登记表。"""
        import godot_qa_toolkit.mutation.diffengine as diffengine
        assert getattr(diffengine, "is_poison_window", None) is None
        assert getattr(diffengine, "apply_timeout_streaks", None) is None

    def test_worker_leg_timeout_is_timeout_tier(self):
        """K-3 同口径：常驻腿的宿主不终止归 timeout 档（不落 run_error）。"""
        from godot_qa_toolkit.mutation.reporting import _classify_worker_leg_impl
        m = types.SimpleNamespace(kind="boundary", original="0", mutated="1",
                                  line=3, column=1, stable_id="s#3",
                                  file="src/calc.gd", operator="0→1")
        leg = types.SimpleNamespace(
            gut_ran=False, timeout=True, dir_capped=False,
            dir_wait_ms=None, fail_count=0, hash_ok=True,
            failing_tests=[], failing_scripts=[],
            test_ran_count=None, tests_ran=None, timings={})
        v = _classify_worker_leg_impl(m, leg, set(), False, None, ".", "src")
        assert v["verdict"] == "timeout", v["verdict"]


class TestK3ConfirmReuse:
    """SEE-1756 A5 改钉：「确认后免跑」通道随超时钉死档退役——旧库条目
    无论是否带确认标记都按未知 verdict 重跑一次；不终止击杀的唯一复用
    通道是卡住登记表的 killed_by_nontermination 条目。"""

    def _prior(self, confirmed=True):
        return {"id": "s#3#0", "scope_id": "sc", "scope_hash": "h",
                "verdict": "timeout_pinned",
                "pinned_confirmed": True if confirmed else None,
                "reason": "mutation-induced non-termination confirmed"}

    def _plan_and_classify(self, prior, addressed=False):
        plan = DiffPlan(diff_active=True)
        plan.forced_addressing = addressed
        m = types.SimpleNamespace(stable_id="s#3#0", scope_id="sc",
                                  line=3, column=1, kind="boundary",
                                  original="0", mutated="1")
        _classify_by_verdict(plan, m, prior, None)
        return plan, m

    def test_confirmed_pinned_is_rerun(self):
        plan, _m = self._plan_and_classify(self._prior(True))
        assert "s#3#0" not in plan.reused
        assert plan.triggers["s#3#0"] == "retry:unknown_verdict:timeout_pinned"
        assert len(plan.executed) == 1

    def test_addressing_forces_rerun(self):
        plan, m = self._plan_and_classify(self._prior(True), addressed=True)
        assert plan.executed == [m]
        assert plan.reused == {}

    def test_unconfirmed_pinned_still_retries(self):
        plan, m = self._plan_and_classify(self._prior(False))
        assert plan.executed == [m], "未确认的 pinned 保持每轮重跑口径"

    def test_scope_drift_beats_reuse(self, tmp_path):
        prior = self._prior(True)
        prior["scope_hash"] = "old"
        plan = DiffPlan(diff_active=True)
        plan.forced_addressing = False
        m = types.SimpleNamespace(stable_id="s#3#0", scope_id="sc",
                                  line=3, column=1, kind="boundary",
                                  original="0", mutated="1")
        scopes = {"sc": "new"}
        # 直接走 plan_diff 的 drift 门（scope 变 → 重跑优先于复用）
        from godot_qa_toolkit.mutation.diffengine import plan_diff
        p2 = plan_diff("H", scopes, {"header_hash": "H",
                                     "scopes": {"sc": "old"}}, [m],
                       {"s#3#0": prior}, addressed=False)
        assert p2.executed == [m], "选面/被测范围变了才重跑"










def mrunner_run(target, proj, mutate_all=False):
    """run_mutation 直调（产品循环；替身已由调用方钉在单腿层）。"""
    from godot_qa_toolkit.mutation import runner as mrunner
    return mrunner.run_mutation(str(target), str(proj), budget=10,
                                tests_glob="res://tests/",
                                mutate_all=mutate_all)
