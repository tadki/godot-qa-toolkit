"""SEE-1738 R2-返修 A —— 热一次 + 冷一次必须落在**同一个选面域**。

热腿（常驻通道）的卡住登记与它的冷重跑行必须同域（选面键 + 选法），否则
「同一位点两次未被判成瞬时的卡住即确认」（§SPEC-023(a)/(c)）在脚本清单
选法下不成立——两条行分属目录键与脚本清单键，不合并。

本用例走**真实的热通道代码路径**：`run_worker_legs`（生产编排）→ 热腿
超时且会话致命的恢复分支 → `_wb_cold` → `_run_single_mutant_with_recheck`
（真实复核与登记）→ `hang_registry`。替身只在引擎腿边界（`_run_single_
mutant`）与常驻会话（脚本化会话），与 K 侧既有用例同款。

修前读数（`c1f17f0`）：热行 face 是目录键、冷行是脚本清单键 → 两域各
1 条、不确认；修后：热行与冷行同为脚本清单键 → 同一域 2 条 → 判击杀。
"""


from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


from godot_qa_toolkit.gutexec.resident import WorkerLegResult  # noqa: E402
from godot_qa_toolkit.mutation import hang_registry, runner  # noqa: E402
from godot_qa_toolkit.mutation import worker_channel  # noqa: E402
from godot_qa_toolkit.mutation.ops import Mutant  # noqa: E402

FACE = "res://tests/"
SCRIPTS = ["res://tests/test_a.gd"]


def _mutant(i: int = 1) -> Mutant:
    return Mutant(file="x.gd", line=2, column=10, operator="+",
                  original="+", mutated="-", kind="AOR", scope_id="f",
                  n=i, stable_id=f"x.gd#f#{i}")


class _FakeSession:
    """脚本化会话：第一条腿返回「热超时且会话致命」，其余返回 ok 腿。"""

    def __init__(self, hot: WorkerLegResult) -> None:
        self.hot = hot
        self.dead = False
        self.dead_reason = ""
        self.closed = 0
        self.canary_notes = 0

    def close(self) -> None:
        self.closed += 1
        self.dead = False

    def run_leg(self, leg, *a, **k) -> WorkerLegResult:
        r = self.hot
        self.hot = WorkerLegResult(leg=leg, hash_ok=True, gut_ran=True,
                                   reload={}, ok=True)
        if getattr(r, "fatal", False):
            self.dead = True
            self.dead_reason = r.fatal_reason
        return r

    def note_canary(self) -> None:
        self.canary_notes += 1


def test_hot_then_cold_hang_shares_face_domain(tmp_path, monkeypatch):
    hang_registry.reset_local()
    hang_registry.configure(str(tmp_path), "run-a")
    hot = WorkerLegResult(leg=0, hash_ok=True, gut_ran=False, reload={},
                          fatal=True, timeout=True, ok=False,
                          fatal_reason="leg 0 response timeout — "
                                       "worker hang unrecoverable")
    sessions: list = []

    def _factory(*a, **k):
        s = _FakeSession(hot)
        sessions.append(s)
        return s

    # 外部腿条件：冷通道腿报超时（TimeoutExpired）→ 真身复核与卡住登记跑两次。
    import subprocess as _sp
    from types import SimpleNamespace as _NS

    def _leg(req):
        raise _sp.TimeoutExpired(cmd=["godot"], timeout=req.timeout_s)

    slot_dir = tmp_path / "cold-slot"
    slot_dir.mkdir()
    (slot_dir / "x.gd").write_text("extends Node\nvar v = a + b\n", encoding="utf-8")
    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    orig = worker_channel.WorkerSession
    worker_channel.WorkerSession = _factory
    recorded: list = []

    def _cold(m, seq):
        # 真实冷重跑口径（含真实复核与卡住登记），脚本清单选法。
        return worker_channel._wb_cold(
            m, seq, path=str(slot_dir / "x.gd"), project_root=str(tmp_path),
            original_src="extends Node\nvar v = a + b\n", tests_glob=FACE,
            baseline_failures=set(), baseline_dirty=False, slot=_NS(root=str(slot_dir)),
            auto_name="", ownership_fn=None, target_rel="x.gd",
            target_res="res://x.gd", direct_scripts=SCRIPTS,
            red_pairs=None, scope_hash="h1")

    def _record(m, verdict, elapsed_s=0.0):
        recorded.append((m.stable_id, verdict))

    try:
        pairs, _fatals = worker_channel.run_worker_legs(
            [_mutant(1)],
            type("Slot", (), {"root": str(tmp_path),
                              "project_root": str(tmp_path)})(),
            "x.gd", "res://x.gd", ("res://x.gd",), "linux", FACE,
            inject_fn=lambda m: ("sha-" + m.stable_id, None),
            cold_runner=_cold, record_fn=_record,
            classify_fn=lambda m, leg: {"verdict": "killed",
                                        "reason": "worker",
                                        "id": m.stable_id},
            leg_timeout_s=10, kill_bail=True, tests_scripts=SCRIPTS,
            scopes={"f": "h1"})
        rows = hang_registry.rows()
    finally:
        worker_channel.WorkerSession = orig
        hang_registry.reset_local()

    assert pairs, "热腿后必须经冷重跑出终态"
    final = pairs[0][1]
    assert final.get("verdict") == "killed", final
    assert final.get("killed_by_nontermination") is True, final

    hot_rows = [r for r in rows if r.get("channel") == "worker_hot"]
    cold_rows = [r for r in rows if r.get("channel") == "cold"]
    assert hot_rows and cold_rows, rows
    # 热行与冷行必须同域（face + selection + scope + target）。
    def _domain(r):
        return (r.get("face"), r.get("selection"),
                r.get("scope_hash"), r.get("target"))
    domains = {_domain(r) for r in rows}
    assert len(domains) == 1, (
        "热一次 + 冷一次必须落在同一个选面域（R2-返修 A）："
        + repr(sorted(domains, key=repr)))
    assert hot_rows[0]["face"].startswith("scripts:"), (
        "热行必须用冷重跑的选面键（脚本清单）："
        f"{hot_rows[0]['face']!r}")
    assert hot_rows[0]["selection"] == "scripts"


def test_legs_resolve_transient_guard(tmp_path):
    """§SPEC-023(b)/R2-返修 D：只有冷重跑正常跑完才把热卡住记瞬时；
    run_error（通道失信）与不终止击杀都保持悬着。"""
    from types import SimpleNamespace
    from godot_qa_toolkit.mutation import hang_registry
    hang_registry.reset_local()
    hang_registry.configure(str(tmp_path), "run-a")
    m = SimpleNamespace(stable_id="s#0", scope_id="sc")
    row = hang_registry.record(
        m, channel="worker_hot", selection="scripts",
        face="scripts:a", scope_hash="h", target="res://x.gd")
    worker_channel._legs_resolve_transient_if_clean(
        row, {"verdict": "run_error"})
    assert [r["outcome"] for r in hang_registry.rows()] == ["pending"]
    worker_channel._legs_resolve_transient_if_clean(
        row, {"verdict": "killed", "killed_by_nontermination": True})
    assert [r["outcome"] for r in hang_registry.rows()] == ["pending"]
    worker_channel._legs_resolve_transient_if_clean(
        row, {"verdict": "killed"})
    assert [r["outcome"] for r in hang_registry.rows()] == ["transient"]
    hang_registry.reset_local()
