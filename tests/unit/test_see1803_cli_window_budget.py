"""SEE-1803 第 2 次退回判据：CLI 入口门租约全程处于 Hold 窗口内。

同线程嵌套 gated 获取（`measure_entry_gate` / `cli_entry_gate` /
`lease_scope`）在已有外层 Hold 窗口时必须复用同一计划与 Hold
（_depth 计数）：零新增非 preview `ask`、零新增租约、不自饿排队；
外层退出后租约/窗口全部归零；早退与 dry-run 零残留。CLI 全链
（mutation --auto-prepare）形态作为契约钉保留（见类 docstring）。
只用公开名与公开 dict 键（E4a 零私有引用）。"""


from __future__ import annotations

import io  # gazelle:include_dep //:cli_subproc_py_info
import json
import os
import sys
import threading
import time
import types
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

sys_path = str(Path(__file__).parent.parent.parent / "src")


from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.gutexec import perf

GD = "extends Node\nfunc add(a, b):\n\tif a > b:\n\t\treturn a\n\treturn b\n"


def _leases_count() -> int:
    try:
        return len(os.listdir(os.path.join(perf.budget_root(), "leases")))
    except OSError:
        return 0


def _snap(avail: int) -> dict:
    return {"sampled_at": 1.0, "mem_total_mib": 16384,
            "mem_available_mib": avail, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 16}


