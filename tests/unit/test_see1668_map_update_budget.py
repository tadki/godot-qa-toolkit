"""SEE-1668 §SPEC-003（R-BUG-8）：`measure map-update --timeout` 覆盖全程。

R-027b 起点（42cc467 真机）：图过期副本 `--timeout 1`，gut shard 段之后
lazy-baseline / 重建段无界，111s 无输出、120s 外杀无 JSON（exit 124）。
本 head 上 `--timeout` 已传到每次引擎拉起，仍无界的是：没有全程预算
（腿数 × 单腿超时）、等锁没有上限、导入引导固定 300 秒且与本旗标无关。

判据：全程墙钟预算由 `--timeout` 推导（腿槽数放大 + margin）；到期不再
拉起新腿并终止在途腿；以单个 ok=false JSON 收场，带具名超时原因、预算
与已耗时，exit 1，旧图字节不变；等锁同受该预算约束；图新鲜时
`--timeout 1` 仍 exit 0 / mode=fresh（R-027 对照）。

自包含：快车道（引擎拉起原语打桩、锁竞争用线程，零真机依赖）。
"""

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import pytest

from godot_qa_toolkit.gutexec import engine as engine_mod
from godot_qa_toolkit.gutexec.engine import (
    EngineBudgetExceeded,
    clear_renewal_budget,
    run_godot,
    set_renewal_budget,
    spawn_godot,
)


@pytest.fixture(autouse=True)
def _no_budget_leak():
    """每个用例结束清预算登记（测试自包含：不依赖其他用例复位）。"""
    clear_renewal_budget()
    yield
    clear_renewal_budget()


class _FakeCompleted:
    returncode = 0
    stdout = ""
    stderr = ""


