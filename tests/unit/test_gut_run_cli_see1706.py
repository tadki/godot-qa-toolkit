"""SEE-1706 M8 code-a——``gqt gut run`` 命令行与输出契约钉（§SPEC-001）。

判据面（快车道，无真引擎依赖；域失败出口全部发生在任何引擎拉起之前）：
- 层级：一级新增 ``gut``，下面只有 ``run``；wiring 钉到具名处理器；
  既有四入口的 wiring 不变。
- 用法错（``gqt gut`` 不带子命令、``--jobs`` < 1、未知旗标）→ exit 2 且
  stdout 无 JSON。
- 域失败（项目根不可用 / 引擎不可用 / GUT 缺失 / 选面路径越界 / 空选面）
  → exit 1、恰好一个具名 JSON 信封、零拉起、零 traceback。
- ``tool`` 恒 ``"gut.run"``；信封恰好四个基础键。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from godot_qa_toolkit import cli_preflight
import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))


def _parser():
    from godot_qa_toolkit.cli import build_parser

    return build_parser()


def _command_choices(parser) -> dict:
    for action in parser._actions:
        if action.dest == "command" and hasattr(action, "choices"):
            return action.choices
    raise AssertionError("top-level subparsers action missing")


def _leaf_parser(command: str, leaf: str):
    sub = _command_choices(parser := _parser())[command]
    for action in sub._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            return action.choices[leaf]
    raise AssertionError(f"{command} has no sub-choices for {leaf}")


@pytest.fixture
def proj(tmp_path):
    """无 project.godot 的替身工程（require_import_cache 不设门）。"""
    p = tmp_path / "proj"
    (p / "addons" / "gut").mkdir(parents=True)
    (p / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                       encoding="utf-8")
    t = p / "tests" / "unit"
    t.mkdir(parents=True)
    for name in ("a", "b"):
        (t / f"test_{name}.gd").write_text(f"# test {name}\n",
                                           encoding="utf-8")
    return p


@pytest.fixture
def no_engine(monkeypatch):
    """引擎前置面换成「校验通过、但任何拉起都失败」的钉死替身——域失败
    出口必须零拉起：spawn 若被调用，测试立即红。"""
    from godot_qa_toolkit import cli
    import godot_qa_toolkit.gutexec.engine as gengine

    calls = []

    def _fail_spawn(*a, **k):
        calls.append(a)
        raise AssertionError("engine spawned after a pre-spawn named "
                             "failure")

    monkeypatch.setattr(
        cli_preflight, "_godot_bin_ready",
        lambda root, cmd=None: ("stub-godot", True, ""))
    monkeypatch.setattr(gengine, "spawn_godot", _fail_spawn)
    return calls


def _main(argv):
    from godot_qa_toolkit.cli import main

    return main(argv)


class TestSpec001Hierarchy:
    def test_top_level_has_gut_with_only_run(self):
        choices = _command_choices(_parser())
        assert "gut" in choices
        gut = choices["gut"]
        subs = [sp for sp in gut._actions
                if isinstance(getattr(sp, "choices", None), dict)]
        assert subs, "gut must have a sub-choices action"
        assert set(subs[0].choices) == {"run"}

    def test_gut_run_wired_to_named_handler(self):
        from godot_qa_toolkit.gutrun import cmd_gut_run

        assert _leaf_parser("gut", "run")._defaults.get("func") is cmd_gut_run

    def test_existing_four_entries_wiring_unchanged(self):
        from godot_qa_toolkit import cli

        choices = _command_choices(_parser())
        assert choices["mutation"]._defaults.get("func") is cli.cmd_mutation
        assert choices["doctor"]._defaults.get("func") is cli.cmd_doctor

    def test_gut_run_flag_surface(self):
        args = _parser().parse_args(
            ["gut", "run", "--project-root", "p",
             "--tests", "res://tests/unit/", "--tests", "res://tests/a.gd",
             "--jobs", "3", "--timeout", "99"])
        assert args.project_root == "p"
        assert args.tests == ["res://tests/unit/", "res://tests/a.gd"]
        assert args.jobs == 3
        assert args.timeout == 99
        assert args.godot_bin is None

    def test_gut_run_defaults(self):
        args = _parser().parse_args(["gut", "run", "--project-root", "p"])
        assert args.tests is None
        assert args.jobs is None
        assert args.timeout == 600


class TestSpec001UsageErrors:
    """用法错 → exit 2，stdout 无 JSON。"""

    def test_gut_without_subcommand_exit_2(self, capsys):
        from godot_qa_toolkit.cli import main

        with pytest.raises(SystemExit) as ei:
            main(["gut"])
        assert ei.value.code == 2
        assert capsys.readouterr().out.strip() == ""

    @pytest.mark.parametrize("jobs", ["0", "-1"])
    def test_jobs_below_one_exit_2_no_json(self, jobs, capsys):
        from godot_qa_toolkit.cli import main

        with pytest.raises(SystemExit) as ei:
            main(["gut", "run", "--project-root", "p", "--jobs", jobs])
        assert ei.value.code == 2
        assert capsys.readouterr().out.strip() == ""

    def test_unknown_flag_exit_2_no_json(self, capsys):
        from godot_qa_toolkit.cli import main

        with pytest.raises(SystemExit) as ei:
            main(["gut", "run", "--project-root", "p", "--nope"])
        assert ei.value.code == 2
        assert capsys.readouterr().out.strip() == ""


class TestSpec001DomainFailures:
    """域失败 → exit 1、恰好一个具名 JSON、零拉起、零 traceback。"""

    def test_project_root_unavailable_named_exit1(
            self, capsys, no_engine):
        rc = _main(["gut", "run", "--project-root",
                    "/nonexistent/gqt-gutrun-proj"])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["tool"] == "gut.run"
        assert out["ok"] is False
        assert "error" in out["summary"]
        assert "Traceback" not in captured.err

    def test_engine_unavailable_named_exit1_zero_spawns(
            self, capsys, proj, monkeypatch):
        # 引擎就绪校验失败 → 具名 JSON exit 1，且零拉起（spawn 触发即红；
        # monkeypatch 换 _godot_bin_ready 为失败形态：不依赖宿主机是否装
        # 了 godot）。
        from godot_qa_toolkit import cli
        import godot_qa_toolkit.gutexec.engine as gengine

        spawns = []

        def _fail_ready(*a, **k):
            return ("bad-godot", False, "not executable")

        def _fail_spawn(*a, **k):
            spawns.append(a)
            raise AssertionError("engine spawned despite engine check "
                                 "failure")

        monkeypatch.setattr(cli_preflight, "_godot_bin_ready", _fail_ready)
        monkeypatch.setattr(gengine, "spawn_godot", _fail_spawn)
        rc = _main(["gut", "run", "--project-root", str(proj)])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "error" in out["summary"]
        assert spawns == []  # zero spawn

    def test_gut_addon_missing_named_exit1(self, capsys, tmp_path,
                                           no_engine):
        # 无 project.godot（替身形态）→ 零配置导入引导不触发；GUT 缺失
        # 在任何拉起之前具名拒绝。
        p = tmp_path / "no_gut"
        (p / "tests").mkdir(parents=True)
        rc = _main(["gut", "run", "--project-root", str(p)])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["tool"] == "gut.run"
        assert out["ok"] is False
        assert "error" in out["summary"]

    def test_tests_path_outside_root_named_exit1(self, capsys, proj,
                                                no_engine):
        rc = _main(["gut", "run", "--project-root", str(proj),
                    "--tests", "/outside/the/root.gd"])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "error" in out["summary"]
        assert "outside" in json.dumps(out)

    def test_tests_path_missing_named_exit1(self, capsys, proj,
                                            no_engine):
        rc = _main(["gut", "run", "--project-root", str(proj),
                    "--tests", "res://tests/unit/test_ghost.gd"])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "error" in out["summary"]

    def test_empty_selection_named_exit1(self, capsys, proj, no_engine):
        (proj / "tests" / "empty").mkdir(parents=True)
        rc = _main(["gut", "run", "--project-root", str(proj),
                    "--tests", "res://tests/empty"])
        captured = capsys.readouterr()
        assert rc == 1
        out = json.loads(captured.out)
        assert out["ok"] is False
        assert "error" in out["summary"]


class TestSpec001Envelope:
    def test_stdout_is_exactly_one_json_envelope(self, capsys, proj,
                                                 monkeypatch):
        # 成功路径：stdout 恰好一个 JSON（引擎原始输出不进 stdout——由
        # 「整段 stdout 可解析」钉住），信封恰好四个基础键。
        import godot_qa_toolkit.gutrun as gutrun
        from godot_qa_toolkit.gutexec import RunResult, Selection, LegSpec

        def _fake_run_legs(workspace, selection, legs, **kw):
            assert isinstance(selection, Selection)
            return type("L", (), {"legs": [RunResult(
                status="passed", rc=0, tail="", transport="cold",
                source="text", tests_ran=2, pass_count=2, fail_count=0)],
                "transports": ["cold"], "gate_events": []})()

        monkeypatch.setattr(gutrun, "run_legs", _fake_run_legs)
        rc = _main(["gut", "run", "--project-root", str(proj),
                    "--jobs", "1"])
        captured = capsys.readouterr()
        assert rc == 0
        out = json.loads(captured.out)
        assert set(out.keys()) == {"tool", "ok", "summary", "failures"}
        assert out["tool"] == "gut.run"
        assert out["ok"] is True
        assert out["failures"] == []