# 恰容外层一笔快照：room = 6656 − 2048(保留) = 4608 → mutation_serial
# （1920+2688）恰容 1 份；此后任何其它入口的最小包（≥1920）都买不起
# ——嵌套获取若不自复用即排队超时（自饿的机器判据）。
_SNAP_ONE_LEASE = {"sampled_at": 1.0, "mem_total_mib": 16384,
                   "mem_available_mib": 6656, "cgroup_mem_max_mib": None,
                   "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                   "cores": 16}


class TestNestedAcquisitionReusesWindow:
    """同线程嵌套 gated 获取复用外层窗口（基点二次 ask/自饿 → RED）。"""

    def test_nested_measure_gate_reuses_window(self, monkeypatch,
                                               tmp_path):
        """外层窗口内 `measure_entry_gate`：零新增非 preview ask、零新
        租约、复用外层计划对象；退出后窗口与租约归零。"""
        plan_a = perf.ask({"entry": "map_update",
                           "units": {"gut_shard": 2, "gherkin_shard": 2},
                           "requested_jobs": 2, "timeout_s": 30,
                           "project_root": "/p"})
        asks = []
        real_ask = perf.ask

        def spy_ask(request, **kw):
            res = real_ask(request, **kw)
            if not (request or {}).get("preview"):
                asks.append((request or {}).get("entry"))
            return res

        monkeypatch.setattr(perf, "ask", spy_ask)
        with perf.hold(plan_a):
            outer_asks = len(asks)
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            plan_inner = perf.measure_entry_gate("/p", kwargs)
            delta = len(asks) - outer_asks
            leases_inside = _leases_count()
            window_inside = perf.thread_window_plan()
        assert delta == 0, \
            f"窗口内嵌套 gated 入口二次 ask（新增 {delta} 次，应 0）"
        assert plan_inner is plan_a, "内层未复用外层窗口计划"
        assert leases_inside == 1
        assert window_inside is plan_a
        assert perf.thread_window_plan() is None
        assert _leases_count() == 0

    def test_nested_entry_no_self_starve_under_full_budget(self,
                                                           monkeypatch,
                                                           tmp_path):
        """只容一笔的紧快照：窗口内嵌套 gated 获取（含消费方 hold）不
        排队、不超时、<3s 返回（基点自 ask 排队超时 → RED）。"""
        from godot_qa_toolkit.gutexec.perf import BudgetWaitTimeoutError
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_ONE_LEASE))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        plan_a = perf.ask({"entry": "mutation_serial",
                           "units": {"engine": 1},
                           "requested_jobs": 1, "timeout_s": 30,
                           "project_root": "/p"})
        assert plan_a["decision"] == "run", plan_a.get("effective")
        err = None
        import time as _time
        t0 = _time.monotonic()
        elapsed = 0.0
        with perf.hold(plan_a):
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            try:
                plan_inner = perf.measure_entry_gate("/p", kwargs)
                with perf.hold(plan_inner):
                    pass
            except BaseException as e:  # noqa: BLE001 — 观测自饿信号
                err = e
            elapsed = _time.monotonic() - t0
        assert err is None, \
            f"窗口内嵌套入口自饿排队: {type(err).__name__}: {err}"
        assert elapsed <= 3.0, f"嵌套获取耗时 {elapsed:.1f}s 超过 3s"

    def test_gate_inside_window_reuses_no_ask(self, monkeypatch, tmp_path):
        """外层窗口内 `cli_entry_gate`（嵌套 cli.main 形态）：复用窗口、
        零新增 ask、不留租约；退出后归零（基点 gate 自 ask 并泄漏
        租约 → RED）。"""
        import types
        args = types.SimpleNamespace(
            command="mutation", measure_command=None, gherkin_command=None,
            project_root="/p", timeout=60, jobs=1, dry_run=False)
        asks = []
        real_ask = perf.ask

        def spy_ask(request, **kw):
            res = real_ask(request, **kw)
            if not (request or {}).get("preview"):
                asks.append((request or {}).get("entry"))
            return res

        monkeypatch.setattr(perf, "ask", spy_ask)
        plan_x = perf.ask({"entry": "map_update",
                           "units": {"gut_shard": 2, "gherkin_shard": 2},
                           "requested_jobs": 2, "timeout_s": 30,
                           "project_root": "/p"})
        assert asks == ["map_update"]
        with perf.hold(plan_x):
            gated = perf.cli_entry_gate(args)
            mid = _leases_count()
        assert gated is None
        assert asks == ["map_update"], \
            f"窗口内 cli_entry_gate 新增 ask: {asks}"
        assert mid == 1, f"窗口内租约数应为入口 1 份: {mid}"
        assert perf.thread_window_plan() is None
        perf.release_entry_plan()
        assert _leases_count() == 0

    def test_nested_lease_scope_reuses_window(self, monkeypatch, tmp_path):
        """外层窗口内 `lease_scope`（dispatch 段同源薄入口）：复用同一
        Hold（同对象）且零新增 ask（基点二次 ask 并自饿 → RED）。"""
        from godot_qa_toolkit.gutexec.perf import BudgetWaitTimeoutError
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_ONE_LEASE))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        plan_a = perf.ask({"entry": "mutation_serial",
                           "units": {"engine": 1},
                           "requested_jobs": 1, "timeout_s": 30,
                           "project_root": "/p"})
        asks = []
        real_ask = perf.ask

        def spy_ask(request, **kw):
            res = real_ask(request, **kw)
            if not (request or {}).get("preview"):
                asks.append((request or {}).get("entry"))
            return res

        monkeypatch.setattr(perf, "ask", spy_ask)
        err = None
        hold_a = perf.hold(plan_a)
        with hold_a:
            hold_b = None
            try:
                with perf.lease_scope({"entry": "mutation_serial",
                                       "units": {"engine": 1},
                                       "requested_jobs": 1,
                                       "timeout_s": 30,
                                       "project_root": "/p"}) as (h, dry):
                    hold_b = h
                    assert dry is None
                    assert h is hold_a, "lease_scope 未复用外层 Hold 实例"
            except BaseException as e:  # noqa: BLE001 — 观测自饿信号
                err = e
        assert err is None, \
            f"窗口内 lease_scope 二次 ask 自饿: {type(err).__name__}: {err}"
        assert hold_b is hold_a, "lease_scope 未复用外层 Hold 实例"
        assert asks == [], f"窗口内 lease_scope 新增 ask: {asks}"
        assert _leases_count() == 0


