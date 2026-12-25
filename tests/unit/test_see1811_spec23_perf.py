"""SEE-1811 §SPEC-023/CR1b：入口收敛与续新披露的命令级用例。

- CR1b：真实 `map_contract.refresh`（Leader 派单点名的核心以下层桩：
  `status`/`_refresh_lock`/`_refresh_locked`）续新后 coverage/risk 顶层
  `summary.perf` 在场；未续新零新键。
- §SPEC-023：gherkin 核心入口库直调受预算约束；R2 真实续新三命令登记、
  登记不串块（M2）、引擎额度让路具名同形（L-a）。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.mutation import executor


class TestSee1811Cr1bCoverageRiskPerf:
    """CR1b R1（§SPEC-020/实施计划 §4.8；R2 起改真实核心驱动）：真实
    `map_contract.refresh`（仅桩 `status`/`_refresh_lock`/`_refresh_locked`
    ——Leader 派单点名的核心以下层）发生续新时，产品自身的登记路径执行
    （hold 内 `note_command_perf_block`），`measure coverage` / `measure
    risk` 顶层 `summary.perf` 在场且 entry=map_update；未续新（prepare_fn
    未触发 / map off）→ 不加键。"""

    @staticmethod
    def _stub_refresh_core(monkeypatch, locked_outcome):
        from contextlib import nullcontext
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.attrmap import map_source
        monkeypatch.setattr(map_contract, "status",
                            lambda root, files=None: {"fresh": False})
        monkeypatch.setattr(map_source, "_refresh_lock",
                            lambda *a, **k: nullcontext())
        monkeypatch.setattr(map_contract, "_refresh_locked",
                            lambda *a, **k: dict(locked_outcome))

    @staticmethod
    def _assert_renewal_block(doc):
        got = (doc.get("summary") or {}).get("perf")
        assert isinstance(got, dict), doc
        assert got.get("schema") == "gqt-perf-plan/1", got
        assert set(got) == {"schema", "plan", "actual"}, sorted(got)
        entry = (got.get("plan") or {}).get("entry")
        assert entry == "map_update", got
        return got

    @staticmethod
    def _coverage_project(tmp_path):
        proj = tmp_path / "proj"
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub",
                                                              encoding="utf-8")
        gd = proj / "calc.gd"
        gd.write_text("extends Node\nfunc add(a, b):\n\treturn a + b\n",
                      encoding="utf-8")
        return proj, gd

    def test_coverage_renewal_summary_perf(self, tmp_path, monkeypatch,
                                           capsys):
        from godot_qa_toolkit.coverage import runner as coverage_runner
        proj, gd = self._coverage_project(tmp_path)
        self._stub_refresh_core(monkeypatch, {"fresh": True, "events": []})

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            prepare_fn(str(project_root), [str(file_path)],
                       timeout_s=timeout_s or 600)
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(proj)])
        rc = cli_mod.cmd_measure_coverage(args)
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_renewal_block(doc)

    def test_coverage_already_fresh_no_perf(self, tmp_path, monkeypatch,
                                            capsys):
        from godot_qa_toolkit.coverage import runner as coverage_runner
        proj, gd = self._coverage_project(tmp_path)

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        args = build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(proj)])
        rc = cli_mod.cmd_measure_coverage(args)
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        assert "perf" not in (doc.get("summary") or {}), doc

    @staticmethod
    def _run_risk(tmp_path, monkeypatch, capsys, extra_argv=()):
        from godot_qa_toolkit.risk import shadow as shadow_mod
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        root = tmp_path / "proj"
        (root / "src").mkdir(parents=True)
        (root / "tests" / "unit").mkdir(parents=True)
        (root / "src" / "a.gd").write_text("extends RefCounted\n",
                                           encoding="utf-8")
        (root / ".gqt-scope.json").write_text(json.dumps(
            {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
            encoding="utf-8")

        def _fake_shadow(**k):
            return {"ranking": {"top": []}, "records": [],
                    "unknown": {"share": 0.0},
                    "confidence": {"sample_files": 1, "negative_files": 0},
                    "negatives": [], "files": []}

        monkeypatch.setattr(shadow_mod, "run_shadow_from_paths",
                            _fake_shadow)
        rc = cli_mod.main(["measure", "risk", "src/a.gd",
                           "--project-root", str(root),
                           "--report", str(tmp_path / "risk-report.json"),
                           *extra_argv])
        out = capsys.readouterr()
        return rc, out

    def test_risk_renewal_summary_perf(self, tmp_path, monkeypatch,
                                       capsys):
        self._stub_refresh_core(monkeypatch, {"fresh": True, "events": []})
        rc, out = self._run_risk(tmp_path, monkeypatch, capsys)
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        self._assert_renewal_block(doc)

    def test_risk_no_renewal_no_perf(self, tmp_path, monkeypatch, capsys):
        rc, out = self._run_risk(tmp_path, monkeypatch, capsys,
                                 extra_argv=["--skip-measure"])
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        assert doc.get("ok") is True, doc
        assert "perf" not in (doc.get("summary") or {}), doc


class TestSee1811Spec23GherkinCoreBudget:
    """§SPEC-023：gherkin 核心入口（run_suite / run_mutate /
    run_gherkin_probe）库直调受预算约束——预算不可用具名失败；外层窗口
    内复用入口计划、不新增租约（§SPEC-020「库调用时资源获取点同样生
    效」；命令处理器零 perf 代码的收敛前提）。"""

    def test_run_suite_budget_unavailable_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.run import run_suite
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_suite(str(tmp_path), "k", timeout_s=60)

    def test_run_mutate_budget_unavailable_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.mutate_runner import run_mutate
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_mutate(str(tmp_path), "k", timeout_s=60)

    def test_probe_budget_unavailable_named(self, tmp_path, monkeypatch):
        """probe：入口租约下沉后预算不可用 → 具名 BudgetUnavailableError
        （可选补额槽的软让路在入口租约之后，不再先于预算门）。"""
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.suite import run_gherkin_probe
        blocker = tmp_path / "blocker"
        blocker.write_text("not a dir", encoding="utf-8")
        monkeypatch.setenv("GQT_PERF_BUDGET_DIR", str(blocker / "perf"))
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        with pytest.raises(perf.BudgetUnavailableError):
            run_gherkin_probe(str(tmp_path), ["k"], timeout_s=60)

    def test_window_reuse_no_new_lease(self, tmp_path, monkeypatch):
        """外层窗口内调用核心入口：复用窗口计划、零新增 ask（守卫钉）。"""
        from godot_qa_toolkit.gutexec import perf
        from godot_qa_toolkit.gherkin.run import (
            GherkinRunError, run_suite)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        asks = []
        real_ask = perf.ask

        def _spy(req, **kw):
            asks.append(bool((req or {}).get("preview")))
            return real_ask(req, **kw)

        monkeypatch.setattr(perf, "ask", _spy)
        plan = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "preview": True, "project_root": str(tmp_path)})
        with perf.hold(plan):
            with pytest.raises(GherkinRunError):
                run_suite(str(tmp_path), "k", timeout_s=60)
        assert [a for a in asks if not a] == [], asks


class TestSee1811Spec23R2:
    """§SPEC-023 R2（Leader 复核 H1/M2/L-a）。

    H1：真实 `map_contract.refresh`（仅桩 `status`/`_refresh_lock`/
    `_refresh_locked`——Leader 派单点名的核心以下层）续新后，三命令
    （coverage/risk/map-update）顶层 `summary.perf` 在场且 entry=
    map_update——登记用**进 hold 前**的窗口状态判定（修 hold 块内恒非
    None 的 H1）。
    M2：登记按命令作用域隔离——库直调核心登记的块不得串进后续无关
    CLI 命令（`cli_entry_gate` 开始时清登记）。
    L-a：共享拉起原语的引擎额度让路转具名 `GateWaitTimeoutError` 同形
    （无裸抛 `EngineSlotDenied` 新异常类型逃逸到消费方之外）。
    """

    def _note_api_ready(self):
        assert hasattr(perf, "note_command_perf_block"), (
            "§SPEC-023 登记单点 API 缺失（RED 基线 f5f05f97 无此 API）")

    def _stub_refresh_core(self, monkeypatch):
        from contextlib import nullcontext
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.attrmap import map_source
        monkeypatch.setattr(map_contract, "status",
                            lambda root, files=None: {"fresh": False})
        monkeypatch.setattr(map_source, "_refresh_lock",
                            lambda *a, **k: nullcontext())
        monkeypatch.setattr(map_contract, "_refresh_locked",
                            lambda *a, **k: {"fresh": True, "events": []})

    def _coverage_envelope(self, monkeypatch, proj, gd, capsys):
        from godot_qa_toolkit.coverage import runner as coverage_runner

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            prepare_fn(str(project_root), [str(file_path)],
                       timeout_s=timeout_s or 600)
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        rc = cli_mod.cmd_measure_coverage(build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(proj)]))
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        return json.loads(out.out)

    def test_real_refresh_registers_for_three_commands(
            self, tmp_path, monkeypatch, capsys):
        self._note_api_ready()
        self._stub_refresh_core(monkeypatch)
        proj, gd = TestSee1811Cr1bCoverageRiskPerf._coverage_project(tmp_path)
        # ① coverage（真实 refresh 经 prepare_fn）
        doc = self._coverage_envelope(monkeypatch, proj, str(gd), capsys)
        assert doc.get("ok") is True, doc
        TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)
        # ② risk（真实 warm→refresh 链）
        rc, out = TestSee1811Cr1bCoverageRiskPerf._run_risk(
            tmp_path, monkeypatch, capsys)
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)
        # ③ map-update（真实 refresh 经 CLI 处理器）
        args = build_parser().parse_args(
            ["measure", "map-update", "--project-root", str(proj)])
        rc = cli_mod.cmd_measure_map_update(args)
        out = capsys.readouterr()
        assert rc == 0, out.err[-500:]
        doc = json.loads(out.out)
        TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)

    def test_library_registration_does_not_leak_to_next_cli(
            self, tmp_path, monkeypatch, capsys):
        self._note_api_ready()
        self._stub_refresh_core(monkeypatch)
        proj, gd = TestSee1811Cr1bCoverageRiskPerf._coverage_project(tmp_path)
        # 库直调真实 refresh（不经 CLI/_emit）——登记块产生
        outcome = __import__(
            "godot_qa_toolkit.attrmap.map_contract",
            fromlist=["refresh"]).refresh(proj, [gd])
        assert "perf" in outcome, outcome
        # 后续无关 CLI 命令必须输出自己的计划（M2：不串块；经真实
        # cli.main 使入口门清登记生效）
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = cli_mod.main(["measure", "complexity", str(gd)])
        doc = json.loads(buf.getvalue())
        assert rc == 0, err.getvalue()[-500:]
        entry = ((doc.get("summary") or {}).get("perf") or {}
                 ).get("plan", {}).get("entry")
        assert entry == "static", (entry, doc)

    def test_gherkin_leg_denial_named_gate_wait_timeout(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gutexec.engine import GateWaitTimeoutError
        from godot_qa_toolkit.gherkin import run as ghrun
        proj, gd = TestSee1811Cr1bCoverageRiskPerf._coverage_project(tmp_path)
        plan = perf.ask({"entry": "gherkin_run", "units": {"engine": 1},
                         "requested_jobs": 1, "timeout_s": 60,
                         "preview": True, "project_root": str(proj)})

        class _Iso:
            def __enter__(self):
                return {}

            def __exit__(self, *a):
                return False

        class _Inner:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        with perf.hold(plan):
            keeper = perf.engine_gate("cold", _Inner)(
                str(proj), wait_timeout_s=1)
            keeper.__enter__()
            budget_dir = os.environ["GQT_PERF_BUDGET_DIR"]
            os.environ["GQT_PERF_BUDGET_DIR"] = str(
                tmp_path / "blocker" / "perf")
            try:
                r = ghrun._spawn_headless_once(
                    Path(proj), 5, ["-s"], iso=_Iso, gate=_Inner,
                    spawn=lambda *a, **k: "SPAWNED",
                    cmd=lambda: "godot",
                    gate_wait=lambda t: (1, "x"))
                raise AssertionError(f"未具名让路: {r!r}")
            except GateWaitTimeoutError as e:
                assert "perf engine gate denied" in str(e), str(e)
            finally:
                keeper.__exit__(None, None, None)
                os.environ["GQT_PERF_BUDGET_DIR"] = budget_dir
