"""SEE-1823 QA HIGH-1：写回与紧接复检共享同一批 env_subkey 快照的
回归钉（纯进程内，无真引擎/子进程；只走公开入口）。

机理：env_subkey 的 common.godot.version 来自 `godot --version` 探针
（`measurement/env_subkey.py::_godot_version`：探针失败得 "unknown"、
成功才进程内缓存）。修复前 `_settle_ledger_for_refresh` 内
`ingest_writeback` 与紧接的 `_evaluate_fresh` 各起一套 env 求值 memo，
`refresh_ledger_round` 的写回与 `state2 = evaluate_ledger` 亦然：写回
那次探针瞬态失败得 "unknown"、复检那次成功得真实版本 → 刚写回的记录
立刻被 env_changed 自检判 stale → `ledger_round_fail` 假失败。
修复后同批共用一份批快照（局部 memo，ADR-0031 决策 4「写回同批同
口径」），该（臂，车道）只求值一次且不再自检误杀；且共享快照不锁死
跨轮——健康环境的下一轮读门仍把 "unknown" 判为环境漂移并可正常续新。
"""

from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import map_contract, ledger_renew

from tests.unit.test_see1794_ledger_projection import _doc
from tests.unit.test_see1794_ledger_read_api import (
    _fresh_doc,
    _proj as _read_proj,
)
from tests.unit.test_see1794_ledger_reconcile import _proj

_IDENT = "res://tests/unit/test_a.gd::test_a"


def _transient_env_stub(monkeypatch, transient: dict):
    """探针瞬态桩：`transient["on"]` 时 godot 版本求值得 "unknown"。"""
    real_env = toolchain_face.env_subkeys

    def _env(root, arm, lane):
        env = real_env(root, arm, lane)
        if transient["on"]:
            env["common"]["godot"]["version"] = "unknown"
        return env

    monkeypatch.setattr(toolchain_face, "env_subkeys", _env)


def _transient_writeback_window(monkeypatch, transient: dict) -> None:
    """仅在 ingest_writeback 执行窗口内让探针瞬态失败（模拟写回当刻
    `godot --version` 探针偶发失败、随后恢复健康的真实形态）。"""
    real_wb = li.ingest_writeback

    def _wb(*args, **kwargs):
        transient["on"] = True
        try:
            return real_wb(*args, **kwargs)
        finally:
            transient["on"] = False

    monkeypatch.setattr(li, "ingest_writeback", _wb)


def test_settle_writeback_and_recheck_share_env_snapshot(tmp_path,
                                                         monkeypatch):
    """写回批共享 env 快照（B08-3a 改钉公开 li.ingest_writeback + 读门）：
    写回时探针瞬态得 unknown 写入记录；同批 memo provider 复检 fresh 不误杀；
    下一健康轮读门识别 expected=unknown 漂移并可正常续新。"""
    proj = _read_proj(tmp_path)
    doc = _fresh_doc(proj)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")

    real_env = toolchain_face.env_subkeys
    counts: dict = {}
    memo: dict = {}

    def _counting_env(root, arm, lane):
        key = (arm, lane)
        if key not in counts:
            counts[key] = 0
        counts[key] += 1
        env = real_env(root, arm, lane)
        env["common"]["godot"]["version"] = "unknown"
        return env

    def _provider(root, arm, lane):
        key = (arm, lane)
        if key not in memo:
            memo[key] = _counting_env(root, arm, lane)
        return memo[key]

    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}),
                        env_subkey_provider=_provider)
    assert counts and all(v == 1 for v in counts.values()), counts
    state_same = ledger_gate.records_state(str(proj), provider=_provider)
    assert state_same["fresh"] is True, state_same
    # 共享快照不锁死跨轮：健康环境的下一轮读门把 "unknown" 识别为环境
    # 子键漂移（expected=unknown / actual=真实版本），可正常走续新。
    state, plan = ledger_gate.evaluate_ledger(str(proj))
    assert state["fresh"] is False
    env_mm = [m for m in state["mismatches"]
              if m.get("kind") == "env_subkey"]
    assert len(env_mm) == 2, env_mm
    assert {m["identity"] for m in env_mm} == {
        "res://tests/unit/test_a.gd::test_a",
        "res://tests/unit/test_a.gd"}
    assert all(m["field"] == "common.godot.version" for m in env_mm)
    assert all(m["expected"] == "unknown" for m in env_mm)
    assert all(m["actual"] not in ("unknown", "", None) for m in env_mm)
    assert plan.would_refresh is not None


