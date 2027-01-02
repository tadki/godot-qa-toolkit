"""SEE-1546 M2 risk unit tests（本文件承接 identity/probe、shadow 选择与 performance 契约部分）。

SEE-1831② 自原 `test_risk_see1546.py` 按主题拆分：测试函数体与断言逐字搬移，
分节注释与模块说明按归属回填；`identity_unnamed_probe`（原文件无引用的死函数）
经登记退役未随迁。原文件模块说明：
SEE-1546 M2 risk unit tests: function identity/probe manifest (§SPEC-006),
CRAP-Line formula and state contract (§SPEC-007), shadow selection (§SPEC-008)
and the performance field contract (§SPEC-014)."""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
from pathlib import Path

import pytest

from godot_qa_toolkit.risk.contract import (
    SCORE_STATUS_VALUES,
    build_shadow_record,
    classify_file_state,
)
from godot_qa_toolkit.risk.formula import CRAP_LINE_VERSION, crap_line_score
from godot_qa_toolkit.risk.identity import (
    collect_function_identities,
    build_probe_manifest,
    t_census,
)

from tests.support.kol_snapshot import should_skip_without_kol, kol_snapshot  # noqa: F401 — kol_snapshot 为 pytest fixture 注册缝

_SKIP_NO_KOL = pytest.mark.skipif(
    should_skip_without_kol(),
    reason="KOL tree not found (set KOL_ROOT or SEE1288_REPO) — "
           "real-tree check skipped",
)

# --------------------------------------------------------------------------
# §SPEC-006: function identity + probe manifest + instrumentation
# --------------------------------------------------------------------------

IDENTITY_SRC = (
    "extends RefCounted\n"
    "\n"
    "func alpha(a: int) -> int:\n"
    "\tif a > 0:\n"
    "\t\treturn a\n"
    "\treturn 0\n"
    "\n"
    "func beta() -> void:\n"
    "\tprint(1)\n"
)

STRICT = (
    "extends RefCounted\n"
    "\n"
    "func host(x: int) -> int:\n"
    "\tvar f := func(v: int) -> int:\n"
    "\t\tif v > 0:\n"
    "\t\t\treturn v\n"
    "\t\treturn 0\n"
    "\treturn f(x)\n"
)

INNER = (
    "extends RefCounted\n"
    "\n"
    "class Inner:\n"
    "\tfunc method() -> int:\n"
    "\t\treturn 1\n"
    "\n"
    "func top() -> int:\n"
    "\treturn 2\n"
)

def test_identity_collects_lex_path_spans_and_cc():
    identities = collect_function_identities(IDENTITY_SRC, file_label="x.gd")
    assert [i.name for i in identities] == ["alpha", "beta"]
    alpha = identities[0]
    assert alpha.lex_path == "alpha"
    assert alpha.start_line == 3 and alpha.end_line >= 6
    assert alpha.cc == 2  # 1 + if
    assert alpha.function_id.startswith("x.gd::")
    assert identities[1].cc == 1

def test_probe_manifest_maps_each_probe_to_one_function():
    identities = collect_function_identities(IDENTITY_SRC, file_label="x.gd")
    rows, manifest = build_probe_manifest(IDENTITY_SRC, identities)
    assert len(rows) == len(manifest) > 0
    owner_ids = {r["function_id"] for r in rows}
    assert owner_ids <= {i.function_id for i in identities}
    if len(owner_ids) >= 2:
        # probes exist for both functions
        counts = {}
        for r in rows:
            counts[r["function_id"]] = counts.get(r["function_id"], 0) + 1
        assert all(c > 0 for c in counts.values())

def test_manifest_t_equals_i_and_unambiguous_ownership():
    identities = collect_function_identities(IDENTITY_SRC, file_label="x.gd")
    rows, manifest = build_probe_manifest(IDENTITY_SRC, identities)
    t_set = t_census(identities)
    i_set = {row["line"] for row in rows}
    assert t_set == i_set  # T = I
    assert all(row["function_id"] is not None for row in rows)  # ownership complete
    assert all(row["owner_ambiguous"] is False for row in rows)

def test_static_function_counted_once_in_identity():
    src = (
        "extends RefCounted\n"
        "\n"
        "static func helper() -> int:\n"
        "\treturn 1\n"
        "\n"
        "func caller() -> int:\n"
        "\treturn helper()\n"
    )
    identities = collect_function_identities(src, file_label="x.gd")
    assert [i.name for i in identities] == ["helper", "caller"]
    assert identities[0].kind == "func_def"

