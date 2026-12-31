"""SEE-1546 M2 risk unit tests（本文件承接 CRAP-Line 公式与状态契约部分）。

SEE-1831② 自原 `test_risk_see1546.py` 按主题拆分：测试函数体与断言逐字搬移，
分节注释与模块说明按归属回填；`identity_unnamed_probe`（原文件无引用的死函数）
经登记退役未随迁。原文件模块说明：
SEE-1546 M2 risk unit tests: function identity/probe manifest (§SPEC-006),
CRAP-Line formula and state contract (§SPEC-007), shadow selection (§SPEC-008)
and the performance field contract (§SPEC-014)."""


from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.support.kol_snapshot import (
    kol_snapshot,  # noqa: F401 — pytest fixture 注册缝
    should_skip_without_kol,
)

_SKIP_NO_KOL = pytest.mark.skipif(
    should_skip_without_kol(),
    reason="KOL tree not found (set KOL_ROOT or SEE1288_REPO) — "
           "real-tree check skipped",
)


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

# --------------------------------------------------------------------------
# §SPEC-007: record disclosure contract
# --------------------------------------------------------------------------

DISCLOSURE_FIELDS = {
    "coverage_semantics": "statement_start_line",
    "path_coverage": "not_measured",
    "assertion_effectiveness": "not_measured",
}

def _bundle_for(source: str, hits: list[int], sha: str) -> dict:
    """Deterministic evidence bundle in the coverage-evidence/2 shape, built
    from the real registry/manifest pipeline (same as runner would produce)."""
    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.registry.manifest import build_probe_manifest_v2

    registry = build_file_registry(source, file_label="x.gd")
    manifest = build_probe_manifest_v2(source, registry)
    hits_set = set(hits)
    plan_by_line = {p["line"]: p for p in manifest["probe_plan"]}
    c_rows = []
    per = {p["fid"]: p for p in manifest["per_function"]}
    for fid, pf in per.items():
        covered = sorted(
            ln for ln in pf.get("t_line_ids", [])
            if ln in hits_set and ln in plan_by_line
            and plan_by_line[ln]["fid"] == fid
        )
        c_rows.append({"fid": fid, "covered": len(covered),
                       "covered_line_ids": covered})
    i_rows = [{"fid": fid, "i_lines": pf.get("i_lines", 0)}
              for fid, pf in per.items()]
    return {
        "evidence_version": "coverage-evidence/2",
        "target": {"sha256": sha},
        "probe_manifest": {"manifest_version": "probe-manifest/2",
                           "inline": manifest},
        "T": [{"fid": fid, "t_lines": pf.get("t_lines", 0),
               "line_ids": pf.get("t_line_ids", [])} for fid, pf in per.items()],
        "I": i_rows,
        "C": c_rows,
        "census_gaps": manifest["census_gaps"],
        "sentinels": {"probes_fired": len(hits)},
    }

SHADOW_TWO_FUNC_SRC = (
    "extends RefCounted\n"
    "\n"
    "func one() -> int:\n"
    "\treturn 1\n"
    "\n"
    "func two() -> int:\n"
    "\tif 1:\n"
    "\t\treturn 2\n"
    "\treturn 0\n"
)


# --------------------------------------------------------------------------
# §SPEC-007: CRAP-Line formula — the literal numeric gate
# --------------------------------------------------------------------------

def test_crap_line_formula_boundaries():
    """cc=6 with c=0/0.5/1 must be exactly 42 / 10.5 / 6."""
    assert crap_line_score(6, 0.0) == pytest.approx(42.0)
    assert crap_line_score(6, 0.5) == pytest.approx(10.5)
    assert crap_line_score(6, 1.0) == pytest.approx(6.0)
    assert CRAP_LINE_VERSION == "crap-line/1"

def test_crap_line_formula_is_monotone_and_raw_ratio():
    # raw 0-1 ratio, no pre-rounded percentage: c=0.005 behaves as 0.005
    assert crap_line_score(3, 0.0) == pytest.approx(12.0)
    assert crap_line_score(3, 1.0) == pytest.approx(3.0)
    high = crap_line_score(10, 0.1)
    low_cc = crap_line_score(2, 0.1)
    assert high > low_cc

def test_crap_line_rejects_invalid_denominator():
    """total==0 cannot produce a score — vacuous, not a perfect 100%."""
    assert crap_line_score(6, None) is None

