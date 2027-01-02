"""SEE-1796 entry caps 单测（机器读数注入与 CLI 入口预算门）。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.complexity import parity
from godot_qa_toolkit.gutexec import engine, perf
from godot_qa_toolkit.mutation import caliper_parallel, executor
from godot_qa_toolkit.mutation import runner as runner_mod
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

GD_TARGET = "func add(a, b):\n\treturn a + b\n"
GD_PARALLEL_TARGET = 'func f(a, b):\n\tif a > 0:\n\t\treturn a + b\n\treturn a - b and a * b\n'

def _write_project(tmp_path: Path, source: str = GD_TARGET,
                   files: "tuple[str, ...]" = ("calc.gd",)) -> tuple:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True, exist_ok=True)
    (save / "test_save.gd").write_text('preload("res://calc.gd")\n')
    targets = []
    for name in files:
        target = proj / name
        target.write_text(source)
        targets.append(str(target))
    return str(proj), targets

class _RecordingPool:
    """替身池：记录 max_workers 与在飞峰值，顺序执行（submit 消费面）。"""

    instances: "list[_RecordingPool]" = []

    def __init__(self, max_workers=None):
        self.max_workers = max_workers
        self.inflight = 0
        self.peak = 0
        _RecordingPool.instances.append(self)

    def submit(self, fn, item):
        import concurrent.futures as _cf
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        f = _cf.Future()

        def _done(_f):
            self.inflight -= 1
        f.add_done_callback(_done)
        try:
            f.set_result(fn(item))
        except BaseException as e:  # noqa: BLE001
            f.set_exception(e)
        return f

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

@pytest.fixture()
def recording_pool(monkeypatch):
    _RecordingPool.instances = []
    monkeypatch.setattr(executor, "_worker_pool", _RecordingPool)
    monkeypatch.setattr(
        executor, "_run_baseline_snapshot",
        lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
    monkeypatch.setattr(
        _gqt_cold, "run_once",
        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")))
    return _RecordingPool

class TestFilePoolPerPlan:
    def test_jobs_one_multifile_pool_max_workers_one(
            self, tmp_path, monkeypatch, recording_pool):
        """§SPEC-020：多文件显式 `--jobs 1` 建池 `max_workers == 1`
        （基点 RED：旧 default_jobs 下限 2 放大）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=1)
        assert d["jobs"] == 1
        assert len(recording_pool.instances) == 1
        assert recording_pool.instances[0].max_workers == 1

    def test_pool_capacity_consumes_plan(self, tmp_path, monkeypatch,
                                         recording_pool):
        """显式 `--jobs 3`：建池容量 = 计划 ceiling（目标 3，充足快照
        D=6 不再压小）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=3)
        assert d["jobs"] == 3
        assert recording_pool.instances[0].max_workers == 3

    def test_explicit_over_request_clamped_and_disclosed(
            self, tmp_path, monkeypatch, recording_pool):
        """§SPEC-008 ②/⑦：显式 `--jobs 999` 钳到动态上限并具名披露
        （旧字段 requested_jobs + jobs_limit_reason；充足快照下 CPU 维
        紧 → load_budget）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=999)
        s = d["results"][0]["summary"]
        assert d["jobs"] == 6
        assert s["requested_jobs"] == 999
        assert s["jobs_limit_reason"] == "load_budget"
        # 高 2 修正：plan.effective 带原始请求（999）且 clamped=True
        eff = s["perf"]["plan"]["effective"]
        assert eff["requested"] == 999
        assert eff["granted"] == 6
        assert eff["clamped"] is True
        assert eff["reason"] == "load_budget"

    def test_env_over_request_never_bypasses_dynamic_cap(
            self, tmp_path, monkeypatch, recording_pool):
        """§SPEC-008 ⑤（T14/T15）：env 设大不绕过动态上限；env=1 收紧到 1
        并以 `jobs_cap` 具名（env 最紧）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", "999")
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=None)
        assert d["jobs"] == 6  # D=6 封顶，env 999 不绕过
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", "2")
        d2 = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=999)
        s2 = d2["results"][0]["summary"]
        assert d2["jobs"] == 2
        assert s2["requested_jobs"] == 999
        assert s2["jobs_limit_reason"] == "jobs_cap"  # env 2 ≤ mem/cpu 最紧

    def test_default_no_pressure_within_legacy_formula(
            self, tmp_path, monkeypatch, recording_pool):
        """§SPEC-008：无内存压力且负载正常时默认并发不超过原 CPU 公式
        （16 核：D=6 ≤ max(2, 16//2)=8）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=None)
        assert d["jobs"] == 6
        assert d["jobs"] <= 8
        assert "requested_jobs" not in d["results"][0]["summary"]

    def test_summary_perf_block_shape(self, tmp_path, monkeypatch,
                                      recording_pool):
        """§SPEC-011：`summary.perf` = h.disclosure() 形状（schema/plan/
        actual；`_` 键不外泄）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=2)
        for r in d["results"]:
            block = r["summary"]["perf"]
            assert block["schema"] == "gqt-perf-plan/1"
            assert block["plan"]["entry"] == "mutation"
            assert set(block) == {"schema", "plan", "actual"}
            assert all(not k.startswith("_") for k in block["plan"])

    def test_library_direct_call_budget_constrained(
            self, tmp_path, monkeypatch, recording_pool):
        """§SPEC-009/020：非预览库直调（绕过 CLI）同样受预算约束——
        受限快照把 D 压到 1（默认并发不超预算）。"""
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        tight = {"sampled_at": 1.0, "mem_total_mib": 26624,
                 "mem_available_mib": 12000, "mem_available_source":
                     "memavailable", "cgroup_mem_max_mib": None,
                 "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                 "cores": 16}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=None)
        # avail 12000：room = 12000-3195 = 8805 → mem_fit = (8805-1920)//5376 = 1
        # → D=1（内存维绑定）→ 默认与显式都压到 1
        assert d["jobs"] == 1
        s = d["results"][0]["summary"]
        # SEE-1811 CR1 MEDIUM-2（按批准契约更新）：默认 jobs=None 的
        # requested 与目标宽同源（D=1）——旧缺省 max(2, cpu//2)=8 是 CR
        # 点名的 requested 虚报（用户没请求 8）；requested==granted →
        # 不虚报 clamped/reason。预算约束判据仍钉 granted==1 + jobs==1。
        eff = s["perf"]["plan"]["effective"]
        assert eff["granted"] == 1
        assert eff["requested"] == 1
        assert eff["clamped"] is False
        assert eff["reason"] is None
        assert "jobs_limit_reason" not in s  # T02：默认模式旧键零增量
        perf.reset_snapshot_cache()

class TestSerialEntry:
    def test_serial_entry_holds_mutation_serial(
            self, tmp_path, monkeypatch):
        """显式 `--jobs 1` 单文件真跑持 `mutation_serial` 档租约
        （summary.perf.plan.entry == mutation_serial）。"""
        proj, files = _write_project(tmp_path)
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass [passed]")))
        plan_seen = {}
        orig_hold = perf.hold

        def spy_hold(plan, **kw):
            plan_seen["entry"] = plan["entry"]
            return orig_hold(plan, **kw)

        monkeypatch.setattr(perf, "hold", spy_hold)
        d = executor.run_mutation_files(
            files, proj, budget=2, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=1)
        assert plan_seen["entry"] == "mutation_serial"
        s = d["results"][0]["summary"]
        assert s["perf"]["plan"]["entry"] == "mutation_serial"

    def test_budget_unavailable_named_envelope_cli(
            self, tmp_path, monkeypatch, capsys):
        """预算目录不可用 → 具名信封 exit 1、stdout 单 JSON、
        failures[0].reason = budget_unavailable（绝不无账降级串行）。"""
        proj, files = _write_project(tmp_path)
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["mutation", files[0], "--project-root", proj,
             "--tests", "res://tests/unit/save/", "--jobs", "1"])
        rc = cli_mod.cmd_mutation(args)
        out = capsys.readouterr()
        assert rc == 1
        doc = json.loads(out.out)
        assert doc["ok"] is False
        assert doc["failures"][0]["reason"] == "budget_unavailable"

    def test_budget_wait_timeout_named_envelope_cli(
            self, tmp_path, monkeypatch, capsys):
        """预算等待超限 → 具名信封 exit 1、failures[0].reason =
        budget_wait_timeout（出口转换由 2A 接线承担；排队语义归 R1）。"""
        proj, files = _write_project(tmp_path)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        fail_plan = {
            "schema": "gqt-perf-plan/1", "decision": "fail",
            "entry": "mutation_serial", "mode": "dynamic",
            "run": {"pool": {"max_workers": 0, "ceiling": 0},
                    "shards": None, "engine_slots": 0,
                    "process": {"oom_score_adj": 500}},
            "effective": {"now": 0, "granted": 0, "requested": 1,
                          "clamped": True,
                          "reason": "budget_wait_timeout"},
            "limits": {"wait_s": 1, "gate_wait_s": 60, "wait_source": "x"},
            "replan": {"interval_s": 30, "grow_dwell_s": 60},
            "quota": {"mem_mib": 0, "cpu_weight": 0, "reserve_mib": 2354,
                      "cpu_cap_weight": 12},
            "telemetry": {"sampled_at": 1.0, "ttl_s": 1.0,
                          "mem_total_mib": 19611, "mem_available_mib": 100,
                          "reserve_mib": 2354, "load1": 0.0, "load5": 0.0,
                          "cores": 16, "cpu_cap_weight": 12,
                          "cgroup_mem_max_mib": None,
                          "cgroup_headroom_mib": None},
        }
        real_ask = perf.ask

        def fail_ask(request, **kw):
            if request.get("entry") == "mutation_serial":
                return dict(fail_plan)
            return real_ask(request, **kw)

        monkeypatch.setattr(perf, "ask", fail_ask)
        args = build_parser().parse_args(
            ["mutation", files[0], "--project-root", proj,
             "--tests", "res://tests/unit/save/", "--jobs", "1"])
        rc = cli_mod.cmd_mutation(args)
        out = capsys.readouterr()
        assert rc == 1
        doc = json.loads(out.out)
        assert doc["ok"] is False
        assert doc["failures"][0]["reason"] == "budget_wait_timeout"

class TestJobsCapSingleSource:
    """高 1 返修：`jobs_cap()` 本身不超动态上限、是 `default_jobs` 的上限、
    env 999 不绕过；`monkeypatch` `jobs_cap` 缝对 `default_jobs` 有效。"""

    def test_jobs_cap_clamped_to_dynamic_under_restricted_snapshot(
            self, monkeypatch):
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        tight = {"sampled_at": 1.0, "mem_total_mib": 19611,
                 "mem_available_mib": 13000,
                 "mem_available_source": "memavailable",
                 "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                 "load1": 0.0, "load5": 0.0, "cores": 16}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        d = perf.entry_dynamic_cap(dict(tight), "mutation")
        assert executor.jobs_cap() == d  # 被压到 D（不是 8）
        assert executor.default_jobs(None) <= executor.jobs_cap()
        assert executor.default_jobs(999) <= executor.jobs_cap()
        perf.reset_snapshot_cache()

    def test_env_999_does_not_bypass_dynamic_cap(self, monkeypatch):
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        tight = {"sampled_at": 1.0, "mem_total_mib": 19611,
                 "mem_available_mib": 13000,
                 "mem_available_source": "memavailable",
                 "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                 "load1": 0.0, "load5": 0.0, "cores": 16}
        monkeypatch.setattr(perf, "sample_snapshot", lambda: dict(tight))
        perf.reset_snapshot_cache()
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", "999")
        d = perf.entry_dynamic_cap(dict(tight), "mutation")
        assert executor.jobs_cap() == d  # env 999 不超 D
        assert executor.default_jobs(None) <= d
        assert executor.default_jobs(1) == 1  # --jobs 1 恒 1
        perf.reset_snapshot_cache()

    def test_jobs_cap_monkeypatch_seam_feeds_default_jobs(self, monkeypatch):
        monkeypatch.setattr(executor, "jobs_cap", lambda: 3)
        assert executor.default_jobs(None) == 3
        assert executor.default_jobs(999) == 3
        assert executor.default_jobs(2) == 2
        assert executor.default_jobs(1) == 1

class TestCaliperPoolPerPlan:
    def test_caliper_pool_capacity_consumes_plan(
            self, tmp_path, monkeypatch):
        """卡尺池按计划建池：ceiling = min(jobs_eff, 片数)（旧
        `_pool_factory(max_workers=min(jobs_eff, len(slices)))` 语义经
        计划消费保持）。"""
        from functools import partial
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        seen = {}

        class _CapPool:
            def __init__(self, max_workers=None):
                seen["mw"] = max_workers

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def map(self, fn, iterable):
                return [{"summary": {}} for _ in iterable]

            def submit(self, fn, item):
                import concurrent.futures as _cf
                f = _cf.Future()
                f.set_result({"summary": {}})
                return f

        monkeypatch.setattr(caliper_parallel, "_pool_factory",
                            partial(_CapPool))
        from godot_qa_toolkit.mutation.ops import Mutant
        mutants = [Mutant(file="x.gd", line=i, column=1, operator="AOR",
                          original="+", mutated="-", kind="AOR"
                          ).with_scope("x.gd::f", i, f"x.gd#f#{i}")
                   for i in (1, 2, 3)]
        class _FakeStore:
            project_root = "/p"

            def __init__(self):
                self.manifest_writes = 0

            def write_manifest(self, *a, **k):
                self.manifest_writes += 1
                return True

        result = caliper_parallel.run_parallel(
            path="/p/x.gd", project_root="/p", original_src="src",
            mutants=mutants, executed_list=mutants, reused=[],
            results_uncovered=[], prior_entries=[], scope_hashes={},
            disclosures={}, budget=10, tests_glob=None, timeout_s=60,
            precomputed_baseline={"rc": 0, "tail": "pass [passed]",
                                  "elapsed": 0.5},
            store2=_FakeStore(), timeout_factor=2.0,
            header_hash="h", scoped=False, total_sites=3, identity=None,
            worker_channel=None, select_mode="line", selection_meta={},
            requested_jobs=4,
            break_on_baseline_failure=False,
            baseline_break_trigger="red", kill_bail=None,
            run_started_monotonic=500.0, command_started_monotonic=100.0)
        assert result is not None
        # 高 2 修正：units 传预算目标 4（不按片数截断）→ 预算批得下 →
        # plan clamped=False/reason=None；池大小 = min(计划容量 4, 片数 3)=3
        assert seen["mw"] == 3
        s = result["summary"]
        assert s["jobs"] == 3
        assert s["requested_jobs"] == 4
        # 片数钳制只由旧键表达（预算不背片数锅）
        assert s["jobs_limit_reason"] == "mutation_sites"
        eff = s["perf"]["plan"]["effective"]
        assert eff["requested"] == 4
        assert eff["granted"] == 4
        assert eff["clamped"] is False
        assert eff["reason"] is None

class TestHoldPoolClamp:
    """SEE-1802 中 1（§SPEC-017 Hold 公开方法面）：`pool_sized` 并入
    `Hold.pool` 可选 `max_workers`——调用方只能收紧，不能借可选参数
    放大池超计划容量。"""

    def test_pool_optional_width_clamped_to_plan_ceiling(self):
        """缺省宽度 = 计划 ceiling；显式大值夹到 ceiling；显式 1 = 1；
        `pool_sized` 不再存在于 `Hold` 公开面。全部经公开 `perf.ask`
        （preview）+ `perf.hold` 触发，不触任何私有 seam。"""
        plan = perf.ask({"entry": "mutation",
                         "units": {"pool_worker": 4},
                         "requested_jobs": 4, "timeout_s": 60,
                         "project_root": "/p", "preview": True})
        ceiling = int(plan["run"]["pool"]["ceiling"])
        assert ceiling >= 1
        seen: list = []

        class _ProbePool:
            def __init__(self, max_workers=None):
                seen.append(max_workers)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with perf.hold(plan) as h:
            h.pool(_ProbePool)                      # 缺省 = 计划 ceiling
            h.pool(_ProbePool, max_workers=10_000)  # 大值 → ceiling
            h.pool(_ProbePool, max_workers=1)       # 小值如实收紧
        assert seen[0] == ceiling
        assert seen[1] == ceiling
        assert seen[2] == 1
        assert not hasattr(perf.Hold, "pool_sized")

class TestPriorSampling:
    """SEE-1802 2B 必带项 2（先验采样点 1）：worker VmHWM 经 payload
    临时键回传，父进程合并前 pop 剥离并记入 perf 先验桶——临时键绝不
    进 stdout JSON / 结果 summary。"""

    def test_worker_hwm_recorded_and_temp_key_popped(
            self, tmp_path, monkeypatch, recording_pool):
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        samples: list = []

        def _spy(component, sample_mib, **kw):
            samples.append((component, int(sample_mib)))

        monkeypatch.setattr(perf, "record_prior_sample", _spy)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd", "other.gd"))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=2)
        assert d["ok"] is not False or d is not None
        assert samples, "worker VmHWM 先验样本未被记录（临时键缺失或未 pop）"
        component, mib = samples[0]
        assert component == "pool_worker"
        assert mib >= 0
        blob = json.dumps(d)
        assert "_prior_py_hwm_mib" not in blob

    def test_serial_path_summary_clean_and_recorded(
            self, tmp_path, monkeypatch, recording_pool):
        """SEE-1802 2B 返修（高 5）：`--jobs 1` 串行出口 summary 无内部
        临时键、先验样本经 run_mutation 单点真正记录（修前基点 RED：
        临时键泄入 summary 且串行路径零记录）。"""
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        samples: list = []

        def _spy(component, sample_mib, **kw):
            samples.append(component)

        monkeypatch.setattr(perf, "record_prior_sample", _spy)
        _proj, files = _write_project(
            tmp_path, GD_PARALLEL_TARGET, files=("calc.gd",))
        d = executor.run_mutation_files(
            files, _proj, budget=50, timeout_s=60,
            tests_glob="res://tests/unit/save/", jobs=1)
        s = d["results"][0]["summary"]
        assert "_prior_py_hwm_mib" not in s, "临时键泄入串行 summary"
        assert "_prior_py_hwm_mib" not in json.dumps(d)
        assert samples, "串行路径先验样本未记录"

def _leases_count() -> int:
    try:
        return len(os.listdir(os.path.join(perf.budget_root(), "leases")))
    except OSError:
        return 0

# parity 0 授予快照：room = 3000 − 2048(保留) = 952 ≥ base 512 但装不下
# 第 2 个 512MiB ast_worker → granted 0 → acquire 只批 granted≥1 → 排队
# 至 wait_cap 后 fail 计划（无租约）→ parity 具名拒绝。
_SNAP_ZERO_GRANT = {"sampled_at": 1.0, "mem_total_mib": 16384,
                    "mem_available_mib": 3000, "cgroup_mem_max_mib": None,
                    "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                    "cores": 16}
# 单授予快照：room = 3072 − 2048 = 1024 → base 512 + 恰 1 个 512MiB
# ast_worker → granted 1（池宽 1 → 串行分支，租约真实批出）。
_SNAP_SINGLE_GRANT = {"sampled_at": 1.0, "mem_total_mib": 16384,
                      "mem_available_mib": 3072, "cgroup_mem_max_mib": None,
                      "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                      "cores": 16}
# 静态拒绝快照：room = 512 恰容 1 份 static（256+256）；第二份 0 容 →
# 1s 短等后具名拒绝（不落 180s 长队）。
_SNAP_STATIC_TIGHT = {"sampled_at": 1.0, "mem_total_mib": 16384,
                      "mem_available_mib": 2560, "cgroup_mem_max_mib": None,
                      "cgroup_headroom_mib": None, "load1": 0.0, "load5": 0.0,
                      "cores": 16}

class TestParityPlanPool:
    """第 3 轮 §2.5 measure parity 行：池宽由 perf 计划给；0 授予走既有
    串行分支；库直调（不经 CLI 门）资源门同样生效。"""

    @staticmethod
    def _three_gd(tmp_path: Path) -> list:
        paths = []
        for i in range(3):
            p = tmp_path / f"m{i}.gd"
            p.write_text(GD_TARGET)
            paths.append(p)
        return paths

    @staticmethod
    def _spy_registry_pids(monkeypatch, pid_log: Path) -> None:
        real = parity.build_file_registry

        def spy(source, *args, **kwargs):
            with open(pid_log, "a", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\n")
            return real(source, *args, **kwargs)

        monkeypatch.setattr(parity, "build_file_registry", spy)

    def test_parity_consumes_perf_plan_pool(self, monkeypatch, tmp_path):
        """parity 经 perf.resolve_entry_plan 取 parity 计划并按计划建池
        （子进程执行，pid 观测）；基点旧公式不问 perf → RED。"""
        seen_req: dict = {}
        real_resolve = perf.resolve_entry_plan

        def spy_resolve(entry, request, **kw):
            seen_req["entry"] = entry
            seen_req["units"] = dict(request.get("units") or {})
            return real_resolve(entry, request, **kw)

        monkeypatch.setattr(perf, "resolve_entry_plan", spy_resolve)
        pid_log = tmp_path / "pids.log"
        self._spy_registry_pids(monkeypatch, pid_log)
        report = parity.parity_paths(self._three_gd(tmp_path), str(tmp_path))
        assert report["summary"]["files"] == 3
        assert seen_req.get("entry") == "parity", \
            f"parity 未向 perf 要计划: {seen_req}"
        assert seen_req.get("units") == {"ast_worker": 8}, seen_req
        main_pid = os.getpid()
        logged = [int(x) for x in pid_log.read_text().split()]
        assert any(p != main_pid for p in logged), \
            f"充足额度应建池（子进程执行）: {sorted(set(logged))}"

    def test_parity_unaffordable_named_denial(self, monkeypatch, tmp_path):
        """装不下 base 的 0 授予场景：排队短等（wait_cap 1s）后 fail
        计划 → 具名 BudgetWaitTimeoutError（fail-closed，不静默串行），
        且零租约残留（基点从不抛 → RED）。"""
        from godot_qa_toolkit.gutexec.perf import BudgetWaitTimeoutError
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_ZERO_GRANT))
        perf.reset_snapshot_cache()
        monkeypatch.setitem(perf.POLICY, "budget_wait_cap_s", 1)
        with pytest.raises(BudgetWaitTimeoutError):
            parity.parity_paths(self._three_gd(tmp_path), str(tmp_path))
        assert _leases_count() == 0

def _run_node_in_clean_child(node, **_kw):
    """干净子进程 pytest 真实执行 nodeid 的完整测试体与断言。"""
    import subprocess
    env = dict(os.environ, GQT_CAPS_CHILD="1")
    r = subprocess.run([sys.executable, "-m", "pytest", node.nodeid, "-p", "no:cacheprovider"],
                       cwd=str(node.config.rootpath), env=env, capture_output=True, text=True, timeout=180)
    lines = (r.stdout or "").strip().splitlines()
    print(f"[isolated static-gate child] {' | '.join(lines[-3:])}")
    if r.returncode != 0:
        raise AssertionError(f"子进程执行 {node.nodeid} exit={r.returncode}:\n{r.stdout[-2000:]}\n{r.stderr[-800:]}")

class TestStaticEntryGate:
    """第 3 轮 §2.5 C 行：6 个静态命令经 CLI 入口门登记权重 1、不入
    长队；doctor 不登记（对照）。"""

    CASES = [
        (["gherkin", "compile", "--project-root", "/p"], "gherkin.compile"),
        (["measure", "suite", "--project-root", "/p"], "measure.suite"),
        (["measure", "scope", "--project-root", "/p"], "measure.scope"),
        (["measure", "complexity", "/p"], "measure.complexity"),
        (["measure", "arch", "/p"], "measure.arch"),
        (["measure", "registry-diff", "/p/old.json", "/p/new.json"],
         "measure.registry-diff"),
    ]

    @pytest.fixture(autouse=True)
    def _release_stale_entry_plans(self, request):
        """公开接口清残留窗口；原生多测试进程内仅本条走干净子进程边界（同 Bazel）。"""
        for _ in range(32):
            if perf.entry_plan() is None:
                break
            perf.release_entry_plan()
        node, orig = request.node, request.node.obj
        wrapped = (node.name == "test_static_denial_named_and_bounded" and len(request.session.items) > 20
                   and not (os.environ.get("TEST_TMPDIR") or os.environ.get("TEST_SRCDIR"))
                   and os.environ.get("GQT_CAPS_CHILD") != "1")
        if wrapped:
            node.obj = lambda **kw: _run_node_in_clean_child(node, **kw)
        try:
            yield
        finally:
            node.obj = orig

    @pytest.mark.parametrize("argv,tool", CASES)
    def test_static_registered_weight1(self, argv, tool):
        before = _leases_count()
        args = build_parser().parse_args(argv)
        gated = perf.cli_entry_gate(args)
        assert gated is None, f"{tool} 入口门拒绝: {gated}"
        plan = perf.entry_plan()
        assert plan is not None, f"{tool} 未登记入口计划（门未覆盖）"
        assert plan["entry"] == "static"
        assert plan["decision"] == "run"
        assert plan["quota"]["cpu_weight"] == 1, plan["quota"]
        assert _leases_count() == before + 1
        perf.release_entry_plan()
        assert _leases_count() == before

    def test_parity_cli_gate_registered(self):
        args = build_parser().parse_args(
            ["measure", "parity", "/p", "--project-root", "/p"])
        gated = perf.cli_entry_gate(args)
        assert gated is None, f"measure parity 入口门拒绝: {gated}"
        plan = perf.entry_plan()
        assert plan is not None and plan["entry"] == "parity"
        perf.release_entry_plan()

    def test_doctor_not_registered(self):
        before = _leases_count()
        args = build_parser().parse_args(["doctor"])
        gated = perf.cli_entry_gate(args)
        assert gated is None
        assert perf.entry_plan() is None, "doctor 不应登记入口计划"
        assert _leases_count() == before

    def test_static_denial_named_and_bounded(self, monkeypatch):
        """满载（额度被先占）下静态命令不排队、不失败——零租约绕行直接
        执行。SEE-1811 CR1 MEDIUM-1 按批准契约更新本用例：§SPEC-020 与
        实施计划 §2.5「静态单进程命令登记权重 1（不等待）｜直接跑」——
        旧断言「满载具名 budget_wait_timeout 拒绝」钉住的是与批准规格
        相反的行为（纯 CPU 只读检查在机器忙时被预算门打死 ~1s 队），
        按「产品违反已批准契约优先修产品、测试按批准新契约更新」更新；
        判别力不降——强度断言钉：秒级内返回（不入 1s 队）、绕行零新
        租约、绕行计划 granted=0 且预算原因具名（memory_budget /
        load_budget）；账本目录坏仍 budget_unavailable fail-closed
        （D-004，见 test_static_budget_root_unavailable_named）。"""
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_STATIC_TIGHT))
        perf.reset_snapshot_cache()
        first = perf.ask({"entry": "static", "units": {"task": 1},
                          "requested_jobs": 1, "timeout_s": 600,
                          "project_root": "/p", "wait_cap_s": 1})
        assert first["decision"] == "run"
        # 占账租约不持窗口（第 2 次退回后：cli_entry_gate 在已有窗口内
        # 复用而非拒绝；满载绕行语义只对无窗口的新入口成立）。
        lease_id = (first.get("_perf_lease") or {}).get("id")
        before = _leases_count()
        try:
            args = build_parser().parse_args(
                ["gherkin", "compile", "--project-root", "/p"])
            t0 = time.monotonic()
            gated = perf.cli_entry_gate(args)
            elapsed = time.monotonic() - t0
            plan = perf.entry_plan()
            during = _leases_count()
        finally:
            perf.release(lease_id)
            perf.release_entry_plan()
        assert gated is None, f"满载下静态命令应绕行直接执行，门仍拒绝: {gated}"
        assert plan is not None and plan["decision"] == "run", plan
        eff = plan.get("effective") or {}
        assert eff.get("granted") == 0, eff
        assert eff.get("clamped") is True, eff
        assert eff.get("reason") in ("memory_budget", "load_budget"), eff
        assert elapsed < 1.0, f"静态命令满载仍等待 {elapsed:.2f}s（不得入 1s 队）"
        assert during == before, "绕行不得新增租约"

    def test_static_budget_root_unavailable_named(self, tmp_path,
                                                  monkeypatch):
        """D-004 保持（CR1 MEDIUM-1 强度断言）：预算目录本身不可用 →
        静态命令仍具名 budget_unavailable fail-closed——与「资源满绕行
        直接跑」区分。"""
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        args = build_parser().parse_args(["measure", "complexity", "/p"])
        gated = perf.cli_entry_gate(args)
        assert gated is not None, "账本坏必须 fail-closed"
        assert gated["failures"][0]["reason"] == "budget_unavailable", gated
        assert perf.entry_plan() is None

class TestEngineThinDelegates:
    """第 3 轮 §4.6：engine.slot_capacity / resolve_gate_wait_s 收敛为对
    perf 决策的薄委托（公开 perf seam 可驱动；env 名与语义保留）。"""

    def test_slot_capacity_delegates_via_perf_seam(self, monkeypatch):
        fn = getattr(perf, "slot_capacity_decision", None)
        assert fn is not None, "perf 缺少薄委托入口 slot_capacity_decision"
        monkeypatch.setattr(perf, "slot_capacity_decision",
                            lambda raw_env="", cores=None: 7)
        assert engine.slot_capacity() == 7

    def test_gate_wait_delegates_via_perf_seam(self, monkeypatch):
        fn = getattr(perf, "gate_wait_decision", None)
        assert fn is not None, "perf 缺少薄委托入口 gate_wait_decision"
        monkeypatch.setattr(perf, "gate_wait_decision",
                            lambda t, raw_env="": (5, "perf"))
        assert engine.resolve_gate_wait_s(30) == (5, "perf")

    def test_env_seams_preserved(self, monkeypatch):
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "3")
        assert engine.slot_capacity() == 3
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "junk")
        assert engine.slot_capacity() == max(2, (os.cpu_count() or 2) // 2)
        monkeypatch.setenv("GQT_GLOBAL_GODOT_SLOTS", "0")
        assert engine.slot_capacity() == max(2, (os.cpu_count() or 2) // 2)
        monkeypatch.setenv("GQT_GATE_WAIT_TIMEOUT_S", "7")
        wait_s, source = engine.resolve_gate_wait_s(30)
        assert wait_s == 7 and "explicit env" in source
        monkeypatch.setenv("GQT_GATE_WAIT_TIMEOUT_S", "bogus")
        wait_s2, source2 = engine.resolve_gate_wait_s(30)
        assert wait_s2 == 120 and "derived" in source2
        monkeypatch.delenv("GQT_GATE_WAIT_TIMEOUT_S")
        wait_s3, source3 = engine.resolve_gate_wait_s(30)
        assert wait_s3 == 120 and "derived" in source3

class TestParityLeaseLifecycle:
    """R3 返修 HIGH-1：库直调 parity 串行分支对 resolve_entry_plan 自问
    取得的租约须具备完整生命周期——调用结束账本活跃租约回基线（不悬挂
    占账，§SPEC-020 资源点对库/测试直调同样生效）。"""

    def test_serial_single_file_releases_lease(self, tmp_path):
        """单文件恒走串行：库直调结束后租约数回调用前基线
        （基点 resolve 自问租约从不释放 → RED）。"""
        p = tmp_path / "solo.gd"
        p.write_text(GD_TARGET)
        before = _leases_count()
        report = parity.parity_paths([p], str(tmp_path))
        assert report["summary"]["files"] == 1
        assert _leases_count() == before, \
            (f"库直调串行分支泄漏租约：调用后 {_leases_count()} "
             f"（基线 {before}）——resolve 自问取得的租约未释放")

    def test_serial_single_grant_releases_lease(self, monkeypatch, tmp_path):
        """1 授予（池宽 1）走串行分支：租约真实批出且调用结束回基线
        （基点从不释放 → RED）。"""
        monkeypatch.setattr(perf, "sample_snapshot",
                            lambda: dict(_SNAP_SINGLE_GRANT))
        perf.reset_snapshot_cache()
        paths = TestParityPlanPool._three_gd(tmp_path)
        before = _leases_count()
        report = parity.parity_paths(paths, str(tmp_path))
        assert report["summary"]["files"] == 3
        assert _leases_count() == before, \
            (f"串行分支泄漏租约：调用后 {_leases_count()} "
             f"（基线 {before}）")
