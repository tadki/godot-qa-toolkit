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
    """消费方账本一致性（B08-3a 改钉公开账本查询）：同一变更与原生续新下，
    两路种子账本的 test 判定投影一致、幸存者 green 保留、被删脚本剔除、
    disabled 占位臂状态不洗白。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import map_contract as mc
    from godot_qa_toolkit.measurement.ledger_legs import LedgerLegRunner
    from tests.support import ledger_seed as lseed

    lseed.install_fake_env(monkeypatch)
    body = "extends GutTest\nfunc t_a():\n\tpass\n"
    s_a, s_b = "res://tests/unit/test_a.gd", "res://tests/unit/test_b.gd"
    id_a = s_a + "::t_a"
    dis = {"state": "disabled", "invalid_reason": None,
           "invalid_evidence": None, "partial": False,
           "excluded_tests": [], "bundles": 0, "pairs": 0,
           "probes_fired": 0, "vacuous": False}

    def _fg(scripts):
        t2l = {s + "::t_a": {"prod.gd": [2]} for s in scripts if "test_a" in str(s)}
        vds = {k: {"verdict": "green", "classification": None} for k in t2l}
        return {"probe_measured": False, "test_to_lines": t2l, "script_to_lines": {},
                "test_to_functions": {}, "script_to_functions": {}, "verdicts": vds,
                "ran_idents": list(t2l), "executed_scripts": list(t2l),
                "not_run": [], "timed_out": [], "csv_log_paths": []}

    def _uninst(self, root, scripts, timeout_s, **kw):
        return _fg(scripts)

    def _inst(self, root, inst, scripts, timeout_s, **kw):
        return _fg(scripts)

    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _uninst)
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_instrumented", _inst)

    results = {}
    for tag in ("engine", "projected"):
        proj = lseed.make_project(tmp_path, "par_" + tag, files={
            "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
            "other.gd": "extends Node\nfunc g():\n\treturn 2\n",
            "tests/unit/test_a.gd": body,
            "tests/unit/test_b.gd": "extends GutTest\nfunc t_b():\n\tpass\n",
        }, features=())
        ra = lseed.make_rec(str(proj), id_a, s_a, {"prod.gd": [2]})
        rb = lseed.make_rec(str(proj), s_b + "::t_b", s_b, {"other.gd": [2]})
        lseed.seed_ledger(proj, [ra, rb], meta_extra={
            "arms_state": {"gut_full": {"state": "valid"}, "gherkin": dict(dis)}})
        (proj / "tests" / "unit" / "test_b.gd").unlink()
        out = mc.refresh(str(proj), None, timeout_s=60, shard_width=1, gherkin_shards=1)
        assert out["fresh"] is True and out["already_fresh"] is False, out
        recs = [r for r in le.record_query(str(proj)).get("records") or []
                if r.get("lane") == "test"]
        results[tag] = {
            "pairs": sorted((str(r.get("identity")), r.get("verdict")) for r in recs),
            "gh": le.execution_evidence(str(proj)).get("gherkin_state"),
        }

    eng, prj = results["engine"], results["projected"]
    assert eng == prj, (eng, prj)
    assert (id_a, "green") in eng["pairs"], eng["pairs"]
    assert not any("test_b" in k for k, _v in eng["pairs"]), eng["pairs"]
    assert eng["gh"] is not None and eng["gh"].get("state") == "disabled", eng["gh"]
