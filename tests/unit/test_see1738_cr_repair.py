"""SEE-1738 Code Review 返修 —— CR-M1～M4、R-11 与顺手修 LOW 的单元面。

真机面（CR-H1/H2 常驻宿主每腿报错独立）在
`test_see1738_worker_leg_error_isolation.py`；CR-M5 是既有四条用例改钉产品
落点 `gutrun._land_shard_diagnostics`（见 `test_see1717_gut_diagnostics.py`）。
本文件只钉其余修复点的行为判据（无引擎）。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))


class TestSerialEntryFace:
    """CR-M1：串行入口（`--jobs 1` / `--mutation` / `--lines`）的命令输出
    与并行入口同面——gut_diagnostics 与 summary.host_wait 投影进 summary；
    两个入口的当次 run 累积面（诊断 / 基线报错集 / 差集披露旗标 / timing
    history）都从零开始。"""

    def _args(self, project_root: str = "."):
        return SimpleNamespace(
            dry_run=True, files=["src/x.gd"], project_root=project_root,
            budget=10, timeout=10, tests=None, mutation=None, lines=None,
            mutation_warning=None, timeout_factor=1.0, mutate_all=False,
            worker_channel=None, select_mode="line", no_kill_bail=False,
            no_reuse_coverage=False, check_baseline=False,
            fail_on_red_baseline=False, intolerant_tests=None,
            auto_prepare=False, break_on_baseline_failure=False)

    def test_projects_diagnostics_and_host_wait(self, monkeypatch, tmp_path):
        from godot_qa_toolkit import cli
        from godot_qa_toolkit.mutation import host_wait, runner

        def fake_run(**kw):
            # 串行入口先清零累积面，再由 run 收集——诊断与等待上限解析
            # 都是 run 内进面的。
            runner._LAST_GUT_DIAGNOSTICS.append(
                {"source": "godot", "level": "error",
                 "text": "SCRIPT ERROR: x"})
            host_wait.adopt_resolution({"ms": 120000, "source": "default",
                                        "samples": 0})
            return {"file": "src/x.gd", "summary": {}}

        monkeypatch.setattr(runner, "run_mutation", fake_run)
        r = cli._run_mutation_serial_body(self._args(str(tmp_path)), "gd")
        assert r["summary"]["gut_diagnostics"] == [
            {"source": "godot", "level": "error", "text": "SCRIPT ERROR: x"}]
        assert r["summary"]["host_wait"]["ms"] == 120000

    def test_no_face_when_accumulators_empty(self, monkeypatch):
        from godot_qa_toolkit import cli
        from godot_qa_toolkit.mutation import host_wait, runner
        monkeypatch.setattr(runner, "run_mutation",
                            lambda **kw: {"file": "src/x.gd",
                                          "summary": {}})
        runner._LAST_GUT_DIAGNOSTICS.clear()
        host_wait.adopt_resolution(None)
        r = cli._run_mutation_serial_body(self._args(), "gd")
        assert "gut_diagnostics" not in r["summary"], "无诊断零键增量"
        assert "host_wait" not in r["summary"], "无解析零键增量"

    def test_run_state_resets_at_entry(self, monkeypatch, tmp_path):
        from godot_qa_toolkit import cli
        from godot_qa_toolkit.mutation import host_wait, runner, runhelp
        runner._LAST_GUT_DIAGNOSTICS.append({"source": "stale"})
        runner._BASELINE_GUT_ERRORS = [{"stale": True}]
        runhelp._ERROR_DIFF_DISCLOSED = True
        host_wait.record_normal_run("glob:x", 1234)
        seen: dict = {}

        def fake_run(**kw):
            seen["diag"] = list(runner._LAST_GUT_DIAGNOSTICS)
            seen["baseline"] = runner._BASELINE_GUT_ERRORS
            seen["disclosed"] = runhelp._ERROR_DIFF_DISCLOSED
            seen["history"] = dict(host_wait._HISTORY)
            return {"file": "src/x.gd", "summary": {}}

        monkeypatch.setattr(runner, "run_mutation", fake_run)
        cli._run_mutation_serial_body(self._args(str(tmp_path)), "gd")
        assert seen == {"diag": [], "baseline": None, "disclosed": False,
                        "history": {}}


class TestKillCertMultilineString:
    """CR-M2：击杀测试体里跨行字符串中的列 0 行会把按列 0 切段的行解析器
    带偏（其后内容被剔出哈希）——「分析不了的形态不签发」。"""

    SCRIPT = (
        "extends GutTest\n"
        "\n"
        "func test_killer() -> void:\n"
        "\tvar doc = \"\"\"usage:\n"
        "func test_phantom() -> void:\n"
        "\tnot real code\n"
        "\"\"\"\n"
        "\tassert_true(true)\n")

    def _write(self, tmp_path: Path, text: str) -> str:
        p = tmp_path / "tests" / "test_a.gd"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return "res://tests/test_a.gd"

    def test_multiline_string_form_not_certified(self, tmp_path):
        from godot_qa_toolkit.mutation.identity import killer_body_sha1
        res = self._write(tmp_path, self.SCRIPT)
        assert killer_body_sha1(str(tmp_path), res, "test_killer") is None, (
            "跨行字符串里的内容行解析器证明不了独立性——必须不签发（fail-safe "
            "重跑），不得漏内容出哈希")

    def test_single_line_triple_quote_still_certified(self, tmp_path):
        from godot_qa_toolkit.mutation.identity import killer_body_sha1
        res = self._write(
            tmp_path,
            "extends GutTest\n"
            "\n"
            "func test_killer() -> void:\n"
            "\tvar doc = \"\"\"usage: x\"\"\"\n"
            "\tassert_true(true)\n")
        h1 = killer_body_sha1(str(tmp_path), res, "test_killer")
        assert h1 is not None, "单行三引号字符串不是分析不了的形态"
        self._write(
            tmp_path,
            "extends GutTest\n"
            "\n"
            "func test_killer() -> void:\n"
            "\tvar doc = \"\"\"usage: x\"\"\"\n"
            "\tassert_true(false)\n")
        h2 = killer_body_sha1(str(tmp_path), res, "test_killer")
        assert h2 != h1, "击杀断言变化必须反映在哈希上"


class TestFailureDetailCap:
    """CR-M3：单独一条超长断言消息（引擎 stderr 为空的常态）同样受
    400 字上限约束；短消息路径逐字节不变。"""

    def test_single_long_message_capped(self):
        from godot_qa_toolkit.gherkin.run import _failure_details
        long_msg = "x" * 600
        details = _failure_details(f"* test_a\n[Failed]: {long_msg}\n", "")
        assert set(details) == {"test_a"}
        assert len(details["test_a"]) <= 400, details["test_a"]
        assert details["test_a"].endswith("…")

    def test_short_message_unchanged(self):
        from godot_qa_toolkit.gherkin.run import _failure_details
        assert _failure_details("* test_a\n[Failed]: boom\n", "") \
            == {"test_a": "boom"}


class TestWorkerStderrSurfaced:
    """CR-M4：worker 引擎 stderr 不被吞——失败出口随异常回显尾部；成功
    路径 drain 时回声到本进程 stderr（基点是继承终端直打）。"""

    @pytest.fixture(autouse=True)
    def _clean_buffers(self):
        from godot_qa_toolkit.gherkin import mutate_runner
        mutate_runner._WORKER_DIAG_LINES.clear()
        mutate_runner._WORKER_STDERR_LINES.clear()
        yield
        mutate_runner._WORKER_DIAG_LINES.clear()
        mutate_runner._WORKER_STDERR_LINES.clear()

    def test_tail_included_in_exempt_baseline_failure(self, monkeypatch,
                                                      tmp_path):
        from godot_qa_toolkit.gherkin import mutate_runner
        from godot_qa_toolkit.gherkin.run import GherkinRunError
        mutate_runner._WORKER_STDERR_LINES.append(
            "ERROR: Parse Error: bad worker script")
        gate = SimpleNamespace(__enter__=lambda: None,
                               __exit__=lambda *a: None)
        monkeypatch.setattr(mutate_runner, "GlobalGodotGate",
                            lambda *a, **k: gate)
        fake_proc = SimpleNamespace(stdin=io.StringIO(),
                                    stdout=io.StringIO())
        monkeypatch.setattr(mutate_runner, "_spawn_worker",
                            lambda root: (fake_proc, tmp_path, []))
        monkeypatch.setattr(mutate_runner, "_shutdown_worker",
                            lambda proc: None)
        monkeypatch.setattr(mutate_runner, "register_temp", lambda f: None)
        with pytest.raises(GherkinRunError) as ei:
            mutate_runner._worker_exempt_baseline(
                Path(tmp_path), {"cases": []}, [], 10)
        msg = str(ei.value)
        assert "worker exited before exempt baseline verdict" in msg
        assert "ERROR: Parse Error: bad worker script" in msg, (
            "worker 启动即死时引擎的 Parse Error 原话必须随失败出口出去")

    def test_drain_echoes_stderr_and_clears(self, capsys):
        from godot_qa_toolkit.gherkin import mutate_runner
        mutate_runner._WORKER_DIAG_LINES.append("ERROR: engine stderr line")
        mutate_runner._WORKER_STDERR_LINES.append("ERROR: engine stderr line")
        mutate_runner._drain_worker_diagnostics()
        err = capsys.readouterr().err
        assert "ERROR: engine stderr line" in err, (
            "成功路径上 worker 引擎的 stderr 行不得被丢掉")
        assert mutate_runner._WORKER_DIAG_LINES == []
        assert mutate_runner._WORKER_STDERR_LINES == []


class TestR11KillSourceStoredAndSurfaced:
    """R-11：报错差集击杀来源随 v2 条目存取；复用条目在报告里可分辨
    来源；`summary.error_diff_killed` 仍只计本轮新判。"""

    def test_make_entry_stores_flag(self):
        from godot_qa_toolkit.mutation.diffengine import make_entry
        m = SimpleNamespace(stable_id="s1", scope_id="sc1", line=5,
                            column=1, kind="ROR", original="==",
                            mutated="!=")
        entry = make_entry(
            m, {"killed_by_error_diff": True,
                "killed_by": [{"ownership_source": "runtime_error_diff"}]},
            "killed", 0, {}, 1.0)
        assert entry.get("killed_by_error_diff") is True
        plain = make_entry(m, {"killed_by": None}, "killed", 0, {}, 1.0)
        assert "killed_by_error_diff" not in plain, "非差集击杀零键增量"

    def test_reused_entry_surface_carries_source(self):
        from godot_qa_toolkit.mutation import executor
        m = SimpleNamespace(stable_id="s1", file="src/x.gd", line=5,
                            column=1, kind="ROR", operator="==",
                            original="==", mutated="!=")
        plan = SimpleNamespace(reused={
            "s1": {"verdict": "killed",
                   "killed_by": [{"ownership_source":
                                  "runtime_error_diff"}],
                   "killed_by_error_diff": True}})
        r = {"summary": {"mutants": 0}, "failures": []}
        executor._inject_reused(r, {"plan": plan, "mutants": [m], "src": ""})
        row = r["summary"]["killed_by_certificates"][0]
        assert row["killed_by_error_diff"] is True, (
            "复用条目的击杀来源必须可分辨")
        assert "error_diff_killed" not in r["summary"], (
            "summary.error_diff_killed 只计本轮新判，复用不计")


class TestColdLegsBookkeeping:
    """CR-L：非挂起腿不再双重入库；§SPEC-023(d)：机器问题保护已移除。"""

    def test_non_suspended_legs_stored_once(self, monkeypatch):
        from godot_qa_toolkit.mutation import hang_registry, runner

        def _m(sid):
            return SimpleNamespace(stable_id=sid, scope_id="sc1", line=5,
                                   column=1, kind="ROR", original="==",
                                   mutated="!=")

        m1, m2 = _m("s1"), _m("s2")
        monkeypatch.setattr(
            runner, "_run_single_mutant_with_recheck",
            lambda m, *a, **k: {"verdict": "survived"})
        calls: list = []
        store = SimpleNamespace(record_entry=lambda e: calls.append(e["id"]))
        runner._run_cold_legs(
            None, ".", "", None, [m1, m2], None, [], False, None, "", "",
            "", None, None, store, {}, {})
        assert calls == ["s1", "s2"], (
            f"非挂起腿必须只入库一次（修前双重入库）：{calls}")

    def test_no_machine_issue_protection_remaining(self, monkeypatch):
        """§SPEC-023(d)（Owner 2026-12-12 裁决）：按卡住数量改判的归档回退
        已移除——同轮两次卡住的位点一律判击杀（变异体导致不终止），不再有
        「大面积卡住不归因」的出口。"""
        from godot_qa_toolkit.mutation import hang_registry, runner
        assert not hasattr(runner, "_archive_pinned_confirmed"), \
            "按卡住数量改判的归档回退必须已移除"
        hang_registry.reset_local()
        from godot_qa_toolkit.mutation.reporting import _mutant_record

        def fake_leg(m, *a, **k):
            return _mutant_record(m, "timeout", "probe", src="")

        monkeypatch.setattr(runner, "_run_single_mutant", fake_leg)
        pairs = runner._run_cold_legs(
            "calc.gd", ".", "src", "bak",
            [SimpleNamespace(stable_id="s#0", scope_id="sc", line=1,
                             column=1, kind="ROR", operator="==",
                             original="==", mutated="!=", file="calc.gd")],
            "res://tests/", set(), False, None, "", "", "", None, None,
            SimpleNamespace(record_entry=lambda e: None), {}, {},
            kill_bail=False)
        assert pairs[0][1]["verdict"] == "killed", pairs[0][1]
        assert pairs[0][1].get("killed_by_nontermination") is True
        assert not pairs[0][1].get("machine_issue_suspected"), \
            "不得再出现 machine_issue 标记"


class TestR11CertlessReuseSource:
    """R-11 余量：无证书的复用击杀条目在命令输出里分得出是不是报错差集
    击杀（`summary.reused_error_diff_killed`）；有证书的由证书行承载；
    `summary.error_diff_killed` 仍只计本轮新判。"""

    def test_helper_filters_certless_error_diff_kills(self):
        from godot_qa_toolkit.mutation.reporting import (
            reused_error_diff_killed_ids)
        reused = {
            "cert_ed": {"verdict": "killed",
                        "killed_by": [{"ownership_source":
                                       "runtime_error_diff"}],
                        "killed_by_error_diff": True},
            "nocert_ed": {"verdict": "killed",
                          "killed_by_error_diff": True},
            "nocert_plain": {"verdict": "killed"},
            "survivor_ed": {"verdict": "survived",
                            "killed_by_error_diff": True},
        }
        assert reused_error_diff_killed_ids(reused) == ["nocert_ed"]

    def test_zero_key_increment(self):
        from godot_qa_toolkit.mutation.reporting import (
            reused_error_diff_killed_ids)
        assert reused_error_diff_killed_ids({}) == []
        assert reused_error_diff_killed_ids(
            {"s": {"verdict": "killed"}}) == []

    def test_inject_reused_surfaces_certless_source(self):
        from godot_qa_toolkit.mutation import executor
        m = SimpleNamespace(stable_id="s1", file="src/x.gd", line=5,
                            column=1, kind="ROR", operator="==",
                            original="==", mutated="!=")
        plan = SimpleNamespace(reused={
            "s1": {"verdict": "killed", "killed_by_error_diff": True}})
        r = {"summary": {"mutants": 0}, "failures": []}
        executor._inject_reused(r, {"plan": plan, "mutants": [m], "src": ""})
        assert r["summary"]["reused_error_diff_killed"] == ["s1"]
        assert r["summary"]["killed_cert_omitted"] == 1
        assert "error_diff_killed" not in r["summary"], (
            "summary.error_diff_killed 只计本轮新判，复用不计")

    def test_serial_presence_disclosure_includes_key(self):
        from godot_qa_toolkit.mutation.runhelp import (
            _reuse_presence_disclosure)
        out = _reuse_presence_disclosure(
            {"diff_skipped": ["s1"]},
            {"s1": {"verdict": "killed", "killed_by_error_diff": True}})
        assert out["reused_error_diff_killed"] == ["s1"]
        assert out["killed_cert_omitted"] == 1

    def test_planner_disclosure_includes_key(self):
        from godot_qa_toolkit.mutation.planner import (
            reuse_disclosure_from_plan)
        plan = SimpleNamespace(reused={
            "s1": {"verdict": "killed", "killed_by_error_diff": True}},
            executed=[])
        out = reuse_disclosure_from_plan(plan)
        assert out["reused_error_diff_killed"] == ["s1"]
