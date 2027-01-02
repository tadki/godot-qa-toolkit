"""SEE-1728 ①b 收尾 —— 失败出口诊断（G-R10）、泵线程收场（G-R11）、
G-R4 余量（gherkin run 顶层、gherkin mutate summary、并行父层合并）。

替身放在引擎输出层（假诊断经产品代码的 note / 假 worker stderr 行走
产品代码的读线程），断言的是命令输出键。修前一遍 = `e0ee52f`。
"""


from __future__ import annotations

import contextlib
import io
import json
import sys
import types
from pathlib import Path


from godot_qa_toolkit import cli_mutation
import pytest

REPO = Path(__file__).parents[2]
SRC = REPO / "src"
TESTS = REPO / "tests" / "unit"


BAD = {"source": "godot", "level": "error",
       "text": 'ERROR: Failed to load script "res://tests/unit/test_bad.gd"',
       "script": "res://tests/unit/test_bad.gd"}


def _run_cli(argv):
    from godot_qa_toolkit.cli import main
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main(argv)
    return rc, json.loads(buf.getvalue())


class TestGR10FailureExitsCarryDiagnostics:
    def test_map_update_renewal_exception_carries_diagnostics(
            self, tmp_path, monkeypatch):
        """G-R10-1：续新/回退重建抛异常（腿已跑）→ 失败输出的 summary
        仍带 gut_diagnostics。"""
        from godot_qa_toolkit.measurement import shadowio
        from godot_qa_toolkit.attrmap import map_contract

        (tmp_path / "project.godot").write_text("config_version=5\n")
        monkeypatch.setattr(map_contract, "status",
                            lambda root, tests: {"would_refresh": "full"})

        def _boom_refresh(root, tests, timeout_s=600, renew_budget_s=None,
                          **_kw):
            shadowio.note_leg_diagnostics(
                types.SimpleNamespace(gqt_gut_diagnostics=[dict(BAD)]))
            raise map_contract.MapContractError(
                "full rebuild failed: GUT leg exited 1")

        monkeypatch.setattr(map_contract, "refresh", _boom_refresh)
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        rc, out = _run_cli(["measure", "map-update",
                            "--project-root", str(tmp_path)])
        assert rc == 1 and out["ok"] is False
        assert out["summary"]["error"]
        assert out["summary"]["gut_diagnostics"] == [dict(BAD)], \
            out["summary"]

    def test_map_update_invalid_arm_exit_carries_diagnostics(
            self, tmp_path, monkeypatch):
        """G-R10-2：gherkin 臂 invalid 出口（本次真跑了腿）也带诊断。"""
        from godot_qa_toolkit.measurement import shadowio
        from godot_qa_toolkit.attrmap import map_contract

        (tmp_path / "project.godot").write_text("config_version=5\n")
        monkeypatch.setattr(map_contract, "status",
                            lambda root, tests: {"would_refresh": "inc"})

        def _invalid_refresh(root, tests, timeout_s=600,
                             renew_budget_s=None, **_kw):
            shadowio.note_leg_diagnostics(
                types.SimpleNamespace(gqt_gut_diagnostics=[dict(BAD)]))
            return {"view": types.SimpleNamespace(map_path=str(root)),
                    "fresh": False, "already_fresh": False,
                    "renewal": {}}

        from godot_qa_toolkit.attrmap import ledger_entry as le
        monkeypatch.setattr(map_contract, "refresh", _invalid_refresh)
        monkeypatch.setattr(le, "execution_evidence", lambda r: {
            "gherkin_state": {"state": "invalid", "invalid_reason": "worker crashed"}})
        shadowio.GUT_DIAGNOSTICS_LEDGER.clear()
        rc, out = _run_cli(["measure", "map-update",
                            "--project-root", str(tmp_path)])
        assert rc == 1 and out["ok"] is False
        assert out["summary"]["invalid_arm"] == "gherkin"
        assert out["summary"]["gut_diagnostics"] == [dict(BAD)], \
            out["summary"]

    def test_mutation_map_build_failure_carries_diagnostics(
            self, tmp_path, monkeypatch):
        """G-R10-3：变异在建图/续新失败时的错误输出带诊断。"""
        from godot_qa_toolkit import cli
        from godot_qa_toolkit.measurement import shadowio
        from godot_qa_toolkit.attrmap import map_contract

        (tmp_path / "project.godot").write_text("config_version=5\n")

        def _boom_prepare(root, files, timeout_s=600, **_kw):
            shadowio.note_leg_diagnostics(
                types.SimpleNamespace(gqt_gut_diagnostics=[dict(BAD)]))
            raise map_contract.MapContractError(
                "map renewal failed: GUT leg exited 1")

        monkeypatch.setattr(cli_mutation, "_prepare_map_fresh", _boom_prepare)
        args = types.SimpleNamespace(project_root=str(tmp_path),
                                     files=["a.gd"], timeout=600,
                                     tests=None)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli._map_source_prepare_early(args, ["a.gd"])
        out = json.loads(buf.getvalue())
        assert rc == 1 and out["ok"] is False
        assert out["summary"]["gut_diagnostics"] == [dict(BAD)], \
            out["summary"]


