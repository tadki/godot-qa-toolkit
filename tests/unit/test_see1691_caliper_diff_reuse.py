"""SEE-1691 §SPEC-004 — `--lines` / `file#lines` 行寻址差分复用。

现状（修前）：`planner._plan_selection` 对显式寻址不查 resume 缓存——
补测后的每轮 `--lines` 都全量重跑（SEE-1683 实测口径）。定案（D-003
③）：行寻址在无失效因素时复用 v2 条目并披露 `diff_skipped`；`--mutation`
单 id 强制重跑契约不变；`--mutate-all` 保留强制全量出口；失效因素
（header / scope / 完整签名 / killer 证书）任一在场即重跑——判定面与
串行路径同一 `plan_diff`（D4 矩阵单源，不另立第二套跳过规则）。

`file#lines` 是 `--lines` 的 `--mutation <file>#<lines>` 同源传参形态
（cli 归一为 args.lines 后走同一 select_lines 通道），复用语义一致。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from godot_qa_toolkit.mutation import planner
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = ("extends RefCounted\n"
       "\n"
       "func add(a, b):\n"
       "\treturn a + b\n"
       "\n"
       "func sub(a, b):\n"
       "\treturn a - b\n")


def _mutants():
    _, _, mutants, scopes = build_manifest(
        SRC, "calc.gd", _collect_mutations(SRC, "calc.gd"))
    return mutants, scopes


def _sids_on(mutants, line: int) -> list[str]:
    out = [m.stable_id for m in mutants if m.line == line]
    if not out:
        raise AssertionError(f"no mutant on line {line}")
    return out


def _entries_for_line(mutants, scopes, line: int, verdict: str,
                      **extra) -> dict:
    return {sid: _entry(mutants, scopes, sid, verdict, **extra)
            for sid in _sids_on(mutants, line)}


def _entry(mutants, scopes, sid: str, verdict: str,
           **extra) -> dict:
    m = next(m for m in mutants if m.stable_id == sid)
    entry = {
        "id": sid, "scope_id": m.scope_id,
        "scope_hash": scopes.get(m.scope_id),
        "line": m.line, "column": m.column, "kind": m.kind,
        "original": m.original, "mutated": m.mutated,
        "verdict": verdict, "reason": "r", "timeout_streak": 0,
    }
    entry.update(extra)
    return entry


def _store(manifest, entries) -> SimpleNamespace:
    return SimpleNamespace(load_manifest=lambda: manifest,
                           load_entries=lambda: entries)


def _plan(store2, mutants, scopes, *, select_lines=None, select_ids=None,
          header_hash="H", mutate_all=False, project_root="/p"):
    prior, reused, _untouched, disc, executed, _uncovered = \
        planner.plan_execution(
            Path("calc.gd"), project_root, mutants, header_hash, scopes, 50,
            "res://tests/", "linux", store2, mutate_all, None,
            select_ids, select_lines, True, None, None, SRC)
    return prior, reused, disc, executed


def test_lines_selection_reuses_killed_entries(monkeypatch):
    """无失效因素：killed 条目复用（diff_skipped 披露），不重跑。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    monkeypatch.setattr(planner, "certificate_valid",
                        lambda kb, root: True)
    # killed 条目必须携带 killed_by 证书（缺失 = cert_missing 保守重跑）
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed",
                                     killed_by=[{"script_path":
                                                 "res://tests/t.gd"}]))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert reused and set(reused) == set(sids), \
        "killed entries must be reused"
    assert disc.get("diff_skipped") == sorted(sids)
    assert executed == [], "reused sites must not re-execute"
    assert disc.get("selected") is True


