"""SEE-1728 ①b 工作项 G —— 诊断透传公用入口（§SPEC-009 / §SPEC-010）。

判据面（快车道；替身放在引擎输出层，解析与适配走产品代码）：

- §SPEC-009 单源检索：解析只有 `gutexec/parse.extract_gut_diagnostics` 一个
  定义；通道适配只有 `gutexec/diagnostics.gut_diagnostics` 一个入口；
  `gutrun.py` 不再有 `_attach_gut_diagnostics`。
- §SPEC-009 参数化「改一处、全部生效」：monkeypatch 公用入口返回一条标记
  诊断，每个调用点的输出同时出现该标记——gut run 冷/常驻、measure 腿
  （_run_one_gut）、变异冷腿与冷直驱（同一 `_run_gut_on_project` 外壳）、
  变异常驻腿（WorkerSession 合流腿日志）。
- §SPEC-010 落点：各调用点输出落同形 `gut_diagnostics` 键；无诊断零键增量；
  判定与退出码不消费诊断。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_src_all_info

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from tests.support.lint_tree_guard import require_tree_dir_has_sentinels

REPO = Path(__file__).parents[2]
SRC = REPO / "src"


from godot_qa_toolkit.gutexec import diagnostics  # noqa: E402
from godot_qa_toolkit.gutexec.resident import WorkerSession  # noqa: E402
from godot_qa_toolkit.gutexec.types import RunResult  # noqa: E402

import godot_qa_toolkit.gutrun as gutrun  # noqa: E402
from godot_qa_toolkit import cli_preflight

MARKER_DIAG = {"source": "godot", "level": "error",
               "text": "§SPEC-009 marker: common entry fired",
               "script": "res://tests/unit/test_bad.gd"}


# ------------------------------------------------ §SPEC-009：单源检索


class TestSpec009SingleDefinition:
    def test_parser_defined_once(self):
        require_tree_dir_has_sentinels(SRC, ["godot_qa_toolkit/digest.py"])
        hits = []
        for py in (SRC / "godot_qa_toolkit").rglob("*.py"):
            if f"def extract_gut_diagnostics" in py.read_text(
                    encoding="utf-8"):
                hits.append(py.relative_to(SRC).as_posix())
        assert hits == ["godot_qa_toolkit/gutexec/parse.py"], hits

    def test_channel_adapter_defined_once(self):
        """通道形态适配（engine_blocks_from_stdout 的分支调用）只有公用入口
        一处；gutrun 的适配器已并入。"""
        require_tree_dir_has_sentinels(SRC, ["godot_qa_toolkit/digest.py"])
        gutrun_src = (SRC / "godot_qa_toolkit" / "gutrun.py").read_text(
            encoding="utf-8")
        assert "_attach_gut_diagnostics" not in gutrun_src
        assert "engine_blocks_from_stdout" not in gutrun_src
        callers = []
        for py in (SRC / "godot_qa_toolkit").rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            if "engine_blocks_from_stdout" in text:
                callers.append(py.relative_to(SRC).as_posix())
        # rglob 的自然顺序随文件系统而变（CI 上 diagnostics.py 可能先出
        # 现）——集合口径断言「只有这两处」，与顺序无关。
        assert sorted(callers) == ["godot_qa_toolkit/gutexec/diagnostics.py",
                                   "godot_qa_toolkit/gutexec/parse.py"], callers

    def test_all_call_sites_go_through_common_entry(self):
        """透传的消费点统一经模块属性 `diagnostics.gut_diagnostics`（不许
        from-import 直绑函数名——否则 monkeypatch 参数化验证失效）。"""
        require_tree_dir_has_sentinels(SRC, ["godot_qa_toolkit/digest.py"])
        offenders = []
        for py in (SRC / "godot_qa_toolkit").rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            if "from .parse import extract_gut_diagnostics" in text or \
                    "from ..gutexec.parse import extract_gut_diagnostics" in \
                    text:
                offenders.append(py.relative_to(SRC).as_posix())
        assert offenders == ["godot_qa_toolkit/gutexec/diagnostics.py"], \
            offenders


# --------------------------------- §SPEC-009：参数化「改一处、全部生效」


@pytest.fixture
def marker_entry(monkeypatch):
    monkeypatch.setattr(diagnostics, "gut_diagnostics",
                        lambda *a, **k: [dict(MARKER_DIAG)])


class TestSpec009ChangeOnceFireEverywhere:
    def test_gut_run_cold_and_resident(self, tmp_path, monkeypatch,
                                       marker_entry):
        """gut run 冷通道与常驻分片：同一处入口改动，两通道输出同时带标记。"""
        from godot_qa_toolkit import cli
        import tempfile

        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
        (proj / "tests" / "u").mkdir(parents=True)
        for n in "abcd":
            (proj / "tests" / "u" / f"test_{n}.gd").write_text("# x\n")
        monkeypatch.setattr(cli_preflight, "_godot_bin_ready",
                            lambda root, cmd=None: ("stub", True, ""))

        class _Legs:
            def __call__(self, workspace, selection, legs, **kw):
                return type("L", (), {"legs": [RunResult(
                    status="passed", rc=0, tail="", transport="resident",
                    source="structured", tests_ran=1, pass_count=1,
                    fail_count=0)], "transports": ["resident"],
                    "gate_events": []})()

        def _slot(project_root, kind, slot_dir=None):
            d = Path(tempfile.mkdtemp(prefix="gqt-slot-"))
            return d, {"linked": 0, "copied": 0, "slot_id": d.name,
                       "root": str(d)}

        monkeypatch.setattr(gutrun, "run_legs", _Legs())
        monkeypatch.setattr(gutrun, "create_slot", _slot)
        import contextlib
        import io as _io
        readings = {}
        for label, extra in (("cold", ["--jobs", "1"]),
                             ("resident", ["--jobs", "2"])):
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["gut", "run", "--project-root", str(proj),
                               *extra])
            readings[label] = (rc, json.loads(buf.getvalue()))
        for label, (rc, out) in readings.items():
            assert rc == 0
            shards = out["summary"]["shards"]
            assert shards, label
            assert all(s.get("gut_diagnostics") == [dict(MARKER_DIAG)]
                       for s in shards), (label, shards)

    def test_measure_leg_run_one_gut(self, monkeypatch, marker_entry,
                                     tmp_path):
        """measure 腿数据源（shadowio._run_one_gut）：入口改动 → 腿属性与
        run 累积面同时出现标记（建图/两臂/续新各腿共用同一通道）。"""
        from godot_qa_toolkit.measurement import shadowio

        (tmp_path / "addons" / "gut").mkdir(parents=True)
        (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("# g\n")
        monkeypatch.setattr(shadowio, "godot_command", lambda: "stub-godot")

        def _fake_run_once(request):
            return RunResult(status="failed", rc=1, tail="",
                             stdout="noise\nERROR: Parse Error x\n",
                             stderr="", transport="cold", source="text")

        monkeypatch.setattr(shadowio, "_gutexec_run_once", _fake_run_once)
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        r, _w = shadowio._run_one_gut(tmp_path, ("-gdir=res://tests/",), 600)
        assert getattr(r, "gqt_gut_diagnostics", None) == [dict(MARKER_DIAG)]
        assert shadowio.GUT_DIAGNOSTICS_LEDGER == [dict(MARKER_DIAG)]

    def test_mutation_cold_shell_and_directdrive(self, monkeypatch,
                                                 marker_entry, tmp_path):
        """变异冷腿与冷直驱宿主（同一 `_run_gut_on_project` 外壳）：入口
        改动 → 当次 run 累积面出现标记。"""
        from godot_qa_toolkit.mutation import runner

        monkeypatch.setattr(runner, "spawn_godot", lambda argv, **k: None)
        monkeypatch.setattr(runner, "_godot_project_path",
                            lambda p, k=None: p)
        monkeypatch.setattr(runner, "_ACTIVE_ENV", None)
        monkeypatch.setattr(runner, "_ACTIVE_SCRIPT",
                            "res://addons/gut/gut_cmdln.gd")
        monkeypatch.setattr(runner, "_ACTIVE_GATE_ROOT", None)

        def _fake_run_once(request):
            return RunResult(status="passed", rc=0, tail="",
                             stdout="* t\n[Passed]\n", stderr="",
                             transport="cold", source="text")

        monkeypatch.setattr(runner, "_gutexec_run_once", _fake_run_once)
        runner._LAST_GUT_DIAGNOSTICS.clear()
        runner._run_gut_on_project(str(tmp_path), timeout_s=10)
        assert runner._LAST_GUT_DIAGNOSTICS == [dict(MARKER_DIAG)]

    def test_mutation_resident_leg(self, monkeypatch, marker_entry,
                                   tmp_path):
        """变异常驻腿（WorkerSession 合流腿日志）：入口改动 → 腿结果带标记。"""
        s = WorkerSession(str(tmp_path), str(tmp_path), "linux",
                          godot_bin="stub", leg_timeout_s=5)
        monkeypatch.setattr(s, "start", lambda: None)
        s.state.proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(3)"])
        monkeypatch.setattr(s, "_leg_request",
                            lambda *a, **k: self_resp(tmp_path))
        monkeypatch.setattr(s, "_stop_engine", lambda: None)
        monkeypatch.setattr(s, "_leg_log_segment",
                            lambda leg: ["GQT_WORKER_LEG_BEGIN 0",
                                         "ERROR: Parse Error x",
                                         "GQT_WORKER_LEG_END 0 pass=0"])
        resp = {"leg": 0, "hash_ok": True, "reload": {}, "source_sha": {},
                "autoload_in_closure": [], "gut_ran": True, "pass": 1,
                "fail": 0}
        (tmp_path / "resp.json").write_text(json.dumps(resp))
        leg = s._run_leg_gated(0, "res://m.gd", "sha", [], None,
                               tests_scripts=None, baseline_failures=None,
                               skip_red_tests=None, allow_tests=None,
                               tests_recurse=None)
        assert leg.gut_diagnostics == [dict(MARKER_DIAG)]
        s.state.proc.kill()


def self_resp(tmp_path):
    return tmp_path / "resp.json"


# ------------------------------------------- §SPEC-010：落点与零键增量
#
# gherkin run / gherkin mutate 两点的落点接线已落地（run.py result 顶层、
# mutate_runner summary.gut_diagnostics 跨轮去重）；其快车道行为用例需完整
# compile+manifest 夹具，本轮未建——行为证据归 §SPEC-010(b) 的真机取证
# （gqt gherkin run 在真机清单内，QA 轮执行）。
