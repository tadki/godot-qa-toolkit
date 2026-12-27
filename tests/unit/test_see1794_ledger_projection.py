"""SEE-1805 §SPEC-005：旧图投影——账本投影出的各表与现行派生结果逐表
相等；滤非 probe 与 invalid 臂；R4 全量写回剔除消失身份；
gut_fallback 继承 Gherkin 旧指针不被当前盘 sha 洗白。

臂内派生表基准走公开 `build_attribution_map`（现行管线同一实现）；
判定表按 §1.1 文档口径（universe=有效臂 test_to_lines 键并集）构钉。
全部纯 Python 玩具用例。"""


from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.measurement.attribution import build_attribution_map
from godot_qa_toolkit.measurement.shadowio import persist_duration_summary

from tests.unit.attribution_fixtures import (
    _feature_sha_of,
    install_recipe,
    pristine_recipe_hash,
    report_recipe_hash,
)


def _sha(p: Path) -> str:
    import hashlib

    return hashlib.sha256(p.read_bytes()).hexdigest()


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text("extends Node\nfunc f() -> void:\n\tpass\n",
                                  encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _arm_from_real_pipeline(idents: dict, script_idents: dict = None,
                            fid_by_line=None) -> dict:
    """现行派生单源：合成 attr 证据 + 注册表 → build_attribution_map。"""
    attr = {"prod.gd": {1: {"seen": set(), "cnt": {}, "fn": {},
                            "unattr_counts": {}, "phases": [0, 0, 0, 0]}}}
    test_tables: dict = {1: {}}
    script_tables: dict = {1: {}}
    slots = []
    slot = 1
    for ident in idents:
        test_tables[1][slot] = ident
        slots.append(slot)
        slot += 1
    for ident in (script_idents or {}):
        script_tables[1][slot] = ident
        slots.append(slot)
        slot += 1
    for s in slots:
        attr["prod.gd"][1]["seen"].add(s)
        attr["prod.gd"][1]["fn"][0] = attr["prod.gd"][1].get("fn", {}) \
            .get(0, set()) | {s}
    registries = (test_tables, script_tables)
    return build_attribution_map(
        "arm", attr, registries,
        probe_lines_by_rel={"prod.gd": [2]},
        block_map_by_rel={"prod.gd": {2: [2, 3]}},
        fid_by_line_by_rel=fid_by_line)


def _doc(proj: Path, *, gut_idents=(), script_idents=(), gh_idents=(),
         verdicts=None, gh_invalid=False, target_files=("prod.gd",),
         instrumentable=None) -> dict:
    gut = _arm_from_real_pipeline(
        list(gut_idents), list(script_idents),
        fid_by_line={"prod.gd": {2: "func_f"}})
    gut["arm"] = "gut_full"
    arms = {"gut_full": gut}
    states = {"gut_full": {"state": "valid", "bundles": 1, "pairs": 2,
                           "probes_fired": 6, "vacuous": False}}
    if gh_idents or gh_invalid:
        gh = _arm_from_real_pipeline(list(gh_idents))
        gh["arm"] = "gherkin"
        arms["gherkin"] = gh
        states["gherkin"] = (
            {"state": "invalid", "invalid_reason": "x"}
            if gh_invalid else
            {"state": "valid", "bundles": 1, "pairs": 1, "probes_fired": 2,
             "vacuous": False})
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": report_recipe_hash(proj),
        "recipe_hash_pristine": pristine_recipe_hash(proj),
        "recipe_buildable": True,
        "project_root": str(proj),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": _sha(proj / "prod.gd")},
        "target_files": list(target_files),
        "tests_face": {
            rel: _sha(proj / rel)
            for rel in ("tests/unit/test_a.gd", "tests/unit/test_b.gd")
            if (proj / rel).is_file()},
        "instrumentable_lines": (instrumentable
                                 if instrumentable is not None
                                 else {"prod.gd": [2, 3]}),
        "production_content_sha256": {"prod.gd":
                                      _sha(proj / "prod.gd")},
        "feature_sha256": _feature_sha_of(proj),
        "arms": arms,
        "arms_state": states,
        "test_verdicts": verdicts if verdicts is not None else {
            i: {"verdict": "green"} for i in gut_idents},
        "identity_collisions": [],
        "notes": [],
    }


