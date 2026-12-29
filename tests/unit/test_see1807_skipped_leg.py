"""SEE-1807 B06b：非插桩腿 GUT 脚本级显式跳过与真拉起失败区分单测（秒级、零引擎）。

真机根因：KOL 3 个 visual 脚本在 headless 下由 GUT 显式跳过（`[Script skipped]`、`rc=0`），
`cold.run_once` fail-close 给 `status="not_run"` 导致 `_cold_result_to_entry` 填非空 `error`，
闭环误判 `not_run` 中止。修复只豁免「`rc==0` 且含显式 `[Script skipped]` 标记」的非超时条目；
无标记空跑、非零 rc、超时、拉起失败仍必须 fail-loud。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.gutexec import cold as cold_mod
from godot_qa_toolkit.measurement import ledger_legs

from tests.support import ledger_seed as seed

_VISUAL_OUT = (
    "Godot Engine v4.6.2\n\n---  GUT  ---\n"
    "res://tests/unit/test_visual.gd\n"
    "    - [Script skipped]:  Skipped: visual test requires display server\n"
    "[ERROR]:  Nothing was run.\n"
    "[INFO]:  Exiting with code 0\n"
)


def _fake_res(status: str, rc, out: str, *, evidence=None, error_kind=None) -> SimpleNamespace:
    tail = out[-1500:]
    return SimpleNamespace(
        status=status, rc=rc, stdout=out, stderr="", tail=tail,
        evidence=evidence if evidence is not None else {"executed": [], "pairs": [], "failing": []},
    )


def _patch_cold(monkeypatch, mapping):
    seen = []

    def _fake_run_once(req):
        seen.append(req)
        key = Path(str(req.selection.tests_glob)).name
        return mapping[key]

    monkeypatch.setattr(cold_mod, "run_once", _fake_run_once)
    return seen


def test_explicit_script_skip_rc0_not_not_run(monkeypatch, tmp_path):
    ev = {"executed": ["res://tests/unit/test_visual.gd"], "pairs": [], "failing": []}
    # 模拟 cold.run_once fail-close 将全跳过置 status="not_run" 且 stdout 带 [Script skipped]
    seen = _patch_cold(monkeypatch, {
        "test_visual.gd": _fake_res("not_run", 0, _VISUAL_OUT, evidence=ev),
    })
    out = ledger_legs.LedgerLegRunner().measure_gut_uninstrumented(
        str(tmp_path), ["res://tests/unit/test_visual.gd"], 60,
        csv_log_path="/tmp/fake_skip_csv.jsonl", mark_current_test=True)
    assert out["not_run"] == [], out["not_run"]
    assert "res://tests/unit/test_visual.gd" in out["executed_scripts"]
    assert seen[0].mark_current_test is True
    assert (seen[0].env_extra or {}).get("GQT_CSV_READ_LOG") == "/tmp/fake_skip_csv.jsonl"
    assert out["csv_log_paths"] == ["/tmp/fake_skip_csv.jsonl"]


def test_unmarked_empty_nonzero_rc_and_timeout_still_fail_loud(monkeypatch, tmp_path):
    unmarked_out = "Godot Engine\nres://tests/unit/test_empty.gd\n[ERROR]:  Nothing was run.\n"
    bad_out = "res://tests/unit/test_bad.gd\n[Script skipped] fake\n"
    seen = _patch_cold(monkeypatch, {
        "test_empty.gd": _fake_res("not_run", 0, unmarked_out),
        "test_bad.gd": _fake_res("run_error", 1, bad_out),
        "test_to.gd": SimpleNamespace(status="timeout", rc=None, stdout=_VISUAL_OUT,
                                      stderr="", tail="timeout", evidence={"executed": [], "pairs": [], "failing": []}),
    })
    out = ledger_legs.LedgerLegRunner().measure_gut_uninstrumented(
        str(tmp_path), ["res://tests/unit/test_empty.gd", "res://tests/unit/test_bad.gd",
                        "res://tests/unit/test_to.gd"], 60)
    nr_scripts = {x.get("script") for x in out["not_run"]}
    assert "test_empty.gd" in nr_scripts, out["not_run"]
    assert "test_bad.gd" in nr_scripts, out["not_run"]
    assert out["timed_out"] == ["test_to.gd"]


def test_mixed_normal_and_skipped_scripts_share_executed_scripts(monkeypatch, tmp_path):
    ev_real = {"executed": ["res://tests/unit/test_real.gd"], "pairs": [], "failing": []}
    ev_sk = {"executed": ["res://tests/unit/test_visual.gd"], "pairs": [], "failing": []}
    _patch_cold(monkeypatch, {
        "test_real.gd": _fake_res("passed", 0, "res://tests/unit/test_real.gd\n* test_a\n[Passed]\n", evidence=ev_real),
        "test_visual.gd": _fake_res("not_run", 0, _VISUAL_OUT, evidence=ev_sk),
    })
    out = ledger_legs.LedgerLegRunner().measure_gut_uninstrumented(
        str(tmp_path), ["res://tests/unit/test_visual.gd", "res://tests/unit/test_real.gd"], 60)
    assert out["not_run"] == []
    assert set(out["executed_scripts"]) == {"res://tests/unit/test_real.gd", "res://tests/unit/test_visual.gd"}
    assert out["verdicts"]["res://tests/unit/test_real.gd::test_a"]["verdict"] == "green"


def test_skipped_script_head_record_refreshes_fresh_after_csv_change(monkeypatch, tmp_path):
    seed.install_fake_env(monkeypatch)
    csv_rel = "data/sk.csv"
    script_res = "res://tests/unit/test_visual.gd"
    script_rel = "tests/unit/test_visual.gd"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\nr1,1\n", "prod.gd": seed.node_src(),
        script_rel: seed.gut_src(["test_a"])})
    root = str(proj)
    # 先存一条脚本车道记录（input_files 含 csv_rel 的旧 sha）并预置读表项
    old_rec = ls.make_record(root, lane="script", arm="gut_full", identity=script_res,
                             script=script_res, lines={}, csv_read_rels=[csv_rel])
    seed.seed_ledger(proj, [old_rec])
    lcsv.merge_csv_reads(root, [{"script": script_rel, "table": csv_rel, "line": 2, "row_key": "r1"}])
    (proj / csv_rel).write_text("k,v\nr1,99\n", encoding="utf-8")

    ev_sk = {"executed": [script_res], "pairs": [], "failing": []}
    _patch_cold(monkeypatch, {script_res.rsplit("/", 1)[-1]: _fake_res("not_run", 0, _VISUAL_OUT, evidence=ev_sk)})
    facts = ledger_legs.LedgerLegRunner().measure_gut_uninstrumented(
        root, [script_res], 60, csv_log_path=None, mark_current_test=True)
    assert facts["not_run"] == []

    lwb.ingest_probe_facts(root, {"gut": facts, "gherkin": None},
                           instrumented_rels=[], csv_replace_scripts=[script_rel])
    cr = lcsv.load_csv_reads(root)
    # 本轮未记录任何读表行 → 该重跑脚本的旧 CSV 读表项已清除，新记录 input_files 不含旧 CSV sha 失配
    assert script_rel not in (cr.get("by_script") or {})
    new_recs = ls.current_records(root)
    assert len(new_recs) == 1
    assert new_recs[0]["lane"] == "script"
    assert new_recs[0]["input_files"].get(csv_rel) != old_rec["input_files"].get(csv_rel) or csv_rel not in new_recs[0]["input_files"]