def test_lines_selection_reruns_survived_entries():
    """survived 永远重跑（红线）——不进 diff_skipped。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "survived"))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert not reused
    assert disc.get("diff_skipped") == []
    assert [m.stable_id for m in executed] == sorted(sids)


def test_lines_selection_reruns_on_header_change():
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    store = _store({"header_hash": "H2", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed"))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4], header_hash="H")
    assert not reused and disc.get("diff_skipped") == []
    assert len(executed) == len(sids)


def test_lines_selection_reruns_on_scope_change():
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    drifted = dict(scopes)
    key = next(iter(drifted))
    drifted[key] = drifted[key] + "-drift"
    store = _store({"header_hash": "H", "scopes": drifted},
                   _entries_for_line(mutants, scopes, 4, "killed"))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert not reused and disc.get("diff_skipped") == []
    assert len(executed) == len(sids)


def test_lines_selection_reruns_on_signature_drift():
    """完整签名五元组漂移 → 拒绝按 id 复用，降级重跑。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    entries = {sid: _entry(mutants, scopes, sid, "killed", line=99,
                           column=1) for sid in sids}
    store = _store({"header_hash": "H", "scopes": scopes}, entries)
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert not reused and disc.get("diff_skipped") == []
    assert len(executed) == len(sids)


def test_lines_selection_reruns_on_invalid_killer_certificate(monkeypatch):
    """killer 证书失效 → 保守重跑（fail-safe 只偏向重跑）。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    monkeypatch.setattr(planner, "certificate_valid",
                        lambda kb, root: False)
    store = _store(
        {"header_hash": "H", "scopes": scopes},
        _entries_for_line(mutants, scopes, 4, "killed",
                          killed_by=[{"script_path": "res://t.gd"}]))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert not reused and disc.get("diff_skipped") == []
    assert len(executed) == len(sids)


def test_mutation_id_still_forces_fresh_execution(monkeypatch):
    """`--mutation` 单 id 契约不变：强制重跑，不查差分（diff_skipped 不落键）。"""
    mutants, scopes = _mutants()
    sid = _sids_on(mutants, 4)[0]
    monkeypatch.setattr(planner, "certificate_valid",
                        lambda kb, root: True)
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed"))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_ids=[sid])
    assert [m.stable_id for m in executed] == [sid]
    assert "diff_skipped" not in disc
    assert not reused


def test_mutate_all_reruns_all_selected():
    """`--mutate-all` 强制全量出口：行寻址下同样全量重跑、零复用。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed"))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4], mutate_all=True)
    assert not reused
    assert "diff_skipped" not in disc
    assert [m.stable_id for m in executed] == sorted(sids)


def test_mutation_id_forces_fresh_even_when_lines_also_set(monkeypatch):
    """`--mutation` 与 `--lines` 同时寻址（CLI 允许的组合：两参数同时
    下发，无互斥拦截）时，单 id 强制重跑语义仍成立——不得经差分复用。
    （harden C4 缺口钉：强制重跑旁路被移除的变异不得存活；条目为
    证书有效的 killed，差分路径本可复用。）"""
    mutants, scopes = _mutants()
    sid = _sids_on(mutants, 4)[0]
    monkeypatch.setattr(planner, "certificate_valid", lambda kb, root: True)
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed",
                                     killed_by=[{"script_path":
                                                 "res://tests/t.gd"}]))
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_ids=[sid], select_lines=[4])
    assert [m.stable_id for m in executed] == [sid]
    assert "diff_skipped" not in disc
    assert not reused


def test_no_prior_manifest_reruns_all():
    mutants, scopes = _mutants()
    store = _store(None, {})
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    assert not reused
    assert "diff_skipped" not in disc
    assert len(executed) == 3


def test_second_addressing_run_diff_skips_via_real_store(tmp_path,
                                                         monkeypatch):
    """端到端 store 形态：真实 ResumeStoreV2 上预置 manifest + killed 条目
    （证书有效），同寻址再跑 diff_skipped > 0。"""
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "tests" / "t.gd").write_text("extends GutTest\n",
                                         encoding="utf-8")
    target = proj / "calc.gd"
    target.write_text(SRC)
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    # 有效 killed 证书：killer 脚本在盘且 sha1/闭包一致
    import hashlib
    from godot_qa_toolkit.mutation.identity import deps_closure_sha1
    script = proj / "tests" / "t.gd"
    cert = [{"test_name": "t1",
             "script_path": "res://tests/t.gd",
             "script_sha1": hashlib.sha1(script.read_bytes()).hexdigest(),
             "deps_sha1": deps_closure_sha1(str(proj),
                                            "res://tests/t.gd")}]
    store = ResumeStoreV2(str(proj), str(target), "res://tests/",
                          binary_kind="linux", identity=None)
    assert store.write_manifest("H", scopes, "src-sha", "calc.gd")
    for sid in sids:
        assert store.record_entry(_entry(mutants, scopes, sid, "killed",
                                         killed_by=cert))
    _prior, reused, disc, executed = _plan(store, mutants, scopes,
                                           select_lines=[4],
                                           project_root=str(proj))
    assert disc.get("diff_skipped") == sorted(sids)
    assert executed == []


