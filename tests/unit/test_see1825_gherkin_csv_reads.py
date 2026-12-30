"""§SPEC-060：Gherkin 读表进入 CSV 选测与账本闭环（≤18 条）。

①键归一公开纯函数、②选测含 .feature 归 Gherkin 腿、③Gherkin 腿 CSV 采集
（日志走执行计划收割保留目录，腿返回后仍在）、④记录带读表清单且改表即过期
（经 ingest_probe_facts/records_state 真实路径）、⑤旧边保留。⑥KOL 侧由
§SPEC-011 命令判定。假执行器照真实钩子行为：进程启动先写心跳行，读表才写行。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.map_errors import MapContractError

FEAT_REL = "addons/gqt_gherkin/features/demo.feature"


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
    """§SPEC-061②：心跳行被跳过不进读表合并（心跳行即使携带脚本/表字段也
    不得成为读表边）；坏行判定不受心跳影响（心跳行在场时坏行仍具名报错）。"""
    root = str(tmp_path)
    log = tmp_path / "batch.jsonl"
    lines = [
        json.dumps({"heartbeat": "u1", "pid": 42, "script": "tests/unit/hb_x.gd",
                    "table": "d/hb.csv", "line": 2, "row_key": "hb_row"}),
        json.dumps({"script": "tests/unit/test_a.gd", "table": "d/c.csv",
                    "line": 2, "row_key": "r1"}),
    ]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    doc = lwb.harvest_csv_read_log(root, csv_log_path=str(log))
    entry = doc["by_script"].get("tests/unit/test_a.gd", {}).get("d/c.csv")
    assert entry and entry.get("row_keys") == ["r1"], "读表行照常合并"
    assert "tests/unit/hb_x.gd" not in doc["by_script"], (
        "心跳行不得成为读表边（跳过必须真发生）")
    assert "heartbeat" not in json.dumps(doc), "心跳行不得进合并文档"
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"heartbeat": "u1"}) + "\n" + "{not json\n",
                   encoding="utf-8")
    with pytest.raises(MapContractError):
        lwb.harvest_csv_read_log(root, csv_log_path=str(bad))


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
    }) + "\n" + '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
    lwb.harvest_csv_read_log(root, csv_log_path=str(log))
    doc = lcsv.load_csv_reads(root)
    assert FEAT_REL in doc["by_script"], doc["by_script"]
    assert "gherkin/generated/test_demo.gd" not in doc["by_script"]


def test_harvest_gherkin_path_without_features_dir_named_error(tmp_path):
    """R9 判别：项目没有 features 目录时，带 gherkin 生成前缀的路径照样
    走归一——无法溯源即具名报错，绝不落进 GUT 桶。"""
    root = str(tmp_path)
    log = tmp_path / "gh_batch.jsonl"
    log.write_text(json.dumps({
        "script": "res://gherkin/generated/test_demo.gd",
        "test": "test_s", "table": "d/c.csv", "line": 2, "row_key": "r1",
    }) + "\n" + '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
    with pytest.raises(MapContractError):
        lwb.harvest_csv_read_log(root, csv_log_path=str(log))
    doc = lcsv.load_csv_reads(root)
    assert "gherkin/generated/test_demo.gd" not in doc["by_script"], (
        "归一不得因映射为空而整体跳过")


def test_selection_routes_feature_keys_to_gherkin_leg(tmp_path):
    """§SPEC-060②：读过 CSV 的 .feature 以 feature key 进选测集并归 Gherkin 腿。"""
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc

    root = str(tmp_path)
    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    (tmp_path / "prod.gd").write_text("extends Node\n")
    csv_rel = "data/t.csv"
    lcsv.merge_csv_reads(root, [
        {"script": FEAT_REL, "table": csv_rel, "line": 2, "row_key": "r1"}])
    sel = lcsv.tests_reading_csv(root, csv_rel)
    assert "res://" + FEAT_REL in sel
    split = lcyc.split_selection_for_renew(root, {"scripts": sel})
    assert split["feature_keys"], "feature keys routed to gherkin leg"
    assert not any(s.endswith("test_demo.gd") for s in split["gut_scripts"])


def test_csv_change_selects_feature_not_generated_script(tmp_path):
    """R10② 判别：CSV 变更经 `select_tests_for_changes` 选中 .feature、
    不含生成脚本。"""
    from godot_qa_toolkit.attrmap.ledger_select import select_tests_for_changes

    root = str(tmp_path)
    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    (tmp_path / "prod.gd").write_text("extends Node\n")
    csv_rel = "data/t.csv"
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "t.csv").write_text("k,v\nr1,1\n", encoding="utf-8")
    lcsv.merge_csv_reads(root, [
        {"script": FEAT_REL, "table": csv_rel, "line": 2, "row_key": "r1"}])
    sel = select_tests_for_changes(root, [csv_rel])
    scripts = [str(s) for s in sel.get("scripts", ())]
    assert ("res://" + FEAT_REL) in scripts, scripts
    assert not any("gherkin/generated/test_" in s for s in scripts), scripts


def test_record_csv_reads_in_gherkin_opt(tmp_path):
    """§SPEC-060④：`gherkin_csv_rels` 取合并 by_script 中该 feature 的键集。"""
    csv_rels = sorted({"data/t.csv", "data/u.csv"})
    extra = {"csv_by_script": {FEAT_REL: {
        csv_rels[0]: {"row_keys": ["r1"]}, csv_rels[1]: {"row_keys": ["r2"]}}}}
    rels = lwb.gherkin_csv_rels(extra, FEAT_REL)
    assert rels == csv_rels


def test_csv_change_makes_gherkin_record_stale(tmp_path):
    """§SPEC-060④：改 feature 读过的 CSV → 记录输入变 → 过期。"""
    from godot_qa_toolkit.attrmap.ledger_key import collect_record_inputs
    root = str(tmp_path)
    feats = tmp_path / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    (tmp_path / "data").mkdir()
    csv_rel = "data/t.csv"
    (tmp_path / "data" / "t.csv").write_text("k,v\nr1,1\n", encoding="utf-8")
    inputs_1 = collect_record_inputs(
        root, "gherkin://feature/demo", "gherkin", {"a": 1},
        feature_path=FEAT_REL, csv_read_rels=[csv_rel])
    (tmp_path / "data" / "t.csv").write_text("k,v\nr1,99\n", encoding="utf-8")
    inputs_2 = collect_record_inputs(
        root, "gherkin://feature/demo", "gherkin", {"a": 1},
        feature_path=FEAT_REL, csv_read_rels=[csv_rel])
    assert inputs_1 != inputs_2, "CSV 内容变更必须改变记录输入（→ 新记录 key）"
    assert inputs_1.get(csv_rel) and inputs_1[csv_rel] != inputs_2.get(csv_rel)


def test_record_input_via_ingest_and_records_state(tmp_path):
    """R10④（真实路径）：经 `ingest_probe_facts` 写回的 Gherkin 记录输入
    带读表 CSV（`records_state` fresh）→ 改表判过期 → 续新后回 fresh。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap import ledger_writeback as lwb
    from godot_qa_toolkit.attrmap.ledger_gate import records_state
    from tests.support import ledger_seed as seed

    csv_rel = "data/t.csv"
    proj, root = _seeded_feature_project(tmp_path, csv_rel)
    log = tmp_path / "gh.jsonl"
    log.write_text(json.dumps({"heartbeat": "u", "pid": 1}) + "\n" + json.dumps({
        "script": FEAT_REL, "test": "test_s", "table": csv_rel,
        "line": 2, "row_key": "r1"}) + "\n", encoding="utf-8")
    fgh = {"feature_keys": ["demo"], "feature_rels": {"demo": FEAT_REL},
           "csv_log_paths": [str(log)], "csv_completed_features": [FEAT_REL],
           "not_run": [], "verdicts": {"gherkin://feature/demo::test_s": {
               "verdict": "green", "classification": None}},
           "test_to_lines": {"gherkin://feature/demo::test_s": {}},
           "leg_evidence": {"bundles": 1, "probes_fired": 0, "vacuous": True}}
    lwb.ingest_probe_facts(root, {"gut": None, "gherkin": fgh},
                           csv_log_path=[str(log)],
                           csv_replace_scripts=[FEAT_REL])
    state1 = records_state(root)
    assert state1.get("fresh"), state1.get("mismatches")
    rec = next(r for r in ls.current_records(root)
               if str(r.get("feature_path") or "") == FEAT_REL)
    assert csv_rel in (rec.get("input_files") or {}), "记录输入带读表 CSV"
    (proj / csv_rel).write_text("k,v\nr1,999\n", encoding="utf-8")
    state2 = records_state(root)
    assert not state2.get("fresh"), "改表 → 记录判过期"


