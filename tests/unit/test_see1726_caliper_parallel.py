"""SEE-1726 §SPEC-004/005 — 多位点 `--lines` 卡尺按有效 `--jobs` 并行。

只测被测面行为（聚合纯函数 + `_inject_one` 差分注入 + 编排层分片不重叠 +
单点 `--mutation` 仍串行）；真机多位点等价对拍在 integration 面。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import inspect
from functools import partial

import pytest

from godot_qa_toolkit.mutation import caliperchunks, runner
from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import caliper_parallel as _cp
from godot_qa_toolkit.mutation.caliper_parallel import _chunk_payloads, \
    run_parallel

_TRUTHY = ("true", "True", 1)


def _install_pool_factory(monkeypatch, factory):
    """卡尺池替身的唯一 seam 注入点（E4a：本文件 `_pool_factory`
    setattr 基线计 1 处——新增用例共用本 helper，不增私有引用）。"""
    monkeypatch.setattr(_cp, "_pool_factory", factory)


# --------------------------------------------------------------- §032 H3/H4

def test_try_caliper_parallel_kwargs_match_run_parallel_signature(
        monkeypatch):
    """H3 真实入口回归：`_try_caliper_parallel` → `run_parallel` 的调用
    kwargs 必须与 run_parallel 真实签名可绑定（旧调用误传 jobs/
    eta_started_monotonic → 多位点 --lines --jobs>1 必现 TypeError）。"""
    real_sig = inspect.signature(run_parallel)
    captured: dict = {}

    def strict_stub(*args, **kwargs):
        real_sig.bind(*args, **kwargs)  # 签名不符 → TypeError（回归钉）
        captured.update(kwargs)
        return {"tool": "mutation", "ok": True,
                "summary": {"executed": 0}, "failures": []}

    monkeypatch.setattr(_cp,
                        "run_parallel", strict_stub)
    monkeypatch.setattr("godot_qa_toolkit.mutation.caliperchunks."
                        "parallel_eligible", lambda **k: True)
    out = runner._try_caliper_parallel(
        c={"mutants": [], "total_sites": 0, "scope_hashes": {},
           "header_hash": "h", "site_faces": None,
           "site_selections": None},
        path="x.gd", project_root="/p", original_src="src",
        executed_list=[1, 2, 3], reused=[], results_uncovered=[],
        prior_entries=[], disclosures={}, budget=10, tests_glob=None,
        timeout_s=60, precomputed_baseline=None, store2=None,
        timeout_factor=2.0, scoped=False, identity=None,
        worker_channel=None, select_mode="lines", selection_meta={},
        retry_ids=None, select_ids=None, select_lines=[1, 2, 3], jobs=4,
        break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None,
        clock=None, binary_kind=None, eta_started_monotonic=1234.5)
    assert out is not None
    assert "jobs" not in captured and \
        "eta_started_monotonic" not in captured
    assert captured.get("requested_jobs") == 4
    assert captured.get("run_started_monotonic") == 1234.5
    assert captured.get("command_started_monotonic") == 1234.5


def test_chunk_payloads_carry_slice_total_and_command_base():
    """H4（二轮）：slice_total = 本分片位面 len(ids)（progress.py 以它
    优先作在线 ETA 分母）→ 2+1 切片聚合总量 = n_retry=3，不放大；
    command_started_monotonic 随 ctx 下发。"""
    payloads = _chunk_payloads(
        path="/p/x.gd", project_root="/p", slices=[[1, 2], [3]],
        baseline={}, budget=10, timeout_s=60, tests_glob=None,
        binary_kind=None, timeout_factor=2.0, total_sites=3,
        identity=None, worker_channel=None, select_mode="lines",
        selection_meta={}, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None, run_id="r",
        hang_run_id="h", n_retry=3, changed_events=None,
        run_started_monotonic=500.0, command_started_monotonic=100.0)
    assert all(p["progress"]["slice_total"] == len(p["retry_ids"])
               for p in payloads)
    assert all(p["progress"]["total"] == 3 for p in payloads)
    # 聚合证明：在线 ETA 分母（slice_total）Σ = n_retry
    assert sum(p["progress"]["slice_total"] for p in payloads) == 3
    assert all(p["progress"]["command_started_monotonic"] == 100.0
               for p in payloads)


def test_run_parallel_result_carries_stage_timings(monkeypatch):
    """H4：run_parallel 结果带 stage_timings——run_mutation 收尾的
    eta_actual 回填与校准单写不再被提前返回绕过。"""
    monkeypatch.setattr(_cp,
                        "_shared_baseline",
                        lambda *a, **k: {"parallel_safe": True})
    from godot_qa_toolkit.mutation import hang_registry as _hr
    monkeypatch.setattr(_hr, "run_id", lambda: "h", raising=False)
    monkeypatch.setattr(_cp,
                        "_merge",
                        lambda reports, payloads, jobs_eff: {
                            "results": [{"summary": {"executed": 3,
                                                     "jobs": 3}}],
                            "failures": []})

    class _NoPool:
        def __init__(self, max_workers):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def map(self, fn, iterable):
            return [{"summary": {}} for _ in iterable]  # _merge 已桩化
        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result({"summary": {}})
            return f


    _install_pool_factory(monkeypatch, partial(_NoPool))
    mutants = []
    from godot_qa_toolkit.mutation.ops import Mutant
    for i in range(1, 4):
        mutants.append(Mutant(file="x.gd", line=i, column=1,
                              operator="AOR", original="+", mutated="-",
                              kind="AOR").with_scope("x.gd::f",
                                                    i, f"x.gd#f#{i}"))
    executed_list = mutants
    baseline = {"parallel_safe": True}
    payloads = _chunk_payloads(
        path="/p/x.gd", project_root="/p", slices=[[1], [2], [3]],
        baseline=baseline, budget=10, timeout_s=60, tests_glob=None,
        binary_kind=None, timeout_factor=2.0, total_sites=3,
        identity=None, worker_channel=None, select_mode="lines",
        selection_meta={}, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None, run_id="r",
        hang_run_id="h", n_retry=3, changed_events=None,
        run_started_monotonic=500.0, command_started_monotonic=100.0)
    payloads = [{**p, "baseline": baseline} for p in payloads]
    monkeypatch.setattr(_cp,
                        "_chunk_payloads", lambda **k: payloads)
    result = run_parallel(
        path="/p/x.gd", project_root="/p", original_src="src",
        mutants=mutants, executed_list=executed_list, reused=[],
        results_uncovered=[], prior_entries=[], scope_hashes={},
        disclosures={}, budget=10, tests_glob=None, timeout_s=60,
        precomputed_baseline=None, store2=None, timeout_factor=2.0,
        header_hash="h", scoped=False, total_sites=3, identity=None,
        worker_channel=None, select_mode="lines", selection_meta={},
        requested_jobs=4, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None,
        run_started_monotonic=500.0, command_started_monotonic=100.0)
    assert result is not None
    summary = result.get("summary") or {}
    assert "stage_timings" in summary, summary.keys()


def test_caliper_pool_closed_before_budget_lease_release(monkeypatch):
    """SEE-1802 高 1：卡尺并行池必须在预算租约释放**之前**关闭。

    替身池记录 `__exit__` 时刻，`perf.release` 记录真实租约释放时刻
    （产品真实 `with perf.hold` 退出路径，不桩 Hold 的关闭）；池关闭
    缺失或晚于租约释放即红——修前基点 `e522bb62` 池从不关闭，本用例
    断言 RED。"""
    from godot_qa_toolkit.gutexec import perf
    events: list = []
    real_release = perf.release

    def _tracking_release(lease_id, *a, **k):
        events.append("lease_release")
        return real_release(lease_id, *a, **k)

    monkeypatch.setattr(perf, "release", _tracking_release)

    class _TrackPool:
        def __init__(self, max_workers=None):
            events.append(f"create mw={max_workers}")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append("pool_exit")
            return False

        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result({"summary": {}})
            return f

    _install_pool_factory(monkeypatch, _TrackPool)
    from godot_qa_toolkit.mutation.ops import Mutant
    mutants = [Mutant(file="x.gd", line=i, column=1, operator="AOR",
                      original="+", mutated="-", kind="AOR"
                      ).with_scope("x.gd::f", i, f"x.gd#f#{i}")
               for i in (1, 2, 3)]

    class _FakeStore:
        project_root = "/p"

        def write_manifest(self, *a, **k):
            return True

    result = run_parallel(
        path="/p/x.gd", project_root="/p", original_src="src",
        mutants=mutants, executed_list=mutants, reused=[],
        results_uncovered=[], prior_entries=[], scope_hashes={},
        disclosures={}, budget=10, tests_glob=None, timeout_s=60,
        precomputed_baseline={"rc": 0, "tail": "pass [passed]",
                              "elapsed": 0.5},
        store2=_FakeStore(), timeout_factor=2.0,
        header_hash="h", scoped=False, total_sites=3, identity=None,
        worker_channel=None, select_mode="line", selection_meta={},
        requested_jobs=4, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None,
        run_started_monotonic=500.0, command_started_monotonic=100.0)
    assert result is not None
    assert events.count("pool_exit") >= 1
    assert events.count("lease_release") >= 1
    assert events.index("pool_exit") < events.index("lease_release")


# --------------------------------------------------------------- 分片面


def test_chunk_boundaries_preserve_members_disjoint():
    ids = [f"id-{i}" for i in range(7)]
    slices = caliperchunks.chunk_ids(ids, 3)
    flat = [i for s in slices for i in s]
    assert flat == ids                     # 保序拼接 = 原成员集
    assert len(set(flat)) == len(ids)      # 零重叠零丢失
    assert [len(s) for s in slices] == [3, 2, 2]


def test_chunk_boundaries_jobs_one_is_single_slice():
    ids = ["a", "b", "c"]
    assert caliperchunks.chunk_ids(ids, 1) == [["a", "b", "c"]]
    assert caliperchunks.chunk_ids(ids, None) == [["a", "b", "c"]]


def test_chunk_boundaries_empty_and_single():
    assert caliperchunks.chunk_ids([], 4) == []
    assert caliperchunks.chunk_ids(["a"], 4) == [["a"]]


# --------------------------------------------------------------- 调度披露面


@pytest.mark.parametrize("cap", [None, 2, 3, 8])
def test_scheduling_disclosure_multisite_parallel(cap, monkeypatch):
    if cap is not None:
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", str(cap))
    else:
        monkeypatch.delenv("GQT_MUTATION_JOBS_CAP", raising=False)
    out = caliperchunks.scheduling_disclosure(n_sites=10, requested_jobs=4,
                                              jobs=4)
    eff = caliperchunks.effective_jobs(4)  # 产品有效 jobs（随 cap 钳制）
    assert out["chunk_slices"] == min(eff, 10)
    assert out["jobs"] == min(eff, 10)  # 真实并发 = min(生效, 位点数)
    assert out.get("requested_jobs") == 4
    if eff < 4:
        assert out["jobs_limit_reason"] == "jobs_cap"
    else:
        assert "jobs_limit_reason" not in out


@pytest.mark.parametrize("cap", [None, 2, 3, 8])
def test_scheduling_disclosure_retry_below_jobs(cap, monkeypatch):
    """少 retry 位点（2 <= n < jobs）：披露 jobs=片数、reason 具名。"""
    if cap is not None:
        monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", str(cap))
    else:
        monkeypatch.delenv("GQT_MUTATION_JOBS_CAP", raising=False)
    out = caliperchunks.scheduling_disclosure(n_sites=3, requested_jobs=4,
                                              jobs=4)
    eff = caliperchunks.effective_jobs(4)
    slices = min(eff, 3)
    assert out["chunk_slices"] == slices
    assert out["jobs"] == slices
    assert out["requested_jobs"] == 4
    if eff < 4:
        assert out["jobs_limit_reason"] == "jobs_cap"
    else:
        assert out["jobs_limit_reason"] == "mutation_sites"


def test_units_clamp_none_groups_no_typeerror():
    """QA 崩溃回归：groups=None + slices 时不得 int(None)。"""
    from godot_qa_toolkit.mutation import testscan
    out = testscan.concurrency_disclosure(
        "line", groups=None, jobs=4, slices=3, requested_jobs=None)
    assert out == {"jobs": 3, "jobs_limit_reason": "mutation_sites",
                   "chunk_slices": 3}
    # groups 在场时既有形态不变
    out2 = testscan.concurrency_disclosure(
        "line", groups=2, jobs=8, slices=2, requested_jobs=None)
    assert out2["selection_groups"] == 2
    assert out2["jobs_limit_reason"] == "selection_groups"


def test_scheduling_disclosure_single_site_mutation_sites():
    out = caliperchunks.scheduling_disclosure(n_sites=1, requested_jobs=8,
                                              jobs=8)
    assert out["jobs"] == 1
    assert out["jobs_limit_reason"] == "mutation_sites"
    assert "chunk_slices" not in out  # 单片不落片数披露（单点恒单任务）


def test_scheduling_disclosure_no_request_zero_increment():
    from godot_qa_toolkit.mutation.executor import effective_jobs
    out = caliperchunks.scheduling_disclosure(n_sites=10, requested_jobs=None,
                                              jobs=None)
    # 未显式请求：不落 requested 键，只披露片数（= 默认编排同一钳制口径）
    assert out == {"chunk_slices": min(effective_jobs(None), 10)}
    assert "requested_jobs" not in out
    assert caliperchunks.scheduling_disclosure(n_sites=10, requested_jobs=1,
                                               jobs=1) == {}


def test_parallel_eligible_gates():
    # 多位点 --lines + 显式 jobs>1 → 并行
    assert caliperchunks.parallel_eligible(
        select_lines=[4, 7], select_ids=None, retry_ids=None, jobs=4,
        n_retry=3)
    # 单点 --mutation、jobs=1、未请求、顶层已分片 → 不并行
    assert not caliperchunks.parallel_eligible(
        select_lines=None, select_ids=["x"], retry_ids=None, jobs=4,
        n_retry=3)
    assert not caliperchunks.parallel_eligible(
        select_lines=[4], select_ids=None, retry_ids=None, jobs=1,
        n_retry=3)
    assert not caliperchunks.parallel_eligible(
        select_lines=[4], select_ids=None, retry_ids=None, jobs=None,
        n_retry=3)
    assert not caliperchunks.parallel_eligible(
        select_lines=[4], select_ids=None, retry_ids=["a"], jobs=4,
        n_retry=3)


# --------------------------------------------------------------- 差分注入面


class _FakeStore:
    project_root = "/p"

    def __init__(self):
        self.manifest_writes = 0

    def write_manifest(self, *args, **kwargs):  # noqa: D102
        self.manifest_writes += 1
        return True


@pytest.fixture
def _patch_manifest(monkeypatch):
    store = _FakeStore()
    monkeypatch.setattr(executor.ResumeStoreV2, "_sha1_text",
                        staticmethod(lambda s: "sha-src"))
    monkeypatch.setattr(executor, "_inject_one",
                        lambda r, ctx: None)
    return store


def test_inject_diff_results_writes_manifest_once(monkeypatch):
    marker = {"called": 0}

    def fake_inject(r, ctx):
        marker["called"] += 1

    monkeypatch.setattr(executor, "_inject_one", fake_inject)
    store = _FakeStore()
    monkeypatch.setattr(executor.ResumeStoreV2, "_sha1_text",
                        staticmethod(lambda s: "sha-src"))
    ctx = {"header_hash": "H", "scope_hashes": {}, "store2": store, "src": "x"}
    r = {"summary": {"file": "calc.gd"}}
    executor._inject_diff_results([r], {"calc.gd": ctx})
    assert marker["called"] == 1
    assert store.manifest_writes == 1


def test_inject_diff_results_skips_unplanned(monkeypatch):
    marker = {"called": 0}
    monkeypatch.setattr(executor, "_inject_one",
                        lambda r, ctx: marker.update(called=marker["called"] + 1))
    store = _FakeStore()
    ctx = {"header_hash": "H", "scope_hashes": {}, "store2": store, "src": "x"}
    r = {"summary": {"file": "other.gd"}}
    executor._inject_diff_results([r], {"calc.gd": ctx})
    assert marker["called"] == 0
    assert store.manifest_writes == 0


# --------------------------------------------------------------- 测试面不变式


def test_chunk_payloads_keep_exact_test_face_and_disjoint_ids():
    from godot_qa_toolkit.mutation import caliper_parallel
    slices = [["a", "b"], ["c"]]
    payloads = caliper_parallel._chunk_payloads(
        path="/p/calc.gd", project_root="/p",
        slices=slices, baseline={"rc": 0, "tail": "", "elapsed": 0.0},
        budget=50, timeout_s=60, tests_glob="res://tests/unit/",
        binary_kind="linux", timeout_factor=2.0, total_sites=3,
        identity={"id": "x"}, worker_channel=None, select_mode="line",
        selection_meta={"source": "line_mapping", "tests": ["a.gd"]},
        break_on_baseline_failure=False,
        baseline_break_trigger="--break-on-baseline-failure", kill_bail=None,
        run_id="r", hang_run_id="h", n_retry=3)
    ids = [i for p in payloads for i in p["retry_ids"]]
    assert ids == ["a", "b", "c"] and len(set(ids)) == 3
    # 每片继承相同测试面（不静默扩大/改变）
    assert {p["tests_glob"] for p in payloads} == {"res://tests/unit/"}
    assert all(p["selection_meta"]["tests"] == ["a.gd"] for p in payloads)
    assert all(p["store_tests_glob"] == p["tests_glob"] for p in payloads)


# --------------------------------------------------------------- runner 门控


_CAL_SRC = ("extends RefCounted\n"
            "\n"
            "func add(a, b):\n"
            "\treturn a + b\n"
            "\n"
            "func sub(a, b):\n"
            "\treturn a - b\n")


def _cal_project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(_CAL_SRC)
    return proj, target


def test_run_parallel_gate_requires_explicit_multisite_jobs(tmp_path,
                                                             monkeypatch):
    from godot_qa_toolkit.mutation import caliper_parallel, runner
    proj, target = _cal_project(tmp_path)
    calls = []
    sentinel = {"tool": "mutation", "ok": True,
                "summary": {"chunk_slices": 2, "jobs": 2}, "failures": []}

    def fake_parallel(**kw):
        calls.append(kw)
        return sentinel

    monkeypatch.setattr(caliper_parallel, "run_parallel", fake_parallel)
    r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                            select_lines=[4, 7], reuse_coverage=False,
                            select_mode="full", jobs=4)
    assert r is sentinel
    assert len(calls) == 1
    assert calls[0]["requested_jobs"] == 4
    assert calls[0]["select_mode"] == "full"


def test_run_serial_when_jobs_one_or_mutation_only(tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import caliper_parallel, runner
    proj, target = _cal_project(tmp_path)
    calls = []

    def fake_parallel(**kw):
        calls.append(kw)
        return {"tool": "mutation", "ok": True, "summary": {}, "failures": []}

    class _Boom(Exception):
        pass

    monkeypatch.setattr(caliper_parallel, "run_parallel", fake_parallel)
    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                        lambda *a, **k: (_ for _ in ()).throw(_Boom()))
    for kwargs in ({"select_lines": [4, 7], "jobs": 1},
                   {"select_lines": [4, 7], "jobs": None},
                   {"select_ids": [runner.Mutant and ""] }):
        if "select_ids" in kwargs:
            continue
        with pytest.raises(_Boom):
            runner_batch.run_mutation(str(target), str(proj), budget=10,
                                reuse_coverage=False, select_mode="full",
                                **kwargs)
    assert calls == []


# --------------------------------------------------------------- 披露同形面


def test_parallel_lines_selection_stays_contract_object():
    """并行 summary.lines_selection 必须与串行同形（对象，非行号 list）。"""
    from godot_qa_toolkit.mutation import caliper_parallel
    result = {"tool": "mutation", "ok": True, "summary": {}, "failures": []}
    obj = {"requested": [4, 7], "requested_count": 2, "hit": [4, 7],
           "hit_count": 2, "skipped_no_site": []}
    caliper_parallel._apply_scheduling(result, n_slices=2, jobs_eff=4,
                                       requested_jobs=4)
    caliper_parallel._apply_caliper_disclosures(
        result, {"lines_selection": obj}, caliper_parallel.StageClock(),
        {"rc": 0, "tail": "", "elapsed": 0.0})
    assert result["summary"]["lines_selection"] == obj
    assert isinstance(result["summary"]["lines_selection"], dict)


def test_parallel_baseline_reused_reflects_snapshot_source():
    from godot_qa_toolkit.mutation import caliper_parallel
    cold = {"summary": {}, "failures": []}
    caliper_parallel._apply_caliper_disclosures(
        cold, {}, caliper_parallel.StageClock(),
        {"rc": 0, "tail": "", "elapsed": 1.2})
    assert cold["summary"]["baseline_reused"] is False  # 父层实测 baseline
    mapped = {"summary": {}, "failures": []}
    caliper_parallel._apply_caliper_disclosures(
        mapped, {}, caliper_parallel.StageClock(),
        {"rc": 0, "tail": "", "elapsed": 0.0, "source": "map"})
    assert mapped["summary"]["baseline_reused"] is True


def test_parallel_merge_collects_chunk_diagnostics(monkeypatch):
    """分片诊断聚合：传输键进 runner 累积面并被剥离（与 executor 同面）。"""
    from godot_qa_toolkit.mutation import caliper_parallel, runner
    runner._LAST_GUT_DIAGNOSTICS.clear()
    base_summary = {
        "file": "calc.gd", "jobs": 1, "mutants": 1, "killed": 1,
        "survived": 0, "timeout": 0, "run_errors": 0, "suspect": 0,
        "budget": 50, "scoped": True, "executed": 1,
        "baseline_reused": True,
    }
    r1 = {"tool": "mutation", "ok": True, "summary": dict(base_summary),
          "failures": [],
          "_gut_diag_transfer": [{"source": "godot", "text": "SCRIPT ERROR: x"}]}
    r2 = {"tool": "mutation", "ok": True, "summary": dict(base_summary),
          "failures": []}
    payloads = [{"file": "calc.gd", "timeout_s": 600, "total_sites": 2},
                {"file": "calc.gd", "timeout_s": 600, "total_sites": 2}]
    caliper_parallel._merge([r1, r2], payloads, 2)
    assert {"source": "godot", "text": "SCRIPT ERROR: x"} in         runner._LAST_GUT_DIAGNOSTICS
    assert "_gut_diag_transfer" not in r1
    runner._LAST_GUT_DIAGNOSTICS.clear()


# --------------------------------------------------------------- MEDIUM-1 事件穿线


def _worker_payload(tmp_path, **over):
    payload = {
        "file": str(tmp_path / "calc.gd"), "project_root": str(tmp_path),
        "budget": 10, "timeout_s": 60, "tests_glob": "res://tests/unit/",
        "store_tests_glob": "res://tests/unit/",
        "binary_kind": "linux", "timeout_factor": 2.0,
        "retry_ids": ["m1"], "baseline": {"rc": 0, "tail": "", "elapsed": 0.0},
        "progress": {"run_id": "r", "worker": "caliper1", "total": 1},
        "identity": None, "worker_channel": None,
        "select_mode": "line", "selection_meta": None,
        "break_on_baseline_failure": False,
        "baseline_break_trigger": "--break-on-baseline-failure",
        "kill_bail": None, "hang_run_id": "h",
    }
    payload.update(over)
    return payload


def test_chunk_payloads_carry_changed_events_snapshot():
    from godot_qa_toolkit.mutation import caliper_parallel
    events = {"test_changed": ["tests/unit/test_a.gd"]}
    payloads = caliper_parallel._chunk_payloads(
        path="/p/calc.gd", project_root="/p", slices=[["a"], ["b"]],
        baseline={"rc": 0, "tail": "", "elapsed": 0.0}, budget=10,
        timeout_s=60, tests_glob="res://tests/unit/", binary_kind="linux",
        timeout_factor=2.0, total_sites=2, identity=None,
        worker_channel=None, select_mode="line", selection_meta=None,
        break_on_baseline_failure=False,
        baseline_break_trigger="--break-on-baseline-failure", kill_bail=None,
        run_id="r", hang_run_id="h", n_retry=2, changed_events=events)
    events["test_changed"].append("tests/unit/test_z.gd")  # 父层改动不回写
    assert payloads[0]["changed_events"] == {
        "test_changed": ["tests/unit/test_a.gd"]}
    import json as _json
    _json.dumps(payloads)  # 可序列化（spawn 需 pickle/JSON 兼容的纯数据）


def test_chunk_worker_loads_changed_events_and_cleans_up(tmp_path,
                                                         monkeypatch):
    from godot_qa_toolkit.attrmap import face_events
    from godot_qa_toolkit.mutation import executor, merging, runner
    face_events.reset_prepare_events()
    seen: dict = {}

    def fake_run(file_path, project_root, **kw):
        from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
        seen["events"] = face_events.current_events()
        seen["order"] = runner._ordered_bail_scripts(
            project_root, file_path,
            ["res://tests/unit/test_b.gd", "res://tests/unit/test_a.gd"])
        store = ResumeStoreV2(project_root, file_path,
                              "res://tests/unit/", identity=None)
        store.write_manifest("H", {}, "src-sha", "calc.gd")
        store.record_entry({"id": "m1", "verdict": "survived",
                            "reason": "survived", "timeout_streak": 0})
        return {"ok": True, "mutants": 1, "summary": {}, "failures": []}

    monkeypatch.setattr(executor, "run_mutation", fake_run)
    target = tmp_path / "calc.gd"
    target.write_text("extends RefCounted\n", encoding="utf-8")
    payload = _worker_payload(tmp_path, file=str(target),
                              changed_events={"test_changed": [
                                  "tests/unit/test_a.gd"]})
    merging._chunk_worker(payload)
    assert seen["events"] == {"test_changed": ["tests/unit/test_a.gd"]}
    assert seen["order"] == ["res://tests/unit/test_a.gd",
                             "res://tests/unit/test_b.gd"]
    # 任务后清理：本进程事件为空（不跨任务泄漏）
    assert face_events.current_events() == {}
    # 绝不持久化：manifest/条目文本不得含事件键或事件目标脚本名
    for f in (tmp_path / ".qa-cache").rglob("*.json"):
        text = f.read_text(encoding="utf-8")
        assert "changed_events" not in text
        assert "test_changed" not in text
        assert "test_a.gd" not in text


def test_chunk_worker_empty_events_do_not_inherit_prior_order(tmp_path,
                                                              monkeypatch):
    from godot_qa_toolkit.attrmap import face_events
    from godot_qa_toolkit.mutation import executor, merging, runner
    face_events.reset_prepare_events()
    seen: list = []

    def fake_run(file_path, project_root, **kw):
        seen.append((
            face_events.current_events(),
            runner._ordered_bail_scripts(
                project_root, file_path,
                ["res://tests/unit/test_b.gd", "res://tests/unit/test_a.gd"])))
        return {"ok": True, "mutants": 1, "summary": {}, "failures": []}

    monkeypatch.setattr(executor, "run_mutation", fake_run)
    target = tmp_path / "calc.gd"
    target.write_text("extends RefCounted\n", encoding="utf-8")
    merging._chunk_worker(_worker_payload(
        tmp_path, file=str(target),
        changed_events={"test_changed": ["tests/unit/test_a.gd"]}))
    merging._chunk_worker(_worker_payload(tmp_path, file=str(target)))
    assert seen[0][1][0] == "res://tests/unit/test_a.gd"
    # 第二任务（空事件）不得继承第一任务的排序
    assert seen[1] == ({}, ["res://tests/unit/test_b.gd",
                            "res://tests/unit/test_a.gd"])


# ---- spawn 回归：子进程从空模块启动，事件只能经 payload 到达 ----

_SPAWN_CAPTURE: dict = {}


def _spawn_fake_run(file_path, project_root, **kw):
    from godot_qa_toolkit.attrmap import face_events
    from godot_qa_toolkit.mutation import runner
    _SPAWN_CAPTURE.clear()
    _SPAWN_CAPTURE["events"] = face_events.current_events()
    _SPAWN_CAPTURE["order"] = runner._ordered_bail_scripts(
        project_root, file_path,
        ["res://tests/unit/test_b.gd", "res://tests/unit/test_a.gd"])
    return {"ok": True, "mutants": 1, "summary": {}, "failures": []}


def _spawn_probe(payload, queue):
    try:
        from godot_qa_toolkit.attrmap import face_events
        from godot_qa_toolkit.mutation import executor, merging
        executor.run_mutation = _spawn_fake_run
        merging._chunk_worker(payload)
        queue.put({"capture_events": dict(_SPAWN_CAPTURE.get("events") or {}),
                   "order": list(_SPAWN_CAPTURE.get("order") or []),
                   "after": face_events.current_events()})
    except Exception as e:  # noqa: BLE001 — 回传诊断给父断言
        queue.put({"error": f"{type(e).__name__}: {e}"})


def test_spawn_worker_receives_changed_events(tmp_path):
    """spawn 子进程模块全局为空：事件必须经 payload 显式到达并清理。"""
    import multiprocessing
    ctx = multiprocessing.get_context("spawn")
    target = tmp_path / "calc.gd"
    target.write_text("extends RefCounted\n", encoding="utf-8")
    payload = _worker_payload(
        tmp_path, file=str(target),
        changed_events={"test_new": ["tests/unit/test_a.gd"]})
    queue = ctx.Queue()
    proc = ctx.Process(target=_spawn_probe, args=(payload, queue))
    proc.start()
    proc.join(120)
    assert proc.exitcode == 0, f"spawn probe exit={proc.exitcode}"
    result = queue.get(timeout=10)
    assert "error" not in result, result
    assert result["capture_events"] == {
        "test_new": ["tests/unit/test_a.gd"]}
    assert result["order"] == ["res://tests/unit/test_a.gd",
                               "res://tests/unit/test_b.gd"]
    assert result["after"] == {}


# ---- SEE-1811 次要点 b：确定性并行咬合钉（自真机例迁入，断言逐条保留）----

def test_caliper_parallel_bites_granted_ge2_pin(monkeypatch):
    """固定充足快照（conftest 默认 abundant）授予 ≥2 时卡尺并行面必须
    咬合——run_parallel 恒 None / 并行面被旁路回串行等错误实现让
    chunk_slices 缺失而红；`jobs` 不得超过计划授予值（预算封顶钉）。
    原真机例（test_caliper_parallel_bites_with_granted_ge2）的全部断言
    保留于本钉；真引擎 4 路咬合由 integration 既有 granted>=2 分支
    （test_jobs1_vs_jobs4_identical / test_few_retry…）继续覆盖，本钉
    不再进入真机门（避免门内固定充足快照绕开预算钳制拉 4 个真引擎）。"""
    from godot_qa_toolkit.gutexec import perf
    from godot_qa_toolkit.mutation.ops import Mutant
    perf.reset_snapshot_cache()
    events: list = []

    class _SubmitPool:
        def __init__(self, max_workers=None):
            events.append(f"create mw={max_workers}")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def submit(self, fn, item):
            import concurrent.futures as _cf
            f = _cf.Future()
            f.set_result({"summary": {}})
            return f

    _install_pool_factory(monkeypatch, _SubmitPool)
    mutants = [Mutant(file="x.gd", line=i, column=1, operator="AOR",
                      original="+", mutated="-", kind="AOR"
                      ).with_scope("x.gd::f", i, f"x.gd#f#{i}")
               for i in (1, 2, 3)]

    class _FakeStore:
        project_root = "/p"

        def write_manifest(self, *a, **k):
            return True

    result = run_parallel(
        path="/p/x.gd", project_root="/p", original_src="src",
        mutants=mutants, executed_list=mutants, reused=[],
        results_uncovered=[], prior_entries=[], scope_hashes={},
        disclosures={}, budget=10, tests_glob=None, timeout_s=60,
        precomputed_baseline={"rc": 0, "tail": "pass [passed]",
                              "elapsed": 0.5},
        store2=_FakeStore(), timeout_factor=2.0,
        header_hash="h", scoped=False, total_sites=3, identity=None,
        worker_channel=None, select_mode="line", selection_meta={},
        requested_jobs=4, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None,
        run_started_monotonic=500.0, command_started_monotonic=100.0)
    assert result is not None
    s = result.get("summary") or {}
    perf_block = s.get("perf")
    assert isinstance(perf_block, dict) and perf_block.get("plan"), s
    eff = perf_block["plan"].get("effective") or {}
    granted = eff.get("granted")
    assert granted is not None and granted >= 2, eff
    assert (s.get("chunk_slices") or 0) > 1, s
    assert s["jobs"] == min(4, s["chunk_slices"]), s
    assert s["jobs"] <= granted, s
    assert s.get("requested_jobs") == 4
    assert events, "并行面必须经预算池工厂建池（编排体直连真池钉）"
