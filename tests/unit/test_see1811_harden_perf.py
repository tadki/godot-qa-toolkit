"""SEE-1811 Harden 必带项 E + D：行为级判别用例（只用公开缝）。

- E1：`Hold.pool` 消费调用期传入的工厂（替身/真池两路），并把宽度
  钳在计划 ceiling 内；`perf.budgeted_pool_factory` 对真 `ProcessPool
  Executor` 子类注入 worker initializer、对替身只传 `max_workers`。
- E2：建图腿 `map_build.ensure_map` 复用外层窗口计划时按 plan 供给
  上限钳生效分片宽（真 public 入口，捕获 `measure_map_doc` 收到的
  `shard_width` / `gherkin_shards`）。
- E3：`perf.clamp_shards` / `perf.measure_entry_gate` 关键位点（计划
  分片键存在/缺失 + entry 上限 / 窗口复用 + arms_parallel 退串行）。
- D：命令作用域门槛（`note_command_perf_block` 无 scope 不登记）与
  `conftest` 用例级复位隔离（上一用例遗留的 scope/块不得进入下一用例）。
"""

from __future__ import annotations

import concurrent.futures
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.attrmap import map_build
from godot_qa_toolkit.attrmap import map_generate
from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
from godot_qa_toolkit.measurement import recipe as recipe_mod
from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit import projectroot
from godot_qa_toolkit.gutexec import perf


TINY_SNAP = {"sampled_at": 1.0, "mem_total_mib": 19611,
             "mem_available_mib": 9000, "cgroup_mem_max_mib": None,
             "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
             "cores": 16}

ABUNDANT_SNAP = {"sampled_at": 1.0, "mem_total_mib": 262144,
                 "mem_available_mib": 240000, "cgroup_mem_max_mib": None,
                 "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                 "cores": 16}


class _FakePool:
    """最小池替身：记录 max_workers，同步完成 submit。"""

    def __init__(self, max_workers=None):
        self.max_workers = max_workers
        self.submitted = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def submit(self, fn, item):
        self.submitted.append(item)
        fut = concurrent.futures.Future()
        fut.set_result(fn(item))
        return fut


class TestSee1811HardenPoolSeam:
    """E1：池工厂缝的行为断言（替身工厂被实际消费 + 宽度钳在 ceiling 内；
    真 ProcessPoolExecutor 子类拿 initializer；替身只收 max_workers）。"""

    def test_hold_pool_consumes_factory_and_clamps_width(
            self, tmp_path, monkeypatch):
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 2},
                         "requested_jobs": 2, "timeout_s": 60,
                         "preview": True, "snapshot": dict(ABUNDANT_SNAP)})
        assert plan["decision"] == "run", plan
        seen = {}

        def _factory(max_workers=None):
            seen["max_workers"] = max_workers
            return _FakePool(max_workers=max_workers)

        with perf.hold(plan) as h:
            pool = h.pool(_factory)
            # 默认取计划 ceiling（2 片）；显式收紧不得放大
            assert seen["max_workers"] == 2, seen
            assert isinstance(pool, _FakePool)
            small = h.pool(_factory, max_workers=1)
            assert small.max_workers == 1
            big = h.pool(_factory, max_workers=99)
            assert big.max_workers == 2
            assert pool.submitted == []
        assert seen["max_workers"] == 2

    def test_hold_pool_real_subclass_gets_worker_initializer(
            self, tmp_path, monkeypatch):
        """真池类走 budgeted_pool_factory：initializer/initargs 注入。
        用 ProcessPoolExecutor 子类拦截构造，不实际拉起进程。"""
        captured = {}

        class _SyntheticRealPool(concurrent.futures.ProcessPoolExecutor):
            def __init__(self, max_workers=None, initializer=None,
                         initargs=()):
                captured.update({"max_workers": max_workers,
                                 "initializer": initializer,
                                 "initargs": initargs})

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        plan = perf.ask({"entry": "gut_run", "units": {"shard": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "preview": True, "snapshot": dict(ABUNDANT_SNAP)})
        with perf.hold(plan) as h:
            h.pool(_SyntheticRealPool)
        assert captured["max_workers"] == 1
        assert captured["initializer"] is not None
        assert callable(captured["initializer"])
        assert len(captured["initargs"]) == 3
        assert captured["initargs"][2] == int(
            plan["run"]["process"]["oom_score_adj"])


class TestSee1811HardenMapBuildWidth:
    """E2：建图腿 `map_build.ensure_map` 生效宽专属单测。"""

    @staticmethod
    def _project(tmp_path):
        proj = tmp_path / "proj"
        (proj / "src").mkdir(parents=True)
        gd = proj / "src" / "a.gd"
        gd.write_text("extends RefCounted\n", encoding="utf-8")
        return proj, gd

    @staticmethod
    def _install_recording_generate(monkeypatch):
        seen = []

        def _fake_recipe(root):
            return {"recipe_version": "measurement-suite/3"}, None

        def _fake_measure(root, targets, recipe, **kw):
            seen.append({"root": root, "targets": list(targets),
                         "shard_width": kw.get("shard_width"),
                         "gherkin_shards": kw.get("gherkin_shards")})
            raise RuntimeError("stop-after-capture")

        monkeypatch.setattr(recipe_mod, "build_recipe", _fake_recipe)
        monkeypatch.setattr(projectroot, "ensure_import_cache",
                            lambda root: None)
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            _fake_measure)
        return seen

    def test_window_reuse_clamps_effective_width(self, tmp_path, monkeypatch):
        """外层窗口计划（gherkin_run，engine_slots=1、无分片键）→ 建图腿
        生效宽按 `min(engine_slots, 同水位独立上限)` 钳到 1，不回退请求宽 6/4。"""
        proj, gd = self._project(tmp_path)
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        seen = self._install_recording_generate(monkeypatch)
        outer = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                          "requested_jobs": 1, "timeout_s": 60,
                          "snapshot": dict(ABUNDANT_SNAP)})
        assert outer["run"]["engine_slots"] == 1, outer["run"]
        with perf.hold(outer):
            with pytest.raises(MutationSelectionError):
                map_build.ensure_map(
                    str(proj), [str(gd)], timeout_s=60, force=True,
                    shard_width=6, gherkin_shards=4)
        assert seen, "measure_map_doc 未被建图腿调用"
        assert seen[0]["shard_width"] == 1, seen[0]
        assert seen[0]["gherkin_shards"] == 1, seen[0]

    def test_own_plan_keeps_requested_width(self, tmp_path, monkeypatch):
        """无外层窗口：自问 map_update 计划，充足快照下生效宽 = 6/4。"""
        proj, gd = self._project(tmp_path)
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        seen = self._install_recording_generate(monkeypatch)
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(ABUNDANT_SNAP))
        perf.reset_snapshot_cache()
        with pytest.raises(MutationSelectionError):
            map_build.ensure_map(
                str(proj), [str(gd)], timeout_s=60, force=True,
                shard_width=6, gherkin_shards=4)
        assert seen, "measure_map_doc 未被建图腿调用"
        assert seen[0]["shard_width"] == 6, seen[0]
        assert seen[0]["gherkin_shards"] == 4, seen[0]
        perf.reset_snapshot_cache()


