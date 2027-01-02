"""SEE-1814 §SPEC-003：单文件串行 mutation 各形态的对外行为等价对照。

期望表取自收敛头 `90d1ebc5e098b9912966e15b702a283df118d4dd` 实测（方案探针
see1814_shape_probe.py 在收敛头导出上重跑，与 `dd462256` 基线输出逐形态
TOTAL_DIFF_CASES=0 后冻结）。本文件在重构前后都必须全绿：

- 只经公开名驱动与打桩：`cli.main` / `cli.cmd_mutation`、
  `executor.run_mutation` 与 `runner_batch.run_mutation`（同一个 spy 挂两处，
  因为重构前后串行面的核心桩点不同）、`perf.ask`；
- 路由与两径的判别用核心实参：串行入口面不传 `identity`，编排面传；
- 路由判定与 dry-run 无关（`cli_mutation_run.py:84-91`），统一用 dry-run
  过 plan 门；非 dry 形态用 `--select full`（免映射准备）。
"""
from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest




from godot_qa_toolkit import cli
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.gutexec.diagnostics_ledger import record
from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import hang_registry
from godot_qa_toolkit.mutation import host_wait
from godot_qa_toolkit.mutation import runner

GLOB = "res://tests/unit/save/"
MID = "calc.gd#add#1"


def _abundant():
    """期望表的水位：16 核充足快照（动态上限 D=6）。"""
    return {"sampled_at": time.time(), "mem_total_mib": 262144,
            "mem_available_mib": 240000,
            "mem_available_source": "memavailable",
            "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
            "load1": 0.0, "load5": 0.0, "cores": 16}


@pytest.fixture()
def serial_project(tmp_path, monkeypatch):
    """真实玩具工程 + 新鲜归属地图 + 固定水位快照。"""
    from tests.unit.attribution_fixtures import line_facts_map
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "project.godot").write_text("config_version=5\n")
    save = proj / "tests" / "unit" / "save"
    save.mkdir(parents=True)
    (save / "test_save.gd").write_text('preload("res://calc.gd")\n')
    target = proj / "calc.gd"
    target.write_text("extends Node\nfunc add(a, b):\n\treturn a + b\n"
                      "func sub(a, b):\n\treturn a - b\n")
    line_facts_map(proj, {"res://tests/unit/save/test_save.gd::test_save":
                          {"calc.gd": [3, 5]}})
    monkeypatch.setattr(perf, "sample_snapshot", _abundant)
    perf.reset_snapshot_cache()
    yield proj, target
    perf.reset_snapshot_cache()


@pytest.fixture()
def core(monkeypatch):
    """桩核心：记录实参并返回最小合法报告（dry-run 带 execution_plan）。"""
    calls: list = []

    def _spy(file_path, project_root, **kwargs):
        calls.append({"file": str(file_path), **kwargs})
        s = {"file": str(file_path), "mutants": 1, "killed": 1, "survived": 0,
             "timeout": 0, "kill_rate": 1.0}
        if kwargs.get("dry_run"):
            s["execution_plan"] = {"budget": {}}
            s["execution_plan_meta"] = {"plan_id": "stable-id"}
        return {"tool": "mutation", "ok": True, "summary": s, "failures": []}

    monkeypatch.setattr(runner_batch, "run_mutation", _spy)
    monkeypatch.setattr(executor, "run_mutation", _spy)
    return calls


@pytest.fixture()
def asks(monkeypatch):
    """perf.ask 调用序列：(entry, 是否预览, 首个单位数)。"""
    seq: list = []
    real_ask = perf.ask

    def _spy(req, **kw):
        units = req.get("units") or {}
        seq.append((req.get("entry"), bool(req.get("preview")),
                    next(iter(units.values()), None)))
        return real_ask(req, **kw)

    monkeypatch.setattr(perf, "ask", _spy)
    return seq


def _run(capsys, argv):
    """经 cli.main（含统一入口门）：入口门先持租约，串行面只复用窗口。"""
    rc = cli.main(["mutation", *argv])
    out = capsys.readouterr()
    return rc, json.loads(out.out), out.err


def _cmd(capsys, argv):
    """经 cli.cmd_mutation（无入口门、`_emit` 无计划可投影）：串行面
    必须自己取租约并写 `summary.perf`——这条路径才对「租约被删」有判别力。"""
    args = cli.build_parser().parse_args(["mutation", *argv])
    rc = cli.cmd_mutation(args)
    out = capsys.readouterr()
    return rc, json.loads(out.out), out.err


def _argv(target, proj, extra):
    return [str(target), "--project-root", str(proj), *extra]


