"""SEE-1811 §SPEC-023/CR1b：入口收敛与续新披露的命令级用例。

- CR1b：真实 `map_contract.refresh`（Leader 派单点名的核心以下层桩：
  `status`/`_refresh_lock`/`_refresh_locked`）续新后 coverage/risk 顶层
  `summary.perf` 在场；未续新零新键。
- §SPEC-023：gherkin 核心入口库直调受预算约束；R2 真实续新三命令登记、
  登记不串块（M2）、引擎额度让路具名同形（L-a）。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import contextlib
import io
import json
import os
import sys
import types
from pathlib import Path

import pytest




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
        from godot_qa_toolkit.attrmap import ledger_entry as le

        base_out = {
            "fresh": True, "already_fresh": False,
            "parallelism": {"shard_width": 6, "shard_width_source": "default: 6",
                            "gherkin_shards": 4, "gherkin_shards_source": "default: 4"},
            "executor": {},
        }
        if locked_outcome:
            base_out.update(locked_outcome)
        base_out["fresh"] = True
        base_out["already_fresh"] = False
        monkeypatch.setattr(le, "freshness_state",
                            lambda *a, **k: {"present": True, "fresh": False})
        monkeypatch.setattr("godot_qa_toolkit.attrmap.map_contract.view",
                            lambda r: type("V", (), {"map_path": "ledger"})())
        monkeypatch.setattr(le, "refresh_ledger",
                            lambda *a, **k: dict(base_out))
        monkeypatch.setattr(le, "target_universe", lambda r: ["src/a.gd"])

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
        # 直调处理器路径：显式开命令作用域（公开缝，等价命令开始）
        perf.open_command_scope()
        try:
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
        finally:
            perf.close_command_scope()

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
    CLI 命令（`cli_entry_gate` 开始时清登记）；直调处理器路径经公开
    `perf.open_command_scope` 显式开作用域驱动（等价于命令开始）。
    L-a：共享拉起原语的引擎额度让路转具名 `GateWaitTimeoutError` 同形
    （无裸抛 `EngineSlotDenied` 新异常类型逃逸到消费方之外）。
    """

    def _note_api_ready(self):
        assert hasattr(perf, "note_command_perf_block"), (
            "§SPEC-023 登记单点 API 缺失（RED 基线 f5f05f97 无此 API）")
        assert hasattr(perf, "open_command_scope"), (
            "§SPEC-023 R2 命令作用域 API 缺失")

    def _stub_refresh_core(self, monkeypatch):
        from godot_qa_toolkit.attrmap import ledger_entry as le

        base_out = {
            "fresh": True, "already_fresh": False,
            "parallelism": {"shard_width": 6, "shard_width_source": "default: 6",
                            "gherkin_shards": 4, "gherkin_shards_source": "default: 4"},
            "executor": {},
        }
        base_out["fresh"] = True
        base_out["already_fresh"] = False
        monkeypatch.setattr(le, "freshness_state",
                            lambda *a, **k: {"present": True, "fresh": False})
        monkeypatch.setattr("godot_qa_toolkit.attrmap.map_contract.view",
                            lambda r: type("V", (), {"map_path": "ledger"})())
        monkeypatch.setattr(le, "refresh_ledger",
                            lambda *a, **k: dict(base_out))
        monkeypatch.setattr(le, "target_universe", lambda r: ["src/a.gd"])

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
        # 直调处理器路径：每个命令段显式开命令作用域（等价命令开始；
        # 公开缝），段末关闭
        perf.open_command_scope()
        try:
            # ① coverage（真实 refresh 经 prepare_fn）
            doc = self._coverage_envelope(monkeypatch, proj, str(gd), capsys)
            assert doc.get("ok") is True, doc
            TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)
        finally:
            perf.close_command_scope()
        perf.open_command_scope()
        try:
            # ② risk（真实 warm→refresh 链）
            rc, out = TestSee1811Cr1bCoverageRiskPerf._run_risk(
                tmp_path, monkeypatch, capsys)
            assert rc == 0, out.err[-500:]
            doc = json.loads(out.out)
            TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)
        finally:
            perf.close_command_scope()
        perf.open_command_scope()
        try:
            # ③ map-update（真实 refresh 经 CLI 处理器）
            args = build_parser().parse_args(
                ["measure", "map-update", "--project-root", str(proj)])
            rc = cli_mod.cmd_measure_map_update(args)
            out = capsys.readouterr()
            assert rc == 0, out.err[-500:]
            doc = json.loads(out.out)
            TestSee1811Cr1bCoverageRiskPerf._assert_renewal_block(doc)
        finally:
            perf.close_command_scope()

    def test_library_registration_does_not_leak_to_next_cli(
            self, tmp_path, monkeypatch, capsys):
        self._note_api_ready()
        self._stub_refresh_core(monkeypatch)
        proj, gd = TestSee1811Cr1bCoverageRiskPerf._coverage_project(tmp_path)
        # 库直调真实 refresh（不经 CLI/_emit、无命令作用域）——登记被
        # 抑制（M2）：块只随 outcome 返回给程序化消费者，不进统一出口
        # 投影槽，故不会串进下一个处理器调用。
        outcome = __import__(
            "godot_qa_toolkit.attrmap.map_contract",
            fromlist=["refresh"]).refresh(proj, [gd])
        assert "perf" in outcome, outcome
        assert perf.command_perf_block() is None, "库直调登记不得进全局槽"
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