class TestSee1811HardenShardClampSites:
    """E3：`clamp_shards` / 计划供给上限 / `measure_entry_gate` 公开入口。"""

    def test_clamp_shards_with_plan_key(self):
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 6},
                         "requested_jobs": 6, "timeout_s": 60,
                         "preview": True, "snapshot": dict(ABUNDANT_SNAP)})
        assert plan["run"]["shards"] == {"shard": 6}, plan["run"]
        assert perf.clamp_shards(plan, "shard", 9) == 6
        assert perf.clamp_shards(plan, "shard", 3) == 3
        assert perf.clamp_shards(plan, "shard", 0) == 1

    def test_clamp_shards_missing_key_uses_supply_cap_when_entry(self):
        plan = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "preview": True, "snapshot": dict(ABUNDANT_SNAP)})
        assert plan["run"]["shards"] is None, plan["run"]
        # 无 entry：缺键直通请求宽
        assert perf.clamp_shards(plan, "gut_shard", 5) == 5
        # 有 entry：按外层引擎槽 1 钳到 1
        assert perf.clamp_shards(plan, "gut_shard", 5,
                                 entry="map_update") == 1

    def test_supply_cap_bounded_by_water_level(self):
        """外层计划 engine_slots 大但遥测水位紧：同水位独立上限参与取小。"""
        plan = {"run": {"engine_slots": 8},
                "telemetry": {"sampled_at": 1.0, "mem_total_mib": 19611,
                              "mem_available_mib": 9000,
                              "cgroup_mem_max_mib": None,
                              "cgroup_headroom_mib": None,
                              "load1": 0.0, "load5": 0.0, "cores": 16}}
        mem_fit, cpu_fit = perf.entry_cap_fits(TINY_SNAP, "map_update")
        assert mem_fit == 1 and cpu_fit == 6, (mem_fit, cpu_fit)
        assert perf.clamp_shards(plan, "gut_shard", 6,
                                 entry="map_update") == 1
        # engine_slots 更小则取 engine_slots
        plan["run"]["engine_slots"] = 1
        assert perf.clamp_shards(plan, "gut_shard", 6,
                                 entry="map_update") == 1
        # 水位充足时由 engine_slots 封顶
        plan["telemetry"].update(ABUNDANT_SNAP)
        plan["run"]["engine_slots"] = 4
        assert perf.clamp_shards(plan, "gut_shard", 6,
                                 entry="map_update") == 4

    def test_measure_entry_gate_window_reuse_serializes_arms(
            self, tmp_path, monkeypatch):
        outer = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                          "requested_jobs": 1, "timeout_s": 60,
                          "snapshot": dict(ABUNDANT_SNAP)})
        kwargs = {"shard_width": 6, "gherkin_shards": 4,
                  "arms_parallel": True, "timeout_s": 60}
        with perf.hold(outer):
            plan = perf.measure_entry_gate(str(tmp_path), kwargs)
        assert plan is outer
        assert kwargs["shard_width"] == 1, kwargs
        assert kwargs["gherkin_shards"] == 1, kwargs
        assert kwargs["arms_parallel"] is False, kwargs

    def test_measure_entry_gate_own_plan_parallel_when_fits(
            self, tmp_path, monkeypatch):
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(ABUNDANT_SNAP))
        perf.reset_snapshot_cache()
        kwargs = {"shard_width": 2, "gherkin_shards": 2,
                  "arms_parallel": True, "timeout_s": 60}
        plan = perf.measure_entry_gate(str(tmp_path), kwargs)
        assert plan["entry"] == "measure_run", plan
        assert plan["run"]["arms_parallel"] is True, plan["run"]
        assert kwargs["shard_width"] == 2 and kwargs["gherkin_shards"] == 2
        assert kwargs["arms_parallel"] is True
        perf.reset_snapshot_cache()