def test_lines_intersection_disclosure_unchanged():
    """求交披露（requested/hit/skipped_no_site）与复用披露并存——
    既有键不删不改。"""
    mutants, scopes = _mutants()
    store = _store({"header_hash": "H", "scopes": scopes}, {})
    _prior, _reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4, 7, 999])
    sel = disc.get("lines_selection") or {}
    assert sel.get("requested") == [4, 7, 999]
    assert sel.get("hit") == [4, 7]
    assert sel.get("skipped_no_site") == [999]
    assert disc.get("diff_skipped") == []
    assert len(executed) == 6


# ------------------------------------------------- 返修（Atlas 审查）


@pytest.mark.parametrize("cert_state,expect_rerun", [
    ("valid", False),
    ("missing", True),
    ("invalid", True),
])
def test_dry_run_estimate_matches_real_run_on_cert_states(
        monkeypatch, cert_state, expect_rerun):
    """返修 MEDIUM-2：dry-run 估算与实跑使用同一 killer 证书校验口径——
    证书 missing / 失效两态下 dry-run retry_estimate 必须如实反映重跑面
    （不得按"零执行"误报），valid 态复用一致。"""
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    extra = ({} if cert_state == "missing"
             else {"killed_by": [{"script_path": "res://tests/t.gd"}]})
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed", **extra))
    # 三态共用同一校验口径（与实跑 _plan_selection 同源）：
    monkeypatch.setattr(
        planner, "certificate_valid",
        (lambda kb, root: True) if cert_state == "valid"
        else (lambda kb, root: False))
    dry = planner.dry_run_estimate(
        "calc.gd", [m for m in mutants if m.line == 4], 50, True,
        len([m for m in mutants if m.line == 4]), "/p", "res://tests/",
        "linux", store, False, "H", scopes)
    dry_retry = dry["summary"]["retry_estimate"]
    _prior, reused, disc, executed = _plan(
        store, mutants, scopes, select_lines=[4])
    real_rerun = len(executed)
    if expect_rerun:
        assert dry_retry == real_rerun == len(sids), \
            f"cert {cert_state}: dry={dry_retry} real={real_rerun} " \
            f"(expected {len(sids)})"
        assert disc.get("diff_skipped") == []
    else:
        assert dry_retry == real_rerun == 0, \
            f"cert valid: dry={dry_retry} real={real_rerun} (expected 0)"
        assert disc.get("diff_skipped") == sorted(sids)


def test_dry_run_mutate_all_claims_full_rerun_despite_valid_certs(monkeypatch):
    """--mutate-all 强制全量出口在 dry-run 同样成立（harden C6 缺口钉）：
    manifest 在场且 killed 证书有效时，dry-run 也不得按差分复用计数——
    diff_available=False、retry_estimate == 全量位点数，与实跑
    （test_mutate_all_reruns_all_selected）同口径。"""
    mutants, scopes = _mutants()
    monkeypatch.setattr(planner, "certificate_valid", lambda kb, root: True)
    store = _store({"header_hash": "H", "scopes": scopes},
                   _entries_for_line(mutants, scopes, 4, "killed",
                                     killed_by=[{"script_path":
                                                 "res://tests/t.gd"}]))
    dry = planner.dry_run_estimate(
        "calc.gd", mutants, 50, True, len(mutants), "/p", "res://tests/",
        "linux", store, True, "H", scopes)
    est = dry["summary"]
    assert est["diff_available"] is False, est
    assert est["retry_estimate"] == len(mutants), est
    assert est["executed_estimate"] == min(len(mutants), 50), est
