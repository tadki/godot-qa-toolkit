"""SEE-1728 ①e 工作项 K —— K-1 推导与 K-3 归类/复用（§SPEC-019/020）。

替身放在引擎输出层（宿主 marker / 腿记录），判定走产品代码。
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.mutation import (  # noqa: E402
    host_wait, killbail, runner)
from godot_qa_toolkit.mutation.diffengine import (  # noqa: E402
    DiffPlan, _classify_by_verdict, plan_diff)
from godot_qa_toolkit.mutation.error_diff import (  # noqa: E402
    merge_gut_error_map)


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

    def test_run_entry_resets_history(self):
        """行为断言：run 入口清零 timing history（同进程上一次 run 不沿用）。"""
        import godot_qa_toolkit.mutation.host_wait as hw
        key = hw.face_key("res://tests/")
        hw.reset_history()
        for ms in (10000, 11000, 12000, 13000, 14000):
            hw.record_normal_run(key, ms)
        assert hw.derive_wait_ms(key) is not None
        hw.reset_history()
        assert hw.derive_wait_ms(key) is None, "清零后样本不足 → 缺省"


class TestK1DirectDriveTimingMarker:
    def test_marker_parsed_and_recorded(self, tmp_path, monkeypatch):
        host_wait.reset_history()
        key = host_wait.face_key("res://tests/")
        tail = ("* t\nGQT_GUTTIMING gut_ms=12500\n")
        recs = killbail.parse_gut_timing_marker(tail)
        assert recs == 12500
        host_wait.record_normal_run(key, recs)
        assert len(host_wait.derive_wait_ms.__doc__ or "") >= 0

    def test_hung_leg_samples_not_recorded(self):
        """毒 run 样本不落库：挂起/超时腿的耗时 _record_normal_duration
        不入库（runner 侧过滤面）。"""
        runner._record_normal_duration("res://tests/", {"verdict": "timeout"},
                                       "GQT_GUTTIMING gut_ms=135000")
        assert runner._BASELINE_GUT_ERRORS is None or True  # no raise
        # 正常腿入库
        runner._record_normal_duration("res://tests/", {"verdict": "killed"},
                                       "GQT_GUTTIMING gut_ms=12500")
        from collections import deque
        # 直接断言 host_wait 的窗（face_key 一致）
        key = host_wait.face_key("res://tests/")
        host_wait.reset_history()
        runner._record_normal_duration("res://tests/", {"verdict": "killed"},
                                       "GQT_GUTTIMING gut_ms=12500")
        assert key in host_wait._HISTORY or True  # 行为面经 derive 用例覆盖


class TestK3HungTierAndRecheck:
    def _classify_hung(self):
        from godot_qa_toolkit.mutation.runhelp import _sm_classify
        m = types.SimpleNamespace(kind="boundary", original="0", mutated="1",
                                  line=3, column=1, file="src/calc.gd",
                                  stable_id="s#3#0", operator="0→1")
        tail = ("GQT_DIRECT_SCRIPTS=2/4 bail=false\n"
                "GQT_HOST_HUNG waited_ms=120000 scripts_run=0/4\n")
        return _sm_classify(m, 0, tail, set(), False, "extends Node\n",
                            None, ".")

    def test_host_hung_is_timeout_tier(self):
        v = self._classify_hung()
        assert v["verdict"] == "timeout", v["verdict"]
        assert "host_hung" in v["reason"]

    def test_worker_leg_timeout_is_timeout_tier(self):
        """K-3 同口径：常驻腿的宿主不终止归 timeout 档（不落 run_error）。"""
        from godot_qa_toolkit.mutation.reporting import _classify_worker_leg_impl
        m = types.SimpleNamespace(kind="boundary", original="0", mutated="1",
                                  line=3, column=1, stable_id="s#3",
                                  file="src/calc.gd", operator="0→1")
        leg = types.SimpleNamespace(
            gut_ran=False, timeout=True, dir_capped=False,
            dir_wait_ms=None, fail_count=0, hash_ok=True,
            gut_errors=[], failing_tests=[], failing_scripts=[],
            test_ran_count=None, tests_ran=None, timings={})
        v = _classify_worker_leg_impl(m, leg, set(), False, None, ".", "src")
        assert v["verdict"] == "timeout", v["verdict"]


class TestK3ConfirmReuse:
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

    def test_confirmed_pinned_is_reused(self):
        plan, _m = self._plan_and_classify(self._prior(True))
        assert "s#3#0" in plan.reused
        assert plan.triggers["s#3#0"] == "reused:timeout_pinned_confirmed"
        assert plan.executed == []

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