def test_instrumentation_gap_flags_class_def_body():
    """class_def bodies are pruned from instrumentation (SEE-1367): the
    identity layer must expose the gap instead of pretending T=I."""
    identities = collect_function_identities(INNER, file_label="x.gd")
    rows, _ = build_probe_manifest(INNER, identities)
    covered_lines = {row["line"] for row in rows}
    # top() body is instrumentable; Inner.method body is not
    top = next(i for i in identities if i.name == "top")
    inner = next(i for i in identities if i.name == "method")
    assert any(top.start_line < ln <= top.end_line for ln in covered_lines)
    assert not any(inner.start_line < ln <= inner.end_line for ln in covered_lines)

def test_lambda_and_inner_class_never_mix_into_host_denominator():
    """PR-A re-anchor (plan §4.4 P1 denominator split): lambda body lines
    belong to the standalone lambda entry — the host denominator excludes
    them, which is exactly the "never mixed into the host denominator" pin."""
    identities = collect_function_identities(STRICT, file_label="x.gd")
    names = [i.name for i in identities]
    assert names == ["host"]  # lambda is not a function identity of its own
    host = identities[0]
    rows, _ = build_probe_manifest(STRICT, identities)
    host_fid = host.function_id
    lam_fid = f"{host_fid}.<lambda#1>"
    assert all(
        r["function_id"] in (host_fid, lam_fid) for r in rows
    ), str(rows)
    # lambda body lines are attributed to the lambda entry, never the host
    host_lines = {r["line"] for r in rows if r["function_id"] == host_fid}
    lam_lines = {r["line"] for r in rows if r["function_id"] == lam_fid}
    assert lam_lines, "lambda body has no probes"
    assert not (host_lines & lam_lines)


# --------------------------------------------------------------------------
# §SPEC-008: eligible selection and negative lanes
# --------------------------------------------------------------------------

def test_eligible_files_satisfy_selection_rules():
    from godot_qa_toolkit.risk.identity import file_profile

    good = file_profile(IDENTITY_SRC, file_label="x.gd")
    assert good["has_lambda"] is False
    assert good["has_inner_class"] is False
    assert good["t_equal_i"] is True
    assert good["eligible"] is True

def test_three_negative_files_route_to_gap_lanes():
    from godot_qa_toolkit.risk.identity import file_profile

    lam = file_profile(STRICT, file_label="lambda.gd")
    inner = file_profile(INNER, file_label="inner.gd")
    # SEE-1769 §SPEC-003 收窄：`var def := 1` 这类局部变量改名不再进
    # sanitized_ir_projection 车道——只有被改名的**函数名/类声明名**才
    # 不可评分（func 名为 `def` 的声明被改名）。
    func_named_def = file_profile(
        "func def() -> void:\n\treturn 1\n",
        file_label="vardef.gd",
    )
    local_var_def = file_profile(
        "func f() -> void:\n\tvar def := 1\n\tprint(def)\n",
        file_label="localdef.gd",
    )
    assert lam["eligible"] is False and lam["gap_lane"] == "lambda_decision_gap"
    assert inner["eligible"] is False and inner["gap_lane"] == "partial_instrumentation"
    assert func_named_def["eligible"] is False
    assert func_named_def["gap_lane"] == "sanitized_ir_projection"
    assert local_var_def["eligible"] is True, local_var_def["gap_lane"]

def test_zero_hit_file_stays_unknown_not_true_zero():
    state = classify_file_state(executable_probes=4, probes_fired=4, hits=0,
                                gut_ok=True, run_error=False, timeout=False)
    assert state == "unknown"
    assert state != "true_zero_coverage"

# --------------------------------------------------------------------------
# §SPEC-014: performance field contract (structural)
# --------------------------------------------------------------------------

def test_shadow_report_performance_fields():
    from godot_qa_toolkit.risk.shadow import (
        PERFORMANCE_FIELDS,
        build_performance_block,
    )

    perf = build_performance_block(
        complexity_runs={"baseline_median_s": 1.0, "head_median_s": 1.1},
        coverage_runs=[{"file": "a.gd", "baseline_median_s": 1.0, "head_median_s": 1.2}],
        risk_static={"max_seconds_per_file": 0.01, "max_share_of_total": 0.02},
        extra_gut_rounds=0,
    )
    assert set(PERFORMANCE_FIELDS) <= set(perf)
    assert perf["complexity"]["head_median_ratio"] == pytest.approx(1.1)
    assert perf["coverage"][0]["head_median_ratio"] == pytest.approx(1.2)
    assert perf["extra_gut_rounds"] == 0

# --------------------------------------------------------------------------
# Real KOL eligibility spot-check (needs KOL_ROOT)
# --------------------------------------------------------------------------

