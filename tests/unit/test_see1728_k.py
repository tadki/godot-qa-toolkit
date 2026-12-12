"""SEE-1728 ①e 工作项 K —— K-1 推导与 K-3 归类/复用（§SPEC-019/020）。

替身放在引擎输出层（宿主 marker / 腿记录），判定走产品代码。
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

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
                            None, ".")

    def test_host_hung_is_timeout_tier(self):
        v = self._classify_hung()
        assert v["verdict"] == "timeout", v["verdict"]
        assert "host_hung" in v["reason"]

    def test_poison_trend_boundary(self):
        """K-R5/c：毒 run 判据的边界——与 D5 毒窗口同一判据单源：挂起
        **不少于 5 个且占比不少于一半（含恰好一半）** 即成立；4 个、
        不过半的 5/11 不构成。恰好一半（5/10）按 §SPEC-019(c) 的边界
        补判与 D5 毒窗口一致判成立（HR-1）。"""
        from godot_qa_toolkit.mutation.diffengine import (
            apply_timeout_streaks, is_poison_window)
        _is_poison_trend = is_poison_window
        assert _is_poison_trend(5, 9) is True, "过半且 ≥5 → 毒 run"
        assert _is_poison_trend(6, 10) is True, "过半且 ≥5 → 毒 run"
        assert _is_poison_trend(4, 10) is False, "不足 5 个不构成毒 run"
        assert _is_poison_trend(5, 10) is True, (
            "恰好一半（含一半）即毒 run——与 D5 毒窗口同源")
        assert _is_poison_trend(5, 11) is False, "不过半不构成毒 run"
        # 同源交叉判据：同一组只含 timeout 的读数，冷腿循环的毒 run 判定
        # 与 apply_timeout_streaks 的挂起结论一致（恰好一半 = 5/10）。
        pairs = [(types.SimpleNamespace(
            stable_id=f"s{i}", scope_id="sc", scope_hash="h", line=i,
            column=1, kind="ROR", original="==", mutated="!="),
            {"verdict": "timeout" if i < 5 else "killed"})
            for i in range(10)]
        assert apply_timeout_streaks(pairs, {}, {}, 0.0).suspended is True, (
            "D5 毒窗口在恰好一半（5/10）成立")
        assert _is_poison_trend(5, 10) is (
            apply_timeout_streaks(pairs, {}, {}, 0.0).suspended), (
            "毒 run 判定必须与 D5 毒窗口同源")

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


class TestK14ParallelPinnedReuse:
    def test_parallel_reuse_of_confirmed_pinned_no_keyerror(self, tmp_path):
        """K-R14：并行形态复用确认后的 timeout_pinned 条目不抛 KeyError
        （summary 键表含 timeout_pinned）。"""
        from godot_qa_toolkit.mutation import executor
        from godot_qa_toolkit.mutation.diffengine import DiffPlan
        import godot_qa_toolkit.mutation.reporting as rep

        plan = DiffPlan(diff_active=True)
        m = types.SimpleNamespace(stable_id="s#1#0", scope_id="sc", line=3,
                                  column=1, kind="boundary", original="0",
                                  mutated="1", file="src/x.gd",
                                  operator="0→1")
        prior = {"id": "s#1#0", "scope_id": "sc", "scope_hash": "h",
                 "verdict": "timeout_pinned", "pinned_confirmed": True,
                 "reason": "confirmed"}
        _classify_by = None
        # 直接构造复用注入：_inject_reused 的 timeout_pinned 分支
        ctx = {"plan": plan, "mutants": [m],
               "reused": {"s#1#0": prior}, "src": "extends Node\n"}
        r = {"summary": {"file": "x.gd", "mutants": 0, "killed": 0,
                         "survived": 0, "timeout": 0, "run_errors": 0,
                         "suspect": 0, "invalid_mutants": 0,
                         "kill_rate": 0.0},
             "failures": []}
        import types as _t
        # 最小可执行面：直接调 executor._inject_reused（需要 plan.reused）
        ctx["plan"] = type("P", (), {"reused": {"s#1#0": prior},
                                     "triggers": {}, "executed": [],
                                     "diff_skipped": []})()
        ctx["mutants"] = [m]
        try:
            executor._inject_reused(r, ctx)
            ok = True
        except KeyError as e:
            ok = False
            print("KeyError:", e)
        assert ok, "并行复用注入不得抛 KeyError"
        assert r["summary"].get("timeout_pinned", 0) == 1


class TestK1NarrowFixG1:
    """①g 第一轮（K-R2/K-R4/K-R5/K-R11/K-R9-K1）：Leader 探针读数改成
    具名行为用例，替身只在单腿层（`_run_single_mutant`）与腿记录
    （SimpleNamespace）——循环、入窗、毒守卫、归档走产品代码；常驻请求
    侧经产品组装的推导器与真实 `WorkerSession._leg_request`。"""

    FACE = _K_FACE
    SCRIPTS = _K_SCRIPTS

    class _M:
        def __init__(self, i: int) -> None:
            self.kind, self.original, self.mutated = "boundary", "0", "1"
            self.line, self.column = i + 1, 1
            self.stable_id, self.scope_id = f"s#{i}", "add"
            self.file, self.operator = "calc.gd", "0→1"

    class _Store:
        def __init__(self) -> None:
            self.entries: dict = {}

        def record_entry(self, entry: dict) -> None:
            self.entries[entry["id"]] = dict(entry)

    @staticmethod
    def _tail(run: int, total: int, ms: int) -> str:
        bail = "true" if run != total else "false"
        return (f"GQT_DIRECT_SCRIPTS={run}/{total} bail={bail}\n"
                f"GQT_GUTTIMING gut_ms={ms}\n")

    def _run_legs(self, monkeypatch, plans, seed_ms=None):
        """plans: [(verdict, gut_ms, scripts_run, scripts_total)]——经产品
        冷直驱循环 `_run_cold_legs`（入窗/毒守卫/归档全走产品代码）。
        seed_ms：复位后先入窗的历史样本（毒 run 丢弃的判别用）。"""
        host_wait.reset_history()
        for ms in (seed_ms or []):
            host_wait.record_normal_run(self._scripts_key(), ms)
        calls: list = []
        store = self._Store()

        def fake_leg(m, *a, **k):
            verdict, ms, run, total = plans[
                int(m.stable_id.split("#")[1])]
            calls.append(m.stable_id)
            runner._LAST_LEG_TAIL = ("" if verdict == "timeout"
                                     else self._tail(run, total, ms))
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, verdict, "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak",
            [self._M(i) for i in range(len(plans))],
            self.FACE, set(), False, None, "", "", "", None, None, store, {},
            {"add": "h"}, kill_bail=True, direct_scripts=self.SCRIPTS)
        return pairs, calls

    def _scripts_key(self) -> str:
        return host_wait.face_key(None, self.SCRIPTS)

    def test_direct_request_uses_derived_wait_after_full_legs(
            self, tmp_path, monkeypatch):
        """K-R1/K-1：选面键两侧一致；5 条完整腿入窗后，冷直驱 cfg 请求里
        的 host_wait_ms = 推导值（4 × P90）。"""
        from godot_qa_toolkit.mutation import directdrive
        plans = [("survived", 10000, 21, 21)] * 5
        self._run_legs(monkeypatch, plans)
        key = self._scripts_key()
        assert host_wait.face_key(self.FACE, self.SCRIPTS) == key, \
            "记录侧与请求侧同键"
        slot = tmp_path / "slot"
        slot.mkdir(parents=True)
        cfg = directdrive.write_direct_cfg(
            str(slot), "res://calc.gd", "sha", "Auto", self.SCRIPTS, [],
            bail_enabled=True)
        requested = json.loads(cfg.read_text(encoding="utf-8"))["host_wait_ms"]
        assert requested == 40000, requested
        res = host_wait.last_resolution()
        assert res["source"] == "derived" and res["samples"] == 5

    def test_partial_bail_legs_do_not_enter_history(self, monkeypatch):
        """K-R2：多块选面上第 k 块早停的腿（32/100，部分耗时）不得入窗
        ——修前 5 个 5 秒样本把上限压到 30 秒（探针 §2 的缺陷读数）。"""
        plans = [("killed", 5000, 32, 100)] * 5
        self._run_legs(monkeypatch, plans)
        assert host_wait.derive_wait_ms(self._scripts_key()) is None, \
            "早停腿不得入窗（面残缺会把上限压低，跑完整选面的腿被判卡住）"

    def test_worker_bail_legs_do_not_enter_history(self):
        """K-R2 常驻侧同口径：bail 早停（32/100）的腿不入窗；单块早停
        （已跑数==总数，确实跑完了全部脚本）与完整腿正常入窗。"""
        host_wait.reset_history()
        ctx = {"tests_glob": self.FACE}
        bail_partial = types.SimpleNamespace(
            timeout=False, gut_ran=True, timings={"gut_ms": 5000},
            bail_info={"scripts_run": 32, "scripts_total": 100,
                       "bail": True, "bail_at": 32, "new_failure": "x"})
        from godot_qa_toolkit.mutation import worker_channel
        for _ in range(5):
            worker_channel._record_leg_duration(ctx, bail_partial)
        assert host_wait.derive_wait_ms(
            host_wait.face_key(self.FACE)) is None, "早停腿不得入窗"
        bail_full = types.SimpleNamespace(
            timeout=False, gut_ran=True, timings={"gut_ms": 10000},
            bail_info={"scripts_run": 21, "scripts_total": 21,
                       "bail": True, "bail_at": 21, "new_failure": "x"})
        worker_channel._record_leg_duration(ctx, bail_full)
        clean = types.SimpleNamespace(
            timeout=False, gut_ran=True, timings={"gut_ms": 10000},
            bail_info=None)
        for _ in range(4):
            worker_channel._record_leg_duration(ctx, clean)
        ms, samples = host_wait.derive_wait_ms(host_wait.face_key(self.FACE))
        assert ms == 40000 and samples == 5

    def test_hang_count_does_not_discard_samples(self, monkeypatch):
        """§SPEC-023(d)（Owner 2026-12-12 裁决，取代旧 K-5/c）：「同批卡住
        多就算机器问题」的保护移除——挂起数量不再改变样本与判定：5 个位点
        两次都卡住 → 判击杀（变异体导致不终止），样本照常入窗。"""
        hang_registry.reset_local()
        plans = ([("survived", 10000, 21, 21)] * 2
                 + [("timeout", 0, 0, 21)] * 5
                 + [("survived", 10000, 21, 21)])
        pairs, _calls = self._run_legs(monkeypatch, plans,
                                       seed_ms=[10000, 10000, 10000])
        window = list(host_wait._HISTORY.get(self._scripts_key(), []))
        assert len(window) == 6, \
            f"挂起数量不再丢弃样本（历史 3 + 本轮正常腿 3）：{window}"
        derived = host_wait.derive_wait_ms(self._scripts_key())
        assert derived is not None, \
            "样本不再因挂起数量被丢弃 → 窗口 ≥5 条，推导成立"
        killed = [v for _m, v in pairs if v.get("killed_by_nontermination")]
        assert len(killed) == 5, "两次卡住的位点判击杀（变异体导致不终止）"
        assert not any(v.get("machine_issue_suspected") for _m, v in pairs), \
            "机器问题保护已移除——不得再出现该标记"

    def test_hang_count_does_not_stop_later_legs(self, monkeypatch):
        """§SPEC-023(d)：循环内的毒 run 即时生效 latch 也已移除——挂起
        数量不再改变后续腿的样本入窗（5 挂 + 6 正常：后续腿照常入窗）。"""
        hang_registry.reset_local()
        plans = ([("timeout", 0, 0, 21)] * 5
                 + [("survived", 10000, 21, 21)] * 6)
        _pairs, _calls = self._run_legs(monkeypatch, plans,
                                        seed_ms=[10000, 10000, 10000])
        window = list(host_wait._HISTORY.get(self._scripts_key(), []))
        assert len(window) == 8, \
            f"后续腿照常入窗（窗口上限 8）：{window}"
        assert host_wait.derive_wait_ms(self._scripts_key()) is not None, \
            "挂起数量不再让 derive 回落缺省"

    def test_resident_request_derives_wait_ms(self, tmp_path, monkeypatch):
        """K-R11：常驻腿请求侧经产品组装的推导器（worker_channel 组装 →
        真实 `WorkerSession._leg_request`）——修前 NameError 被宽泛 except
        吞掉，请求恒 120000。"""
        from godot_qa_toolkit.gutexec import resident
        from godot_qa_toolkit.mutation import worker_channel
        monkeypatch.delenv("GQT_MUTATION_HOST_WAIT_MS", raising=False)
        key = host_wait.face_key(self.FACE)
        host_wait.reset_history()
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        work = tmp_path / "slot-a" / resident.WORKER_DIRNAME
        work.mkdir(parents=True)
        session = resident.WorkerSession(
            str(tmp_path / "slot-a"), str(tmp_path), "release", godot_bin=None,
            leg_timeout_s=120,
            host_wait_resolver=worker_channel._host_wait_resolver())
        session._leg_request(1, "res://calc.gd", "sha", [], self.FACE,
                             tests_scripts=self.SCRIPTS,
                             baseline_failures=[], skip_red_tests=[],
                             allow_tests=None, tests_recurse=None)
        req = json.loads((work / "req.json").read_text(encoding="utf-8"))
        assert req["host_wait_ms"] == 40000, req.get("host_wait_ms")
        res = host_wait.last_resolution()
        assert res == {"ms": 40000, "source": "derived", "samples": 5}
        # 样本不足 → 缺省 120 秒、来源 default（env 未设不得报成 env）
        host_wait.reset_history()
        work_b = tmp_path / "slot-b" / resident.WORKER_DIRNAME
        work_b.mkdir(parents=True)
        session_b = resident.WorkerSession(
            str(tmp_path / "slot-b"), str(tmp_path), "release", godot_bin=None,
            leg_timeout_s=120,
            host_wait_resolver=worker_channel._host_wait_resolver())
        session_b._leg_request(1, "res://calc.gd", "sha", [], self.FACE,
                               tests_scripts=self.SCRIPTS,
                               baseline_failures=[], skip_red_tests=[],
                               allow_tests=None, tests_recurse=None)
        req_b = json.loads((work_b / "req.json").read_text(encoding="utf-8"))
        assert req_b["host_wait_ms"] == 120000
        assert host_wait.last_resolution()["source"] == "default"
        # 环境变量优先于推导
        host_wait.reset_history()
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        monkeypatch.setenv("GQT_MUTATION_HOST_WAIT_MS", "90000")
        work_c = tmp_path / "slot-c" / resident.WORKER_DIRNAME
        work_c.mkdir(parents=True)
        session_c = resident.WorkerSession(
            str(tmp_path / "slot-c"), str(tmp_path), "release", godot_bin=None,
            leg_timeout_s=120,
            host_wait_resolver=worker_channel._host_wait_resolver())
        session_c._leg_request(1, "res://calc.gd", "sha", [], self.FACE,
                               tests_scripts=self.SCRIPTS,
                               baseline_failures=[], skip_red_tests=[],
                               allow_tests=None, tests_recurse=None)
        req_c = json.loads((work_c / "req.json").read_text(encoding="utf-8"))
        assert req_c["host_wait_ms"] == 90000
        assert host_wait.last_resolution()["source"] == "env"
        monkeypatch.delenv("GQT_MUTATION_HOST_WAIT_MS", raising=False)

    def test_chunk_worker_transfers_resolution_to_parent(
            self, tmp_path, monkeypatch):
        """K-R4（强判别）：子进程侧的请求解析发生在 run_mutation 内——
        替身在 run_mutation 层（真调 resolve_for_face），父层基线态先清空，
        返回时 `_chunk_worker` 用 `transfer_resolution()` 回传。回传键缺席
        （删掉回传行）或读错时机（子进程解析前取值）都拿不到这份读数，
        本用例红；父层 `_merge_chunk_diagnostics` 采纳。"""
        from godot_qa_toolkit.mutation import merging
        from godot_qa_toolkit.mutation.executor import \
            _merge_chunk_diagnostics
        host_wait.reset_history()
        key = host_wait.face_key(self.FACE)
        # §SPEC-024：样本落盘共享——父层写入磁盘（同一项目根），子进程按
        # payload 的项目根装载后即可推导出上限（跨进程同一张表）。
        host_wait.configure(str(tmp_path))
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        host_wait.reset_history()
        assert host_wait.last_resolution() is None, "父层基线：无解析结果"

        def fake_run_mutation(file_, root_, **kw):
            # 子进程内请求侧解析的真实落点（K-R11 的 _leg_request 同型）：
            # 解析在 run 内发生，状态只存在于「子进程」里
            host_wait.resolve_for_face(key)
            return {"ok": True, "mutants": 0}

        monkeypatch.setattr(merging, "_x", lambda name: fake_run_mutation)
        payload = {"project_root": str(tmp_path), "file": "res://x.gd",
                   "budget": 1, "timeout_s": 10, "tests_glob": None,
                   "baseline": None, "retry_ids": [], "serial": True,
                   "binary_kind": None, "timeout_factor": 2.0,
                   "identity": None, "select_mode": "line",
                   "selection_meta": None, "kill_bail": None}
        out = merging._chunk_worker(payload)
        assert out.get("_hw_transfer") == {"ms": 40000, "source": "derived",
                                           "samples": 5}, \
            f"子进程必须回传等待上限解析结果：{out.get('_hw_transfer')}"
        # 父层采纳（先清掉子进程模拟留在本进程的解析态——reset_history
        # 连 _LAST_RESOLUTION 一起清，采纳只能来自回传键）
        host_wait.reset_history()
        chunk_results = [{"_hw_transfer": out["_hw_transfer"],
                          "_gut_diag_transfer": [], "summary": {}}]
        _merge_chunk_diagnostics(chunk_results)
        assert host_wait.last_resolution() == out["_hw_transfer"], \
            "父层必须采纳子进程回传的解析结果"


class TestK3NarrowG2:
    """①g 第二轮（K-R9 的 K-3 部分 / K-R15 / K-R16 / K-R19 / K-R20）：
    探针 §4/§5、k3_store、serial_reuse 的读数改成具名行为用例；替身只在
    单腿层与引擎输出层，复核包装层之下的循环、入窗、归档、复用走产品
    代码（`run_mutation` 直调与 `_run_cold_legs` 均为产品循环）。"""

    FACE = "res://.gqt-attr-select/f2/"
    SCRIPTS = ["res://tests/unit/vendor/test_see1721_pricing_analytical.gd",
               "res://tests/unit/vendor/test_see1721_pricing_rules_matrix.gd"]

    class _M:
        def __init__(self, i: int) -> None:
            self.kind, self.original, self.mutated = "boundary", "0", "1"
            self.line, self.column = i + 1, 1
            self.stable_id, self.scope_id = f"s#{i}", "add"
            self.file, self.operator = "calc.gd", "0→1"

    class _Store:
        def __init__(self) -> None:
            self.entries: dict = {}

        def record_entry(self, entry: dict) -> None:
            self.entries[entry["id"]] = dict(entry)

    def test_same_round_recheck_runs_once_and_takes_recheck(self, monkeypatch):
        """§SPEC-023(b)：位点首次 timeout 后同轮复核一次、只复核一次；
        复核正常跑完 → 取复核判定（transient，不计卡住次数、不算击杀）。
        替身在单腿层。"""
        host_wait.reset_history()
        hang_registry.reset_local()
        calls: list = []

        def fake_leg(m, *a, **k):
            calls.append(m.stable_id)
            runner._LAST_LEG_TAIL = None
            if len(calls) == 1:
                from godot_qa_toolkit.mutation.reporting import \
                    _mutant_record
                return _mutant_record(m, "timeout", "probe", src="")
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, "killed", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._M(0)], self.FACE, set(),
            False, None, "", "", "", None, None, self._Store(), {},
            {"add": "h"}, kill_bail=False)
        assert len(calls) == 2, f"单腿复核一次：{calls}"
        assert pairs[0][1]["verdict"] == "killed"
        assert "transient hang" in (pairs[0][1].get("reason") or "")
        assert not pairs[0][1].get("killed_by_nontermination"), \
            "复核正常跑完 → 取复核结果，不判变异体导致不终止"

    def test_double_hang_kills_instead_of_pinned(self, monkeypatch):
        """§SPEC-023(a)（Owner 2026-12-12 裁决，取代旧 K-3 的 timeout_pinned
        档）：同轮两次卡住 → 判击杀（killed_by_nontermination），理由具名
        「变异体导致不终止」；挂起腿同轮复核一次（单腿调用 5 次）。"""
        host_wait.reset_history()
        hang_registry.reset_local()
        calls: list = []

        def fake_leg(m, *a, **k):
            calls.append(m.stable_id)
            runner._LAST_LEG_TAIL = None
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            if int(m.stable_id.split("#")[1]) == 0:
                return _mutant_record(m, "timeout", "probe", src="")
            return _mutant_record(m, "killed", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._M(i) for i in range(4)],
            self.FACE, set(), False, None, "", "", "", None, None,
            self._Store(), {}, {"add": "h"}, kill_bail=False)
        assert len(calls) == 5, f"挂起腿复核一次：{calls}"
        assert pairs[0][1]["verdict"] == "killed", \
            "同轮两次卡住 → killed（不再落 timeout_pinned 档）"
        assert pairs[0][1].get("killed_by_nontermination") is True
        assert "non-termination" in (pairs[0][1].get("reason") or "")

    def test_serial_confirm_reuse_rounds(self, tmp_path, monkeypatch):
        """§SPEC-023(f)：第一轮 1 挂两次 + 2 正常 → 判「变异体导致不终止」
        的击杀；第二轮输入不变——该位点不执行（列入 diff_skipped 并带
        原因）、其余无证书的击杀照旧重跑；第三轮 --mutate-all 强制重跑
        （executed 回到全量）。替身在单腿层，循环走产品代码。"""
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        host_wait.reset_history()
        hang_registry.reset_local()

        def leg(m, *a, **k):
            verdict = "timeout" if m.stable_id.endswith("#1") else "killed"
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, verdict, "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", leg)
        monkeypatch.setattr(runner, "_run_gut_on_project",
                            lambda root, timeout_s=60, tests_glob=None:
                            (0, "baseline ok"))
        r1 = mrunner_run(target, proj)
        s1 = r1.get("summary") or {}
        # 第一轮即判「变异体导致不终止」（不再是 timeout_pinned 档）
        assert s1.get("nontermination_killed") == 1, s1
        assert s1.get("timeout_pinned", 0) == 0, s1
        r2 = mrunner_run(target, proj)
        s2 = r2.get("summary") or {}
        assert s2.get("executed") == 2, \
            f"不终止击杀条目不得重跑（只跑 3 个里的其余 2 个）：{s2}"
        assert any("#func:add#1" in sid
                  for sid in (s2.get("reused_nontermination_killed") or [])), \
            "复用轮的无证书不终止击杀来源可分辨"
        assert any("#func:add#1" in sid
                  for sid in (s2.get("diff_skipped") or []))
        reasons = (r2.get("summary") or {}).get("diff_skipped_reasons") or {}
        assert any(v == "reused:nontermination_killed"
                   and k.endswith("#func:add#1")
                   for k, v in reasons.items()), reasons
        r3 = mrunner_run(target, proj, mutate_all=True)
        s3 = r3.get("summary") or {}
        assert s3.get("executed") == 3, s3

    def test_double_hang_kills_and_rounds_reuse(self, tmp_path,
                                            monkeypatch):
        """§SPEC-020(f)（k3_store 探针）：选面内没有正常跑完的位点——
        第一轮 timeout×3、ok=false、库条目未确认；第二轮照旧重跑、
        streak 转 timeout_pinned 但仍未确认。"""
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
        target = proj / "calc.gd"
        target.write_text("func add(a, b):\n\treturn a + b\n")
        host_wait.reset_history()

        def leg(m, *a, **k):
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, "timeout", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", leg)
        monkeypatch.setattr(runner, "_run_gut_on_project",
                            lambda root, timeout_s=60, tests_glob=None:
                            (0, "baseline ok"))
        r1 = mrunner_run(target, proj)
        assert r1.get("ok") is True, "两次卡住判击杀 → 满足 ok 门"
        assert (r1.get("summary") or {}).get("nontermination_killed") == 3
        r2 = mrunner_run(target, proj)
        s2 = r2.get("summary") or {}
        assert s2.get("executed") == 0, "不终止击杀位点下一轮直接复用、不重跑"
        assert len(s2.get("reused_nontermination_killed") or []) == 3, s2

    def test_incremental_landing_survives_interruption(self, monkeypatch):
        """K-R16：非挂起腿当场落库（中断后不重跑）。替身第二腿执行时，
        断言第一腿的条目已在库里——时序断言走产品循环。"""
        host_wait.reset_history()
        store = self._Store()
        seen: list = []

        def fake_leg(m, *a, **k):
            runner._LAST_LEG_TAIL = None
            seen.append((m.stable_id, sorted(store.entries)))
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            verdict = "killed" if len(seen) == 1 else "timeout"
            return _mutant_record(m, verdict, "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._M(0), self._M(1)],
            self.FACE, set(), False, None, "", "", "", None, None, store,
            {}, {"add": "h"}, kill_bail=False)
        assert seen[0][1] == [], "第一腿前库为空"
        assert seen[1][1] != [], "第二腿执行时第一腿已入库（中断安全）"

    def test_no_archive_revert_relabels_progress(self, monkeypatch):
        """§SPEC-023(d)（取代旧 K-R15 归档回退）：大面积卡住（5 挂两次
        +1 正常）不再被归档回退——5 个位点判击杀（变异体导致不终止），
        进度面无 relabel。"""
        import json as _json

        class _Reporter:
            def __init__(self) -> None:
                self.counts: dict = {}
                self.relabels: list = []

            def record(self, m, verdict, elapsed_s=0.0) -> None:
                label = verdict.get("verdict")
                key = {"timeout": "timeout", "timeout_pinned":
                       "timeout_pinned", "survived": "survived",
                       "killed": "killed"}.get(label, "other")
                self.counts[key] = self.counts.get(key, 0) + 1

            def relabel(self, old, new, n=1) -> None:
                self.relabels.append((old, new, n))
                self.counts[old] = self.counts.get(old, 0) - n
                self.counts[new] = self.counts.get(new, 0) + n

        reporter = _Reporter()
        plans = ([("timeout", 0, 0, 16)] * 5
                 + [("survived", 10000, 16, 16)])
        host_wait.reset_history()
        hang_registry.reset_local()
        calls: list = []

        def fake_leg(m, *a, **k):
            calls.append(m.stable_id)
            runner._LAST_LEG_TAIL = None
            verdict, ms, run, total = plans[int(m.stable_id.split("#")[1])]
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, verdict, "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._M(i) for i in range(6)],
            self.FACE, set(), False, None, "", "", "", None,
            reporter=reporter, store2=self._Store(), prior_entries={},
            scopes={"add": "h"}, kill_bail=False)
        assert reporter.relabels == [], \
            "归档回退已移除——进度面不得再被改档"
        assert reporter.counts.get("killed") == 5, reporter.counts
        assert reporter.counts.get("timeout_pinned", 0) == 0
        assert sum(1 for _m, v in pairs
                   if v.get("killed_by_nontermination")) == 5

    def test_directory_face_single_entry_per_leg(self, monkeypatch):
        """K-R19：目录形态（无脚本清单）同一条腿只入窗一次（双计会让
        P90 失真）——tail 带 marker 时也不得双计。"""
        host_wait.reset_history()
        runner._LAST_LEG_TAIL = (
            "GQT_DIRECT_SCRIPTS=16/16 bail=false\n"
            "GQT_GUTTIMING gut_ms=4800\n")
        from godot_qa_toolkit.mutation.reporting import _mutant_record

        def fake_leg(m, *a, **k):
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, "killed", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._M(0)], self.FACE, set(),
            False, None, "", "", "", None, None, self._Store(), {},
            {"add": "h"}, kill_bail=False, direct_scripts=None)
        key = host_wait.face_key(self.FACE)
        history = host_wait._HISTORY.get(key, [])
        assert len(history) == 1, \
            f"目录形态同腿同键只记一次：{history}"

    def test_project_host_wait_covers_every_file(self):
        """K-R20：并行多文件的每个 summary 都携带 host_wait（修前只有
        第一个文件有）。"""
        from godot_qa_toolkit.mutation import executor
        host_wait.reset_history()
        host_wait.record_normal_run("glob:x", 10000)
        host_wait.resolve_for_face("glob:x")
        results = [{"summary": {"file": "a.gd"}},
                   {"summary": {"file": "b.gd"}}]
        executor._project_host_wait(results)
        assert all("host_wait" in r["summary"] for r in results), \
            [r.get("summary", {}).get("host_wait") for r in results]


class TestK21ProgressRelabel:
    """K-R21：`ProgressReporter.relabel` 的直接行为用例——真实 reporter
    （分片落盘面同源），K-R15 的替身只钉「循环会调 relabel」。"""

    @staticmethod
    def _m(i):
        return types.SimpleNamespace(line=i, stable_id=f"s#{i}")

    def _reporter(self, tmp_path):
        from godot_qa_toolkit.mutation.progress import ProgressReporter
        return ProgressReporter(str(tmp_path), "res://src/x.gd", total=8)

    def test_relabel_moves_counts_and_rewrites_shard(self, tmp_path):
        rep = self._reporter(tmp_path)
        for i in (1, 2):
            rep.record(self._m(i), {"verdict": "timeout_pinned"}, 0.1)
        rep.record(self._m(3), {"verdict": "killed"}, 0.1)
        assert rep.counts["timeout_pinned"] == 2
        done_before = rep.done
        rep.relabel("timeout_pinned", "timeout", 2)
        assert rep.counts["timeout_pinned"] == 0
        assert rep.counts["timeout"] == 2
        assert rep.done == done_before, "relabel 只改档位、不动 done/total"
        payload = rep.payload()
        assert payload["timeout"] == 2 and payload["timeout_pinned"] == 0
        assert payload["killed"] == 1 and payload["done"] == done_before
        shard = json.loads(rep._shard_path().read_text(encoding="utf-8"))
        assert shard["timeout"] == 2 and shard["timeout_pinned"] == 0, \
            "落盘分片必须与内存计数一致（进度面读侧同源）"

    def test_relabel_ignores_unknown_label_and_nonpositive_n(self, tmp_path):
        rep = self._reporter(tmp_path)
        rep.record(self._m(1), {"verdict": "killed"}, 0.1)
        before = dict(rep.counts)
        rep.relabel("bogus_label", "timeout", 1)
        rep.relabel("killed", "timeout", 0)
        assert rep.counts == before, "未知档位 / 非正 n 不改计数（fail-safe）"



class TestSpec023ColdHangRegistry:
    """§SPEC-023：冷腿卡住路径——瞬时卡住记 transient 不判击杀；每次卡住
    的登记行带本次尝试的等待上限来源、实际等待与进度（R2-返修 C）。"""

    FACE = "res://.gqt-attr-select/f1/"

    def _mutant(self):
        return types.SimpleNamespace(
            kind="boundary", original="0", mutated="1", line=3, column=1,
            stable_id="s#0", scope_id="sc", file="calc.gd", operator="0→1")

    def _store(self):
        class _S:
            def __init__(self):
                self.entries = {}

            def record_entry(self, entry):
                self.entries[entry["id"]] = dict(entry)
        return _S()

    def test_cold_transient_hang_not_killed(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.mutation import hang_registry
        host_wait.reset_history()
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        seq = {"n": 0}

        def fake_leg(m, *a, **k):
            seq["n"] += 1
            runner._LAST_LEG_TAIL = None
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            if seq["n"] == 1:
                return _mutant_record(m, "timeout", "probe", src="")
            return _mutant_record(m, "killed", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._mutant()], self.FACE, set(),
            False, None, "", "", "", None, None, self._store(), {},
            {"sc": "h"}, kill_bail=False)
        v = pairs[0][1]
        assert v["verdict"] == "killed", v
        assert not v.get("killed_by_nontermination"), v
        assert "transient hang" in (v.get("reason") or ""), v
        rows = hang_registry.rows()
        assert rows and rows[0]["outcome"] == "transient", rows
        hang_registry.reset_local()

    def test_hang_row_records_wait_and_progress(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.mutation import hang_registry
        host_wait.reset_history()
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        tail = ("GQT_HOST_HUNG waited_ms=15000 scripts_run=0/4\n"
                "GQT_DIRECT_SCRIPTS=0/4 bail=false\n")

        def fake_leg(m, *a, **k):
            runner._LAST_LEG_TAIL = tail
            from godot_qa_toolkit.mutation.reporting import _mutant_record
            return _mutant_record(m, "timeout", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        runner._run_cold_legs(
            "calc.gd", ".", "src", "bak", [self._mutant()], self.FACE, set(),
            False, None, "", "", "", None, None, self._store(), {},
            {"sc": "h"}, kill_bail=False)
        rows = hang_registry.rows()
        assert rows, "每次卡住都要登记"
        assert all(r.get("waited_ms") == 15000 for r in rows), rows
        assert all(r.get("progress") == "0/4" for r in rows), rows
        hang_registry.reset_local()


def mrunner_run(target, proj, mutate_all=False):
    """run_mutation 直调（产品循环；替身已由调用方钉在单腿层）。"""
    from godot_qa_toolkit.mutation import runner as mrunner
    return mrunner.run_mutation(str(target), str(proj), budget=10,
                                tests_glob="res://tests/",
                                mutate_all=mutate_all)