TABLES = ("test_to_lines", "script_to_lines", "file_to_tests",
          "file_to_scripts", "line_to_tests", "test_to_functions")


def test_projection_tables_equal_current_derivation(tmp_path):
    """7 张点名表 + instrumentable_lines/target_files 与现行派生基准逐表
    相等（11.1：两顶层键一并比对）。"""
    proj = _proj(tmp_path)
    gut_idents = ["res://tests/unit/test_a.gd::test_a",
                  "res://tests/unit/test_b.gd::test_b"]
    script_idents = ["res://tests/unit/test_a.gd"]
    doc = _doc(proj, gut_idents=gut_idents, script_idents=script_idents)
    heads = li.ingest_writeback(str(proj), None, doc,
                                frozenset({"gut_full", "gherkin"}))
    assert heads["method_heads"], "指针已建"
    assert heads["target_files"] == ["prod.gd"], "11.1：target_files 顶层写回"
    assert heads["instrumentable_lines"] == {"prod.gd": [2, 3]}, \
        "11.1：instrumentable_lines 顶层写回"
    proj_doc = lp.project_legacy_doc(str(proj))
    assert proj_doc is not None
    base_arm = doc["arms"]["gut_full"]
    out_arm = proj_doc["arms"]["gut_full"]
    for t in TABLES:
        assert out_arm[t] == base_arm[t], t
    assert proj_doc["test_verdicts"] == doc["test_verdicts"]
    assert proj_doc["instrumentable_lines"] == doc["instrumentable_lines"]
    assert proj_doc["target_files"] == doc["target_files"]


def test_projection_filters_non_probe_and_invalid_arm(tmp_path):
    """非 probe 记录不进投影；invalid 臂边不出场（§SPEC-015）。"""
    proj = _proj(tmp_path)
    gut_idents = ["res://tests/unit/test_a.gd::test_a"]
    doc = _doc(proj, gut_idents=gut_idents, gh_idents=[
        "gherkin://feature/demo::s0"], gh_invalid=True)
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))
    # 塞一条非 probe 记录 + 指针（直写对象，绕过 make_record 的 probe 钉）
    foreign = lk.make_record(
        str(proj), lane="test", arm="gut_full",
        identity="res://tests/unit/test_a.gd::test_foreign",
        script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
        production_rels=["prod.gd"])
    foreign["source"] = "derived"
    ls.write_object(str(proj), foreign)
    ls.merge_heads(str(proj), {"method_heads": {foreign["identity"]:
                                                foreign["key"]}})
    proj_doc = lp.project_legacy_doc(str(proj))
    assert "gherkin" not in (proj_doc.get("arms") or {}), "invalid 臂不出场"
    arm = proj_doc["arms"]["gut_full"]
    assert "res://tests/unit/test_a.gd::test_foreign" not in \
        arm["test_to_lines"], "非 probe 记录不进投影"
    assert foreign["identity"] not in proj_doc["test_verdicts"]
    assert "res://tests/unit/test_a.gd::test_a" in arm["test_to_lines"]


def test_r4_full_writeback_prunes_deleted_test(tmp_path):
    """R4：整臂全量重跑（full_arms 含该臂）后已删测试不在 heads，投影
    与从零重建基准逐表相等。"""
    proj = _proj(tmp_path)
    both = ["res://tests/unit/test_a.gd::test_a",
            "res://tests/unit/test_b.gd::test_b"]
    doc1 = _doc(proj, gut_idents=both)
    li.ingest_writeback(str(proj), None, doc1, frozenset({"gut_full"}))
    heads1 = ls.read_heads(str(proj))
    assert len(heads1["method_heads"]) == 2
    (proj / "tests" / "unit" / "test_b.gd").unlink()
    doc2 = _doc(proj, gut_idents=["res://tests/unit/test_a.gd::test_a"])
    doc2["tests_face"].pop("tests/unit/test_b.gd", None)
    li.ingest_writeback(str(proj), doc1, doc2, frozenset({"gut_full"}))
    heads2 = ls.read_heads(str(proj))
    assert "res://tests/unit/test_b.gd::test_b" not in heads2["method_heads"]
    assert set(heads2["method_heads"]) == \
        {"res://tests/unit/test_a.gd::test_a"}
    proj_doc = lp.project_legacy_doc(str(proj))
    base = doc2["arms"]["gut_full"]
    out = proj_doc["arms"]["gut_full"]
    for t in TABLES:
        assert out[t] == base[t], t
    assert proj_doc["test_verdicts"] == doc2["test_verdicts"]