class TestGR11StderrPumpTeardown:
    def test_shutdown_joins_pump_before_drain(self, tmp_path,
                                             monkeypatch):
        """G-R11：worker 关停后 join 泵线程——最后一轮的 stderr 行在
        drain 前已进缓冲，不丢尾巴。"""
        from godot_qa_toolkit.gherkin import mutate_runner as mr

        class _SlowStream:
            """最后一行在 shutdown 前 50ms 才可读（模拟进程退出时才
            flush 的 stderr）。"""

            def __init__(self, lines, delay=0.05):
                self._lines = list(lines)
                self._delay = delay

            def __iter__(self):
                import time as _t
                for ln in self._lines:
                    _t.sleep(self._delay)
                    yield ln

        class _Proc:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = iter(['{"ok": true}\n'])
                self.stderr = _SlowStream(["ERROR: Parse Error in last "
                                           "mutant round\n"])

            def wait(self, timeout=None):
                return 0

        mr._LAST_GUT_DIAGNOSTICS.clear()
        mr._WORKER_DIAG_LINES.clear()
        monkeypatch.setattr(mr, "spawn_worker_engine",
                            lambda *a, **k: _Proc())
        root = Path(tmp_path)
        (root / mr.GENERATED_DIR).mkdir(parents=True)
        (root / mr.GENERATED_DIR / mr.WORKER_FILENAME).write_text("# w\n")
        proc, _scratch, _iso = mr._spawn_worker(root)
        mr._shutdown_worker(proc)   # 关停（真进程上 stderr EOF；假流读到尾）
        mr._drain_worker_diagnostics()
        assert any("Parse Error in last" in d["text"]
                   for d in mr._LAST_GUT_DIAGNOSTICS), \
            mr._LAST_GUT_DIAGNOSTICS
        mr._LAST_GUT_DIAGNOSTICS.clear()


