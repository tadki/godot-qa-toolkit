"""SEE-1756 A7/§SPEC-009：「执行还是跳过」固定判定顺序（sitegate 单源）。

钉死的语义：
- 每个因素各有一条用例，断言该位点的判定只落在预期的那一步、
  site_decisions 里只有一个值；
- 等价位点即使上轮已杀也不进复用集合；
- 预算截断判 budget_untouched（判过即停的最后一段）；
- 卡尺 `--mutation` 指向等价位点 → 具名失败 + 提示关总开关。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import equivalent as EQ
from godot_qa_toolkit.mutation.sitegate import (
    EquivalentAddressedError,
    decide,
    decide_forced,
)


def _real_system_record():
    """真实 query_file 产物：在含系统规则位点的源上询问一次，取其匹配
    记录（形态与产物一致：source + id，无 entry）。"""
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest
    src = "func calc(a, b):\n\treturn 5 + 0\n"
    _, _, tagged, scopes = build_manifest(
        src, "x.gd", _collect_mutations(src, "x.gd"))
    result = EQ.query_file("/p", src, tagged, scopes=scopes)
    sid = next(sid for sid, info in result.matches.items()
               if info.get("source") == "system")
    return sid, result.matches[sid]

SRC = "func add(a, b):\n\treturn a + b\n"


def _mutants():
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest
    _, _, tagged, scopes = build_manifest(SRC, "x.gd",
                                          _collect_mutations(SRC, "x.gd"))
    return tagged, scopes


MANIFEST = {"header_hash": "H", "scopes": {}, "scene_hash": "sc"}


def _gate(mutants, scopes, *, equivalent=None, uncovered=None, budget=None,
          prior=None):
    entries = prior or {}
    def _coverage(remaining):
        reasons = {m.stable_id: "uncovered:not_covered"
                   for m in (uncovered or [])}
        covered = [m for m in remaining
                   if m.stable_id not in {u.stable_id for u in (uncovered or [])}]
        return reasons, covered
    gate = decide(
        mutants=mutants, header_hash="H", scopes=scopes,
        old_manifest=dict(MANIFEST, scopes=scopes), entries=entries,
        equivalent=equivalent, mutate_all=False, addressed=False,
        cert_validator=None, face_digest="f", selection_scripts=None,
        face_complete=True, scene_hash="sc", coverage=_coverage,
        budget=budget)
    return gate


class TestFixedOrder:
    def test_equivalent_only_judged_there(self):
        mutants, scopes = _mutants()
        m0 = mutants[0]
        _sid, rec = _real_system_record()
        gate = _gate(mutants, scopes, equivalent={m0.stable_id: rec})
        assert gate.triggers[m0.stable_id] == "equivalent(system:" + rec["id"] + ")"
        assert all(m0.stable_id not in gate.executed
                   for m in [0])  # noqa
        assert m0.stable_id not in gate.reused
        assert len([v for v in gate.triggers.values()
                    if v.startswith("equivalent")]) == 1

    def test_uncovered_judged_before_diff(self):
        mutants, scopes = _mutants()
        m0 = mutants[0]
        gate = _gate(mutants, scopes, uncovered=[m0])
        assert gate.triggers[m0.stable_id] == "uncovered:not_covered"
        assert gate.uncovered == [m0]

    def test_reuse_judged_after_coverage(self):
        """无覆盖因素在场的位点不进差分（判过即停）；覆盖在场的进复用。"""
        mutants, scopes = _mutants()
        m0 = mutants[0]
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r", "scope_hash":
            scopes.get(m.scope_id),
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by_nontermination": True, "face_digest": "f"}
            for m in mutants}
        gate = _gate(mutants, scopes, uncovered=[m0], prior=prior)
        assert gate.triggers[m0.stable_id] == "uncovered:not_covered"
        others = [m for m in mutants if m is not m0]
        assert all(gate.triggers[m.stable_id] == "reused:nontermination_killed"
                   for m in others)

    def test_equivalent_site_not_reused_even_if_prior_killed(self):
        mutants, scopes = _mutants()
        m0 = mutants[0]
        prior = {m.stable_id: {
            "verdict": "killed", "reason": "r",
            "scope_hash": scopes.get(m.scope_id),
            "line": m.line, "column": m.column, "kind": m.kind,
            "original": m.original, "mutated": m.mutated,
            "killed_by_nontermination": True, "face_digest": "f"}
            for m in mutants}
        _sid, rec = _real_system_record()
        gate = _gate(mutants, scopes, equivalent={m0.stable_id: rec},
                     prior=prior)
        assert m0.stable_id not in gate.reused
        assert gate.triggers[m0.stable_id].startswith("equivalent(")

    def test_budget_untouched_is_last_stage(self):
        mutants, scopes = _mutants()
        gate = _gate(mutants, scopes, budget=len(mutants) - 1)
        untouched_ids = {m.stable_id for m in gate.untouched}
        assert len(untouched_ids) == 1
        sid = next(iter(untouched_ids))
        assert gate.triggers[sid] == "budget_untouched"
        # R3：执行位点保留其差分触发器（new_site 等），非 budget_untouched
        # 且非沿用/等价/未覆盖的位点全部进入执行面
        run_intents = [v for sid, v in gate.triggers.items()
                       if sid not in untouched_ids]
        assert all(v == "new_site" for v in run_intents)


class TestAddressing:
    def test_mutation_targeting_equivalent_site_fails_named(self):
        mutants, _scopes = _mutants()
        m0 = mutants[0]
        with pytest.raises(EquivalentAddressedError) as ei:
            _sid, rec = _real_system_record()
            decide_forced([m0], {m0.stable_id: rec})
        assert "GQT_MUTATION_EQUIVALENCE=0" in str(ei.value)

    def test_mutation_non_equivalent_passes(self):
        mutants, _scopes = _mutants()
        executed, _extra = decide_forced(mutants[:1], {})
        assert len(executed) == 1


class TestUncoveredSingleStep:
    def test_no_mapped_and_not_covered_same_gate_step(self):
        """M6：映射层的「无映射测试」与覆盖投影的「未覆盖」在判定函数的
        同一步判——两种 uncovered 触发器都从 coverage 注入回调产出。"""
        mutants, scopes = _mutants()
        m0 = mutants[0]
        reasons = {m0.stable_id: "uncovered:no_mapped_tests"}
        covered = [m for m in mutants if m is not m0]
        gate = decide(
            mutants=mutants, header_hash="H", scopes=scopes,
            old_manifest=None, entries={}, equivalent=None, mutate_all=False,
            coverage=lambda remaining: (reasons, covered))
        assert gate.triggers[m0.stable_id] == "uncovered:no_mapped_tests"
        assert all(v != "uncovered:not_covered"
                   for v in gate.triggers.values()), "无双重 uncovered 判定"

    def test_budget_only_inside_gate(self):
        """M7：预算段只在判定函数里落——budget_untouched / executed 由
        gate 触发器承载，调用方不再补写。"""
        mutants, scopes = _mutants()
        gate = _gate(mutants, scopes, budget=2)
        assert sum(1 for v in gate.triggers.values()
                   if v == "budget_untouched") == len(mutants) - 2
        # R3：执行位点保留 new_site 等差分触发器（词表细化）
        untouched = {sid for sid, v in gate.triggers.items()
                     if v == "budget_untouched"}
        assert all(gate.triggers[sid] == "new_site"
                   for sid in gate.triggers if sid not in untouched)
