"""SEE-1756 A5：连续超时计数并入卡住登记表——旧机制与其判断不再存在。

钉死的语义：
- timeout_pinned / streak / 毒窗口计数三件套从 diffengine 物理删除；
- 旧库带 timeout_pinned 的位点按未知 verdict 处理，执行一次（重跑）；
- 卡住判定唯一来源是 hang_registry（两次未判成瞬时的卡住即击杀），
  条目不再携带 timeout_streak / pinned_confirmed 字段；
- 报告/进度/聚合面不再有 timeout_pinned 档。
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import godot_qa_toolkit.mutation.diffengine as diffengine
from godot_qa_toolkit.mutation.diffengine import (
    RETRY_VERDICTS,
    SKIP_VERDICTS,
    make_entry,
    plan_diff,
)
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.progress import _VERDICT_FIELD
from godot_qa_toolkit.mutation.runhelp import _tally
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = ("func add(a, b):\n"
       "\treturn a + b\n")


def _mutants():
    _, _, tagged, _ = build_manifest(SRC, "x.gd",
                                     _collect_mutations(SRC, "x.gd"))
    return tagged


def _first(mutants):
    return mutants[0]


MANIFEST = {"header_hash": "H", "scopes": {"func:add": "S1"}}


def _plan(prior_verdict: str, **extra):
    m = _first(_mutants())
    prior = {m.stable_id: {
        "verdict": prior_verdict, "reason": "r", "scope_hash": "S1",
        "line": m.line, "column": m.column, "kind": m.kind,
        "original": m.original, "mutated": m.mutated,
        "face_digest": "face-1", **extra}}
    return plan_diff("H", {"func:add": "S1"}, MANIFEST, _mutants(), prior,
                     face_digest="face-1", face_complete=True)


class TestLegacyVocabularyRetired:
    def test_retry_vocabulary_has_no_legacy_bucket(self):
        assert SKIP_VERDICTS == frozenset(
            {"killed", "suspect", "invalid_mutant"})
        assert RETRY_VERDICTS == frozenset({"survived", "timeout", "run_error"})

    def test_streak_machinery_physically_removed(self):
        for name in ("streak_for", "apply_timeout_streaks",
                     "prior_timeout_streak", "is_poison_window",
                     "D5_TIMEOUT_PINNED_N", "D5_POISON_MIN_COUNT",
                     "D5_POISON_RATIO", "StreakOutcome"):
            assert getattr(diffengine, name, None) is None, name

    def test_entry_has_no_streak_fields(self):
        m = _first(_mutants())
        entry = make_entry(m, {"verdict": "timeout", "reason": "hung",
                               "pinned_confirmed": True},
                           "timeout", {"func:add": "S1"}, 0.0)
        assert entry["verdict"] == "timeout"
        assert "timeout_streak" not in entry
        assert "pinned_confirmed" not in entry


class TestLegacyEntriesExecuteOnce:
    def test_timeout_pinned_entry_reruns(self):
        """旧库 timeout_pinned 位点升级后按普通位点执行一次（不沿用）。"""
        plan = _plan("timeout_pinned")
        sid = _first(_mutants()).stable_id
        assert sid not in plan.reused
        assert plan.triggers[sid] == "retry:unknown_verdict:timeout_pinned"

    def test_confirmed_timeout_pinned_entry_reruns(self):
        """旧「确认后免跑」通道不复存在——带 pinned_confirmed 也不沿用。"""
        plan = _plan("timeout_pinned", pinned_confirmed=True)
        sid = _first(_mutants()).stable_id
        assert sid not in plan.reused

    def test_timeout_still_reruns(self):
        plan = _plan("timeout")
        sid = _first(_mutants()).stable_id
        assert plan.triggers[sid] == "retry:timeout"

    def test_nontermination_reuse_survives_merge(self):
        """卡住登记表判杀的沿用是唯一保留的不终止复用通道。"""
        plan = _plan("killed", killed_by_nontermination=True)
        sid = _first(_mutants()).stable_id
        assert sid in plan.reused
        assert plan.triggers[sid] == "reused:nontermination_killed"


class TestReportAndProgressNoLegacyBucket:
    def test_tally_has_five_buckets(self):
        results = [
            {"verdict": "killed"}, {"verdict": "survived"},
            {"verdict": "timeout"}, {"verdict": "run_error"},
            {"verdict": "suspect"}, {"verdict": "invalid_mutant"},
        ]
        assert _tally(results) == (1, 1, 1, 1, 1)

    def test_progress_fields_have_no_legacy_bucket(self):
        assert "timeout_pinned" not in _VERDICT_FIELD
        assert "timeout_pinned" not in _VERDICT_FIELD.values()

    def test_nontermination_record_is_killed_with_registry_flag(self):
        """两次卡住的击杀按 killed 落库（killed_by_nontermination 标记），
        不存在第二套「卡死标签」档位。"""
        import inspect
        from godot_qa_toolkit.mutation import runner
        src = inspect.getsource(runner._nontermination_kill)
        assert '"killed"' in src
        assert "timeout_pinned" not in src
