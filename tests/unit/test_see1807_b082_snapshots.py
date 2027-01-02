"""SEE-1807 B08-2：判定事实与判定基线快照的账本单源契约与边界测试（≤18 条）。

全部经 `ledger_entry` 公开门面驱动，用 `tests.support.ledger_seed` 公开夹具预置账本；
只引用 `src` 公开名（E4a 零新增），零 skip、零旧图依赖。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.gutexec.parse import parse_failures_with_scripts
from godot_qa_toolkit.map_errors import BaselineSourceError
from godot_qa_toolkit.mutation import equivalent as EQ
from tests.support import ledger_seed as seed

S_A = "res://tests/unit/test_a.gd"
S_SUB = "res://tests/unit/sub/test_sub.gd"
S_C = "res://tests/other/test_c.gd"
ID_A_RED = f"{S_A}::test_a"
ID_A_GREEN0 = f"{S_A}::test_green_noattr"
ID_SUB_RED = f"{S_SUB}::test_s1"
ID_C_RED = f"{S_C}::test_c"
GH_ID = "gherkin://feature/demo::s0"


@pytest.fixture
def env(monkeypatch):
    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MUTATION_BASELINE_SOURCE", raising=False)


def _project(tmp_path: Path, name: str = "p") -> Path:
    return seed.make_project(tmp_path, name, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a", "test_green_noattr"]),
        "tests/unit/sub/test_sub.gd": seed.gut_src(["test_s1", "test_s2"]),
        "tests/other/test_c.gd": seed.gut_src(["test_c"]),
    })


def _seed_root(tmp_path: Path, name: str = "p") -> str:
    proj = _project(tmp_path, name)
    root = str(proj)
    recs = [
        ls.make_record(root, lane="test", arm="gut_full", identity=ID_A_RED,
                       script="test_a.gd", verdict_script=S_A,
                       lines={"prod.gd": [2]}, verdict="red",
                       classification="pre_existing"),
        ls.make_record(root, lane="test", arm="gut_full", identity=ID_A_GREEN0,
                       script=S_A, lines={}, verdict="green"),
        ls.make_record(root, lane="test", arm="gut_full", identity=ID_SUB_RED,
                       script="res://.gqt-attr-select/w/test_sub.gd",
                       verdict_script=S_SUB, lines={"prod.gd": [3]},
                       verdict="red", classification="new"),
        ls.make_record(root, lane="test", arm="gut_full", identity=ID_C_RED,
                       script=S_C, lines={"prod.gd": [4]}, verdict="red",
                       classification="new"),
        ls.make_record(root, lane="script", arm="gut_full", identity=S_A,
                       script=S_A, lines={"prod.gd": [2]}, verdict="green"),
        ls.make_record(root, lane="test", arm="gherkin", identity=GH_ID,
                       script="res://addons/gqt_gherkin/features/demo.feature",
                       lines={"prod.gd": [4]}, verdict="green",
                       feature_key="demo",
                       feature_path="addons/gqt_gherkin/features/demo.feature"),
    ]
    seed.seed_ledger(proj, recs)
    assert le.freshness_state(root)["fresh"] is True
    return root


ALL_RED_PAIRS = sorted([
    (S_A, "test_a"),
    (S_SUB, "test_s1"),
    (S_C, "test_c"),
])
UNIT_RED_PAIRS = sorted([(S_A, "test_a"), (S_SUB, "test_s1")])


def test_verdict_facts_identity_superset_and_filters(env, tmp_path):
    root = _seed_root(tmp_path)
    vf = le.verdict_facts(root)
    assert vf["fresh"] is True and vf["mismatches"] == []
    idents = set(vf["identities"])
    assert idents == {ID_A_RED, ID_A_GREEN0, ID_SUB_RED, ID_C_RED}
    assert GH_ID not in idents and S_A not in idents
    assert ID_A_GREEN0 in idents
    assert sorted(vf["red_entries"]) == sorted([ID_A_RED, ID_SUB_RED, ID_C_RED])
    assert vf["red_entries"][ID_A_RED] == ["pre_existing", S_A, "test_a"]
    assert vf["red_entries"][ID_SUB_RED] == ["new", S_SUB, "test_s1"]
    assert vf["reds"] == [[s, n] for s, n in ALL_RED_PAIRS]


def test_identity_parity_with_reference_verdicts_union_test_to_files(env, tmp_path):
    root = _seed_root(tmp_path)
    legacy_test_verdicts = {
        ID_A_RED: {"verdict": "red"},
        ID_A_GREEN0: {"verdict": "green"},
        ID_SUB_RED: {"verdict": "red"},
        ID_C_RED: {"verdict": "red"},
        GH_ID: {"verdict": "green"},
    }
    legacy_test_to_files = {ID_A_RED: ["prod.gd"], ID_SUB_RED: ["prod.gd"]}
    old_idents = ({k for k in legacy_test_verdicts if not k.startswith("gherkin://")}
                  | set(legacy_test_to_files))
    vf_idents = {k for k in le.verdict_facts(root)["identities"]
                 if not k.startswith("gherkin://")}
    assert vf_idents == old_idents
    assert old_idents <= vf_idents
    assert ID_A_GREEN0 not in legacy_test_to_files and ID_A_GREEN0 in vf_idents


def test_verdict_facts_tests_glob_filters_by_resolved_script(env, tmp_path):
    root = _seed_root(tmp_path)
    vf = le.verdict_facts(root, tests_glob="tests/unit")
    assert set(vf["identities"]) == {ID_A_RED, ID_A_GREEN0, ID_SUB_RED}
    assert vf["reds"] == [[s, n] for s, n in UNIT_RED_PAIRS]


def test_snapshot_red_pairs_prefix_resolved_script_wrapper_and_basename(env, tmp_path):
    root = _seed_root(tmp_path)
    bases, fails = le.verdict_baseline_snapshots(["prod.gd"], root, "tests/unit")
    assert fails == {} and set(bases) == {"tests/unit"}
    snap = bases["tests/unit"]
    assert snap["red_pairs"] == UNIT_RED_PAIRS
    assert snap["red_names"] == sorted(n for _s, n in UNIT_RED_PAIRS)
    assert snap["rc"] == 1 and snap["source"] == "map" and snap["elapsed"] == 0.0
    parsed = parse_failures_with_scripts(snap["tail"])
    for pair in UNIT_RED_PAIRS:
        assert pair in parsed


def test_snapshot_nonroot_nested_dir_and_trailing_slash_prefix(env, tmp_path):
    root = _seed_root(tmp_path)
    expected = [(S_SUB, "test_s1")]
    for glob in ("tests/unit/sub", "res://tests/unit/sub/"):
        bases, _ = le.verdict_baseline_snapshots([], root, glob)
        snap = bases[glob]
        assert snap["red_pairs"] == expected and snap["rc"] == 1
        assert snap["red_names"] == ["test_s1"]


def test_snapshot_prefix_property_and_nested_union(env, tmp_path):
    root = _seed_root(tmp_path)
    for glob in ("tests", "tests/unit", "tests/unit/sub", "tests/other"):
        bases, _ = le.verdict_baseline_snapshots([], root, glob)
        pairs = [tuple(p) for p in bases[glob]["red_pairs"]]
        norm = glob if glob.startswith("res://") else "res://" + glob
        pre = norm.rstrip("/") + "/"
        assert all(s.startswith(pre) for s, _n in pairs), (glob, pairs)


def test_snapshot_wrong_prefix_empties_red_pairs_negative_control(env, tmp_path):
    root = _seed_root(tmp_path)

    def _assert_expected_dir_pairs(glob, expected):
        bases, _ = le.verdict_baseline_snapshots([], root, glob)
        assert bases[glob]["red_pairs"] == expected

    _assert_expected_dir_pairs("tests/unit", UNIT_RED_PAIRS)
    with pytest.raises(AssertionError):
        _assert_expected_dir_pairs("tests/unit_wrong_prefix", UNIT_RED_PAIRS)
    wrong, _ = le.verdict_baseline_snapshots([], root, "tests/unit_wrong_prefix")
    assert wrong["tests/unit_wrong_prefix"]["red_pairs"] == []
    assert wrong["tests/unit_wrong_prefix"]["rc"] == 0


def test_snapshot_wrapper_select_glob_keeps_all_reds(env, tmp_path):
    root = _seed_root(tmp_path)
    for g in ("res://.gqt-attr-select/run1", ".qa-cache/.gqt-attr-select/run1"):
        bases, _ = le.verdict_baseline_snapshots([], root, g)
        assert bases[g]["red_pairs"] == ALL_RED_PAIRS


def test_snapshot_files_and_select_mode_are_compat_only(env, tmp_path):
    root = _seed_root(tmp_path)
    a, _ = le.verdict_baseline_snapshots(["prod.gd"], root, None, select_mode="full")
    b, _ = le.verdict_baseline_snapshots([], root, None, select_mode="scope")
    c, _ = le.verdict_baseline_snapshots(["nonexistent.gd"], root, None,
                                         select_mode="other")
    assert a == b == c and set(a) == {None}


def test_snapshot_global_fresh_gate_cannot_be_narrowed_by_files(env, tmp_path):
    root = _seed_root(tmp_path)
    Path(root, "prod.gd").write_text("extends Node\n# drifted\n", encoding="utf-8")
    with pytest.raises(BaselineSourceError):
        le.verdict_baseline_snapshots(["other.gd"], root, None)
    vf = le.verdict_facts(root)
    assert vf["fresh"] is False and vf["mismatches"]


def test_snapshot_missing_ledger_fail_loud_not_reading_legacy_json(env, tmp_path):
    proj = _project(tmp_path, "noledger")
    mp = proj / ".qa-cache" / "attribution-map.json"
    mp.parent.mkdir(parents=True)
    mp.write_text(json.dumps({"test_verdicts": {
        ID_A_RED: {"verdict": "red", "script": S_A}}}), encoding="utf-8")
    with pytest.raises(BaselineSourceError):
        le.verdict_baseline_snapshots([], str(proj), None)
    st = le.freshness_state(str(proj))
    assert st["present"] is False and st["fresh"] is False
    vf = le.verdict_facts(str(proj))
    assert vf["identities"] == [] and vf["reds"] == []


def _q_entry(guard_id: str) -> dict:
    return {
        "match": {"file": "calc.gd", "scope_id": "func:add", "scope_hash": "H1",
                  "line": 2, "column": 11, "kind": "AOR", "operator": "+",
                  "original": "+", "mutated": "-"},
        "category": "data_convention", "reason": "guard premise",
        "premise": "p", "guard_tests": [guard_id], "registered_by": "t",
        "date": "2027-01-02", "review_status": "accepted",
    }


def _q_site():
    return SimpleNamespace(
        line=2, column=11, kind="AOR", operator="+", original="+", mutated="-",
        scope_id="func:add", scope_hash="H1", stable_id="site-1")


def _eq_guard_reason(root, guard_id: str) -> str | None:
    r = EQ.query_file(
        str(root), "func add(a, b):\n\treturn a + b\n", [_q_site()],
        file_label="calc.gd", project_entries=[_q_entry(guard_id)],
        scopes={"func:add": "H1"})
    if r.matches and not r.ineffective:
        return None
    return r.ineffective[0]["why"]


def test_equivalent_guard_noattr_green_effective_red_is_failed(env, tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    root = _seed_root(tmp_path)
    assert _eq_guard_reason(root, "tests/unit/test_a.gd::test_green_noattr") is None
    assert _eq_guard_reason(root, f"{S_A}::test_a") == "guard_test_red"


def test_equivalent_noattr_green_not_lost_by_lined_only_source(env, tmp_path, monkeypatch):
    """负面对照：若身份源误用「仅有归属行的记录」会把零行绿测判 missing。"""
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    root = _seed_root(tmp_path)
    lined_only_idents = {r["identity"] for r in le.record_query(root)["records"]
                         if r.get("lane") == "test" and r.get("arm") == "gut_full"
                         and any(r.get("lines", {}).values())}
    assert ID_A_GREEN0 not in lined_only_idents
    # 真实 _fresh_verdict_table 取 identities 全集而非 red_entries/lined-only：
    assert _eq_guard_reason(root, f"{S_A}::test_green_noattr") is None


def test_equivalent_missing_ledger_is_unverified_not_guard_missing(env, tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    proj = _project(tmp_path, "noled_eq")
    assert _eq_guard_reason(proj, f"{S_A}::test_a") == "guard_test_unverified"


def test_equivalent_stale_ledger_is_unverified(env, tmp_path, monkeypatch):
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    root = _seed_root(tmp_path)
    Path(root, "prod.gd").write_text("extends Node\n# stale drift\n", encoding="utf-8")
    assert _eq_guard_reason(root, f"{S_A}::test_a") == "guard_test_unverified"


def test_equivalent_baseline_source_cold_early_return(env, tmp_path, monkeypatch):
    root = _seed_root(tmp_path)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    assert _eq_guard_reason(root, f"{S_A}::test_a") == "guard_test_unverified"


def test_verdict_source_map_baseline_snapshots_thin_delegates(env, tmp_path, monkeypatch):
    import ast
    import inspect
    from godot_qa_toolkit.attrmap import verdict_source as vs

    src = inspect.getsource(vs.map_baseline_snapshots)
    tree = ast.parse(src)
    assert "attribution-map.json" not in src and "_load_map_doc" not in src
    assert not any(isinstance(n, (ast.If, ast.For, ast.While))
                   for n in ast.walk(tree))
    assert len([n for n in ast.walk(tree) if isinstance(n, ast.Return)]) == 1
    root = _seed_root(tmp_path)
    sentinel = ({None: {"marker": True}}, {})
    hits = []

    def _spy(*args, **kwargs):
        hits.append((args, kwargs))
        return sentinel

    monkeypatch.setattr(le, "verdict_baseline_snapshots", _spy)
    got = vs.map_baseline_snapshots(["prod.gd"], root, None)
    assert got is sentinel and len(hits) == 1 and hits[0][0] == (["prod.gd"], root, None, "full")


def test_executor_impl_baselines_loaded_once_regardless_of_file_count(env, tmp_path, monkeypatch):
    from godot_qa_toolkit.mutation import (
        executor as ex, prefilter as pf)

    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    proj = seed.make_project(tmp_path, "ex_impl_load_once", files={
        "prod.gd": "extends Node\nfunc f(a):\n\tif a:\n\t\treturn a\n\treturn 0\n",
        "prod2.gd": "extends Node\nfunc g(a):\n\tif a:\n\t\treturn a\n\treturn 0\n",
        "prod3.gd": "extends Node\nfunc h(a):\n\tif a:\n\t\treturn a\n\treturn 0\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
    }, features=())
    recs = []
    for rel in ("prod.gd", "prod2.gd", "prod3.gd"):
        recs.append(ls.make_record(
            str(proj), lane="test", arm="gut_full",
            identity=f"{S_A}::{rel.replace('.', '_')}",
            script=S_A, lines={rel: [3]}, verdict="green"))
    seed.seed_ledger(proj, recs)
    assert le.freshness_state(str(proj))["fresh"] is True

    calls = []
    real_snap = le.verdict_baseline_snapshots

    def _spy_snap(*args, **kwargs):
        calls.append((args, kwargs))
        return real_snap(*args, **kwargs)

    monkeypatch.setattr(le, "verdict_baseline_snapshots", _spy_snap)
    monkeypatch.setattr(pf, "resolve_coverage_for_prefilter",
                        lambda *a, **k: (None, None, "test_no_prefilter", "store_miss"))
    monkeypatch.setattr(ex, "run_mutation", lambda *a, **k: {
        "ok": True, "failures": [],
        "summary": {"mutants": 1, "killed": 1, "budget": 10,
                    "scoped": True, "baseline_reused": True}})
    plan_stub = {"problems": [], "estimated_costs": [],
                 "budget_s": 10.0, "elapsed_s": 0.0, "exhaustive": True}

    def _run_n(n):
        calls.clear()
        ex.run_mutation_files(
            [str(proj / f) for f in ("prod.gd", "prod2.gd", "prod3.gd")[:n]],
            str(proj), budget=10, timeout_s=30, tests_glob="res://tests/unit/",
            jobs=1, select_mode="full", precomputed_plan=dict(plan_stub))
        return len(calls)

    n2 = _run_n(2)
    n3 = _run_n(3)
    assert n2 == 1 and n3 == 1 and n2 == n3, (n2, n3)