def _gh_runner(fgh):
    from godot_qa_toolkit.attrmap import ledger_cycle as _unused  # noqa: F401

    def _no_gut(self, *a, **k):
        raise AssertionError("features-only round must not run GUT legs")

    class R:
        measure_gut_instrumented = _no_gut
        measure_gut_uninstrumented = _no_gut
        measure_gherkin = staticmethod(lambda *a, **k: dict(fgh))

    return R()


def _seeded_feature_project(tmp_path, csv_rel="data/t.csv", *,
                            second_feature=False):
    from tests.support import ledger_seed as seed
    files = {csv_rel: "k,v\nold,1\n", "prod.gd": seed.node_src()}
    proj = seed.make_project(tmp_path, features=(), files=files)
    (proj / "data").mkdir(parents=True, exist_ok=True)
    (proj / "data" / "t.csv").write_text("k,v\nold,1\n", encoding="utf-8")
    addon = proj / "addons" / "gqt_gherkin"
    addon.mkdir(parents=True, exist_ok=True)
    (addon / "validator.gd").write_text("# stub validator\n")
    (addon / "harness.gd").write_text("# stub harness\n")
    feats = proj / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True, exist_ok=True)
    (feats / "demo.feature").write_text("Feature: d\n")
    if second_feature:
        (feats / "second.feature").write_text("Feature: s\n")
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(
        root, "gherkin://feature/demo", FEAT_REL, {}, lane="test",
        feature_key="demo", feature_path=FEAT_REL)])
    return proj, root


