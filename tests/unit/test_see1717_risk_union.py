"""SEE-1717 §SPEC-023（D-013 Owner 裁决 2026-12-10 01:09）—— `measure
risk` 覆盖口径对齐 `measure run`：

- score 车道 = GUT 臂 ∪ Gherkin 臂行事实并集 ∩ 可执行行（并集判定复用
  `coverage/union.py::union_file`，不另写一套）；
- 臂无效/缺席（disabled）→ 不出分（具名 run_error）；
- unit 面只出诊断块（不含 gherkin 边）；
- 无同配方复跑（每文件恰好 core + score 两次查询）；
- `measure risk` 不写覆盖缓存条目（`.qa-cache/gqt-coverage` 零新增）；
- 报告不再有 `noise` 块，`coverage_caliber` 披露并集口径；
- `--full-tests` 非默认值时 GUT 臂按给定目录取，不回落全量面。

B07a（SEE-1840）等价适配：种数据从旧图 JSON 改为账本探针记录
（`ledger_store` 公开接口），map_measure 批量装载账本行事实；业务断言
逐字保留。
"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.risk import shadow

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

# 正对照（coverlink 默认写缓存路径）用的兼容图 doc（内存形态，不落盘；
# tests_face/arms_state 由 `_project` 后补盘上真值——reject 链可过）。
_LEGACY_DOC = {
    "schema_version": "test-attribution/7",
    "recipe_hash_pristine": "pristine",
    "tests_face": {},
    "arms_state": {"gut_full": {"bundles": 1, "pairs": 2,
                                "probes_fired": 3, "state": "valid"}},
    "instrumentable_lines": {"systems/calc.gd": [5, 6, 7]},
    "arms": {"gut_full": {
        "line_to_tests": {"systems/calc.gd": {
            "5": ["res://tests/unit/test_a.gd::t1"],
            "6": ["res://tests/other/test_b.gd::t2"]}},
    }},
}


def _project(tmp_path: Path, *, gherkin_state: str = "valid",
             with_gherkin: bool = True,
             gherkin_lines: "tuple | list" = (7, 99)) -> Path:
    """账本种子的合成项目：tests/ 树落盘真实文件（tests_face 现算对账
    过）；行事实 = GUT 臂 {5,6}（test_a/test_b）+ Gherkin 臂 gherkin_lines。"""
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.digest import sha256_file

    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "other").mkdir(parents=True)
    (root / "addons" / "gqt_gherkin").mkdir(parents=True)
    (root / "addons" / "gqt_gherkin" / "adapter.gd").write_text(
        "# adapter\n", encoding="utf-8")
    (root / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        "# harness\n", encoding="utf-8")
    (root / "systems" / "calc.gd").write_text(SRC, encoding="utf-8")
    (root / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (root / "tests" / "other" / "test_b.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    root_s = str(root)
    recs = [
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/unit/test_a.gd::t1",
                       script="res://tests/unit/test_a.gd",
                       lines={"systems/calc.gd": [5]}, verdict="green"),
        ls.make_record(root_s, lane="test", arm="gut_full",
                       identity="res://tests/other/test_b.gd::t2",
                       script="res://tests/other/test_b.gd",
                       lines={"systems/calc.gd": [6]}, verdict="green"),
    ]
    arms_state = {"gut_full": {"bundles": 1, "pairs": 2, "probes_fired": 3,
                               "state": "valid", "vacuous": False}}
    fshas = {}
    if with_gherkin:
        gh_state = {"bundles": 1, "pairs": 1, "probes_fired": 2,
                    "state": gherkin_state, "vacuous": False}
        if gherkin_state == "invalid":
            gh_state["invalid_reason"] = "gherkin_arm_rebuild_failed"
        arms_state["gherkin"] = gh_state
        recs.append(ls.make_record(
            root_s, lane="test", arm="gherkin",
            identity="gherkin://features/calc.feature::roll",
            script="res://features/calc.feature",
            lines={"systems/calc.gd": list(gherkin_lines)}, verdict="green",
            feature_key="calc", feature_path="features/calc.feature"))
    meta = {
        "arms_state": arms_state,
        "file_sha256": {"systems/calc.gd": sha256_file(
            root / "systems" / "calc.gd")},
        "tests_face": {"tests/unit/test_a.gd": sha256_file(
            root / "tests" / "unit" / "test_a.gd"),
            "tests/other/test_b.gd": sha256_file(
                root / "tests" / "other" / "test_b.gd")},
        "feature_sha256": fshas,
    }
    ls.put_records(root_s, recs, meta_updates=meta)
    ls.merge_heads(root_s, {
        "target_files": toolchain_face.production_gd_universe(root_s),
        "instrumentable_lines": {"systems/calc.gd": [5, 6, 7]},
        "file_identities": {},
    })
    return root


def test_score_lane_unions_both_arms(tmp_path):
    """score 车道 = GUT 臂 {5,6} ∪ Gherkin 臂 {7}（∩ 可执行行）=
    {5,6,7}；summary 披露两臂并集口径与各臂覆盖数。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None, lane="score")
    assert out["ok"] is True
    s = out["summary"]
    assert sorted(s["hits_lines"]) == [5, 6, 7]
    assert s["coverage_caliber"] == "two_arm_union"
    assert s["union"]["valid"] is True
    assert s["union"]["invalid_reason"] is None
    arms = {a["arm"]: a["covered"] for a in s["union"]["arms"]}
    assert arms == {"gut_full": 2, "gherkin": 1}
    assert s["union"]["gherkin_contribution_lines"] == [7]
    assert s["probes_fired"] == 3
    assert s["probes_source"] == "map_arms_state"


