"""§SPEC-060：Gherkin 读表进入 CSV 选测与账本闭环（≤18 条）。

①键归一公开纯函数、②选测含 .feature 归 Gherkin 腿、③Gherkin 腿 CSV 采集、
④记录带读表清单且改表即过期、⑤旧边保留。⑥KOL 侧由 §SPEC-011 命令判定。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.map_errors import MapContractError

REPO = Path(__file__).parent.parent.parent


def _norm(script, fk_map=None):
    return lwb.normalize_gherkin_script_key(script, fk_map or {})


FK_MAP = {"demo": "features/demo.feature", "second": "features/second.feature"}


def test_key_normalisation_gherkin_main_dir():
    assert _norm("res://gherkin/generated/test_demo.gd", FK_MAP) == "features/demo.feature"


def test_key_normalisation_gherkin_private_suite():
    assert _norm(
        "res://gherkin/generated/.gqt-run-abc/generated/test_demo.gd", FK_MAP
    ) == "features/demo.feature"


def test_key_normalisation_gut_script_stripped():
    assert _norm("res://tests/unit/test_a.gd") == "tests/unit/test_a.gd"


def test_key_normalisation_worker_named_error():
    with pytest.raises(MapContractError, match="not recognised"):
        _norm("res://gherkin/generated/gherkin_worker.gd", FK_MAP)


def test_key_normalisation_source_missing_named_error():
    with pytest.raises(MapContractError, match="not on disk"):
        _norm("res://gherkin/generated/test_nonexistent.gd", FK_MAP)


def test_harvest_heartbeat_lines_skipped(tmp_path):
    """§SPEC-061②：心跳行被跳过，不进读表合并；坏行判定不受心跳影响。"""
    root = str(tmp_path)
    log = tmp_path / "batch.jsonl"
    lines = [
        json.dumps({"heartbeat": "u1", "pid": 42}),
        json.dumps({"script": "tests/unit/test_a.gd", "table": "d/c.csv",
                    "line": 2, "row_key": "r1"}),
    ]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    lwb.harvest_csv_read_log(root, csv_log_path=str(log))
    doc = lcsv.load_csv_reads(root)
    assert doc["by_script"].get("tests/unit/test_a.gd", {}).get("d/c.csv")
    assert not any(e.get("heartbeat") for es in doc["by_script"].values()
                   for es2 in es.values() for e in es2.get("entries", []))


def test_harvest_gherkin_script_key_normalised(tmp_path):
    """§SPEC-060①：Gherkin 生成脚本键归一为源 .feature。"""
    root = str(tmp_path)
    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    log = tmp_path / "gh_batch.jsonl"
    log.write_text(json.dumps({
        "script": "res://gherkin/generated/test_demo.gd",
        "test": "test_s", "table": "d/c.csv", "line": 2, "row_key": "r1",
    }) + "\n", encoding="utf-8")
    fk_map = {"demo": "features/demo.feature"}
    lwb.harvest_csv_read_log(root, csv_log_path=str(log))
    doc = lcsv.load_csv_reads(root)
    assert "addons/gqt_gherkin/features/demo.feature" in doc["by_script"], doc["by_script"]
    assert "gherkin/generated/test_demo.gd" not in doc["by_script"]


def test_selection_routes_feature_keys_to_gherkin_leg(tmp_path):
    """§SPEC-060②：读过 CSV 的 .feature 以 feature key 进选测集并归 Gherkin 腿。"""
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
    from godot_qa_toolkit.map_facts import features_disk_sha256

    root = str(tmp_path)
    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    (tmp_path / "prod.gd").write_text("extends Node\n")
    csv_rel = "data/t.csv"
    lcsv.merge_csv_reads(root, [
        {"script": "addons/gqt_gherkin/features/demo.feature", "table": csv_rel,
         "line": 2, "row_key": "r1"}])
    sel = lcsv.tests_reading_csv(root, csv_rel)
    assert "res://addons/gqt_gherkin/features/demo.feature" in sel
    split = lcyc.split_selection_for_renew(root, {"scripts": sel})
    assert split["feature_keys"], "feature keys routed to gherkin leg"
    assert not any(s.endswith("test_demo.gd") for s in split["gut_scripts"])


def test_record_csv_reads_in_gherkin_opt(tmp_path):
    """§SPEC-060④：`_gherkin_opt` csv_read_rels 不再硬编码空——取合并 by_script。"""
    csv_rels = sorted({"data/t.csv", "data/u.csv"})
    extra = {"csv_by_script": {"features/demo.feature": {
        csv_rels[0]: {"row_keys": ["r1"]}, csv_rels[1]: {"row_keys": ["r2"]}}}}
    rels = lwb._gherkin_csv_rels(extra, "features/demo.feature")
    assert rels == csv_rels


def test_csv_change_makes_gherkin_record_stale(tmp_path):
    """§SPEC-060④：改 feature 读过的 CSV → 记录 key 变 → stale。"""
    from godot_qa_toolkit.attrmap.ledger_key import collect_record_inputs
    root = str(tmp_path)
    (tmp_path / "features").mkdir()
    (tmp_path / "features" / "demo.feature").write_text("Feature: d\n")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("k,v\nr1,1\n", encoding="utf-8")
    csv_rel = "data/t.csv"
    inputs_1 = collect_record_inputs(
        root, "gherkin://feature/demo", "gherkin", {"a": 1},
        feature_path="addons/gqt_gherkin/features/demo.feature",
        csv_read_rels=[csv_rel])
    (tmp_path / "data" / "t.csv").write_text("k,v\nr1,99\n", encoding="utf-8")
    inputs_2 = collect_record_inputs(
        root, "gherkin://feature/demo", "gherkin", {"a": 1},
        feature_path="addons/gqt_gherkin/features/demo.feature",
        csv_read_rels=[csv_rel])
    assert inputs_1 != inputs_2, "CSV content change must change record inputs (→ 新记录 key)"
    assert csv_rel in inputs_1, "csv rel present in record inputs"
    assert inputs_1[csv_rel] != inputs_2[csv_rel], "csv sha 输入随内容变"
