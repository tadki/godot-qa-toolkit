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


def test_run_measurement_entry_clears_measurement_only(tmp_path,
                                                       monkeypatch):
    """run_measurement **生产入口**级钉（返修 R2-2，Atlas 发现 2）：
    调用 ``orchestrator.run_measurement``（_wire 搭台 stub 锁与腿执行，
    与 G-R8 测试同形态）后——mutation 桶已累积的条目**仍在**（入口清
    measurement 桶不碰 mutation 桶），measurement 桶从零。生产入口改清
    错桶本例即红。"""
    import importlib
    import types as _types

    from godot_qa_toolkit.measurement import orchestrator, shadowio

    orch_mod = importlib.import_module("test_btidy_char_run_measurement")
    seen = orch_mod._wire(monkeypatch, tmp_path)

    def fake_arms(**k):
        return ({"arm": "gut_full"}, {"arm": "gherkin"})

    monkeypatch.setattr(orchestrator, "execute_arms", fake_arms)
    holder.record([dict(DIAG, text="mutation cold leg")], scope="mutation")
    holder.record([dict(DIAG, text="measurement stale")], scope="measurement")
    recipe = {"recipe_version": "measurement-suite/3",
              "gut_face": {"dirs": []}, "recipe_hash": "OLD"}
    orchestrator.run_measurement(
        tmp_path, ["a.gd"], recipe, evidence_out=str(tmp_path / "evout"),
        probe_keys=["k"], block_compress=True, test_attribution=False,
        attribution_causal=False, arms_parallel=False)
    assert holder.snapshot("mutation") == [dict(DIAG, text="mutation cold leg")], (
        "measurement 入口清零不碰 mutation 桶（基线 per-面语义）")
    assert holder.snapshot("measurement") == [], (
        "measurement 桶入口清零（无腿新条目时出口为空）")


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


# ─────── 返修 R2-1：G-R12 生产出口级跨面去重钉 ───────

def test_selection_error_payload_dedupes_across_buckets(tmp_path,
                                                        monkeypatch):
    """G-R12 生产出口钉（返修 R2-1，Atlas 发现 1）：measurement 桶与
    mutation 桶各放一条相同诊断、再各放一条不同诊断，经生产出口
    ``cli._selection_error_payload`` 后——同条只出现一次（跨面去重并集）、
    顺序与基线一致（measurement 在前）。首版返修2 的 take 拼接在两桶
    同条时重复出现、且丢了基线的 not-in 追加语义。"""
    import contextlib
    import io
    import json
    import types as _types

    from godot_qa_toolkit import cli, cli_preflight
    from godot_qa_toolkit.gutexec import diagnostics_ledger as holder

    class _SelErr(Exception):
        reason = None

    monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                        lambda root, cmd=None: ("stub", True, ""))
    monkeypatch.setattr(
        "godot_qa_toolkit.mutation.shadow.require_import_cache",
        lambda root: None)
    shared = {"source": "godot", "level": "error", "text": "ERROR: shared"}
    holder.record([dict(shared), dict(shared, text="measurement only")],
                  scope="measurement")
    holder.record([dict(shared), dict(shared, text="mutation only")],
                  scope="mutation")
    args = _types.SimpleNamespace(project_root=str(tmp_path), reason=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli._selection_error_payload(args, _SelErr("full rebuild failed"))
    out = json.loads(buf.getvalue())
    texts = [d["text"] for d in out["summary"]["gut_diagnostics"]]
    assert texts == ["ERROR: shared", "measurement only", "mutation only"], (
        f"G-R12 出口须为去重并集且 measurement 在前，实得 {texts}")
    assert holder.snapshot("measurement") == [] and \
        holder.snapshot("mutation") == [], "出口后两桶取走清空"
