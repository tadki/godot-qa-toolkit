"""SEE-1807 §SPEC-019 B03 递进补充：`select_tests` 四门统一薄委托单源。

`test_see1794_unified_ledger_api.py` 已满 18 条，按 C2/C5 把 B03 薄委托一致性与
`ledger_select` 单源 AST 断言放入本文件（≤18 条，零 skip/xfail，普通绝对 import，
五张按需表不加）。B07a 追加：`file_probe_coverage_batch` 批量查询契约
（等价包键、复用装载、无账本空包、P6 过期披露）。
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read as mr

from tests.support import ledger_seed as seed

FACADES = (le.select_tests, lq.select_tests, mr.select_tests, mc.select_tests)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    seed.install_fake_env(monkeypatch)


def _mixed_proj(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "other.gd": seed.node_src(),
        "h.gd": seed.node_src(),  # 顶层非测试辅助（scope 内生产或非生产按 classify 判定）
        "tests/unit/h_test.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"], preloads=["prod.gd"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_b"], preloads=["prod.gd"]),
    }, features=("demo",))
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    ls_save_decl(root)
    return root


def ls_save_decl(root):
    ls.save_decl_deps(root, {"res://tests/unit/test_b.gd": ["prod.gd"]})


def test_all_four_select_tests_entries_deep_equal_mixed_changes(tmp_path):
    root = _mixed_proj(tmp_path)
    scenarios = [
        ["prod.gd"],
        ["tests/unit/h_test.gd"],
        ["addons/gqt_gherkin/features/demo.feature"],
        ["prod.gd", "data_unknown.txt"],
        [],
        None,
    ]
    for changed in scenarios:
        vals = [fn(root, changed) for fn in FACADES]
        assert vals[0] == vals[1] == vals[2] == vals[3], changed
        assert set(vals[0]) == {"scripts", "expired_unfilled", "sources"}
        assert set(vals[0]["sources"]) == set(vals[0]["scripts"])
        assert all(set(s) <= {"record", "declared", "static"}
                   for s in vals[0]["sources"].values())


def test_all_four_select_tests_runtime_patch_seam_on_ledger_select(tmp_path, monkeypatch):
    root = _mixed_proj(tmp_path)
    sentinel = {"scripts": ["res://stub.gd"], "expired_unfilled": [], "sources": {}}
    for fn in FACADES:
        hits = []

        def _fake(*a, **kw):
            hits.append((a, kw))
            return sentinel

        with monkeypatch.context() as m:
            m.setattr(lsel, "select_tests", _fake)
            got = fn(root, ["prod.gd"])
        assert got is sentinel
        assert len(hits) == 1


def test_four_facade_select_tests_ast_thin_and_query_has_no_body():
    for fn in FACADES:
        ftree = ast.parse(inspect.getsource(fn))
        assert not any(isinstance(n, (ast.For, ast.While, ast.If, ast.AsyncFor))
                       for n in ast.walk(ftree))
        returns = [n for n in ast.walk(ftree) if isinstance(n, ast.Return)]
        assert len(returns) == 1
    qtree = ast.parse(inspect.getsource(lq))
    qnames = {n.name for n in ast.walk(qtree) if isinstance(n, ast.FunctionDef)}
    assert "_record_scan" not in qnames and "_static_scan" not in qnames
    assert "_declared_scan" not in qnames
    for node in ast.walk(qtree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "map_fresh" not in node.module and "map_source" not in node.module


def test_ledger_select_single_source_import_and_def_boundary():
    src = inspect.getsource(lsel)
    tree = ast.parse(src)
    banned = ("ledger_query", "map_contract", "map_read", "map_status",
              "map_fresh", "map_decision", "ledger_projection", "verdict_source")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not any(b in mod for b in banned), mod
            for a in node.names:
                assert a.name not in banned and not a.name.startswith("_")
        elif isinstance(node, ast.Import):
            for a in node.names:
                assert not any(b in a.name for b in banned)
    defs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
            and n.name == "select_tests_for_changes"]
    assert len(defs) == 1
    assert not any(isinstance(n, ast.Attribute) and n.attr.startswith("_")
                   and not n.attr.startswith("__") for n in ast.walk(tree))


def test_compute_instrument_targets_reuses_selection_without_recompute(monkeypatch, tmp_path):
    root = _mixed_proj(tmp_path)
    pre = lsel.select_tests_for_changes(root, ["prod.gd", "tests/unit/h_test.gd"])
    assert pre["instrument_targets"] == ["prod.gd"]

    def _must_not_run(*a, **kw):
        raise AssertionError("selection 已给定时不得重算 select_tests_for_changes")

    with monkeypatch.context() as m:
        m.setattr(lsel, "select_tests_for_changes", _must_not_run)
        assert lsel.compute_instrument_targets(
            root, ["prod.gd"], selection=pre) == ["prod.gd"]


def test_classify_change_public_labels_cover_tracks(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/helper_u.gd": seed.node_src(),
        "tests/unit/test_u.gd": seed.gut_src(["test_a"]),
        "scenes/u.tscn": seed.tscn_src(["prod.gd"]),
        "data.csv": "k,v\na,1\n",
    }, features=("u",))
    root = str(proj)
    seed.seed_ledger(proj, [])
    labels = {
        lsel.classify_change(root, "prod.gd"),
        lsel.classify_change(root, "tests/unit/helper_u.gd"),
        lsel.classify_change(root, "tests/unit/test_u.gd"),
        lsel.classify_change(root, "scenes/u.tscn"),
        lsel.classify_change(root, "data.csv"),
        lsel.classify_change(root, "addons/gqt_gherkin/features/u.feature"),
        lsel.classify_change(root, "project.godot"),
    }
    assert len(labels) == 7, labels


def test_gherkin_harness_change_only_touches_gherkin_arm(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "addons/gqt_gherkin/adapter_x.gd": seed.node_src(),
    }, features=("demo",))
    root = str(proj)
    f_rel = "addons/gqt_gherkin/features/demo.feature"
    gh = seed.make_rec(root, "gherkin://feature/demo::s0", "res://" + f_rel,
                       {"prod.gd": [2]}, arm="gherkin",
                       feature_key="demo", feature_path=f_rel)
    seed.seed_ledger(proj, [gh])
    out = le.select_tests(root, ["addons/gqt_gherkin/adapter_x.gd"])
    assert out["scripts"] == ["res://" + f_rel]
    assert "res://tests/unit/test_a.gd" not in out["scripts"]


def test_sources_never_leak_non_vocab_labels_across_tracks(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "new_p.gd": seed.node_src(),
        "tests/unit/hh.gd": seed.node_src(),
        "tests/unit/test_s.gd": seed.gut_src(["test_a"], preloads=["prod.gd"]),
        "scenes/sc.tscn": seed.tscn_src(["prod.gd"]),
    }, features=("demo",))
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_s.gd::test_a",
                        "res://tests/unit/test_s.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    out = le.select_tests(root, ["prod.gd", "tests/unit/hh.gd", "scenes/sc.tscn"])
    for v in out["sources"].values():
        assert v and set(v) <= {"record", "declared", "static"}


def test_global_config_track_selects_env_drifted_records(tmp_path, monkeypatch):
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.digest import sha256_file
    from pathlib import Path

    def _env_with_cfg(root, arm, lane):
        base = seed.fake_env_subkeys(root, arm, lane)
        cfg = Path(root) / ".gutconfig.json"
        base["gut_full"] = {**base.get("gut_full", {}),
                            "cfg_file_sha": sha256_file(cfg)}
        return base

    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    with monkeypatch.context() as m:
        m.setattr(toolchain_face, "env_subkeys", _env_with_cfg)
        rec = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                            "res://tests/unit/test_a.gd", {"prod.gd": [2]})
        seed.seed_ledger(proj, [rec])
        assert le.select_tests(root, [".gutconfig.json"])["scripts"] == []
        (proj / ".gutconfig.json").write_text(
            '{"dirs": ["res://tests/"], "include_subdirs": true, "prefix": "test2_"}',
            encoding="utf-8")
        out = le.select_tests(root, [".gutconfig.json"])
    assert out["scripts"] == ["res://tests/unit/test_a.gd"]
    assert "record" in out["sources"]["res://tests/unit/test_a.gd"]


def test_other_resource_track_kept_and_csv_interim_replaced_by_d17(tmp_path):
    # B04 适配（B03 自有补充测试）：原断言 CSV 走 B03 过渡 `input_files` 保底，
    # B04 按派单替换为 D17 读表记录/名字/路径三轨——验证过渡泄漏消失 + 读表轨正向命中。
    from godot_qa_toolkit.attrmap import ledger_csv as lc
    p_csv = seed.make_project(tmp_path, "pcsv", files={
        "data_table.csv": "k,v\na,1\n",
        "tests/unit/test_csv_u.gd": seed.gut_src(["test_a"]),
    }, features=())
    rc = str(p_csv)
    r_csv = seed.make_rec(rc, "res://tests/unit/test_csv_u.gd::test_a",
                          "res://tests/unit/test_csv_u.gd",
                          {"data_table.csv": [1]})
    seed.seed_ledger(p_csv, [r_csv])
    assert lsel.classify_change(rc, "data_table.csv") == "csv"
    assert le.select_tests(rc, ["data_table.csv"])["scripts"] == []
    lc.merge_csv_reads(rc, [{
        "identity": "res://tests/unit/test_csv_u.gd::test_a",
        "script": "res://tests/unit/test_csv_u.gd", "test": "test_a",
        "table": "data_table.csv", "line": 2, "row_key": "a"}])
    assert le.select_tests(rc, ["data_table.csv"])["scripts"] == [
        "res://tests/unit/test_csv_u.gd"]

    p_txt = seed.make_project(tmp_path, "ptxt", files={
        "note_resource.txt": "hello\n",
        "tests/unit/test_res_u.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_other_u.gd": seed.gut_src(["test_a"]),
    }, features=())
    rt = str(p_txt)
    r_txt = seed.make_rec(rt, "res://tests/unit/test_res_u.gd::test_a",
                          "res://tests/unit/test_res_u.gd",
                          {"note_resource.txt": [1]})
    r_oth = seed.make_rec(rt, "res://tests/unit/test_other_u.gd::test_a",
                          "res://tests/unit/test_other_u.gd", {})
    seed.seed_ledger(p_txt, [r_txt, r_oth])
    assert lsel.classify_change(rt, "note_resource.txt") == "other"
    assert le.select_tests(rt, ["note_resource.txt"])["scripts"] == [
        "res://tests/unit/test_res_u.gd"]


def _batch_proj(tmp_path):
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "other.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_b"]),
    }, features=("demo",))
    root = str(proj)
    ra = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                       "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    rb = seed.make_rec(root, "res://tests/unit/test_b.gd::test_b",
                       "res://tests/unit/test_b.gd", {"other.gd": [2]})
    rg = seed.make_rec(root, "gherkin://feature/demo::s0",
                       "res://addons/gqt_gherkin/features/demo.feature",
                       {"prod.gd": [3]}, arm="gherkin", verdict="green",
                       feature_key="demo",
                       feature_path="addons/gqt_gherkin/features/demo.feature")
    seed.seed_ledger(proj, [ra, rb, rg])
    return root


def test_file_probe_coverage_batch_matches_single_file_packs(tmp_path):
    root = _batch_proj(tmp_path)
    rels = ["prod.gd", "other.gd"]
    packs = le.file_probe_coverage_batch(root, rels)
    assert sorted(packs) == sorted(rels)
    for rel in rels:
        single = le.file_probe_coverage(root, rel)
        base = {k: packs[rel][k] for k in single}
        assert base == single, rel
    assert packs["prod.gd"]["covered_lines"] == [2]
    assert packs["prod.gd"]["target_sha256"] != ""
    assert packs["other.gd"]["gherkin_lines"] == []
    gh = le.gherkin_face_for(root, "prod.gd")
    assert gh is not None and packs["prod.gd"]["gherkin_lines"] == gh["lines"]
    assert packs["prod.gd"]["gherkin_lines"] == [3]


def test_file_probe_coverage_batch_reuses_loaded_heads_and_records(tmp_path):
    root = _batch_proj(tmp_path)
    heads = ls.read_heads(root)
    records = ls.current_records(root)
    via_args = le.file_probe_coverage_batch(root, ["prod.gd"], heads=heads,
                                            records=records)
    plain = le.file_probe_coverage_batch(root, ["prod.gd"])
    assert via_args == plain


def test_file_probe_coverage_batch_no_ledger_all_empty(tmp_path):
    proj = seed.make_project(tmp_path, "nol", files={"prod.gd": seed.node_src()},
                             features=())
    root = str(proj)
    packs = le.file_probe_coverage_batch(root, ["prod.gd"])
    pack = packs["prod.gd"]
    assert pack["covered_lines"] == [] and pack["stale"] is True
    assert pack["execution"]["arms_valid"] is False
    assert pack["gherkin_lines"] == [] and pack["target_sha256"] != ""


def test_file_probe_coverage_batch_rejects_outside_rel(tmp_path):
    root = _batch_proj(tmp_path)
    with pytest.raises(ValueError):
        le.file_probe_coverage_batch(root, [str(tmp_path / "outside.gd")])


def test_file_probe_coverage_batch_stale_disclosure_p6(tmp_path):
    root = _batch_proj(tmp_path)
    (Path(root) / "prod.gd").write_text(
        seed.node_src(extra="\n# dirty\n"), encoding="utf-8")
    packs = le.file_probe_coverage_batch(root, ["prod.gd", "other.gd"])
    assert packs["prod.gd"]["stale"] is True
    assert "res://tests/unit/test_a.gd::test_a" in packs["prod.gd"]["expired_tests"]
    assert packs["prod.gd"]["covered_lines"] == []
    assert packs["other.gd"]["stale"] is False


def _three_entry_proj(tmp_path):
    """三入口单源判别共用账本：prod.gd 行 2/3 被 test_a 覆盖、行 4 可插桩
    未覆盖；tests/unit 与 other 目录各一脚本（跨目录不串染）。"""
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(extra="\nfunc h() -> void:\n\tpass\n"),
        "other.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/other/test_b.gd": seed.gut_src(["test_b"]),
    }, features=("demo",))
    root = str(proj)
    ra = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                       "res://tests/unit/test_a.gd",
                       {"prod.gd": [2, 3], "other.gd": [2]})
    rb = seed.make_rec(root, "res://tests/other/test_b.gd::test_b",
                       "res://tests/other/test_b.gd", {"prod.gd": [4]})
    seed.seed_ledger(proj, [ra, rb], instrumentable_lines={
        "prod.gd": [2, 3, 4], "other.gd": [2]})
    return root


def test_three_entries_covered_lines_equal_from_single_source(tmp_path):
    """B07b 单源判别：同一账本、同一 tests_glob 下 `measure coverage`
    （mapping）、`measure risk`（map_measure）、mutation 预筛（prefilter）
    三入口的 covered 行集逐行相等（单源 = ledger_query
    .select_face_covered_lines，全仓一处推导）。"""
    root = _three_entry_proj(tmp_path)
    from godot_qa_toolkit.coverage.mapping import project_file_coverage
    from godot_qa_toolkit.mutation.prefilter import resolve_coverage_for_prefilter
    from godot_qa_toolkit.risk.map_measure import map_scan_measure
    prod = str(Path(root) / "prod.gd")
    glob = "res://tests/unit/"
    m_cov = project_file_coverage(root, prod, glob)["covered_lines"]
    m_cov = set(m_cov) & {2, 3, 4}
    mm = map_scan_measure(root)
    r_cov = set(mm("prod.gd", "src", glob,
                   lane="core")["summary"]["hits_lines"])
    p_cov, p_inst, _reason, _source = resolve_coverage_for_prefilter(
        root, prod, glob, scripts=["res://tests/unit/test_a.gd"])
    assert m_cov == r_cov == set(p_cov) == {2, 3}, (
        m_cov, r_cov, p_cov)


def test_single_source_error_turns_all_three_red(tmp_path):
    """单源被改错 → 三入口同时变红（monkeypatch 纯推导层注入错行集；
    F3 后三入口共用实体 = ledger_query.select_face_covered_lines_from_pack
    ——单文件接口装载后同走此层，measure risk 吃预载包直调此层）。"""
    root = _three_entry_proj(tmp_path)
    from godot_qa_toolkit.attrmap import ledger_query as lq
    from godot_qa_toolkit.coverage.mapping import project_file_coverage
    from godot_qa_toolkit.mutation.prefilter import resolve_coverage_for_prefilter
    from godot_qa_toolkit.risk.map_measure import map_scan_measure
    prod = str(Path(root) / "prod.gd")
    glob = "res://tests/unit/"
    real = lq.select_face_covered_lines_from_pack

    def _wrong(*a, **k):
        out = dict(real(*a, **k))
        out["covered_lines"] = [99]
        return out

    with pytest.MonkeyPatch.context() as m:
        m.setattr(lq, "select_face_covered_lines_from_pack", _wrong)
        m_cov = set(project_file_coverage(root, prod, glob)["covered_lines"])
        mm = map_scan_measure(root)
        r_cov = set(mm("prod.gd", "src", glob,
                       lane="core")["summary"]["hits_lines"])
        p_cov, _inst, _reason, _source = resolve_coverage_for_prefilter(
            root, prod, glob, scripts=["res://tests/unit/test_a.gd"])
    assert m_cov == r_cov == set(p_cov) == {99}, (m_cov, r_cov, p_cov)
