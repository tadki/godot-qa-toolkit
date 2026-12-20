"""SEE-1668 §SPEC-001（A-BUG-06）：gherkin run / mutate 接上既有导入引导。

判据：全新克隆（缺 `.godot` 导入缓存）直接 `gherkin run` / `gherkin mutate`
先走 `ensure_import_cache`（与 mutation/coverage/measure run 同一处实现）；
`GQT_AUTO_IMPORT=0` 逃生门下缓存不全的失败原因指向导入缓存缺失本身，
不再只有 `V2: harness smoke_check red`；`compile` 不引入引擎调用。

自包含：不依赖其它脚本的执行顺序或残留状态；快车道（stub godot）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import pytest

from godot_qa_toolkit.cli import build_parser
from godot_qa_toolkit.projectroot import ImportBootstrapError
from godot_qa_toolkit import cli_preflight
from godot_qa_toolkit import cli_envelope


class _FakeSuite:
    """compile_feature 返回形状的最小替身（ir/manifest 两键）。"""

    ir = {"feature": "mini", "cases": [{"name": "s"}]}
    manifest = {"ir_hash": "deadbeef"}
    feature_key = "mini"


def _write_project(tmp_path, *, with_gut: bool = True,
                   complete_cache: bool = False) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "project.godot").write_text("config_version=5\n")
    if with_gut:
        (proj / "addons" / "gut").mkdir(parents=True)
        (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    if complete_cache:
        godot_dir = proj / ".godot"
        godot_dir.mkdir()
        for name in ("uid_cache.bin", "imported",
                     "global_script_class_cache.cfg"):
            (godot_dir / name).write_text("")
    return proj


def _run_args(proj: Path, command: str, extra=None):
    argv = ["gherkin", command, "--project-root", str(proj)]
    if command in ("run", "mutate"):
        argv += ["--key", "hotkey_h_toggle"]
    if extra:
        argv += extra
    return build_parser().parse_args(argv)


def _stub_ok() -> dict:
    return {"tool": "gherkin", "ok": True, "summary": {}, "failures": []}


_LAST_EMIT: dict | None = None


@pytest.fixture(autouse=True)
def _capture_emit(monkeypatch):
    """捕获 _emit 的 payload（cmd_gherkin 返回码之外的信封断言面；不打印、
    不改契约）。"""
    global _LAST_EMIT
    _LAST_EMIT = None
    from godot_qa_toolkit import cli

    real_emit = cli._emit

    def spy(result):
        global _LAST_EMIT
        _LAST_EMIT = result
        return real_emit(result)

    monkeypatch.setattr(cli_envelope, "_emit", spy)
    yield
    _LAST_EMIT = None


class TestRunMutateBootstrap:
    def test_run_calls_ensure_import_cache_before_engine(self, tmp_path,
                                                         monkeypatch):
        """A-BUG-06 判据①：run 先走导入引导再拉引擎（缓存齐全副本上
        引导廉价通过，引擎照常拉起）。"""
        proj = _write_project(tmp_path, complete_cache=True)
        calls = []

        def fake_bootstrap(root, **kwargs):
            calls.append(str(root))

        monkeypatch.setattr("godot_qa_toolkit.projectroot.ensure_import_cache",
                            fake_bootstrap)
        monkeypatch.setattr("godot_qa_toolkit.gherkin.run.run_suite",
                            lambda *a, **k: _stub_ok())
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(proj, "run"))
        assert rc == 0
        assert calls == [str(proj)]

    def test_mutate_calls_ensure_import_cache_before_engine(self, tmp_path,
                                                            monkeypatch):
        """A-BUG-06 判据②：mutate 同样先走导入引导（缓存齐全副本）。"""
        proj = _write_project(tmp_path, complete_cache=True)
        calls = []

        def fake_bootstrap(root, **kwargs):
            calls.append(str(root))

        monkeypatch.setattr("godot_qa_toolkit.projectroot.ensure_import_cache",
                            fake_bootstrap)
        monkeypatch.setattr(
            "godot_qa_toolkit.gherkin.mutate_runner.run_mutate",
            lambda *a, **k: _stub_ok())
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(proj, "mutate"))
        assert rc == 0
        assert calls == [str(proj)]

    def test_bootstrap_failure_emits_named_json_exit_1(self, tmp_path,
                                                       monkeypatch):
        """导入失败 fail-loud：具名 JSON（ok=false），不落到引擎腿。"""
        proj = _write_project(tmp_path)

        def boom(root, **kwargs):
            raise ImportBootstrapError(
                f"auto import failed for {root}: rc=7 (auto import needs godot)")

        monkeypatch.setattr("godot_qa_toolkit.projectroot.ensure_import_cache",
                            boom)
        engine_calls = []
        monkeypatch.setattr("godot_qa_toolkit.gherkin.run.run_suite",
                            lambda *a, **k: engine_calls.append(1))
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(proj, "run"))
        assert rc == 1
        assert engine_calls == []  # 导入失败不拉引擎
        assert _LAST_EMIT is not None
        assert _LAST_EMIT["ok"] is False
        assert "auto import failed" in _LAST_EMIT["summary"]["error"]

    def test_escape_hatch_incomplete_cache_fails_named_not_v2(
            self, tmp_path, monkeypatch):
        """GQT_AUTO_IMPORT=0 逃生门下缓存不全：失败原因指向导入缓存缺失
        本身（含 godot --import 修复指令），不再只有 V2: harness smoke_check
        red。"""
        proj = _write_project(tmp_path)
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        engine_calls = []
        monkeypatch.setattr(
            "godot_qa_toolkit.gherkin.run.run_suite",
            lambda *a, **k: engine_calls.append(1) or _stub_ok())
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(proj, "run"))
        assert rc == 1
        assert engine_calls == []
        assert _LAST_EMIT is not None
        reason = _LAST_EMIT["summary"]["error"]
        assert "import cache" in reason
        assert "--import" in reason  # 修复指令在场
        assert "V2" not in reason  # 不再只有 harness smoke_check 文案

    def test_complete_cache_passes_gate_and_runs(self, tmp_path, monkeypatch):
        """已导入副本（判据齐全）不误伤：引导通过、引擎照常拉起。"""
        proj = _write_project(tmp_path)
        godot_dir = proj / ".godot"
        godot_dir.mkdir()
        for name in ("uid_cache.bin", "imported",
                     "global_script_class_cache.cfg"):
            (godot_dir / name).write_text("")
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")  # 缓存齐全时逃生门无影响
        engine_calls = []
        monkeypatch.setattr(
            "godot_qa_toolkit.gherkin.run.run_suite",
            lambda *a, **k: engine_calls.append(1) or _stub_ok())
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(proj, "run"))
        assert rc == 0
        assert len(engine_calls) == 1


class TestCompileNoBootstrap:
    def test_compile_does_not_invoke_import_bootstrap(self, tmp_path,
                                                      monkeypatch):
        """compile 不引入引擎调用：不触发 ensure_import_cache。"""
        proj = _write_project(tmp_path)
        feature = proj / "addons" / "gqt_gherkin" / "features"
        feature.mkdir(parents=True)
        (feature / "mini.feature").write_text(
            "Feature: mini\n  Scenario: s\n    Given a\n    When b\n"
            "    Then c\n")
        calls = []

        def fake_bootstrap(root, **kwargs):
            calls.append(str(root))

        monkeypatch.setattr("godot_qa_toolkit.projectroot.ensure_import_cache",
                            fake_bootstrap)
        monkeypatch.setattr("godot_qa_toolkit.gherkin.compile.compile_feature",
                            lambda *a, **k: (_FakeSuite(), None))
        from godot_qa_toolkit import cli

        rc = cli.cmd_gherkin(_run_args(
            proj, "compile",
            extra=["addons/gqt_gherkin/features/mini.feature", "--write"]))
        assert rc == 0
        assert calls == []


class TestDirectoryPositionalForm:
    def test_directory_positional_form_bootstraps_actual_root(self, tmp_path,
                                                              monkeypatch):
        """CR-2：`directory` 位置参数是「alternative project root」，引擎
        在它里面跑——引导与门作用于它，不再恒用 --project-root（该形态下
        全新克隆此前拿不到导入引导）。"""
        (tmp_path / "main").mkdir()
        (tmp_path / "alt").mkdir()
        main = _write_project(tmp_path / "main")
        alt = _write_project(tmp_path / "alt")  # 无 .godot（缺缓存形态）
        monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
        calls = []

        def fake_bootstrap(root, **kwargs):
            calls.append(str(root))

        monkeypatch.setattr("godot_qa_toolkit.projectroot.ensure_import_cache",
                            fake_bootstrap)
        engine_calls = []
        monkeypatch.setattr("godot_qa_toolkit.gherkin.run.run_suite",
                            lambda *a, **k: engine_calls.append(1))
        from godot_qa_toolkit import cli

        argv = ["gherkin", "run", str(alt), "--project-root", str(main),
                "--key", "hotkey_h_toggle"]
        rc = cli.cmd_gherkin(build_parser().parse_args(argv))
        assert calls == [str(alt)]  # 引导作用于 directory 根
        assert rc == 1
        assert engine_calls == []
        assert _LAST_EMIT is not None
        # 门也在同一根上：失败原因指向 alt 的导入缓存缺失
        assert "import cache" in _LAST_EMIT["summary"]["error"]
        assert str(alt) in _LAST_EMIT["summary"]["error"]