def test_unit_face_stays_diagnostic_only(tmp_path):
    """unit 面照旧：只含 unit 目录 GUT 边，不并 gherkin 边。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, "res://tests/unit/", lane="core")
    assert out["ok"] is True
    assert sorted(out["summary"]["hits_lines"]) == [5]


def test_gherkin_lines_intersect_instrumentable(tmp_path):
    """gherkin 行 99 不在可执行行面 → 不进并集（行集 ∩ 可执行行）。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None, lane="score")
    assert 99 not in out["summary"]["hits_lines"]


def test_invalid_gherkin_arm_no_score(tmp_path):
    """gherkin 臂 invalid → union 判定无效 → 不出分（具名 run_error）。"""
    root = _project(tmp_path, gherkin_state="invalid")
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None, lane="score")
    assert out["ok"] is False
    assert out["summary"]["run_error"] is True
    err = out["summary"]["error"]
    assert "union_invalid" in err
    assert "arm_invalid:gherkin" in err


def test_missing_gherkin_arm_no_score(tmp_path):
    """账本无 gherkin 臂（单臂 / 显式暂停占位）→ 不出分。"""
    root = _project(tmp_path, with_gherkin=False)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, None, lane="score")
    assert out["ok"] is False
    assert "union_invalid" in out["summary"]["error"]
    assert "arm_invalid:gherkin" in out["summary"]["error"]


def test_full_tests_face_respected_on_gut_side(tmp_path):
    """`--full-tests` 非默认值：score 车道 GUT 臂按给定目录取（{6}），
    不回落全量面；并集仍含 gherkin 臂（{7}）。"""
    root = _project(tmp_path)
    m = shadow.map_scan_measure(str(root))
    out = m("systems/calc.gd", SRC, "res://tests/other/", lane="score")
    assert out["ok"] is True
    assert sorted(out["summary"]["hits_lines"]) == [6, 7]


def test_score_lane_writes_no_cache_entries(tmp_path, monkeypatch):
    """`measure risk` 不写覆盖缓存：`save_coverage` 零调用，
    `.qa-cache/gqt-coverage` 不出现。"""
    from godot_qa_toolkit import coverlink as cl

    root = _project(tmp_path)
    calls = {"n": 0}
    real_save = cl.save_coverage

    def counting_save(*a, **k):
        calls["n"] += 1
        return real_save(*a, **k)

    monkeypatch.setattr(cl, "save_coverage", counting_save)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/", lane="core")
    m("systems/calc.gd", SRC, None, lane="score")
    assert calls["n"] == 0, "measure risk 不得写覆盖缓存条目"
    assert not (root / ".qa-cache" / "gqt-coverage").exists()


def test_no_same_recipe_rerun_two_calls_per_file():
    """每 eligible 文件恰好两次查询（core 诊断 + score 并集），同配方
    第三次复跑删除。"""
    calls: list[str] = []

    def measure(label, source, tests_glob, lane="core"):
        calls.append(lane)
        return {"ok": True, "summary": {"hits_lines": [1, 2],
                                        "total_lines": 2,
                                        "covered_lines": 2,
                                        "probes_fired": 3, "wall_s": 0.0}}

    report = shadow.run_shadow(eligible_sources={"a.gd": SRC},
                               negative_sources={}, measure=measure)
    assert calls == ["core", "score"]
    assert report["coverage_diagnostic"][0]["union_covered_lines"] == 2