class TestMed1GherkinEnvelope:
    """中 1：gherkin run --key 成功路径 perf 落 summary.perf（信封顶层
    无多余 perf 键）。Harden 必带项 C：走真实 `gherkin_perf_entry` 装饰器
    （经 `attach_perf_block` 自挂披露块），不再用假登记驱动。"""

    def test_run_key_perf_in_summary(self, monkeypatch, capsys, tmp_path):
        import godot_qa_toolkit.cli_gherkin as cli_gherkin
        import godot_qa_toolkit.gherkin.run as ghrun

        def _inner_run_suite(project_root, feature_key, timeout_s=60):
            return {"tool": "gherkin", "ok": True,
                    "summary": {"cases": 1}, "failures": []}

        # 真实装饰器：自 ask 受预算约束并持有租约，经 attach_perf_block 把
        # disclosure 挂进返回值 summary.perf（无假 note_command_perf_block）
        real_wrapped = ghrun.gherkin_perf_entry("gherkin_run")(_inner_run_suite)
        calls = []

        def _fake_run_suite(*a, **k):
            calls.append((a, k))
            return real_wrapped(*a, **k)

        monkeypatch.setattr(ghrun, "run_suite", _fake_run_suite)
        perf.open_command_scope()
        assert perf.command_perf_block() is None, "scope 开启时槽应已清空"
        try:
            args = types.SimpleNamespace(
                gherkin_command="run", key="k", directory=None,
                project_root=str(tmp_path), timeout=60, worker=None,
                suite_dir=None, gherkin_probe_keys=None)
            rc = cli_gherkin.cmd_gherkin(args)
            out = json.loads(capsys.readouterr().out)
        finally:
            perf.close_command_scope()
        assert calls, "真实装饰器包装的 run_suite 未被调用"
        # 原三条断言保持
        assert rc == 0
        assert "perf" in out["summary"], (
            "summary.perf 缺失; slot=%r scope=%r" % (
                perf.command_perf_block(), perf.command_scope_open()))
        assert "perf" not in out, "信封顶层出现未批准 perf 键"
        # 加固：真实装饰器挂出的披露块形状（计划条目 + 租约实际）
        block = out["summary"]["perf"]
        assert block.get("schema") == "gqt-perf-plan/1", block
        assert set(block) == {"schema", "plan", "actual"}, sorted(block)
        assert block["plan"].get("entry") == "gherkin_run", block["plan"]
        assert block["actual"].get("granted") == 1, block["actual"]

    def test_attach_perf_block_record_and_envelope_forms(self):
        import godot_qa_toolkit.gherkin.run as ghrun
        block = {"schema": "gqt-perf-plan/1", "plan": {}, "actual": {}}
        env = {"tool": "gherkin", "ok": True, "summary": {"cases": 1},
               "failures": []}
        assert ghrun.attach_perf_block(env, block) is env
        assert env["summary"]["perf"] is block
        # 已有 perf 不覆盖（setdefault 语义）
        env2 = {"tool": "gherkin", "ok": True,
                "summary": {"perf": {"keep": 1}}, "failures": []}
        ghrun.attach_perf_block(env2, block)
        assert env2["summary"]["perf"] == {"keep": 1}
        record = {"cases": 1}
        ghrun.attach_perf_block(record, block)
        assert record["perf"] is block
        bare = {"cases": 1}
        ghrun.attach_perf_block(bare, None)
        assert "perf" not in bare


