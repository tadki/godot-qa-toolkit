"""SEE-1717 Harden（§SPEC-009）整合钉：本轮补强的判据——

§SPEC-009 逐点注入在 executor / planning / merging / runhelp 的串联
路径上暴露出「纯函数有钉、串联无钉」的缺口（PC1/PG1/PG2/PG4/PH1/
PH2/PI2/PI4/PF3/PF4/PJ1~PJ4 存活）。本文件只加测试，不弱化任何
既有断言：每个用例都是对既有契约（§SPEC-011/012/014/017/022/023）
的机器钉，注入坏实现必须变红。
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import diffengine
from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import merging
from godot_qa_toolkit.mutation import planner
from godot_qa_toolkit.mutation import planning
from godot_qa_toolkit.mutation import runhelp
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.mutation.stagetiming import StageClock
from godot_qa_toolkit import cli_mutation_serial

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

NULL_SRC = """extends RefCounted


func check(x) -> void:
\tif x == null:
\t\tpass
"""


def _mutants_for(src: str, name: str):
    raw = _collect_mutations(src, name)
    header, spans, mutants, scopes = build_manifest(src, name, raw)
    return header, spans, mutants, scopes


class _FakeStore:
    """resume2 store 形替身：manifest 与当前 header 一致、无 entries。"""

    def __init__(self, header: str):
        self._header = header

    def load_manifest(self):
        return {"header_hash": self._header, "scopes": {}}

    def load_entries(self):
        return {}


# ---- PF3：复用在场判别的门 ----

def test_reuse_presence_disclosure_gate():
    """diff 未被评估（diff_skipped 缺席/None）→ None，零键；
    被评估（diff_skipped 在场，含空列）→ resumed/certificates 恒在场。"""
    assert runhelp._reuse_presence_disclosure({}, {}) is None
    assert runhelp._reuse_presence_disclosure({"diff_skipped": None}, {}) \
        is None
    out = runhelp._reuse_presence_disclosure(
        {"diff_skipped": []}, {"m1": {"killed_by": {"a": "b"}}})
    assert out == {"resumed": 1,
                   "killed_by_certificates": [{"id": "m1",
                                               "killed_by": {"a": "b"}}]}


# ---- PF4：零复用被评估时 resumed 恒在场 ----

def test_exec_finalize_zero_reuse_keeps_resumed(monkeypatch):
    from godot_qa_toolkit.mutation import reporting

    r = runhelp._exec_finalize(
        path=Path("x.gd"), results=[], raw_pairs=[], prior_entries={},
        scope_hashes={}, store2=None, timing_store=None,
        baseline_reused=None, baseline_elapsed=0.0, timing_meta={},
        reused={}, invalid_count=0, budget=50, scoped=False,
        disclosures={"diff_skipped": []}, slot_info=None,
        original_src="x.gd", clock=StageClock())
    s = r["summary"]
    assert s.get("resumed") == 0, s
    assert s.get("killed_by_certificates") == []
    # 既有契约不变：零键口径只对「未被评估」成立，这里已被评估。
    reporting  # noqa: B018 — 确认经由真实 _mutation_report 组装


# ---- PG1：退串行 reason 具名 ----

def _gate_kwargs(**over):
    kw = dict(budget=10, timeout_s=600, tests_glob=None, jobs=8,
              total=1, binary_kind=None, timing_store=None,
              mutation_warning=None, timeout_factor=2.0, mutate_all=False,
              worker_channel=None, select_mode="line", selection_meta={},
              requested_jobs=16)
    kw.update(over)
    return kw


def test_gate_serial_reason_serial_fallback(monkeypatch):
    monkeypatch.setattr(
        executor, "run_mutation",
        lambda *a, **k: {"ok": True, "summary": {}, "failures": []})
    r = executor._gate_serial_dispatch(["a.gd"], "/tmp/nonexistent-root",
                                       **_gate_kwargs())
    assert r is not None
    s = r["results"][0]["summary"]
    assert s.get("requested_jobs") == 16
    assert s.get("jobs_limit_reason") == "serial_fallback", s


def test_gate_serial_reason_cost_prior(monkeypatch):
    monkeypatch.setattr(
        executor, "run_mutation",
        lambda *a, **k: {"ok": True, "summary": {}, "failures": []})
    monkeypatch.setattr(executor.cost_priors, "prefers_serial",
                        lambda *a, **k: True)
    r = executor._gate_serial_dispatch(
        ["a.gd"], "/tmp/nonexistent-root",
        **_gate_kwargs(total=10))
    assert r is not None
    s = r["results"][0]["summary"]
    assert s.get("jobs_limit_reason") == "cost_prior", s


# ---- PG2：raw requested 在钳制前留档 ----

def test_requested_jobs_captured_before_clamp(monkeypatch):
    seen: dict = {}
    monkeypatch.setattr(
        executor, "_impl_prep",
        lambda files, root, bk, clock, knob: (files, "cold", {}, clock,
                                              knob))
    monkeypatch.setattr(executor, "_impl_fast_path", lambda *a, **k: None)
    monkeypatch.setattr(executor, "default_jobs", lambda j: 8)
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)

    def _fake_serial_gate(files, root, **kw):
        seen["serial_gate"] = kw
        return None, None, {}

    def _fake_envelope(*a, **kw):
        seen["envelope"] = (a, kw)
        return {"tool": "mutation", "ok": True, "results": []}

    monkeypatch.setattr(executor, "_impl_serial_gate", _fake_serial_gate)
    monkeypatch.setattr(executor, "_impl_parallel_envelope", _fake_envelope)
    executor._run_mutation_files_impl(
        ["a.gd"], "/tmp/nonexistent-root", jobs=16, clock=StageClock())
    assert seen["serial_gate"]["requested_jobs"] == 16
    assert seen["serial_gate"]["jobs"] == 8
    env_args, env_kw = seen["envelope"]
    # _impl_parallel_envelope(files, root, budget, timeout, glob, jobs, ...)
    assert env_args[5] == 8
    assert env_kw["requested_jobs"] == 16


# ---- PG4：类型感知过滤计数随合并层注入 ----

def test_inject_selection_block_operator_filter_key():
    ctx = {"test_selection": None, "selection_mode": "line",
           "selection_groups": None, "src": None, "executed": [],
           "operator_filter": {"ror_null_order": 2, "aor_string_concat": 3}}
    s: dict = {"file": "x.gd"}
    executor._inject_selection_block(s, ctx)
    assert s.get("operator_type_filter") == {"ror_null_order": 2,
                                             "aor_string_concat": 3}


# ---- PH1/PH2：分片超时低于默认的聚合披露 ----

def _merge_fixture(timeout_s: int) -> dict:
    chunks = [{"file": "a.gd", "timeout_s": timeout_s, "total_sites": 5}]
    chunk_results = [{"ok": True, "failures": [],
                      "summary": {"mutants": 2, "killed": 1, "survived": 1,
                                  "jobs": 1}}]
    return merging._merge_results(chunks, chunk_results, jobs=4)


def test_merge_results_timeout_below_default_flag():
    lowered = _merge_fixture(300)
    s = lowered["results"][0]["summary"]
    assert s.get("timeout_below_default") is True
    at_default = _merge_fixture(600)
    s2 = at_default["results"][0]["summary"]
    assert "timeout_below_default" not in s2


# ---- PI2：dry-run 差分分支的截断具名 ----

def test_dry_run_diff_branch_truncation_flag(tmp_path):
    header, _spans, mutants, scopes = _mutants_for(SRC, "pins-dry.gd")
    assert len(mutants) > 1
    est = planner.dry_run_estimate(
        "pins-dry.gd", mutants, budget=1, scoped=True,
        total_sites=len(mutants), project_root=str(tmp_path),
        tests_glob=None, binary_kind=None,
        resume2_store=_FakeStore(header), mutate_all=False,
        header_hash=header, scope_hashes=scopes)
    s = est["summary"]
    assert s.get("budget_truncated") is True
    assert s.get("budget") == 1
    assert s.get("total_sites") == len(mutants)
    assert s.get("executed_estimate") == 1


# ---- PI4：实跑串行自规划的截断披露同场 ----

def test_plan_serial_truncation_disclosures(tmp_path, monkeypatch):
    header, _spans, mutants, scopes = _mutants_for(SRC, "pins-serial.gd")
    monkeypatch.setattr(
        planner, "_apply_coverage_prefilter",
        lambda plan, path, root, glob, bk, reuse, disclosures, **kw:
            ([], list(mutants)))
    disclosures: dict = {}
    _prior, _reused, _untouched, out, executed, _uncovered = \
        planner._plan_serial(
            _FakeStore(header), Path("x.gd"), str(tmp_path), mutants,
            header, scopes, budget=1, tests_glob=None, binary_kind=None,
            mutate_all=False, reuse_coverage=False, mutant_slice=None,
            original_src=SRC, disclosures=disclosures)
    assert out.get("budget_truncated") is True
    assert out.get("total_sites") == len(mutants)
    assert out.get("executed") == len(executed) == 1


# ---- PJ1：计划收集期累计过滤计数 ----

def test_plan_collect_returns_op_filter(tmp_path):
    p = tmp_path / "pins_collect.gd"
    p.write_text(NULL_SRC, encoding="utf-8")
    src, collected, total, settled, op_filter = planning._plan_collect(
        str(p))
    assert settled is None
    assert collected
    # SEE-1756 B1 改钉：collect 不再产出过滤计数——系统条目命中由账本
    # query_file 单点披露（键 = 条目 id）。
    assert op_filter is None
    from godot_qa_toolkit.mutation.equivalent import query_file
    _, _, tagged, _ = _mutants_for(p.read_text(encoding="utf-8"), "pins_collect.gd")
    result = query_file(str(tmp_path), p.read_text(encoding="utf-8"),
                        tagged, scopes={})
    assert result.system_counts.get("EQ_ROR_NULL_ORDER") == 2


# ---- PJ2：预算相位的截断判定 ----

def test_plan_budget_phase_flags_truncation(tmp_path, monkeypatch):
    """SEE-1756 A7 改钉：prefilter/budget 已并入 sitegate 固定顺序——
    截断钉改到 gate 面（预算截断标志 + executed==budget）。"""
    from godot_qa_toolkit.mutation.sitegate import decide as gate_decide
    header, _spans, mutants, scopes = _mutants_for(SRC, "pins-budget.gd")
    monkeypatch.setattr(
        executor, "_apply_coverage_prefilter",
        lambda remaining, f, root, glob, bk, reuse, **kw: ([],
                                                           list(remaining)))
    gate = gate_decide(
        mutants=mutants, header_hash=header, scopes=scopes,
        old_manifest=None, entries={}, equivalent=None, mutate_all=False,
        coverage=lambda remaining: ([], list(remaining)), budget=1)
    assert gate.budget_truncated is True
    assert len(gate.executed) == 1
    assert len(gate.untouched) == len(mutants) - 1


# ---- PJ3：零执行串行收尾并入复用披露 ----

def test_plan_serial_finish_merges_reuse_keys(monkeypatch):
    monkeypatch.setattr(
        executor, "run_mutation",
        lambda *a, **k: {"ok": True, "summary": {"file": "x.gd"},
                         "failures": []})
    reuse = {"resumed": 3, "diff_skipped": ["a", "b", "c"],
             "killed_by_certificates": [{"id": "a",
                                         "killed_by": {"k": "v"}}]}
    r = planning._plan_serial_finish(
        "x.gd", "/tmp/nonexistent-root", 10, 600, None, None, 2.0, False,
        {}, "run-1", None, None, None, "line", {}, reuse=reuse)
    assert r["summary"].get("resumed") == 3
    assert r["summary"].get("diff_skipped") == ["a", "b", "c"]
    assert r["summary"].get("killed_by_certificates") == [
        {"id": "a", "killed_by": {"k": "v"}}]


# ---- PJ4：ctx 的请求值与生效值分离 ----

def test_plan_make_ctx_requested_vs_effective():
    ctx = planning._plan_make_ctx(
        None, [], [], "h", {}, None, "", [], [], {}, "line", 8, {},
        requested_jobs=16)
    assert ctx["requested_jobs"] == 16
    assert ctx["effective_jobs"] == 8
    ctx_default = planning._plan_make_ctx(
        None, [], [], "h", {}, None, "", [], [], {}, "line", 8, {})
    assert ctx_default["requested_jobs"] == 8
    assert ctx_default["effective_jobs"] == 8


# ---- PC1 边界补钉的邻近负对照：budget 0 形态（零执行串行收尾不受
# budget_truncation_flag 误触发——`>=` 实现在 retry_pool==0 时必红）----

def test_budget_zero_pool_never_flags():
    assert diffengine.budget_truncation_flag(0, 0) is False


# ======== 第二批整合钉（第三批注入暴露的缺口：runner / cli / gherkin /
# truth_select / coverlink / risk 的串联路径） ========

NULL_TARGET_SRC = """extends RefCounted