class TestCliWindowHygiene:
    """CLI 全链契约钉与卫生负对照。

    `mutation --auto-prepare` 全链契约钉（紧快照 + 只容一笔）：断言
    「零预算短码失败原因 + 单 JSON 出口 + 退出归零」。注意基点即绿：
    无既有 attribution map 的夹具在 plan 选面前置处即具名终止（不达
    内层 map_update），基点的内层自饿由 Leader 探针
    `leader-cli-window-probe.py`（RED 0/5）与上方嵌套用例判定。"""

    def test_cli_full_chain_no_budget_failure(self, monkeypatch, tmp_path,
                                              capsys):
        gd = tmp_path / "proj" / "calc.gd"
        gd.parent.mkdir(parents=True, exist_ok=True)
        (gd.parent / "tests").mkdir(exist_ok=True)
        gd.write_text(GD)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_ONE_LEASE))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 2)
        rc = cli_mod.main(["mutation", str(gd),
                           "--project-root", str(gd.parent),
                           "--auto-prepare", "--jobs", "1"])
        out = capsys.readouterr()
        assert rc is not None
        doc = json.loads(out.out)
        assert isinstance(doc, dict)
        reason = (doc.get("failures") or [{}])[0].get("reason")
        assert reason not in ("budget_wait_timeout", "budget_unavailable"), \
            f"预算自饿超时泄漏为失败主因: {reason}"
        assert perf.thread_window_plan() is None
        assert _leases_count() == 0

    def test_handler_early_exit_leaks_none(self, monkeypatch, tmp_path,
                                           capsys):
        """入口门通过后业务 handler 早退（目标文件缺失）：finally 兜底
        退出门户 Hold → 租约/窗口归零（gate 持 Hold 后的泄漏回归钉）。"""
        proj = tmp_path / "proj"
        proj.mkdir()
        missing = tmp_path / "ghost.gd"
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_snap(16000)))
        perf.reset_snapshot_cache()
        rc = cli_mod.main(["mutation", str(missing),
                           "--project-root", str(proj),
                           "--auto-prepare", "--jobs", "1"])
        out = capsys.readouterr()
        assert rc == 1
        json.loads(out.out)
        assert perf.thread_window_plan() is None
        assert _leases_count() == 0

    def test_dry_run_zero_ledger_writes(self, monkeypatch, tmp_path,
                                        capsys):
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir")
        gd = tmp_path / "proj" / "calc.gd"
        gd.parent.mkdir(parents=True, exist_ok=True)
        gd.write_text(GD)
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        rc = cli_mod.main(["mutation", str(gd),
                           "--project-root", str(gd.parent),
                           "--dry-run", "--jobs", "8"])
        out = capsys.readouterr()
        assert rc in (0, 1)
        json.loads(out.out)
        assert not os.path.isdir(str(blocker / "perf")) or not os.listdir(
            str(blocker / "perf"))


def test_independent_entry_width_baseline(monkeypatch):
    """负对照（基点即过）：同水位独立 `measure_run` 入口按动态上限钳宽
    （avail=12000 → 2+2）——证明下组用例的钳制上界是「同水位独立入口
    动态上限」而非硬编码 1，外层窗口缺失时既有钳制路径不回退。"""
    monkeypatch.setattr(perf, "sample_snapshot",
                        lambda: dict(_snap_avail(12000)))
    perf.reset_snapshot_cache()
    kwargs = {"shard_width": 6, "gherkin_shards": 4,
              "arms_parallel": False, "timeout_s": 60}
    plan = perf.measure_entry_gate("/p", kwargs)
    assert plan["decision"] == "run"
    with perf.hold(plan):
        mem_fit, cpu_fit = perf.entry_cap_fits(_snap_avail(12000),
                                               "measure_run")
        cap = min(mem_fit, cpu_fit)
        assert kwargs["shard_width"] == min(6, cap)
        assert kwargs["gherkin_shards"] == min(4, cap)
    assert perf.thread_window_plan() is None
    assert _leases_count() == 0


def _snap_avail(avail: int, mem_total: int = 16384) -> dict:
    """紧水位快照（指定总量/avail、16 核空载）：mutation 默认恰容 1 个
    pool_worker（engine_slots=1），独立 measure_run 动态上限 2+2——内层
    复用外层计划时生效宽的两重上界同时可观测。"""
    return {"sampled_at": 1.0, "mem_total_mib": mem_total,
            "mem_available_mib": avail, "cgroup_mem_max_mib": None,
            "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
            "cores": 16}