class TestSee1811HardenCrossBlock:
    """Harden 必带项 B：三个登记源库直调之后，绕过 `cli.main` 直调自身不
    登记的处理器（`measure risk --skip-measure`、地图已新鲜的
    `measure coverage` / `measure map-update`、静态 `measure complexity`），
    stdout 信封均不得出现 `summary.perf`。

    RED 基线 `90d1ebc5`（R2：`note_command_perf_block` 无作用域门槛、全局
    槽残留被 `_emit` 投影进无关处理器信封）；当前头 GREEN（R3 命令作用域
    隔离 + `_emit` 读后清）。

    三个登记源：
      ① `map_contract.refresh`（真实核心，仅桩 status/lock/locked）；
      ② `measurement.orchestrator.run_measurement`（既有 wire 夹具）；
      ③ `gutrun._execute_shards` —— 经公开入口 `gutrun.cmd_gut_run` 库直调
         驱动（`_execute_shards` 是私有名，新增静态引用会新增 E4a 基线键；
         本条经公开入口执行到同一条 `note_command_perf_block` 登记语句，
         并附直接信封的 D-010 语义断言：直调不经命令作用域时自身也不投影）。
    """

    @staticmethod
    def _make_project(tmp_path):
        from godot_qa_toolkit.attrmap import map_source
        root = tmp_path / "proj"
        (root / "src").mkdir(parents=True)
        (root / "tests" / "unit").mkdir(parents=True)
        (root / "addons" / "gut").mkdir(parents=True)
        (root / "addons" / "gut" / "gut_cmdln.gd").write_text(
            "# gut\n", encoding="utf-8")
        (root / "tests" / "unit" / "test_a.gd").write_text(
            "# test\n", encoding="utf-8")
        gd = root / "src" / "a.gd"
        gd.write_text(
            "extends RefCounted\nfunc f(a):\n\tif a:\n\t\treturn 1\n"
            "\treturn 2\n", encoding="utf-8")
        (root / ".gqt-scope.json").write_text(json.dumps(
            {"production": {"include": [{"kind": "dir", "value": "src"}]}}),
            encoding="utf-8")
        map_file = root / map_source.DEFAULT_MAP_REL
        map_file.parent.mkdir(parents=True, exist_ok=True)
        map_file.write_text(json.dumps({
            "schema_version": map_source.SCHEMA_VERSION,
            "arms": {"gut_full": {}}, "test_verdicts": {},
            "arms_state": {}, "increment": {}}), encoding="utf-8")
        return root, gd

    @staticmethod
    def _direct_handlers(monkeypatch, tmp_path, root, gd, capsys):
        from godot_qa_toolkit.attrmap import map_contract
        from godot_qa_toolkit.coverage import runner as coverage_runner
        from godot_qa_toolkit.risk import shadow as shadow_mod
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        monkeypatch.setattr(map_contract, "status",
                            lambda root_, files=None: {"fresh": True})
        monkeypatch.setattr(
            shadow_mod, "run_shadow_from_paths",
            lambda **k: {"ranking": {"top": []}, "records": [],
                         "unknown": {"share": 0.0},
                         "confidence": {"sample_files": 1,
                                        "negative_files": 0},
                         "negatives": [], "files": []})

        def _fake_coverage(file_path, project_root, min_percent=80.0,
                           timeout_s=None, tests_glob=None,
                           evidence_out=None, prepare_fn=None):
            prepare_fn(str(project_root), [str(file_path)],
                       timeout_s=timeout_s or 600)
            return {"tool": "measure.coverage", "ok": True,
                    "summary": {"file": str(file_path), "percent": 100.0},
                    "failures": []}

        monkeypatch.setattr(coverage_runner, "run_coverage", _fake_coverage)
        out = {}
        # ① measure risk --skip-measure
        rc = cli_mod.cmd_measure_risk(build_parser().parse_args(
            ["measure", "risk", "src/a.gd", "--project-root", str(root),
             "--report", str(tmp_path / "risk-report.json"),
             "--skip-measure"]))
        out["risk_skip_measure"] = (rc, json.loads(capsys.readouterr().out))
        # ② 地图已新鲜 measure coverage
        rc = cli_mod.cmd_measure_coverage(build_parser().parse_args(
            ["measure", "coverage", str(gd), "--project-root", str(root)]))
        out["coverage_fresh"] = (rc, json.loads(capsys.readouterr().out))
        # ③ 地图已新鲜 measure map-update
        rc = cli_mod.cmd_measure_map_update(build_parser().parse_args(
            ["measure", "map-update", "--project-root", str(root)]))
        out["map_update_fresh"] = (rc, json.loads(capsys.readouterr().out))
        # ④ 静态 measure complexity
        rc = cli_mod.cmd_measure_complexity(build_parser().parse_args(
            ["measure", "complexity", str(gd)]))
        out["complexity_static"] = (rc, json.loads(capsys.readouterr().out))
        return out

    @staticmethod
    def _assert_handlers_clean(out):
        for name, (rc, doc) in out.items():
            assert rc == 0, (name, doc)
            assert doc.get("ok") is True, (name, doc)
            assert "perf" not in (doc.get("summary") or {}), (
                f"{name} 信封出现串块 summary.perf: {doc.get('summary')}")

    def _source_map_refresh(self, monkeypatch, tmp_path, root, gd):
        from godot_qa_toolkit.attrmap import map_contract
        TestSee1811Cr1bCoverageRiskPerf._stub_refresh_core(
            monkeypatch, {"fresh": True, "events": []})
        outcome = map_contract.refresh(str(root), [str(gd)])
        assert outcome.get("fresh") is True, outcome
        assert "perf" in outcome, "库直调核心通道应随 outcome 返回披露块"

    def _source_run_measurement(self, monkeypatch, tmp_path, root, gd):
        import importlib
        from godot_qa_toolkit.measurement import orchestrator as orch
        wire_mod = importlib.import_module(
            "tests.unit.test_btidy_char_run_measurement")
        wire_mod._wire(monkeypatch, tmp_path)
        recipe = {"recipe_version": "measurement-suite/3",
                  "gut_face": {"dirs": []}, "recipe_hash": "OLD"}
        report = orch.run_measurement(
            tmp_path, ["a.gd"], recipe,
            evidence_out=str(tmp_path / "evout"),
            probe_keys=["k"], block_compress=True,
            test_attribution=False, attribution_causal=False,
            arms_parallel=False)
        assert "perf" in report, sorted(report)

    def _source_gut_execute_shards(self, monkeypatch, tmp_path, root, gd,
                                   capsys):
        from godot_qa_toolkit import gutrun
        from godot_qa_toolkit.gutexec import RunResult

        result = RunResult(status="passed", rc=0, tail="",
                           transport="cold", source="structured",
                           tests_ran=1, pass_count=1, fail_count=0)

        class _Led:
            legs = [result]

        monkeypatch.setattr(gutrun, "run_legs", lambda *a, **k: _Led())
        rc = gutrun.cmd_gut_run(build_parser().parse_args(
            ["gut", "run", "--project-root", str(root), "--jobs", "1"]))
        doc = json.loads(capsys.readouterr().out)
        assert rc == 0 and doc.get("ok") is True, doc
        # D-010：直调处理器（无命令作用域）不自动投影命令级 summary.perf
        assert "perf" not in (doc.get("summary") or {}), doc.get("summary")

    @pytest.mark.parametrize("source", [
        "map_refresh", "run_measurement", "gut_execute_shards"])
    def test_direct_handler_after_library_source_has_no_perf(
            self, source, tmp_path, monkeypatch, capsys):
        root, gd = self._make_project(tmp_path)
        if source == "map_refresh":
            self._source_map_refresh(monkeypatch, tmp_path, root, gd)
        elif source == "run_measurement":
            self._source_run_measurement(monkeypatch, tmp_path, root, gd)
        else:
            self._source_gut_execute_shards(
                monkeypatch, tmp_path, root, gd, capsys)
        # 库直调后绕过 cli.main 直调四个自身不登记的处理器
        out = self._direct_handlers(monkeypatch, tmp_path, root, gd, capsys)
        self._assert_handlers_clean(out)
