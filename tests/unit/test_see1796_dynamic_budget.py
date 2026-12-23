"""SEE-1796 §SPEC-007/018/019：动态预算纯函数与探针单测。

机器读数全部注入（参数注入快照 / 假 reader / 注入时钟），CI 任意机器
一致；数值演算与独立脚本按同一公式复算一致（实施计划 §4.3 表）。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.gutexec import _perf_ledger as ledger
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

    def test_parallel_arms_starved_arm_falls_back_to_serial(self):
        """实施计划 §2.5：--arms-parallel 额度不够给不满每臂 ≥1 片时，
        自动按双臂串行重算（各臂 ≥1、quota 与串行口径一致、不超余量）。"""
        snap = dict(FIXED, mem_available_mib=16384, cores=16, load1=0.0)
        plan = perf.ask({"entry": "measure_run",
                         "units": {"gut_shard": 6, "gherkin_shard": 4},
                         "timeout_s": 600, "preview": True,
                         "snapshot": snap, "arms_parallel": True})
        assert plan["run"]["shards"] is not None
        shards = plan["run"]["shards"]
        # 串行能力：room 14030 = 16384 − 2354，每臂 (14030−1920)//2688 = 4
        assert shards["gut_shard"] >= 1, shards
        assert shards["gherkin_shard"] >= 1, shards
        # quota 与串行口径一致：base + max(两臂片数) × 2688，不超余量
        max_k = max(shards.values())
        assert plan["quota"]["mem_mib"] == 1920 + max_k * 2688
        room = 16384 - perf.reserve_mib_for(16384)
        assert plan["quota"]["mem_mib"] <= room
        # 串行 CPU：max(两臂权重) 而非相加
        assert plan["quota"]["cpu_weight"] == max_k * 2

    def test_parallel_arms_sum_bounded(self):
        """复核 N1：双臂并行相加且不得超余量（余量充足时每臂 ≥1）。"""
        snap = dict(FIXED, mem_available_mib=20000, cores=16, load1=0.0)
        plan = perf.ask({"entry": "map_update",
                         "units": {"gut_shard": 2, "gherkin_shard": 2},
                         "timeout_s": 600, "preview": True,
                         "snapshot": snap, "arms_parallel": True})
        shards = plan["run"]["shards"]
        assert shards["gut_shard"] >= 1, shards
        assert shards["gherkin_shard"] >= 1, shards
        # 并行：quota = base + Σ(两臂 price×k)，且总额不超余量
        want_mem = 1920 + (shards["gut_shard"]
                           + shards["gherkin_shard"]) * 2688
        assert plan["quota"]["mem_mib"] == want_mem
        room = min(16384, 20000) - perf.reserve_mib_for(16384)
        assert want_mem <= room

    def test_parallel_arms_deduct_at_prior_price(self):
        """复核 R4 高 2：并行臂各臂扣减与承诺计价同价——首臂按先验
        抬价后，第二臂的扣减也必须用同一单位价（承诺不超余量，各臂
        片数与同价手算一致）。"""
        zero = {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                "scan_complete": True}
        req = {"entry": "measure_run",
               "units": {"gut_shard": 3, "gherkin_shard": 3},
               "arms_parallel": True,
               "prior_prices": {"gut_shard": 5376, "gherkin_shard": 2688}}
        snap = dict(FIXED, mem_total_mib=19611,
                    mem_available_mib=19611, load1=0.0)
        plan = perf.build_plan(req, snap, dict(zero))
        room = 19611 - perf.reserve_mib_for(19611)
        commit = plan["quota"]["mem_mib"] - 1920
        assert commit <= room, \
            (plan["run"]["shards"], commit, room)
        assert plan["run"]["shards"] == {"gut_shard": 2, "gherkin_shard": 1}
        assert commit == 5376 * 2 + 2688 * 1
        snap2 = dict(snap, mem_available_mib=13054)
        plan2 = perf.build_plan(req, snap2, dict(zero))
        room2 = 13054 - perf.reserve_mib_for(19611)
        commit2 = plan2["quota"]["mem_mib"] - 1920
        assert commit2 <= room2, \
            (plan2["run"]["shards"], commit2, room2)
        assert plan2["run"]["shards"] == {"gut_shard": 1, "gherkin_shard": 1}
        assert commit2 == 5376 + 2688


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

    def test_prior_clamped_to_design_component_caps(self):
        """复核 R4/R5 中 1：抬价系数 1.08、硬顶按设计 v1 §4.5 分量口径
        （py 6144 + engine 4096，变异包合计 10240；引擎档 4096）、
        求和后向上取整到 128MiB 倍数（设计 v1 §4.5 对齐，非放宽）。"""
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        assert perf.prior_merge(base, [15000] * 4) == 10240
        # ceil(1.08×5376)=5807 → 128 对齐 → 5888（设计口径）
        assert perf.prior_merge(base, [5376] * 4) == 5888
        # ceil(1.08×5000)=5400 → 128 对齐 → 5504（高于底价 5376）
        assert perf.prior_merge(base, [5000] * 4) == 5504
        assert perf.prior_merge(base, [5000] * 4) % 128 == 0
        assert perf.prior_merge(base, [50000] * 5) == 10240
        shard = perf.PROFILES["gut_run"]["units"]["shard"]["mib"]
        assert perf.prior_merge(shard, [50000] * 5, 4096) == 4096

    def test_prior_spike_still_grants_one_bundle(self, tmp_path,
                                                 monkeypatch):
        """设计 §4.5「防永久锁死」：一次尖峰样本后，该项目仍能批到
        1 个包（旧实现尖峰封 16384 → 19.15GiB 干净机可批 0 包）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        for _ in range(4):
            perf.record_prior_sample(
                "pool_worker", 15000, binary_kind="linux", channel="cold",
                project_root="/repo/spike", scale_tier="100-499")
        snap = dict(FIXED, mem_available_mib=30000, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 4},
                         "requested_jobs": 4, "timeout_s": 600,
                         "preview": True, "snapshot": snap,
                         "project_root": "/repo/spike",
                         "binary_kind": "linux", "channel": "cold",
                         "scale_tier": "100-499"})
        assert plan["decision"] == "run"
        assert plan["effective"]["granted"] >= 1
        assert plan["quota"]["mem_mib"] == 1920 + plan["effective"]["granted"] * 10240

    def test_prior_keys_declared(self):
        pri = perf.POLICY["priors"]
        assert pri["key_fields"] == ["component", "binary_kind",
                                     "channel", "project_hash",
                                     "scale_tier"]
        assert pri["max_samples"] == 8 and pri["min_samples"] == 4
        # 设计 §4.5：衰减已被「最近 8 样本窗口 + 14 天过期」取代
        assert "decay" not in pri
        assert pri["expiry_s"] == 14 * 86400
        assert pri["component_hard_cap_mib"] == {"py_worker": 6144,
                                                 "engine": 4096}
        # 128MiB 向上取整对齐（复核 R5 中 1）；旧绝对封顶常量已删除
        assert pri["round_up_mib"] == 128
        assert "absolute_max_mib" not in pri


