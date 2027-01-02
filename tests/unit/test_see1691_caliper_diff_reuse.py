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

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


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
    # SEE-1756 C3：假 manifest 补当前场景哈希（不存在根 = 空集哈希），
    # 使复用语义判定不被一次性 scene_changed 窗口淹没。
    from godot_qa_toolkit.mutation.identity import scene_mount_hash
    if manifest is not None and "scene_hash" not in manifest:
        manifest = {**manifest,
                    "scene_hash": scene_mount_hash("/p", "res://calc.gd")}
    return SimpleNamespace(load_manifest=lambda: manifest,
                           load_entries=lambda: entries)


def _plan(store2, mutants, scopes, *, select_lines=None, select_ids=None,
          header_hash="H", mutate_all=False, project_root="/p"):
    prior, reused, _untouched, disc, executed, _uncovered = \
        planner.plan_execution(
            Path("calc.gd"), project_root, mutants, header_hash, scopes, 50,
            "res://tests/", "linux", store2, mutate_all, None,
            select_ids, select_lines, True, None, None, SRC,
            tests_scripts=["res://tests/t.gd"])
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
    # steer-1：--mutate-all 也过判定函数——site_decisions 单列在场，
    # diff_skipped 恒为空表（零复用语义不变，键形与统一闸一致）。
    assert disc.get("diff_skipped", []) == []
    assert all(not v.startswith("equivalent(")
               for v in (disc.get("site_decisions") or {}).values())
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
    # steer-1：无 manifest（升版首跑）同样过判定函数——零复用语义不变，
    # site_decisions 单列在场。
    assert disc.get("diff_skipped", []) == []
    assert len(disc.get("site_decisions") or {}) == 3
    assert len(executed) == 3


def test_second_addressing_run_diff_skips_via_real_store(tmp_path,
                                                         monkeypatch):
    """端到端 store 形态：真实 ResumeStoreV2 上预置 manifest + killed 条目
    （证书有效），同寻址再跑 diff_skipped > 0。"""
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
    proj = tmp_path / "proj"
    (proj / "tests").mkdir(parents=True)
    (proj / "tests" / "t.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n",
                                         encoding="utf-8")
    target = proj / "calc.gd"
    target.write_text(SRC)
    mutants, scopes = _mutants()
    sids = _sids_on(mutants, 4)
    # 有效 killed 证书：killer 脚本在盘且 sha1/闭包一致
    import hashlib
    from godot_qa_toolkit.mutation.identity import deps_closure_sha1
    script = proj / "tests" / "t.gd"
    # SEE-1728 H 改钉：函数级粒度
    from godot_qa_toolkit.mutation.identity import CERT_SCHEMA, \
        killer_body_sha1
    cert = [{"test_name": "t1",
             "script_path": "res://tests/t.gd",
             "schema": CERT_SCHEMA,
             "killer_sha1": killer_body_sha1(str(proj),
                                             "res://tests/t.gd", "t1"),
             "deps_sha1": deps_closure_sha1(str(proj),
                                            "res://tests/t.gd")}]
    from godot_qa_toolkit.mutation.identity import scene_mount_hash
    store = ResumeStoreV2(str(proj), str(target), "res://tests/",
                          binary_kind="linux", identity=None,
                          scene_hash=scene_mount_hash(str(proj),
                                                      "res://calc.gd"))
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
        "linux", store, False, "H", scopes,
        tests_scripts=["res://tests/t.gd"])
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


# --------------------------------- 返修（Doc 复核 §SPEC-004 口径差）


