"""SEE-1807 §SPEC-019（B01 批）：统一账本公开门面 `ledger_entry` 与
`ledger_query` 只读账本查询的契约测试（递进交付口径 C2）。

本批断言 B01+B02 已交付能力：门面签名/薄委托 AST/运行时补丁缝、`freshness_state`
薄委托 `ledger_gate.ledger_status_dict` 单源（`scope` 失配 kind 集合、无账本 `map_missing`）、
`line_to_features` 无 heads 纯账本空集不读旧图、只读账本查询 schema 与无账本/种子账本行为。
`map_status`/`map_read`/`map_contract`/`MapView` 切源（B08）、`ledger_select` 选测单源（B03）不在本批断言。

合成账本一律 `ledger_store`/`ledger_key` 公开接口预置（`tmp_path`），不生成也不读取
`attribution-map.json`，环境子键经 `toolchain_face.env_subkeys` 公开名打桩，零引擎。
全部只引用 src 公开函数/模块属性（E4a 零新增）。
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit import map_facts, toolchain_face
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_gate as lg
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.gutexec.parse import parse_failures_with_scripts
from godot_qa_toolkit.map_errors import BaselineSourceError, MapContractError

SCRIPT_A = "res://tests/unit/test_a.gd"
IDENT_A1 = "res://tests/unit/test_a.gd::test_a"
IDENT_A2 = "res://tests/unit/test_a.gd::test_b"
SCRIPT_C = "res://tests/other/test_c.gd"
IDENT_C = "res://tests/other/test_c.gd::test_c"
GH_IDENT = "gherkin://feature/demo::s0"

FRESH_KEYS = {
    "present", "fresh", "factors", "would_refresh", "scope", "reason",
    "last_cost", "mismatches", "stale_records", "missing", "targets",
}
LINE_KEYS = {
    "rel", "line", "tests", "features", "script_windows", "expired_tests",
    "expired_features", "expired_script_windows", "stale", "gherkin_stale",
    "details",
}
COVER_KEYS = {
    "rel", "covered_lines", "instrumentable_lines", "covered_count",
    "total_lines", "coverage_percent", "line_scripts", "test_rows",
    "script_rows", "face_dirs", "stale", "expired_tests", "execution",
}
VERDICT_KEYS = {
    "fresh", "mismatches", "red_entries", "identities", "reds",
    "scripts_by_name",
}
SNAP_KEYS = {"rc", "tail", "elapsed", "source", "red_names", "red_pairs"}

EXPECTED_SIGNATURES = {
    "freshness_state": (
        ["project_root", "files", "provider", "sha_cache"],
        {"files": None, "provider": None, "sha_cache": None},
        ["provider", "sha_cache"],
    ),
    "line_to_features": (["project_root", "rel", "line"], {}, []),
    "select_tests": (
        ["project_root", "changed_files", "include_declared",
         "include_static", "env_subkey_provider"],
        {"changed_files": None, "include_declared": True,
         "include_static": True, "env_subkey_provider": None},
        ["include_declared", "include_static", "env_subkey_provider"],
    ),
    "file_probe_coverage": (
        ["project_root", "rel", "tests_glob", "scripts"],
        {"tests_glob": None, "scripts": None},
        ["tests_glob", "scripts"],
    ),
    "file_probe_coverage_batch": (
        ["project_root", "rels", "tests_glob", "scripts", "heads", "records"],
        {"tests_glob": None, "scripts": None, "heads": None, "records": None},
        ["tests_glob", "scripts", "heads", "records"],
    ),
    "ledger_fingerprint": (
        ["project_root"], {}, []),
    "select_face_covered_lines": (
        ["project_root", "rel", "tests_glob", "scripts"],
        {"tests_glob": None, "scripts": None},
        ["tests_glob", "scripts"],
    ),
    "select_face_covered_lines_from_pack": (
        ["pack", "tests_glob", "scripts"],
        {"tests_glob": None, "scripts": None},
        ["tests_glob", "scripts"],
    ),
    "verdict_facts": (
        ["project_root", "tests_glob"], {"tests_glob": None}, ["tests_glob"]),
    "verdict_baseline_snapshots": (
        ["files", "project_root", "tests_glob", "select_mode"],
        {"tests_glob": None, "select_mode": "full"}, []),
    "record_query": (
        ["project_root", "identity", "file_rel"],
        {"identity": None, "file_rel": None}, ["file_rel"]),
    "file_identities_of": (["project_root"], {}, []),
    "target_selection_facts": (["project_root", "rel"], {}, []),
    "target_universe": (["project_root"], {}, []),
    "instrumentable_lines_of": (["project_root", "rel"], {}, []),
    "execution_evidence": (["project_root"], {}, []),
    "gherkin_face_for": (["project_root", "rel"], {}, []),
    "refresh_ledger": (
        ["project_root", "files", "timeout_s", "renew_budget_s",
         "shard_width", "gherkin_shards", "intolerant_config"],
        {"files": None, "timeout_s": None, "renew_budget_s": None,
         "shard_width": None, "gherkin_shards": None,
         "intolerant_config": None},
        ["shard_width", "gherkin_shards", "intolerant_config"],
    ),
    "select_and_renew": (
        ["project_root", "changed_files", "timeout_s", "renew_budget_s"],
        {"timeout_s": 600, "renew_budget_s": None},
        ["timeout_s", "renew_budget_s"],
    ),
}


def _fake_env(root, arm, lane):
    # D-013（Owner 裁决 D）：公共层不含工具代码摘要（夹具同批改钉）
    common = {"godot": {"path": "godot-stub", "version": "4.4", "sha256": "gs"},
              "gqt_version": "0-test", "autoloads": {}}
    if arm == "gherkin":
        return {"common": common, "gherkin": {
            "adapter_sha256": "a", "wiring_sha256": "w",
            "ops_version": "1", "excluded_feature_keys": []}}
    return {"common": common, "gut_full": {
        "gutconfig": {"dirs": ["res://tests/"], "include_subdirs": True,
                      "prefix": "test_", "excluded": []},
        "gut_plugin": {"version": "9.6", "sha256": "gut"}}}


@pytest.fixture
def stub_env(monkeypatch):
    monkeypatch.setattr(toolchain_face, "env_subkeys", _fake_env)
    monkeypatch.delenv("GQT_MEASUREMENT_ACCEPTANCE_DISABLED", raising=False)


def _project(tmp_path: Path, *, name: str = "proj") -> Path:
    proj = tmp_path / name
    proj.mkdir()
    (proj / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    (proj / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/"], "include_subdirs": True,
        "prefix": "test_"}), encoding="utf-8")
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\nfunc g() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "other.gd").write_text(
        "extends Node\nfunc h() -> void:\n\tpass\n", encoding="utf-8")
    for sub, fn, body in (
            ("unit", "test_a.gd",
             "extends GutTest\nfunc test_a() -> void:\n\tpass\n"
             "func test_b() -> void:\n\tpass\n"),
            ("other", "test_c.gd",
             "extends GutTest\nfunc test_c() -> void:\n\tpass\n")):
        d = proj / "tests" / sub
        d.mkdir(parents=True)
        (d / fn).write_text(body, encoding="utf-8")
    fdir = proj / "addons" / "gqt_gherkin" / "features"
    fdir.mkdir(parents=True)
    (fdir / "demo.feature").write_text(
        "Feature: demo\n  Scenario: s0\n", encoding="utf-8")
    return proj


def _rec(root: str, ident: str, script: str, lines: dict, *,
         lane: str = "test", arm: str = "gut_full", verdict: str = "green",
         classification=None, feature_key=None,
         feature_path=None) -> dict:
    return lk.make_record(
        root, lane=lane, arm=arm, identity=ident, script=script,
        lines=lines, verdict=verdict, classification=classification,
        feature_key=feature_key, feature_path=feature_path)


def _seed(proj: Path, *, extra_records=(), with_gherkin: bool = True,
          green_only: bool = False) -> str:
    root = str(proj)
    v1 = "green" if green_only else "red"
    cls1 = None if green_only else "pre_existing"
    recs = [
        _rec(root, IDENT_A1, SCRIPT_A, {"prod.gd": [2, 3]}, verdict=v1,
             classification=cls1),
        _rec(root, IDENT_A2, SCRIPT_A, {"prod.gd": [3], "other.gd": [2]}),
        _rec(root, IDENT_C, SCRIPT_C, {"other.gd": [2]}, verdict=v1),
        _rec(root, SCRIPT_A, SCRIPT_A, {"prod.gd": [3]}, lane="script"),
    ]
    if with_gherkin:
        recs.append(_rec(
            root, GH_IDENT, "res://addons/gqt_gherkin/features/demo.feature",
            {"prod.gd": [4]}, arm="gherkin", verdict=v1,
            feature_key="demo",
            feature_path="addons/gqt_gherkin/features/demo.feature"))
    recs.extend(extra_records)
    meta = {
        "arms_state": {
            "gut_full": {"state": "valid", "bundles": 1, "pairs": 5,
                         "probes_fired": 9, "vacuous": False},
            "gherkin": {"state": "valid", "bundles": 1, "pairs": 1,
                        "probes_fired": 2, "vacuous": False},
        },
        "file_sha256": {
            "prod.gd": sha256_file(proj / "prod.gd"),
            "other.gd": sha256_file(proj / "other.gd"),
        },
        "tests_face": {str(p.relative_to(proj)): sha256_file(p)
                       for p in sorted((proj / "tests").rglob("*.gd"))},
        "feature_sha256": {"demo": sha256_file(
            proj / "addons" / "gqt_gherkin" / "features" / "demo.feature")},
        "increment": {"arm_exec_s": 1.5, "gherkin_leg_exec_s": 0.25},
    }
    ls.put_records(root, recs, meta_updates=meta)
    ls.merge_heads(root, {
        "target_files": ["prod.gd", "other.gd"],
        "instrumentable_lines": {"prod.gd": [2, 3, 4], "other.gd": [2]},
        "file_identities": {"prod.gd": ["prod.gd::f"]},
    })
    assert lg.records_state(root)["fresh"] is True
    return root


def test_public_entry_signatures_match_contract():
    assert sorted(le.__all__) == sorted(EXPECTED_SIGNATURES)
    public_defs = [n for n in dir(le)
                   if not n.startswith("_") and inspect.isfunction(getattr(le, n))
                   and getattr(le, n).__module__ == le.__name__]
    assert sorted(public_defs) == sorted(EXPECTED_SIGNATURES)
    for name, (params, defaults, kw_only) in EXPECTED_SIGNATURES.items():
        sig = inspect.signature(getattr(le, name))
        assert list(sig.parameters) == params, name
        for pname in kw_only:
            assert sig.parameters[pname].kind == inspect.Parameter.KEYWORD_ONLY
        for pname, param in sig.parameters.items():
            if pname in defaults:
                assert param.default == defaults[pname], (name, pname)
            else:
                assert param.default is inspect.Parameter.empty, (name, pname)


def test_entry_thin_delegation_ast_static_contract():
    tree = ast.parse(inspect.getsource(le))
    banned_modules = ("map_contract", "map_status", "map_read", "verdict_source",
                      "ledger_projection", "map_fresh", "map_source")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not any(mod.endswith(b) for b in banned_modules), mod
            for alias in node.names:
                assert not alias.name.startswith("_"), alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert not any(alias.name.endswith(b) for b in banned_modules)
        elif isinstance(node, ast.Attribute):
            assert not (node.attr.startswith("_")
                        and not node.attr.startswith("__")), node.attr
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                assert node.func.id != "open"
            elif isinstance(node.func, ast.Attribute):
                assert node.func.attr not in (
                    "read_text", "write_text", "read_bytes", "write_bytes",
                    "open"), node.func.attr
    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for t in targets:
                assert isinstance(t, ast.Name) and t.id == "__all__"
    thin = [n for n in EXPECTED_SIGNATURES if n != "select_and_renew"]
    for name in thin:
        fdef = getattr(le, name)
        fsrc = inspect.getsource(fdef)
        ftree = ast.parse(fsrc)
        assert "attribution-map.json" not in fsrc
        assert not any(isinstance(n, (ast.For, ast.While, ast.AsyncFor, ast.If))
                       for n in ast.walk(ftree)), name
        returns = [n for n in ast.walk(ftree) if isinstance(n, ast.Return)]
        assert len(returns) == 1, name
        called = {n.attr for n in ast.walk(ftree) if isinstance(n, ast.Attribute)}
        assert not called & {"project_legacy_doc", "project_tables",
                             "export_legacy_map", "_load_map_doc", "load_map"}


def test_freshness_state_missing_and_seeded_fresh(stub_env, tmp_path):
    proj = _project(tmp_path, name="empty")
    out = le.freshness_state(str(proj))
    assert set(out) == FRESH_KEYS
    assert out["present"] is False and out["fresh"] is False
    assert out["would_refresh"] == "create" and out["reason"] == "map_missing"
    assert out["mismatches"] == [] and out["stale_records"] == []
    assert out["missing"] == [] and out["factors"] == []
    assert out["targets"] == {"added": [], "removed": [], "recheck": []}
    assert out["last_cost"] == "unknown"

    seeded = _project(tmp_path, name="seeded")
    root = _seed(seeded)
    st = lg.records_state(root)
    out = le.freshness_state(root)
    assert set(out) == FRESH_KEYS
    assert out["present"] is True and out["fresh"] is True
    assert out["would_refresh"] is None and out["reason"] is None
    assert out["factors"] == [] and out["scope"] == []
    assert out["last_cost"] == 1.75
    assert out["mismatches"] == st["mismatches"]
    assert out["stale_records"] == st["stale_records"]
    assert out["missing"] == st["missing"]
    assert out["targets"] == st["targets"]


def test_freshness_state_stale_discloses_records_state(stub_env, tmp_path, monkeypatch):
    proj = _project(tmp_path)
    root = _seed(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\nfunc g() -> void:\n\tpass\n# d\n",
        encoding="utf-8")
    out = le.freshness_state(root)
    st = lg.records_state(root)
    assert out["present"] is True and out["fresh"] is False
    assert out["mismatches"] == st["mismatches"] and out["mismatches"]
    assert out["stale_records"] == st["stale_records"]
    assert any(s.get("identity") == IDENT_A1 for s in out["stale_records"])
    assert all(f.startswith("ledger_record:") for f in out["factors"])
    assert any("prod.gd" in f for f in out["factors"])
    assert out["would_refresh"] is not None and out["reason"] is not None
    assert set(out["scope"]) == {m["kind"] for m in st["mismatches"] if m.get("kind")}
    assert "input" in out["scope"] and out["scope"] != ["ledger_record"]

    monkeypatch.setenv("GQT_MEASUREMENT_ACCEPTANCE_DISABLED", "1")
    with pytest.raises(MapContractError):
        le.freshness_state(root)


def test_freshness_state_records_state_patch_seam(stub_env, tmp_path, monkeypatch):
    # (b) B05a `ledger_status_dict` 同源计划切换适配：由旧 `rerun_plan` 改为 `ledger_cycle.plan_brief`
    proj = _project(tmp_path)
    root = _seed(proj)
    fake_mm = [{"identity": "fake-id", "kind": "input", "file": "a.gd",
                "reason": "changed"}]
    fake_state = {"fresh": False, "mismatches": fake_mm,
                  "stale_records": [{"identity": "fake-id", "reasons": ["changed"]}],
                  "missing": [], "targets": {"added": ["new.gd"], "removed": [],
                                             "recheck": []}}
    monkeypatch.setattr(lg, "records_state", lambda *a, **kw: fake_state)
    seen = []

    def _spy_brief(state, heads, records):
        seen.append((state, heads, records))
        return "full", "stub_full"

    monkeypatch.setattr(lcyc, "plan_brief", _spy_brief)

    def _legacy_boom(*a, **kw):
        raise AssertionError("freshness_state must not call legacy rerun_plan")

    monkeypatch.setattr(lg, "rerun_plan", _legacy_boom)
    out = le.freshness_state(root)
    assert out["fresh"] is False and out["mismatches"] == fake_mm
    assert out["stale_records"] == fake_state["stale_records"]
    assert out["factors"] == ["ledger_record:fake-id:changed:a.gd"]
    assert out["scope"] == ["input"]
    assert out["would_refresh"] == "full" and out["reason"] == "stub_full"
    assert out["targets"]["added"] == ["new.gd"]
    assert len(seen) == 1 and seen[0][0] is fake_state


def test_line_to_features_delegates_and_matches_query(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    a = le.line_to_features(root, "prod.gd", 2)
    b = lq.line_to_features(root, "prod.gd", 2)
    assert a == b and set(a) == LINE_KEYS
    assert a["tests"] == [IDENT_A1] and a["stale"] is False
    win = le.line_to_features(root, "res://prod.gd", 3)
    assert win == lq.line_to_features(root, "prod.gd", 3)
    assert IDENT_A1 in win["tests"] and IDENT_A2 in win["tests"]
    assert win["script_windows"] == [SCRIPT_A]

    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n# changed\n",
        encoding="utf-8")
    stale_a = le.line_to_features(root, "prod.gd", 2)
    assert stale_a == lq.line_to_features(root, "prod.gd", 2)
    assert stale_a["stale"] is True and IDENT_A1 in stale_a["expired_tests"]
    with pytest.raises(ValueError):
        le.line_to_features(root, "prod.gd", 0)
    with pytest.raises(ValueError):
        le.line_to_features(root, "prod.gd", True)
    with pytest.raises(ValueError):
        le.line_to_features(root, str(tmp_path / "outside.gd"), 2)


def test_select_tests_delegates_and_matches_query(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    decl_script = "res://tests/unit/test_decl.gd"
    (proj / "tests" / "unit" / "test_decl.gd").write_text(
        "extends GutTest\nfunc test_d() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "data.txt").write_text("v1\n", encoding="utf-8")
    ls.save_decl_deps(root, {decl_script: ["data.txt"]})
    out = le.select_tests(root, ["data.txt"])
    assert out == lq.select_tests(root, ["data.txt"])
    assert set(out) == {"scripts", "expired_unfilled", "sources"}
    assert decl_script in out["scripts"]
    assert out["sources"][decl_script] == ["declared"]
    assert out["expired_unfilled"] == []

    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n# x\n", encoding="utf-8")
    both = le.select_tests(root, changed_files=["prod.gd"])
    assert both == lq.select_tests(root, changed_files=["prod.gd"])
    assert SCRIPT_A in both["scripts"] and both["expired_unfilled"]
    assert decl_script not in both["scripts"]
    for srcs in both["sources"].values():
        assert set(srcs) <= {"record", "declared", "static"}

    (ls.decl_deps_path(root)).write_text("{bad json", encoding="utf-8")
    with pytest.raises(MapContractError):
        le.select_tests(root, changed_files=["prod.gd"])


def test_file_probe_coverage_matches_source_and_schema(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    out = le.file_probe_coverage(root, "prod.gd")
    assert out == lq.file_probe_coverage(root, "prod.gd")
    assert set(out) == COVER_KEYS
    assert out["rel"] == "prod.gd"
    assert out["instrumentable_lines"] == [2, 3, 4]
    assert out["covered_lines"] == [2, 3]
    assert out["covered_count"] == 2 and out["total_lines"] == 3
    assert out["coverage_percent"] == 66.67
    assert out["line_scripts"] == {"2": [SCRIPT_A], "3": [SCRIPT_A]}
    assert out["test_rows"] == {IDENT_A1: [2, 3], IDENT_A2: [3]}
    assert out["script_rows"] == {SCRIPT_A: [3]}
    assert out["face_dirs"]["test_a.gd"] == ["tests/unit"]
    assert out["stale"] is False and out["expired_tests"] == []
    assert out["execution"] == {"arms_valid": True, "probes_fired": 9,
                                "state": "valid"}
    # Gherkin 覆盖行 4 不混入 GUT 探针覆盖行，单独经 gherkin_face_for 披露
    assert 4 not in out["covered_lines"]
    gh = le.gherkin_face_for(root, "prod.gd")
    assert gh is not None and gh["lines"] == [4]


def test_file_probe_coverage_excludes_declared_static_and_expired(stub_env, tmp_path):
    proj = _project(tmp_path, name="declonly")
    root = _seed(proj, with_gherkin=False)
    # 只写声明与静态引用（盘上另建无探针记录的生产文件）时覆盖不增加
    (proj / "declared_only.gd").write_text(
        "extends Node\nfunc z() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "tests" / "unit" / "test_static.gd").write_text(
        'extends GutTest\nconst D = preload("res://declared_only.gd")\n'
        "func test_s() -> void:\n\tpass\n", encoding="utf-8")
    ls.save_decl_deps(root, {SCRIPT_C: ["declared_only.gd"]})
    ls.merge_heads(root, {"instrumentable_lines": {
        "prod.gd": [2, 3, 4], "other.gd": [2], "declared_only.gd": [2]}})
    d_out = le.file_probe_coverage(root, "declared_only.gd")
    assert d_out["covered_lines"] == [] and d_out["test_rows"] == {}
    sel = le.select_tests(root, changed_files=["declared_only.gd"])
    assert SCRIPT_C in sel["scripts"]

    # 过期探针记录不进入 covered_lines（P6），如实披露 stale/expired_tests
    exp_root = _seed(_project(tmp_path, name="exp"))
    (tmp_path / "exp" / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n# dirty\n", encoding="utf-8")
    e_out = le.file_probe_coverage(exp_root, "prod.gd")
    assert e_out["covered_lines"] == [] and e_out["coverage_percent"] == 0.0
    assert e_out["stale"] is True and set(e_out["expired_tests"]) == {IDENT_A1, IDENT_A2}

    # 无账本：即使盘上放旧图 JSON 也绝不回读伪造覆盖
    empty = _project(tmp_path, name="noledger")
    map_file = empty / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True)
    map_file.write_text(json.dumps({"arms": {"gut_full": {
        "test_to_lines": {IDENT_A1: {"prod.gd": [2, 3, 4]}}}}}), encoding="utf-8")
    n_out = le.file_probe_coverage(str(empty), "prod.gd")
    assert n_out["covered_lines"] == [] and n_out["stale"] is True
    assert n_out["expired_tests"] == [] and n_out["instrumentable_lines"] == []
    assert n_out["execution"] == {"arms_valid": False, "probes_fired": None,
                                  "state": None}


def test_file_probe_coverage_scripts_and_tests_glob_filters(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    extra = _rec(root, "res://tests/other/test_c.gd::test_d", SCRIPT_C,
                 {"prod.gd": [5]})
    ls.put_records(root, [extra])
    only_a = le.file_probe_coverage(root, "prod.gd", scripts=[SCRIPT_A])
    assert only_a == lq.file_probe_coverage(root, "prod.gd", scripts=[SCRIPT_A])
    assert set(only_a["test_rows"]) == {IDENT_A1, IDENT_A2}
    assert only_a["covered_lines"] == [2, 3]
    glob_other = le.file_probe_coverage(root, "prod.gd", tests_glob="tests/other")
    assert glob_other["covered_lines"] == [5]
    assert glob_other["test_rows"] == {"res://tests/other/test_c.gd::test_d": [5]}
    assert glob_other["line_scripts"] == {"5": [SCRIPT_C]}


def test_verdict_facts_schema_source_and_parity(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    out = le.verdict_facts(root)
    assert out == lq.verdict_facts(root)
    assert set(out) == VERDICT_KEYS
    assert out["fresh"] is True and out["mismatches"] == []
    assert out["identities"] == sorted([IDENT_A1, IDENT_A2, IDENT_C])
    assert out["red_entries"] == {
        IDENT_A1: ["pre_existing", SCRIPT_A, "test_a"],
        IDENT_C: ["new", SCRIPT_C, "test_c"],
    }
    assert out["reds"] == sorted([[SCRIPT_A, "test_a"], [SCRIPT_C, "test_c"]])
    assert out["scripts_by_name"]["test_a.gd"] == [SCRIPT_A]
    assert out["scripts_by_name"]["test_c.gd"] == [SCRIPT_C]

    scoped = le.verdict_facts(root, tests_glob="tests/other")
    assert scoped["identities"] == [IDENT_C]
    assert scoped["red_entries"] == {IDENT_C: ["new", SCRIPT_C, "test_c"]}
    (proj / "prod.gd").write_text("extends Node\n# drift\n", encoding="utf-8")
    stale = le.verdict_facts(root)
    assert stale["fresh"] is False and stale["mismatches"]


def test_verdict_baseline_snapshots_shape_filter_and_tail(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    bases, fails = le.verdict_baseline_snapshots(["prod.gd"], root, None)
    assert (bases, fails) == lq.verdict_baseline_snapshots(["prod.gd"], root, None)
    assert fails == {} and set(bases) == {None}
    snap = bases[None]
    assert set(snap) == SNAP_KEYS
    exp_pairs = {(SCRIPT_A, "test_a"), (SCRIPT_C, "test_c")}
    exp_parsed = exp_pairs | {("*", n) for _s, n in exp_pairs}
    assert snap["rc"] == 1 and snap["elapsed"] == 0.0 and snap["source"] == "map"
    assert snap["red_names"] == sorted(n for _s, n in exp_pairs)
    assert sorted(tuple(p) for p in snap["red_pairs"]) == sorted(exp_pairs)
    assert parse_failures_with_scripts(snap["tail"]) == exp_parsed

    scoped, sf = le.verdict_baseline_snapshots([], root, "tests/other")
    assert sf == {} and set(scoped) == {"tests/other"}
    ss = scoped["tests/other"]
    assert parse_failures_with_scripts(ss["tail"]) == {
        (SCRIPT_C, "test_c"), ("*", "test_c")}
    assert ss["red_pairs"] == [(SCRIPT_C, "test_c")]

    sel_glob = ".qa-cache/.gqt-attr-select/run1"
    sg, _ = le.verdict_baseline_snapshots([], root, sel_glob)
    assert set(sg) == {sel_glob}
    assert parse_failures_with_scripts(sg[sel_glob]["tail"]) == exp_parsed

    # 全绿 fresh 账本 → rc=0 且无红对
    proj2 = _project(tmp_path, name="green2")
    root2 = _seed(proj2, with_gherkin=False, green_only=True)
    gb, _ = le.verdict_baseline_snapshots([], root2, None)
    assert gb[None]["rc"] == 0 and gb[None]["red_pairs"] == []
    assert parse_failures_with_scripts(gb[None]["tail"]) == set()


def test_verdict_baseline_snapshots_stale_and_missing_fail_loud(stub_env, tmp_path):
    empty = _project(tmp_path, name="missing")
    legacy = empty / ".qa-cache" / "attribution-map.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({"test_verdicts": {
        IDENT_A1: {"verdict": "red", "script": SCRIPT_A}}}), encoding="utf-8")
    with pytest.raises(BaselineSourceError):
        le.verdict_baseline_snapshots([], str(empty), None)

    proj = _project(tmp_path, name="stale")
    root = _seed(proj)
    (proj / "prod.gd").write_text("extends Node\n# stale\n", encoding="utf-8")
    with pytest.raises(BaselineSourceError) as ei:
        le.verdict_baseline_snapshots(["prod.gd"], root, None)
    assert "prod.gd" in str(ei.value)


def test_file_identity_and_instrumentable_and_record_queries(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    heads = ls.read_heads(root)
    fi = le.file_identities_of(root)
    assert fi == heads["file_identities"] == lq.file_identities_of(root)
    fi["mutated"] = True
    assert "mutated" not in le.file_identities_of(root)
    assert le.target_universe(root) == sorted(heads["target_files"])
    assert le.target_universe(root) == lq.target_universe(root)
    assert le.instrumentable_lines_of(root, "prod.gd") == [2, 3, 4]
    assert le.instrumentable_lines_of(root, "res://prod.gd") == [2, 3, 4]
    assert le.instrumentable_lines_of(root, "missing.gd") == []

    rq = le.record_query(root, identity=IDENT_A1)
    assert rq == lq.record_query(root, identity=IDENT_A1)
    assert rq["count"] == 1 and len(rq["records"]) == 1
    row = rq["records"][0]
    assert row["identity"] == IDENT_A1 and row["lines"] == {"prod.gd": [2, 3]}
    assert "env_subkey" not in row and "input_files" not in row
    by_file = le.record_query(root, file_rel="prod.gd")
    idents = {r["identity"] for r in by_file["records"]}
    assert {IDENT_A1, IDENT_A2, SCRIPT_A, GH_IDENT} <= idents
    assert IDENT_C not in idents and by_file["count"] == len(by_file["records"])
    assert le.record_query(root, identity="nope") == {"records": [], "count": 0}

    empty = _project(tmp_path, name="noheads")
    eroot = str(empty)
    assert le.file_identities_of(eroot) == {}
    assert le.target_universe(eroot) == []
    assert le.instrumentable_lines_of(eroot, "prod.gd") == []
    assert le.record_query(eroot, identity=IDENT_A1) == {"records": [], "count": 0}


def test_execution_evidence_and_gherkin_face(stub_env, tmp_path):
    proj = _project(tmp_path)
    root = _seed(proj)
    ev = le.execution_evidence(root)
    assert ev == lq.execution_evidence(root)
    assert set(ev) == {"arms_valid", "probes_fired", "gut_state", "gherkin_state"}
    assert ev["arms_valid"] is True and ev["probes_fired"] == 9
    assert ev["gut_state"]["state"] == "valid"
    assert ev["gherkin_state"]["state"] == "valid"

    ls.merge_heads(root, {"meta": {"arms_state": {
        "gut_full": {"state": "invalid", "bundles": 0, "pairs": 0,
                     "probes_fired": 0},
        "gherkin": {"state": "invalid", "invalid_reason": "adapter_boom"},
    }}})
    ev2 = le.execution_evidence(root)
    assert ev2["arms_valid"] == map_facts.arms_valid(ls.read_heads(root)["meta"]["arms_state"])
    assert ev2["arms_valid"] is False and ev2["gut_state"]["state"] == "invalid"

    gh_proj = _project(tmp_path, name="gh")
    gh_root = _seed(gh_proj)
    gh = le.gherkin_face_for(gh_root, "prod.gd")
    assert gh == lq.gherkin_face_for(gh_root, "prod.gd")
    assert gh["lines"] == [4] and gh["feature_keys"] == ["demo"]
    assert gh["identities"] == 1 and "disclosed_only" in gh["consumption"]
    assert le.gherkin_face_for(gh_root, "other.gd") is None

    ls.merge_heads(gh_root, {"meta": {"arms_state": {
        "gherkin": {"state": "invalid", "invalid_reason": "adapter_boom"}}}})
    un = le.gherkin_face_for(gh_root, "prod.gd")
    assert un["unavailable"] is True and un["state"] == "invalid"
    assert un["invalid_reason"] == "adapter_boom"
    assert un["lines"] == [] and un["feature_keys"] == []

    no_gh = _seed(_project(tmp_path, name="nogh"), with_gherkin=False)
    assert le.gherkin_face_for(no_gh, "prod.gd") is None
    assert le.gherkin_face_for(str(_project(tmp_path, name="bare")), "prod.gd") is None


def test_refresh_and_select_and_renew_thin_delegate(stub_env, tmp_path, monkeypatch):
    # (a) B05a 闭环单源切源适配（派单约束 11 明列）：补丁缝由旧 refresh_ledger_round 改为
    # ledger_cycle 新闭环公开入口；select_and_renew 断言门面不再二次独立选测。
    _project(tmp_path)
    root = str(tmp_path / "proj")
    calls = []
    sentinel = {"fresh": True, "already_fresh": True, "marker": object()}

    def _fake_cycle(p_root, files=None, timeout_s=600, renew_budget_s=None, **kw):
        calls.append((p_root, files, timeout_s, renew_budget_s, kw))
        return sentinel

    monkeypatch.setattr(lcyc, "refresh_cycle", _fake_cycle)
    out = le.refresh_ledger(root, files=["prod.gd"], timeout_s=123,
                            renew_budget_s=45, shard_width=8, gherkin_shards=3)
    assert out is sentinel
    assert calls == [(root, ["prod.gd"], 123, 45,
                      {"shard_width": 8, "gherkin_shards": 3,
                       "intolerant_config": None})]
    calls.clear()
    assert le.refresh_ledger(root) is sentinel
    # §SPEC-045：refresh_ledger 默认 timeout_s=None（不设默认超时），薄委托原样转发 None
    assert calls == [(root, None, None, None,
                      {"shard_width": None, "gherkin_shards": None,
                       "intolerant_config": None})]
    calls.clear()
    le.refresh_ledger(root, intolerant_config={"tests": []})
    assert calls[0][4]["intolerant_config"] == {"tests": []}

    sel_obj = {"scripts": [SCRIPT_A], "expired_unfilled": [], "sources": {}}
    ref_obj = {"fresh": True, "already_fresh": False}
    with monkeypatch.context() as m:
        combo_calls = []

        def _fake_combo(p_root, changed_files, timeout_s=600, renew_budget_s=None):
            combo_calls.append((p_root, changed_files, timeout_s, renew_budget_s))
            return {"selection": sel_obj, "refresh": ref_obj}

        def _no_double_select(*a, **kw):
            raise AssertionError("select_and_renew must not re-select on facade")

        m.setattr(lcyc, "select_and_renew_cycle", _fake_combo)
        m.setattr(le, "select_tests", _no_double_select)
        combo = le.select_and_renew(root, ["prod.gd"], timeout_s=77, renew_budget_s=12)
        assert combo == {"selection": sel_obj, "refresh": ref_obj}
        assert combo_calls == [(root, ["prod.gd"], 77, 12)]

    def _boom(*a, **kw):
        raise MapContractError("ledger_round_failed_sentinel")

    monkeypatch.setattr(lcyc, "select_and_renew_cycle", _boom)
    with pytest.raises(MapContractError, match="ledger_round_failed_sentinel"):
        le.select_and_renew(root, ["prod.gd"])


def test_entry_runtime_patch_seams_on_defining_modules(stub_env, tmp_path, monkeypatch):
    proj = _project(tmp_path)
    root = _seed(proj)
    sentinel = {"sentinel": True}
    cases = [
        ("line_to_features", lq, "line_to_features", (root, "prod.gd", 2), {}),
        ("select_tests", lsel, "select_tests", (root,), {"changed_files": ["prod.gd"]}),
        ("file_probe_coverage", lq, "file_probe_coverage", (root, "prod.gd"), {}),
        ("verdict_facts", lq, "verdict_facts", (root,), {}),
        ("verdict_baseline_snapshots", lq, "verdict_baseline_snapshots",
         ([], root), {}),
        ("record_query", lq, "record_query", (root,), {"identity": IDENT_A1}),
        ("file_identities_of", lq, "file_identities_of", (root,), {}),
        ("target_universe", lq, "target_universe", (root,), {}),
        ("instrumentable_lines_of", lq, "instrumentable_lines_of",
         (root, "prod.gd"), {}),
        ("execution_evidence", lq, "execution_evidence", (root,), {}),
        ("gherkin_face_for", lq, "gherkin_face_for", (root, "prod.gd"), {}),
        ("refresh_ledger", lcyc, "refresh_cycle", (root,), {}),
    ]
    for entry_name, mod, attr, args, kwargs in cases:
        hits = []

        def _spy(*a, **kw):
            hits.append((a, kw))
            return sentinel

        with monkeypatch.context() as m:
            m.setattr(mod, attr, _spy)
            got = getattr(le, entry_name)(*args, **kwargs)
        assert got is sentinel, entry_name
        assert len(hits) == 1, (entry_name, hits)


def test_b02_no_legacy_fallback_and_status_gate_contract(stub_env, tmp_path, monkeypatch):
    # 1) line_to_features 无账本不读旧图 + 旧回退符号物理删除
    nl = _project(tmp_path, name="nl_b02")
    mf = nl / ".qa-cache" / "attribution-map.json"
    mf.parent.mkdir(parents=True)
    mf.write_text(json.dumps({"arms": {"gut_full": {
        "test_to_lines": {IDENT_A1: {"prod.gd": [2]}}}}}), encoding="utf-8")
    out = le.line_to_features(str(nl), "prod.gd", 2)
    assert out == lq.line_to_features(str(nl), "prod.gd", 2)
    assert set(out) == LINE_KEYS and out["stale"] is True and out["gherkin_stale"] is False
    assert out["tests"] == [] and out["features"] == [] and out["script_windows"] == []
    assert out["expired_tests"] == [] and out["expired_features"] == []
    assert out["details"] == [{"identity": None, "kind": "map_missing",
                               "file": None, "reason": "map_missing"}]
    assert not hasattr(lq, "_legacy_fallback") and not hasattr(lq, "_load_usable_map")
    # 有账本时以账本为准，不被同位置旧图干扰（正向对照）
    seeded_root = _seed(_project(tmp_path, name="lg_b02"))
    mf2 = Path(seeded_root) / ".qa-cache" / "attribution-map.json"
    mf2.parent.mkdir(parents=True, exist_ok=True)
    mf2.write_text('{"arms": {"gut_full": {"test_to_lines": {}}}}', encoding="utf-8")
    assert le.line_to_features(seeded_root, "prod.gd", 2)["tests"] == [IDENT_A1]

    # 2) freshness_state 薄委托 ledger_gate.ledger_status_dict 单源
    sentinel = {"present": True, "marker": True}
    hits = []
    with monkeypatch.context() as m:
        def _spy(*a, **kw):
            hits.append((a, kw))
            return sentinel
        m.setattr(lg, "ledger_status_dict", _spy)
        got = le.freshness_state(str(nl), files=["prod.gd"])
        assert got is sentinel and len(hits) == 1 and hits[0][0][0] == str(nl)
    assert le.freshness_state(seeded_root) == lg.ledger_status_dict(seeded_root)

    # 3) scope 有真实区分度（input vs env_subkey 维度集合不同）
    p_in = _project(tmp_path, name="sc_in")
    r_in = _seed(p_in)
    (p_in / "prod.gd").write_text("extends Node\n# changed\n", encoding="utf-8")
    scope_in = le.freshness_state(r_in)["scope"]
    assert "input" in scope_in and "ledger_record" not in scope_in

    p_env = _project(tmp_path, name="sc_env")
    r_env = _seed(p_env)

    def _env_drift(root, arm, lane):
        env = _fake_env(root, arm, lane)
        env["common"] = {**env["common"], "gqt_version": "drifted-9.9"}
        return env

    with monkeypatch.context() as m:
        m.setattr(toolchain_face, "env_subkeys", _env_drift)
        st_env = le.freshness_state(r_env)
    assert st_env["fresh"] is False and "env_subkey" in st_env["scope"]
    assert st_env["scope"] != scope_in and "input" not in st_env["scope"]
    assert le.freshness_state(str(nl))["reason"] == "map_missing"

    # 4) verdict_baseline_snapshots：files/select_mode 仅兼容保留，全局 records_state 闸不被缩窄
    stale_root = _seed(_project(tmp_path, name="snap_stale_b02"))
    (Path(stale_root) / "prod.gd").write_text("extends Node\n# drifted\n", encoding="utf-8")
    for files_arg in ([], ["other.gd"]):
        with pytest.raises(BaselineSourceError):
            le.verdict_baseline_snapshots(files_arg, stale_root, None, select_mode="scope")
    fresh_root = _seed(_project(tmp_path, name="snap_fresh_b02"))
    a = le.verdict_baseline_snapshots([], fresh_root, None, select_mode="full")
    b = le.verdict_baseline_snapshots(["not_covered.gd"], fresh_root, None, select_mode="other")
    assert a == b and lq.verdict_baseline_snapshots([], fresh_root, None) == a