def test_ledger_round_writeback_and_recheck_share_env_snapshot(
        tmp_path, monkeypatch):
    """账本路径单轮续新（公开 refresh → refresh_ledger_round）：写回批
    探针瞬态失败得 unknown，紧接 state2 复检不得据此误杀刚续新写完的
    记录。"""
    from godot_qa_toolkit.measurement import increment as incr_mod

    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=[_IDENT])
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    # 触发一轮真实续新：测试脚本内容变化 → 记录输入过期（增量腿重跑）
    ta = proj / "tests" / "unit" / "test_a.gd"
    ta.write_text(ta.read_text(encoding="utf-8") + "# drift\n",
                  encoding="utf-8")
    transient = {"on": False}
    _transient_env_stub(monkeypatch, transient)
    _transient_writeback_window(monkeypatch, transient)

    def _stub_increment(project_root, targets, recipe, baseline_path,
                        changed_files, out_path, *, plan=None, **kw):
        base = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        base["increment"] = {
            "mode": "incremental", "reason": None, "changed_files": {},
            "rerun_scripts": sorted(plan.inputs.gut_rerun),
            "dropped_scripts": sorted(plan.inputs.gut_dropped),
            "rerun_sources": {},
            "gherkin_rerun_features": sorted(plan.inputs.feature_rerun),
            "gherkin_dropped_features": sorted(
                plan.inputs.feature_dropped),
            "increments_since_full": 1, "event_counts_stale": True,
            "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
            "rerun_executions": []}
        Path(out_path).write_text(
            json.dumps(base, ensure_ascii=False), encoding="utf-8")
        return {"mode": "incremental"}

    monkeypatch.setattr(incr_mod, "run_attribution_increment",
                        _stub_increment)
    from godot_qa_toolkit.attrmap import map_read
    from types import SimpleNamespace
    monkeypatch.setattr(
        map_read, "view_from_doc",
        lambda r, doc, map_path="": SimpleNamespace(project_root=r, map_path=map_path))
    snap_version = toolchain_face.env_subkeys(
        str(proj), "gut_full", "test")["common"]["godot"]["version"]
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True
    from godot_qa_toolkit.attrmap import ledger_store as ls
    heads_now = ls.read_heads(str(proj))
    ptr0 = next(iter(heads_now["method_heads"].values()))
    rec0 = ls.read_object(str(proj), ptr0)
    assert rec0["env_subkey"]["common"]["godot"]["version"] == snap_version, (rec0["env_subkey"], snap_version)


def test_round_recheck_shares_batch_env_when_transient_at_round_start(
        tmp_path, monkeypatch):
    """共享批快照的另一形态（Harden A5）：探针瞬态自本轮判据首次求值起
    就在场（round 起始 evaluate_ledger 即得 "unknown"）时，末次 state2
    复检必须复用同一批快照——若断开共享重新求值（得真实版本），刚按
    "unknown" 写回的记录会被 env_changed 误杀。"""
    from godot_qa_toolkit.measurement import increment as incr_mod

    proj = _proj(tmp_path)
    doc = _doc(proj, gut_idents=[_IDENT])
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    # 触发一轮真实续新：测试脚本内容变化 → 记录输入过期（增量腿重跑）
    ta = proj / "tests" / "unit" / "test_a.gd"
    ta.write_text(ta.read_text(encoding="utf-8") + "# drift\n",
                  encoding="utf-8")
    # 瞬态自本轮开始即在场，直到 ingest_writeback 窗口结束才恢复健康：
    # 轮起始判据求值、增量腿复评、写回全部得 "unknown"，末次 state2
    # 复检时环境已恢复（真实版本）——共享快照必须仍判同批一致。
    transient = {"on": True}
    _transient_env_stub(monkeypatch, transient)
    _transient_writeback_window(monkeypatch, transient)

    def _stub_increment(project_root, targets, recipe, baseline_path,
                        changed_files, out_path, *, plan=None, **kw):
        base = json.loads(Path(baseline_path).read_text(encoding="utf-8"))
        base["increment"] = {
            "mode": "incremental", "reason": None, "changed_files": {},
            "rerun_scripts": sorted(plan.inputs.gut_rerun),
            "dropped_scripts": sorted(plan.inputs.gut_dropped),
            "rerun_sources": {},
            "gherkin_rerun_features": sorted(plan.inputs.feature_rerun),
            "gherkin_dropped_features": sorted(
                plan.inputs.feature_dropped),
            "increments_since_full": 1, "event_counts_stale": True,
            "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
            "rerun_executions": []}
        Path(out_path).write_text(
            json.dumps(base, ensure_ascii=False), encoding="utf-8")
        return {"mode": "incremental"}

    monkeypatch.setattr(incr_mod, "run_attribution_increment",
                        _stub_increment)
    from godot_qa_toolkit.attrmap import map_read
    from types import SimpleNamespace
    monkeypatch.setattr(
        map_read, "view_from_doc",
        lambda r, doc, map_path="": SimpleNamespace(project_root=r, map_path=map_path))
    snap_version = toolchain_face.env_subkeys(
        str(proj), "gut_full", "test")["common"]["godot"]["version"]
    out = ledger_renew.refresh_ledger_round(str(proj), [], 60)
    assert out["fresh"] is True
    from godot_qa_toolkit.attrmap import ledger_store as ls
    heads_now = ls.read_heads(str(proj))
    ptr0 = next(iter(heads_now["method_heads"].values()))
    rec0 = ls.read_object(str(proj), ptr0)
    assert rec0["env_subkey"]["common"]["godot"]["version"] == snap_version, (rec0["env_subkey"], snap_version)