@pytest.mark.parametrize("mode,expected_real", [
    ("ids", 1),
    ("ids+lines", 1),
    ("lines", 0),
])
def test_dry_run_matches_real_run_on_addressing_face(
        monkeypatch, mode, expected_real):
    """Doc 复核 §SPEC-004：dry-run 与实跑同一寻址口径——`--mutation <id>`
    （含与 `--lines` 同传）强制重跑：即使该 id 有证书有效的 killed 条目，
    估算也不得复用（retry_estimate = 选中位点数，非零）；`--lines` 行寻
    址保持差分复用（估算 0 与实跑零执行一致）。"""
    mutants, scopes = _mutants()
    sid = _sids_on(mutants, 4)[0]
    monkeypatch.setattr(planner, "certificate_valid", lambda kb, root: True)
    store = _store(
        {"header_hash": "H", "scopes": scopes},
        _entries_for_line(mutants, scopes, 4, "killed",
                          killed_by=[{"script_path": "res://tests/t.gd"}]))
    # 复用对照（lines 臂）只用 [4]：全部位点均有 seeded killed 条目
    # （[4,7] 的行 7 位点无条目 → new_site 重跑，与复用语义无关）
    select_ids = [sid] if mode.startswith("ids") else None
    select_lines = [4] if "lines" in mode else None
    # 预览窄化与实跑同一谓词（_dry_run_selected_sites / selection_preview）
    selected, _disc = planner.selection_preview(mutants, select_ids,
                                                select_lines)
    dry = planner.dry_run_estimate(
        "calc.gd", selected, 50, True, len(selected), "/p",
        "res://tests/", "linux", store, False, "H", scopes,
        select_ids=select_ids, select_lines=select_lines,
        tests_scripts=["res://tests/t.gd"])
    dry_retry = dry["summary"]["retry_estimate"]
    _prior, reused, disc, executed = _plan(store, mutants, scopes,
                                           select_ids=select_ids,
                                           select_lines=select_lines)
    assert dry_retry == len(executed), \
        f"{mode}: dry retry_estimate={dry_retry} != real executed " \
        f"{len(executed)} (dry-run 与实跑不一致)"
    if mode == "lines":
        assert dry_retry == 0
        assert disc.get("diff_skipped") == sorted(
            _sids_on(mutants, 4))
    elif mode == "ids+lines":
        # 同传时单 id 强制重跑语义优先：实跑面 = id 位点（--mutation 契约）
        assert [m.stable_id for m in executed] == [sid]
    else:
        # 单 id 强制重跑：实跑不查差分（--mutation 契约），dry-run 同口径
        assert len(executed) == expected_real
        assert "diff_skipped" not in disc


def test_mutation_dry_run_cli_estimates_forced_rerun(tmp_path, monkeypatch):
    """CLI 形态端到端：--mutation 单 id 的 dry-run 报告必须估算强制重跑
    （retry_estimate = 1），不得按证书有效的 killed 条目复用报零。

    store 播种两段式：先跑一次 dry-run 捕获 runner 实际使用的 store 构造
    参数（key 反推脆弱），以同参数重建 store 播种 manifest（header/scope
    取自同源 build_manifest）+ 单 id killed 条目（证书有效）；复用对照臂
    （--lines 同加面应估 0）证明种子被 runner 自己的 key 命中。"""
    import hashlib
    import json as _json

    from godot_qa_toolkit.mutation import runner as mutation_runner
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest
    from godot_qa_toolkit.mutation.truth_select import materialize_selection

    proj, target = _dryrun_project(tmp_path)
    # killer 脚本先于建图在场（tests_face 夹具按 tests/ 树实算）
    script = proj / "tests" / "t.gd"
    script.write_text("extends GutTest\nfunc t1():\n\tpass\n",
                      encoding="utf-8")
    # B08-1 等价适配：行事实账本供面（同线事实集 4→t1、7→t2）。
    from tests.unit.attribution_fixtures import line_facts_map as _lfm
    map_path = _lfm(proj, {"test_a.gd::t1": {"calc.gd": [4]},
                           "test_b.gd::t2": {"calc.gd": [7]}},
                    instrumentable={"calc.gd": [4, 5, 7]})
    src = target.read_text(encoding="utf-8")
    header_hash, _, mutants, scopes = build_manifest(
        src, str(target), _collect_mutations(src, str(target)))
    sid = next(m.stable_id for m in mutants if m.line == 5)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")

    # 段一：捕获 runner dry-run 实际使用的 store 构造参数
    recorded: dict = {}
    orig_init = ResumeStoreV2.__init__

    def _spy_init(self, *a, **k):
        orig_init(self, *a, **k)
        glob = a[2] if len(a) > 2 else k.get("tests_glob")
        if isinstance(glob, str) and "attr-select" in glob:
            recorded["args"], recorded["kwargs"] = a, dict(k)

    monkeypatch.setattr(ResumeStoreV2, "__init__", _spy_init)
    runner_batch.run_mutation(
        str(target), str(proj), budget=10, dry_run=True,
        select_lines=[5], reuse_coverage=False, select_mode="line")
    assert recorded, "runner must construct a selection-scoped resume store"
    monkeypatch.setattr(ResumeStoreV2, "__init__", orig_init)

    # 段二：同参数重建 store 播种（header/scope 与 runner 现算同源）
    seed_store = ResumeStoreV2(*recorded["args"], **recorded["kwargs"])
    # SEE-1728 H 改钉：函数级证书（t1 在选面内的 test_a.gd 里真实存在——
    # SEE-1756 A2：killer 必须在本次选面，证书指向选面脚本）
    from godot_qa_toolkit.mutation.identity import (CERT_SCHEMA,
                                                    killer_body_sha1)
    cert = [{"test_name": "t1",
             "script_path": "res://tests/unit/test_a.gd",
             "schema": CERT_SCHEMA,
             "killer_sha1": killer_body_sha1(
                 str(proj), "res://tests/unit/test_a.gd", "t1"),
             "deps_sha1": __import__(
                 "godot_qa_toolkit.mutation.identity",
                 fromlist=["deps_closure_sha1"]).deps_closure_sha1(
                 str(proj), "res://tests/unit/test_a.gd")}]
    assert seed_store.write_manifest(header_hash, scopes, "src-sha",
                                     _res_rel(proj, target))
    assert seed_store.record_entry(_entry(mutants, scopes, sid, "killed",
                                          killed_by=cert))
    # 复用对照臂：--lines 同加面下种子 killed 条目应被复用——行 5 有两个
    # 孪生位点（1→0 / 1→-1）、仅播种一个 → retry_estimate = 1（复用 1 +
    # 新点 1），证明种子命中 runner 自己的 store key（否则 = 2）
    rc = runner_batch.run_mutation(
        str(target), str(proj), budget=10, dry_run=True,
        select_lines=[5], reuse_coverage=False, select_mode="line")
    assert rc["summary"].get("retry_estimate") == 1, \
        f"control: seeded killed entry must be reused via --lines " \
        f"dry-run (store seeding mismatch?), " \
        f"got {rc['summary'].get('retry_estimate')}"
    # 主判据：--mutation 单 id dry-run 估算强制重跑（=1，非复用 0）
    captured: dict = {}
    orig_estimate = mutation_runner.dry_run_estimate

    def _spy_estimate(*a, **k):
        captured["ids"] = k.get("select_ids")
        return orig_estimate(*a, **k)

    monkeypatch.setattr(mutation_runner, "dry_run_estimate", _spy_estimate)
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10, dry_run=True,
        select_ids=[sid], reuse_coverage=False, select_mode="line")
    assert captured.get("ids") == [sid], \
        "runner must pass --mutation addressing into the estimator"
    est = r["summary"]
    assert est.get("retry_estimate") == 1, \
        f"--mutation dry-run must estimate forced rerun, got {est}"
    assert est.get("executed_estimate") == 1


