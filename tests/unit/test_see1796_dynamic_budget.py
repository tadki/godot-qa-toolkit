"""SEE-1796 §SPEC-007/018/019：动态预算纯函数与探针单测。

机器读数全部注入（参数注入快照 / 假 reader / 注入时钟），CI 任意机器
一致；数值演算与独立脚本按同一公式复算一致（实施计划 §4.3 表）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import perf

MEMINFO_FULL = """MemTotal:       16384000 kB
MemFree:         1000000 kB
MemAvailable:    16384000 kB
Buffers:          100000 kB
Cached:           200000 kB
SwapTotal:             0 kB
"""

MEMINFO_NO_AVAIL = """MemTotal:       16384000 kB
MemFree:         1000000 kB
Buffers:          100000 kB
Cached:           200000 kB
"""


class TestMeminfoParsing:
    def test_memavailable_path(self):
        out = perf.parse_meminfo_mib(MEMINFO_FULL)
        assert out["mem_total_mib"] == 16000
        assert out["mem_available_mib"] == 16000
        assert out["mem_available_source"] == "memavailable"

    def test_missing_memavailable_falls_back(self):
        out = perf.parse_meminfo_mib(MEMINFO_NO_AVAIL)
        assert out["mem_total_mib"] == 16000
        assert out["mem_available_mib"] == (1000000 + 100000 + 200000) // 1024
        assert out["mem_available_source"] == "derived_fallback"

    def test_kib_to_mib_floor(self):
        out = perf.parse_meminfo_mib("MemTotal: 20082180 kB\n"
                                     "MemAvailable: 12697280 kB\n")
        assert out["mem_total_mib"] == 20082180 // 1024
        assert out["mem_available_mib"] == 12697280 // 1024


class TestCgroupChain:
    @staticmethod
    def _fake_reader(files):
        def read(path):
            return files.get(path)
        return read

    def test_no_finite_limits_returns_nones(self):
        root = "/sys/fs/cgroup"
        files = {root + "/system.slice/x/memory.max": "max",
                 root + "/system.slice/x/memory.current": "100"}
        out = perf.cgroup_chain_memory("/system.slice/x", root,
                                       self._fake_reader(files))
        assert out["cgroup_mem_max_mib"] is None
        assert out["cgroup_headroom_mib"] is None

    def test_nested_takes_min_headroom(self):
        # 复核 H1：cgroup 文件单位是**字节** → MiB = bytes // 1048576
        root = "/sys/fs/cgroup"
        files = {
            root + "/a/memory.max": str(16 * 1024 * 1024 * 1024),
            root + "/a/memory.current": str(8 * 1024 * 1024 * 1024),
            root + "/a/b/memory.max": str(4 * 1024 * 1024 * 1024),
            root + "/a/b/memory.current": str(1 * 1024 * 1024 * 1024),
        }
        out = perf.cgroup_chain_memory("/a/b", root, self._fake_reader(files))
        assert out["cgroup_mem_max_mib"] == 4096
        assert out["cgroup_headroom_mib"] == 3072

    def test_memory_high_is_included(self):
        root = "/sys/fs/cgroup"
        files = {
            root + "/a/memory.max": "max",
            root + "/a/memory.high": str(8 * 1024 * 1024 * 1024),
            root + "/a/memory.current": str(2 * 1024 * 1024 * 1024),
        }
        out = perf.cgroup_chain_memory("/a", root, self._fake_reader(files))
        assert out["cgroup_mem_max_mib"] is None
        assert out["cgroup_headroom_mib"] == 6144

    def test_cgroup_limits_plan_h1(self):
        """复核 H1 端到端：真实字节值 cgroup 限额必须约束计划（64GB 宿主
        上 4GiB 限额/2GiB 已用 → 变异 0 包，而不是按 1024 倍误算放行）。"""
        snap = dict(FIXED, mem_total_mib=65536, mem_available_mib=60000,
                    cgroup_mem_max_mib=4096, cgroup_headroom_mib=2048)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        # headroom 2048 → room = min(65536, 2048) - 2048 = 0 → 0 包
        assert plan["decision"] == "fail"
        assert plan["effective"]["reason"] == "memory_budget"

    def test_root_without_memory_max_file(self):
        root = "/sys/fs/cgroup"
        files = {}
        out = perf.cgroup_chain_memory("", root, self._fake_reader(files))
        assert out["cgroup_mem_max_mib"] is None
        assert out["cgroup_headroom_mib"] is None

    def test_unreadable_current_skips_level(self):
        root = "/sys/fs/cgroup"
        files = {root + "/a/memory.max": "4194304"}
        out = perf.cgroup_chain_memory("/a", root, self._fake_reader(files))
        assert out["cgroup_mem_max_mib"] is None
        assert out["cgroup_headroom_mib"] is None


class TestEffectiveCores:
    def test_plain_max_quota_ignored(self):
        assert perf.effective_cores(16, 16, "max 100000") == 16

    def test_quota_floor(self):
        assert perf.effective_cores(16, 16, "200000 100000") == 2

    def test_affinity_narrows(self):
        assert perf.effective_cores(16, 4, "max 100000") == 4

    def test_floor_at_least_one(self):
        assert perf.effective_cores(16, 16, "50000 100000") == 1


class TestPolicyNumbers:
    def test_reserve_matches_plan(self):
        assert perf.reserve_mib_for(19611) == 2354
        assert perf.reserve_mib_for(26624) == 3195
        assert perf.reserve_mib_for(4096) == 2048

    def test_cpu_cap_weight_75pct(self):
        assert perf.cpu_cap_weight_for(16) == 12
        assert perf.cpu_cap_weight_for(4) == 3
        assert perf.cpu_cap_weight_for(1) == 1

    def test_external_load_subtracts_granted(self):
        assert perf.external_load_weight(10.0, 4) == 6
        assert perf.external_load_weight(3.0, 4) == 0


class TestUnitFits:
    def test_s1_mutation_two_bundles(self):
        room = 16384 - 2354
        assert perf.unit_fit_count(room, 1843, 5376) == 2

    def test_s1_gut_shards_four(self):
        room = 16384 - 2354
        assert perf.unit_fit_count(room, 0, 3200) == 4

    def test_26gb_three_bundles_six_shards(self):
        room = 22528 - 3195
        assert perf.unit_fit_count(room, 1843, 5376) == 3
        assert perf.unit_fit_count(room, 0, 3200) == 6

    def test_small_machine_zero_fit(self):
        assert perf.unit_fit_count(1000, 1843, 5376) == 0

    def test_partial_unit_not_counted(self):
        assert perf.unit_fit_count(1843 + 5376 + 100, 1843, 5376) == 1


class TestCpuBudgetInteraction:
    def test_cpu_cap_binds_on_big_memory_machine(self):
        room = 65536 - perf.reserve_mib_for(65536)
        k_mem = perf.unit_fit_count(room, 1843, 5376)
        cpu_budget = perf.cpu_cap_weight_for(16) - 0
        k_cpu = cpu_budget // 2
        assert k_cpu == 6
        assert min(k_mem, k_cpu) == 6

    def test_floor_one_lane_under_external_load(self):
        # 复核 N4/H2：外部负载压满时权重 2 的入口仍保底 1 路（走 build_plan）
        snap = dict(FIXED, mem_available_mib=16384, cores=16, load1=40.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        assert plan["effective"]["granted"] >= 1

    def test_dimensions_take_min(self):
        # 复核 N4：断言走 build_plan 而非 Python min
        snap = dict(FIXED, mem_available_mib=16384, cores=16, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 16},
                         "requested_jobs": 16, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        # mem 16384 → room 14336 → k_mem=(14336-1920)//5376=2；
        # cpu 16 核 → 12 权重 → k_cpu=6；min(2,6)=2
        assert plan["effective"]["granted"] == 2

    def test_cpu_binds_on_big_memory(self):
        # 64GB 机器：mem 允许 ~9，CPU 12//2=6 → min=6
        snap = dict(FIXED, mem_total_mib=65536, mem_available_mib=60000,
                    cores=16, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 16},
                         "requested_jobs": 16, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        k_mem = perf.unit_fit_count(60000 - perf.reserve_mib_for(65536),
                                    1920, 5376)
        k_cpu = perf.cpu_cap_weight_for(16) // 2
        assert plan["effective"]["granted"] == min(k_mem, k_cpu)


class TestReplanCadence:
    def _step(self, now, last, eff, streak, room, requested=8, load=0.0):
        return perf.replan_step(now=now, last_replan=last,
                                last_effective=eff, low_streak=streak,
                                room_now=room, requested=requested)

    def test_within_interval_no_recompute(self):
        action, value, streak, replanned = self._step(10.0, 0.0, 2, 0, 8)
        assert replanned is False
        assert value == 2

    def test_downgrade_at_next_tick_immediate(self):
        action, value, streak, replanned = self._step(35.0, 0.0, 4, 0, 1)
        assert replanned is True
        assert action == "down" and value == 1 and streak == 0

    def test_upgrade_needs_two_stable_rounds(self):
        action, value, streak, replanned = self._step(35.0, 0.0, 1, 0, 8)
        assert replanned is True and action == "hold" and value == 1
        assert streak == 1
        # 复核 L3：升档每次只加 1 路
        action, value, streak, replanned = self._step(66.0, 35.0, 1, 1, 8)
        assert replanned is True and action == "up" and value == 2
        assert streak == 0

    def test_never_exceeds_request(self):
        action, value, streak, replanned = self._step(66.0, 35.0, 1, 1, 8,
                                                      requested=2)
        assert action == "up" and value == 2


FIXED = {"sampled_at": 1764900000.0, "mem_total_mib": 19611,
         "mem_available_mib": 16384, "mem_available_source":
             "memavailable", "cgroup_mem_max_mib": None,
         "cgroup_headroom_mib": None, "load1": 4.0, "load5": 3.8,
         "cores": 16}


class TestSnapshotDeterminism:

    def test_same_snapshot_same_plan(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "p"))
        req = {"entry": "mutation", "units": {"pool_worker": 8},
               "requested_jobs": 8, "timeout_s": 600, "preview": True,
               "snapshot": dict(FIXED)}
        a = perf.ask(req)
        b = perf.ask(req)
        for p in (a, b):
            p.pop("_perf_lease", None)
        assert a == b

    def test_snapshot_keys_surface_in_telemetry(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "p"))
        req = {"entry": "mutation", "units": {"pool_worker": 1},
               "timeout_s": 600, "preview": True,
               "snapshot": dict(FIXED)}
        plan = perf.ask(req)
        t = plan["telemetry"]
        assert t["sampled_at"] == 1764900000.0
        assert t["mem_total_mib"] == 19611
        assert t["load1"] == 4.0
        assert t["cores"] == 16
        assert t["reserve_mib"] == 2354


class TestReasonCodes:
    def test_memory_bound_reason(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "p"))
        snap = dict(FIXED, mem_available_mib=8192, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        assert plan["effective"]["reason"] == "memory_budget"

    def test_cpu_bound_reason(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "p"))
        snap = dict(FIXED, load1=20.0)
        plan = perf.ask({"entry": "gut_run", "units": {"shard": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        assert plan["effective"]["reason"] == "load_budget"

    def test_no_clamp_no_reason(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "p"))
        snap = dict(FIXED, mem_available_mib=19611, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 1},
                         "requested_jobs": 1, "timeout_s": 600,
                         "preview": True, "snapshot": snap})
        assert plan["effective"]["clamped"] is False
        assert plan["effective"]["reason"] is None


class TestArmsParallel:
    def test_serial_arms_take_max_not_sum(self):
        """复核 N1：双臂串行取较大者、不叠加。"""
        snap = dict(FIXED, mem_available_mib=16384, cores=16, load1=0.0)
        plan = perf.ask({"entry": "map_update",
                         "units": {"gut_shard": 6, "gherkin_shard": 4},
                         "timeout_s": 600, "preview": True,
                         "snapshot": snap, "arms_parallel": False})
        assert plan["run"]["shards"] is not None
        for name, k in plan["run"]["shards"].items():
            assert k >= 1
        quota_mem = plan["quota"]["mem_mib"]
        # 串行：quota = base + max(gut_k, gh_k) × price
        max_k = max(plan["run"]["shards"].values())
        assert quota_mem == 1920 + max_k * 2688

    def test_parallel_arms_sum_bounded(self):
        """复核 N1：双臂并行相加且不得超余量。"""
        snap = dict(FIXED, mem_available_mib=16384, cores=16, load1=0.0)
        plan = perf.ask({"entry": "map_update",
                         "units": {"gut_shard": 6, "gherkin_shard": 4},
                         "timeout_s": 600, "preview": True,
                         "snapshot": snap, "arms_parallel": True})
        # 并行相加不得超余量
        total_mem = plan["quota"]["mem_mib"]
        room = 16384 - 2048
        assert total_mem <= room + 1920  # base 另加但总量不超


class TestWorkerPriors:
    def test_prior_raises_after_min_samples(self):
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        few = [base + 512, base + 1024]
        assert perf.prior_merge(base, few) == base  # 样本不足 → 静态默认
        enough = [base + 512] * 4
        merged = perf.prior_merge(base, enough)
        assert merged > base
        room = 16384 - 2048
        assert perf.unit_fit_count(room, 1843, merged) <= \
            perf.unit_fit_count(room, 1843, base)

    def test_prior_clamped_to_absolute_max(self):
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        huge = [perf.POLICY["priors"]["absolute_max_mib"] + 4096] * 5
        assert perf.prior_merge(base, huge) == \
            perf.POLICY["priors"]["absolute_max_mib"]

    def test_prior_keys_declared(self):
        pri = perf.POLICY["priors"]
        assert pri["key_fields"] == ["component", "binary_kind",
                                     "channel", "project_hash",
                                     "scale_tier"]
        assert pri["max_samples"] == 8 and pri["min_samples"] == 4
        assert 0 < pri["decay"] < 1
