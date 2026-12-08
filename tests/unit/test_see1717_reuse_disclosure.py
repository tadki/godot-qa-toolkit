"""SEE-1717 §SPEC-014 — 复用披露（GQT-011）。

差分复用被评估时 `resumed` / `diff_skipped` / `killed_by_certificates`
恒在场（含零复用与「全复用 + 部分未覆盖」定终态形态）；全复用加部分
未覆盖的 note 如实；`--mutate-all` 语义不变。
"""

from __future__ import annotations

from types import SimpleNamespace

from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation import planning


def _plan(diff_active=True, reused=None, executed=(), mutate_all=False):
    return SimpleNamespace(diff_active=diff_active,
                           reused=reused if reused is not None else {},
                           executed=list(executed),
                           mutate_all=mutate_all)


def _ctx(plan):
    return {
        "plan": plan, "executed": [], "untouched": [],
        "header_hash": "h", "scope_hashes": {}, "store2": None,
        "src": "func a() -> void:\n\tpass\n", "mutants": [],
        "uncovered": [], "test_selection": None, "selection_mode": "line",
        "requested_jobs": 8,
    }


def test_zero_reuse_with_diff_evaluated_still_discloses_keys():
    r = {"tool": "mutation", "ok": True,
         "summary": {"file": "x.gd", "mutants": 2, "killed": 2,
                     "survived": 0, "timeout": 0, "run_errors": 0,
                     "suspect": 0, "invalid_mutants": 0, "kill_rate": 1.0,
                     "budget": 50},
         "failures": []}
    plan = _plan(diff_active=True, reused={})
    executor._inject_one(r, _ctx(plan))
    s = r["summary"]
    assert s.get("resumed") == 0
    assert s.get("diff_skipped") == []
    assert s.get("killed_by_certificates") == []


def test_settled_all_uncovered_with_reuse_is_truthful():
    records = [{"verdict": "uncovered", "id": "u1"},
               {"verdict": "uncovered", "id": "u2"}]
    reuse = {"resumed": 8, "diff_skipped": ["k1", "k2"],
             "killed_by_certificates": [{"id": "k1", "killed_by": []}],
             "retry_total": 2}
    out = executor._settled_all_uncovered("x.gd", records, 10, reuse=reuse)
    s = out["summary"]
    assert s.get("resumed") == 8
    assert s.get("diff_skipped") == ["k1", "k2"]
    assert s.get("killed_by_certificates") == [{"id": "k1", "killed_by": []}]
    assert "all mutation sites" not in s.get("note", "")
    assert "8" in s.get("note", "") and "reused" in s.get("note", "")


def test_settled_all_uncovered_without_reuse_note_unchanged():
    records: list = []
    out = executor._settled_all_uncovered("x.gd", records, 6)
    s = out["summary"]
    assert "all mutation sites fall on lines without mapped tests" \
        in s.get("note", "")
    assert "resumed" not in s
    assert "diff_skipped" not in s


def test_plan_serial_finish_injects_reuse_keys():
    """父层零执行收尾（_plan_serial_finish 产物）必须并入复用披露——
    全复用形态不得丢失 resumed/diff_skipped/证书键。"""
    plan = _plan(diff_active=True,
                 reused={"k1": {"verdict": "killed",
                                "killed_by": [{"test_name": "t"}]},
                         "k2": {"verdict": "killed", "killed_by": None}})
    entries = {"k1": {"verdict": "killed",
                      "killed_by": [{"test_name": "t"}]},
               "k2": {"verdict": "killed", "killed_by": None}}
    disc = planning.reuse_disclosure_from_plan(plan, entries)
    assert disc["resumed"] == 2
    assert sorted(disc["diff_skipped"]) == ["k1", "k2"]
    assert disc["killed_by_certificates"] == [
        {"id": "k1", "killed_by": [{"test_name": "t"}]}]
    assert disc["killed_cert_omitted"] == 1
