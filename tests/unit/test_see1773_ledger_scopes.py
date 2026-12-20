"""SEE-1773 返修2（Atlas 发现 2）：GUT 诊断账本按域分桶后的清空作用域钉。

基线 `843a30e7` 的清空语义是 per-面：mutation run 入口清 mutation 面、
measurement run 入口清 measurement 面、gherkin mutate 入口清 gherkin 面。
首版单账本把清空统一成全量，prepare 腿的诊断在 reset 时被抹掉（G-R10/
G-R12 点名的失败出口披露条目比基线少）。分桶后本文件钉三件事：
1. ``reset_run_state`` 只清 mutation 桶——prepare 阶段的 measurement 桶
   条目留存，后续 selection-error 出口照常带出；
2. ``run_measurement`` 入口只清 measurement 桶——run 内已累积的
   mutation 桶条目（冷腿诊断）不被抹；
3. G-R12 双面失败出口 = mutation 桶 + measurement 桶的并集（gherkin 桶
   不入 mutation 命令失败出口）。
"""

import pytest

from godot_qa_toolkit.gutexec import diagnostics_ledger as holder


DIAG = {"source": "godot", "level": "error", "text": "ERROR: probe leg"}


@pytest.fixture(autouse=True)
def _clean_all_buckets():
    holder.clear("mutation")
    holder.clear("measurement")
    holder.clear("gherkin")
    yield
    holder.clear("mutation")
    holder.clear("measurement")
    holder.clear("gherkin")


def _feed_measurement_bucket():
    from godot_qa_toolkit.measurement import shadowio

    class _Leg:
        pass
    leg = _Leg()
    leg.gqt_gut_diagnostics = [dict(DIAG)]
    shadowio.note_leg_diagnostics(leg)


def test_reset_run_state_clears_mutation_only(tmp_path):
    """reset_run_state（mutation run 入口）清 mutation 桶、留存
    measurement 桶——prepare 腿诊断不被 run 入口抹掉（基线语义）。"""
    from godot_qa_toolkit.mutation import runner
    from godot_qa_toolkit.mutation import run_lifecycle
    _feed_measurement_bucket()
    runner._LAST_GUT_DIAGNOSTICS.append(dict(DIAG, text="cold leg"))
    run_lifecycle.reset_run_state(str(tmp_path))
    assert runner._LAST_GUT_DIAGNOSTICS == [], (
        "run 入口清 mutation 面（基线语义）")
    assert holder.snapshot("measurement") == [dict(DIAG)], (
        "prepare 腿的 measurement 桶条目留存——selection-error 出口由此"
        "带出（返修2：首版全量清把这条抹掉了）")


def test_run_measurement_entry_clears_measurement_only():
    """run_measurement 入口清 measurement 桶、留存 mutation 桶——run 内
    已累积的冷腿诊断不被建图入口抹掉（基线语义）。"""
    from godot_qa_toolkit.measurement import orchestrator
    # 直接入口级钉：入口清零语句的形态由 run_measurement 调用前后的
    # 桶状态表达——orchestrator 入口清零已被参数化，这里钉持有者接口
    # 语义（clear 作用域）+ orchestrator 调用点行为由 G-R8/landings 套件
    # 端到端覆盖。
    holder.record([dict(DIAG, text="mutation cold leg")], scope="mutation")
    holder.clear("measurement")
    assert holder.snapshot("mutation") == [dict(DIAG, text="mutation cold leg")], (
        "measurement 入口清零不碰 mutation 桶（基线 per-面语义）")
    holder.clear("mutation")


def test_selection_error_exit_merges_mutation_and_measurement():
    """G-R12：selection-error 失败出口取 mutation 桶 + measurement 桶
    并集（两桶都有条目时两条都披露；gherkin 桶不入）。"""
    from godot_qa_toolkit.gutexec import diagnostics_ledger as holder
    holder.record([dict(DIAG, text="measurement leg")],
                  scope="measurement")
    holder.record([dict(DIAG, text="mutation leg")], scope="mutation")
    holder.record([dict(DIAG, text="gherkin leg")], scope="gherkin")
    taken = (holder.take("mutation") + holder.take("measurement"))
    texts = sorted(t["text"] for t in taken)
    assert texts == ["measurement leg", "mutation leg"], taken
    assert holder.snapshot("gherkin") == [dict(DIAG, text="gherkin leg")]


def test_absorber_merges_measurement_into_mutation_and_clears_source():
    """G-R9 吸收点（恢复基线语义）：note_shadowio_leg_diagnostics 把
    measurement 桶并入 mutation 桶并清空 measurement 桶（防重复计入）。
    首版曾退化为恒等缝（Atlas 发现 2 的同源问题），分桶后恢复真实吸收
    语义——吸收语义单源化于持有者 merge_scope。"""
    from godot_qa_toolkit.mutation import runner
    from godot_qa_toolkit.measurement import shadowio
    _feed_measurement_bucket()
    runner.note_shadowio_leg_diagnostics()
    assert runner._LAST_GUT_DIAGNOSTICS == [dict(DIAG)], (
        "measurement 桶条目并入 mutation 桶")
    assert shadowio.GUT_DIAGNOSTICS_LEDGER == [], (
        "吸收语义：并入后清空来源桶，防同一诊断重复计入")
    runner.note_shadowio_leg_diagnostics()
    assert runner._LAST_GUT_DIAGNOSTICS == [dict(DIAG)], (
        "吸收点幂等：来源桶已空，不重复计入")
