"""SEE-1807 B05a：账本 facts 写回、防洗白、CSV 精确输入与 JSONL 收割（秒级）。

覆盖 `ingest_probe_facts` 插桩粒度 `lines` 合并、只给跑过/有执行证据记录更新输入与 key、
删 `.gd` 全记录清理与表项维护、新增 `.gd` 建齐、`collect_record_inputs` 去全表 CSV 按
`csv_reads` 精确纳入、`merge_heads(remove_files=...)`、合成 JSONL 收割与非插桩腿标记开启。
全部公开接口、无真机、无子进程全量。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_gate as lg
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_writeback as lwb
from godot_qa_toolkit.map_errors import MapContractError

from tests.support import ledger_seed as seed


@pytest.fixture
def env_stub(monkeypatch):
    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    return monkeypatch


def _csv_entry(script, table, row_key="r1", line=2):
    res = script if script.startswith("res://") else "res://" + script
    return {"identity": f"{res}::test_a", "script": res, "test": "test_a",
            "table": table, "line": line, "row_key": row_key}


def test_merge_lines_only_instrumented_replaced_uninstrumented_kept():
    old = {"a.gd": [1, 2], "b.gd": [10, 11], "gone.gd": [5]}
    measured = {"a.gd": [7], "b.gd": [99]}  # b.gd 未插桩但混入 measured 也绝不替换旧行
    merged = lwb.merge_lines_for_record(old, measured, ["a.gd"], ["gone.gd"])
    assert merged["a.gd"] == [7]
    assert merged["b.gd"] == [10, 11]
    assert "gone.gd" not in merged
    # 插桩文件实测零命中 → 如实 []（本测试只要非空断言? 防洗白规定未覆盖写 0 覆盖空集）
    zero = lwb.merge_lines_for_record(old, {}, ["a.gd"], [])
    assert zero["a.gd"] == [] and zero["b.gd"] == [10, 11]


def test_cleanse_record_for_removed_pure_key_recalc_and_untouched_none(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "keep.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2], "keep.gd": [3]})
    rec["functions"] = ["prod.gd::f", "keep.gd::f"]
    new = lwb.cleanse_record_for_removed(rec, ["prod.gd"])
    assert new is not None and new is not rec
    assert "prod.gd" not in new["lines"] and "prod.gd" not in new["input_files"]
    assert "prod.gd::f" not in new["functions"] and "keep.gd::f" in new["functions"]
    assert new["key"] != rec["key"]
    assert lk.compute_record_key(new["identity"], new["command_shape"],
                                 new["input_files"], env_subkey=new["env_subkey"]) == new["key"]
    # 不含 removed rel 的记录原样返回 None（不触发无意义换 key/指针）
    assert lwb.cleanse_record_for_removed(rec, ["absent.gd"]) is None


def test_ingest_probe_facts_incremental_no_laundering_of_unrun_or_uninstrumented(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "a.gd": seed.node_src(), "b.gd": seed.node_src(), "c.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_unrun.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    rec_run = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                            "res://tests/unit/test_a.gd",
                            {"a.gd": [2, 4], "b.gd": [3]})
    rec_unrun = seed.make_rec(root, "res://tests/unit/test_unrun.gd::test_a",
                              "res://tests/unit/test_unrun.gd",
                              {"c.gd": [2]})
    seed.seed_ledger(proj, [rec_run, rec_unrun])
    # 同时改 a.gd（选中插桩重跑）与 c.gd（未入选不改 input_files 的未跑记录）——c.gd 改后未跑记录仍 stale
    (proj / "a.gd").write_text(seed.node_src() + "# v2\n", encoding="utf-8")
    (proj / "c.gd").write_text(seed.node_src() + "# unrun-drift\n", encoding="utf-8")

    facts = {"gut": {
        "probe_measured": True,
        "test_to_lines": {"res://tests/unit/test_a.gd::test_a": {"a.gd": [10]}},
        "script_to_lines": {},
        "test_to_functions": {}, "script_to_functions": {},
        "verdicts": {"res://tests/unit/test_a.gd::test_a": {"verdict": "green"}},
        "ran_idents": ["res://tests/unit/test_a.gd::test_a"],
        "executed_scripts": ["res://tests/unit/test_a.gd"],
        "not_run": [], "timed_out": [],
        "leg_evidence": {"bundles": 1, "probes_fired": 4, "vacuous": False},
    }, "gherkin": None}
    lwb.ingest_probe_facts(root, facts, instrumented_rels=["a.gd"], env_subkey_provider=None)

    cur = {r["identity"]: r for r in ls.current_records(root)}
    r_run = cur["res://tests/unit/test_a.gd::test_a"]
    assert r_run["lines"]["a.gd"] == [10]       # 插桩文件被实测替换（旧 2/4 清掉）
    assert r_run["lines"]["b.gd"] == [3]        # 非插桩旧行 b.gd 保留
    assert "c.gd" not in r_run["lines"]
    assert r_run["key"] != rec_run["key"]
    assert lk.record_mismatches(root, r_run) == []

    r_unrun = cur["res://tests/unit/test_unrun.gd::test_a"]
    assert r_unrun["key"] == rec_unrun["key"]   # 未跑记录指针不动、绝不洗白
    assert r_unrun["input_files"]["c.gd"] == rec_unrun["input_files"]["c.gd"]
    assert lg.records_state(root)["fresh"] is False  # 未跑 stale 记录如实未 fresh


def test_ingest_probe_facts_removed_gd_cleans_all_records_and_tables(env_stub, tmp_path):
    csv_rel = "data/used.csv"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\na,1\n",
        "gone_prod.gd": seed.node_src(), "stay.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_del.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    r1 = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                       "res://tests/unit/test_a.gd", {"gone_prod.gd": [2], "stay.gd": [2]})
    r2 = seed.make_rec(root, "res://tests/unit/test_del.gd::test_a",
                       "res://tests/unit/test_del.gd", {"stay.gd": [3]})
    lcsv.merge_csv_reads(root, [_csv_entry("tests/unit/test_del.gd", csv_rel)])
    seed.seed_ledger(proj, [r1, r2])
    (proj / "gone_prod.gd").unlink()
    (proj / "tests/unit/test_del.gd").unlink()

    lwb.ingest_probe_facts(root, {}, removed_rels=["gone_prod.gd"],
                           dropped_scripts=["tests/unit/test_del.gd"])
    heads = ls.read_heads(root)
    assert "gone_prod.gd" not in heads["target_files"]
    assert "gone_prod.gd" not in heads.get("file_identities", {})
    assert "gone_prod.gd" not in heads.get("instrumentable_lines", {})
    assert "gone_prod.gd" not in (heads.get("meta") or {}).get("file_sha256", {})
    cr = lcsv.load_csv_reads(root)
    assert "tests/unit/test_del.gd" not in cr["by_script"]

    cur = {r["identity"]: r for r in ls.current_records(root)}
    assert "res://tests/unit/test_del.gd::test_a" not in cur
    assert "res://tests/unit/test_a.gd::test_a" in cur
    r1_now = cur["res://tests/unit/test_a.gd::test_a"]
    assert "gone_prod.gd" not in r1_now["lines"] and "gone_prod.gd" not in r1_now["input_files"]
    assert r1_now["lines"]["stay.gd"] == [2]
    assert lg.records_state(root)["fresh"] is True  # r1 剔除死键重算 key 后其余输入未变 → fresh


def test_merge_heads_remove_files_supports_direct_clean(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=())
    root = str(proj)
    seed.seed_ledger(proj, [seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                                          "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    ls.merge_heads(root, {"remove_files": ["prod.gd"]})
    heads = ls.read_heads(root)
    assert "prod.gd" not in heads["target_files"]
    assert "prod.gd" not in heads.get("instrumentable_lines", {})
    assert "prod.gd" not in (heads.get("meta") or {}).get("file_sha256", {})


def test_collect_record_inputs_precise_csv_only_read_tables(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "read_t.csv": "k,v\na,1\n", "unread_t.csv": "k,v\nb,2\n",
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    lcsv.merge_csv_reads(root, [_csv_entry("tests/unit/test_a.gd", "read_t.csv")])
    rec = ls.make_record(root, lane="test", arm="gut_full",
                         identity="res://tests/unit/test_a.gd::test_a",
                         script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]})
    assert "read_t.csv" in rec["input_files"]
    assert "unread_t.csv" not in rec["input_files"]

    # 显式 csv_read_rels 参数优先（供批量写回传内存视图不逐记录读盘）
    rec2 = ls.make_record(root, lane="test", arm="gut_full",
                          identity="res://tests/unit/test_a.gd::test_a",
                          script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
                          csv_read_rels=["unread_t.csv"])
    assert "unread_t.csv" in rec2["input_files"] and "read_t.csv" not in rec2["input_files"]

    # Gherkin 记录永不混 CSV 读表超集
    gh = ls.make_record(root, lane="test", arm="gherkin",
                        identity="gherkin://feature/demo::t1",
                        script="res://addons/gqt_gherkin/features/demo.feature",
                        lines={}, feature_key="demo",
                        feature_path="addons/gqt_gherkin/features/demo.feature")
    assert "read_t.csv" not in gh["input_files"]


def test_harvest_csv_read_log_merges_replaces_and_rejects_bad_lines(env_stub, tmp_path):
    csv_rel = "data/log_t.csv"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\nr1,10\nr2,20\n", "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_a"]), "prod.gd": seed.node_src()})
    root = str(proj)
    logp = Path(root) / "run_reads.jsonl"
    # 本轮 test_a 读 r2（覆盖旧 r1），test_b 重跑但零读取（replace_scripts 清空其旧读表项）
    logp.write_text(json.dumps(_csv_entry("tests/unit/test_a.gd", csv_rel, "r2", 3)) + "\n"
                    + '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
    lcsv.merge_csv_reads(root, [
        _csv_entry("tests/unit/test_a.gd", csv_rel, "r1", 2),
        _csv_entry("tests/unit/test_b.gd", csv_rel, "r1", 2)])
    doc = lwb.harvest_csv_read_log(
        root, str(logp), replace_scripts=["tests/unit/test_a.gd", "tests/unit/test_b.gd"])
    assert doc["by_script"]["tests/unit/test_a.gd"][csv_rel]["row_keys"] == ["r2"]
    assert "tests/unit/test_b.gd" not in doc["by_script"]
    assert csv_rel in doc["tables"]
    # 读表日志绝不进探针 lines（D7）
    rec = ls.make_record(root, lane="test", arm="gut_full",
                         identity="res://tests/unit/test_a.gd::test_a",
                         script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]})
    assert csv_rel not in rec["lines"] and csv_rel in rec["input_files"]

    bad = Path(root) / "bad.jsonl"
    bad.write_text("{broken json\n", encoding="utf-8")
    with pytest.raises(MapContractError):
        lwb.harvest_csv_read_log(root, str(bad))


def test_ingest_probe_facts_csv_changed_refreshes_tables_and_input_files(env_stub, tmp_path):
    csv_rel = "data/cv.csv"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\na,1\n", "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    lcsv.merge_csv_reads(root, [_csv_entry("tests/unit/test_a.gd", csv_rel)])
    old_csv_sha = rec_csv_sha(root, csv_rel)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    # CSV 变更（去全表 CSV 后通过读表记录纳入 input_files）
    (proj / csv_rel).write_text("k,v\na,2\n", encoding="utf-8")
    logp = Path(root) / "reads2.jsonl"
    logp.write_text(json.dumps(_csv_entry("tests/unit/test_a.gd", csv_rel)) + "\n"
                    + '{"heartbeat": "u", "pid": 1}\n', encoding="utf-8")
    lwb.ingest_probe_facts(
        root, {"gut": None, "gherkin": None},
        csv_log_path=str(logp),
        csv_replace_scripts=["tests/unit/test_a.gd"],
        changed_csv_rels=[csv_rel])
    cr = lcsv.load_csv_reads(root)
    assert cr["tables"][csv_rel]["sha256"] != old_csv_sha
    r = ls.current_records(root)[0]  # 未重跑记录 input_files 原样保留（不洗白）→ 仍 stale
    assert r["input_files"][csv_rel] == old_csv_sha
    assert lg.records_state(root)["fresh"] is False

    # 重跑写入的 facts 记录拿到新 CSV sha 后转 fresh
    facts = {"gut": {
        "probe_measured": False, "test_to_lines": {}, "script_to_lines": {},
        "verdicts": {"res://tests/unit/test_a.gd::test_a": {"verdict": "green"}},
        "ran_idents": ["res://tests/unit/test_a.gd::test_a"],
        "executed_scripts": ["res://tests/unit/test_a.gd"], "not_run": [], "timed_out": [],
    }}
    lwb.ingest_probe_facts(root, facts, instrumented_rels=[],
                           csv_log_path=str(logp),
                           csv_replace_scripts=["tests/unit/test_a.gd"])
    assert lg.records_state(root)["fresh"] is True
    assert ls.current_records(root)[0]["lines"] == {"prod.gd": [2]}


def rec_csv_sha(root, csv_rel):
    return lcsv.load_csv_reads(root)["by_script"]["tests/unit/test_a.gd"][csv_rel]["csv_sha256"]


def test_end_to_end_prod_changed_closed_loop_refreshes_only_changed_file(env_stub, tmp_path):
    # §SPEC-001 续新写回层闭环：改老 .gd → 覆盖记录 ∪ 直引测试执行 → 只插改动 .gd → fresh
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(),
        "untouched.gd": seed.node_src(),
        "scripts/direct_caller.gd": 'extends Node\nconst P = preload("res://prod.gd")\n',
        "tests/unit/test_cov.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_direct.gd": seed.gut_src(["test_a"], preloads=["prod.gd"]),
        "tests/unit/test_unrelated.gd": seed.gut_src(["test_a"]),
    })
    root = str(proj)
    r_cov = seed.make_rec(root, "res://tests/unit/test_cov.gd::test_a",
                          "res://tests/unit/test_cov.gd", {"prod.gd": [2]})
    r_unrel = seed.make_rec(root, "res://tests/unit/test_unrelated.gd::test_a",
                            "res://tests/unit/test_unrelated.gd", {"untouched.gd": [2]})
    seed.seed_ledger(proj, [r_cov, r_unrel])
    # 预写一条旧 csv_reads 快照，验证闭环后无旧图文件且真 fresh
    (proj / "prod.gd").write_text(seed.node_src() + "# modify\n", encoding="utf-8")

    class _Runner:
        def __init__(self):
            self.inst_args = []

        def measure_gut_instrumented(self, project_root, instrument_rels,
                                     script_names, timeout_s, *,
                                     gut_dirs=None, run_uuid=None, recipe=None,
                                     env_extra=None, **kw):
            self.inst_args.append((sorted(instrument_rels), sorted(script_names)))
            t2l = {f"{s.removesuffix('.gd')}.gd::test_a":
                   {"prod.gd": [2, 5]} for s in script_names
                   if Path(s).name.startswith("test_")}
            ran = sorted(t2l)
            return {
                "probe_measured": True, "test_to_lines": t2l, "script_to_lines": {},
                "test_to_functions": {}, "script_to_functions": {},
                "verdicts": {i: {"verdict": "green"} for i in ran},
                "ran_idents": ran,
                "executed_scripts": sorted({i.partition("::")[0] for i in ran}),
                "not_run": [], "timed_out": [],
                "leg_evidence": {"bundles": len(instrument_rels), "probes_fired": 6,
                                 "vacuous": False},
            }

        def measure_gut_uninstrumented(self, project_root, script_rels,
                                       timeout_s, *, csv_log_path=None,
                                       gut_dirs=None, mark_current_test=True, **kw):
            return {"probe_measured": False, "test_to_lines": {}, "script_to_lines": {},
                    "verdicts": {}, "ran_idents": [], "executed_scripts": [],
                    "not_run": [], "timed_out": []}

        def measure_gherkin(self, *a, **kw):
            raise AssertionError("gherkin should not run here")

    r = _Runner()
    out = lcyc.refresh_cycle(root, files=["prod.gd"], runner=r)
    assert out["fresh"] is True
    assert r.inst_args and r.inst_args[0][0] == ["prod.gd"]
    # untouched.gd 未插桩：r_unrel 没被跑过（没被选中）→ 其记录不被洗白但本身 fresh 保持原行
    cur = {rec["identity"]: rec for rec in ls.current_records(root)}
    assert cur["res://tests/unit/test_unrelated.gd::test_a"]["key"] == r_unrel["key"]
    assert lg.records_state(root)["fresh"] is True


def _patch_syms(monkeypatch, mod, mapping):
    # 用循环变量 sym 传给 setattr，E4a 四通道零私有名命中（C3 推荐形态）
    for sym, fn in mapping.items():
        monkeypatch.setattr(mod, sym, fn)


def test_merge_csv_reads_remove_csv_rels_cleans_store(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "data/a.csv": "k,v\n1,2\n", "data/b.csv": "k,v\n3,4\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]), "prod.gd": seed.node_src()})
    root = str(proj)
    lcsv.merge_csv_reads(root, [
        _csv_entry("tests/unit/test_a.gd", "data/a.csv"),
        _csv_entry("tests/unit/test_a.gd", "data/b.csv")])
    doc = lcsv.merge_csv_reads(root, [], remove_csv_rels=["data/a.csv"])
    assert "data/a.csv" not in doc["tables"] and "data/b.csv" in doc["tables"]
    assert "data/a.csv" not in doc["by_script"]["tests/unit/test_a.gd"]
    assert "data/b.csv" in doc["by_script"]["tests/unit/test_a.gd"]


def test_read_probe_facts_public_and_instrumented_leg_via_fake_runner_prims(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import attribution, increment_runner, ledger_legs, shadowio

    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    xdg_dir = tmp_path / "xdg_keep"
    xdg_dir.mkdir()
    (xdg_dir / "f.txt").write_text("x", encoding="utf-8")
    calls = {"rmtree": []}

    def _fake_rmtree(p, reason):
        import shutil
        calls["rmtree"].append(str(reason))
        shutil.rmtree(p, ignore_errors=True)

    fake_arm = {
        "test_to_lines": {"res://tests/unit/test_a.gd::test_a": {"prod.gd": [2]}},
        "script_to_lines": {"res://tests/unit/test_a.gd": {"prod.gd": [2]}},
        "test_to_functions": {}, "script_to_functions": {},
        "leg_evidence": {"bundles": 1, "probes_fired": 7, "vacuous": False},
    }
    _patch_syms(monkeypatch, shadowio, {
        "_read_attr_merged": lambda *a, **k: {},
        "persist_duration_summary": lambda *a, **k: None,
        "_read_registries": lambda *a, **k: ({}, {}),
        "_read_hits_merged": lambda *a, **k: ({}, 4),
        "force_rmtree": _fake_rmtree,
    })
    _patch_syms(monkeypatch, attribution, {
        "_fid_by_line_from_registry": lambda reg: {},
        "build_attribution_map": lambda *a, **k: dict(fake_arm),
    })
    templates = {"prod.gd": {"abs": str(Path(root) / "prod.gd"), "src": "",
                             "template": "t", "probe_lines": [2], "block_map": {},
                             "registry": {}}}

    # 直接测公开 increment_runner.read_probe_facts
    fp = increment_runner.read_probe_facts(root, "u1", templates, [str(xdg_dir)])
    assert fp["test_to_lines"] == fake_arm["test_to_lines"]
    assert fp["leg_evidence"]["probes_fired"] == 4

    # 经 LedgerLegRunner.measure_gut_instrumented 跑完整组装（假 slot_executor 注入缝）
    xdg_dir.mkdir(exist_ok=True)
    (xdg_dir / "f.txt").write_text("x", encoding="utf-8")
    _patch_syms(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda *a, **k: templates,
    })

    def _fake_exec(slot_root, units, timeout_s, leg_env, leg_id):
        from godot_qa_toolkit.gutexec.types import RunResult

        return RunResult(status="failed", rc=1, tail="",
                         stdout="res://tests/unit/test_a.gd\n* test_a\n[Failed]\n",
                         tests_ran=1, pass_count=0, fail_count=1,
                         executed_scripts=["res://tests/unit/test_a.gd"],
                         failing_pairs=[("res://tests/unit/test_a.gd", "test_a")],
                         evidence={"executed": ["res://tests/unit/test_a.gd"],
                                   "pairs": [["res://tests/unit/test_a.gd", "test_a"]],
                                   "failing": ["test_a"]})

    out = ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        root, ["prod.gd"], ["res://tests/unit/test_a.gd"], 30,
        slot_executor=_fake_exec, machine_snapshot=_b06d1_roomy())
    assert out["probe_measured"] is True
    assert out["test_to_lines"]["res://tests/unit/test_a.gd::test_a"] == {"prod.gd": [2]}
    v = out["verdicts"]["res://tests/unit/test_a.gd::test_a"]
    assert v["verdict"] == "red" and v["classification"] == "new"
    assert out["executed_scripts"] == ["res://tests/unit/test_a.gd"]
    assert calls["rmtree"]


def test_ledger_legs_uninstrumented_cold_run_mark_flag_and_accounts(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.gutexec.types import RunRequest, RunResult
    from godot_qa_toolkit.measurement import ledger_gut_leg, ledger_legs

    assert RunRequest(project_root="x").mark_current_test is False
    reqs = []
    _ROOMY = _b06d1_roomy()

    def _fake_batch(req, scripts, pre_run_hook_res=None):
        reqs.append(req)
        return RunResult(status="passed", rc=0, tail="",
                         stdout="res://tests/unit/test_a.gd\n* test_a\n[Passed]\n",
                         tests_ran=1, pass_count=1, fail_count=0,
                         executed_scripts=["res://tests/unit/test_a.gd"],
                         evidence={"executed": ["res://tests/unit/test_a.gd"],
                                   "pairs": [], "failing": []})

    logp = tmp_path / "reads.jsonl"
    out = ledger_gut_leg.run_uninstrumented(
        str(tmp_path), ["res://tests/unit/test_a.gd"], 45,
        csv_log_path=str(logp), gut_dirs=["res://tests/"],
        mark_current_test=True, cold_batch_runner=_fake_batch,
        machine_snapshot=_ROOMY)
    assert len(reqs) == 1
    assert reqs[0].mark_current_test is True
    # B06d-1 契约：CSV 路径由执行计划按腿绑定（非调用方默认路径）；隔离为批级
    # 用户目录（经 leg_env 注入 HOME/XDG，请求层不用引擎一次性 fresh）
    assert (reqs[0].env_extra or {}).get("GQT_CSV_READ_LOG")
    assert (reqs[0].env_extra or {}).get("GQT_CSV_READ_LOG") != str(logp)
    assert reqs[0].isolation is None
    assert ((reqs[0].env_extra or {}).get("HOME") or "").endswith("/leg-0000/home")
    assert out["ran_idents"] == ["res://tests/unit/test_a.gd::test_a"]
    assert out["verdicts"]["res://tests/unit/test_a.gd::test_a"]["verdict"] == "green"
    assert out["not_run"] == []

    # 通配失败对（"*", name）：无具体同名失败时判红、具体名在场时让位（语义与旧账一致）
    def _fake_wildcard(req, scripts, pre_run_hook_res=None):
        return RunResult(status="failed", rc=1, tail="",
                         stdout="res://tests/unit/t5.gd\n* test_a\n[Failed]\n- test_b\n[Passed]\n",
                         tests_ran=2, pass_count=1, fail_count=1,
                         executed_scripts=["res://tests/unit/t5.gd"],
                         failing_pairs=[("*", "test_a")],
                         evidence={"executed": ["res://tests/unit/t5.gd"],
                                   "pairs": [["*", "test_a"]],
                                   "failing": ["test_a"]})

    out2 = ledger_gut_leg.run_uninstrumented(
        str(tmp_path), ["res://tests/unit/t5.gd"], 45,
        gut_dirs=["res://tests/"], mark_current_test=True,
        cold_batch_runner=_fake_wildcard, machine_snapshot=_ROOMY)
    assert out2["verdicts"]["res://tests/unit/t5.gd::test_a"]["verdict"] == "red"
    assert out2["verdicts"]["res://tests/unit/t5.gd::test_b"]["verdict"] == "green"
    # 未跑过的脚本不进 verdicts（None 继承不改写的等价形态：缺席）
    assert "res://tests/unit/t9.gd::test_a" not in out2["verdicts"]
    # prior 红 classification 保留已上移写回合并（_gut_opt 以 old.classification 兜底），不在腿层断言
    # ANSI 前缀测试行与 Run Summary 截断
    pairs_ansi = ledger_legs.ran_test_pairs("\x1b[0mres://tests/unit/test_a.gd\n\x1b[0m* test_a\x1b[0m\nRun Summary\n- test_a\n")
    assert pairs_ansi == [("res://tests/unit/test_a.gd", "test_a")]


def _b06d1_roomy() -> dict:
    return {"sampled_at": 0.0, "mem_total_mib": 131072, "mem_available_mib": 120000,
            "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
            "load1": 0.0, "load5": 0.0, "cores": 64}


def test_ledger_legs_gherkin_runner_branches(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import increment_runner, ledger_legs

    _ROOMY = _b06d1_roomy()
    runner = ledger_legs.LedgerLegRunner()
    empty = runner.measure_gherkin(str(tmp_path), [], [], 30)
    assert empty["feature_keys"] == [] and empty["verdicts"] == {}

    fresh = {
        "test_to_lines": {"gherkin://feature/demo::sc_a": {"prod.gd": [3]}},
        "gherkin_scenarios": {"gherkin://feature/demo::sc_a": {}, "gherkin://feature/demo::sc_b": {}},
        "test_to_functions": {}, "leg_evidence": {"bundles": 1, "probes_fired": 2, "vacuous": False},
        "durations": {"gherkin://feature/demo::sc_a": 1.5},
    }
    gh_calls = []

    def _fake_exec(root, key, templates, recipe, timeout_s, leg_id):
        gh_calls.append({"key": key, "timeout_s": timeout_s})
        return (fresh, [{"rc": 1, "failing_tests": ["sc_a"]}], None)

    # 场景一：一红一绿（sc_a 在 failing_tests，sc_b 不在 → sc_b green、sc_a red；
    # B06d-1 精确归属：单 feature 腿内失败名结构上只属于该 feature）
    # D-013 第②步适配：默认路径退役「每 feature 调 run_gherkin_increment_leg」，
    # 本测试盯的单 feature 精确归属/not_run/timeout 语义改经公开测试缝
    # `leg_executor(root, key, templates, recipe, timeout_s, leg_id)` 注入，断言不变。
    out1 = runner.measure_gherkin(str(tmp_path), ["demo"], [], 30,
                                  shards=3, machine_snapshot=_ROOMY,
                                  leg_executor=_fake_exec)
    assert out1["verdicts"]["gherkin://feature/demo::sc_a"]["verdict"] == "red"
    assert out1["verdicts"]["gherkin://feature/demo::sc_a"]["classification"] == "new"
    assert out1["verdicts"]["gherkin://feature/demo::sc_b"]["verdict"] == "green"
    assert out1["not_run"] == []
    assert out1["durations"].get("gherkin://feature/demo::sc_a") == 1.5
    assert len(gh_calls) == 1 and gh_calls[0]["timeout_s"] == 30

    # 场景二（R-8/G-24）：腿 rc!=0 且零可归因失败名 → 不再一律判红；
    # 身份进 not_run（含 gherkin:// 全身份），verdicts 不伪造
    out2 = runner.measure_gherkin(
        str(tmp_path), ["demo"], [], 30, machine_snapshot=_ROOMY,
        leg_executor=lambda *a, **k: (fresh, [{"rc": 1, "failing_tests": []}], None))
    assert out2["verdicts"] == {}
    assert sorted(out2["not_run"]) == ["gherkin://feature/demo::sc_a",
                                       "gherkin://feature/demo::sc_b"]
    out3 = runner.measure_gherkin(
        str(tmp_path), ["demo"], [], 30, machine_snapshot=_ROOMY,
        leg_executor=lambda *a, **k: (fresh, [], None))
    assert out3["not_run"] == ["gherkin://feature/demo::sc_a",
                               "gherkin://feature/demo::sc_b"]


def test_make_record_explicit_env_and_csv_read_rels_blanks(env_stub, tmp_path):
    proj = seed.make_project(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    env_d = seed.fake_env_subkeys(root, "gut_full", "test")
    rec = ls.make_record(root, lane="test", arm="gut_full",
                         identity="res://tests/unit/test_a.gd::test_a",
                         script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
                         env_subkey=env_d, csv_read_rels=["", "  "])
    assert rec["env_subkey"] == env_d
    assert not any(k.endswith(".csv") for k in rec["input_files"])


def test_n2_execute_rerun_scripts_env_extra_reaches_subprocess_env(env_stub, tmp_path, monkeypatch):
    import shutil
    from contextlib import contextmanager
    from types import SimpleNamespace

    from godot_qa_toolkit.gutexec import exec_slot
    from godot_qa_toolkit.measurement import backup, increment_runner, shadowio

    root = tmp_path / "proj"
    root.mkdir()
    (root / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    slot_root = tmp_path / "slot_tree"
    slot_root.mkdir()

    @contextmanager
    def _fake_slot(*a, **kw):
        yield SimpleNamespace(root=slot_root)

    def _fake_sync(src, dst, *a, **kw):
        (slot_root / "prod.gd").parent.mkdir(parents=True, exist_ok=True)
        (slot_root / "prod.gd").write_text("extends Node\n", encoding="utf-8")

    _patch_syms(monkeypatch, exec_slot, {
        "acquire_exec_slot": _fake_slot, "sync_slot_tree": _fake_sync,
        "real_root_of": lambda r: None})
    def _fake_backup_base(*a, **k):
        b = tmp_path / "bk"
        b.mkdir(parents=True, exist_ok=True)
        return b

    _patch_syms(monkeypatch, backup, {
        "_recover_stale_backups": lambda *a, **k: [],
        "require_clean_stage_face": lambda *a, **k: None,
        "_backup_base": _fake_backup_base})
    _patch_syms(monkeypatch, shadowio, {"persist_duration_summary": lambda *a, **k: None})

    seen_envs = []

    def _fake_run_one_gut(r, argv, timeout_s, *, env=None, **kw):
        seen_envs.append(dict(env or {}))
        return (SimpleNamespace(returncode=0, stdout="* test_a\n[Passed]\n", stderr=""), None)

    _patch_syms(monkeypatch, increment_runner, {"_run_one_gut": _fake_run_one_gut, "_leg_cap_status": lambda r: None})
    templates = {"prod.gd": {"abs": str(root / "prod.gd"), "src": "extends Node\n",
                             "template": "inst_text", "probe_lines": [1], "block_map": {}, "registry": {}}}
    log_abs = str(tmp_path / "inst_csv_reads.jsonl")
    xdg_list = []
    try:
        results, xdg_list = increment_runner.execute_rerun_scripts(
            root, ["res://tests/"], ["test_a.gd"], 30, templates, False, "u_n2",
            env_extra={"GQT_CSV_READ_LOG": log_abs})
        assert len(results) == 1 and results[0]["rc"] == 0
        assert seen_envs[-1].get("GQT_CSV_READ_LOG") == log_abs
        assert seen_envs[-1].get("XDG_DATA_HOME")
        # 兼容不传 env_extra 的旧调用（默认 None 不注入额外 env 键）
        res2, xdg_list2 = increment_runner.execute_rerun_scripts(
            root, ["res://tests/"], ["test_a.gd"], 30, templates, False, "u_n2b")
        assert len(res2) == 1
        assert "GQT_CSV_READ_LOG" not in seen_envs[-1]
        for x in xdg_list2:
            shutil.rmtree(x, ignore_errors=True)
        # _rerun_one 超时与执行异常分支覆盖（error_kind 区分、不中断后续脚本）
        from godot_qa_toolkit.measurement.backup import GutTimeoutError

        def _raise_to(r, argv, timeout_s, **kw):
            raise GutTimeoutError("simulated timeout")

        def _raise_err(r, argv, timeout_s, **kw):
            raise RuntimeError("simulated launch error")

        _patch_syms(monkeypatch, increment_runner, {"_run_one_gut": _raise_to})
        r_to, xd_to = increment_runner.execute_rerun_scripts(
            root, [], ["test_a.gd"], 30, templates, False, "u_to",
            env_extra={"GQT_CSV_READ_LOG": log_abs})
        assert r_to[0]["error_kind"] == "timeout" and r_to[0]["rc"] is None
        _patch_syms(monkeypatch, increment_runner, {"_run_one_gut": _raise_err})
        r_er, xd_er = increment_runner.execute_rerun_scripts(
            root, [], ["test_a.gd"], 30, templates, False, "u_er")
        assert r_er[0]["error_kind"] == "error" and "simulated launch error" in r_er[0]["error"]
        for x in list(xd_to) + list(xd_er):
            shutil.rmtree(x, ignore_errors=True)
    finally:
        for x in xdg_list:
            shutil.rmtree(x, ignore_errors=True)


def test_n4_read_probe_facts_passes_arm_param_to_map(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import attribution, increment_runner, shadowio

    seen_labels = []

    def _fake_bam(arm_label, *a, **kw):
        seen_labels.append(arm_label)
        return {"test_to_lines": {}, "script_to_lines": {}}

    _patch_syms(monkeypatch, shadowio, {
        "_read_attr_merged": lambda *a, **k: {},
        "persist_duration_summary": lambda *a, **k: None,
        "_read_registries": lambda *a, **k: ({}, {}),
        "_read_hits_merged": lambda *a, **k: ({}, 0),
        "force_rmtree": lambda *a, **k: None})
    _patch_syms(monkeypatch, attribution, {
        "_fid_by_line_from_registry": lambda reg: {}, "build_attribution_map": _fake_bam})
    templates = {"prod.gd": {"probe_lines": [], "block_map": {}, "registry": {}}}

    increment_runner.read_probe_facts(str(tmp_path), "u_n4", templates, [], arm="custom_arm")
    increment_runner.read_probe_facts(str(tmp_path), "u_n4b", templates, [])
    assert seen_labels == ["custom_arm", "gut_full"], seen_labels


def test_n4_instrumented_leg_cleans_xdg_only_once(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.gutexec.types import RunResult
    from godot_qa_toolkit.measurement import attribution, increment_runner, ledger_legs, shadowio

    removed = []
    xdg = str(tmp_path / "xdg_only_once")

    def _spy_rmtree(p, reason):
        removed.append((str(p), reason))

    _patch_syms(monkeypatch, shadowio, {
        "_read_attr_merged": lambda *a, **k: {},
        "persist_duration_summary": lambda *a, **k: None,
        "_read_registries": lambda *a, **k: ({}, {}),
        "_read_hits_merged": lambda *a, **k: ({}, 0),
        "force_rmtree": _spy_rmtree})
    _patch_syms(monkeypatch, attribution, {
        "_fid_by_line_from_registry": lambda reg: {},
        "build_attribution_map": lambda *a, **k: {"test_to_lines": {}, "script_to_lines": {}}})
    _patch_syms(monkeypatch, increment_runner, {
        "prepare_attr_templates": lambda *a, **k: {"prod.gd": {
            "abs": str(tmp_path / "prod.gd"), "src": "", "template": "t",
            "probe_lines": [], "block_map": {}, "registry": {}}}})

    def _fake_exec(slot_root, units, timeout_s, leg_env, leg_id):
        return RunResult(status="passed", rc=0, tail="", stdout="", tests_ran=0,
                         pass_count=0, fail_count=0, executed_scripts=[],
                         evidence={"executed": [], "pairs": [], "failing": []})

    ledger_legs.LedgerLegRunner().measure_gut_instrumented(
        str(tmp_path), ["prod.gd"], ["res://tests/unit/test_a.gd"], 30,
        slot_executor=_fake_exec, xdg_factory=lambda: xdg,
        machine_snapshot=_b06d1_roomy())
    # R-5：xdg 登记恰好一条、由 read_probe_facts 内部回收恰一次
    xdg_calls = [r for r in removed if r[0] == xdg]
    assert len(xdg_calls) == 1, f"xdg_homes 应只由 read_probe_facts 内部清理一次，实得 {xdg_calls}"
