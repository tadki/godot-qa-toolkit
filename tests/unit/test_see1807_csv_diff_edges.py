"""SEE-1807 CSV 纯原语与 `csv_reads` 存储边界（§SPEC-006 补充目标）。

覆盖 KOL `parse_line` 引号/`""` 转义/空白剥离、CRLF 与空行、快照 diff 与模式字段、
双命名连续大写、剥注释 token 边界防子串误配、搜索词窄/全范围、存储 schema 与合并、
flock 短锁竞争/非竞争 IO 错误、坏 schema fail-loud、`tests_reading_csv` 行过滤。
全部公开函数、≤16 条、零参数化、零 skip/xfail。
"""

from __future__ import annotations

import fcntl
import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lc
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.map_errors import MapContractError, MapLockWaitTimeoutError

from tests.support import ledger_seed as seed


def test_parse_line_kol_quote_escape_and_strip_rules():
    assert lc.parse_line("key,value,note") == ["key", "value", "note"]
    assert lc.parse_line('a,"b,c",d') == ["a", "b,c", "d"]
    assert lc.parse_line('a,"say ""hi""",d') == ["a", 'say "hi"', "d"]
    assert lc.parse_line(' a , " b " , c ') == ["a", "b", "c"]
    assert lc.parse_line("") == [""]
    # KOL parse_line 对未闭合引号在循环结束后仍 strip 并 append
    assert lc.parse_line('a,"unterminated') == ["a", "unterminated"]


def test_parse_csv_text_crlf_blank_lines_and_snapshot_serializable():
    text = "id,Val\r\n1, 10 \r\n\r\n2,20\r\n   \r\n3,30"
    t = lc.parse_csv_text(text)
    assert t["headers"] == ["id", "Val"]
    assert t["rows"] == [["1", "10"], ["2", "20"], ["3", "30"]]
    assert t["row_count"] == 3
    assert lc.parse_csv_text("")["headers"] == []
    snap = lc.csv_snapshot_of(t)
    assert snap["header"] == ["id", "Val"] and snap["row_keys"] == ["1", "2", "3"]
    assert snap["row_count"] == 3 and snap["rows"][1] == ["2", "20"]
    assert set(snap["row_sigs"]) == {"1", "2", "3"}
    json.dumps(snap)


def test_diff_csv_legal_value_mode_and_fields():
    old = "k,UnlockCost,note\na,1,keep text\nb,2,other text\n"
    new = "k,UnlockCost,note\na,3,keep text\nb,2,other text\n"
    d = lc.diff_csv(old, new)
    assert d["mode"] == "value" and d["is_legal_value_change"] is True
    assert d["header_changed"] is False and d["row_count_changed"] is False
    assert d["row_keys_changed"] is False and d["structure_broken"] is False
    assert d["added_keys"] == [] and d["removed_keys"] == []
    assert len(d["changed_rows"]) == 1
    assert d["changed_rows"][0]["row_key"] == "a"
    assert d["changed_rows"][0]["changed_cols"] == ["UnlockCost"]
    # 无格变化（完全相同）保守不走 value 窄搜
    assert lc.diff_csv(old, old)["mode"] == "full"


def test_pascal_snake_consecutive_capitals_and_variants():
    assert lc.pascal_to_snake("UnlockCost") == "unlock_cost"
    assert lc.pascal_to_snake("URLValue") == "url_value"
    assert lc.pascal_to_snake("DTUnlockCost") == "dt_unlock_cost"
    assert lc.pascal_to_snake("HP") == "hp"
    assert lc.pascal_to_snake("unlock_cost") == "unlock_cost"
    assert lc.snake_to_pascal("unlock_cost") == "UnlockCost"
    assert "UnlockCost" in lc.column_name_variants("UnlockCost")
    assert "unlock_cost" in lc.column_name_variants("UnlockCost")
    assert "UnlockCost" in lc.column_name_variants("unlock_cost")


def test_code_matches_terms_strips_comments_and_token_boundaries():
    code = 'extends Node\n# UnlockCost and row_alpha and 1 in comment\nvar a = "row_alpha"\n'
    assert lc.code_matches_terms(code, ["row_alpha"]) is True
    assert lc.code_matches_terms(code, ["UnlockCost"]) is False
    assert lc.code_matches_terms('const X = UnlockCostExtra\n', ["UnlockCost"]) is False
    assert lc.code_matches_terms('var x = MyUnlockCost\n', ["UnlockCost"]) is False
    assert lc.code_matches_terms('var x = 10\n', ["1"]) is False
    assert lc.code_matches_terms('var x = 1.5\n', ["1"]) is False
    assert lc.code_matches_terms('var x = v1\n', ["1"]) is False
    assert lc.code_matches_terms('var x = "1"\n', ["1"]) is True
    assert lc.code_matches_terms("var x = 1\n", ["1"]) is True
    assert lc.code_matches_terms('var x = "1"\n', []) is False


