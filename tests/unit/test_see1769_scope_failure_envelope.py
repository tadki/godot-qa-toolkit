"""SEE-1769 §SPEC-012：`measure scope` 三条失败路径的信封格式与成功路径
一致（`ensure_ascii=False`、缩进 2）；stdout 仍恰一个 JSON，退出码不变。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"


def _run_cli(*argv: str, env_extra: dict | None = None
             ) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["GQT_AUTO_IMPORT"] = "0"
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *argv],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def _assert_envelope(stdout: str, rc: int, expected_ok: bool,
                     expected_rc: int, error_sub: str) -> dict:
    assert rc == expected_rc, (rc, stdout)
    assert stdout.strip(), stdout
    # 恰一个 JSON 文档：能整体解析且解析后无剩余内容。
    decoder = json.JSONDecoder()
    doc, end = decoder.raw_decode(stdout)
    assert not stdout[end:].strip(), stdout
    assert doc["tool"] == "measure.scope"
    assert doc["ok"] is expected_ok
    assert error_sub in doc["summary"]["error"], doc["summary"]
    # 同一文档按成功路径的序列化口径重排后逐字节一致：
    # ensure_ascii=False（非 ASCII 不转义）+ indent=2。
    expected = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    assert stdout == expected, (stdout, expected)
    return doc


def test_missing_project_root_keeps_envelope_format(tmp_path: Path) -> None:
    rc, out, err = _run_cli(
        "measure", "scope", "--project-root", str(tmp_path / "no-such-dir"))
    assert "Traceback" not in err
    doc = _assert_envelope(out, rc, False, 1, "not found")


def test_non_ascii_error_text_is_not_escaped(tmp_path: Path) -> None:
    # ScopeError 文案经 discover_scope 抛出：用不可读的规则文件触发中文/
    # 引号错误文案，确认 ensure_ascii=False 直出。
    root = tmp_path / "proj"
    root.mkdir()
    (root / ".gqt-scope.json").write_text("{ not json 中文", encoding="utf-8")
    rc, out, err = _run_cli("measure", "scope", "--project-root", str(root))
    assert "Traceback" not in err
    doc = _assert_envelope(out, rc, False, 1, "scope rules")
    assert "\\u" not in out, out
    assert "中文" in out, out


def test_discovery_failure_keeps_envelope_format(
        tmp_path: Path, monkeypatch, capsys) -> None:
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit.projectroot import ProjectRootError

    def boom(_arg):
        raise ProjectRootError("no project.godot above 中文目录")

    monkeypatch.setattr("godot_qa_toolkit.projectroot.resolve_project_root",
                        boom)
    args = cli_mod.build_parser().parse_args(["measure", "scope"])
    rc = cli_mod.cmd_measure_scope(args)
    captured = capsys.readouterr()
    doc = _assert_envelope(captured.out, rc, False, 1,
                           "no project.godot above 中文目录")


def test_scope_error_keeps_envelope_format(
        tmp_path: Path, monkeypatch, capsys) -> None:
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit.measurement.classify import ScopeError

    root = tmp_path / "proj"
    root.mkdir()

    def boom(_root):
        raise ScopeError("范围规则不可读：中文原因")

    monkeypatch.setattr("godot_qa_toolkit.measurement.classify.discover_scope",
                        boom)
    args = cli_mod.build_parser().parse_args(
        ["measure", "scope", "--project-root", str(root)])
    rc = cli_mod.cmd_measure_scope(args)
    captured = capsys.readouterr()
    doc = _assert_envelope(captured.out, rc, False, 1, "范围规则不可读")
    assert "\\u" not in captured.out