def test_probe_without_owner_is_skipped_not_miscounted():
    """A probe line falling outside every function span must be skipped in
    per-function stats — never attributed to an arbitrary host."""
    from godot_qa_toolkit.risk.shadow import _function_stats

    profile = {
        "probes": [
            {"probe_id": 0, "line": 3, "function_id": None, "owner_ambiguous": False},
            {"probe_id": 1, "line": 4, "function_id": "x.gd::f", "owner_ambiguous": False},
        ]
    }
    stats = _function_stats(profile, {4})
    assert stats == [{"function_id": "x.gd::f", "total": 1, "covered": 1}]

def test_classify_no_probe_fired_is_run_error_lane():
    state = classify_file_state(executable_probes=3, probes_fired=0, hits=0,
                                gut_ok=True, run_error=False, timeout=False)
    assert state == "run_error"

def test_identity_handles_plain_assignments_and_failed_conversion(monkeypatch):
    """Module-level assignments carry no function identity (skipped); a gd2py
    conversion failure in the sanitized-projection probe must not crash."""
    from godot_qa_toolkit.risk import identity as identity_mod

    src = "extends RefCounted\n\nvar top := 1\n\nfunc f() -> void:\n\tpass\n"
    ids = collect_function_identities(src, file_label="x.gd")
    assert [i.name for i in ids] == ["f"]

    def boom(_src: str) -> str:
        raise RuntimeError("no gd2py here")

    monkeypatch.setattr("gdtoolkit.gd2py.convert_code", boom)
    assert identity_mod._uses_sanitized_projection(src) is False

def test_partition_sources_splits_by_static_eligibility(tmp_path: Path):
    from godot_qa_toolkit.risk.shadow import partition_sources

    root = tmp_path / "proj"
    root.mkdir()
    good = root / "good.gd"
    good.write_text(IDENTITY_SRC, encoding="utf-8")
    neg = root / "neg.gd"
    neg.write_text(STRICT, encoding="utf-8")
    eligible, negatives = partition_sources([good, neg], str(root))
    assert set(eligible) == {"good.gd"}
    assert set(negatives) == {"neg.gd"}

def test_partition_sources_label_fallbacks(tmp_path: Path):
    """Without a project root (or for paths outside it) the label falls back
    to the bare file name — the report never crashes on foreign paths."""
    from godot_qa_toolkit.risk.shadow import partition_sources

    root = tmp_path / "proj"
    root.mkdir()
    inside = root / "inside.gd"
    inside.write_text(IDENTITY_SRC, encoding="utf-8")
    outside = tmp_path / "outside.gd"
    outside.write_text(IDENTITY_SRC, encoding="utf-8")
    eligible_no_root, _ = partition_sources([outside], None)
    assert set(eligible_no_root) == {"outside.gd"}
    eligible_foreign, _ = partition_sources([outside], str(root))
    assert set(eligible_foreign) == {"outside.gd"}

def test_identity_names_functions_from_registry_contract():
    """PR-A re-anchor: function names come from the registry contract
    (func_header first NAME token). The header-less func_def defensive branch
    (`<unnamed>` entry) is unreachable for gdtoolkit output — disclosed as a
    defensive arc, covered by the registry unit suite."""
    from godot_qa_toolkit.registry.functions import build_file_registry

    registry = build_file_registry("func f():\n\tpass\n", file_label="x.gd")
    assert [e["name"] for e in registry["entries"]] == ["f"]

def test_run_shadow_from_paths_static_only(tmp_path: Path):
    from godot_qa_toolkit.risk.shadow import run_shadow_from_paths

    root = tmp_path / "proj"
    root.mkdir()
    good = root / "good.gd"
    good.write_text(IDENTITY_SRC, encoding="utf-8")
    neg = root / "neg.gd"
    neg.write_text(STRICT, encoding="utf-8")
    report = run_shadow_from_paths(
        paths=[good, neg],
        project_root=str(root),
        skip_measure=True,
        performance_input={
            "complexity": {"baseline_median_s": 1.0, "head_median_s": 1.0},
            "coverage": [],
            "gherkin_cost": {"samples": [{"feature": "f", "total_s": 1.0}]},
        },
    )
    assert report["confidence"]["sample_files"] == 1
    assert report["performance"]["extra_gut_rounds"] == 0
    assert report["gherkin_cost"]["samples"][0]["feature"] == "f"
    assert report["unknown"]["share"] == 1.0  # static-only: everything unknown