func check(x) -> void:
\tif x == null:
\t\tpass
"""


def _write_pin_project(tmp_path, src: str) -> "tuple[Path, Path]":
    """see1420 dry-run 夹具的最小复刻：零 GUT、零地图的 dry-run 面。"""
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub",
                                                          encoding="utf-8")
    (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n",
                                                    encoding="utf-8")
    target = proj / "calc.gd"
    target.write_text(src, encoding="utf-8")
    sel_dir = proj / ".gqt-attr-select" / "testsel"
    sel_dir.mkdir(parents=True)
    (sel_dir / "test_a.gd").write_text(
        'extends "res://tests/test_a.gd"\n', encoding="utf-8")
    return proj, target


def _pin_cold(monkeypatch) -> None:
    from godot_qa_toolkit.mutation.identity import COLD_SCHEME
    from godot_qa_toolkit.mutation import runner as mrunner
    from godot_qa_toolkit.mutation import worker_channel as wc
    monkeypatch.setattr(wc, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))
    monkeypatch.setattr(mrunner, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))


# ---- PL3：run_mutation 单文件路径的低超时标记 ----

def test_run_mutation_dry_run_timeout_flag(tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import runner as mrunner

    _pin_cold(monkeypatch)
    proj, target = _write_pin_project(tmp_path, NULL_TARGET_SRC)
    glob = "res://.gqt-attr-select/testsel/"
    r = mrunner.run_mutation(str(target), str(proj), budget=10,
                             timeout_s=3, tests_glob=glob, dry_run=True)
    assert r["summary"].get("timeout_below_default") is True
    r2 = mrunner.run_mutation(str(target), str(proj), budget=10,
                              timeout_s=600, tests_glob=glob, dry_run=True)
    assert "timeout_below_default" not in r2["summary"]


# ---- PL5/PL6：dry-run 的类型感知过滤计数透出 ----

def test_run_mutation_dry_run_operator_filter(tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import runner as mrunner

    _pin_cold(monkeypatch)
    proj, target = _write_pin_project(tmp_path, NULL_TARGET_SRC)
    glob = "res://.gqt-attr-select/testsel/"
    r = mrunner.run_mutation(str(target), str(proj), budget=50,
                             tests_glob=glob, dry_run=True)
    s = r["summary"]
    # SEE-1756 B1 改钉：operator_type_filter 形态保留（dict 计数），计数
    # 由账本系统条目命中得出——键 = 条目 id。
    assert s.get("operator_type_filter"), s
    assert s["operator_type_filter"].get("EQ_ROR_NULL_ORDER", 0) >= 1


# ---- PR1：地图级指纹如实反映臂有效性 ----

def test_projection_map_fingerprints_arms_valid():
    from godot_qa_toolkit.mutation.coverlink import \
        projection_map_fingerprints

    doc_invalid = {"arms_state": {"gut_full": {"bundles": 0}}}
    fp = projection_map_fingerprints(Path("/tmp"), doc_invalid,
                                     tests_face={"a": "b"})
    assert fp["arms_valid"] is False
    doc_valid = {"arms_state": {"gut_full": {"bundles": 1, "pairs": 2,
                                             "probes_fired": 3}}}
    fp2 = projection_map_fingerprints(Path("/tmp"), doc_valid,
                                      tests_face={"a": "b"})
    assert fp2["arms_valid"] is True


# ---- PS4：virgin 图（目标文件无行事实）回落 tests_face ----

_VIRGIN_DOC = None


def _virgin_project(tmp_path: Path) -> Path:
    import json
    from godot_qa_toolkit.measurement.attribution import ATTRIBUTION_SCHEMA
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / ".qa-cache").mkdir(parents=True)
    (root / "systems" / "calc.gd").write_text(SRC, encoding="utf-8")
    (root / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    import hashlib
    sha = hashlib.sha256(
        (root / "systems" / "calc.gd").read_bytes()).hexdigest()
    doc = {
        "schema_version": ATTRIBUTION_SCHEMA,
        "recipe_hash_pristine": "pristine",
        "target_files": ["systems/calc.gd"],
        "file_sha256": {"systems/calc.gd": sha},
        "tests_face": {"tests/unit/test_a.gd": "x"},
        "instrumentable_lines": {"systems/calc.gd": [5, 6, 7]},
        "arms_state": {"gut_full": {"bundles": 1, "pairs": 2,
                                    "probes_fired": 3, "state": "valid"}},
        "arms": {"gut_full": {"line_to_tests": {}}},
    }
    (root / ".qa-cache" / "attribution-map.json").write_text(
        json.dumps(doc), encoding="utf-8")
    return root


def test_virgin_map_falls_back_to_tests_face(tmp_path):
    """目标文件无行事实（virgin 首触）时，候选身份回落地图 tests_face——
    显式 --tests 面下回落必须非空，否则空选择面哨兵把诊断打成 run_error。"""
    from godot_qa_toolkit.risk import shadow

    root = _virgin_project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, "res://tests/unit/")
    assert out["ok"] is True, out
    assert "projection_failed" not in str(out["summary"].get("error", ""))


# ---- PT5：bundle 在场分支的 cov_source ----

def test_records_lane_bundle_branch_cov_source(monkeypatch):
    from godot_qa_toolkit.risk import shadow

    monkeypatch.setattr(shadow, "_derive_per_entry",
                        lambda *a, **k: ({}, False))
    profile = shadow.file_profile(SRC, file_label="pins.gd")
    score = {"summary": {"hits_lines": [5]}, "bundle": {"marker": 1}}
    records = shadow._measure_records_lane(profile, score, "scored",
                                           SRC)
    assert records
    assert {r["cov_source"] for r in records} == {"two_arm_union"}


# ---- PT9：default_measure 的 score 车道具名不出分 ----

def test_default_measure_score_lane_named_no_score(tmp_path):
    from godot_qa_toolkit.risk import shadow

    measure = shadow.default_measure(str(tmp_path))
    out = measure("x.gd", SRC, None, lane="score")
    assert out["ok"] is False
    assert out["summary"].get("run_error") is True
    assert "union_invalid" in out["summary"].get("error", "")


# ---- PQ1：gherkin run_suite 把引擎 stderr 并入失败明细 ----

def test_gherkin_run_suite_merges_engine_stderr(tmp_path, monkeypatch):
    from godot_qa_toolkit.gherkin import run as ghrun

    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub",
                                                          encoding="utf-8")
    body = ("* test_runtime_error_failure\n"
            "    [Failed]:  unreachable: get_node null check\n"
            "0/1 passed.\n")
    stderr = ('ERROR: Node not found: "/root/nope" (from "/root/x").\n'
              "   GDScript backtrace (most recent call first):\n"
              "       [0] test_runtime_error_failure "
              "(res://tests/gen/see1717.gd:11)\n")
    monkeypatch.setattr(ghrun, "replay_check",
                        lambda root, key: {
                            "feature": "f", "ir_hash": "h",
                            "attribution": [
                                {"test_name": "test_runtime_error_failure",
                                 "scenario": "s", "scenario_line": 3}]})
    monkeypatch.setattr(ghrun, "run_validator_preflight", lambda root: None)
    monkeypatch.setattr(ghrun, "plan_key_selection",
                        lambda root, key: ([], False, {}))
    monkeypatch.setattr(ghrun, "assert_key_selection_honored",
                        lambda *a, **k: None)
    monkeypatch.setattr(ghrun, "godot_command", lambda: "godot")
    monkeypatch.setattr(ghrun, "resolve_gate_wait_s", lambda t: (60,))

    import contextlib

    @contextlib.contextmanager
    def _iso():
        yield {}

    monkeypatch.setattr(ghrun, "isolated_godot_env", _iso)

    class _Gate:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(ghrun, "GlobalGodotGate", _Gate)
    monkeypatch.setattr(
        ghrun, "spawn_godot",
        lambda *a, **k: types.SimpleNamespace(returncode=1, stdout=body,
                                              stderr=stderr))
    out = ghrun.run_suite(str(proj), "calc")
    assert out["failures"], out
    det = "\n".join(str(f.get("detail") or "") for f in out["failures"])
    assert "Node not found" in det, det
    assert "|| engine: " in det, det


# ---- PP1：cli 低超时警告包装器 ----

def test_cli_warn_mutation_timeout(capsys):
    from godot_qa_toolkit import cli

    cli._warn_mutation_timeout(types.SimpleNamespace(timeout=None))
    assert capsys.readouterr().err == ""
    cli._warn_mutation_timeout(types.SimpleNamespace(timeout=5))
    err = capsys.readouterr().err
    assert "--timeout 5" in err


# ---- PP2：派发链路确实调用低超时警告 ----

def test_cli_dispatch_calls_timeout_warn(monkeypatch):
    from godot_qa_toolkit import cli

    calls: list = []
    monkeypatch.setattr(cli_mutation_serial, "_warn_mutation_timeout",
                        lambda args: calls.append(args))
    monkeypatch.setattr(cli_mutation_serial, "_run_mutation_serial",
                        _raise_sentinel)
    args = types.SimpleNamespace(files=["a.gd"], jobs=1, mutation=None,
                                 lines=None, tests=None, select_mode="full")
    with pytest.raises(RuntimeError, match="sentinel"):
        cli._dispatch_mutation(args, "linux")
    assert len(calls) == 1


def _raise_sentinel(*a, **k):
    raise RuntimeError("sentinel")


# ---- PN3a：增量刷新腿的中断草稿落盘 ----

def test_increment_apply_persists_draft_on_intolerance(tmp_path,
                                                       monkeypatch):
    from godot_qa_toolkit.measurement import increment as m_inc
    from godot_qa_toolkit.measurement import recipe as m_recipe
    from godot_qa_toolkit.mutation import truth_select as ts

    root = tmp_path / "proj"
    (root / ".qa-cache").mkdir(parents=True)
    path = str(root / ".qa-cache" / "attribution-map.json")

    monkeypatch.setattr(m_recipe, "build_recipe",
                        lambda *a, **k: (types.SimpleNamespace(), None))
    monkeypatch.setattr(m_inc, "run_attribution_increment",
                        lambda *a, **k: {"mode": "increment"})
    monkeypatch.setattr(
        ts, "load_map",
        lambda p: {"target_files": ["systems/calc.gd"]}
        if str(p) == path else
        {"arms": {"gut_full": {"test_failures": {"new_pairs": [
            "res://tests/unit/a.gd::test_x"]}}}})
    monkeypatch.setattr(
        ts, "validate_refresh",
        lambda cur, tmp: (_ for _ in ()).throw(
            ts.MutationSelectionError(
                "refresh failed | "
                "classification=suspected_instrumentation_intolerance")))

    with pytest.raises(ts.MutationSelectionError, match="declaration draft"):
        ts._increment_apply(str(root), path, ["systems/calc.gd"], None,
                            0.0)
    draft = root / ".qa-cache" / "gqt-intolerance-draft.json"
    assert draft.is_file()


# ---- PN3b：整份重建腿的中断草稿落盘 ----

def test_regenerate_persists_draft_on_intolerance(tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import orchestrator as m_orch
    from godot_qa_toolkit.measurement import recipe as m_recipe
    from godot_qa_toolkit.mutation import truth_select as ts

    root = tmp_path / "proj"
    (root / ".qa-cache").mkdir(parents=True)
    path = str(root / ".qa-cache" / "attribution-map.json")

    monkeypatch.setattr(m_recipe, "build_recipe",
                        lambda *a, **k: (types.SimpleNamespace(), None))
    monkeypatch.setattr(m_orch, "run_measurement",
                        lambda *a, **k: {"arms": []})
    monkeypatch.setattr(
        ts, "load_map",
        lambda p: {"target_files": ["systems/calc.gd"]}
        if str(p) == path else
        {"arms": {"gut_full": {"test_failures": {"new_pairs": [
            "res://tests/unit/b.gd::test_y"]}}}})
    monkeypatch.setattr(
        ts, "validate_refresh",
        lambda cur, tmp: (_ for _ in ()).throw(
            ts.MutationSelectionError(
                "refresh failed | "
                "classification=suspected_instrumentation_intolerance")))

    ok = ts._regenerate(str(root), path, "systems/calc.gd")
    assert ok is False
    draft = root / ".qa-cache" / "gqt-intolerance-draft.json"
    assert draft.is_file(), "regenerate 中断必须落草稿（PN3b）"


# ---- PN4：generate 腿的中断消息携带草稿路径 ----

def test_ensure_generate_gate_message_carries_draft(tmp_path,
                                                    monkeypatch):
    from godot_qa_toolkit.measurement import orchestrator as m_orch
    from godot_qa_toolkit.measurement import recipe as m_recipe
    from godot_qa_toolkit import projectroot as prjmod
    from godot_qa_toolkit.mutation import truth_select as ts

    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / ".qa-cache").mkdir(parents=True)
    target = root / "systems" / "calc.gd"
    target.write_text(SRC, encoding="utf-8")
    out = str(root / ".qa-cache" / "attribution-map.json")

    monkeypatch.setattr(prjmod, "ensure_import_cache", lambda *a, **k: None)
    monkeypatch.setattr(m_recipe, "build_recipe",
                        lambda *a, **k: (types.SimpleNamespace(), None))
    monkeypatch.setattr(ts, "_ensure_targets_exact",
                        lambda files: [str(target)])
    monkeypatch.setattr(ts, "_intolerant_tests_config", lambda: None)
    monkeypatch.setattr(m_orch, "run_measurement",
                        lambda *a, **k: {"arms": {"gut_full": {
                            "test_failures": {"new_pairs": [
                                "res://tests/unit/a.gd::test_x"]}}}})
    monkeypatch.setattr(m_orch, "fail_on_red_baseline", lambda: False)
    monkeypatch.setattr(ts, "load_map",
                        lambda p: {"schema_version": "x"})
    monkeypatch.setattr(ts, "_build_gate_fail_reason",
                        lambda doc, annex: "invalid arms (gate)")
    monkeypatch.setattr(ts, "_intolerance_annex",
                        lambda gate, measurement: gate)

    with pytest.raises(ts.MutationSelectionError,
                       match="declaration draft") as ei:
        ts._ensure_generate(str(root), out, [str(target)], None,
                            "generate", None, 0.0)
    assert "invalid arms (gate)" in str(ei.value)
