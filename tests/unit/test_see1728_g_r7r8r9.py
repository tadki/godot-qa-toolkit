"""SEE-1728 ①b 第二次窄修 —— G-R7/R8/R9 的真实路径用例。

- G-R7：假 worker（stdout=verdict、stderr=Parse Error）走产品代码的
  `_spawn_worker` 读线程 + verdict 读取 + drain——坏脚本的 Parse Error
  点到名（修前 stderr 行不进缓冲 → 红）。
- G-R8：复用 `test_btidy_char_run_measurement._wire` 的真 `run_measurement`
  全链（腿完成经产品代码的 `note_leg_diagnostics` note），断言报告落键且
  **出口后 ledger 留存**（map-update 的回退重建命令面读得到；修前出口
  清空 → 红）。
- G-R9：吸收点行为——measurement 累积面并入 mutation 累积面并清空
  （truth_select 的两处 run_measurement 后调用；端到端变异链夹具成本
  高，归 QA 真机，见交付评论清单）。
"""

from __future__ import annotations

import importlib
import io
import json
import sys
import time
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

PARSE_ERROR_STDERR = (
    'ERROR: Failed to load script "res://gherkin/generated/'
    'gherkin_worker.gd" with error "Parse error".\n')


class TestGR7WorkerStderrReachesDrain:
    def test_stderr_parse_error_named_after_drain(self, tmp_path,
                                                  monkeypatch):
        from godot_qa_toolkit.gherkin import mutate_runner as mr

        (tmp_path / mr.GENERATED_DIR).mkdir(parents=True)
        (tmp_path / mr.GENERATED_DIR / mr.WORKER_FILENAME).write_text(
            "# worker\n", encoding="utf-8")

        class _FakeStream:
            """verdict 读取面用 readline、stderr 泵用迭代——双形态假流。"""

            def __init__(self, lines):
                self._lines = list(lines)

            def readline(self):
                return self._lines.pop(0) if self._lines else ""

            def __iter__(self):
                return iter(self._lines)

        class _Proc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = _FakeStream(
                    ["Godot Engine v4.6.2 banner\n",
                     '{"ok": true, "failing": [], "executed": []}\n'])
                # 假 worker 把 Parse Error 写到 stderr（引擎的真实通道）
                self.stderr = _FakeStream([PARSE_ERROR_STDERR])

        proc = _Proc()
        monkeypatch.setattr(mr, "spawn_worker_engine",
                            lambda *a, **k: proc)
        mr._LAST_GUT_DIAGNOSTICS.clear()
        mr._WORKER_DIAG_LINES.clear()
        spawned, _scratch, _iso = mr._spawn_worker(tmp_path)
        assert spawned is proc
        # 读线程把 stderr 行并入缓冲（轮询等待；EOF 即线程自然结束）
        for _ in range(40):
            if any("Parse error" in ln for ln in mr._WORKER_DIAG_LINES):
                break
            time.sleep(0.02)
        assert any("Parse error" in ln for ln in mr._WORKER_DIAG_LINES), (
            "stderr 的引擎行必须进诊断缓冲（G-R7：worker stderr 已接 PIPE）")
        line = mr._exchange_verdict_line(spawned, "{}", 5)
        assert line and line.lstrip().startswith("{")
        mr._drain_worker_diagnostics()
        assert any("gherkin_worker.gd" in d["text"]
                   for d in mr._LAST_GUT_DIAGNOSTICS), mr._LAST_GUT_DIAGNOSTICS
        mr._LAST_GUT_DIAGNOSTICS.clear()


class TestGR8LedgerSurvivesRunMeasurement:
    def test_report_lands_and_ledger_survives_exit(self, tmp_path,
                                                   monkeypatch):
        """run_measurement 全链（wire 夹具；腿完成经产品代码的
        note_leg_diagnostics）：报告落键，且**出口后 ledger 留存**——
        map-update 回退重建的命令面（G-R1 落点）由此读得到。"""
        from godot_qa_toolkit.measurement import shadowio
        orch_mod = importlib.import_module("test_btidy_char_run_measurement")
        wiring = types.SimpleNamespace()
        mod = importlib.import_module("test_btidy_char_run_measurement")

        seen = mod._wire(monkeypatch, tmp_path)

        def fake_arms(**k):
            # 腿完成的真实 note 调用点（引擎输出层替身：假 Parse Error 条目）
            shadowio.note_leg_diagnostics(
                types.SimpleNamespace(gqt_gut_diagnostics=[
                    {"source": "godot", "level": "error",
                     "text": ('ERROR: Failed to load script '
                              '"res://tests/unit/test_bad.gd"'),
                     "script": "res://tests/unit/test_bad.gd"}]))
            return ({"arm": "gut_full"}, {"arm": "gherkin"})

        import godot_qa_toolkit.measurement.orchestrator as orch
        monkeypatch.setattr(orch, "execute_arms", fake_arms)
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        recipe = {"recipe_version": "measurement-suite/3",
                  "gut_face": {"dirs": []}, "recipe_hash": "OLD"}
        report = orch.run_measurement(
            tmp_path, ["a.gd"], recipe, evidence_out=str(tmp_path / "evout"),
            probe_keys=["k"], block_compress=True, test_attribution=False,
            attribution_causal=False, arms_parallel=False)
        assert report["gut_diagnostics"], "报告必须落诊断键"
        assert any("test_bad.gd" in d["text"]
                   for d in report["gut_diagnostics"])
        assert shadowio.GUT_DIAGNOSTICS_LEDGER, (
            "G-R8：出口不得清空——map-update 回退重建的命令面由此读得到")


class TestGR9AbsorptionIntoMutation:
    def test_absorption_merges_and_clears_shadowio_ledger(self):
        """G-R9 吸收点行为：measurement 累积面并入 mutation 累积面并清空
        （truth_select 两处 run_measurement 后调用本函数；判定不消费）。"""
        from godot_qa_toolkit.mutation import runner
        from godot_qa_toolkit.measurement import shadowio

        diag = {"source": "godot", "level": "error",
                "text": "ERROR: Parse Error on map build leg",
                "script": "res://tests/unit/test_bad.gd"}
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        shadowio.GUT_DIAGNOSTICS_LEDGER.append(dict(diag))
        runner._LAST_GUT_DIAGNOSTICS.clear()
        runner.note_shadowio_leg_diagnostics()
        assert runner._LAST_GUT_DIAGNOSTICS == [dict(diag)]
        assert shadowio.GUT_DIAGNOSTICS_LEDGER == [], (
            "吸收语义：并 入后清空，防同一诊断重复计入")
        runner._LAST_GUT_DIAGNOSTICS.clear()
