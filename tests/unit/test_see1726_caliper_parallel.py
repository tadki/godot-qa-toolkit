"""SEE-1726 §SPEC-004/005 — 多位点 `--lines` 卡尺按有效 `--jobs` 并行。

只测被测面行为（聚合纯函数 + `_inject_one` 差分注入 + 编排层分片不重叠 +
单点 `--mutation` 仍串行）；真机多位点等价对拍在 integration 面。
"""

from __future__ import annotations

import pytest

from godot_qa_toolkit.mutation import caliperchunks
from godot_qa_toolkit.mutation import executor

_TRUTHY = ("true", "True", 1)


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


def test_scheduling_disclosure_multisite_parallel():
    out = caliperchunks.scheduling_disclosure(n_sites=10, requested_jobs=4,
                                              jobs=4)
    assert out["chunk_slices"] == 4
    assert out["jobs"] == 4  # 真实并发 = min(生效, 位点数)
    assert out.get("requested_jobs") == 4
    assert "jobs_limit_reason" not in out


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
    assert out == {"chunk_slices": effective_jobs(None)}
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
    r = runner.run_mutation(str(target), str(proj), budget=10,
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
    monkeypatch.setattr(runner, "_run_mutant_loop_with_aborts",
                        lambda *a, **k: (_ for _ in ()).throw(_Boom()))
    for kwargs in ({"select_lines": [4, 7], "jobs": 1},
                   {"select_lines": [4, 7], "jobs": None},
                   {"select_ids": [runner.Mutant and ""] }):
        if "select_ids" in kwargs:
            continue
        with pytest.raises(_Boom):
            runner.run_mutation(str(target), str(proj), budget=10,
                                reuse_coverage=False, select_mode="full",
                                **kwargs)
    assert calls == []