class TestGR4RemainingLandings:
    def test_gherkin_run_output_lands_diagnostics(self, tmp_path,
                                                  monkeypatch):
        """G-R4：`gqt gherkin run` 输出顶层——真 compile 产物 + 假引擎
        （GUT stderr 带 Parse Error）走 run_suite 全链，键里点名。"""
        from tests.unit.gherkin_fixtures import make_addon_project
        from godot_qa_toolkit.gherkin.compile import compile_feature
        import godot_qa_toolkit.gherkin.run as grun

        root = make_addon_project(tmp_path / "proj")
        feat = root / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        suite, err = compile_feature(feat, root, write=True)
        assert err is None, err

        def _fake_spawn(argv, **k):
            argv_s = " ".join(str(a) for a in argv)
            if "validator.gd" in argv_s:
                class _V:
                    returncode = 0
                    stdout = json.dumps({"ok": True,
                                         "supported_majors": [1],
                                         "reason": ""}) + "\n"
                    stderr = ""
                return _V()

            class _G:
                returncode = 0
                stdout = ("res://gherkin/generated/test_demo.gd\n"
                          "* test_demo_000_00\n")
                stderr = ('ERROR: Failed to load script '
                          '"res://tests/unit/test_bad.gd" with error '
                          '"Parse error".\n')
            return _G()

        import godot_qa_toolkit.gherkin.addon as _addon
        import godot_qa_toolkit.gutexec.engine as _engine
        monkeypatch.setattr(_addon, "spawn_godot", _fake_spawn)
        monkeypatch.setattr(grun, "spawn_godot", _fake_spawn)
        monkeypatch.setattr(_engine, "spawn_godot", _fake_spawn)
        out = grun.run_suite(str(root), "demo", timeout_s=30)
        assert out.get("gut_diagnostics"), out
        assert any("test_bad.gd" in (d.get("script") or d["text"])
                   for d in out["gut_diagnostics"]), out["gut_diagnostics"]

    def test_mutation_parallel_parent_merge(self):
        """G-R4：`gqt mutation` 默认并行的父层合并落点——子进程结果带回
        的传输键被合并、去重并剥离（不进输出契约）。"""
        from godot_qa_toolkit.mutation import executor, runner

        runner._LAST_GUT_DIAGNOSTICS.clear()
        chunk_results = [
            {"ok": True, "_gut_diag_transfer": [dict(BAD)]},
            {"ok": True, "_gut_diag_transfer": [dict(BAD),
                                                {"source": "godot",
                                                 "level": "error",
                                                 "text": "second"}]},
        ]
        executor._merge_chunk_diagnostics(chunk_results)
        assert runner._LAST_GUT_DIAGNOSTICS == [
            dict(BAD),
            {"source": "godot", "level": "error", "text": "second"}], (
            "跨片同文本去重")
        assert all("_gut_diag_transfer" not in r for r in chunk_results), (
            "传输键必须剥离（不进输出契约）")
        runner._LAST_GUT_DIAGNOSTICS.clear()


def _fake_engine_with_bad_script(bad: bool):
    """假引擎（引擎输出层替身）：validator 预检 + GUT 执行两类进程。
    bad=True 时 GUT stderr 带 Parse Error 坏脚本诊断。"""
    import json as _json

    def _fake_spawn(argv, **k):
        argv_s = " ".join(str(a) for a in argv)
        if "validator.gd" in argv_s:
            class _V:
                returncode = 0
                stdout = _json.dumps({"ok": True, "supported_majors": [1],
                                      "reason": ""}) + "\n"
                stderr = ""
            return _V()

        root = None
        tokens = [str(a) for a in argv]
        if "--path" in tokens:
            root = Path(tokens[tokens.index("--path") + 1])
        gen = None
        for tok in tokens:
            if tok.startswith("-gdir=res://"):
                gen = root / tok.split("=", 1)[1].removeprefix("res://")
            elif tok.startswith("-gtest=res://"):
                first = tok.split("=", 1)[1].split(",")[0]
                gen = root / first.removeprefix("res://").rsplit("/", 1)[0]
        names = []
        if gen is not None:
            for mf in sorted(gen.glob("*.manifest.json")):
                man = _json.loads(mf.read_text(encoding="utf-8"))
                names.extend(a["test_name"] for a in
                             man.get("attribution") or [])
        script_line = (f"res://{gen.relative_to(root).as_posix()}/"
                       "test_demo.gd" if gen is not None
                       else "res://gherkin/generated/test_demo.gd")

        class _G:
            returncode = 0
            stdout = (script_line + "\n"
                      + "".join(f"* {n}\n" for n in names))
            stderr = (('ERROR: Failed to load script '
                       '"res://tests/unit/test_bad.gd" with error '
                       '"Parse error".\n') if bad else "")
        return _G()

    return _fake_spawn