class TestSee1811HardenEngineGateCleanup:
    """引擎门进入失败（内闸抛错）→ credit/补额对称释放、异常具名外抛
    （零孤儿额度）。"""

    def test_inner_gate_failure_releases_credit(self, tmp_path,
                                                 monkeypatch):
        plan = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "snapshot": dict(ABUNDANT_SNAP)})

        class _BoomGate:
            def __init__(self, root, **kwargs):
                pass

            def __enter__(self):
                raise RuntimeError("inner gate down")

            def __exit__(self, *exc):
                return False

        with perf.hold(plan):
            gate = perf.engine_gate("cold", _BoomGate)(str(tmp_path))
            with pytest.raises(RuntimeError):
                gate.__enter__()
        # 释放后可再次正常进入（credit 未泄漏成负/残留导致自饿）
        with perf.hold(plan) as h:
            assert h.engine("import") is not None


class TestSee1811HardenScopeGate:
    """D：命令作用域门槛（`note_command_perf_block` 无 scope 不登记；
    scope 开启时登记并清遗留；关闭后槽清空）。"""

    BLOCK = {"schema": "gqt-perf-plan/1", "plan": {}, "actual": {}}

    def test_note_block_requires_command_scope(self):
        assert perf.command_scope_open() is False
        assert perf.command_perf_block() is None
        perf.note_command_perf_block(self.BLOCK)
        assert perf.command_perf_block() is None, (
            "无命令作用域的库直调登记不得进入全局槽")
        perf.open_command_scope()
        try:
            assert perf.command_perf_block() is None
            perf.note_command_perf_block(self.BLOCK)
            assert perf.command_perf_block() == self.BLOCK
            # 重开作用域清遗留登记
            perf.open_command_scope()
            assert perf.command_perf_block() is None
        finally:
            perf.close_command_scope()
        assert perf.command_scope_open() is False
        assert perf.command_perf_block() is None


class TestSee1811HardenConftestReset:
    """D：conftest 用例级复位判别力（刻意留下一份脏 scope/块，下一用例
    必须在开始前被复位清干净；去掉 conftest 复位即红）。"""

    def test_a_leave_dirty_scope_for_next_case(self):
        perf.open_command_scope()
        perf.note_command_perf_block({"schema": "gqt-perf-plan/1",
                                      "plan": {"entry": "dirty"},
                                      "actual": {}})
        # 有意不清理：由 conftest `_perf_budget_isolated` 夹具隔离

    def test_b_next_case_starts_clean(self):
        assert perf.command_scope_open() is False, (
            "上一用例遗留的命令作用域未被 conftest 复位")
        assert perf.command_perf_block() is None, (
            "上一用例遗留的命令级披露块未被 conftest 复位")
