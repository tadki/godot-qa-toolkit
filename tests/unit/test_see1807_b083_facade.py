"""SEE-1807 B08-3a 递进断言：MapView 无 doc 与薄委托、三门面只读入口薄委托。"""

from __future__ import annotations

import ast
import inspect
import textwrap

import pytest

from godot_qa_toolkit.attrmap import ledger_entry, map_contract, map_read, map_status
from godot_qa_toolkit.attrmap.map_view import MapView
from godot_qa_toolkit.map_error_types import MapContractError
from tests.support.ledger_seed import install_fake_env, seed_gut_ledger

_REQUIRED_STATUS_KEYS = {
    "present", "fresh", "factors", "would_refresh", "scope",
    "reason", "last_cost", "mismatches", "stale_records",
}


def _func_ast(fn):
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            return node
    raise AssertionError(f"no FunctionDef in {fn}")


def _module_imports(fn_ast):
    mods = []
    direct = {}
    for node in ast.walk(fn_ast):
        if isinstance(node, ast.ImportFrom):
            base_m = node.module or ""
            for a in node.names:
                if base_m == "godot_qa_toolkit.attrmap" and a.name == "ledger_entry":
                    full = f"{base_m}.{a.name}"
                    mods.append(full)
                    direct[a.asname or a.name] = (full, None)
                else:
                    mods.append(base_m)
                    direct[a.asname or a.name] = (base_m, a.name)
        elif isinstance(node, ast.Import):
            for a in node.names:
                mods.append(a.name)
                direct[(a.asname or a.name).split(".")[0]] = (a.name, None)
    return mods, direct


def test_map_view_vars_no_doc_and_fields_only_project_root_map_path(tmp_path, monkeypatch):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "v_seed")
    v = map_read.view(str(proj))
    d = vars(v)
    assert "doc" not in d
    assert set(d.keys()) == {"project_root", "map_path"}
    assert d["project_root"] == str(proj.resolve())
    assert isinstance(d["map_path"], str) and "ledger-v1" in d["map_path"]


def test_map_view_missing_and_stale_raise_contract_error_with_attrs(tmp_path, monkeypatch):
    empty = tmp_path / "no_ledger"
    empty.mkdir()
    for fn in (lambda: map_read.view(str(empty)),
               lambda: MapView(str(empty), map_path="x"),
               lambda: map_contract.view(str(empty))):
        with pytest.raises(MapContractError) as ei:
            fn()
        assert hasattr(ei.value, "mismatches")
        assert hasattr(ei.value, "stale_records")
        assert isinstance(ei.value.mismatches, list)
        assert isinstance(ei.value.stale_records, list)


def test_map_view_methods_only_delegate_ledger_entry_public_api():
    expected_calls = {
        "tests_for": {"target_selection_facts", "verdict_facts"},
        "executable_reds": {"verdict_facts"},
        "gherkin_gate": {"gherkin_face_for"},
        "projection_inputs": {"instrumentable_lines_of"},
        "line_to_features": {"line_to_features"},
    }
    allowed = set(ledger_entry.__all__)
    for name, wanted in expected_calls.items():
        fn = getattr(MapView, name)
        src = inspect.getsource(fn)
        fnode = _func_ast(fn)
        mods, direct = _module_imports(fnode)
        for m in mods:
            assert m == "godot_qa_toolkit.attrmap.ledger_entry", (name, m)
        called_entry = set()
        for c in ast.walk(fnode):
            if isinstance(c, ast.Call):
                f = c.func
                if isinstance(f, ast.Name) and f.id in direct:
                    mod, sym = direct[f.id]
                    assert mod == "godot_qa_toolkit.attrmap.ledger_entry"
                    assert sym in allowed
                    called_entry.add(sym)
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    base = f.value.id
                    if base in direct and direct[base][1] is None:
                        assert direct[base][0] == "godot_qa_toolkit.attrmap.ledger_entry"
                        assert f.attr in allowed
                        called_entry.add(f.attr)
        assert wanted <= called_entry, (name, wanted, called_entry)
        for bad in ("_load_map_doc", "map_fresh", "map_decision", "read_heads"):
            assert bad not in src


