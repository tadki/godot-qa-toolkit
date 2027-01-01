"""SEE-1769 §SPEC-011：`measure risk --core-tests` 指向不存在路径时在
测量与评分前具名失败；合法空覆盖与错误配置必须可区分。

判据（J-011）：
- 不存在的 `--core-tests` → exit 1、`ok=false`、`summary.error ==
  failures[0].reason` 含该路径；零引擎拉起、无报告/零覆盖诊断；
- 默认 `res://tests/unit/` 在项目里不存在同样具名失败，文案提示传
  `--core-tests`；
- `--skip-measure` 不校验；
- 合法空覆盖（存在、含测试但未覆盖目标）行为不变：
  `coverage_diagnostic[].unit_covered_lines == 0`。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

from tests.unit.attribution_fixtures import line_facts_map  # noqa: E402

TARGET_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func work(n: int) -> int:\n"
    "\tvar acc = 0\n"
    "\tfor i in range(n):\n"
    "\t\tacc += i\n"
    "\treturn acc\n"
)


def _project(tmp_path: Path, *, with_unit_tests: bool) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text(
        "# gut\n", encoding="utf-8")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="risk"\n',
        encoding="utf-8")
    (root / "src_game").mkdir(parents=True)
    (root / "src_game" / "calc.gd").write_text(TARGET_SRC, encoding="utf-8")
    if with_unit_tests:
        (root / "tests" / "unit").mkdir(parents=True)
        (root / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\nfunc test_ok():\n\tassert_true(true)\n",
            encoding="utf-8")
    return root


def _run_cli(project: Path, extra: list[str], env_extra: dict | None = None
             ) -> tuple[int, str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["GQT_AUTO_IMPORT"] = "0"
    env["GQT_ATTRIBUTION_MAP_MODE"] = "off"
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure", "risk",
         str(project / "src_game" / "calc.gd"),
         "--project-root", str(project), *extra],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def test_nonexistent_core_tests_fails_before_measure(tmp_path: Path) -> None:
    project = _project(tmp_path, with_unit_tests=True)
    report = tmp_path / "report.json"
    marker = tmp_path / "engine_launched"
    wrapper = tmp_path / "godot-wrapper"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"echo launched >> {marker}\n"
        "echo '4.6.2-stable.official.stub'\n"
        "exit 0\n", encoding="utf-8")
    wrapper.chmod(0o755)
    rc, out, err = _run_cli(
        project,
        ["--core-tests", "res://tests/nowhere", "--report", str(report)],
        {"GQT_GODOT_BIN": str(wrapper)})
    assert rc == 1, (rc, out, err)
    assert "Traceback" not in err
    doc = json.loads(out)
    assert doc["tool"] == "measure.risk"
    assert doc["ok"] is False
    msg = doc["summary"]["error"]
    assert msg == doc["failures"][0]["reason"], doc
    assert "res://tests/nowhere" in msg, msg
    assert "coverage_diagnostic" not in doc["summary"], doc["summary"]
    assert not report.exists(), "report must not be written"
    assert not marker.exists(), "no engine may be launched"
    assert not (project / ".qa-cache").exists() or not any(
        (project / ".qa-cache").rglob("started.json"))


def test_missing_default_core_tests_fails_with_core_tests_hint(
        tmp_path: Path) -> None:
    project = _project(tmp_path, with_unit_tests=False)
    report = tmp_path / "report.json"
    rc, out, err = _run_cli(
        project, ["--report", str(report)],
        {"GQT_GODOT_BIN": "/bin/false"})
    assert rc == 1, (rc, out, err)
    doc = json.loads(out)
    assert doc["ok"] is False
    msg = doc["summary"]["error"]
    assert msg == doc["failures"][0]["reason"]
    assert "res://tests/unit/" in msg, msg
    assert "--core-tests" in msg, msg
    assert not report.exists()


def test_skip_measure_does_not_validate_core_tests(tmp_path: Path) -> None:
    project = _project(tmp_path, with_unit_tests=False)
    report = tmp_path / "report.json"
    rc, out, err = _run_cli(
        project, ["--core-tests", "res://tests/nowhere", "--skip-measure",
                  "--report", str(report)],
        {"GQT_GODOT_BIN": "/bin/false"})
    assert rc == 0, (rc, out, err)
    doc = json.loads(out)
    assert doc["ok"] is True
    assert report.is_file()


def test_valid_empty_coverage_keeps_unit_covered_lines_zero(
        tmp_path: Path, capsys) -> None:
    project = _project(tmp_path, with_unit_tests=True)
    # 账本中目标行的命中测试不在 --core-tests 的 unit 面内 → unit 诊断 0
    line_facts_map(
        project,
        {"res://tests/other/test_b.gd::t2": {"src_game/calc.gd": [2]}},
        instrumentable={"src_game/calc.gd": [2, 3]},
    )
    # B07a 等价适配：gherkin 臂经账本公开接口补记录与臂状态（不再改写旧图）。
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root_s = str(project)
    ls.put_records(root_s, [ls.make_record(
        root_s, lane="test", arm="gherkin",
        identity="gherkin://features/calc.feature::roll",
        script="res://features/calc.feature",
        lines={"src_game/calc.gd": [2]}, verdict="green",
        feature_key="calc", feature_path="features/calc.feature")],
        meta_updates={"arms_state": {"gherkin": {
            "state": "valid", "invalid_reason": None, "bundles": 1,
            "pairs": 1, "probes_fired": 2, "vacuous": False}}})

    from godot_qa_toolkit.cli import build_parser, cmd_measure_risk

    report = tmp_path / "risk-report.json"
    args = build_parser().parse_args([
        "measure", "risk", str(project / "src_game" / "calc.gd"),
        "--project-root", str(project),
        "--core-tests", "res://tests/unit/",
        "--report", str(report)])
    rc = cmd_measure_risk(args)
    out = json.loads(capsys.readouterr().out)
    assert rc == 0, (rc, out)
    assert out["ok"] is True, out
    report_doc = json.loads(report.read_text(encoding="utf-8"))
    entries = report_doc["coverage_diagnostic"]
    assert entries and entries[0]["unit_covered_lines"] == 0, entries
