"""SEE-1717 §SPEC-011 — 截断披露（GQT-007/013）。

- dry-run 与实跑在位点数超过 budget 时同场披露 `budget_truncated`、
  `total_sites`、`budget`、`executed_estimate`/`executed`；
- 未截断时不得新增任何键（stdout 相对基点逐字节不变）。
"""


from __future__ import annotations


from pathlib import Path

from godot_qa_toolkit.mutation import diffengine
from godot_qa_toolkit.mutation import planner
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""


def _mutants_for(src: str, name: str):
    raw = _collect_mutations(src, name)
    header, spans, mutants, scopes = build_manifest(src, name, raw)
    return header, spans, mutants, scopes


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir(parents=True)
    return root


def test_dry_run_estimate_marks_truncation(tmp_path):
    root = _project(tmp_path)
    header, spans, mutants, scopes = _mutants_for(SRC, "trunc-dry.gd")
    assert len(mutants) > 1, "fixture must yield several sites"
    est = planner.dry_run_estimate(
        "trunc-dry.gd", mutants, budget=1, scoped=True,
        total_sites=len(mutants), project_root=str(root),
        tests_glob=None, binary_kind=None, resume2_store=None,
        mutate_all=False, header_hash=header, scope_hashes=scopes)
    s = est["summary"]
    assert s.get("budget_truncated") is True
    assert s.get("budget") == 1
    assert s.get("total_sites") == len(mutants)
    assert s.get("executed_estimate") == 1


def test_dry_run_estimate_no_truncation_adds_no_keys(tmp_path):
    root = _project(tmp_path)
    header, spans, mutants, scopes = _mutants_for(SRC, "trunc-dry2.gd")
    est = planner.dry_run_estimate(
        "trunc-dry2.gd", mutants, budget=500, scoped=True,
        total_sites=len(mutants), project_root=str(root),
        tests_glob=None, binary_kind=None, resume2_store=None,
        mutate_all=False, header_hash=header, scope_hashes=scopes)
    s = est["summary"]
    assert "budget_truncated" not in s
    assert "budget" not in s


def test_budget_on_retry_truncation_flag_surfaces(tmp_path):
    """实跑侧：budget_on_retry 截断发生时 budget_truncation_flag 为真；
    未截断为假（披露键由调用方按旗标条件落 summary）。"""
    retry = [f"id-{i}" for i in range(5)]
    executed, untouched = diffengine.budget_on_retry(retry, 2)
    assert len(executed) == 2
    assert diffengine.budget_truncation_flag(len(retry), 2) is True
    executed_full, _ = diffengine.budget_on_retry(retry, 50)
    assert len(executed_full) == 5
    assert diffengine.budget_truncation_flag(len(retry), 50) is False


def test_budget_equal_to_sites_is_not_truncation():
    """边界（Harden §SPEC-009 补钉）：位点数恰好等于 budget 不算截断
    ——`>` 与 `>=` 的负对照；恰好放行全部位点时也不留下 untouched。"""
    assert diffengine.budget_truncation_flag(5, 5) is False
    executed, untouched = diffengine.budget_on_retry(
        [f"id-{i}" for i in range(5)], 5)
    assert len(executed) == 5
    assert untouched == []


def test_real_run_truncation_summary_carries_executed():
    """M-2（Leader 复核）：正式跑无 manifest 首跑（差分不披露）时，截断
    summary 仍须同场 budget_truncated / total_sites / executed。"""
    from types import SimpleNamespace

    from godot_qa_toolkit.mutation import executor

    plan = SimpleNamespace(diff_active=False, reused={}, executed=[],
                           mutate_all=False)
    header, spans, mutants, scopes = _mutants_for(SRC, "trunc-real.gd")
    ctx = {
        "plan": plan, "executed": list(mutants[:2]), "untouched": [],
        "header_hash": "h", "scope_hashes": {}, "store2": None,
        "src": SRC, "mutants": [], "uncovered": [], "test_selection": None,
        "selection_mode": "line", "requested_jobs": None,
        "budget_truncated": True, "total_sites": 133,
    }
    s: dict = {"file": "x.gd"}
    executor._inject_selection_block(s, ctx)
    assert s.get("budget_truncated") is True
    assert s.get("total_sites") == 133
    assert s.get("executed") == 2
