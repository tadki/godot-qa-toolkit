"""SEE-1754 §SPEC-007：模块级/声明行位点的 load_time 独立归类。

没有测试身份且不可插桩的位点（module-scope / declaration 行）统一披露
``load_time``：在 site_decisions 可追踪；不计入 uncovered、不进入执行数、
不卡 ok 门。可执行 no-mapped 位点（卡尺公平重跑通道）的既有语义不回退。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

from godot_qa_toolkit.mutation.planner import coverage_gate_callback
from godot_qa_toolkit.mutation.sitegate import GateOutcome, decide
from godot_qa_toolkit.mutation.ops import Mutant
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake


def _m(sid: str, line: int) -> Mutant:
    return Mutant(file="x.gd", line=line, column=11, operator="AOR",
                  original="+", mutated="-", kind="AOR"
                  ).with_scope("x.gd::f", 1, sid)


def test_callback_marks_non_instrumentable_line_as_load_time():
    """声明行（不可插桩）→ load_time 标记，不进执行池；可执行 no-mapped
    行仍按既有 no_mapped_tests 判。"""
    cov = coverage_gate_callback(
        mapped_by_line={5: set(), 9: {"res://tests/a.gd"}},
        fold_fn=None, reuse_coverage=None, prefilter=None,
        instrumentable={5, 9})
    decl = _m("d1", 20)      # 不可插桩行
    no_mapped = _m("n1", 5)  # 可插桩但无映射测试
    covered = _m("c1", 9)    # 可插桩且有映射测试
    reasons, pool = cov([decl, no_mapped, covered])
    assert reasons[decl.stable_id] == "load_time"
    assert reasons[no_mapped.stable_id] == "uncovered:no_mapped_tests"
    assert reasons == {} or covered.stable_id not in reasons
    assert pool == [covered]


def test_callback_without_instrumentable_keeps_prior_semantics():
    """未传 instrumentable（= 无映射层判定的入口）行为不回退。"""
    cov = coverage_gate_callback(
        mapped_by_line=None, fold_fn=None, reuse_coverage=None,
        prefilter=None)
    decl = _m("d1", 20)
    reasons, pool = cov([decl])
    assert reasons == {} and pool == [decl]


def test_gate_partitions_load_time_out_of_uncovered():
    """gate 判定：load_time 位点具名单列——不在 uncovered、不进 executed、
    不进差分复用面。"""
    def coverage(remaining):
        reasons, pool = {}, []
        for m in remaining:
            if m.line == 20:
                reasons[m.stable_id] = "load_time"
            elif m.line == 5:
                reasons[m.stable_id] = "uncovered:no_mapped_tests"
            else:
                pool.append(m)
        return reasons, pool

    decl = _m("d1", 20)
    no_mapped = _m("n1", 5)
    covered = _m("c1", 9)
    gate = decide(mutants=[decl, no_mapped, covered], header_hash="h",
                  scopes={}, old_manifest=None, entries={},
                  mutate_all=True, coverage=coverage)
    assert gate.triggers[decl.stable_id] == "load_time"
    assert gate.triggers[no_mapped.stable_id] == "uncovered:no_mapped_tests"
    assert decl not in gate.uncovered
    assert no_mapped in gate.uncovered
    assert decl not in gate.executed
    assert covered in gate.executed
    assert getattr(gate, "load_time", None) == [decl]


def test_gate_outcome_has_load_time_field():
    gate = GateOutcome()
    assert gate.load_time == []


def test_settled_all_uncovered_discloses_load_time():
    """全 uncovered 收尾路径：load_time 位点具名随 summary 披露，uncovered
    计数只含 uncovered。"""
    from godot_qa_toolkit.mutation.executor import _settled_all_uncovered
    decl = _m("d1", 20)
    no_mapped = _m("n1", 5)
    r = _settled_all_uncovered(
        "x.gd",
        [{"id": no_mapped.stable_id, "line": 5, "verdict": "uncovered"}],
        2,
        load_time=[decl])
    s = r["summary"]
    assert s["uncovered"] == 1
    assert s["load_time"]["count"] == 1
    assert s["load_time"]["sites"] == {"d1": 20}


def test_summary_disclosure_shape_via_helper():
    from godot_qa_toolkit.mutation.planner import load_time_disclosure
    decl = _m("d1", 20)
    decl2 = _m("d2", 33)
    disc = load_time_disclosure([decl, decl2])
    assert disc == {"count": 2, "sites": {"d1": 20, "d2": 33}}
    assert load_time_disclosure([]) is None


def test_all_load_time_zero_execution_not_no_sites(tmp_path):
    """§SPEC-030 H2：全 load_time（零执行零复用零 uncovered）不得落
    no_sites——summary 保留 load_time count/sites/site_decisions、note
    具名、零 GUT，不冒充「无位点」。"""
    from godot_qa_toolkit.mutation import runner as mrunner
    disc = {"count": 2, "sites": {"d1": 20, "d2": 33},
            "site_decisions": {"d1": "load_time", "d2": "load_time"}}
    r = runner_batch._execute_planned(
        "x.gd", str(tmp_path), "src", "src", [], [], [], [], [], [],
        {"load_time": disc}, 10, None, None, 60, None, None, 2.0, "h",
        None, True, 2)
    s = r["summary"]
    assert s["load_time"] == disc
    assert "load-time" in s["note"] and "zero GUT" in s["note"]
    assert s["note"] != "no mutation sites"


def test_run_mutation_level_all_load_time_real_wiring(tmp_path,
                                                      monkeypatch):
    """§SPEC-030 H2（二轮）run_mutation 级真实接线：load_time 走生产源
    （plan_execution 返回的 disclosures['load_time']），零执行 → 摘要带
    load_time 且零 GUT——不再落 no_sites。"""
    from godot_qa_toolkit.mutation import runner as mrunner
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    target = proj / "src" / "target.gd"
    target.write_text("extends Node\nvar hp := 1 + 1\n", encoding="utf-8")
    disc = {"count": 2, "sites": {"d1": 2, "d2": 3},
            "site_decisions": {"d1": "load_time", "d2": "load_time"}}

    def fake_plan_execution(*args, **kwargs):
        return ([], [], [], {"load_time": dict(disc)}, [], [])

    monkeypatch.setattr(mrunner, "plan_execution", fake_plan_execution)

    def no_gut(*a, **k):
        raise AssertionError("全 load_time 不得触发任何 GUT 调用")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(no_gut))
    r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                             reuse_coverage=False)
    s = r["summary"]
    assert s.get("load_time") == disc, s
    assert "load-time" in s.get("note", "")
    assert s.get("note") != "no mutation sites"