def test_run_shadow_from_paths_delegates_to_default_measure(
    tmp_path: Path, monkeypatch
):
    from godot_qa_toolkit.risk import shadow as shadow_mod

    root = tmp_path / "proj"
    root.mkdir()
    good = root / "good.gd"
    good.write_text(IDENTITY_SRC, encoding="utf-8")
    calls: list[tuple[str, str | None]] = []
    captured_stores: list[object] = []

    def fake_run_coverage(file_path, project_root, min_percent,
                          timeout_s=None, tests_glob=None,
                          evidence_out=None):
        calls.append((file_path, tests_glob))
        summary = {
            "total_lines": 3,
            "covered_lines": 3,
            "probes_fired": 3,
            "hits_lines": [4, 5, 7],
        }
        out = {"ok": True, "summary": summary}
        if evidence_out:
            # PR-B evidence contract: bundle lands in the evidence dir
            import hashlib
            run_uuid = "prc-delegate-0000-0000-000000000000"
            src_sha = hashlib.sha256(
                Path(file_path).read_text(encoding="utf-8").encode("utf-8")
            ).hexdigest()
            bundle = {
                "evidence_version": "coverage-evidence/2",
                "run_uuid": run_uuid,
                "recovered": False,
                "target": {"file": file_path, "sha256": src_sha},
                "recipe": {"arm": "gut_full", "tests_glob": tests_glob},
                "probe_manifest": {"manifest_version": "probe-manifest/2",
                                   "inline": {}},
                "T": [], "I": [], "C": [], "census_gaps": [],
                "sentinels": {"probes_fired": 3, "vacuous": False,
                              "run_error": False, "timeout": False,
                              "zero_tests": False, "gut_ok": True,
                              "transport_anomaly": 0},
                "entry_states": [],
                "file_state": "bundle_only",
            }
            ev = Path(evidence_out)
            ev.mkdir(parents=True, exist_ok=True)
            (ev / f"{run_uuid}.json").write_text(
                json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
            summary["run_uuid"] = run_uuid
        return out

    monkeypatch.setattr(
        "godot_qa_toolkit.coverage.runner.run_coverage",
        fake_run_coverage
    )
    # SEE-1717 §SPEC-023 改钉：动态面默认单次装载闭包——不再逐文件
    # （文件 × 测试面）各跑一轮 run_coverage（基点三连测）。B07a 等价
    # 适配：行事实经账本探针记录种子（全路径身份），闭包批量装载。
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "integration").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (root / "tests" / "integration" / "test_b.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (root / "addons" / "gqt_gherkin").mkdir(parents=True, exist_ok=True)
    (root / "addons" / "gqt_gherkin" / "adapter.gd").write_text(
        "# adapter\n", encoding="utf-8")
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        "# harness\n", encoding="utf-8")
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.digest import sha256_file

    root_s = str(root)
    recs = [
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/unit/test_a.gd::t1",
                       script="res://tests/unit/test_a.gd",
                       lines={"good.gd": [4, 5]}, verdict="green"),
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/integration/test_b.gd::t2",
                       script="res://tests/integration/test_b.gd",
                       lines={"good.gd": [5, 7]}, verdict="green"),
        ls.make_record(root_s, lane="test", arm="gherkin",
                       identity="gherkin://features/g.feature::s1",
                       script="res://features/g.feature",
                       lines={"good.gd": [7]}, verdict="green",
                       feature_key="g", feature_path="features/g.feature"),
    ]
    meta = {
        "arms_state": {
            "gut_full": {"bundles": 1, "pairs": 3, "probes_fired": 3,
                         "state": "valid", "vacuous": False},
            "gherkin": {"bundles": 1, "pairs": 1, "probes_fired": 1,
                        "state": "valid", "vacuous": False},
        },
        "file_sha256": {"good.gd": sha256_file(good)},
        "tests_face": {"tests/unit/test_a.gd": sha256_file(
            root / "tests" / "unit" / "test_a.gd"),
            "tests/integration/test_b.gd": sha256_file(
                root / "tests" / "integration" / "test_b.gd")},
        "feature_sha256": {},
    }
    ls.put_records(root_s, recs, meta_updates=meta)
    ls.merge_heads(root_s, {
        "target_files": toolchain_face.production_gd_universe(root_s),
        "instrumentable_lines": {"good.gd": [4, 5, 7]},
        "file_identities": {},
    })
    report = shadow_mod.run_shadow_from_paths(
        paths=[good], project_root=str(root), skip_measure=False
    )
    # 单次装载：run_coverage 零调用；覆盖行集来自账本一次批量扫描。
    assert calls == []
    assert report["performance"]["extra_gut_rounds"] == 0
    assert report["records"]
    diag = report["coverage_diagnostic"][0]
    assert diag["unit_covered_lines"] == 2, "unit 面交集过滤"
    assert diag["gut_full_covered_lines"] == 3, "GUT 全量臂行集来自单次地图扫描"
    assert diag["gherkin_covered_lines"] == 1, "gherkin 臂边入诊断组"
    assert diag["union_covered_lines"] == 3, "并集行集来自单次地图扫描"