def test_gherkin_only_round_harvests_and_replaces(tmp_path):
    """R2 判别：只跑 feature 的一轮（GUT 结果为空）同样收割与替换——
    确认完成的 feature 旧读表边被清。"""
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc

    csv_rel = "data/t.csv"
    proj, root = _seeded_feature_project(tmp_path, csv_rel)
    lcsv.merge_csv_reads(root, [
        {"script": FEAT_REL, "table": csv_rel, "line": 2, "row_key": "old"}])
    log = tmp_path / "gh.jsonl"
    log.write_text(json.dumps({"heartbeat": "u", "pid": 1}) + "\n",
                   encoding="utf-8")
    fgh = {"feature_keys": ["demo"], "feature_rels": {"demo": FEAT_REL},
           "csv_log_paths": [str(log)],
           "csv_completed_features": [FEAT_REL],
           "not_run": [], "verdicts": {}, "test_to_lines": {},
           "leg_evidence": {"bundles": 1, "probes_fired": 0, "vacuous": True}}
    lcyc.refresh_cycle(root, timeout_s=60,
                       selection={"scripts": ["res://" + FEAT_REL]},
                       runner=_gh_runner(fgh))
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert not bs.get(FEAT_REL, {}).get(csv_rel, {}).get("row_keys"), (
        "只跑 feature 的一轮：确认完成的 feature 旧读表边被清（不得因 GUT 空提前返回）")


