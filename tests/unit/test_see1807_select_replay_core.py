"""SEE-1807 B05b：`ledger_replay`（§SPEC-010 回放核心）秒级契约单测。

零真机、零子进程：直接测可执行项换算、覆盖提取、路径守卫、P15 建账委托、防假绿与漏选逐项披露。
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_replay as lr
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_error_types import MapContractError

from tests.support import ledger_seed as seed


def test_validate_isolated_path_accepts_tmp_without_git_and_rejects_bad(tmp_path):
    made = Path(tempfile.mkdtemp(prefix="see1807_rp_ok_", dir="/tmp"))
    try:
        (made / "project.godot").write_text("config_version=5\n", encoding="utf-8")
        assert lr.validate_isolated_project_root(str(made) + "/") == made.resolve()
    finally:
        shutil.rmtree(made, ignore_errors=True)

    with pytest.raises(ValueError, match="inside /tmp"):
        lr.validate_isolated_project_root("/var/tmp/see1807_non_tmp_probe_dir")
    with pytest.raises(ValueError, match="inside /tmp"):
        lr.validate_isolated_project_root("/opt/see1807_external_kol_source")
    with pytest.raises(ValueError, match="project_root is empty"):
        lr.validate_isolated_project_root("")


def test_validate_isolated_path_rejects_git_symlink_escape_and_missing_project(tmp_path):
    d_git = Path(tempfile.mkdtemp(prefix="see1807_rp_git_", dir="/tmp"))
    try:
        (d_git / "project.godot").write_text("x", encoding="utf-8")
        (d_git / ".git").mkdir()
        with pytest.raises(ValueError, match=".git"):
            lr.validate_isolated_project_root(str(d_git))
    finally:
        shutil.rmtree(d_git, ignore_errors=True)

    # /tmp 下符号链接逃逸到非 /tmp 目标 → resolve 后被拒绝
    link = Path(tempfile.mkdtemp(prefix="see1807_rp_ln_", dir="/tmp")) / "ln"
    try:
        link.symlink_to("/var/tmp", target_is_directory=True)
        with pytest.raises(ValueError, match="inside /tmp"):
            lr.validate_isolated_project_root(str(link))
    finally:
        shutil.rmtree(link.parent, ignore_errors=True)

    d_empty = Path(tempfile.mkdtemp(prefix="see1807_rp_emp_", dir="/tmp"))
    try:
        with pytest.raises(ValueError, match="project.godot"):
            lr.validate_isolated_project_root(str(d_empty))
    finally:
        shutil.rmtree(d_empty, ignore_errors=True)


def test_record_executable_item_conversion_rules():
    assert lr.record_executable_item({"identity": "res://tests/a.gd::test_x", "script": "res://tests/a.gd", "lane": "test"}) == "res://tests/a.gd"
    assert lr.record_executable_item({"identity": "res://tests/a.gd::test_x", "lane": "test"}) == "res://tests/a.gd"
    assert lr.record_executable_item({"identity": "res://tests/a.gd", "script": "res://tests/a.gd", "lane": "script"}) == "res://tests/a.gd"
    assert lr.record_executable_item({"identity": "gherkin://feature/demo::t1", "arm": "gherkin", "feature_path": "addons/gqt_gherkin/features/demo.feature"}) == "res://addons/gqt_gherkin/features/demo.feature"
    assert lr.record_executable_item({"identity": "gherkin://feature/demo", "script": "res://x.feature"}) == "res://x.feature"
    assert lr.record_executable_item({"identity": "gherkin://feature/demo", "arm": "gherkin"}) is None


def test_collect_covered_items_non_empty_lines_and_prod_filter():
    recs = [
        {"identity": "res://tests/a.gd::t1", "script": "res://tests/a.gd", "lane": "test",
         "lines": {"prod.gd": [2], "empty.gd": [], "helper.gd": [3]}},
        {"identity": "res://tests/b.gd::t1", "script": "res://tests/b.gd", "lane": "test",
         "lines": {"prod.gd": [4]}},
        {"identity": "gherkin://feature/f1::s", "arm": "gherkin", "feature_path": "f/f1.feature",
         "lines": {"prod.gd": [5]}},
    ]
    out = lr.collect_covered_items(recs, ["prod.gd", "empty.gd"])
    assert set(out) == {"prod.gd"}
    assert set(out["prod.gd"]) == {"res://tests/a.gd", "res://tests/b.gd",
                                   "res://f/f1.feature"}
    assert out["prod.gd"]["res://tests/a.gd"] == ["res://tests/a.gd::t1"]


def _seed_full(tmp_path, monkeypatch):
    seed.install_fake_env(monkeypatch)
    proj = seed.make_project(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_b"])}, features=())
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    ls.put_records(root, [rec])
    return proj, root, rec


def test_replay_no_heads_builds_via_build_fn_and_marks_built(tmp_path, monkeypatch):
    proj, root, rec = _seed_full(tmp_path, monkeypatch)
    ls.merge_heads(root, {"meta": {"x": None}})
    # 清空 heads 模拟无账本
    (Path(root) / ".qa-cache" / "ledger-v1" / "heads.json").unlink()
    build_calls = []

    def _fake_build(r, timeout_s):
        build_calls.append((r, timeout_s))
        ls.put_records(root, [rec])
        return {"fresh": True, "already_fresh": False,
                "executor": {"channel": "full_measurement"},
                "selected_scripts": ["res://tests/unit/test_a.gd"],
                "instrumented_files": ["prod.gd"]}

    report, rc = lr.run_select_replay(
        root, build_fn=_fake_build, timeout_s=1234,
        selection_fn=lambda r, files: {"scripts": ["res://tests/unit/test_a.gd"]})
    assert rc == 0 and report["ok"] is True and report["built_ledger"] is True
    assert report["script"] == "see1794_select_replay"
    assert build_calls == [(root, 1234)]
    assert report["stats"]["covered_prod_files_count"] == 1
    assert report["stats"]["files_failed"] == 0
    assert report["failures"] == []
    assert "select_tests" in report["conversion_rule"]


def test_replay_misses_listed_per_item_and_rc1(tmp_path, monkeypatch):
    proj, root, rec = _seed_full(tmp_path, monkeypatch)
    # 第二条也覆盖 prod.gd 的脚本，但假选测漏掉它 → 精确报漏
    rec_b = seed.make_rec(root, "res://tests/unit/test_b.gd::test_b",
                          "res://tests/unit/test_b.gd", {"prod.gd": [3]})
    ls.put_records(root, [rec_b])
    report, rc = lr.run_select_replay(
        root, selection_fn=lambda r, files: {"scripts": ["res://tests/unit/test_a.gd"]})
    assert rc == 1 and report["ok"] is False and report["built_ledger"] is False
    assert report["failure_reason"] == "files_with_missing_expected_items"
    assert report["stats"]["files_failed"] == 1 and report["stats"]["missing_items_total"] == 1
    f0 = report["failures"][0]
    assert f0["file"] == "prod.gd"
    assert f0["missing_items"] == ["res://tests/unit/test_b.gd"]
    assert f0["missing_identities_by_item"] == {
        "res://tests/unit/test_b.gd": ["res://tests/unit/test_b.gd::test_b"]}


def test_replay_anti_false_green_on_empty_or_zero_covered(tmp_path, monkeypatch):
    proj, root, rec = _seed_full(tmp_path, monkeypatch)
    # 有指针记录但 lines 全空 → 有覆盖生产文件数为 0 → rc=1
    empty_rec = seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_a.gd", {})
    ls.put_records(root, [empty_rec])
    r1, rc1 = lr.run_select_replay(root, selection_fn=lambda r, f: {"scripts": []})
    assert rc1 == 1 and r1["failure_reason"] == "no_covered_production_files"

    # 无任何记录 → rc=1
    (Path(root) / ".qa-cache" / "ledger-v1" / "heads.json").unlink()
    (Path(root) / ".qa-cache" / "ledger-v1" / "heads.json").write_text(
        '{"schema_version": "gqt-ledger-heads/1", "method_heads": {}, "script_heads": {}, "meta": {}}',
        encoding="utf-8")
    r2, rc2 = lr.run_select_replay(root)
    assert rc2 == 1 and r2["failure_reason"] == "empty_ledger_records"


def test_replay_replay_only_without_heads_and_build_failure(tmp_path, monkeypatch):
    proj = seed.make_project(tmp_path, name="bare", features=(), files={
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    r1, rc1 = lr.run_select_replay(root, build_if_missing=False)
    assert rc1 == 1 and r1["failure_reason"] == "no_ledger_heads_and_replay_only"

    def _bad_build(r, timeout_s):
        err = MapContractError("boom stale")
        err.mismatches = [{"identity": "x", "kind": "input"}]
        raise err

    r2, rc2 = lr.run_select_replay(root, build_fn=_bad_build)
    assert rc2 == 1 and r2["built_ledger"] is False
    assert r2["failure_reason"].startswith("ledger_build_failed:MapContractError")
    assert r2["error"]["mismatches"] == [{"identity": "x", "kind": "input"}]


def test_build_only_mode_fresh_and_stale_cases(tmp_path, monkeypatch):
    proj, root, rec = _seed_full(tmp_path, monkeypatch)
    # 手工 heads 非 fresh 场景由 freshness_fn 注入控制
    r_fresh, rc_fresh = lr.run_select_replay(
        root, build_if_missing=False, replay=False,
        freshness_fn=lambda r: {"present": True, "fresh": True})
    assert rc_fresh == 0 and r_fresh["mode"] == "build_only" and r_fresh["ok"] is True

    r_stale, rc_stale = lr.run_select_replay(
        root, build_if_missing=False, replay=False,
        freshness_fn=lambda r: {"present": True, "fresh": False, "mismatches": [1]})
    assert rc_stale == 1 and r_stale["failure_reason"] == "build_only_not_fresh"