def test_search_terms_value_narrow_and_full_broad():
    old = "k,UnlockCost,value\nrow_a,1,10\nrow_b,2,20\n"
    narrow = lc.diff_csv(old, old.replace("row_a,1,10", "row_a,1,15"))
    nt = lc.search_terms_for_diff(narrow)
    assert nt["mode"] == "value"
    assert "row_a" in nt["terms"] and "row_b" not in nt["terms"]
    assert "UnlockCost" in nt["terms"] or "value" in nt["terms"]
    wide = lc.diff_csv(old, old.replace("row_a,1,10", "row_a,-x,15"))
    wt = lc.search_terms_for_diff(wide)
    assert wt["mode"] == "full"
    assert {"row_a", "row_b"} <= set(wt["terms"])
    assert "UnlockCost" in wt["terms"] and "unlock_cost" in wt["terms"]


def test_diff_snapshot_works_without_old_csv_file(tmp_path):
    old = "k,v\na,1\nb,2\n"
    p = Path(tmp_path) / "t.csv"
    p.write_text(old, encoding="utf-8")
    snap = lc.csv_snapshot_of(lc.parse_csv_text(old))
    p.unlink()  # 原文件删除后仍可仅凭快照 diff
    d = lc.diff_snapshot(snap, "k,v\na,5\nb,2\n")
    assert d["mode"] == "value" and d["changed_rows"][0]["row_key"] == "a"


def test_csv_reads_default_schema_and_merge_roundtrip(tmp_path):
    root = str(tmp_path)
    empty = lc.load_csv_reads(root)
    assert empty == {"schema_version": "gqt-ledger-csv-reads/1",
                     "by_script": {}, "tables": {}}
    csv_rel = "data/a.csv"
    seed_text = "k,v\nr1,1\n"
    p = Path(tmp_path) / csv_rel
    p.parent.mkdir(parents=True)
    p.write_text(seed_text, encoding="utf-8")
    merged = lc.merge_csv_reads(root, [{
        "identity": "res://tests/test_a.gd::test_a",
        "script": "res://tests/test_a.gd", "test": "test_a",
        "table": csv_rel, "line": 2, "row_key": "r1"}])
    assert merged["schema_version"] == "gqt-ledger-csv-reads/1"
    assert "tests/test_a.gd" in merged["by_script"]
    entry = merged["by_script"]["tests/test_a.gd"][csv_rel]
    assert entry["rows"] == [2] and entry["row_keys"] == ["r1"]
    assert entry["csv_sha256"] and entry["header"] == ["k", "v"]
    assert csv_rel in merged["tables"] and merged["tables"][csv_rel]["sha256"]
    on_disk = json.loads(lc.csv_reads_path(root).read_text(encoding="utf-8"))
    assert on_disk == merged == lc.load_csv_reads(root)


def test_merge_csv_reads_per_script_merge_isolation_and_replace(tmp_path):
    root = str(tmp_path)
    for name in ("a.csv", "b.csv"):
        (Path(root) / "data").mkdir(exist_ok=True)
        (Path(root) / "data" / name).write_text("k,v\nr1,1\n", encoding="utf-8")
    lc.merge_csv_reads(root, [
        {"script": "tests/test_a.gd", "table": "data/a.csv", "line": 2, "row_key": "r1"}])
    lc.merge_csv_reads(root, [
        {"script": "res://tests/test_b.gd", "table": "data/a.csv", "line": 2, "row_key": "r1"},
        {"script": "res://tests/test_b.gd", "table": "data/b.csv", "line": 2, "row_key": "r1"}])
    mid = lc.load_csv_reads(root)
    assert set(mid["by_script"]) == {"tests/test_a.gd", "tests/test_b.gd"}
    # test_a 重跑后只读 b.csv：replace_scripts 更新该 script 的条目，test_b 保留
    out = lc.merge_csv_reads(root, [
        {"script": "tests/test_a.gd", "table": "data/b.csv", "line": 2, "row_key": "r1"}
    ], replace_scripts=["tests/test_a.gd"])
    assert set(out["by_script"]["tests/test_a.gd"]) == {"data/b.csv"}
    assert set(out["by_script"]["tests/test_b.gd"]) == {"data/a.csv", "data/b.csv"}
    # replace_scripts 中本批无记录的脚本其读表项被清空
    out2 = lc.merge_csv_reads(root, [], replace_scripts=["tests/test_a.gd"])
    assert "tests/test_a.gd" not in out2["by_script"]


