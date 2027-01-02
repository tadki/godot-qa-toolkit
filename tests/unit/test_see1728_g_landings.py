"""SEE-1728 ①b 窄修 —— 诊断落点的命令输出面行为用例（G-R1/R2/R4/R6）。

替身放在引擎输出层（假腿诊断经产品代码的收集面进累积面），断言的是
**命令输出的 JSON 键**：map-update 的 summary、mutation 的单文件 summary。

未覆盖的落点与原因（G-R4 逐落点清单，见交付评论）：
- `measure run` 报告 / `gherkin run` 输出 / `gherkin mutate` summary：
  命令级夹具（recipe 双臂编排、compile+manifest 链）成本超出本轮窗口，
  行为证据归 §SPEC-010(b) 真机取证；
- `gqt mutation` 默认并行的整条命令：需要建图 + baseline 夹具，本轮以
  transfer + 父层投影两段产品代码用例替代（清单写明）。
"""


from __future__ import annotations

import contextlib
import io
import json
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


BAD_SCRIPT_DIAG = {"source": "godot", "level": "error",
                   "text": ('ERROR: Failed to load script '
                            '"res://tests/unit/test_bad.gd"'),
                   "script": "res://tests/unit/test_bad.gd"}


def _fake_refresh(already_fresh=False):
    """引擎输出层替身：假腿诊断经产品代码的 note 进累积面（真实建图腿的
    调用点同形——腿完成即 note）。"""
    from godot_qa_toolkit.measurement import shadowio

    def _refresh(root, tests, timeout_s=600, renew_budget_s=None, **_kw):
        shadowio.note_leg_diagnostics(
            types.SimpleNamespace(gqt_gut_diagnostics=[dict(BAD_SCRIPT_DIAG)]))
        return {"view": types.SimpleNamespace(
                    map_path=str(root), doc={"arms_state": {}}),
                "fresh": False, "already_fresh": already_fresh,
                "renewal": {} if already_fresh else {"budget_s": 60,
                                                     "source": "derived"}}
    return _refresh


def _run_cli(argv):
    from godot_qa_toolkit.cli import main
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(argv)
    return rc, json.loads(buf.getvalue())


class TestGR1MapUpdateOutput:
    def test_map_update_lands_named_diagnostics(self, tmp_path,
                                                monkeypatch):
        """G-R1：map-update 真跑了腿 → 命令输出 summary.gut_diagnostics
        点到名（落键在命令面，不是 report 内部）。"""
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.measurement import shadowio

        (tmp_path / "project.godot").write_text("config_version=5\n")
        monkeypatch.setattr(map_contract, "status",
                            lambda root, tests: {"would_refresh":
                                                 "increment",
                                                 "reason": "targets changed"})
        monkeypatch.setattr(map_contract, "refresh", _fake_refresh())
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        rc, out = _run_cli(["measure", "map-update",
                            "--project-root", str(tmp_path)])
        assert rc == 0 and out["ok"] is True
        assert out["summary"]["gut_diagnostics"] == [dict(BAD_SCRIPT_DIAG)], \
            out["summary"]
        assert any("test_bad.gd" in d["text"]
                   for d in out["summary"]["gut_diagnostics"])

    def test_map_update_already_fresh_output_unchanged(self, tmp_path,
                                                       monkeypatch):
        """G-R1：already_fresh（本次什么都没做）输出保持既有契约逐字节
        相同——summary 无 gut_diagnostics 键。"""
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.measurement import shadowio

        (tmp_path / "project.godot").write_text("config_version=5\n")
        monkeypatch.setattr(map_contract, "status",
                            lambda root, tests: {"would_refresh": "fresh"})
        monkeypatch.setattr(map_contract, "refresh", _fake_refresh(
            already_fresh=True))
        rc, out = _run_cli(["measure", "map-update",
                            "--project-root", str(tmp_path)])
        assert rc == 0 and out["ok"] is True
        assert "gut_diagnostics" not in out["summary"]
        assert out["summary"]["already_fresh"] is True