def test_coverage_diagnostic_four_groups_per_file_and_function():
    """D 项（Owner 2026-12-10 01:30）：诊断块四组数——unit 面 / GUT 全量
    臂 / Gherkin 臂 / 两臂并集，逐文件与逐函数都给；只有并集进 CRAP。"""

    def measure(label, source, tests_glob, lane="core"):
        if lane == "core":
            hits, arms_meta = [5], []
        else:
            hits = [5, 6, 7]
            arms_meta = [
                {"arm": "gut_full", "covered": 2, "lines": [5, 6],
                 "state": "valid"},
                {"arm": "gherkin", "covered": 2, "lines": [6, 7],
                 "state": "valid"},
            ]
        return {"ok": True,
                "summary": {"hits_lines": hits, "total_lines": 4,
                            "covered_lines": len(hits), "probes_fired": 3,
                            "wall_s": 0.01,
                            "coverage_caliber": "two_arm_union",
                            "union": {"verdict": "coverage-union/1",
                                      "valid": True,
                                      "invalid_reason": None,
                                      "arms": arms_meta}}}

    report = shadow.run_shadow(eligible_sources={"a.gd": SRC},
                               negative_sources={}, measure=measure)
    block = report["coverage_diagnostic"][0]
    assert block["unit_covered_lines"] == 1
    assert block["gut_full_covered_lines"] == 2
    assert block["gherkin_covered_lines"] == 2
    assert block["union_covered_lines"] == 3
    rows = block["per_function"]
    assert rows and all(set(r) >= {
        "function_id", "unit_covered", "gut_full_covered",
        "gherkin_covered", "union_covered"} for r in rows)
    # S-12：逐函数四列钉具体数值（work 探针行 {5,6,7,8}）
    assert rows[0] == {
        "function_id": "a.gd::work",
        "unit_covered": 1,
        "gut_full_covered": 2,
        "gherkin_covered": 2,
        "union_covered": 3,
    }
    assert rows[0]["unit_covered"] <= rows[0]["gut_full_covered"] <= \
        rows[0]["union_covered"]
    # 只有并集那组进 records（CRAP）
    assert report["records"][0]["recipe"]["cov_source"] == "two_arm_union"


def test_report_has_no_noise_block_and_discloses_caliber():
    """报告契约：无 `noise` 块；`coverage_caliber` 披露两臂并集口径。"""
    doc = shadow._report_document(
        ranking=[], unknown=[], coverage_diagnostic=[], negatives=[],
        per_file=[], sample_files=0, negative_files=0)
    assert "noise" not in doc
    assert "core_full" not in doc
    cal = doc["coverage_caliber"]
    assert cal["source"] == "two_arm_union"
    assert cal["arms"] == ["gut_full", "gherkin"]
    assert cal["verdict"] == "coverage-union/1"


def test_records_cov_source_is_two_arm_union():
    """records 的 cov_source 如实标注并集来源。"""
    def measure(label, source, tests_glob, lane="core"):
        return {"ok": True, "summary": {"hits_lines": [1, 2],
                                        "total_lines": 2,
                                        "covered_lines": 2,
                                        "probes_fired": 3, "wall_s": 0.0}}

    report = shadow.run_shadow(eligible_sources={"a.gd": SRC},
                               negative_sources={}, measure=measure)
    assert report["records"][0]["recipe"]["cov_source"] == "two_arm_union"


def test_union_file_verdict_reused(tmp_path, monkeypatch):
    """并集判定复用 coverage/union.union_file（计数钉住：score 车道
    每文件恰好一次，臂名 gut_full/gherkin）。"""
    import godot_qa_toolkit.coverage.union as cu

    root = _project(tmp_path)
    seen: list[tuple] = []
    real = cu.union_file

    def counting(a, b, **kw):
        seen.append((a["arm"], b["arm"]))
        return real(a, b, **kw)

    monkeypatch.setattr(cu, "union_file", counting)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, None, lane="score")
    assert seen == [("gut_full", "gherkin")]