class TestPriorStorage:
    """高 2：实测内存先验存储、样本窗、过期与按项目/机器隔离（设计 v1
    §4.5：机器级账本目录 `priors/` 子目录、最近 8 样本、14 天过期回
    静态、只升不降、坏文件告警回静态、os.replace 原子写）。"""

    def _record(self, project="alpha", component="pool_worker",
                sample_mib=None):
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        perf.record_prior_sample(
            component, sample_mib if sample_mib is not None else base + 512,
            binary_kind="linux", channel="cold",
            project_root=f"/repo/{project}", scale_tier="100-499")

    def test_record_then_load_raises_price(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(sample_mib=base + 512)
        merged = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/alpha", scale_tier="100-499",
            static_mib=base)
        assert merged == perf.prior_merge(base, [base + 512] * 4)
        assert merged > base
        # 桶文件落在账本根 priors/ 子目录，与 leases/ 物理分开
        priors = list((tmp_path / "b" / "priors").glob("*.json"))
        assert len(priors) == 1
        doc = json.loads(priors[0].read_text(encoding="utf-8"))
        assert doc["schema"] == "gqt-mem-priors/1"
        assert doc["key"]["component"] == "pool_worker"
        assert doc["key"]["binary_kind"] == "linux"
        assert doc["key"]["channel"] == "cold"
        assert doc["key"]["scale_tier"] == "100-499"
        assert doc["key"]["project_hash"]
        assert len(doc["samples"]) == 4

    def test_no_samples_returns_static_without_creating_files(
            self, tmp_path, monkeypatch):
        d = tmp_path / "b"
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(d))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        merged = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/none", scale_tier="unknown",
            static_mib=base)
        assert merged == base
        # 读取不建目录（与预览零创建同口径）
        assert not d.exists()

    def test_project_isolation_buckets_dont_share(self, tmp_path,
                                                  monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(project="alpha", sample_mib=base + 2048)
        # 项目 beta 无样本 → 静态默认，绝不借 alpha 的实测先验
        merged_beta = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/beta", scale_tier="100-499",
            static_mib=base)
        assert merged_beta == base
        merged_alpha = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/alpha", scale_tier="100-499",
            static_mib=base)
        assert merged_alpha > base
        # 只有 alpha 落了桶文件；beta 无样本不落文件（隔离证明）
        assert len(list((tmp_path / "b" / "priors").glob("*.json"))) == 1

    def test_window_keeps_last_8_and_never_below_static(
            self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(sample_mib=base + 1024)
        # 记录一批偏低样本（COW 偏低向量）——先验绝不降到静态默认以下
        for _ in range(4):
            self._record(sample_mib=base // 4)
        merged = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/alpha", scale_tier="100-499",
            static_mib=base)
        assert merged >= base
        priors = list((tmp_path / "b" / "priors").glob("*.json"))
        doc = json.loads(priors[0].read_text(encoding="utf-8"))
        assert len(doc["samples"]) == 8  # 最近 8 样本窗口
        # 窗口内容 = 4 高 + 4 低（旧样本被挤出/高低均在窗口内）
        assert sorted(doc["samples"]) == sorted(
            [base + 1024] * 4 + [base // 4] * 4)

    def test_expired_bucket_falls_back_to_static(self, tmp_path,
                                                 monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(sample_mib=base + 1024)
        # updated_at 回拨 15 天（> 14 天过期线）→ 回静态默认
        priors = list((tmp_path / "b" / "priors").glob("*.json"))
        doc = json.loads(priors[0].read_text(encoding="utf-8"))
        doc["updated_at"] = time.time() - 15 * 86400
        priors[0].write_text(json.dumps(doc), encoding="utf-8")
        merged = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/alpha", scale_tier="100-499",
            static_mib=base)
        assert merged == base

    def test_corrupt_bucket_warns_and_returns_static(self, tmp_path,
                                                     monkeypatch, capsys):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(sample_mib=base + 1024)
        priors = list((tmp_path / "b" / "priors").glob("*.json"))
        assert len(priors) == 1
        # 协议外损坏（坏 JSON）→ 按空样本处理 + stderr 告警一次 → 静态
        priors[0].write_text("{not json", encoding="utf-8")
        merged = perf.load_prior_mib(
            "pool_worker", binary_kind="linux", channel="cold",
            project_root="/repo/alpha", scale_tier="100-499",
            static_mib=base)
        assert merged == base
        assert "prior" in capsys.readouterr().err.lower()

    def test_prior_prices_wired_into_ask_quota(self, tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        base = perf.PROFILES["mutation"]["units"]["pool_worker"]["mib"]
        for _ in range(4):
            self._record(sample_mib=base + 1024)
        merged = perf.prior_merge(base, [base + 1024] * 4)
        snap = dict(FIXED, mem_available_mib=30000, load1=0.0)
        plan = perf.ask({"entry": "mutation", "units": {"pool_worker": 8},
                         "requested_jobs": 8, "timeout_s": 600,
                         "snapshot": snap, "project_root": "/repo/alpha",
                         "binary_kind": "linux", "channel": "cold",
                         "scale_tier": "100-499"})
        k = plan["effective"]["granted"]
        assert k >= 1
        # 计价按先验抬价后的单位价：quota = base + k × merged
        assert plan["quota"]["mem_mib"] == 1920 + k * merged
        assert plan["_perf_request"]["prior_prices"] == {
            "pool_worker": merged}
        with perf.hold(plan):
            pass  # 释放非预览 ask 产生的租约


class TestFairGate:
    """高 3：先来先服务公平门（`ledger._fair_to_grant`）——队首优先、
    有界小单旁路（小单条件/老化窗/jumpahead 上限）逐一可判错。"""

    def _gate(self, monkeypatch, tickets, my_seq, room_mib, now,
              my_need_mem, head_ts=0.0, newer_granted=0):
        fake_active = {"me": {"fd": 99, "path": "/x", "header":
                              {"seq": my_seq, "k": "t"}}}
        monkeypatch.setattr(ledger, "_ACTIVE", fake_active)
        committed = {"mem_mib": 0, "cpu_weight": 0, "u_mib": 0,
                     "room_mib": room_mib, "scan_complete": True,
                     "leases": [{"k": "l", "ts": 900.0 + i, "mem": 0,
                                 "cpu": 0} for i in range(newer_granted)]}
        return ledger._fair_to_grant(tickets, "me", committed, now,
                                     my_need_mem)

    def test_no_tickets_or_not_queued_grants(self, monkeypatch):
        assert self._gate(monkeypatch, [], 5, 4096, 100.0, 4608)
        tickets = [{"seq": 1, "ts": 90.0, "need_mem": 4608}]
        # 我不是队首且无 committed room 信息 → 默认严格队首优先
        assert self._gate(monkeypatch, tickets, 5, 0, 100.0, 4608) is False

    def test_head_can_afford_strict_first_come(self, monkeypatch):
        # 队首买得起最小包（need 4608 ≤ room 8192）→ 后来者不得越过
        tickets = [{"seq": 1, "ts": 90.0, "need_mem": 4608}]
        assert self._gate(monkeypatch, tickets, 5, 8192, 100.0, 512) \
            is False

    def test_small_order_bypasses_starved_young_head(self, monkeypatch):
        # 队首买不起（need 4608 > room 3000），我是小单（512 ≤ 3000//4）
        # 且队首年轻（60s 老化窗内）→ 有界旁路放行
        tickets = [{"seq": 1, "ts": 90.0, "need_mem": 4608}]
        assert self._gate(monkeypatch, tickets, 5, 3000, 100.0, 512) is True

    def test_non_small_order_may_not_bypass(self, monkeypatch):
        # 队首买不起，但我不是小单（2688 > 3000//4=750）→ 不得旁路
        tickets = [{"seq": 1, "ts": 90.0, "need_mem": 4608}]
        assert self._gate(monkeypatch, tickets, 5, 3000, 100.0, 2688) \
            is False

    def test_aged_head_freezes_bypass(self, monkeypatch):
        # 队首等待已超老化窗（60s）→ 冻结旁路，保队首
        tickets = [{"seq": 1, "ts": 30.0, "need_mem": 4608}]
        assert self._gate(monkeypatch, tickets, 5, 3000, 100.0, 512) \
            is False

    def test_jumpahead_bound_blocks_third_overtake(self, monkeypatch):
        # 队首之后已有 2 张更晚的票获授（jumpahead_max=2）→ 第 3 张不得再越
        tickets = [{"seq": 1, "ts": 90.0, "need_mem": 4608}]
        assert self._gate(monkeypatch, tickets, 5, 3000, 100.0, 512,
                          newer_granted=2) is False
        assert self._gate(monkeypatch, tickets, 5, 3000, 100.0, 512,
                          newer_granted=1) is True


class TestExtraEngineDeny:
    def test_extra_engine_converts_wait_timeout_to_denied(self, tmp_path,
                                                          monkeypatch):
        """D-002：排队超限（LedgerWaitTimeout）→ 具名让路并携带
        cap_s/source（修复前此路径会 TypeError），绝不裸抛。
        说明：进程内核算自洽（拟合与加回同价），额度 busy 场景结构上
        不可自然触发，故经 `ledger.acquire` 注入超时信号（E4a 登记：
        acquire 无公开注入缝）。"""
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(tmp_path / "b"))
        preview_plan = perf.ask({"entry": "mutation",
                                 "units": {"pool_worker": 8},
                                 "requested_jobs": 8, "timeout_s": 600,
                                 "preview": True, "snapshot": dict(FIXED)})
        with perf.hold(preview_plan) as h:
            def fake_acquire(req, sampler, wait_s, now_fn=None,
                             build_plan_fn=None):
                raise ledger.LedgerWaitTimeout(
                    "perf budget wait exceeded (entry=extra_engine)",
                    cap_s=wait_s,
                    source="perf budget wait: machine ledger")

            monkeypatch.setattr(ledger, "acquire", fake_acquire)
            with pytest.raises(perf.EngineSlotDenied) as ei:
                with h.engine("extra"):
                    pass
            assert ei.value.cap_s > 0
            assert "extra" in ei.value.source
