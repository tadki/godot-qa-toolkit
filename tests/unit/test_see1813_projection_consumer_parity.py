"""SEE-1813 §SPEC-020：账本导出的旧图补齐被消费的 3 个键，消费方视角与引擎
直建图等价。

三个键：``arms.gut_full.unattributed_files``（入库时从引擎臂带进 heads
meta；增量写回保守只增不减）、``arms.gherkin``（disabled 出空字典 ``{}``、
invalid 与引擎图同缺席）、顶层 ``baseline_failures_meta``。三条路径：首次
迁移（before=None）、全量重建（full_arms）、增量写回。消费方判据：
``map_status.status`` 因素对照；增量链经公开 ``refresh``（fake 引擎）比较
投影基线与引擎基线的产物。
"""


from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_status

from tests.unit import test_see1794_ledger_reconcile as rec
from tests.unit.test_see1794_ledger_projection import _doc, _proj

UF = ["prod.gd", "src/extra.gd"]
BFM = {"method": "uninstrumented_run", "pairs": [], "count": 0,
       "sentinel": "SEE-1813-SPEC-020"}
DISABLED_STATE = {
    "state": "disabled", "invalid_reason": None, "invalid_evidence": None,
    "partial": False, "excluded_tests": [], "bundles": 0, "pairs": 0,
    "probes_fired": 0, "vacuous": False}


def _engine_doc(proj, *, ghen="disabled"):
    ident_a = "res://tests/unit/test_a.gd::test_a"
    doc = _doc(proj, gut_idents=[ident_a])
    doc["arms"]["gut_full"]["unattributed_files"] = list(UF)
    doc["baseline_failures_meta"] = dict(BFM)
    if ghen == "disabled":
        doc["arms"]["gherkin"] = {}
        doc["arms_state"]["gherkin"] = dict(DISABLED_STATE)
    elif ghen == "invalid":
        # 引擎 `_arms_attr_raw`：invalid 臂不进 arms（键缺席）。
        doc["arms"].pop("gherkin", None)
        doc["arms_state"]["gherkin"] = {"state": "invalid",
                                        "invalid_reason": "x"}
    return doc


def _write_map(proj: Path, doc: dict) -> None:
    p = proj / ".qa-cache" / "attribution-map.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _map_on_disk(proj: Path) -> dict:
    return json.loads((proj / ".qa-cache" / "attribution-map.json").read_text(
        encoding="utf-8"))


def test_migration_projection_parity_three_keys(tmp_path):
    """首次迁移（before=None）+ 全量写回：投影出的三键与引擎图逐键相等。"""
    proj = _proj(tmp_path)
    doc = _engine_doc(proj, ghen="disabled")
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    out = lp.project_legacy_doc(str(proj))
    assert out["arms"]["gut_full"]["unattributed_files"] == \
        doc["arms"]["gut_full"]["unattributed_files"] == UF
    assert out["arms"].get("gherkin") == doc["arms"]["gherkin"] == {}
    assert out["baseline_failures_meta"] == doc["baseline_failures_meta"]


def test_incremental_writeback_unattributed_only_grows_and_full_overwrites(
        tmp_path):
    """增量写回：unattributed_files 保守只增不减；全量写回以产物为准。"""
    proj = _proj(tmp_path)
    doc = _engine_doc(proj)
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    inc_doc = rec._increment_artifact(
        proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
        script_idents=[])
    inc_doc["arms"]["gut_full"]["unattributed_files"] = [
        "prod.gd", "src/new_extra.gd"]
    inc_doc["baseline_failures_meta"] = dict(BFM)
    li.ingest_writeback(str(proj), doc, inc_doc, frozenset())
    meta = ls.read_heads(str(proj))["meta"]
    assert meta["unattributed_files"] == sorted(
        set(UF) | {"prod.gd", "src/new_extra.gd"}), \
        "增量写回：并回既有名单，只增不减"
    out = lp.project_legacy_doc(str(proj))
    assert out["arms"]["gut_full"]["unattributed_files"] == \
        meta["unattributed_files"]
    full_doc = _engine_doc(proj)
    full_doc["arms"]["gut_full"]["unattributed_files"] = ["prod.gd"]
    li.ingest_writeback(str(proj), inc_doc, full_doc,
                        frozenset({"gut_full"}))
    assert ls.read_heads(str(proj))["meta"]["unattributed_files"] == \
        ["prod.gd"], "全量写回以产物为准（允许收紧）"
    no_meta = _engine_doc(proj)
    no_meta.pop("baseline_failures_meta")
    li.ingest_writeback(str(proj), full_doc, no_meta,
                        frozenset({"gut_full"}))
    assert lp.project_legacy_doc(str(proj)).get(
        "baseline_failures_meta") is None, "产物无基线元数据 → 投影同缺席"