class TestBudgetPrimitives:
    def test_exhausted_budget_refuses_new_spawn(self, monkeypatch):
        """到期不再拉起新腿：预算耗尽后 spawn_godot 在拉起前具名拒绝。"""
        set_renewal_budget(time.monotonic() - 1.0, budget_s=19.0)

        def must_not_spawn(*a, **k):
            raise AssertionError("预算耗尽后不得拉起引擎进程")

        monkeypatch.setattr(engine_mod.subprocess, "run", must_not_spawn)
        with pytest.raises(EngineBudgetExceeded) as exc:
            spawn_godot(["godot", "--headless"], capture_output=True,
                        text=True, timeout=10)
        assert exc.value.budget_s == pytest.approx(19.0)
        assert exc.value.elapsed_s > 19.0
        assert "budget" in str(exc.value)

    def test_inflight_leg_capped_at_remaining(self, monkeypatch):
        """终止在途腿：单腿 timeout 收口到剩余预算。"""
        set_renewal_budget(time.monotonic() + 0.5, budget_s=19.0)
        seen = {}

        def fake_run(argv, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            return _FakeCompleted()

        monkeypatch.setattr(engine_mod.subprocess, "run", fake_run)
        r = run_godot(["godot", "--version"], timeout=100.0)
        assert r.returncode == 0
        assert seen["timeout"] <= 0.5 + 0.1

    def test_without_budget_spawns_unchanged(self, monkeypatch):
        """未登记全程预算的命令（mutation / measure / gherkin 等）：
        timeout 原样透传，零变化。"""
        seen = {}

        def fake_run(argv, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            return _FakeCompleted()

        monkeypatch.setattr(engine_mod.subprocess, "run", fake_run)
        run_godot(["godot", "--version"], timeout=123.0)
        assert seen["timeout"] == 123.0


def _tmp_project(tmp_path) -> str:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n")
    return str(root)


class TestBudgetThreadVisibility:
    def test_budget_visible_from_worker_threads(self, monkeypatch):
        """线程池提交点逐任务复制上下文（LP-1）：bind_copied_context 在
        提交线程捕获预算窗，闭包在 worker 线程执行时先拒后收咬合（测量
        臂分片扇出与双臂并行、gutrun 分片池同此路径）。"""
        def must_not_spawn(*a, **k):
            raise AssertionError("预算耗尽后线程内不得拉起引擎进程")

        monkeypatch.setattr(engine_mod.subprocess, "run", must_not_spawn)
        set_renewal_budget(time.monotonic() - 1.0, budget_s=19.0)
        raised = []
        # 提交线程绑定（此刻复制上下文——预算窗已登记）
        task = engine_mod.bind_copied_context(
            spawn_godot, ["godot", "--headless"], timeout=10)

        def worker():
            try:
                task()
            except EngineBudgetExceeded as e:
                raised.append(e)

        t = threading.Thread(target=worker)
        t.start()
        t.join(5.0)
        assert raised, "线程内必须同样收到具名预算拒绝"
        assert raised[0].budget_s == pytest.approx(19.0)


class TestBudgetNesting:
    def test_nested_registration_restores_by_token(self):
        """LP-1：嵌套登记按令牌还原——内层复位后外层登记仍生效，互不
        覆盖（refresh 进入登记、finally 还原的机制判据）。"""
        outer = set_renewal_budget(time.monotonic() + 100.0, budget_s=100.0)
        inner = set_renewal_budget(time.monotonic() - 1.0, budget_s=19.0)
        clear_renewal_budget(inner)
        remaining = engine_mod.renewal_budget_remaining()
        assert remaining is not None and remaining > 90.0  # 外层重新生效
        assert engine_mod.renewal_budget_total() == pytest.approx(100.0)
        clear_renewal_budget(outer)
        assert engine_mod.renewal_budget_remaining() is None

    def test_copied_context_tasks_isolated_from_caller(self):
        """LP-1：逐任务 copy_context（提交线程绑定）——任务在复制上下文
        内的改动不得泄漏回提交线程；提交线程的登记对每个任务都可见
        （不共用 context 对象的判据）。"""
        set_renewal_budget(time.monotonic() + 50.0, budget_s=50.0)
        seen = {}
        task = engine_mod.bind_copied_context(_isolated_probe, seen)
        t = threading.Thread(target=task)
        t.start()
        t.join(5.0)
        assert seen["remaining"] is not None  # 登记对任务可见
        assert seen["after_clear"] is None  # 任务内清空生效
        assert engine_mod.renewal_budget_remaining() is not None  # 不泄漏回提交线程
        clear_renewal_budget()


def _isolated_probe(seen):
    seen["remaining"] = engine_mod.renewal_budget_remaining()
    # 任务内显式清空（只作用于本任务复制出的上下文）
    clear_renewal_budget(None)
    seen["after_clear"] = engine_mod.renewal_budget_remaining()


class TestBudgetDerivation:
    def test_formula_scales_leg_slots_plus_margin(self):
        """全程预算 = timeout × 腿槽数 + margin（不把单腿超时当全程）。"""
        from godot_qa_toolkit.mutation.map_contract import (
            RENEWAL_BUDGET_LEG_SLOTS, RENEWAL_BUDGET_MARGIN_S,
            renewal_budget_s)

        assert renewal_budget_s(180) == \
            180 * RENEWAL_BUDGET_LEG_SLOTS + RENEWAL_BUDGET_MARGIN_S

    def test_timeout_1_fits_within_timeout_plus_60_window(self):
        """R-027b 判据窗口：--timeout 1 的全程预算落在 1+60s 内。"""
        from godot_qa_toolkit.mutation.map_contract import renewal_budget_s

        assert renewal_budget_s(1) <= 61.0


class TestLockBoundedWait:
    def test_lock_wait_bounded_by_budget(self, tmp_path):
        """等锁同受该预算约束：锁被占且预算耗尽 → 具名 EngineBudgetExceeded。"""
        from godot_qa_toolkit.mutation.truth_select import _refresh_lock

        lock_path = str(tmp_path / "attribution-map.json")
        lock_file = lock_path + ".lock"
        holder = open(lock_file, "a+")
        import fcntl

        fcntl.flock(holder.fileno(), fcntl.LOCK_EX)
        release = threading.Event()

        def keep_locked():
            release.wait(5.0)
            fcntl.flock(holder.fileno(), fcntl.LOCK_UN)

        t = threading.Thread(target=keep_locked, daemon=True)
        t.start()
        try:
            t0 = time.monotonic()
            with pytest.raises(EngineBudgetExceeded) as exc:
                with _refresh_lock(lock_path, deadline_s=t0 + 0.2,
                                   budget_s=10.0):
                    pass
            elapsed = time.monotonic() - t0
            assert elapsed < 5.0  # 有界，不再无限等
            assert "lock" in str(exc.value).lower()
            assert exc.value.budget_s == pytest.approx(10.0)
        finally:
            release.set()
            t.join(2.0)
            holder.close()

    def test_free_lock_with_future_deadline_acquires(self, tmp_path):
        """锁空闲 + 预算未耗尽：照常获取（边界不误伤）。"""
        from godot_qa_toolkit.mutation.truth_select import _refresh_lock

        lock_path = str(tmp_path / "attribution-map.json")
        with _refresh_lock(lock_path, deadline_s=time.monotonic() + 5.0,
                           budget_s=100.0):
            pass  # 正常进入临界区

    def test_blocking_default_unchanged(self, tmp_path):
        """未传 deadline：阻塞 flock 既有语义不变。"""
        from godot_qa_toolkit.mutation.truth_select import _refresh_lock

        lock_path = str(tmp_path / "attribution-map.json")
        with _refresh_lock(lock_path):
            pass


class TestRefreshDeadlineWindow:
    def test_refresh_sets_and_clears_budget_window(self, tmp_path,
                                                   monkeypatch):
        """refresh 在 deadline 窗内登记全程预算，退出后清除——只有
        map-update 的 refresh 窗内引擎拉起受预算约束。"""
        from godot_qa_toolkit.mutation import map_contract as mc

        root = _tmp_project(tmp_path)
        seen = {}

        def fake_locked(r, files, timeout_s):
            from godot_qa_toolkit.gutexec.engine import (
                renewal_budget_remaining)

            seen["remaining"] = renewal_budget_remaining()
            return {"fresh": True, "already_fresh": True,
                    "view": SimpleNamespace(doc={}, map_path="")}

        monkeypatch.setattr(mc, "_refresh_locked", fake_locked)
        deadline = time.monotonic() + 30.0
        mc.refresh(root, [], timeout_s=10, deadline_s=deadline, budget_s=30.0)
        assert seen["remaining"] is not None and seen["remaining"] > 0
        # 窗外已清除
        from godot_qa_toolkit.gutexec.engine import renewal_budget_remaining
        assert renewal_budget_remaining() is None

    def test_budget_exceeded_passes_through_refresh_unwrapped(self, tmp_path,
                                                              monkeypatch):
        """腿中预算耗尽：EngineBudgetExceeded 直通 refresh（不被续新管线
        包成 MapContractError），CLI 层转具名超时信封。"""
        from godot_qa_toolkit.mutation import map_contract as mc

        root = _tmp_project(tmp_path)

        def boom(r, files, timeout_s):
            raise EngineBudgetExceeded("budget exhausted mid-renewal",
                                       budget_s=19.0, elapsed_s=19.1)

        monkeypatch.setattr(mc, "_refresh_locked", boom)
        with pytest.raises(EngineBudgetExceeded):
            mc.refresh(root, [], timeout_s=10, deadline_s=time.monotonic(),
                       budget_s=19.0)


class TestCmdNamedTimeoutEnvelope:
    def _cmd(self, tmp_path, monkeypatch, raise_exc):
        """驱动 cmd_measure_map_update：refresh 打桩抛预算异常。"""
        from godot_qa_toolkit import cli
        from godot_qa_toolkit.mutation import map_contract as mc

        root = _tmp_project(tmp_path)

        def boom(*a, **k):
            raise raise_exc

        monkeypatch.setattr(mc, "refresh", boom)
        monkeypatch.setattr(mc, "status",
                            lambda r, files: {"would_refresh": "create"})
        emitted = {}

        def fake_emit(result):
            emitted.update(result)
            return 0 if result.get("ok") else 1

        monkeypatch.setattr(cli, "_emit", fake_emit)
        args = cli.build_parser().parse_args(
            ["measure", "map-update", "--project-root", root,
             "--timeout", "1"])
        rc = cli.cmd_measure_map_update(args)
        return rc, emitted

    def test_named_timeout_json_with_budget_and_elapsed(self, tmp_path,
                                                        monkeypatch):
        """单个 ok=false JSON：具名超时原因 + 预算 + 已耗时，exit 1。"""
        rc, emitted = self._cmd(
            tmp_path, monkeypatch,
            EngineBudgetExceeded(
                "map renewal budget exhausted before launching a new "
                "engine leg; whole-process budget 19s, elapsed 19.2s",
                budget_s=19.0, elapsed_s=19.2))
        assert rc == 1
        assert emitted["ok"] is False
        s = emitted["summary"]
        assert s["error"] == "map_update_budget_exceeded"
        assert "budget exhausted" in s["reason"]
        assert s["timeout_budget_s"] == pytest.approx(19.0)
        assert s["elapsed_s"] == pytest.approx(19.2)

    def test_non_budget_failure_keeps_existing_envelope(self, tmp_path,
                                                        monkeypatch):
        """既有 MapContractError 形态不变（对照：只有预算耗尽走新信封）。"""
        from godot_qa_toolkit.mutation.map_contract import MapContractError

        rc, emitted = self._cmd(
            tmp_path, monkeypatch,
            MapContractError("renewal pipeline failed (X): boom"))
        assert rc == 1
        s = emitted["summary"]
        assert s["error"].startswith("renewal pipeline failed")
        assert "timeout_budget_s" not in s