def test_map_read_and_status_read_entries_thin_delegate_ast():
    for fn, target in ((map_read.view, "freshness_state"),
                       (map_read.line_to_features, "line_to_features"),
                       (map_read.select_tests, "select_tests"),
                       (map_status.status, "freshness_state")):
        fnode = _func_ast(fn)
        src = inspect.getsource(fn)
        mods, direct = _module_imports(fnode)
        assert "godot_qa_toolkit.attrmap.ledger_entry" in mods, (fn.__qualname__, mods)
        called_entry = set()
        for c in ast.walk(fnode):
            if isinstance(c, ast.Call):
                f = c.func
                if isinstance(f, ast.Name) and f.id in direct and direct[f.id][0] == "godot_qa_toolkit.attrmap.ledger_entry":
                    if direct[f.id][1] is not None:
                        called_entry.add(direct[f.id][1])
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    base = f.value.id
                    if base in direct and direct[base] == ("godot_qa_toolkit.attrmap.ledger_entry", None):
                        called_entry.add(f.attr)
        assert target in called_entry, (fn.__qualname__, target, called_entry)
        for bad in ("_load_map_doc", "map_fresh", "map_decision", "read_heads"):
            assert bad not in src


def test_map_status_status_keys_and_fresh_view(tmp_path, monkeypatch):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "st_seed")
    st = map_status.status(str(proj))
    assert _REQUIRED_STATUS_KEYS <= set(st.keys())
    assert st["present"] is True and st["fresh"] is True
    assert isinstance(st["view"], MapView)
    assert "doc" not in vars(st["view"])
    mst = map_contract.status(str(proj))
    assert _REQUIRED_STATUS_KEYS <= set(mst.keys())


def test_map_preview_state_three_keys_vocab_and_anchor_cwd_independent(tmp_path, monkeypatch):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "pv_seed")
    monkeypatch.chdir(tmp_path)
    p1 = map_status.map_preview_state(str(proj), "prod.gd")
    assert set(p1.keys()) == {"present", "fresh", "reason"}
    assert p1 == {"present": True, "fresh": True, "reason": "map_fresh"}
    missing = map_status.map_preview_state(str(tmp_path / "none_dir"), "prod.gd")
    assert set(missing.keys()) == {"present", "fresh", "reason"}
    assert missing["present"] is False and missing["fresh"] is None
    assert missing["reason"] == "map_missing"


def test_map_contract_reexports_and_refresh_exception_order_ast():
    assert map_contract.status is map_status.status
    assert map_contract.view is map_read.view
    assert callable(map_contract.line_to_features)
    fnode = _func_ast(map_contract.refresh)
    tries = [n for n in ast.walk(fnode) if isinstance(n, ast.Try)]
    assert tries
    handlers = [ast.unparse(h.type) if h.type else "bare" for h in tries[0].handlers]
    assert "BudgetUnavailableError" in handlers[0] and "BudgetWaitTimeoutError" in handlers[0]
    assert "MapContractError" in handlers[1]
    assert handlers[-1] == "Exception"
    src = inspect.getsource(map_contract.refresh)
    assert "renewal pipeline failed (" in src


def test_map_contract_select_tests_delegates_ledger_entry_and_pure_helpers_present():
    fnode = _func_ast(map_contract.select_tests)
    _, direct = _module_imports(fnode)
    entry_keys = [k for k, v in direct.items()
                  if v[0] == "godot_qa_toolkit.attrmap.ledger_entry"]
    assert entry_keys, direct
    for helper in ("resolve_global_godot_slots", "resolve_map_shard_width",
                   "resolve_map_gherkin_shards", "resolve_renew_budget_s"):
        assert callable(getattr(map_contract, helper))
