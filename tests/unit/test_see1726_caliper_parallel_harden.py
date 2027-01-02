"""SEE-1726 Harden — 卡尺并行编排 `caliper_parallel.run_parallel` 分支硬化。

本轮新增的正式判据（供 Leader 登记为 issue §SPEC；硬化阶段只改测试，
不引用未登记判据）：

- **HARDEN-SPEC-001 并行门控与串行回退**：`run_parallel` 在位点不足
  （≤1）、共享 baseline 不可用、baseline 不干净、有效并发退化为单片时
  返回 `None`，且**不拉起进程池、不写 manifest**——交回既有串行面，
  零语义分叉。
- **HARDEN-SPEC-002 共享 baseline 获取与安全判定**：`precomputed_baseline`
  优先原样返回；map 合成快照优先于冷源实测；合成/实测异常一律 `None`；
  脏基线（失败测试或纯启动失败）判 unsafe；有 GUT 测试流证据时启动失败
  字样只当背景噪声。
- **HARDEN-SPEC-003 并行快乐路径调度与披露**：retry 位点保序不重不漏进
  分片，真实并发 = `min(有效 jobs, 片数)`，`requested_jobs` / 上限原因
  （`jobs_cap` / `mutation_sites`）如实披露；分片计数聚合；父层 baseline
  耗时只计一次（不随片数累乘）；manifest 单写者。
- **HARDEN-SPEC-004 收尾上下文与披露契约**：注入 ctx 的 budget 截断键
  边界（`total_sites > budget` 才落）；`lines_selection` 既有值不被覆盖、
  `selected` 不泄漏进 summary。
- **HARDEN-SPEC-005 hang run-id 生命周期**：无 run id 时配置并把同一 id
  下传 payload；已有 run id 时不重配。

只写行为断言；子进程执行以进程池替身隔离，不改产品代码。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_plan  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import subprocess

import pytest

from godot_qa_toolkit.attrmap import face_events
from godot_qa_toolkit.mutation import (
    caliper_parallel,
    executor,
    hang_registry,
    runner,
)
from godot_qa_toolkit.stagetiming import StageClock


# --------------------------------------------------------------- 夹具


class _Mutant:
    def __init__(self, sid: str):
        self.stable_id = sid


class _Store:
    """manifest 单写者探针（不落盘，只记调用）。"""

    def __init__(self, root):
        self.project_root = str(root)
        self.writes: list = []

    def write_manifest(self, *args):
        self.writes.append(args)
        return True


def _mutants(n: int) -> list[_Mutant]:
    return [_Mutant(f"calc.gd#L{i + 1}:op{i}") for i in range(n)]


def _chunk_report(payload: dict, *, verdict: str = "killed") -> dict:
    """分片报告替身：形态与 `merging._merge_results` 的 chunk 契约同形。"""
    n = len(payload["retry_ids"])
    killed = n if verdict == "killed" else 0
    survived = 0 if verdict == "killed" else n
    return {
        "tool": "mutation", "ok": survived == 0,
        "summary": {
            "file": payload["file"], "mutants": n, "killed": killed,
            "survived": survived, "timeout": 0, "run_errors": 0,
            "suspect": 0, "invalid_mutants": 0, "resumed": 0,
            "timeout_pinned": 0, "killed_cert_omitted": 0,
            "executed": n, "budget": payload["budget"], "scoped": True,
            "baseline_reused": True,
            # 分片各自报告同一份父层快照耗时——合并会乘 N，父层须覆盖。
            "stage_timings": {"baseline": 0.5},
        },
        "failures": [],
    }


class _Pool:
    def __init__(self, max_workers: int, report_fn):
        self.max_workers = max_workers
        self.payloads: list | None = None
        self._report_fn = report_fn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, fn, payloads):
        self.payloads = list(payloads)
        return [self._report_fn(p) for p in self.payloads]

    def submit(self, fn, item):
        # 与本替身 map 同语义：经 _report_fn 产出并登记 payload（fn 为真
        # _chunk_worker，不在此执行——目标文件为测试桩路径）；h.dispatch
        # 逐片 submit，登记序 = 派发序（FIFO）。
        import concurrent.futures as _cf
        self.payloads = (self.payloads or []) + [item]
        f = _cf.Future()
        f.set_result(self._report_fn(item))
        return f



def _install_pool(monkeypatch, report_fn=_chunk_report) -> list[_Pool]:
    made: list[_Pool] = []

    def factory(*, max_workers):
        pool = _Pool(max_workers, report_fn)
        made.append(pool)
        return pool

    monkeypatch.setattr(caliper_parallel, "_pool_factory", factory)
    return made


@pytest.fixture(autouse=True)
def _executor_seams(monkeypatch):
    """隔离与目标无关的预检/哈希细节，并固定 jobs cap 为可预测的 8。"""
    monkeypatch.setattr(executor, "_valid_mutants",
                        lambda src, ms: list(ms))
    monkeypatch.setattr(executor.ResumeStoreV2, "_sha1_text",
                        staticmethod(lambda s: "sha-src"))
    monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", "8")


def _kwargs(tmp_path, n: int = 4, **over) -> dict:
    ms = _mutants(n)
    kw = dict(
        path=str(tmp_path / "calc.gd"), project_root=str(tmp_path),
        original_src="extends RefCounted\n", mutants=ms, executed_list=ms,
        reused={}, results_uncovered=[], prior_entries=None,
        scope_hashes={}, disclosures={"diff_skipped": []}, budget=50,
        tests_glob="res://tests/unit/", timeout_s=60,
        precomputed_baseline={"rc": 0, "tail": "", "elapsed": 0.0,
                              "source": "map"},
        store2=_Store(tmp_path), timeout_factor=2.0, header_hash="H",
        scoped=True, total_sites=n, identity=None, worker_channel=None,
        select_mode="line",
        selection_meta={"source": "line_mapping", "tests": ["test_a.gd"]},
        requested_jobs=4, break_on_baseline_failure=False,
        baseline_break_trigger="--break-on-baseline-failure", kill_bail=None,
        clock=StageClock(), binary_kind="linux",
    )
    kw.update(over)
    return kw


# ------------------------------------------------- HARDEN-SPEC-001 门控


@pytest.mark.parametrize("n", [0, 1])
def test_gate_insufficient_sites_returns_none_without_side_effects(
        tmp_path, monkeypatch, n):
    """≤1 个 retry 位点 → None，且 baseline/进程池/manifest 均未触发。"""
    made = _install_pool(monkeypatch)
    baseline_calls: list = []
    monkeypatch.setattr(caliper_parallel, "_shared_baseline",
                        lambda *a, **k: baseline_calls.append(1) or {
                            "rc": 0, "tail": "", "elapsed": 0.0})
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=n)

    out = caliper_parallel.run_parallel(**kw)

    assert out is None
    assert baseline_calls == []
    assert made == []
    assert kw["store2"].writes == []


def test_gate_unavailable_baseline_returns_none(tmp_path, monkeypatch):
    made = _install_pool(monkeypatch)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    monkeypatch.setattr(caliper_parallel, "_shared_baseline",
                        lambda *a, **k: None)
    kw = _kwargs(tmp_path, n=4)

    assert caliper_parallel.run_parallel(**kw) is None
    assert made == [] and kw["store2"].writes == []


@pytest.mark.parametrize("snapshot", [
    {"rc": 0, "tail": "* test_a\n[Failed]\n", "elapsed": 0.1},
    {"rc": 1, "tail": "ERROR: failed loading resource: calc.gd\n",
     "elapsed": 0.1},
])
def test_gate_dirty_baseline_returns_none(tmp_path, monkeypatch, snapshot):
    """失败测试 / 纯启动失败基线 → 不并行（交回串行面具名语义）。"""
    made = _install_pool(monkeypatch)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    monkeypatch.setattr(caliper_parallel, "_shared_baseline",
                        lambda *a, **k: dict(snapshot))
    kw = _kwargs(tmp_path, n=4)

    assert caliper_parallel.run_parallel(**kw) is None
    assert made == [] and kw["store2"].writes == []


def test_gate_single_effective_slice_returns_none(tmp_path, monkeypatch):
    """有效 jobs=1 → 单片 → None（即使调用方传入多位点）。"""
    made = _install_pool(monkeypatch)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=4, requested_jobs=1)

    assert caliper_parallel.run_parallel(**kw) is None
    assert made == [] and kw["store2"].writes == []


# ------------------------------------------- HARDEN-SPEC-002 baseline 获取


def test_shared_baseline_precomputed_returned_verbatim(monkeypatch):
    snap = {"rc": 0, "tail": "", "elapsed": 0.0, "source": "map"}
    legs: list = []
    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                        lambda req: legs.append(req))

    assert caliper_parallel._shared_baseline("p", "/r", "g", 60, snap) is snap
    assert legs == []  # 预计算快照直返，冷基线腿零调用


def test_shared_baseline_prefers_map_snapshot_over_cold(tmp_path, monkeypatch):
    from tests.support.baseline_stage_conditions import set_map_source, write_fresh_map_project

    proj, target = write_fresh_map_project(tmp_path)
    set_map_source(monkeypatch, "map")
    legs: list = []
    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                        lambda req: legs.append(req))

    out = caliper_parallel._shared_baseline(str(target), str(proj), None, 60, None)
    assert out is not None and isinstance(out, dict)
    assert out["elapsed"] == 0.0 and "Run Summary" in out["tail"]
    assert legs == []  # map 合成快照优先，冷源腿零调用


def test_shared_baseline_synth_error_returns_none(tmp_path, monkeypatch):
    from tests.support.baseline_stage_conditions import set_map_source

    empty_proj = tmp_path / "empty_proj"
    empty_proj.mkdir()
    set_map_source(monkeypatch, "map")  # 空目录无 map 文件 → 真身 BaselineSourceError
    legs: list = []
    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once",
                        lambda req: legs.append(req))

    assert caliper_parallel._shared_baseline("p", str(empty_proj), None, 60, None) is None
    assert legs == []  # 合成异常退回，不再实测冷源腿


def test_shared_baseline_cold_measured_once(tmp_path, monkeypatch):
    from tests.support.baseline_stage_conditions import set_map_source
    from tests.support.gut_leg_fake import make_leg_result

    set_map_source(monkeypatch, "cold")  # cold 源 → 真身 _synthesized_map_baseline 返 None
    legs: list = []

    def _leg(req):
        legs.append(req)
        return make_leg_result(0, "ok")

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    out = caliper_parallel._shared_baseline("p", str(tmp_path), "g", 30, None)
    assert out["rc"] == 0 and out["tail"] == "ok"
    assert len(legs) == 1
    assert out["elapsed"] >= 0.0


def test_shared_baseline_cold_error_returns_none(tmp_path, monkeypatch):
    from tests.support.baseline_stage_conditions import set_map_source

    set_map_source(monkeypatch, "cold")
    legs: list = []

    def _leg(req):
        legs.append(req)
        raise subprocess.TimeoutExpired("godot", 30)

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    assert caliper_parallel._shared_baseline("p", str(tmp_path), "g", 30, None) is None
    assert len(legs) == 1


@pytest.mark.parametrize("snapshot, safe", [
    ({"rc": 0, "tail": "run ok"}, True),
    ({"rc": 0, "tail": "* test_a\n[Failed]\n"}, False),
    ({"rc": 1, "tail": "ERROR: failed loading resource: x"}, False),
    # 启动失败字样在场但确有 GUT 测试流证据 → 噪声，判 safe
    ({"rc": 1, "tail": "* test_a\n[passed]\nfailed loading resource"}, True),
])
def test_baseline_parallel_safe_matrix(snapshot, safe):
    assert caliper_parallel._baseline_parallel_safe(snapshot) is safe


# ------------------------------------- HARDEN-SPEC-003 快乐路径调度与聚合


def test_parallel_happy_path_partitions_and_discloses(tmp_path, monkeypatch):
    made = _install_pool(monkeypatch)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=7)
    face_events.reset_prepare_events()

    with face_events.use_prepare_events(
            {"test_new": ["tests/unit/test_a.gd"]}):
        out = caliper_parallel.run_parallel(**kw)

    assert out is not None
    s = out["summary"]
    assert s["mutants"] == 7 and s["killed"] == 7 and s["survived"] == 0
    assert out["ok"] is True
    assert s["chunk_slices"] == 4 and s["jobs"] == 4
    assert s["requested_jobs"] == 4 and "jobs_limit_reason" not in s
    assert s["selection_mode"] == "lines"
    # 位点保序、不重不漏进分片；每片继承同一测试面与父层事件快照
    pool = made[0]
    assert pool.max_workers == 4
    flat = [i for p in pool.payloads for i in p["retry_ids"]]
    assert flat == [m.stable_id for m in kw["executed_list"]]
    assert len(set(flat)) == 7
    assert all(p["tests_glob"] == kw["tests_glob"] for p in pool.payloads)
    assert all(p["changed_events"] == {"test_new": ["tests/unit/test_a.gd"]}
               for p in pool.payloads)
    # manifest 单写者：父层收尾恰好写一次
    assert len(kw["store2"].writes) == 1


@pytest.mark.parametrize("n, req, cap, slices, reason", [
    (3, 4, "8", 3, "mutation_sites"),   # 位点数 < 请求并发（单元钳制优先）
    (7, 4, "2", 2, "jobs_cap"),         # env=2 最紧 → jobs_cap 保形
])
def test_parallel_discloses_real_concurrency_and_reason(
        tmp_path, monkeypatch, n, req, cap, slices, reason):
    _install_pool(monkeypatch)
    monkeypatch.setenv("GQT_MUTATION_JOBS_CAP", cap)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=n, requested_jobs=req)

    out = caliper_parallel.run_parallel(**kw)

    s = out["summary"]
    assert s["chunk_slices"] == slices
    assert s["jobs"] == slices              # 真实并发 = min(有效 jobs, 片数)
    assert s["requested_jobs"] == req
    # 精确预期码（高 2：env 参与原因判定；不再调被测函数算期望）
    assert s["jobs_limit_reason"] == reason


def test_parallel_baseline_elapsed_counted_once(tmp_path, monkeypatch):
    """冷源父层实测 baseline=1.25；分片各自再报 0.5 不得累乘成 2.0。"""
    _install_pool(monkeypatch)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=4, precomputed_baseline={
        "rc": 0, "tail": "", "elapsed": 1.25})

    out = caliper_parallel.run_parallel(**kw)

    s = out["summary"]
    assert s["baseline_reused"] is False    # 冷源实测，非 map 合成
    assert s["stage_timings"]["baseline"] == 1.25


def test_parallel_gate_fails_when_a_chunk_survives(tmp_path, monkeypatch):
    def report(payload):
        return _chunk_report(payload, verdict="survived")

    _install_pool(monkeypatch, report)
    monkeypatch.setattr(hang_registry, "run_id", lambda: "run-1")
    kw = _kwargs(tmp_path, n=4)

    out = caliper_parallel.run_parallel(**kw)

    s = out["summary"]
    assert s["survived"] == 4 and s["killed"] == 0
    assert out["ok"] is False


@pytest.mark.parametrize("req", [None, 1])
def test_apply_scheduling_without_explicit_request_has_no_reason(req):
    r = {"summary": {}}

    caliper_parallel._apply_scheduling(
        r, n_slices=3, jobs_eff=4, requested_jobs=req)

    s = r["summary"]
    assert s["jobs"] == 3                   # min(jobs_eff=4, n_slices=3)
    assert "requested_jobs" not in s
    assert "jobs_limit_reason" not in s


# ---------------------------------- HARDEN-SPEC-004 收尾上下文/披露契约


def test_plan_ctx_budget_truncation_boundary():
    common = dict(
        disclosures={"coverage_prefilter": "store"},
        executed_list=[_Mutant("s")], reused={}, untouched=[],
        header_hash="H", scope_hashes={}, store2=object(), original_src="src",
        mutants=[_Mutant("s")], results_uncovered=[], selection_meta=None,
        select_mode="line", jobs_eff=2, budget=50, n_slices=2)

    at_limit = caliper_parallel._plan_ctx(total_sites=50, **common)
    over = caliper_parallel._plan_ctx(total_sites=51, **common)

    assert "budget_truncated" not in at_limit      # 等于 budget 不算截断
    assert over["budget_truncated"] is True
    assert over["total_sites"] == 51
    assert over["coverage_prefilter_source"] == "store"
    assert over["requested_jobs"] is None and over["effective_jobs"] == 2


def test_plan_proxy_diff_active_and_defaults():
    bare = caliper_parallel._PlanProxy(None, None, None)

    assert bare.reused == {} and bare.executed == [] and bare.untouched == []
    assert bare.diff_active is False and bare.mutate_all is False
    assert caliper_parallel._PlanProxy(
        {}, [1], [2], {"diff_skipped": []}).diff_active is True
    assert caliper_parallel._PlanProxy(
        {}, [], [], {"diff_skipped": None}).diff_active is False


def test_apply_caliper_disclosures_setdefault_and_selected_skip():
    r = {"summary": {"lines_selection": {"k": 1}}}
    disclosures = {"lines_selection": {"other": True}, "selected": [4, 7],
                   "test_selection": {"t": 1}, "custom": "v"}

    caliper_parallel._apply_caliper_disclosures(
        r, disclosures, StageClock(), {"rc": 0, "tail": "", "elapsed": 2.5})

    s = r["summary"]
    assert s["lines_selection"] == {"k": 1}     # 既有契约对象不被覆盖
    assert "selected" not in s                  # 行号 list 不泄漏
    assert s["test_selection"] == {"t": 1} and s["custom"] == "v"
    assert s["baseline_reused"] is False
    assert s["stage_timings"]["baseline"] == 2.5


# --------------------------------------- HARDEN-SPEC-005 hang run-id 生命周期


def test_hang_registry_configured_when_unset_and_propagated(tmp_path,
                                                            monkeypatch):
    made = _install_pool(monkeypatch)
    configured: list = []
    monkeypatch.setattr(hang_registry, "run_id", lambda: "")
    monkeypatch.setattr(hang_registry, "configure",
                        lambda root, rid: configured.append((root, rid)))

    out = caliper_parallel.run_parallel(**_kwargs(tmp_path, n=4))

    assert out is not None
    assert len(configured) == 1
    root, rid = configured[0]
    assert root == str(tmp_path) and rid
    assert {p["hang_run_id"] for p in made[0].payloads} == {rid}


def test_hang_registry_reuses_existing_run_id_without_reconfigure(
        tmp_path, monkeypatch):
    made = _install_pool(monkeypatch)
    configured: list = []
    monkeypatch.setattr(hang_registry, "run_id", lambda: "existing-run")
    monkeypatch.setattr(hang_registry, "configure",
                        lambda *a: configured.append(a))

    out = caliper_parallel.run_parallel(**_kwargs(tmp_path, n=4))

    assert out is not None
    assert configured == []
    assert {p["hang_run_id"] for p in made[0].payloads} == {"existing-run"}