# ---- 路由矩阵：串行入口面 / 编排面 --------------------------------------

@pytest.mark.parametrize("extra,lane", [
    ([], "orchestrated"),                         # 默认选面、jobs 缺省
    (["--select", "file"], "orchestrated"),       # select file、jobs 缺省
    (["--jobs", "1"], "orchestrated"),            # Y：默认选面显式 --jobs 1
    (["--jobs", "4"], "orchestrated"),
    (["--jobs", "1", "--select", "file"], "serial"),
    (["--jobs", "1", "--select", "full"], "serial"),
    (["--jobs", "1", "--tests", GLOB], "serial"),
    (["--jobs", "1", "--select", "fn", "--tests", GLOB], "serial"),
    (["--mutation", MID], "serial"),
    (["--mutation", MID, "--jobs", "1"], "serial"),
    (["--mutation", MID, "--jobs", "4"], "serial"),
    (["--lines", "3"], "serial"),
    (["--lines", "3", "--jobs", "1"], "serial"),
    (["--lines", "3,5", "--jobs", "4"], "serial"),
])
def test_routing_matrix(extra, lane, serial_project, core, capsys):
    proj, target = serial_project
    rc, doc, _ = _run(capsys, _argv(target, proj, ["--dry-run", *extra]))
    assert rc == 0 and doc["ok"] is True
    assert len(core) == 1
    assert ("identity" in core[0]) is (lane == "orchestrated")


# ---- dry-run：summary.perf 在场/缺席、档位、三处落点、stderr 行 ----------

@pytest.mark.parametrize("extra,entry,xperf,plan_lines", [
    (["--jobs", "1"], "mutation", True, 2),                       # Y
    (["--jobs", "1", "--select", "file"], "mutation_serial", False, 1),
    (["--jobs", "1", "--select", "full"], "mutation_serial", False, 1),
    (["--jobs", "1", "--tests", GLOB], "mutation_serial", False, 1),
    (["--mutation", MID], "mutation_serial", False, 1),
    (["--mutation", MID, "--jobs", "1"], "mutation_serial", False, 1),
    (["--mutation", MID, "--jobs", "4"], "mutation_serial", False, 1),
    (["--lines", "3"], "mutation_serial", False, 1),
    (["--lines", "3", "--jobs", "1"], "mutation_serial", False, 1),
    (["--lines", "3,5", "--jobs", "4"], None, False, 1),          # 卡尺 dry
])
def test_dry_run_summary_perf(extra, entry, xperf, plan_lines,
                              serial_project, core, asks, capsys):
    proj, target = serial_project
    rc, doc, err = _run(capsys, _argv(target, proj, ["--dry-run", *extra]))
    s = doc["summary"]
    assert rc == 0
    assert asks and all(preview for _, preview, _ in asks), asks   # 全预览
    assert not Path(os.environ["GQT_PERF_BUDGET_DIR"]).exists()    # 零账本
    if entry is None:
        assert "perf" not in s
    else:
        assert "perf" in s, f"dry 形态 {extra} 期望 summary.perf 在场，实际缺席"
        plan = s["perf"]["plan"]
        assert plan["entry"] == entry
        eff = plan["effective"]
        assert (eff["requested"], eff["granted"]) == (1, 1)
        if entry == "mutation_serial":
            assert ("mutation_serial", True, 1) in asks   # 串行面自己的预览
    assert ("perf" in (s.get("execution_plan") or {})) is xperf
    assert err.count("mutation: plan ") == plan_lines
    assert "mutation: prepare filling" not in err


# ---- 非 dry：单租约、jobs 恒 1、无信封装饰、stderr ----------------------

def test_non_dry_serial_single_lease(serial_project, core, asks, capsys):
    proj, target = serial_project
    rc, doc, err = _cmd(capsys, _argv(
        target, proj, ["--jobs", "1", "--select", "full"]))
    s = doc["summary"]
    assert rc == 0
    # 无入口门：串行面自己真问恰一次 mutation_serial（run 结束即释放）。
    assert [(e, p) for e, p, _ in asks] == [("mutation_serial", False)]
    assert "perf" in s, "串行非 dry 形态期望 summary.perf 在场，实际缺席"
    assert s["perf"]["plan"]["entry"] == "mutation_serial"
    assert (s["perf"]["plan"]["effective"]["requested"],
            s["perf"]["plan"]["effective"]["granted"]) == (1, 1)
    assert "jobs" in s, "串行非 dry 形态期望 summary.jobs 在场（入口缺省填充）"
    assert s["jobs"] == 1
    for decorated in ("disk_delta_bytes", "stage_reconciliation",
                      "stage_timings", "eta_dynamic"):
        assert decorated not in s
    assert err.count("mutation: plan ") == 1
    assert "mutation: prepare filling" not in err
    assert core[0]["timing_store"] is not None and "identity" not in core[0]
    leases = Path(os.environ["GQT_PERF_BUDGET_DIR"]) / "leases"
    assert not leases.exists() or not list(leases.iterdir())


