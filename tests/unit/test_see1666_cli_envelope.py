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
    return _snapshot_files({"a.gd": {"entries": entries}}, entries)


def _snapshot_files(files: dict, entries=None) -> dict:
    """按 files 全量构造快照（深层形态用例用）；entries 仅用于 summary 计数。"""
    return {
        "snapshot_version": "func-registry-snapshot/1",
        "project_root": "/proj",
        "summary": {"func_entries": len(entries or []), "lambda_entries": 0,
                    "unparseable": 0, "inner_class_files": 0},
        "files": files,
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

    def test_parse_error_file_entries_pass(self, tmp_path, capsys):
        """对照（Atlas 复核 R1）：产出形态含 `parse: error` 的空 entries
        （build_file_registry 对解析失败文件的产出）照常通过校验。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files(
            {"bad.gd": {"parse": "error", "reason": "boom",
                        "entries": [], "inner_classes": []}})),
            encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"bad.gd": {"parse": "error", "reason": "boom",
                        "entries": [], "inner_classes": []}})),
            encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True

    def test_file_registry_not_an_object_named(self, tmp_path, capsys):
        """Atlas 复核 R1：files 的值不是对象（{"a.gd": 5}）→ 具名信封，
        不再裸 AttributeError。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files({"a.gd": 5})),
                       encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"a.gd": {"entries": [_entry("a.gd::f", "h1")]}})),
            encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "a.gd" in doc["failures"][0]["reason"]

    def test_entries_not_a_list_named(self, tmp_path, capsys):
        """Atlas 复核 R1：entries 不是列表（字符串）→ 具名信封。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files({})), encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"a.gd": {"entries": "x.gd::f"}})), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "entries" in doc["failures"][0]["reason"]

    def test_entry_not_an_object_named(self, tmp_path, capsys):
        """Atlas 复核 R1：条目不是对象（[5]）→ 具名信封。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files({})), encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"a.gd": {"entries": [5]}})), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "entries" in doc["failures"][0]["reason"]

    def test_entry_missing_diff_keys_named(self, tmp_path, capsys):
        """Atlas 复核 R1：条目缺 diff 实际解引用的四键
        （fid/body_hash/kind/lex_scope）→ 具名信封，不再裸 KeyError。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files({})), encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"a.gd": {"entries": [{"fid": "a.gd::f"}]}})), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        reason = doc["failures"][0]["reason"]
        assert "body_hash" in reason and "kind" in reason \
            and "lex_scope" in reason

    @pytest.mark.parametrize("bad_fid", [["a.gd::f"], 5, None],
                             ids=["list", "number", "null"])
    def test_entry_fid_not_a_string_named(self, tmp_path, capsys, bad_fid):
        """Atlas 复核 R2：条目 fid 不是字符串（列表 → unhashable；数字/
        null → .split() AttributeError）→ 具名信封。fid 是 diff 的身份
        键（dict key + escape-dir split），以产出形态（字符串）为准。"""
        old = tmp_path / "old.json"
        new = tmp_path / "new.json"
        old.write_text(json.dumps(_snapshot_files({})), encoding="utf-8")
        new.write_text(json.dumps(_snapshot_files(
            {"a.gd": {"entries": [{"fid": bad_fid, "kind": "func",
                                   "lex_scope": [],
                                   "body_hash": "h"}]}})),
            encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "fid" in doc["failures"][0]["reason"]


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


class TestRiskPerformanceInput:
    """§SPEC-003（B-BUG-011 + 同类）：risk 性能输入非法 → 信封承载，
    拒绝点与同参数非 JSON 失败同位（早于测量车道）。"""

    def _risk_argv(self, tmp_path, perf: Path) -> list[str]:
        project = _make_project(tmp_path / "proj")
        return ["measure", "risk", "src_game/calc.gd",
                "--project-root", str(project),
                "--report", str(tmp_path / "r.json"),
                "--performance-file", str(perf), "--skip-measure"]

    def test_retired_key_named_envelope(self, tmp_path, capsys):
        """B-053b：退役键仍是失败（fail-loud 保留），只换信封载体。"""
        perf = tmp_path / "perf-legacy.json"
        perf.write_text('{"acceptance_cost": 1.0}\n', encoding="utf-8")
        rc, captured = _run_cli(capsys, self._risk_argv(tmp_path, perf))
        doc = _assert_named_failure(rc, captured, "measure.risk")
        reason = doc["failures"][0]["reason"]
        assert "acceptance_cost" in reason
        assert "retired" in reason
        assert "never dropped silently" in reason

    def test_retired_key_rejected_before_measurement_lanes(
            self, tmp_path, capsys, monkeypatch):
        """退役键拒绝必须早于任何测量车道：车道函数被钉哨兵，若被调用
        即哨兵抛错——拒绝发生意味着哨兵从未触发。"""
        from godot_qa_toolkit.risk import shadow as shadow_mod

        def _no_lane(*a, **k):
            raise AssertionError("measurement lane must not run for a "
                                 "retired performance key")
        perf = tmp_path / "perf-legacy.json"
        perf.write_text('{"acceptance_cost": 1.0}\n', encoding="utf-8")
        project = _make_project(tmp_path / "proj")
        monkeypatch.setattr(shadow_mod, "default_measure",
                            lambda root: _no_lane)
        argv = ["measure", "risk", "src_game/calc.gd",
                "--project-root", str(project),
                "--report", str(tmp_path / "r.json"),
                "--performance-file", str(perf)]
        rc, captured = _run_cli(capsys, argv)
        _assert_named_failure(rc, captured, "measure.risk")

    def test_non_object_json_named(self, tmp_path, capsys):
        """§SPEC-007 已知同类点：合法 JSON 但非对象 → 具名信封，
        不再裸 AttributeError。"""
        perf = tmp_path / "perf-list.json"
        perf.write_text("[1, 2]\n", encoding="utf-8")
        rc, captured = _run_cli(capsys, self._risk_argv(tmp_path, perf))
        doc = _assert_named_failure(rc, captured, "measure.risk")
        assert "JSON object" in doc["failures"][0]["reason"]

    def test_non_json_named_unchanged(self, tmp_path, capsys):
        """B-053c 对照：非 JSON 的具名信封保持。"""
        perf = tmp_path / "perf-bad.json"
        perf.write_text("not json at all\n", encoding="utf-8")
        rc, captured = _run_cli(capsys, self._risk_argv(tmp_path, perf))
        _assert_named_failure(rc, captured, "measure.risk",
                              "performance_file_unparseable")

    def test_report_write_failure_named_unchanged(self, tmp_path, capsys):
        """§SPEC-021 对照：risk --report 写失败的具名信封保持。"""
        project = _make_project(tmp_path / "proj")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "nodir" / "shadow.json"),
            "--skip-measure"])
        _assert_named_failure(rc, captured, "measure.risk", "shadow.json")

    def test_valid_performance_file_success_unchanged(
            self, tmp_path, capsys):
        """B-053 对照：合法 gherkin_cost 性能文件成功路径不变。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-ok.json"
        perf.write_text('{"gherkin_cost": {"median_s": 1.0}}\n',
                        encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True

    @pytest.mark.parametrize(
        "perf_doc, marker",
        [({"complexity": "x"}, "complexity"),
         ({"coverage": "x"}, "coverage"),
         ({"coverage": [5]}, "coverage[0]"),
         ({"gherkin_cost": "x"}, "gherkin_cost"),
         ({"complexity": {"baseline_median_s": "x"}}, "complexity.baseline_"
          "median_s"),
         ({"coverage": [{"head_median_s": []}]}, "coverage[0].head_median_"
          "s")],
        ids=["complexity-not-object", "coverage-not-list",
             "coverage-row-not-object", "gherkin-cost-not-object",
             "complexity-field-not-number", "coverage-field-not-number"])
    def test_consumed_field_shape_named(self, tmp_path, capsys, perf_doc,
                                        marker):
        """Atlas 复核 R2（§SPEC-003/007）：合法对象但被消费字段形态不对
        （complexity 非对象 / coverage 非对象列表 / 行非对象 / gherkin_
        cost 非对象 / 数值字段非数字）→ 与退役键同位具名拒绝，不再在
        测量车道后裸抛。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-shape.json"
        perf.write_text(json.dumps(perf_doc), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        doc = _assert_named_failure(rc, captured, "measure.risk")
        reason = doc["failures"][0]["reason"]
        assert marker in reason, reason
        assert "JSON" in reason or "number" in reason

    def test_valid_full_block_with_nulls_passes(self, tmp_path, capsys):
        """对照：合法全块（数值字段可缺失/为 null——`or 0.0` 消费容忍）
        照常通过，rc=0。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-full.json"
        perf.write_text(json.dumps({
            "complexity": {"baseline_median_s": 1.5, "head_median_s": None},
            "coverage": [{"baseline_median_s": 2, "head_median_s": 4}],
            "gherkin_cost": {"median_s": 1.0},
        }), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True

    @pytest.mark.parametrize("key", ["complexity", "coverage"],
                             ids=["complexity-null", "coverage-null"])
    def test_container_null_named(self, tmp_path, capsys, key):
        """Atlas 复核 R3（值域扫描 482 例中仅有的 2 例）：容器键在场且取
        值为 null → 具名拒绝（原裸 AttributeError/TypeError——校验把
        null 当缺席，下游 `dict.get(key, default)` 键在场时返回 None）。
        产出形态里这两个键恒为对象/数组，null 按形态不符拒绝。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-null.json"
        perf.write_text(json.dumps({key: None}), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        doc = _assert_named_failure(rc, captured, "measure.risk")
        reason = doc["failures"][0]["reason"]
        assert f"'{key}'" in reason and "null" in reason

    def test_gherkin_cost_null_passes(self, tmp_path, capsys):
        """对照（R3 值域扫描通过例）：`gherkin_cost` 为 null——下游按
        真值跳过不消费、不裸抛，保持 rc=0（不在本轮两取值范围）。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-gc-null.json"
        perf.write_text(json.dumps({"gherkin_cost": None}), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True


class TestScopeFailuresKey:
    """§SPEC-005（R-BUG-5）：scope 三种形态补 `failures` 键；
    退出码与 `ok` 判定不变。"""

    def test_ok_shape_has_empty_failures(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        rc, captured = _run_cli(capsys, [
            "measure", "scope", "--project-root", str(project)])
        assert rc == 0
        doc = json.loads(captured.out)
        assert doc["ok"] is True
        assert doc["failures"] == []

    def test_missing_root_failure_has_failures(self, tmp_path, capsys):
        missing = tmp_path / "does-not-exist"
        rc, captured = _run_cli(capsys, [
            "measure", "scope", "--project-root", str(missing)])
        doc = json.loads(captured.out)
        assert doc["ok"] is False
        assert rc == 1
        assert doc["failures"]
        assert str(missing) in doc["failures"][0]["reason"]

    def test_scope_error_has_failures(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        (project / ".gqt-scope.json").write_text(
            json.dumps({"production": {"exclude": ["addons"]}}),
            encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "scope", "--project-root", str(project)])
        doc = json.loads(captured.out)
        assert doc["ok"] is False
        assert rc == 1
        assert doc["failures"]
        assert doc["failures"][0]["reason"] == doc["summary"]["error"]


class TestGherkinCompileWriteFaces:
    """§SPEC-007 同类点（SEE-1665 转入）：compile 写/读预检点具名化。"""

    def test_compile_success_unchanged(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        rc, captured = _run_cli(capsys, [
            "gherkin", "compile", str(feature),
            "--project-root", str(project), "--write"])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True

    def test_existing_manifest_unreadable_named(self, tmp_path, capsys):
        """既有 key 的 manifest 不可读 → 具名信封（原裸 PermissionError）。"""
        project = _make_project(tmp_path / "proj")
        feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        rc, _ = _run_cli(capsys, [
            "gherkin", "compile", str(feature),
            "--project-root", str(project), "--write"])
        assert rc == 0
        manifest = (project / "gherkin" / "generated"
                    / "demo.manifest.json")
        assert manifest.is_file()
        manifest.chmod(0o000)
        try:
            rc, captured = _run_cli(capsys, [
                "gherkin", "compile", str(feature),
                "--project-root", str(project), "--write"])
            doc = _assert_named_failure(rc, captured, "gherkin")
            assert "demo" in doc["failures"][0]["reason"]
            assert "manifest" in doc["failures"][0]["reason"]
        finally:
            manifest.chmod(0o644)

    def test_private_out_dir_unwritable_named(self, tmp_path, capsys):
        """私有 out-dir 不可写 → 具名信封（原裸 PermissionError）。"""
        project = _make_project(tmp_path / "proj")
        feature = project / "addons" / "gqt_gherkin" / "features" / "demo.feature"
        ro = project / "ro-suite"
        ro.mkdir()
        ro.chmod(0o555)
        try:
            rc, captured = _run_cli(capsys, [
                "gherkin", "compile", str(feature),
                "--project-root", str(project), "--write",
                "--out-dir", str(ro)])
            doc = _assert_named_failure(rc, captured, "gherkin")
            assert "ro-suite" in doc["failures"][0]["reason"] or \
                "write failed" in doc["failures"][0]["reason"]
        finally:
            ro.chmod(0o755)


class TestMeasureRunDiagnoseOutWriteFailure:
    """§SPEC-007 已知同类点：run/diagnose `--out` 写失败具名化
    （真机门内点，单元级注入）。"""

    def _with_report(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        recipe = _recipe_for(project, tmp_path, capsys)
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        return project, recipe, ro

    def test_run_out_unwritable_named(self, tmp_path, capsys, monkeypatch):
        from godot_qa_toolkit.measurement import orchestrator

        monkeypatch.setattr(
            orchestrator, "run_measurement",
            lambda *a, **k: {"ok": True, "arms": [], "summary": {}})
        project, recipe, ro = self._with_report(tmp_path, capsys)
        rc, captured = _run_cli(capsys, [
            "measure", "run", str(project / "src_game"),
            "--project-root", str(project), "--recipe", str(recipe),
            "--out", str(ro / "report.json")])
        _assert_named_failure(rc, captured, "measure.run", "report.json")

    def test_diagnose_out_unwritable_named(
            self, tmp_path, capsys, monkeypatch):
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        monkeypatch.setattr(
            diag_mod, "run_measurement_diagnose",
            lambda *a, **k: {"features": []})
        project, recipe, ro = self._with_report(tmp_path, capsys)
        rc, captured = _run_cli(capsys, [
            "measure", "diagnose", str(project / "src_game"),
            "--project-root", str(project), "--recipe", str(recipe),
            "--features", "demo", "--out", str(ro / "diag.json")])
        _assert_named_failure(rc, captured, "measure.diagnose", "diag.json")

    def test_diagnose_progress_write_named(self, tmp_path, capsys,
                                           monkeypatch):
        """诊断进度落盘（--out 同路径）失败 → MeasurementError 族 →
        具名信封（原裸 OSError，真机路径）。"""
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        real_dump = diag_mod._dump_progress

        def fake_run(project_root, targets, recipe, keys, **kw):
            real_dump({"features": []}, str(kw["progress_out"]))
            return {"features": []}

        monkeypatch.setattr(diag_mod, "run_measurement_diagnose", fake_run)
        project, recipe, ro = self._with_report(tmp_path, capsys)
        rc, captured = _run_cli(capsys, [
            "measure", "diagnose", str(project / "src_game"),
            "--project-root", str(project), "--recipe", str(recipe),
            "--features", "demo", "--out", str(ro / "diag.json")])
        _assert_named_failure(rc, captured, "measure.diagnose", "diag.json")

    def test_run_out_parent_is_file_named(self, tmp_path, capsys,
                                          monkeypatch):
        """Atlas 复核 R1：--out 父目录建不出来（中间是普通文件）→
        自动建目录那一步的 OSError 同样收口为具名信封（原裸
        FileExistsError 逃逸 CLI）。"""
        from godot_qa_toolkit.measurement import orchestrator

        monkeypatch.setattr(
            orchestrator, "run_measurement",
            lambda *a, **k: {"ok": True, "arms": [], "summary": {}})
        project = _make_project(tmp_path / "proj")
        recipe = _recipe_for(project, tmp_path, capsys)
        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory\n", encoding="utf-8")
        escaped = None
        rc = None
        try:
            rc, captured = _run_cli(capsys, [
                "measure", "run", str(project / "src_game"),
                "--project-root", str(project), "--recipe", str(recipe),
                "--out", str(blocker / "report.json")])
        except OSError as e:
            escaped = e
            captured = capsys.readouterr()
        assert escaped is None, (type(escaped).__name__, str(escaped))
        _assert_named_failure(rc, captured, "measure.run", "report.json")

    def test_diagnose_instrumented_leg_log_named(self, tmp_path, capsys,
                                                 monkeypatch):
        """Atlas 复核 R1：插桩腿日志（{out}.<key>.instrumented.log）写
        失败 → 与基线腿/进度同款转 MeasurementError → 具名信封。"""
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        write_leg_log = getattr(diag_mod, "_write_leg_log", None)
        assert write_leg_log is not None, (
            "diagnose._write_leg_log missing — instrumented leg log write "
            "not routed through the named-error path")

        def fake_run(project_root, targets, recipe, keys, **kw):
            write_leg_log(str(kw["progress_out"]), "demo", "instrumented",
                          "gut output\n")
            return {"features": []}

        monkeypatch.setattr(diag_mod, "run_measurement_diagnose", fake_run)
        project, recipe, ro = self._with_report(tmp_path, capsys)
        rc, captured = _run_cli(capsys, [
            "measure", "diagnose", str(project / "src_game"),
            "--project-root", str(project), "--recipe", str(recipe),
            "--features", "demo", "--out", str(ro / "diag.json")])
        _assert_named_failure(rc, captured, "measure.diagnose", "diag.json")


class TestMeasureRunEvidenceAndShardDirs:
    """§SPEC-007（QA F2/F3，真机待取证点实跑坐实）：`measure run` 的
    `--evidence-dir` / `--shard-log-dir` 指向不可写目录时，写不出的
    证据记录 / 分片日志是失败——具名信封承载（MeasurementError 族 →
    CLI 既有 measurement_error 出口），不静默跳过；失败路径的插桩恢复
    由臂层既有 finally 完成（真机取证见交付附件）。"""

    def test_evidence_record_write_unwritable_named(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.measurement import arms
        from godot_qa_toolkit.measurement.backup import MeasurementError

        monkeypatch.setattr(arms, "build_bundle",
                            lambda **k: {"run_uuid": "u1"})
        monkeypatch.setattr(arms, "build_run_record",
                            lambda **k: {"run_uuid": "u1"})
        prepared = {"src": "extends RefCounted\n", "registry": {},
                    "probe_manifest": {"inline": {"probe_plan": [],
                                                  "per_function": []}}}
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        try:
            with pytest.raises(MeasurementError) as ei:
                arms._bundle_with_evidence(
                    prepared, "src_game/calc.gd", "gut_full", "u1", [], 0,
                    True, False, False, False, ro)
        finally:
            ro.chmod(0o755)
        msg = str(ei.value)
        assert "evidence" in msg and str(ro) in msg, msg

    def test_shard_log_dir_unwritable_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.measurement import arms
        from godot_qa_toolkit.measurement.backup import MeasurementError

        class _R:
            returncode = 0
            stdout = "res://tests/unit/test_x.gd\n* test_ok\n"
            stderr = ""

        monkeypatch.setattr(
            arms, "_orch",
            lambda name: (lambda shadow, args, timeout_s,
                          env=None, gate_root=None: (_R(), None)))
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        xdg_homes: list[str] = []
        try:
            with pytest.raises(MeasurementError) as ei:
                arms._shard_run_reps(
                    tmp_path, tmp_path / "shadow", ["-s", "x"], "u1",
                    "gut_full", 0, 1, 10, False, frozenset(), {}, {},
                    str(ro), xdg_homes)
        finally:
            ro.chmod(0o755)
            import shutil
            for xdg in xdg_homes:
                shutil.rmtree(xdg, ignore_errors=True)
        msg = str(ei.value)
        assert "shard log" in msg and str(ro) in msg, msg


class TestCompileKeysAutoSuiteDir:
    """§SPEC-007（QA F1，Leader 裁定在扫描面内）：`gherkin compile
    --keys` 不带 `--out-dir` 时自动私有套件目录建不出（项目根不可写）
    → create_suite_dir 具名化（SuiteError），同一函数的全部调用方
    （run --gherkin-probe-keys / 测量侧私有套件）经既有 SuiteError
    处理走具名失败。"""

    def test_auto_suite_dir_unwritable_named(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        assert not (project / "gherkin").exists()
        project.chmod(0o555)
        try:
            rc, captured = _run_cli(capsys, [
                "gherkin", "compile", "--keys", "demo",
                "--project-root", str(project)])
        finally:
            project.chmod(0o755)
        doc = _assert_named_failure(rc, captured, "gherkin")
        reason = doc["failures"][0]["reason"]
        assert "private suite dir" in reason and "create failed" in reason

    def test_create_suite_dir_suite_error_direct(self, tmp_path):
        """域级直测：create_suite_dir 在根不可写时抛 SuiteError（带目标
        路径），供全部调用方（gherkin/measure 两域）具名消费。"""
        import os as _os

        from godot_qa_toolkit.gherkin.suite import SuiteError, \
            create_suite_dir

        root = tmp_path / "proj"
        root.mkdir()
        (root / "gherkin" / "generated").mkdir(parents=True)
        ro = root / "gherkin" / "generated"
        ro.chmod(0o500)
        try:
            with pytest.raises(SuiteError) as ei:
                create_suite_dir(root)
        finally:
            _os.chmod(ro, 0o755)
        assert "private suite dir create failed" in str(ei.value)
        assert ".gqt-run-" in str(ei.value)


class TestMeasureRunPathTouchPoints:
    """§SPEC-007（QA 定向复验 F4 + 扩圈）：`measure run` 三个输出路径
    在域层触点上的路径形态注入——建不出/写不进一律具名域错误
    （MeasurementError，带目标路径与原因），不再裸 OSError。触点：
    ① stage 级 evidence 目录创建（orchestrator `_measure_stage`）；
    ② `--shard-log-dir` 的 sink 留存副本（shadowio `_read_hits_merged`
    的 retain_dir）；③ `--test-attribution` 产物
    （`_attribution_write_artifact`，`<--out>.attribution.json`）。"""

    def test_evidence_dir_stage_touch_point_named(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.measurement import orchestrator
        from godot_qa_toolkit.measurement.backup import MeasurementError

        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory\n", encoding="utf-8")
        monkeypatch.setattr(orchestrator, "_prepare_targets",
                            lambda *a, **k: {"prepared": {},
                                             "unmeasured": [],
                                             "causal_sites": []})
        monkeypatch.setattr(orchestrator, "_scope_complete",
                            lambda *a, **k: True)
        with pytest.raises(MeasurementError) as ei:
            orchestrator._measure_stage(
                tmp_path, [], "recipe-hash", False, False, False,
                str(blocker), [])
        assert str(blocker) in str(ei.value), str(ei.value)

    def test_sink_retain_touch_point_named(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.measurement import shadowio
        from godot_qa_toolkit.measurement.backup import MeasurementError, \
            file_key8

        sink_dir = tmp_path / "xdg_user"
        sink_dir.mkdir()
        monkeypatch.setattr(shadowio, "_project_name", lambda root: "proj")
        monkeypatch.setattr(shadowio, "_shard_user_dir",
                            lambda xdg, proj: sink_dir)
        key8 = file_key8("src_game/calc.gd")
        (sink_dir / f"qa-coverage-hits-u1-123-{key8}.txt").write_text(
            "0\n3\n", encoding="utf-8")
        retain = tmp_path / "blocker"
        retain.write_text("not a directory\n", encoding="utf-8")
        with pytest.raises(MeasurementError) as ei:
            shadowio._read_hits_merged(
                tmp_path, "u1", "src_game/calc.gd", [0, 1, 2, 3],
                [str(tmp_path / "xdg")], retain_dir=retain, consume=True)
        assert str(retain) in str(ei.value), str(ei.value)

    def test_attribution_artifact_touch_point_named(self, tmp_path):
        from godot_qa_toolkit.measurement import attribution
        from godot_qa_toolkit.measurement.backup import MeasurementError

        blocker = tmp_path / "blocker"
        blocker.write_text("not a directory\n", encoding="utf-8")
        target = blocker / "r.json.attribution.json"
        with pytest.raises(MeasurementError) as ei:
            attribution._attribution_write_artifact({"probe": 1},
                                                    str(target))
        assert str(target) in str(ei.value), str(ei.value)

    def test_attribution_artifact_control_creates_parents(self, tmp_path):
        from godot_qa_toolkit.measurement import attribution

        target = tmp_path / "a" / "b" / "r.json.attribution.json"
        out = attribution._attribution_write_artifact({"probe": 1},
                                                      str(target))
        assert out == str(target) and target.is_file()


class TestCreateSuiteDirMarkerFailureNoResidue:
    """§SPEC-007（QA O2，LOW）：私有套件目录建成但所有权标记写失败时，
    失败前回收刚建的目录（半建的未标记目录不得残留——`_cleanup_suite_dir`
    会把它判 kept-caller-owned 而永久遗留）。"""

    def test_marker_failure_leaves_no_dir(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.gherkin.suite import SUITE_OWNER_MARKER, \
            SuiteError, create_suite_dir

        root = tmp_path / "proj"
        gen = root / "gherkin" / "generated"
        gen.mkdir(parents=True)
        real_write = Path.write_text

        def failing_write(self, *a, **k):
            if self.name == SUITE_OWNER_MARKER:
                raise OSError(28, "No space left on device")
            return real_write(self, *a, **k)

        monkeypatch.setattr(Path, "write_text", failing_write)
        with pytest.raises(SuiteError) as ei:
            create_suite_dir(root)
        assert "private suite dir create failed" in str(ei.value)
        leftover = sorted(p.name for p in gen.glob(".gqt-run-*"))
        assert leftover == [], leftover

    def test_attribution_artifact_dangling_symlink_named(self, tmp_path):
        """QA 复验目标3 形态：目标是悬空符号链接 → 具名拒绝，不穿透
        symlink 写（§SPEC-019 symlink 逃逸防线同语义）。"""
        from godot_qa_toolkit.measurement import attribution
        from godot_qa_toolkit.measurement.backup import MeasurementError

        target = tmp_path / "tgt.attribution.json"
        target.symlink_to(tmp_path / "nowhere")
        with pytest.raises(MeasurementError) as ei:
            attribution._attribution_write_artifact({"probe": 1},
                                                    str(target))
        assert str(target) in str(ei.value), str(ei.value)
        assert "symlink" in str(ei.value)
        assert not (tmp_path / "nowhere").exists(), "不得穿透悬空 symlink 写"