class TestInnerWidthClampUnderForeignWindow:
    """SEE-1803 W（HIGH）：内层测量腿复用外层窗口计划（计划无本入口
    分片键）时，生效分片宽不得超过外层计划可同时供给的引擎数
    （`run.engine_slots`），且不得超过同水位独立入口的动态上限；窗口内
    分片腿一条一引擎、全部由本地 credit 供给，零 `EngineSlotDenied`。
    基点回退原始请求宽 6+4 → RED。"""

    def _gate_window(self, monkeypatch, avail=12000, jobs=None):
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_snap_avail(avail)))
        perf.reset_snapshot_cache()
        args = types.SimpleNamespace(
            command="mutation", measure_command=None, gherkin_command=None,
            project_root="/p", timeout=60, jobs=jobs, dry_run=False)
        gated = perf.cli_entry_gate(args)
        assert gated is None, f"入口门未放行: {gated}"
        return perf.entry_plan()

    @staticmethod
    def _supply_cap(outer_plan, entry, avail):
        slots = int(outer_plan["run"]["engine_slots"])
        mem_fit, cpu_fit = perf.entry_cap_fits(_snap_avail(avail), entry)
        return min(slots, mem_fit, cpu_fit)

    def test_measure_width_within_outer_supply_and_independent_cap(
            self, monkeypatch):
        """① 入口门窗口内 `measure_entry_gate` 生效宽 ≤ 外层
        engine_slots 且 ≤ 同水位独立入口动态上限（基点 6/4 → RED）。"""
        outer = self._gate_window(monkeypatch)
        try:
            assert outer is not None
            assert int(outer["run"]["engine_slots"]) == 1, outer["run"]
            cap = self._supply_cap(outer, "measure_run", 12000)
            asks = []
            real_ask = perf.ask

            def spy_ask(request, **kw):
                res = real_ask(request, **kw)
                if not (request or {}).get("preview"):
                    asks.append((request or {}).get("entry"))
                return res

            monkeypatch.setattr(perf, "ask", spy_ask)
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            plan_inner = perf.measure_entry_gate("/p", kwargs)
            assert plan_inner is outer, "内层未复用外层窗口计划"
            assert asks == [], f"窗口内新增 ask: {asks}"
            assert 1 <= kwargs["shard_width"] <= cap, \
                f"生效宽 {kwargs['shard_width']} 超过外层可供给上界 {cap}"
            assert 1 <= kwargs["gherkin_shards"] <= cap, \
                f"生效宽 {kwargs['gherkin_shards']} 超过外层可供给上界 {cap}"
        finally:
            perf.release_entry_plan()
        assert perf.thread_window_plan() is None
        assert _leases_count() == 0

    def test_map_refresh_width_within_outer_supply(self, monkeypatch,
                                                   tmp_path):
        """① 建图路径（`map_contract.refresh` 锁内生效宽披露，公开面桩
        法同 test_see1802_2b_rework 中 3 用例：status 两态 + load_map）：
        窗口内生效两臂宽 ≤ 外层可供给上界（基点 6/4 → RED）。"""
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.attrmap import map_source
        proj = tmp_path / "proj"
        (proj / ".qa-cache").mkdir(parents=True)
        (proj / ".qa-cache" / "attribution-map.json").write_text("{}")
        monkeypatch.setattr(map_source, "load_map",
                            lambda p: {"test_verdicts": {}, "arms": {}})
        from godot_qa_toolkit.attrmap import ledger_entry as le
        st_n = {"n": 0}

        def _fs(r, *a, **k):
            st_n["n"] += 1
            fresh = st_n["n"] > 2
            return {"present": True, "fresh": fresh, "factors": []}

        def _rl(r, files=None, timeout_s=None, renew_budget_s=None, **kw):
            return {"fresh": True, "already_fresh": True,
                    "parallelism": {"shard_width": kw.get("shard_width"),
                                    "shard_width_source": "window_clamped",
                                    "gherkin_shards": kw.get("gherkin_shards"),
                                    "gherkin_shards_source": "window_clamped"}}

        monkeypatch.setattr(le, "freshness_state", _fs)
        monkeypatch.setattr(le, "refresh_ledger", _rl)
        outer = self._gate_window(monkeypatch)
        try:
            assert outer is not None
            cap = self._supply_cap(outer, "map_update", 12000)
            outcome = map_contract.refresh(str(proj), [], timeout_s=60,
                                           shard_width=6, gherkin_shards=4)
            assert outcome.get("already_fresh") is True, outcome.get("fresh")
            assert outcome["parallelism"]["shard_width"] <= cap, \
                f"建图腿生效宽 {outcome['parallelism']['shard_width']} " \
                f"超过上界 {cap}"
            assert outcome["parallelism"]["gherkin_shards"] <= cap, \
                f"建图腿生效宽 {outcome['parallelism']['gherkin_shards']} " \
                f"超过上界 {cap}"
        finally:
            perf.release_entry_plan()
        assert perf.thread_window_plan() is None
        assert _leases_count() == 0

    def test_inner_shard_legs_all_local_credit_no_denial(self, monkeypatch):
        """② 窗口内分片腿一条一引擎、全部本地 credit 供给，零
        `EngineSlotDenied`（基点宽 6：1 授 5 拒 → RED）。水位 11000：
        `extra_engine` 补额余量恒 <2688（1656+u，u 上界 ~1GB），补额
        短等确定性不可批——基点拒配不依赖时序。"""
        outer = self._gate_window(monkeypatch, avail=11000)
        try:
            assert outer is not None
            monkeypatch.setitem(perf.POLICY, "extra_engine_wait_s", 0.5)
            kwargs = {"shard_width": 6, "gherkin_shards": 4,
                      "arms_parallel": False, "timeout_s": 60}
            perf.measure_entry_gate("/p", kwargs)
            width = int(kwargs["shard_width"])

            class _StubGate:
                def __init__(self, *a, **k):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            gate_cls = perf.engine_gate("cold", _StubGate)
            outcomes = []
            lock = threading.Lock()
            barrier = threading.Barrier(width)

            def leg():
                barrier.wait(timeout=30)
                try:
                    with gate_cls("/p"):
                        time.sleep(0.05)
                        res = "granted"
                except BaseException as e:  # noqa: BLE001 — 观测拒配信号
                    res = type(e).__name__
                with lock:
                    outcomes.append(res)

            threads = [threading.Thread(target=leg) for _ in range(width)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
            granted = sum(1 for r in outcomes if r == "granted")
            denied = sum(1 for r in outcomes if r == "EngineSlotDenied")
            assert denied == 0, \
                f"{denied}/{width} 条分片腿被 EngineSlotDenied（应 0）: " \
                f"{outcomes}"
            assert granted == width, \
                f"授 {granted}/{width}（应全授）: {outcomes}"
        finally:
            perf.release_entry_plan()
        assert _leases_count() == 0


class TestNestedCliMainPairing:
    """SEE-1803 H6（MEDIUM）：嵌套 `cli.main`（同线程已有入口门窗口）
    只复用不叠加登记，内层退出只清复用标记——外层窗口、租约与登记保持
    到外层自己退出。基点内层 finally 弹到外层登记并提前关窗 → RED。"""

    def test_nested_cli_main_keeps_outer_window_and_lease(
            self, monkeypatch, tmp_path, capsys):
        proj = tmp_path / "proj"
        (proj / "tests").mkdir(parents=True)
        (proj / "calc.gd").write_text(GD)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_snap_avail(12000)))
        perf.reset_snapshot_cache()
        args = types.SimpleNamespace(
            command="mutation", measure_command=None, gherkin_command=None,
            project_root=str(proj), timeout=60, jobs=1, dry_run=False)
        gated = perf.cli_entry_gate(args)
        assert gated is None, f"入口门未放行: {gated}"
        outer = perf.entry_plan()
        assert outer is not None
        asks = []
        real_ask = perf.ask

        def spy_ask(request, **kw):
            res = real_ask(request, **kw)
            if not (request or {}).get("preview"):
                asks.append((request or {}).get("entry"))
            return res

        monkeypatch.setattr(perf, "ask", spy_ask)
        buf_out, buf_err = io.StringIO(), io.StringIO()
        rc_inner = None
        with redirect_stdout(buf_out), redirect_stderr(buf_err):
            try:
                rc_inner = cli_mod.main(["gherkin", "compile",
                                         "--project-root", str(proj)])
            except BaseException as e:  # noqa: BLE001 — 观测配对缺陷信号
                rc_inner = f"exc:{type(e).__name__}"
        assert rc_inner is not None
        assert asks == [], f"嵌套 cli.main 新增非 preview ask: {asks}"
        assert perf.thread_window_plan() is outer, \
            "内层 cli.main 返回后外层窗口被提前关闭"
        assert perf.entry_plan() is outer, \
            "内层 cli.main 返回后外层入口登记被提前弹出"
        assert _leases_count() == 1, \
            f"内层 cli.main 返回后外层租约被提前释放: {_leases_count()}"
        capsys.readouterr()
        perf.release_entry_plan()
        assert _leases_count() == 0
        assert perf.thread_window_plan() is None
        assert perf.entry_plan() is None


def test_mutation_budget_unavailable_subprocess_contract(tmp_path):
    """子进程契约钉（负对照：基点即过——Unavailable 由入口门兜底；
    防 CLI 链回归）。隔离预算根指向普通文件下子路径 → rc=1、stdout
    单 JSON、reason=budget_unavailable、stderr 无 Traceback。"""
    import subprocess
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir")
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    gd = tmp_path / "calc.gd"
    gd.write_text(GD)
    env = dict(os.environ)
    env["GQT_PERF_BUDGET_DIR"] = str(blocker / "perf")
    env["GQT_AUTO_IMPORT"] = "0"
    env["PYTHONPATH"] = str(Path(__file__).parent.parent.parent / "src")
    p = subprocess.run(
        [sys.executable, "-B", "-m", "godot_qa_toolkit.cli", "mutation",
         str(gd), "--project-root", str(proj),
         "--auto-prepare", "--jobs", "1"],
        env=env, capture_output=True, text=True, timeout=120)
    assert p.returncode == 1
    doc = json.loads(p.stdout)
    assert doc["failures"][0]["reason"] == "budget_unavailable"
    assert "Traceback" not in p.stderr