def test_serial_entry_overwrites_core_perf_block(serial_project, monkeypatch,
                                                 capsys):
    """入口持真租约时对核心已带的 perf 块是覆盖写：summary.perf 必须换成
    入口披露（plan.entry == mutation_serial），不得保留核心块。核心桩故意
    返回已带 perf 键的 summary，复现 `--mutation ""` 边界形态下「核心按
    实参值自写 perf、入口按旗标持租约」的共存——setdefault 形态在此分叉。"""
    proj, target = serial_project

    def _core(file_path, project_root, **kwargs):
        return {"tool": "mutation", "ok": True,
                "summary": {"file": str(file_path), "mutants": 1,
                            "perf": {"plan": {"entry": "stub_core"}}},
                "failures": []}

    monkeypatch.setattr(runner_batch, "run_mutation", _core)
    monkeypatch.setattr(executor, "run_mutation", _core)
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--jobs", "1", "--select", "full"]))
    s = doc["summary"]
    assert rc == 0
    assert "perf" in s, "串行非 dry 形态期望 summary.perf 在场，实际缺席"
    assert s["perf"]["plan"]["entry"] == "mutation_serial"
    assert s["perf"] != {"plan": {"entry": "stub_core"}}


# ---- 旗标透传（串行面 → 核心实参逐键） ----------------------------------

def test_serial_flags_passthrough(serial_project, core, capsys):
    proj, target = serial_project
    _run(capsys, _argv(target, proj, [
        "--dry-run", "--mutation", MID, "--no-kill-bail",
        "--break-on-baseline-failure", "--no-reuse-coverage",
        "--worker-channel", "--mutate-all", "--select", "fn",
        "--budget", "7", "--timeout", "30", "--timeout-factor", "1.5",
        "--mutation-warning", "9"]))
    k = core[0]
    assert k["select_ids"] == [MID] and k["select_lines"] is None
    assert k["jobs"] is None and k["dry_run"] is True
    assert k["kill_bail"] is False and k["break_on_baseline_failure"] is True
    assert k["baseline_break_trigger"] == "--break-on-baseline-failure"
    assert k["reuse_coverage"] is False and k["worker_channel"] is True
    assert k["mutate_all"] is True and k["select_mode"] == "fn"
    assert (k["budget"], k["timeout_s"], k["timeout_factor"],
            k["mutation_warning"]) == (7, 30, 1.5, 9)
    assert k["tests_glob"] is None and "identity" not in k
    assert k["command_started_monotonic"] is not None and k["precomputed_plan"]
    assert k["file"] == str(target)
    assert k["timing_store"] is None  # dry 不构造 TimingStore（SEE-1356 L1）


def test_caliper_passes_jobs_and_lines(serial_project, core, capsys):
    proj, target = serial_project
    _run(capsys, _argv(target, proj, ["--dry-run", "--lines", "3,5",
                                      "--jobs", "4"]))
    assert core[0]["select_lines"] == [3, 5] and core[0]["jobs"] == 4
    assert core[0]["select_ids"] is None


# ---- run 从零与尾投影（核心在 run 内进面的诊断/等待解析要投影进 summary）--

def test_serial_entry_resets_then_projects(serial_project, monkeypatch, capsys):
    from godot_qa_toolkit.mutation import run_lifecycle
    proj, target = serial_project
    seen: dict = {}
    real_reset = run_lifecycle.reset_run_state
    resets: list = []

    def _counting_reset(project_root):
        resets.append(project_root)
        return real_reset(project_root)

    def _core(file_path, project_root, **kwargs):
        record([{"source": "godot", "level": "error",
                 "text": "SCRIPT ERROR: x"}], "mutation")
        host_wait.adopt_resolution({"ms": 120000, "source": "default",
                                    "samples": 0})
        return {"tool": "mutation", "ok": True,
                "summary": {"file": str(file_path), "mutants": 1},
                "failures": []}

    monkeypatch.setattr(run_lifecycle, "reset_run_state", _counting_reset)
    monkeypatch.setattr(runner_batch, "run_mutation", _core)
    monkeypatch.setattr(executor, "run_mutation", _core)
    rc, doc, _ = _run(capsys, _argv(
        target, proj, ["--dry-run", "--jobs", "1", "--select", "full"]))
    s = doc["summary"]
    assert rc == 0
    assert len(resets) == 1                          # 串行面入口 run 从零恰一次
    assert s["gut_diagnostics"] == [
        {"source": "godot", "level": "error", "text": "SCRIPT ERROR: x"}]
    assert s["host_wait"] == {"ms": 120000, "source": "default",
                              "samples": 0}