def test_record_disclosure_fields_are_mandatory():
    record = build_shadow_record(
        function_id="systems/x.gd::f",
        name="f",
        lex_path="f",
        start_line=1,
        end_line=3,
        cc=2,
        covered=1,
        total=2,
        cov_source="gut_core",
    )
    assert record["crap_line"]["version"] == CRAP_LINE_VERSION
    for key, value in DISCLOSURE_FIELDS.items():
        assert record["crap_line"][key] == value
        assert record[key] == value
    assert record["evidence_level"] == "exploratory"
    assert record["crap_line"]["score"] == pytest.approx(crap_line_score(2, 0.5))
    assert record["score_status"] == "scored"

def test_vacuous_file_yields_null_coverage_and_no_score():
    state = classify_file_state(executable_probes=0, probes_fired=0, hits=0,
                                gut_ok=True, run_error=False, timeout=False)
    assert state == "vacuous"
    record = build_shadow_record(
        function_id="x.gd::empty", name="empty", lex_path="empty",
        start_line=1, end_line=2, cc=1, covered=None, total=None,
        cov_source="gut_core", state=state,
    )
    assert record["crap_line"]["coverage"] is None
    assert record["crap_line"]["score"] is None
    assert record["score_status"] == "vacuous"

def test_unknown_zero_hit_file_never_scored():
    """A whole file with probes fired but zero function hits stays unknown —
    never disguised as a true zero-coverage score."""
    state = classify_file_state(executable_probes=5, probes_fired=5, hits=0,
                                gut_ok=True, run_error=False, timeout=False)
    assert state == "unknown"
    record = build_shadow_record(
        function_id="x.gd::f", name="f", lex_path="f", start_line=1,
        end_line=2, cc=3, covered=None, total=None, cov_source="gut_core",
        state=state,
    )
    assert record["crap_line"]["score"] is None
    assert record["score_status"] == "unknown"

def test_run_error_states_never_score():
    for state, kwargs in {
        "run_error": dict(executable_probes=3, probes_fired=0, hits=0,
                          gut_ok=True, run_error=True, timeout=False),
        "timeout": dict(executable_probes=3, probes_fired=0, hits=0,
                        gut_ok=True, run_error=False, timeout=True),
        "suite_invalid": dict(executable_probes=3, probes_fired=3, hits=1,
                              gut_ok=False, run_error=False, timeout=False),
        "zero_tests": dict(executable_probes=3, probes_fired=0, hits=0,
                           gut_ok=True, run_error=False, timeout=False,
                           zero_tests=True),
    }.items():
        assert classify_file_state(**kwargs) == state

def test_score_status_values_cover_contract_states():
    for required in ("scored", "unknown", "vacuous", "cc_unmeasured",
                     "partial_instrumentation", "identity_mismatch",
                     "run_error", "timeout", "suite_invalid", "zero_tests",
                     "no_probe_fired", "invalid"):
        assert required in SCORE_STATUS_VALUES

def test_scored_state_with_missing_coverage_is_contract_violation():
    """§SPEC-060f 反例（Revy M-2）：scored + score=None 自相矛盾 record
    必须构造期拒绝（fail-loud），不得流出。"""
    with pytest.raises(ValueError):
        build_shadow_record(
            function_id="x.gd::f", name="f", lex_path="f", start_line=1,
            end_line=2, cc=2, covered=None, total=4, cov_source="gut_core",
            state="scored",
        )
    with pytest.raises(ValueError):
        build_shadow_record(
            function_id="x.gd::f", name="f", lex_path="f", start_line=1,
            end_line=2, cc=2, covered=1, total=0, cov_source="gut_core",
            state="scored",
        )
    # 合法 scored 路径不受影响：scored 必有分
    ok_record = build_shadow_record(
        function_id="x.gd::f", name="f", lex_path="f", start_line=1,
        end_line=2, cc=2, covered=1, total=4, cov_source="canonical_union",
        state="scored",
    )
    assert ok_record["crap_line"]["score"] == pytest.approx(
        crap_line_score(2, 0.25))
    assert ok_record["score_status"] == "scored"