class TestGR2ParallelTransferAndLanding:
    def test_chunk_worker_transfers_diagnostics_to_parent(self, monkeypatch):
        """G-R2（传输段）：子进程累积面经结果回传（transfer 键随行清空，
        父层合并后剥离）。"""
        from godot_qa_toolkit.mutation import merging, runner

        runner._LAST_GUT_DIAGNOSTICS.clear()
        runner._LAST_GUT_DIAGNOSTICS.extend([dict(BAD_SCRIPT_DIAG)])
        out = merging._with_diag_transfer({"ok": True, "mutants": 0})
        assert out["_gut_diag_transfer"] == [dict(BAD_SCRIPT_DIAG)]
        assert runner._LAST_GUT_DIAGNOSTICS == [], \
            "传输后子进程面清空，防跨 run 泄漏"

    def test_single_file_summary_lands_after_parent_merge(
            self, tmp_path, monkeypatch):
        """G-R2（输出段）：父层合并后的累积面投影进单文件 summary
        （_project_single_file = 单文件 flat CLI 契约的落点）；多文件形态
        不落键（G-R6 契约）。"""
        from godot_qa_toolkit.mutation import executor, runner

        profile = {"file": "src/x.gd", "ok": True, "mutants": 0, "jobs": 0,
                   "killed": 0, "survived": 0, "timeout": 0, "run_errors": 0,
                   "suspect": 0, "invalid_mutants": 0, "kill_rate": 0.0,
                   "summary": {"mutants": 0, "killed": 0, "survived": 0}}  # pin: implementation-behavior: 父层合并落点单文件摘要初始三项结局计数全 0
        results = [dict(profile)]
        envelope = {"ok": True, "results": results,
                    "disk_delta_bytes": 0, "knobs": {}, "prewarm": {},
                    "stage_reconciliation": {}}
        runner._LAST_GUT_DIAGNOSTICS.clear()
        runner._LAST_GUT_DIAGNOSTICS.extend([dict(BAD_SCRIPT_DIAG)])
        executor._project_single_file(envelope, ["src/x.gd"], str(tmp_path))
        assert results[0]["summary"]["gut_diagnostics"] == \
            [dict(BAD_SCRIPT_DIAG)]

        # 多文件形态：不投影（契约 G-R6 写明）
        def _fresh_result(f):
            r = dict(profile)
            r["file"] = f
            r["summary"] = {"mutants": 0, "killed": 0, "survived": 0}  # pin: implementation-behavior: _fresh_result 返回新结果 summary 计数重置全为 0
            return r

        multi = {"ok": True, "results": [_fresh_result("a.gd"),
                                         _fresh_result("b.gd")],
                 "disk_delta_bytes": 0, "knobs": {}, "prewarm": {},
                 "stage_reconciliation": {},
                 "summary": {"attention": []}}
        runner._LAST_GUT_DIAGNOSTICS.clear()
        runner._LAST_GUT_DIAGNOSTICS.extend([dict(BAD_SCRIPT_DIAG)])
        executor._project_single_file(multi, ["a.gd", "b.gd"], str(tmp_path))
        assert "gut_diagnostics" not in multi["results"][0]["summary"]
        assert "gut_diagnostics" not in multi["results"][1]["summary"]


class TestGR3WorkerLinesDrain:
    def test_worker_lines_drain_into_accumulator(self):
        """G-R3：worker 通道被跳过的引擎行缓冲后过公用入口进累积面。"""
        from godot_qa_toolkit.gherkin import mutate_runner as mr

        mr._LAST_GUT_DIAGNOSTICS.clear()
        mr._WORKER_DIAG_LINES.clear()
        mr._WORKER_DIAG_LINES.extend([
            "Godot Engine v4.6.2 banner",
            'ERROR: Failed to load script "res://gherkin/generated/'
            'test_demo.gd" with error "Parse error".',
        ])
        mr._drain_worker_diagnostics()
        assert any("test_demo.gd" in d["text"]
                   for d in mr._LAST_GUT_DIAGNOSTICS)
        assert mr._WORKER_DIAG_LINES == [], "drain 后行缓冲清空"
        mr._LAST_GUT_DIAGNOSTICS.clear()


def test_run_measurement_entry_clears_ledger(monkeypatch, tmp_path):
    """§SPEC-010（工作项 G）：run_measurement 入口清零测量累积面——
    同进程上一次 run 的腿诊断不得带进本次报告（跨 run 零泄漏）。"""
    from godot_qa_toolkit.measurement import orchestrator, shadowio
    shadowio.GUT_DIAGNOSTICS_LEDGER.append(
        {"source": "stale", "level": "error", "text": "previous run"})
    seen = {}

    def fake_locked(*a, **k):
        seen["ledger"] = list(shadowio.GUT_DIAGNOSTICS_LEDGER)
        return {}

    monkeypatch.setattr(orchestrator, "_run_measurement_locked", fake_locked)
    orchestrator.run_measurement(tmp_path, ["res://x.gd"],
                                 {"recipe_version": "x"})
    assert seen["ledger"] == [], \
        "run_measurement 入口必须清零累积面（上一次 run 的不得沿用）"