def test_serial_entry_projects_hang_events(serial_project, monkeypatch, capsys):
    """§SPEC-003 三键齐备：本轮登记表行经尾投影进 summary.hang_events，
    串行入口先绑定登记表运行号（reset_run_state 的 configure）。"""
    proj, target = serial_project
    seen: dict = {}

    def _core(file_path, project_root, **kwargs):
        seen["run_id"] = hang_registry.run_id()
        hang_registry.record(
            SimpleNamespace(stable_id="s#0", scope_id="sc"),
            channel="cold", selection="dir",
            face=host_wait.face_key("res://tests/"),
            scope_hash="h", target="res://x.gd")
        return {"tool": "mutation", "ok": True,
                "summary": {"file": str(file_path), "mutants": 1},
                "failures": []}

    monkeypatch.setattr(runner_batch, "run_mutation", _core)
    monkeypatch.setattr(executor, "run_mutation", _core)
    hang_registry.reset_local()
    host_wait.reset_history()
    try:
        rc, doc, _ = _run(capsys, _argv(
            target, proj, ["--dry-run", "--jobs", "1", "--select", "full"]))
        s = doc["summary"]
        assert rc == 0
        assert seen["run_id"], "串行入口必须绑定登记表运行号（§SPEC-023(c)）"
        events = s.get("hang_events")
        assert events and events[0]["site"] == "s#0", s
    finally:
        hang_registry.reset_local()
        host_wait.reset_history()


def test_no_face_when_accumulators_empty(serial_project, core, capsys):
    proj, target = serial_project
    rc, doc, _ = _run(capsys, _argv(
        target, proj, ["--dry-run", "--jobs", "1", "--select", "full"]))
    assert rc == 0
    assert "gut_diagnostics" not in doc["summary"]   # 无诊断零键增量
    assert "host_wait" not in doc["summary"]         # 无解析零键增量


# ---- 预算失败信封（具名、exit 1、stdout 单 JSON） ------------------------

def test_budget_unavailable_named_envelope(serial_project, monkeypatch, capsys):
    """预算目录不可用 → 具名信封 exit 1、failures[0].reason =
    budget_unavailable（绝不无账降级）。"""
    proj, target = serial_project
    blocker = proj / "blocker"
    blocker.write_text("not a dir")
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
    monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--jobs", "1", "--select", "full"]))
    assert rc == 1
    assert doc["ok"] is False
    assert doc["failures"][0]["reason"] == "budget_unavailable"