def test_write_cache_off_skips_binding_computation(tmp_path, monkeypatch):
    """S-11（§SPEC-023）：`write_cache=False`（measure risk 两车道）不得为
    绑定包做整图摘要计算——`_projection_binding` 零调用；默认写缓存路径
    （mutation 预筛）绑定包照算（正对照）。B07a：measure risk 走账本批量
    装载（不经 coverlink 投影缝，绑定包零计算语义保留）；正对照改内存
    doc 直调既有写缓存入口。"""
    from godot_qa_toolkit import coverlink as cl

    root = _project(tmp_path)
    calls = {"n": 0}
    real_binding = cl._projection_binding

    def counting_binding(doc, rel):
        calls["n"] += 1
        return real_binding(doc, rel)

    monkeypatch.setattr(cl, "_projection_binding", counting_binding)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/", lane="core")
    m("systems/calc.gd", SRC, None, lane="score")
    assert calls["n"] == 0, (
        "measure risk 的账本批量装载不得计算绑定包（整图摘要与图大小"
        "成正比，逐文件路径零计算）")

    # 正对照：默认 write_cache=True（mutation 预筛）绑定包仍计算并落盘。
    doc = dict(_LEGACY_DOC)
    doc["file_sha256"] = {"systems/calc.gd": _sha_file(root / "systems" / "calc.gd")}
    doc["tests_face"] = {
        "tests/unit/test_a.gd": _sha_file(root / "tests" / "unit" / "test_a.gd"),
        "tests/other/test_b.gd": _sha_file(root / "tests" / "other" / "test_b.gd")}
    covered, why = cl.project_coverage_from_map(
        str(root), doc, str(root / "systems" / "calc.gd"),
        ["res://tests/unit/test_a.gd", "res://tests/other/test_b.gd"], None,
        current_recipe_pristine=doc.get("recipe_hash_pristine"),
        tests_face=doc.get("tests_face"))
    assert covered is not None and why is None, why
    assert calls["n"] >= 1, "默认写缓存路径绑定包必须照算（拒绝门保留）"
    assert (root / ".qa-cache" / "gqt-coverage").is_dir()


def _sha_file(p: Path) -> str:
    import hashlib

    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_diagnostic_four_groups_hand_calc_real_seam(tmp_path):
    """S-12：真装载（无桩）出四组数——逐文件与逐函数四列都等于按两臂
    行事实的手算，且恒有 unit ≤ gut_full ≤ union。手算：GUT 臂 {5,6}、
    Gherkin 臂 {7,99}∩可执行行={7}、并集 {5,6,7}、unit 面（test_a）
    {5}；函数 work 探针行 {5,6,7,8}。"""
    root = _project(tmp_path)
    report = shadow.run_shadow_from_paths(
        paths=[root / "systems" / "calc.gd"], project_root=str(root))
    diag = report["coverage_diagnostic"][0]
    assert diag["unit_covered_lines"] == 1
    assert diag["gut_full_covered_lines"] == 2
    assert diag["gherkin_covered_lines"] == 1
    assert diag["union_covered_lines"] == 3
    rows = {r["function_id"]: r for r in diag["per_function"]}
    row = rows["systems/calc.gd::work"]
    assert row == {
        "function_id": "systems/calc.gd::work",
        "unit_covered": 1,
        "gut_full_covered": 2,
        "gherkin_covered": 1,
        "union_covered": 3,
    }
    assert row["unit_covered"] <= row["gut_full_covered"] <= \
        row["union_covered"]
    assert diag["unit_covered_lines"] <= diag["gut_full_covered_lines"] <= \
        diag["union_covered_lines"]
    # 出分车道（records）确实消费并集那组
    rec = report["records"][0]
    assert rec["covered"] == 3 and rec["total"] == 4
    assert rec["recipe"]["cov_source"] == "two_arm_union"


def test_lanes_share_single_map_load(tmp_path, monkeypatch):
    """core 与 score 两车道同账本查询：批量装载次数恒 1（单次装载）。"""
    from godot_qa_toolkit.attrmap import ledger_query as lq

    root = _project(tmp_path)
    loads = {"n": 0}
    real_batch = lq.file_probe_coverage_batch

    def counting_batch(*a, **k):
        loads["n"] += 1
        return real_batch(*a, **k)

    monkeypatch.setattr(lq, "file_probe_coverage_batch", counting_batch)
    m = shadow.map_scan_measure(str(root))
    m("systems/calc.gd", SRC, "res://tests/unit/", lane="core")
    m("systems/calc.gd", SRC, None, lane="score")
    m("systems/calc.gd", SRC, None, lane="score")
    assert loads["n"] == 1