def test_csv_reads_lock_contention_timeout_and_non_contention_io(tmp_path, monkeypatch):
    root = str(tmp_path)

    def _always_contend(fd, op):
        raise OSError(11, "EAGAIN simulated")

    with monkeypatch.context() as m:
        m.setattr(fcntl, "flock", _always_contend)
        with pytest.raises(MapLockWaitTimeoutError):
            lc.merge_csv_reads(root, [], timeout_s=0.05)

    def _io_err(fd, op):
        raise OSError(5, "EIO simulated")

    with monkeypatch.context() as m:
        m.setattr(fcntl, "flock", _io_err)
        with pytest.raises(OSError) as ei:
            lc.merge_csv_reads(root, [], timeout_s=5.0)
        assert not isinstance(ei.value, MapLockWaitTimeoutError)
        assert ei.value.errno == 5

    # 锁恢复后正常原子写成功（正对照）
    lc.merge_csv_reads(root, [{"script": "s.gd", "table": "x.csv", "line": 2,
                               "row_key": "k"}])
    assert "s.gd" in lc.load_csv_reads(root)["by_script"]


def test_load_csv_reads_rejects_bad_json_and_bad_schema(tmp_path):
    p = lc.csv_reads_path(str(tmp_path))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{bad json", encoding="utf-8")
    with pytest.raises(MapContractError):
        lc.load_csv_reads(str(tmp_path))
    p.write_text(json.dumps({"schema_version": "wrong/9",
                             "by_script": {}, "tables": {}}), encoding="utf-8")
    with pytest.raises(MapContractError):
        lc.load_csv_reads(str(tmp_path))


def test_tests_reading_csv_filters_by_table_and_row_keys(tmp_path):
    root = str(tmp_path)
    entries = [
        {"script": "tests/test_a.gd", "table": "data/a.csv", "line": 2, "row_key": "r1"},
        {"script": "tests/test_a.gd", "table": "data/a.csv", "line": 3, "row_key": "r2"},
        {"script": "res://tests/test_b.gd", "table": "data/a.csv", "line": 2, "row_key": "r3"},
        {"script": "tests/test_c.gd", "table": "data/b.csv", "line": 2, "row_key": "r1"},
    ]
    lc.merge_csv_reads(root, entries)
    assert lc.tests_reading_csv(root, "data/a.csv") == {
        "res://tests/test_a.gd", "res://tests/test_b.gd"}
    assert lc.tests_reading_csv(root, "res://data/a.csv") == {
        "res://tests/test_a.gd", "res://tests/test_b.gd"}
    assert lc.tests_reading_csv(root, "data/a.csv", row_keys=["r2"]) == {
        "res://tests/test_a.gd"}
    assert lc.tests_reading_csv(root, "data/a.csv", row_keys=[]) == set()
    assert lc.tests_reading_csv(root, "data/b.csv") == {"res://tests/test_c.gd"}


def test_diff_row_reorder_same_keys_flags_distinct():
    old = "k,v\na,1\nb,2\n"
    new = "k,v\nb,2\na,1\n"
    d = lc.diff_csv(old, new)
    assert d["header_changed"] is False and d["row_count_changed"] is False
    assert d["row_keys_changed"] is False and d["added_keys"] == [] and d["removed_keys"] == []
    assert d["changed_rows"] == []


def test_merge_csv_reads_explicit_tables_and_code_files_search(tmp_path):
    root = str(tmp_path)
    snap = lc.csv_snapshot_of(lc.parse_csv_text("k,UnlockCost\nx,1\n"))
    out = lc.merge_csv_reads(root, [], tables={"data/explicit.csv": snap})
    assert "data/explicit.csv" in out["tables"]
    # code_files_matching_terms 直接复用同一 token 规则找代码 .gd 且跳过 .qa-cache
    (Path(root) / "src").mkdir(exist_ok=True)
    (Path(root) / "src" / "reader.gd").write_text(
        "extends Node\nvar x = \"needle_key\"\n", encoding="utf-8")
    (Path(root) / ".qa-cache").mkdir(exist_ok=True)
    (Path(root) / ".qa-cache" / "cached.gd").write_text(
        'var y = "needle_key"\n', encoding="utf-8")
    hits = lc.code_files_matching_terms(root, ["needle_key"])
    assert hits == ["src/reader.gd"]


def test_old_text_provider_cache_and_bad_entries_skip(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap import ledger_select as lsel
    from tests.support import ledger_seed as seed

    seed.install_fake_env(monkeypatch)
    csv_rel = "data/provider_t.csv"
    old = "k,v\nr1,10\n"
    proj = seed.make_project(tmp_path, files={
        csv_rel: old,
        "scripts/r1_reader.gd": 'extends Node\nfunc f(t):\n\treturn t.get("r1")\n',
        "tests/unit/test_r1.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_r1.gd::test_a",
                        "res://tests/unit/test_r1.gd", {"scripts/r1_reader.gd": [2]})
    seed.seed_ledger(proj, [rec])
    (proj / csv_rel).write_text("k,v\nr1,15\n", encoding="utf-8")

    calls = []

    def _provider(rel):
        calls.append(rel)
        return old if rel == csv_rel else None

    # 即使 CSV 未在 csv_reads.tables 登记，注入旧文本也走 value diff 且一次选测只读一次旧文本
    full = lsel.select_tests_for_changes(root, [csv_rel], old_text_provider=_provider)
    assert full["scripts"] == ["res://tests/unit/test_r1.gd"]
    assert calls == [csv_rel], calls

    # 非法/缺字段 entries 不报错不写入
    merged = lc.merge_csv_reads(root, [
        "not-a-dict", {"script": "", "table": "x.csv"},
        {"script": "tests/ok.gd", "table": ""},
        {"script": "tests/ok.gd", "table": csv_rel, "line": 2, "row_key": "r1"},
    ])
    assert set(merged["by_script"]) == {"tests/ok.gd"}


def test_csv_reads_mem_injection_unified_view_vs_disk(tmp_path, monkeypatch):
    # C-B04-1：内存 mem_doc 与磁盘 csv_reads.json 内容不同，读表记录轨与快照 diff
    # 必须同用传入的 mem_doc；不传 csv_reads 时仍读磁盘且磁盘文件不被改写。
    seed.install_fake_env(monkeypatch)
    csv_rel = "data/inj_view.csv"
    new_text = "key,value\nrow_alpha,10\nrow_beta,20\n"
    proj = seed.make_project(tmp_path, files={
        csv_rel: new_text,
        "tests/unit/test_disk_reader.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_mem_reader.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    disk_old = "key,value\nrow_alpha,99\nrow_beta,20\n"
    lc.merge_csv_reads(root, [{
        "script": "res://tests/unit/test_disk_reader.gd", "test": "test_a",
        "table": csv_rel, "line": 2, "row_key": "row_alpha"}],
        tables={csv_rel: lc.csv_snapshot_of(lc.parse_csv_text(disk_old))})

    mem_snap = lc.csv_snapshot_of(lc.parse_csv_text(new_text))
    mem_doc = {
        "schema_version": lc.CSV_READS_SCHEMA,
        "by_script": {"tests/unit/test_mem_reader.gd": {csv_rel: {
            "rows": [3], "row_keys": ["row_beta"], "csv_sha256": "memsha",
            "header": ["key", "value"]}}},
        "tables": {csv_rel: mem_snap},
    }

    assert lc.tests_reading_csv(root, csv_rel, csv_reads=mem_doc) == {
        "res://tests/unit/test_mem_reader.gd"}
    assert lc.tests_reading_csv(root, csv_rel) == {
        "res://tests/unit/test_disk_reader.gd"}

    seen_snaps = []
    real_diff_snapshot = lc.diff_snapshot

    def _spy_diff_snapshot(snap, text):
        seen_snaps.append(snap)
        return real_diff_snapshot(snap, text)

    monkeypatch.setattr(lc, "diff_snapshot", _spy_diff_snapshot)
    out_mem = lsel.select_tests_for_changes(root, [csv_rel], csv_reads=mem_doc)
    assert len(seen_snaps) == 1 and seen_snaps[0] is mem_snap
    assert out_mem["scripts"] == ["res://tests/unit/test_mem_reader.gd"]
    assert out_mem["sources"] == {"res://tests/unit/test_mem_reader.gd": ["record"]}

    seen_snaps.clear()
    out_disk = lsel.select_tests_for_changes(root, [csv_rel])
    assert out_disk["scripts"] == ["res://tests/unit/test_disk_reader.gd"]
    assert out_disk["sources"] == {"res://tests/unit/test_disk_reader.gd": ["record"]}
    assert seen_snaps and all(s is not mem_snap for s in seen_snaps)
    assert set(lc.load_csv_reads(root)["by_script"]) == {
        "tests/unit/test_disk_reader.gd"}