def test_budget_wait_timeout_named_envelope(serial_project, monkeypatch,
                                            capsys):
    """预算等待超限 → 具名信封 exit 1、failures[0].reason =
    budget_wait_timeout（出口转换既有接线承担）。"""
    proj, target = serial_project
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
        "quota": {"mem_mib": 0, "cpu_weight": 0, "reserve_mib": 2354,  # pin: implementation-behavior: 串行等价预算超时信封配额预留 2354 权重 12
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
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--jobs", "1", "--select", "full"]))
    assert rc == 1
    assert doc["ok"] is False
    assert doc["failures"][0]["reason"] == "budget_wait_timeout"


# ---- 卡尺并行与钳串行（真 runner；并行面桩 run_parallel，钳串行桩 GUT） --

def test_caliper_parallel_requested_jobs_via_cli(serial_project, monkeypatch,
                                                 capsys):
    """多位点 `--lines` × 显式 `--jobs 4` 非 dry 走 runner 内
    caliper_parallel.run_parallel，requested_jobs == 4；卡尺面不持串行
    租约（串行面不写 summary.perf）。"""
    from godot_qa_toolkit.mutation import caliper_parallel
    proj, target = serial_project
    calls = []

    def fake_parallel(**kw):
        calls.append(kw)
        return {"tool": "mutation", "ok": True,
                "summary": {"chunk_slices": 2, "jobs": 2}, "failures": []}

    monkeypatch.setattr(caliper_parallel, "run_parallel", fake_parallel)
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--lines", "3,5", "--jobs", "4", "--select", "full"]))
    assert rc == 0
    assert len(calls) == 1
    assert calls[0]["requested_jobs"] == 4
    assert calls[0]["select_mode"] == "full"
    assert "perf" not in doc["summary"]


def test_caliper_clamped_serial_discloses(serial_project, monkeypatch, capsys):
    """`--lines` × `--jobs 4` 的并行层返回 None（基线脏/中止形态）退回
    串行面：具名披露 jobs_limit_reason == caliper_serial，summary.perf
    携带 mutation 池档计划（requested 4，预览口径）。变异执行吃 conftest
    的 stub Godot（快车道进程账零真引擎）；rc == 1 系玩具工程缺 import
    cache 被 shadow slot provisioning 拒绝，与引擎无关。"""
    from godot_qa_toolkit.mutation import caliper_parallel
    proj, target = serial_project
    monkeypatch.setattr(caliper_parallel, "run_parallel", lambda **kw: None)
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--lines", "3,5", "--jobs", "4", "--select", "full"]))
    s = doc["summary"]
    assert rc == 1 and doc["ok"] is False      # rc==1 成因：玩具工程缺
    # import cache 被 shadow slot provisioning 拒绝，与 stub 引擎无关
    assert "jobs_limit_reason" in s, "钳串行形态期望 jobs_limit_reason 在场，实际缺席"
    assert s["jobs_limit_reason"] == "caliper_serial"
    assert "perf" in s, "钳串行形态期望 summary.perf 在场，实际缺席"
    assert s["perf"]["plan"]["entry"] == "mutation"
    assert s["perf"]["plan"]["effective"]["requested"] == 4


# ---- 卡尺判定边界（`--mutation ""` 不随 select_ids 真值折叠） ------------

def test_caliper_boundary_empty_mutation_holds_serial_lease(
        serial_project, core, asks, capsys):
    """`--mutation "" --lines L --jobs 4`：按旗标出现判非卡尺面，仍持
    `mutation_serial` 真租约；`select_ids` 按真值折叠为 None、`select_lines`
    与 `jobs` 原值透传。"""
    proj, target = serial_project
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--mutation", "", "--lines", "3,5", "--jobs", "4",
                       "--select", "full"]))
    assert rc == 0
    assert ("mutation_serial", False, 1) in asks      # 真 ask（非预览）
    k = core[0]
    assert k["select_ids"] is None
    assert k["select_lines"] == [3, 5] and k["jobs"] == 4
    assert "perf" in doc["summary"], "`--mutation \"\"` 边界期望 summary.perf 在场，实际缺席"
    assert doc["summary"]["perf"]["plan"]["entry"] == "mutation_serial"


def test_serial_entry_request_fields(serial_project, core, monkeypatch, capsys):
    """串行入口发出的 `mutation_serial` 请求逐键钉住（perf.ask 公开缝）：
    units 恒 engine:1、timeout_s 缺省归一 600、project_root 原值透传。"""
    proj, target = serial_project
    reqs: list = []
    real_ask = perf.ask

    def _spy(req, **kw):
        reqs.append(dict(req))
        return real_ask(req, **kw)

    monkeypatch.setattr(perf, "ask", _spy)
    rc, doc, _ = _cmd(capsys, _argv(
        target, proj, ["--jobs", "1", "--select", "full"]))
    assert rc == 0
    assert reqs and reqs[0]["entry"] == "mutation_serial"
    assert reqs[0]["units"] == {"engine": 1}
    assert reqs[0]["timeout_s"] == 600
    assert reqs[0]["project_root"] == str(proj)


# ---- 多目标 selecting：派发层错误信封 ------------------------------------

def test_multi_target_selecting_error_envelope(serial_project, core, capsys):
    """两个位置目标 + `--mutation`：派发层错误信封（exit 1、单 JSON、不调核心）。
    须带 `--select full` 过 plan/P1 门——默认选面下 dry-run 会先 plan_only
    早退（rc 0）、非 dry 会 prepare_required 或进地图续新，都到不了派发层。"""
    proj, target = serial_project
    other = proj / "other.gd"
    other.write_text(target.read_text())
    rc, doc, _ = _run(capsys, [
        str(target), str(other), "--project-root", str(proj),
        "--select", "full", "--dry-run", "--mutation", MID])
    assert rc == 1 and core == []
    assert doc["ok"] is False
    assert doc["summary"] == {
        "files": [str(target), str(other)],
        "error": "--mutation/--lines target a single file"}
    assert doc["failures"] == [{
        "reason": "--mutation/--lines require exactly one target file"}]
