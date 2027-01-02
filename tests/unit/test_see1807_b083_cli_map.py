"""SEE-1807 B08-3a 目标4：cli_measure_map 去 doc 后 map-update 对外 envelope 5+ 分支契约。"""

from __future__ import annotations

import json
import types

import pytest

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.attrmap import ledger_entry as le, map_contract as mc, map_read
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.gutexec import diagnostics_ledger
from godot_qa_toolkit.map_error_types import MapContractError
from tests.support.ledger_seed import install_fake_env, seed_gut_ledger


def _args(proj):
    return types.SimpleNamespace(
        project_root=str(proj), timeout=60, renew_budget=None,
        shard_width=None, gherkin_shards=None)


def _stale_status(root, files=None):
    return {"would_refresh": "increment", "reason": "ledger_records_stale",
            "present": True, "fresh": False}


def test_already_fresh_true_zero_new_keys_no_reason_and_no_invalid(tmp_path, monkeypatch, capsys):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "af_seed")
    v = map_read.view(str(proj))
    monkeypatch.setattr(mc, "status", _stale_status)
    monkeypatch.setattr(mc, "refresh", lambda *a, **k: {
        "fresh": True, "already_fresh": True, "parallelism": {}, "view": v})
    monkeypatch.setattr(le, "execution_evidence", lambda r: {
        "gherkin_state": {"state": "invalid", "invalid_reason": "prev_invalid"}})
    rc = cli_mod.cmd_measure_map_update(_args(proj))
    captured = capsys.readouterr()
    assert rc == 0 and "Traceback" not in captured.err
    out = json.loads(captured.out)
    assert out["ok"] is True and out["failures"] == []
    s = out["summary"]
    assert s["mode"] == "increment" and s["map_path"] == v.map_path
    assert s["already_fresh"] is True and s["fresh"] is True
    for forbidden in ("reason", "renewal_budget_s", "renewal_budget_source",
                      "gut_diagnostics", "invalid_arm", "map_updated"):
        assert forbidden not in s, (forbidden, s)


def test_real_run_success_reason_renewal_and_gut_diagnostics_kept(tmp_path, monkeypatch, capsys):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "ok_seed")
    v = map_read.view(str(proj))
    diag = [{"script": "res://tests/unit/test_a.gd", "exit_code": 1}]
    monkeypatch.setattr(mc, "status", _stale_status)
    monkeypatch.setattr(mc, "refresh", lambda *a, **k: {
        "fresh": True, "already_fresh": False, "parallelism": {},
        "renewal": {"budget_s": 90, "source": "parameter"}, "view": v})
    monkeypatch.setattr(le, "execution_evidence", lambda r: {
        "gherkin_state": {"state": "valid"}})
    monkeypatch.setattr(diagnostics_ledger, "take", lambda ch: list(diag))
    rc = cli_mod.cmd_measure_map_update(_args(proj))
    captured = capsys.readouterr()
    assert rc == 0 and "Traceback" not in captured.err
    out = json.loads(captured.out)
    assert out["ok"] is True and out["failures"] == []
    s = out["summary"]
    assert s["mode"] == "increment" and s["map_path"] == v.map_path
    assert s["already_fresh"] is False and s["fresh"] is True
    assert s["reason"] == "ledger_records_stale"
    assert s["renewal_budget_s"] == 90 and s["renewal_budget_source"] == "parameter"
    assert s["gut_diagnostics"] == diag


def test_real_run_gherkin_invalid_o6_envelope_and_gut_diagnostics(tmp_path, monkeypatch, capsys):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "inv_seed")
    v = map_read.view(str(proj))
    diag = [{"script": "res://tests/unit/test_a.gd", "exit_code": 1}]
    monkeypatch.setattr(mc, "status", _stale_status)
    monkeypatch.setattr(mc, "refresh", lambda *a, **k: {
        "fresh": True, "already_fresh": False, "parallelism": {}, "view": v})
    evidence = {"gherkin_state": {"state": "invalid",
                                 "invalid_reason": "validator preflight failed"}}
    monkeypatch.setattr(le, "execution_evidence", lambda r: evidence)
    monkeypatch.setattr(diagnostics_ledger, "take", lambda ch: list(diag))
    rc = cli_mod.cmd_measure_map_update(_args(proj))
    captured = capsys.readouterr()
    assert rc == 1 and "Traceback" not in captured.err
    out = json.loads(captured.out)
    assert out["ok"] is False
    s = out["summary"]
    assert s["invalid_arm"] == "gherkin"
    assert s["invalid_step"] == "validator preflight failed"
    assert s["map_updated"] is True
    assert s["map_path"] == v.map_path
    assert s["already_fresh"] is False and s["fresh"] is True
    assert s["mode"] == "increment"
    assert s["gut_diagnostics"] == diag
    reasons = [f.get("reason", "") for f in out["failures"]]
    assert any(r.startswith("gherkin arm invalid: ") and "validator preflight failed" in r
               for r in reasons), reasons


@pytest.mark.parametrize("exc_type,short_code", [
    (perf.BudgetWaitTimeoutError, "budget_wait_timeout"),
    (perf.BudgetUnavailableError, "budget_unavailable"),
])
def test_budget_exceptions_short_code_named_json_no_traceback(tmp_path, monkeypatch, capsys,
                                                              exc_type, short_code):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, f"b_{short_code}")
    monkeypatch.setattr(mc, "status", _stale_status)

    def _raise_budget(*a, **k):
        if exc_type is perf.BudgetWaitTimeoutError:
            raise exc_type("budget ledger refused", 10.0, "parameter")
        raise exc_type("budget ledger refused")

    monkeypatch.setattr(mc, "refresh", _raise_budget)
    rc = cli_mod.cmd_measure_map_update(_args(proj))
    captured = capsys.readouterr()
    assert rc == 1 and "Traceback" not in captured.err
    out = json.loads(captured.out)
    assert out["ok"] is False
    assert out["failures"] and out["failures"][0]["reason"] == short_code
    assert "budget ledger refused" in out["summary"]["error"]


def test_contract_exception_named_json_with_gut_diagnostics(tmp_path, monkeypatch, capsys):
    install_fake_env(monkeypatch)
    proj = seed_gut_ledger(tmp_path, "err_seed")
    diag = [{"script": "res://tests/unit/test_a.gd"}]
    monkeypatch.setattr(mc, "status", _stale_status)

    def _raise_mc(*a, **k):
        raise MapContractError("renewal pipeline failed (RuntimeError): leg failed")

    monkeypatch.setattr(mc, "refresh", _raise_mc)
    monkeypatch.setattr(diagnostics_ledger, "take", lambda ch: list(diag))
    rc = cli_mod.cmd_measure_map_update(_args(proj))
    captured = capsys.readouterr()
    assert captured.err == "" or "Traceback" not in captured.err
    assert rc == 1
    out = json.loads(captured.out)
    assert out["ok"] is False
    assert out["summary"]["error"] == "renewal pipeline failed (RuntimeError): leg failed"
    assert out["summary"]["gut_diagnostics"] == diag
    assert out["failures"][0]["reason"] == "renewal pipeline failed (RuntimeError): leg failed"