def _res_rel(proj, target) -> str:
    return str(target.resolve().relative_to(Path(proj).resolve()))


# ---------------------------------- 自包含夹具（S4：测试模块互不 import）


_DRYRUN_SRC = (
    "extends RefCounted\n"
    "\n"
    "func add(a, b):\n"
    "\tvar d = {\n"                              # 4 语句起始（深度 0）
    '\t\t"bonus": 1,\n'                          # 5 续行位点（boundary 1，双子）
    "\t}\n"                                       # 6
    "\treturn a + d[\"bonus\"]\n"               # 7 单行语句（boundary 1，双子）
)


def _dryrun_project(tmp_path):
    """最小真选面工程：tests 树 + gut stub + 续行 SRC + recipe。"""
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc t2() -> void:\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(_DRYRUN_SRC)
    from tests.unit.attribution_fixtures import install_recipe
    install_recipe(proj)
    return proj, target


def _dryrun_map_doc(proj: Path, target: Path,
                    line_to_tests: dict) -> dict:
    """/7 映射夹具（行事实主真值 + 磁盘绑定面，紧凑形态）。"""
    import hashlib

    import tests.unit.attribution_fixtures as attribution_fixtures
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(proj)
    assert error is None, error
    raw = attribution_fixtures.report_recipe_hash(proj)
    pristine = attribution_fixtures.pristine_recipe_hash(proj)
    rel = str(target.resolve().relative_to(proj.resolve()))
    test_to_lines: dict = {}
    for ln, idents in line_to_tests.items():
        for ident in idents:
            test_to_lines.setdefault(ident, {}).setdefault(rel, []).append(ln)
    test_files = {ident: [rel] for ident in test_to_lines}
    face = {}
    for gd in sorted((proj / "tests").rglob("*.gd")):
        face[str(gd.relative_to(proj))] = hashlib.sha256(
            gd.read_bytes()).hexdigest()
    arm = {
        "test_to_files": test_files,
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {rel: sorted(test_files)},
        "file_to_scripts": {},
        "test_to_lines": {k: {r: sorted(v) for r, v in by_rel.items()}
                          for k, by_rel in test_to_lines.items()},
        "script_to_lines": {},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in line_to_tests.items()}},
    }
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(proj), "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {rel: hashlib.sha256(
            target.read_bytes()).hexdigest()},
        "test_verdicts": {},
        "feature_sha256": attribution_fixtures._feature_sha_of(proj),
        "target_files": [rel], "tests_face": face,
        "instrumentable_lines": {rel: sorted(line_to_tests)},
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 1}},
        "notes": [],
    }
