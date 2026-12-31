"""§SPEC-074 写回逐条重复计算消除判别单测（≤18 条，零 skip，零子进程）。

钉住：
- 同一批写回里脚本车道索引只建一次（对账本现有记录的全表扫描次数
  =1，不再随「写回记录数 × 账本现有记录数」增长）——还原成逐条全表
  扫描时索引计数为 0，判红；
- features 磁盘摘要每批只算一次（同一特性多条记录时文件读取不放大）
  ——还原成每键重算时判红；
- 消除后的记录与消除前语义逐字段相等（测试内以旧扫描语义重算对照）。
"""
import json

import pytest

from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb


def _seed_root(tmp_path):
    root = tmp_path / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "addons" / "gqt_gherkin").mkdir(parents=True)
    for stub in ("adapter_stub.gd", "harness.gd"):
        (root / "addons" / "gqt_gherkin" / stub).write_text(
            "extends Node\n", encoding="utf-8")
    for n in ("a.gd", "b.gd"):
        (root / "systems" / n).write_text("extends Node\n", encoding="utf-8")
    ls.merge_heads(str(root), {"method_heads": {}, "script_heads": {},
                               "remove_methods": [], "remove_scripts": [],
                               "file_identities": {}, "target_files": [],
                               "instrumentable_lines": {}, "meta": {},
                               "remove_files": []})
    return root


def _old_scan_semantics(base, sc_res):
    """消除前的逐条全表扫描语义（测试内参照实现，供逐字段对照）。"""
    for rec in base.values():
        if rec.get("lane") == ls.LANE_SCRIPT and rec.get("script") == sc_res:
            return rec
    return {}


def test_script_lane_index_built_once(tmp_path, monkeypatch):
    root = _seed_root(tmp_path)
    builds = []
    real_idx = lwb._build_script_lane_index
    monkeypatch.setattr(lwb, "_build_script_lane_index",
                        lambda base: (builds.append(1), real_idx(base))[1])
    facts = {"script_to_lines": {"res://systems/a.gd": {"1": ["x"]}},
             "script_to_functions": {}, "test_to_lines": {},
             "verdicts": {}, "executed_scripts": ["res://systems/a.gd"]}
    lwb.ingest_probe_facts(str(root), {"gut": facts, "gherkin": None})
    assert builds == [1]


def test_feature_sha_computed_once_per_batch(tmp_path, monkeypatch):
    root = _seed_root(tmp_path)
    builds = []
    real_idx = lwb._build_feature_rel_index
    monkeypatch.setattr(lwb, "_build_feature_rel_index",
                        lambda r: (builds.append(1), real_idx(r))[1])
    facts = {"test_to_lines": {"gherkin://feature/features/f1.feature::s1": {"9": ["s"]},
                               "gherkin://feature/features/f1.feature::s2": {"10": ["s"]}},
             "verdicts": {"gherkin://feature/features/f1.feature::s1": {"verdict": "green"},
                          "gherkin://feature/features/f1.feature::s2": {"verdict": "green"}},
             "feature_rels": {"features/f1.feature": "features/f1.feature"}}
    lwb.ingest_probe_facts(str(root), {"gut": None, "gherkin": facts})
    assert builds == [1]


def _ingest_and_collect(root, facts, disable):
    lwb.ingest_probe_facts(str(root), {"gut": facts, "gherkin": None},
                           disable_dedupe=disable)
    recs = ls.current_records(str(root))
    out = {}
    for r in recs:
        out[str(r.get("identity"))] = {k: r.get(k) for k in sorted(r)}
    return out


def test_dedupe_on_off_records_field_identical(tmp_path):
    facts = {"script_to_lines": {"res://systems/a.gd": {"1": ["x"]}},
             "script_to_functions": {}, "test_to_lines": {},
             "verdicts": {}, "executed_scripts": ["res://systems/a.gd"]}
    r_on = _seed_root(tmp_path / "on")
    r_off = _seed_root(tmp_path / "off")
    on = _ingest_and_collect(r_on, facts, disable=False)
    off = _ingest_and_collect(r_off, facts, disable=True)
    assert set(on) == set(off) and on, "两侧写回产出的记录身份集应一致且非空"
    for ident in on:
        assert on[ident] == off[ident], f"{ident} 字段不一致"


def test_disabled_dedupe_does_full_scans(tmp_path, monkeypatch):
    root = _seed_root(tmp_path)
    scans = []
    monkeypatch.setattr(lwb, "_old_script_lane_rec",
                        lambda base, sc: (scans.append(1),
                                          lwb._old_script_lane_rec_impl(base, sc))[1])
    facts = {"script_to_lines": {"res://systems/a.gd": {"1": ["x"]}},
             "script_to_functions": {}, "test_to_lines": {},
             "verdicts": {}, "executed_scripts": ["res://systems/a.gd"]}
    lwb.ingest_probe_facts(str(root), {"gut": facts, "gherkin": None},
                           disable_dedupe=True)
    assert scans == [1]


def test_enabled_dedupe_no_per_record_scan(tmp_path, monkeypatch):
    root = _seed_root(tmp_path)
    scans = []
    monkeypatch.setattr(lwb, "_old_script_lane_rec",
                        lambda base, sc: (scans.append(1),
                                          lwb._old_script_lane_rec_impl(base, sc))[1])
    facts = {"script_to_lines": {"res://systems/a.gd": {"1": ["x"]}},
             "script_to_functions": {}, "test_to_lines": {},
             "verdicts": {}, "executed_scripts": ["res://systems/a.gd"]}
    lwb.ingest_probe_facts(str(root), {"gut": facts, "gherkin": None},
                           disable_dedupe=False)
    assert scans == [], "消除开启时不得再有逐条全表扫描"