def test_map_status_factors_match_engine_doc_for_invalid_gherkin(tmp_path):
    """`map_status.status` 在 gherkin 臂 invalid 时：投影图与引擎图因素一致
    （两图均不出 invalid 臂边暴露因素）。"""
    proj = _proj(tmp_path)
    doc = _engine_doc(proj, ghen="invalid")
    _write_map(proj, doc)
    engine_st = map_status.status(str(proj), [])
    li.ingest_writeback(str(proj), None, doc,
                        frozenset({"gut_full", "gherkin"}))
    out = lp.project_legacy_doc(str(proj))
    assert "gherkin" not in out["arms"]
    # 以投影图替换地图文件、移除账本（走旧 JSON 只读路径）再比因素。
    import shutil

    shutil.rmtree(proj / ".qa-cache" / "ledger-v1")
    _write_map(proj, out)
    proj_st = map_status.status(str(proj), [])
    assert (proj_st["fresh"], proj_st["factors"],
            proj_st["would_refresh"]) == \
        (engine_st["fresh"], engine_st["factors"],
         engine_st["would_refresh"])


def test_incremental_consumer_parity_engine_vs_projected_baseline(
        tmp_path, monkeypatch):
    """消费方等价：同一变更下，引擎基线 vs 账本投影基线的增量产物三键一致。

    经公开 refresh（fake 引擎）真实走增量消费链：
    - `_increment_arms_block`：unattributed_files 两边相等；
    - `_carried_gherkin_arm`：disabled 基线两边都保留 `arms.gherkin == {}`；
    - 增量产物回填的 `baseline_failures_meta` 非 null 且相等。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    results = {}
    for tag in ("engine", "projected"):
        sub = tmp_path / tag
        sub.mkdir(parents=True, exist_ok=True)
        proj = rec._proj(sub)
        doc = rec._full_ledger_doc(proj)
        doc["arms"].pop("gherkin", None)
        doc["arms"]["gherkin"] = {}
        doc["arms_state"]["gherkin"] = dict(DISABLED_STATE)
        doc["arms"]["gut_full"]["unattributed_files"] = list(UF)
        doc["baseline_failures_meta"] = dict(BFM)
        _write_map(proj, doc)
        if tag == "projected":
            li.ingest_writeback(str(proj), None, doc,
                                frozenset({"gut_full", "gherkin"}))
            assert lp.export_legacy_map(str(proj)) is not None
            base = _map_on_disk(proj)
            assert base["arms"]["gherkin"] == {}
            assert base["arms"]["gut_full"]["unattributed_files"] == UF
            assert base["baseline_failures_meta"] == BFM
        (proj / "tests" / "unit" / "test_b.gd").unlink()
        rec._run_fake_refresh(proj, ["tests/unit/test_b.gd"], monkeypatch)
        results[tag] = _map_on_disk(proj)
    eng, prj = results["engine"], results["projected"]
    assert eng["arms"]["gut_full"]["unattributed_files"] == \
        prj["arms"]["gut_full"]["unattributed_files"] == UF
    assert eng["arms"]["gherkin"] == {} == prj["arms"]["gherkin"]
    assert eng["baseline_failures_meta"] == BFM == \
        prj["baseline_failures_meta"]