def test_gut_fallback_keeps_gherkin_not_washed(tmp_path):
    """gut_fallback（full_arms={"gut_full"}）：Gherkin 旧指针与记录对象
    保留，不按当前盘 sha 洗白。"""
    proj = _proj(tmp_path)
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    doc1 = _doc(proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
                gh_idents=["gherkin://feature/demo::s0"])
    li.ingest_writeback(str(proj), None, doc1,
                        frozenset({"gut_full", "gherkin"}))
    heads1 = ls.read_heads(str(proj))
    gh_ident = "gherkin://feature/demo::s0"
    gh_key1 = heads1["method_heads"][gh_ident]
    obj_path = ls.objects_dir(str(proj)) / f"{gh_key1}.json"
    bytes1 = obj_path.read_bytes()
    feat.write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 11 | 7    |\n", encoding="utf-8")
    doc2 = _doc(proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
                gh_idents=["gherkin://feature/demo::s0"])
    li.ingest_writeback(str(proj), doc1, doc2, frozenset({"gut_full"}))
    heads2 = ls.read_heads(str(proj))
    assert heads2["method_heads"][gh_ident] == gh_key1, "指针未洗白"
    assert obj_path.read_bytes() == bytes1, "Gherkin 旧对象逐字节保留"


def test_red_verdict_shape_and_zero_line_green_excluded(tmp_path):
    """判定表：universe=有效臂 test_to_lines 键并集；red 形状
    {verdict, classification, script}；0 行绿不在 universe。"""
    proj = _proj(tmp_path)
    gut_idents = ["res://tests/unit/test_a.gd::test_a"]
    verdicts = {
        "res://tests/unit/test_a.gd::test_a": {"verdict": "green"},
        "res://tests/unit/test_b.gd::test_b": {
            "verdict": "red", "classification": "pre_existing",
            "script": "res://tests/unit/test_b.gd"},
    }
    doc = _doc(proj, gut_idents=gut_idents, verdicts=verdicts)
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    proj_doc = lp.project_legacy_doc(str(proj))
    assert proj_doc["test_verdicts"] == verdicts