def _compile_private_suite(root):
    """私有套件目录（生成入口与 --gherkin-probe-keys 的产品路径同源）。"""
    from godot_qa_toolkit.gherkin.suite import compile_keys_auto_suite
    rec = compile_keys_auto_suite(root, ["demo"])
    return rec["suite_dir"]


def _cli_gherkin(args: list[str], monkeypatch, root, fake) -> dict:
    """经 `cli.main` 驱动 `gqt gherkin run`（命令输出 = JSON 顶层——
    DEF-3 第四轮：断言的是命令输出里的键，不是函数返回记录）。"""
    import contextlib
    import io as _io
    from godot_qa_toolkit.cli import main
    import godot_qa_toolkit.gherkin.addon as _addon
    import godot_qa_toolkit.gherkin.suite as gsuite
    import godot_qa_toolkit.gutexec.engine as _engine

    monkeypatch.setattr(_addon, "spawn_godot", fake)
    monkeypatch.setattr(gsuite, "spawn_godot", fake)
    monkeypatch.setattr(_engine, "spawn_godot", fake)
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        main(["gherkin", "run", "--project-root", str(root),
              "--timeout", "30", *args])
    return json.loads(buf.getvalue())


def test_gherkin_suite_dir_output_lands_diagnostics(tmp_path, monkeypatch):
    """DEF-3（§SPEC-009/010）：`gqt gherkin run --suite-dir` 私有套件
    形态——坏脚本在场时命令输出顶层落同形 `gut_diagnostics` 并点名，
    `summary` 里不重复（与默认形态一致）。替身只在引擎输出层；路径经
    CLI 入口到落键。"""
    from tests.unit.gherkin_fixtures import make_addon_project
    fake = _fake_engine_with_bad_script(True)
    root = make_addon_project(tmp_path / "proj")
    suite_dir = _compile_private_suite(root)
    out = _cli_gherkin(["--suite-dir", str(suite_dir)], monkeypatch, root,
                       fake)
    assert out.get("gut_diagnostics"), out
    assert any("test_bad.gd" in (d.get("script") or d["text"])
               for d in out["gut_diagnostics"]), out["gut_diagnostics"]
    assert "gut_diagnostics" not in (out.get("summary") or {}), \
        "顶层有键时 summary 不得重复"


def test_gherkin_suite_dir_no_diagnostics_zero_key_increment(tmp_path,
                                                             monkeypatch):
    """DEF-3 反向：干净引擎输出时私有套件形态的输出顶层与 `summary`
    都不含 `gut_diagnostics` 键（零键增量，与修前一致）。"""
    from tests.unit.gherkin_fixtures import make_addon_project
    fake = _fake_engine_with_bad_script(False)
    root = make_addon_project(tmp_path / "proj")
    suite_dir = _compile_private_suite(root)
    out = _cli_gherkin(["--suite-dir", str(suite_dir)], monkeypatch, root,
                       fake)
    assert "gut_diagnostics" not in out, out.get("gut_diagnostics")
    assert "gut_diagnostics" not in (out.get("summary") or {})


def test_gherkin_probe_keys_output_lands_diagnostics(tmp_path, monkeypatch):
    """DEF-3（§SPEC-009/010）：`--gherkin-probe-keys` 形态经 CLI 入口
    跑 GUT——坏脚本在场时命令输出顶层落同形键、`summary` 不重复。"""
    from tests.unit.gherkin_fixtures import make_addon_project
    fake = _fake_engine_with_bad_script(True)
    root = make_addon_project(tmp_path / "proj")
    out = _cli_gherkin(["--gherkin-probe-keys", "demo"], monkeypatch, root,
                       fake)
    assert out.get("gut_diagnostics"), out
    assert any("test_bad.gd" in (d.get("script") or d["text"])
               for d in out["gut_diagnostics"]), out["gut_diagnostics"]
    assert "gut_diagnostics" not in (out.get("summary") or {}), \
        "顶层有键时 summary 不得重复"