def test_evidence_bundle_consumed_for_records(monkeypatch):
    """§SPEC-027: measure results carrying a bundle feed records from the
    bundle's per-entry T/I/C — the evidence lane replaces hits aggregation."""
    import hashlib
    from godot_qa_toolkit.risk import shadow as shadow_mod

    source = (
        "extends RefCounted\n"
        "\n"
        "func one() -> int:\n"
        "\treturn 1\n"
        "\n"
        "func two() -> int:\n"
        "\tif 1:\n"
        "\t\treturn 2\n"
        "\treturn 0\n"
    )
    src_sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
    captured = {}

    def fake_measure(label, src, tests_glob, lane="core"):
        bundle = _bundle_for(src, hits=[4, 7, 8, 9], sha=src_sha)
        captured["bundle"] = bundle
        covered_lines = sorted(
            ln for c in bundle["C"] for ln in c["covered_line_ids"]
        )
        return {"ok": True, "summary": {
            "total_lines": 4, "covered_lines": len(covered_lines),
            "probes_fired": len(covered_lines), "hits_lines": covered_lines,
            "wall_s": 0.01,
        }, "bundle": bundle}

    outcome = shadow_mod._measure_eligible_file(
        "x.gd", source, fake_measure,
        "res://tests/unit/container/", "res://tests/unit/"
    )
    rows = outcome["records"]
    assert len(rows) == 2
    by_name = {r["name"]: r for r in rows}
    assert by_name["one"]["covered"] == 1 and by_name["one"]["total"] == 1
    assert by_name["two"]["covered"] == 3 and by_name["two"]["total"] == 3
    assert all(r["cov_source"] == "two_arm_union" for r in rows)

def test_evidence_stale_sha_derives_stale_status():
    """§8-4 derivation: bundle target sha ≠ current source sha → every record
    goes stale (covered/total nulled, no score)."""
    import hashlib
    from godot_qa_toolkit.risk import shadow as shadow_mod

    source = SHADOW_TWO_FUNC_SRC
    src_sha = hashlib.sha256(source.encode("utf-8")).hexdigest()
    bundle = _bundle_for(source, hits=[3, 7], sha=src_sha)
    # drift the bundle's sha so it no longer matches the current source
    bundle["target"]["sha256"] = "stale" * 8
    profile = shadow_mod.file_profile(source, file_label="x.gd")
    per_entry, stale = shadow_mod._derive_per_entry(
        bundle, profile["functions"], source
    )
    assert stale is True
    assert all(e["state"] == "stale" for e in per_entry.values())

def test_evidence_host_lambda_gap_derives_cc_unmeasured():
    """§8-4: host lambda_gap > 0 → cc_unmeasured (WP1c 前出分车道不变)."""
    from godot_qa_toolkit.risk import shadow as shadow_mod
    from godot_qa_toolkit.risk.identity import file_profile
    import hashlib

    lam_src = (
        "extends RefCounted\n"
        "\n"
        "func host(x: int) -> int:\n"
        "\tvar f := func(v: int) -> int:\n"
        "\t\tif v > 0:\n"
        "\t\t\treturn v\n"
        "\t\treturn 0\n"
        "\treturn f(x)\n"
    )
    src_sha = hashlib.sha256(lam_src.encode("utf-8")).hexdigest()
    bundle = _bundle_for(lam_src, hits=[3], sha=src_sha)
    profile = file_profile(lam_src, file_label="x.gd")
    per_entry, stale = shadow_mod._derive_per_entry(
        bundle, profile["functions"], lam_src
    )
    host = per_entry["x.gd::host"]
    assert host["state"] == "cc_unmeasured"
    assert host["covered"] is None and host["total"] is None

def test_derive_per_entry_signature_helper_exists():
    from godot_qa_toolkit.risk import shadow as shadow_mod
    import hashlib
    import json

    from godot_qa_toolkit.registry.functions import build_file_registry
    from godot_qa_toolkit.registry.manifest import build_probe_manifest_v2

    src = SHADOW_TWO_FUNC_SRC
    sha = hashlib.sha256(src.encode()).hexdigest()
    reg = build_file_registry(src, file_label="x.gd")
    man = build_probe_manifest_v2(src, reg)
    profile_functions = [
        {"function_id": e["fid"], "lambda_gap": e["lambda_gap"]}
        for e in reg["entries"] if e["kind"] == "func_def"
    ]
    c_rows = [{"fid": fid, "covered": covered, "covered_line_ids": []}
              for fid, covered in (("x.gd::one", 1), ("x.gd::two", 3))]
    i_rows = [{"fid": fid, "i_lines": total}
              for fid, total in (("x.gd::one", 1), ("x.gd::two", 3))]
    bundle = {"C": c_rows, "I": i_rows, "target": {"sha256": sha}}

    per_entry, stale = shadow_mod._derive_per_entry(
        bundle, profile_functions, src,
        registry=reg, probe_manifest=man,
    )
    assert stale is False
    assert set(per_entry) == {"x.gd::one", "x.gd::two"}
    assert all(e["state"] == "scored" for e in per_entry.values())
    assert per_entry["x.gd::one"]["covered"] == 1
    assert per_entry["x.gd::two"]["covered"] == 3

