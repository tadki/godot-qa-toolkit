"""SEE-1807 §SPEC-006：D17 CSV 选测（合法数值搜被改行；增删行/表头/非法值搜全表；
记录表双命名都搜；CSV 新增三种情况）。

读表记录经公开 `ledger_csv.merge_csv_reads` 用合成 JSONL 预置，旧快照存于 `csv_reads`
的 `tables`；聚焦 `select_tests` 与 `compute_instrument_targets`（C2：不断言 B05
`map_contract.refresh` 端到端写回）。零引擎、零私有引用、零 skip/xfail。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit import map_facts, toolchain_face
from godot_qa_toolkit.attrmap import ledger_csv as lc
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read as mr

from tests.support import ledger_seed as seed

CSV_REL = "resources/economy/DT_Skill.csv"
CSV_RES = "res://" + CSV_REL

OLD_CSV = "key,value,note\nrow_alpha,10,alpha note\nrow_beta,20,beta note\n"

FILES = {
    CSV_REL: OLD_CSV,
    "scripts/alpha_reader.gd": 'extends Node\nfunc read_a(t):\n\treturn t.get("row_alpha")\n',
    "scripts/beta_reader.gd": 'extends Node\nfunc read_b(t):\n\treturn t.get("row_beta")\n',
    "tests/unit/test_alpha.gd": seed.gut_src(["test_a"]),
    "tests/unit/test_beta.gd": seed.gut_src(["test_a"]),
    "tests/unit/test_reader.gd": seed.gut_src(["test_a"]),
    "tests/unit/test_path.gd": seed.gut_src(["test_a"], preloads=[CSV_REL]),
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _base(tmp_path, name="proj"):
    proj = seed.make_project(tmp_path, name, files=FILES, features=("demo",))
    root = str(proj)
    recs = [
        seed.make_rec(root, "res://tests/unit/test_alpha.gd::test_a",
                      "res://tests/unit/test_alpha.gd", {"scripts/alpha_reader.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_beta.gd::test_a",
                      "res://tests/unit/test_beta.gd", {"scripts/beta_reader.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_reader.gd::test_a",
                      "res://tests/unit/test_reader.gd", {"scripts/beta_reader.gd": [2]}),
    ]
    # 在旧 CSV 内容上建快照入 tables（不带读表记录，测试按需自行加读表条目）
    lc.merge_csv_reads(root, [], tables={
        CSV_REL: lc.csv_snapshot_of(lc.parse_csv_text(OLD_CSV))})
    seed.seed_ledger(proj, recs)
    return proj, root


def _log_read(root, script_res, row_key, line=2):
    lc.merge_csv_reads(root, [{
        "identity": f"{script_res}::test_a", "script": script_res, "test": "test_a",
        "table": CSV_REL, "line": line, "row_key": row_key}])


def test_value_change_searches_changed_row_not_other_row(tmp_path):
    proj, root = _base(tmp_path)
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,13,"), encoding="utf-8")
    out = le.select_tests(root, [CSV_REL])
    assert "res://tests/unit/test_alpha.gd" in out["scripts"]
    assert "res://tests/unit/test_beta.gd" not in out["scripts"]
    # 直接写路径测试轨独立命中（不因窄搜代码轨而丢）
    assert "res://tests/unit/test_path.gd" in out["scripts"]


def test_value_change_three_tracks_union_reader_code_path(tmp_path):
    _proj, root = _base(tmp_path)
    _log_read(root, "res://tests/unit/test_reader.gd", "row_alpha", line=2)
    (Path(root) / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,13,"), encoding="utf-8")
    out = le.select_tests(root, [CSV_REL])
    assert set(out["scripts"]) == {
        "res://tests/unit/test_alpha.gd",
        "res://tests/unit/test_reader.gd",
        "res://tests/unit/test_path.gd",
    }
    assert out["sources"]["res://tests/unit/test_reader.gd"] == ["record"]
    assert "record" in out["sources"]["res://tests/unit/test_alpha.gd"]
    assert out["sources"]["res://tests/unit/test_path.gd"] == ["static"]


def test_invalid_value_abc_searches_full_table(tmp_path):
    proj, root = _base(tmp_path)
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,-abc,"), encoding="utf-8")
    out = le.select_tests(root, [CSV_REL])
    assert {"res://tests/unit/test_alpha.gd", "res://tests/unit/test_beta.gd"} <= set(out["scripts"])


def test_invalid_value_empty_and_overflow_search_full_table(tmp_path):
    for tag, bad in (("empty", ""), ("overflow", "1e999"), ("nan", "nan")):
        proj, root = _base(tmp_path, name=f"bad_{tag}")
        (proj / CSV_REL).write_text(
            OLD_CSV.replace("row_alpha,10,", f"row_alpha,{bad},"), encoding="utf-8")
        out = le.select_tests(root, [CSV_REL])
        assert "res://tests/unit/test_beta.gd" in out["scripts"], bad


def test_negative_value_conservative_full_table_no_miss(tmp_path):
    # 扰动 6 锚点 base_click_value 1.0 → -5.0：负数保守全表搜不漏其它行代码测试
    eco_rel = "resources/economy/DT_Economy.csv"
    old = "key,value,note\nlike_per_epd,10,\nbase_click_value,1.0,\n"
    proj = seed.make_project(tmp_path, files={
        eco_rel: old,
        "scripts/epd_reader.gd": 'extends Node\nfunc f(t):\n\treturn t.get("like_per_epd")\n',
        "scripts/bcv_reader.gd": 'extends Node\nfunc f(t):\n\treturn t.get("base_click_value")\n',
        "tests/unit/test_epd.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_bcv.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    recs = [
        seed.make_rec(root, "res://tests/unit/test_epd.gd::test_a",
                      "res://tests/unit/test_epd.gd", {"scripts/epd_reader.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_bcv.gd::test_a",
                      "res://tests/unit/test_bcv.gd", {"scripts/bcv_reader.gd": [2]}),
    ]
    lc.merge_csv_reads(root, [], tables={eco_rel: lc.csv_snapshot_of(lc.parse_csv_text(old))})
    seed.seed_ledger(proj, recs)
    (proj / eco_rel).write_text(
        old.replace("base_click_value,1.0,", "base_click_value,-5.0,"), encoding="utf-8")
    out = le.select_tests(root, [eco_rel])
    assert "res://tests/unit/test_bcv.gd" in out["scripts"]
    assert "res://tests/unit/test_epd.gd" in out["scripts"]


def test_add_row_and_remove_row_search_full_table(tmp_path):
    proj, root = _base(tmp_path)
    (proj / CSV_REL).write_text(OLD_CSV + "row_new,1,newrow\n", encoding="utf-8")
    out_add = le.select_tests(root, [CSV_REL])
    assert "res://tests/unit/test_beta.gd" in out_add["scripts"]
    # 删行：旧行标识 row_beta 仍并入全表搜名字，命中只引用被删行 key 的代码
    (proj / CSV_REL).write_text(
        "key,value,note\nrow_alpha,10,alpha note\n", encoding="utf-8")
    out_del = le.select_tests(root, [CSV_REL])
    assert "res://tests/unit/test_alpha.gd" in out_del["scripts"]
    assert "res://tests/unit/test_beta.gd" in out_del["scripts"]


def test_header_change_searches_full_table_and_both_column_names(tmp_path):
    proj, root = _base(tmp_path)
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("key,value,note", "key,val,note"), encoding="utf-8")
    diff = lc.diff_snapshot(lc.load_csv_reads(root)["tables"][CSV_REL],
                            (proj / CSV_REL).read_text(encoding="utf-8"))
    terms = lc.search_terms_for_diff(diff)["terms"]
    assert "value" in terms and "val" in terms
    out = le.select_tests(root, [CSV_REL])
    assert {"res://tests/unit/test_alpha.gd", "res://tests/unit/test_beta.gd"} <= set(out["scripts"])


def test_record_table_unlock_cost_dual_naming_both_searched(tmp_path):
    hw_rel = "resources/hardware/DT_Hardware.csv"
    old = "id,UnlockCost\n1,262\n2,500\n"
    proj = seed.make_project(tmp_path, files={
        hw_rel: old,
        "scripts/pascal_reader.gd": "extends Node\nfunc f(r):\n\treturn r.UnlockCost\n",
        "scripts/snake_reader.gd": "extends Node\nfunc f(r):\n\treturn r.unlock_cost\n",
        "tests/unit/test_pascal.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_snake.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    recs = [
        seed.make_rec(root, "res://tests/unit/test_pascal.gd::test_a",
                      "res://tests/unit/test_pascal.gd", {"scripts/pascal_reader.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_snake.gd::test_a",
                      "res://tests/unit/test_snake.gd", {"scripts/snake_reader.gd": [2]}),
    ]
    lc.merge_csv_reads(root, [], tables={
        hw_rel: lc.csv_snapshot_of(lc.parse_csv_text(old))})
    seed.seed_ledger(proj, recs)
    (proj / hw_rel).write_text("id,UnlockCost\n1,500\n2,500\n", encoding="utf-8")
    out = le.select_tests(root, [hw_rel])
    assert "res://tests/unit/test_pascal.gd" in out["scripts"]
    assert "res://tests/unit/test_snake.gd" in out["scripts"]


def test_existing_csv_without_snapshot_searches_full_table(tmp_path):
    proj = seed.make_project(tmp_path, files=FILES, features=())
    root = str(proj)
    recs = [
        seed.make_rec(root, "res://tests/unit/test_alpha.gd::test_a",
                      "res://tests/unit/test_alpha.gd",
                      {"scripts/alpha_reader.gd": [2], CSV_REL: [2]}),
        seed.make_rec(root, "res://tests/unit/test_beta.gd::test_a",
                      "res://tests/unit/test_beta.gd", {"scripts/beta_reader.gd": [2]}),
    ]
    seed.seed_ledger(proj, recs)  # 不在 csv_reads.tables 预置快照
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,11,"), encoding="utf-8")
    out = le.select_tests(root, [CSV_REL])
    assert "res://tests/unit/test_beta.gd" in out["scripts"]


def test_csv_new_unreferenced_selects_nothing(tmp_path):
    _proj, root = _base(tmp_path)
    rel = "resources/economy/DT_UnusedNew.csv"
    seed.write_rel(Path(root), rel, "key,value\nbrand_new_key,1\n")
    out = le.select_tests(root, [rel])
    assert out["scripts"] == []
    assert lsel.compute_instrument_targets(root, [rel]) == []


def test_csv_new_read_by_new_code_selects_all_tests_no_csv_instrument(tmp_path):
    proj, root = _base(tmp_path)
    rel = "resources/economy/DT_NewRead.csv"
    seed.write_rel(proj, rel, "key,value\nnew_tbl_key,1\n")
    seed.write_rel(proj, "scripts/new_csv_reader.gd",
                   f'extends Node\nconst T = preload("res://{rel}")\n')
    out = le.select_tests(root, [rel])
    assert set(toolchain_face.gut_test_scripts(root)) <= set(out["scripts"])
    assert "res://addons/gqt_gherkin/features/demo.feature" in out["scripts"]
    inst = lsel.compute_instrument_targets(root, [rel, "scripts/new_csv_reader.gd"])
    assert inst == ["scripts/new_csv_reader.gd"]
    assert lsel.compute_instrument_targets(root, [rel]) == []


def test_csv_new_read_by_existing_code_selects_records_and_paths(tmp_path):
    proj, root = _base(tmp_path)
    rel = "resources/economy/DT_OldCodeNewCsv.csv"
    seed.write_rel(proj, rel, "key,value\nold_read_key,1\n")
    (proj / "scripts/alpha_reader.gd").write_text(
        f'extends Node\nconst T = preload("res://{rel}")\n'
        'func read_a(t):\n\treturn t.get("row_alpha")\n', encoding="utf-8")
    out = le.select_tests(root, [rel])
    assert out["scripts"] == ["res://tests/unit/test_alpha.gd"]
    assert lsel.compute_instrument_targets(root, [rel]) == []


def test_csv_never_instruments_and_declared_union_plus_facades_equal(tmp_path):
    proj, root = _base(tmp_path)
    seed.write_rel(proj, "extra.csv", "k,v\nx,1\n")
    ls.save_decl_deps(root, {"res://tests/unit/test_beta.gd": ["extra.csv"]})
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,12,"), encoding="utf-8")
    out = le.select_tests(root, [CSV_REL])
    assert lsel.compute_instrument_targets(root, [CSV_REL]) == []
    mixed = le.select_tests(root, [CSV_REL, "extra.csv"])
    assert "res://tests/unit/test_beta.gd" in mixed["scripts"]
    assert "declared" in mixed["sources"]["res://tests/unit/test_beta.gd"]
    for fn in (lsel.select_tests, lq.select_tests, mr.select_tests, mc.select_tests):
        assert fn(root, [CSV_REL]) == out


def test_csv_change_three_keys_schema_and_sources_vocab(tmp_path):
    proj, root = _base(tmp_path)
    _log_read(root, "res://tests/unit/test_reader.gd", "row_alpha", line=2)
    (proj / CSV_REL).write_text(
        OLD_CSV.replace("row_alpha,10,", "row_alpha,-2,"), encoding="utf-8")
    ls.save_decl_deps(root, {"res://tests/unit/test_beta.gd": [CSV_REL]})
    out = le.select_tests(root, [CSV_REL])
    assert set(out) == {"scripts", "expired_unfilled", "sources"}
    assert out["scripts"] == sorted(set(out["scripts"]))
    assert set(out["sources"]) == set(out["scripts"])
    assert all(v and set(v) <= {"record", "declared", "static"}
               for v in out["sources"].values())
    assert "declared" in out["sources"]["res://tests/unit/test_beta.gd"]
    assert CSV_REL not in lsel.compute_instrument_targets(root, [CSV_REL])
    assert map_facts.features_disk_sha256(Path(root))  # 夹具 Gherkin 目录只读正常