def test_export_only_when_fresh_and_atomic(tmp_path, monkeypatch):
    """export_legacy_map 自守：账本记录不新鲜不导出；新鲜时原子导出且
    磁盘图与投影一致。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=["res://tests/unit/test_a.gd::test_a"])
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    out = lp.export_legacy_map(str(proj))
    assert out is not None and Path(out).is_file()
    import hashlib

    before = hashlib.sha256(Path(out).read_bytes()).hexdigest()
    assert lp.export_legacy_map(str(proj)) == out
    assert hashlib.sha256(Path(out).read_bytes()).hexdigest() == before
    # 改生产文件 → 记录失配 → 拒绝导出、旧图字节不变
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tprint(2)\n", encoding="utf-8")
    assert lp.export_legacy_map(str(proj)) is None
    assert hashlib.sha256(Path(out).read_bytes()).hexdigest() == before


def test_duration_s_filled_from_summary_window(tmp_path):
    """耗时采集：t_start 时间窗内的摘要填 duration_s，窗外不填。"""
    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=["res://tests/unit/test_a.gd::test_a"])
    ident = "res://tests/unit/test_a.gd::test_a"
    # 合成执行腿 sink（真实形态：注册表 + 耗时 JSON，文件名带 uuid+pid；
    # xdg 根 = <home>/godot/app_userdata/<proj>，传 xdg 根给 persist）
    xdg_root = tmp_path / "xdg-run"
    xdg = xdg_root / "godot" / "app_userdata" / "proj"
    xdg.mkdir(parents=True)
    pid = "4242"
    (xdg / f"qa-cov-attr-tests-run-u1-{pid}.txt").write_text(
        f"slot 0\ttest\t{ident}\n", encoding="utf-8")
    (xdg / f"qa-cov-attr-dur-run-u1-{pid}.json").write_text(
        '{"0": 1500000}', encoding="utf-8")
    t0 = time.time()
    entries = persist_duration_summary(str(proj), "run-u1",
                                       [str(xdg_root)])
    assert entries.get(ident) == pytest.approx(1.5), entries
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}),
                        t_start=t0 - 30)
    rec = [r for r in ls.current_records(str(proj), lane="test")
           if r["identity"] == ident][0]
    assert rec["duration_s"] == pytest.approx(1.5)
    assert li.load_duration_window(str(proj),
                                   time.time() + 3600) == {}, "窗外过滤"
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}),
                        t_start=time.time() + 3600)
    rec2 = [r for r in ls.current_records(str(proj), lane="test")
            if r["identity"] == ident][0]
    # S2 同 key 首写为准：窗外重跑（同输入同 key）不产生新对象——耗时
    # 保留首写值，不刷新
    assert rec2["duration_s"] == pytest.approx(1.5)


def test_empty_ledger_projection_none(tmp_path):
    """空账本（无 heads）投影返回 None 且不导出。"""
    proj = _proj(tmp_path)
    assert lp.project_legacy_doc(str(proj)) is None
    assert lp.export_legacy_map(str(proj)) is None


# ═══════════════ 返修第 2 轮必补（H-6/LOW-5/LOW-6） ═══════════════


def _two_arm_doc(proj, *, gut_red_idents=(), gut_idents=("res://tests/"
                                                        "unit/test_a.gd"
                                                        "::test_a",),
                 verdicts=None):
    doc = _doc(proj, gut_idents=list(gut_idents),
               gh_idents=["gherkin://feature/demo::s0"])
    for ident in gut_red_idents:
        doc["test_verdicts"][ident] = {
            "verdict": "red", "classification": "pre_existing",
            "script": ident.partition("::")[0]}
    if verdicts is not None:
        doc["test_verdicts"] = verdicts
    return doc


def test_h6a_rerun_to_red_zero_line_replaces_green(tmp_path):
    """H-6(a)：重跑转红且零行 → 旧绿记录被替换（投影 verdicts 红、
    test_to_lines 无旧行），不再滞留假绿。"""
    proj = _proj(tmp_path)
    ident = "res://tests/unit/test_a.gd::test_a"
    doc1 = _doc(proj, gut_idents=[ident])
    li.ingest_writeback(str(proj), None, doc1, frozenset({"gut_full"}))
    # 增量产物：test_a 重跑后转红且零行（行表无该身份）
    doc2 = _doc(proj, gut_idents=[], verdicts={
        ident: {"verdict": "red", "classification": "pre_existing",
                "script": "res://tests/unit/test_a.gd"}})
    doc2["increment"] = {"rerun_scripts": ["tests/unit/test_a.gd"],
                         "dropped_scripts": [], "rerun_executions": [],
                         "gherkin_rerun_features": [],
                         "gherkin_dropped_features": [],
                         "increments_since_full": 1}
    li.ingest_writeback(str(proj), doc1, doc2, frozenset())
    proj_doc = lp.project_legacy_doc(str(proj))
    assert proj_doc["test_verdicts"][ident]["verdict"] == "red", \
        "H-6(a)：重跑转红零行不再滞留旧绿"
    assert ident not in proj_doc["arms"]["gut_full"]["test_to_lines"], \
        "H-6(a)：旧行事实已清"


def test_h6b_migration_full_projection_matches_artifact(tmp_path):
    """H-6(b) 必补 2/4：无账本迁移写回（基线含 GUT+Gherkin 两臂与红
    原始键、增量只重跑 GUT 一脚本）→ 投影各表与产物对应表逐表相等。"""
    proj = _proj(tmp_path)
    red_key = "res://tests/unit/test_b.gd::test_b_legacy_red"
    gh_green = {"gherkin://feature/demo::s0": {"verdict": "green"}}
    baseline = _two_arm_doc(
        proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
        verdicts={
            "res://tests/unit/test_a.gd::test_a": {"verdict": "green"},
            **gh_green,
            red_key: {"verdict": "red", "classification": "pre_existing",
                      "script": "res://tests/unit/test_b.gd"}})
    artifact = _two_arm_doc(
        proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
        verdicts={
            "res://tests/unit/test_a.gd::test_a": {"verdict": "green"},
            **gh_green,
            red_key: {"verdict": "red", "classification": "pre_existing",
                      "script": "res://tests/unit/test_b.gd"}})
    artifact["increment"] = {
        "rerun_scripts": ["tests/unit/test_a.gd"], "dropped_scripts": [],
        "rerun_executions": [], "gherkin_rerun_features": [],
        "gherkin_dropped_features": [], "increments_since_full": 1}
    assert ls.read_heads(str(proj)) is None
    li.ingest_writeback(str(proj), baseline, artifact,
                        frozenset())
    proj_doc = lp.project_legacy_doc(str(proj))
    assert proj_doc is not None
    for table in ("test_to_lines", "script_to_lines", "file_to_tests",
                  "file_to_scripts", "line_to_tests",
                  "test_to_functions"):
        assert proj_doc["arms"]["gut_full"][table] == \
            artifact["arms"]["gut_full"][table], table
    assert proj_doc["test_verdicts"] == artifact["test_verdicts"], \
        "H-6(b)：既有红原始键继承不丢"
    assert proj_doc["arms"]["gherkin"]["test_to_lines"] == \
        artifact["arms"]["gherkin"]["test_to_lines"], \
        "H-6(b)：Gherkin 臂迁移后不被清空"
    assert proj_doc["increment"]["increments_since_full"] == 1


def test_h6c_script_window_zero_hit_cleared(tmp_path):
    """H-6(c)：重跑脚本夹具窗口零命中 → 旧夹具窗口行被清（lines={})."""
    proj = _proj(tmp_path)
    script = "res://tests/unit/test_a.gd"
    doc1 = _doc(proj, script_idents=[script])
    li.ingest_writeback(str(proj), None, doc1, frozenset({"gut_full"}))
    rec1 = [r for r in ls.current_records(str(proj), lane="script")
            if r["identity"] == script][0]
    assert rec1["lines"].get("prod.gd"), "基线窗口行在案"
    # 增量产物：窗口车道零命中（script_to_lines 键删除形态）
    doc2 = _doc(proj, script_idents=[])
    doc2["increment"] = {"rerun_scripts": ["tests/unit/test_a.gd"],
                         "dropped_scripts": [],
                         "rerun_executions": [
                             {"script": "tests/unit/test_a.gd", "rc": 0,
                              "evidence": {"executed": [script],
                                           "pairs": [], "failing": []}}],
                         "gherkin_rerun_features": [],
                         "gherkin_dropped_features": [],
                         "increments_since_full": 1}
    li.ingest_writeback(str(proj), doc1, doc2, frozenset())
    rec2 = [r for r in ls.current_records(str(proj), lane="script")
            if r["identity"] == script][0]
    assert rec2["lines"] == {}, "H-6(c)：零命中窗口行已清"
    assert rec2["key"] != rec1["key"]


def test_h6c_planned_rerun_without_exec_evidence_keeps_window(tmp_path):
    """SEE-1818 §SPEC-007 M42（防洗白对照，script 车道）：计划重跑但无任何
    执行证据（``rerun_executions`` 为空、行表与判定表均无）→ 夹具窗口
    旧指针与旧行不动，不补 ``lines={}`` 零行记录洗白。"""
    proj = _proj(tmp_path)
    script = "res://tests/unit/test_a.gd"
    doc1 = _doc(proj, script_idents=[script])
    li.ingest_writeback(str(proj), None, doc1, frozenset({"gut_full"}))
    ptr1 = ls.read_heads(str(proj))["script_heads"][script]
    rec1 = [r for r in ls.current_records(str(proj), lane="script")
            if r["identity"] == script][0]
    assert rec1["lines"].get("prod.gd"), "基线窗口行在案"
    doc2 = _doc(proj, script_idents=[])
    doc2["increment"] = {
        "rerun_scripts": ["tests/unit/test_a.gd"], "dropped_scripts": [],
        "rerun_executions": [], "gherkin_rerun_features": [],
        "gherkin_dropped_features": [], "increments_since_full": 1}
    li.ingest_writeback(str(proj), doc1, doc2, frozenset())
    heads = ls.read_heads(str(proj))
    assert heads["script_heads"][script] == ptr1, "无执行证据：旧指针不动"
    rec2 = [r for r in ls.current_records(str(proj), lane="script")
            if r["identity"] == script][0]
    assert rec2["lines"] == rec1["lines"], "无执行证据：旧行保留不补零行"


def test_h6_invariant_no_drift_projection_matches_artifact(tmp_path):
    """H-6 通用不变量：无输入漂移时，增量写回后投影各表等于产物各表。"""
    proj = _proj(tmp_path)
    ident = "res://tests/unit/test_a.gd::test_a"
    baseline = _doc(proj, gut_idents=[ident])
    li.ingest_writeback(str(proj), None, baseline,
                        frozenset({"gut_full"}))
    artifact = _doc(proj, gut_idents=[ident],
                    script_idents=["res://tests/unit/test_a.gd"])
    artifact["increment"] = {"rerun_scripts": ["tests/unit/test_a.gd"],
                             "dropped_scripts": [], "rerun_executions": [],
                             "gherkin_rerun_features": [],
                             "gherkin_dropped_features": [],
                             "increments_since_full": 1}
    li.ingest_writeback(str(proj), baseline, artifact, frozenset())
    proj_doc = lp.project_legacy_doc(str(proj))
    for table in ("test_to_lines", "script_to_lines", "file_to_tests",
                  "file_to_scripts", "line_to_tests",
                  "test_to_functions"):
        assert proj_doc["arms"]["gut_full"][table] == \
            artifact["arms"]["gut_full"][table], table


def test_low6_full_writeback_clears_increment_block(tmp_path):
    """LOW-6：全量产物无 increment 键 → meta.increment 清除，投影不导
    出增量块。"""
    proj = _proj(tmp_path)
    doc_with_inc = _doc(proj, gut_idents=["res://tests/unit/test_a.gd"
                                          "::test_a"])
    doc_with_inc["increment"] = {"mode": "incremental",
                                 "increments_since_full": 5,
                                 "arm_exec_s": 3.5}
    li.ingest_writeback(str(proj), None, doc_with_inc,
                        frozenset({"gut_full"}))
    full_doc = _doc(proj, gut_idents=["res://tests/unit/test_a.gd"
                                      "::test_a"])
    assert "increment" not in full_doc
    li.ingest_writeback(str(proj), doc_with_inc, full_doc,
                        frozenset({"gut_full"}))
    heads = ls.read_heads(str(proj))
    assert "increment" not in (heads.get("meta") or {}), "LOW-6：残留清除"
    proj_doc = lp.project_legacy_doc(str(proj))
    assert "increment" not in proj_doc, "LOW-6：投影不再导出增量块"


def test_low5_duration_window_takes_only_in_window_runs(tmp_path):
    """LOW-5：摘要含更早 run 时，t_start 窗口只采用窗内 run 的耗时
    （回退起点墙钟分取后窗口过滤有效）。"""
    proj = _proj(tmp_path)
    ident = "res://tests/unit/test_a.gd::test_a"
    summary = proj / ".qa-cache" / "attr-durations-latest.json"
    summary.parent.mkdir(parents=True, exist_ok=True)
    now = time.time()
    summary.write_text(json.dumps({"runs": {
        "run-old": {"wall_ts": now - 600,
                    "durations": {ident: 99.0}},
        "run-new": {"wall_ts": now - 5,
                    "durations": {ident: 1.25}}}}, ensure_ascii=False),
        encoding="utf-8")
    got = li.load_duration_window(str(proj), t_start=now - 60)
    assert got == {ident: pytest.approx(1.25)}, \
        "LOW-5：更早 run 不进窗口（墙钟比较有效）"
