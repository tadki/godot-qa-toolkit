"""SEE-1666 — CLI 输出契约统一收口行为钉（写盘失败/非法输入 → 统一信封）。

覆盖（判据与缺陷登记册见 issue SEE-1666 description）：
- §SPEC-001（B-BUG-001）：`measure suite --out` 父目录缺失 → 具名信封；
- §SPEC-002（A-BUG-03）：parity `--report`/`--registry-out`、
  registry-diff `--out` 写盘失败 → 具名信封（带目标路径与原因）；
- §SPEC-003（B-BUG-011）：risk `--performance-file` 退役键由信封承载
  （fail-loud 保留），合法 JSON 非对象同类收口；
- §SPEC-004（A-BUG-04/21）：registry-diff 快照形态校验（parity 报告与
  `{}` 不再被接受，缺文件/损坏的具名失败保持）；
- §SPEC-005（R-BUG-5）：`measure scope` 三种形态补 `failures` 键；
- §SPEC-007 同类点：gherkin compile 既有 key manifest 不可读（SEE-1665
  转入）与私有 out-dir 写失败具名化；measure run / diagnose `--out`
  写失败具名化（真机门内点，单元级注入）。

契约：失败时 stdout 恰好一个 JSON（tool / ok=false / summary.error /
failures[].reason）、exit 1、stderr 无 traceback；除缺陷行为外默认
路径不变（各成功路径对照组就地钉住）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import godot_qa_toolkit.cli as cli
from tests.unit.gherkin_fixtures import FEATURE, make_addon_project

FEATURE_TEXT = FEATURE


def _make_project(root: Path) -> Path:
    """最小可测 Godot 项目：生产 .gd + GUT 面 + gherkin addon 骨架。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="see1666"\n',
        encoding="utf-8")
    (root / "src_game").mkdir(exist_ok=True)
    (root / "src_game" / "calc.gd").write_text(
        "extends RefCounted\nclass_name Calc\n\n"
        "func add(a: int, b: int) -> int:\n\treturn a + b\n",
        encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_x.gd").write_text(
        "extends RefCounted\n\nfunc test_ok() -> void:\n\tpass\n",
        encoding="utf-8")
    (root / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text(
        "# gut stub\n", encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        json.dumps({"dirs": ["tests"], "include_subdirs": True}),
        encoding="utf-8")
    make_addon_project(root, features={"demo": FEATURE_TEXT}, gut=False,
                       gutconfig=False)
    return root


def _recipe_for(project: Path, tmp_path: Path, capsys) -> Path:
    """真 recipe（suite 产物）：diagnose/run 的合法输入对照。
    suite 信封随即消费，避免污染后续断言的 stdout 捕获。"""
    out = tmp_path / "recipe.json"
    rc = cli.main(["measure", "suite", "--project-root", str(project),
                   "--out", str(out)])
    capsys.readouterr()
    assert rc == 0
    return out


def _run_cli(capsys, argv: list[str]):
    rc = cli.main(argv)
    captured = capsys.readouterr()
    return rc, captured


def _assert_named_failure(rc, captured, tool: str, reason_part: str = ""):
    """统一信封断言：stdout 恰好一个 JSON、exit 1、stderr 无 traceback。"""
    doc = json.loads(captured.out)
    assert "Traceback" not in captured.err, captured.err
    assert rc == 1, (rc, doc)
    assert doc["tool"] == tool
    assert doc["ok"] is False
    assert doc["summary"]["error"], doc
    assert doc["failures"], doc
    reason = doc["failures"][0]["reason"]
    assert reason, doc
    if reason_part:
        assert reason_part in reason, reason
    return doc


def _snapshot(entries: list[dict]) -> dict:
    """func-registry-snapshot/1 形态的最小合法快照。"""
    return {
        "snapshot_version": "func-registry-snapshot/1",
        "project_root": "/proj",
        "summary": {"func_entries": len(entries), "lambda_entries": 0,
                    "unparseable": 0, "inner_class_files": 0},
        "files": {"a.gd": {"entries": entries}},
    }


def _entry(fid: str, body_hash: str) -> dict:
    return {"fid": fid, "kind": "func", "lex_scope": [],
            "body_hash": body_hash}


class TestSuiteOutWriteFailure:
    """§SPEC-001（B-BUG-001）：suite --out 写失败具名。"""

    def test_missing_parent_dir_named_envelope(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        out = tmp_path / "nodir" / "recipe.json"
        rc, captured = _run_cli(capsys, [
            "measure", "suite", "--project-root", str(project),
            "--out", str(out)])
        doc = _assert_named_failure(rc, captured, "measure.suite",
                                    "recipe.json")
        assert "nodir" in doc["failures"][0]["reason"]

    def test_existing_parent_success_unchanged(self, tmp_path, capsys):
        """成功路径对照组（B-001/B-011 行为不变）。"""
        project = _make_project(tmp_path / "proj")
        out = tmp_path / "work" / "recipe.json"
        (tmp_path / "work").mkdir()
        rc, captured = _run_cli(capsys, [
            "measure", "suite", "--project-root", str(project),
            "--out", str(out)])
        assert rc == 0
        doc = json.loads(captured.out)
        assert doc["ok"] is True
        assert out.is_file()


class TestParityWriteFailure:
    """§SPEC-002（A-BUG-03）：parity 输出路径写失败具名。"""

    def test_report_missing_parent_named_envelope(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        rc, captured = _run_cli(capsys, [
            "measure", "parity", str(project / "src_game"),
            "--project-root", str(project),
            "--report", str(tmp_path / "nodir" / "parity.json")])
        _assert_named_failure(rc, captured, "measure.parity", "parity.json")

    def test_registry_out_missing_parent_named_envelope(
            self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        report = tmp_path / "p.json"
        rc, captured = _run_cli(capsys, [
            "measure", "parity", str(project / "src_game"),
            "--project-root", str(project),
            "--report", str(report),
            "--registry-out", str(tmp_path / "nodir" / "reg.json")])
        _assert_named_failure(rc, captured, "measure.parity", "reg.json")
        assert not report.exists(), "registry-out 失败时 report 不得假写"

    def test_report_failure_after_registry_write_no_fake_ok(
            self, tmp_path, capsys):
        """先写 registry-out 成功、后写 report 失败 → ok=false 信封，
        不得假 ok=true（高风险通道：先落盘产物不得翻转出口）。"""
        project = _make_project(tmp_path / "proj")
        reg = tmp_path / "reg.json"
        rc, captured = _run_cli(capsys, [
            "measure", "parity", str(project / "src_game"),
            "--project-root", str(project),
            "--report", str(tmp_path / "nodir" / "parity.json"),
            "--registry-out", str(reg)])
        _assert_named_failure(rc, captured, "measure.parity", "parity.json")
        assert reg.is_file(), "已成功落盘的快照保留"

    def test_success_path_unchanged(self, tmp_path, capsys):
        """A-150 形态：双写成功 rc=0（对照）。"""
        project = _make_project(tmp_path / "proj")
        report = tmp_path / "parity.json"
        reg = tmp_path / "reg.json"
        rc, captured = _run_cli(capsys, [
            "measure", "parity", str(project / "src_game"),
            "--project-root", str(project),
            "--report", str(report), "--registry-out", str(reg)])
        assert rc == 0
        doc = json.loads(captured.out)
        assert doc["ok"] is True
        assert report.is_file() and reg.is_file()


class TestRegistryDiffShapeValidation:
    """§SPEC-004（A-BUG-04/21）：快照形态校验，基准 = func-registry-snapshot/1。"""

    @pytest.fixture()
    def snapshots(self, tmp_path):
        old = tmp_path / "old-reg.json"
        new = tmp_path / "new-reg.json"
        old.write_text(json.dumps(_snapshot([_entry("a.gd::f", "h1")])),
                       encoding="utf-8")
        new.write_text(json.dumps(_snapshot([
            _entry("a.gd::f", "h1"), _entry("a.gd::g", "h2")])),
            encoding="utf-8")
        return old, new

    def test_parity_report_as_snapshot_named(self, tmp_path, capsys,
                                             snapshots):
        """A-177：parity 报告（files 为 list）当快照 → 具名拒绝，
        不再裸 AttributeError。"""
        _, new = snapshots
        project = _make_project(tmp_path / "proj")
        parity_report = tmp_path / "parity.json"
        rc, captured = _run_cli(capsys, [
            "measure", "parity", str(project / "src_game"),
            "--project-root", str(project),
            "--report", str(parity_report)])
        assert rc == 0
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(parity_report), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "snapshot" in doc["failures"][0]["reason"].lower()

    def test_empty_objects_rejected(self, tmp_path, capsys):
        """A-178：两个 `{}` 不再当合法快照（原 ok=true rows=[] 为缺陷）。"""
        empty = tmp_path / "empty.json"
        empty.write_text("{}\n", encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(empty), str(empty)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "snapshot_version" in doc["failures"][0]["reason"]

    def test_snapshot_version_mismatch_named(self, tmp_path, capsys):
        doc = _snapshot([])
        doc["snapshot_version"] = "func-registry-snapshot/9"
        bad = tmp_path / "v9.json"
        bad.write_text(json.dumps(doc), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(bad), str(bad)])
        _assert_named_failure(rc, captured, "measure.registry-diff",
                              "func-registry-snapshot/1")

    def test_missing_file_named_unchanged(self, snapshots, tmp_path, capsys):
        """A-174 对照：文件缺失的具名失败保持。"""
        old, new = snapshots
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(tmp_path / "nope.json"),
            str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "nope.json" in doc["failures"][0]["reason"]

    def test_corrupt_json_named_unchanged(self, snapshots, tmp_path, capsys):
        """A-175 对照：损坏 JSON 的具名失败保持。"""
        _, new = snapshots
        corrupt = tmp_path / "corrupt.json"
        corrupt.write_text("{bad json", encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(corrupt), str(new)])
        _assert_named_failure(rc, captured, "measure.registry-diff")

    def test_valid_snapshots_success_unchanged(self, snapshots, tmp_path,
                                               capsys):
        """A-171 对照：合法快照 diff + --out 成功 rc=0。"""
        old, new = snapshots
        out = tmp_path / "diff.json"
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new),
            "--out", str(out)])
        assert rc == 0
        doc = json.loads(captured.out)
        assert doc["ok"] is True
        assert doc["summary"]["added"] == 1
        assert out.is_file()


class TestRegistryDiffOutWriteFailure:
    """§SPEC-002（A-176）：registry-diff --out 写失败具名。"""

    def test_out_missing_parent_named_envelope(self, tmp_path, capsys):
        old = tmp_path / "old-reg.json"
        old.write_text(json.dumps(_snapshot([_entry("a.gd::f", "h1")])),
                       encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(old),
            "--out", str(tmp_path / "nodir" / "diff.json")])
        _assert_named_failure(rc, captured, "measure.registry-diff",
                              "diff.json")