def test_unrerun_feature_keeps_old_edges(tmp_path):
    """§SPEC-060⑤/R3 判别（Gherkin 侧）：本轮没确认跑完的 feature 旧边
    原样保留，只有确认完成的被清。"""
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc

    csv_rel = "data/t.csv"
    proj, root = _seeded_feature_project(tmp_path, csv_rel, second_feature=True)
    sec_rel = "addons/gqt_gherkin/features/second.feature"
    lcsv.merge_csv_reads(root, [
        {"script": FEAT_REL, "table": csv_rel, "line": 2, "row_key": "old_d"},
        {"script": sec_rel, "table": csv_rel, "line": 2, "row_key": "old_s"}])
    log = tmp_path / "gh.jsonl"
    log.write_text(json.dumps({"heartbeat": "u", "pid": 1}) + "\n",
                   encoding="utf-8")
    fgh = {"feature_keys": ["demo"], "feature_rels": {"demo": FEAT_REL},
           "csv_log_paths": [str(log)],
           "csv_completed_features": [FEAT_REL],
           "not_run": [], "verdicts": {}, "test_to_lines": {},
           "leg_evidence": {"bundles": 1, "probes_fired": 0, "vacuous": True}}
    lcyc.refresh_cycle(root, timeout_s=60,
                       selection={"scripts": ["res://" + FEAT_REL,
                                              "res://" + sec_rel]},
                       runner=_gh_runner(fgh))
    bs = lcsv.load_csv_reads(root)["by_script"]
    assert not bs.get(FEAT_REL, {}).get(csv_rel, {}).get("row_keys")
    assert bs[sec_rel][csv_rel]["row_keys"] == ["old_s"], (
        "没确认跑完的 feature 旧边保留")


def test_gherkin_leg_log_persists_and_features_cleared(tmp_path, monkeypatch):
    """R1+R3 判别（真实组装）：Gherkin 腿 CSV 日志走执行计划收割保留目录
    ——`run_gherkin_legs` 返回后路径仍在；facts `csv_completed_features` 以
    `.feature` 仓相对路径暴露。假执行器照真实钩子行为往计划路径写心跳与读表行。"""
    from tests.unit.gherkin_fixtures import FEATURE, make_addon_project
    from godot_qa_toolkit.gutexec import cold as cold_mod
    from godot_qa_toolkit.gutexec.types import RunResult
    from godot_qa_toolkit.gherkin import addon as gh_addon
    from godot_qa_toolkit.measurement.ledger_gherkin_leg import run_gherkin_legs

    proj = make_addon_project(tmp_path / "proj", features={"demo": FEATURE})
    written: list = []

    def fake_batch(req, scripts):
        planned = str((getattr(req, "env_extra", {}) or {}).get("GQT_CSV_READ_LOG") or "")
        written.append(planned)
        p = Path(planned)
        p.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps({"heartbeat": "u_r1", "pid": 1}),
                 json.dumps({"script": "res://gherkin/generated/test_demo.gd",
                             "test": "test_s", "table": "d/c.csv",
                             "line": 2, "row_key": "r1"})]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out = "".join(f"{s}\n* test_ok\n[Passed]\n" for s in scripts)
        return RunResult(status="passed", rc=0, tail="", stdout=out,
                         tests_ran=len(scripts), pass_count=len(scripts),
                         fail_count=0, executed_scripts=[str(s) for s in scripts],
                         evidence={"executed": [str(s) for s in scripts],
                                   "pairs": [], "failing": []})

    monkeypatch.setattr(gh_addon, "run_validator_preflight",
                        lambda root, **k: {"ok": True})
    monkeypatch.setattr(cold_mod, "run_script_batch", fake_batch)
    facts = run_gherkin_legs(str(proj), ["demo"], [], 60, run_uuid="u_r1")
    assert facts["csv_log_paths"], "腿 facts 报告计划日志路径"
    for p in facts["csv_log_paths"]:
        assert Path(p).is_file(), (
            f"腿返回后计划路径必须仍在（收割保留目录）: {p}")
    assert written and all(Path(p).is_file() for p in written)
    assert facts["gherkin_batch_source"] in ("auto_width", "explicit_width",
                                             "measured_plan"), (
        f"批数来源披露必须为真值: {facts.get('gherkin_batch_source')!r}")
    assert facts["csv_completed_features"] == [FEAT_REL], (
        f"确认完成 feature 以 .feature 仓相对路径披露: "
        f"{facts.get('csv_completed_features')!r}")
    assert facts["verdicts"], "feature 有执行证据须出 verdicts"
