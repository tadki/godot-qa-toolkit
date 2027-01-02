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

import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import SlotLegPlan

REPO = Path(__file__).parents[2]
SRC = REPO / "src"



class TestSerialEntryFace:
    """CR-M1：串行入口（`--jobs 1` / `--mutation` / `--lines`）的命令输出
    与并行入口同面——gut_diagnostics 与 summary.host_wait 投影进 summary；
    两个入口的当次 run 累积面（诊断 / 基线报错集 / 差集披露旗标 / timing
    history）都从零开始。

    SEE-1814：串行编排入口由 CLI 串行体迁入 executor 公开入口
    `run_mutation_serial`；`_serial_entry` 的实参与原 `_args()` 逐项
    对应（dry-run、budget=10、timeout=10、默认选面 line、旗标全缺省）。
    """

    def _serial_entry(self, project_root: str):
        from godot_qa_toolkit.mutation import executor
        return executor.run_mutation_serial(
            "src/x.gd", project_root, budget=10, timeout_s=10, dry_run=True,
            mutation_warning=None, timeout_factor=1.0,
            binary_kind="gd", select_mode="line")

    def test_projects_diagnostics_and_host_wait(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.mutation import executor, host_wait, runner

        def fake_run(**kw):
            # 串行入口先清零累积面，再由 run 收集——诊断与等待上限解析
            # 都是 run 内进面的。
            runner._LAST_GUT_DIAGNOSTICS.append(
                {"source": "godot", "level": "error",
                 "text": "SCRIPT ERROR: x"})
            host_wait.adopt_resolution({"ms": 120000, "source": "default",
                                        "samples": 0})
            return {"file": "src/x.gd", "summary": {}}

        monkeypatch.setattr(executor, "run_mutation", fake_run)
        r = self._serial_entry(str(tmp_path))
        assert r["summary"]["gut_diagnostics"] == [
            {"source": "godot", "level": "error", "text": "SCRIPT ERROR: x"}]
        assert r["summary"]["host_wait"]["ms"] == 120000

    def test_serial_entry_projects_hang_events_and_configures(
            self, monkeypatch, tmp_path):
        """§SPEC-023(c)/§SPEC-024：串行入口绑定登记表运行号、装载落盘
        样本，并把本轮登记表投影进 summary.hang_events。"""
        from godot_qa_toolkit.mutation import executor, host_wait, hang_registry, runner
        key = host_wait.face_key("res://tests/")
        hang_registry.reset_local()
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        host_wait.reset_history()
        seen: dict = {}

        def fake_run(**kw):
            seen["run_id"] = hang_registry.run_id()
            hang_registry.record(
                SimpleNamespace(stable_id="s#0", scope_id="sc"),
                channel="cold", selection="dir", face=key,
                scope_hash="h", target="res://x.gd")
            seen["derived"] = host_wait.derive_wait_ms(key)
            return {"file": "src/x.gd", "summary": {}}

        monkeypatch.setattr(executor, "run_mutation", fake_run)
        r = self._serial_entry(str(tmp_path))
        assert seen["run_id"], "串行入口必须绑定登记表运行号（§SPEC-023(c)）"
        events = r["summary"].get("hang_events")
        assert events and events[0]["site"] == "s#0", r["summary"]
        assert seen["derived"] == (40000, 5), (
            f"串行入口必须装载落盘样本（§SPEC-024）：{seen['derived']}")
        hang_registry.reset_local()
        host_wait.reset_history()

    def test_no_face_when_accumulators_empty(self, monkeypatch):
        from godot_qa_toolkit.mutation import executor, host_wait, runner
        monkeypatch.setattr(executor, "run_mutation",
                            lambda **kw: {"file": "src/x.gd",
                                          "summary": {}})
        runner._LAST_GUT_DIAGNOSTICS.clear()
        host_wait.adopt_resolution(None)
        r = self._serial_entry(".")
        assert "gut_diagnostics" not in r["summary"], "无诊断零键增量"
        assert "host_wait" not in r["summary"], "无解析零键增量"

    def test_run_state_resets_at_entry(self, monkeypatch, tmp_path):
        from godot_qa_toolkit.mutation import executor, host_wait, runner
        runner._LAST_GUT_DIAGNOSTICS.append({"source": "stale"})

        host_wait.record_normal_run("glob:x", 1234)
        seen: dict = {}

        def fake_run(**kw):
            seen["diag"] = list(runner._LAST_GUT_DIAGNOSTICS)

            seen["history"] = dict(host_wait._HISTORY)
            return {"file": "src/x.gd", "summary": {}}

        monkeypatch.setattr(executor, "run_mutation", fake_run)
        self._serial_entry(str(tmp_path))
        assert seen == {"diag": [], "history": {}}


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


class TestColdLegsBookkeeping:
    """CR-L：非挂起腿不再双重入库；§SPEC-023(d)：机器问题保护已移除。"""

    def test_non_suspended_legs_stored_once(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.mutation import hang_registry, runner

        src = "func f(a, b):\n\treturn a == b\n"
        slot_dir = tmp_path / "slot"
        slot_dir.mkdir()

        def _m(sid):
            return SimpleNamespace(stable_id=sid, scope_id="sc1", line=2,
                                   column=1, kind="ROR", original="==",
                                   mutated="!=", file="calc.gd", operator="ROR")

        m1, m2 = _m("s1"), _m("s2")
        plan = SlotLegPlan([m1, m2], src, "calc.gd", lambda m, *_: "survived")
        monkeypatch.setattr(_gqt_cold, "run_once", plan)
        calls: list = []
        store = SimpleNamespace(record_entry=lambda e: calls.append(e["id"]))
        runner._run_cold_legs(
            str(tmp_path / "calc.gd"), str(tmp_path), src, None, [m1, m2],
            None, [], False, slot=SimpleNamespace(root=str(slot_dir)),
            auto_name="", target_rel="calc.gd", target_res="res://calc.gd",
            ownership_fn=None, reporter=None, store2=store, prior_entries={},
            scopes={})
        assert calls == ["s1", "s2"], (
            f"非挂起腿必须只入库一次（修前双重入库）：{calls}")

    def test_no_machine_issue_protection_remaining(self, tmp_path, monkeypatch):
        """§SPEC-023(d)（Owner 2026-12-12 裁决）：按卡住数量改判的归档回退
        已移除——同轮两次卡住的位点一律判击杀（变异体导致不终止），不再有
        「大面积卡住不归因」的出口。"""
        from godot_qa_toolkit.mutation import hang_registry, runner
        assert not hasattr(runner, "_archive_pinned_confirmed"), \
            "按卡住数量改判的归档回退必须已移除"
        hang_registry.reset_local()
        hang_registry.configure(str(tmp_path), "run-a")
        src = "func f(a, b):\n\treturn a == b\n"
        slot_dir = tmp_path / "slot"
        slot_dir.mkdir()
        m = SimpleNamespace(stable_id="s#0", scope_id="sc", line=2,
                            column=1, kind="ROR", operator="==",
                            original="==", mutated="!=", file="calc.gd")
        plan = SlotLegPlan([m], src, "calc.gd", lambda *_: "timeout")
        monkeypatch.setattr(_gqt_cold, "run_once", plan)
        pairs = runner._run_cold_legs(
            str(tmp_path / "calc.gd"), str(tmp_path), src, "bak",
            [m], "res://tests/", set(), False,
            slot=SimpleNamespace(root=str(slot_dir)), auto_name="",
            target_rel="calc.gd", target_res="res://calc.gd",
            ownership_fn=None, reporter=None,
            store2=SimpleNamespace(record_entry=lambda e: None),
            prior_entries={}, scopes={}, kill_bail=False)
        hang_registry.reset_local()
        assert pairs[0][1]["verdict"] == "killed", pairs[0][1]
        assert pairs[0][1].get("killed_by_nontermination") is True
        assert not pairs[0][1].get("machine_issue_suspected"), \
            "不得再出现 machine_issue 标记"


class TestCertlessReuseExcludesNontermination:
    """§SPEC-030 L5：无证书的复用击杀里「变异体导致不终止」是设计如此，
    不计入 killed_cert_omitted——单源 `killed_by_certificate_rows`，
    planner 与 runhelp 两处复用披露同口径；来源仍经
    `reused_nontermination_killed` 单列可见。"""

    def test_nontermination_not_counted_as_cert_omitted(self):
        from godot_qa_toolkit.mutation.reporting import (
            killed_by_certificate_rows)
        reused = {
            "plain": {"verdict": "killed"},
            "nt": {"verdict": "killed", "killed_by_nontermination": True},
            "cert": {"verdict": "killed", "killed_by": [{"k": 1}]},
            "junk": "not-a-dict",
        }
        certs, omitted = killed_by_certificate_rows(reused)
        assert [c["id"] for c in certs] == ["cert"]
        assert omitted == 2, (
            "只有普通无证书击杀与非法条目计入缺证书（不终止击杀不计）")

    def test_planner_and_runhelp_share_the_single_source(self):
        from types import SimpleNamespace
        from godot_qa_toolkit.mutation import runhelp
        from godot_qa_toolkit.mutation.planner import (
            reuse_disclosure_from_plan)
        reused = {"nt": {"verdict": "killed",
                         "killed_by_nontermination": True}}
        out = reuse_disclosure_from_plan(
            SimpleNamespace(reused=reused, executed=[]))
        assert "killed_cert_omitted" not in out, out
        assert out["reused_nontermination_killed"] == ["nt"], out
        presence = runhelp._reuse_presence_disclosure(
            {"diff_skipped": []}, reused)
        assert "killed_cert_omitted" not in presence, presence
        assert presence["reused_nontermination_killed"] == ["nt"], presence