def test_default_measure_consumes_real_bundle_by_snapshot_diff(
    tmp_path, monkeypatch
):
    """映射语义：只 mock 掉 godot——runner 真实 evidence 路径由**映射投影**
    生成 bundle（hits_lines=映射 covered），default_measure 用 snapshot diff
    定位（summary 不携带 run_uuid）。"""
    import tests.unit.attribution_fixtures as fx
    from godot_qa_toolkit.risk import shadow as shadow_mod

    proj = tmp_path / "proj"
    (proj / "utils").mkdir(parents=True)
    target = proj / "utils" / "calc.gd"
    target.write_text("func add(a, b):\n\tvar c = a + b\n\treturn c\n")
    (proj / "tests").mkdir()
    (proj / "tests" / "test_x.gd").write_text("extends Node\n")
    fx.write_map(proj, {"utils/calc.gd": ["test_x.gd::test_a"]})
    monkeypatch.setattr(
        "godot_qa_toolkit.gutexec.engine.detect_binary_kind",
        lambda *a, **k: "linux")
    monkeypatch.setattr(
        "godot_qa_toolkit.mutation.identity.identity_pack",
        lambda *a, **k: {"kind": "linux"})
    ev = tmp_path / "ev"
    ev.mkdir()

    measure = shadow_mod.default_measure(str(proj), evidence_out=str(ev))
    out = measure("utils/calc.gd", target.read_text(encoding="utf-8"),
                  "res://tests/")
    assert "bundle" in out
    bundle = out["bundle"]
    assert bundle["sentinels"]["gut_ok"] is True
    assert bundle["recovered"] is False
    assert [c["covered"] for c in bundle["C"]] == [1]  # covered={2} → fid 行 2

def test_crap_line_rejects_illegal_coverage_inputs():
    """§SPEC-053：非法覆盖率（越界/NaN）不得静默 clamp —— 必须显式拒绝。"""
    import math

    for bad in (1.0001, -0.0001, float("nan")):
        with pytest.raises(ValueError):
            crap_line_score(6, bad)
    # 合法边界仍精确
    assert crap_line_score(6, 0.0) == pytest.approx(42.0)
    assert crap_line_score(6, 1.0) == pytest.approx(6.0)

def test_recipe_cli_res_scheme_exclude_survives_colons(tmp_path: Path, monkeypatch):
    """D-W3A-1 real-path pin: `gqt measure suite --exclude
    gut_dir:res://tests/unit/quarantine/**:known flaky` — the entry contains
    `://`, so the OLD split(":", 2) truncated entry to `res` and swallowed the
    path into the reason (silent wrong recipe). The fixed parser takes scope
    at the FIRST colon and entry/reason at the LAST colon."""
    import argparse
    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.measurement.recipe as recipe_mod

    captured: dict = {}

    def spy_build(project_root, exclusions=None, **kwargs):
        captured["exclusions"] = list(exclusions or [])
        return {"recipe_version": "measurement-suite/3", "recipe_hash": "x",
                "gut_face": {"dirs": ["res://tests/unit/"]},
                "gherkin_face": {"features": [], "count": 1,
                                    "excluded": [], "harness": {}},
                "toolchain": {}, "exclusions": [], "failures": []}, None

    monkeypatch.setattr(recipe_mod, "build_recipe", spy_build)
    argv = ["measure", "suite", "--project-root", str(tmp_path),
            "--out", str(tmp_path / "recipe.json"),
            "--exclude", "gut_dir:res://tests/unit/quarantine/**:known flaky"]
    args = cli_mod.build_parser().parse_args(argv)
    cli_mod.cmd_measure_suite(args)
    rows = captured["exclusions"]
    assert len(rows) == 1
    row = rows[0]
    assert row["scope"] == "gut_dir"
    assert row["entry"] == "res://tests/unit/quarantine/**", (
        f"entry truncated by colon split: {row}"
    )
    assert row["reason"] == "known flaky"


@_SKIP_NO_KOL
def test_real_kol_selected_eligible_files_are_eligible(kol_snapshot: Path):
    from godot_qa_toolkit.risk.identity import file_profile

    for rel in (
        "systems/container/data_source.gd",
        "systems/item/item_factory.gd",
        "systems/container/cell/cell_factory.gd",
    ):
        src = (kol_snapshot / rel).read_text(encoding="utf-8")
        profile = file_profile(src, file_label=rel)
        assert profile["eligible"] is True, (rel, profile)
