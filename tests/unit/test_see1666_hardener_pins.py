"""SEE-1666 §SPEC-010 硬化钉 — R1 逐点变异存活位点的判别力补强（纯新增）。

覆盖 R1 变异账本中存活位点（harden 轮注入，见交付评论逐点清单）：
- diagnose 腿日志/进度落盘具名化：经 `_diagnose_feature_entry` 真实调用链
  的两个腿调用点（替身直调 `_write_leg_log` 的既有用例触达不到，Atlas
  复核 R1 读码线索），以及可写 `--out` 下不被 CLI 写失败遮蔽的域层
  吞异常方向；
- compile 不可读 manifest 的 reason 语义（unreadable 标注 + PermissionError
  原因在场）；
- registry-diff 快照校验三个被同族「具名拒绝」文本互相遮蔽的形态点
  （顶层非对象 / files 非对象 / entries 非列表——各配会产生裸 traceback
  的取值）；
- risk 性能输入：bool 不是数、`run_shadow_from_paths` 域级入口自校验
  （不被 CLI 层预校验替代）、报告 performance 块承载文件值。
断言全部为行为断言（stdout 信封形态 / 异常类型与文案 / 报告字段值），
触达的文件权限在 finally 还原。
"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

import godot_qa_toolkit.cli as cli
from tests.unit.gherkin_fixtures import FEATURE, make_addon_project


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
    make_addon_project(root, features={"demo": FEATURE}, gut=False,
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


def _snapshot_files(files: dict) -> dict:
    """func-registry-snapshot/1 形态的最小快照（files 全量构造）。"""
    return {
        "snapshot_version": "func-registry-snapshot/1",
        "project_root": "/proj",
        "summary": {"func_entries": 0, "lambda_entries": 0,  # pin: implementation-behavior: _snapshot_files 空快照摘要函数与 lambda 计数均 0
                    "unparseable": 0, "inner_class_files": 0},
        "files": files,
    }


class TestDiagnoseLegLogRealCallSites:
    """腿日志写失败的具名化必须由经 `_diagnose_feature_entry` 的真实
    调用链守住（基线腿 / 插桩腿两个真实调用点各自单独钉住）。"""

    def _prepare(self, tmp_path, monkeypatch):
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        class _R:
            returncode = 0
            stdout = "res://tests/unit/test_x.gd\n* test_ok\n"
            stderr = ""

        root = _make_project(tmp_path / "proj")
        monkeypatch.setattr(diag_mod, "_run_one_gut",
                            lambda *a, **k: (_R(), None))
        backup = tmp_path / "bk"
        backup.mkdir(parents=True, exist_ok=True)
        started = {
            "run_uuid": "hardener-pin",
            "project_root": str(root),
            "files": {},
            "project_godot": (root / "project.godot").read_text(
                encoding="utf-8"),
            "created": [],
        }
        monkeypatch.setattr(diag_mod, "_diagnose_stage_flags",
                            lambda *a, **k: (backup, started, {}, {}, {}))
        monkeypatch.setattr(diag_mod, "compile_keys_to_suite",
                            lambda *a, **k: None)
        feature_by_key = {"demo": {"source": "res://missing.feature"}}
        return diag_mod, root, feature_by_key

    def test_baseline_leg_log_write_failure_named(self, tmp_path,
                                                  monkeypatch):
        from godot_qa_toolkit.measurement.backup import MeasurementError

        diag_mod, root, feature_by_key = self._prepare(tmp_path, monkeypatch)
        logs = tmp_path / "logs"
        logs.mkdir()
        progress_out = logs / "diag.json"
        (logs / "diag.json.demo.baseline.log").mkdir()
        with pytest.raises(MeasurementError) as ei:
            diag_mod._diagnose_feature_entry(
                root, "demo", feature_by_key, {}, 30, str(progress_out))
        msg = str(ei.value)
        assert "baseline log write failed" in msg, msg
        assert str(logs) in msg, msg

    def test_instrumented_leg_log_write_failure_named(self, tmp_path,
                                                      monkeypatch):
        from godot_qa_toolkit.measurement.backup import MeasurementError

        diag_mod, root, feature_by_key = self._prepare(tmp_path, monkeypatch)
        logs = tmp_path / "logs"
        logs.mkdir()
        progress_out = logs / "diag.json"
        (logs / "diag.json.demo.instrumented.log").mkdir()
        with pytest.raises(MeasurementError) as ei:
            diag_mod._diagnose_feature_entry(
                root, "demo", feature_by_key, {}, 30, str(progress_out))
        msg = str(ei.value)
        assert "instrumented log write failed" in msg, msg
        assert str(logs) in msg, msg


class TestDiagnoseNamedWithWritableOut:
    """域层吞异常方向：既有用例的 `--out` 本身不可写，CLI 自己的写失败
    照样出信封、遮蔽域层信号——本组用可写 `--out` 隔离域层失败。"""

    def test_progress_dump_failure_named(self, tmp_path, capsys,
                                         monkeypatch):
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        real_dump = diag_mod._dump_progress
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        try:

            def fake_run(*a, **kw):
                real_dump({"features": []}, str(ro / "diag.json"))
                return {"features": []}

            monkeypatch.setattr(diag_mod, "run_measurement_diagnose",
                                fake_run)
            project = _make_project(tmp_path / "proj")
            recipe = _recipe_for(project, tmp_path, capsys)
            out_dir = tmp_path / "out"
            out_dir.mkdir()
            rc, captured = _run_cli(capsys, [
                "measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project), "--recipe", str(recipe),
                "--features", "demo",
                "--out", str(out_dir / "report.json")])
            _assert_named_failure(rc, captured, "measure.diagnose",
                                  "progress write failed")
        finally:
            ro.chmod(0o755)

    def test_instrumented_leg_log_failure_named(self, tmp_path, capsys,
                                                monkeypatch):
        from godot_qa_toolkit.measurement import diagnose as diag_mod

        write_leg_log = diag_mod._write_leg_log
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o500)
        try:

            def fake_run(*a, **kw):
                write_leg_log(str(ro / "diag.json"), "demo", "instrumented",
                              "gut output\n")
                return {"features": []}

            monkeypatch.setattr(diag_mod, "run_measurement_diagnose",
                                fake_run)
            project = _make_project(tmp_path / "proj")
            recipe = _recipe_for(project, tmp_path, capsys)
            out_dir = tmp_path / "out"
            out_dir.mkdir()
            rc, captured = _run_cli(capsys, [
                "measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project), "--recipe", str(recipe),
                "--features", "demo",
                "--out", str(out_dir / "report.json")])
            _assert_named_failure(rc, captured, "measure.diagnose",
                                  "instrumented log write failed")
        finally:
            ro.chmod(0o755)


class TestCompileManifestReadFailReason:
    """不可读 manifest 的 reason 必须标注 corrupt or unreadable 并携带
    具体原因（PermissionError），不得与损坏（corrupt）混同。断言用带
    空格的完整短语，防止测试名派生的 tmp 路径经 PermissionError 文案
    混入假命中。"""

    def test_existing_manifest_read_fail_reason_marked(
            self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        feature = (project / "addons" / "gqt_gherkin" / "features"
                   / "demo.feature")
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
            reason = doc["failures"][0]["reason"]
            assert "corrupt or unreadable" in reason, reason
            assert "PermissionError" in reason, reason
        finally:
            manifest.chmod(0o644)


class TestSnapshotShapePins:
    """同族「具名拒绝」文本互相遮蔽的三个形态点——每个都用固定代码下
    具名、变异后裸 traceback 的取值单独钉住。"""

    def test_top_level_array_rejected(self, tmp_path, capsys):
        arr = tmp_path / "arr.json"
        arr.write_text("[1, 2]\n", encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(arr), str(arr)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "not a JSON object" in doc["failures"][0]["reason"], doc

    def test_files_list_rejected(self, tmp_path, capsys):
        doc = _snapshot_files({})
        doc["files"] = ["not", "a", "dict"]
        f = tmp_path / "files-list.json"
        f.write_text(json.dumps(doc), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(f), str(f)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "files" in doc["failures"][0]["reason"], doc

    def test_entries_number_rejected(self, tmp_path, capsys):
        old = tmp_path / "old.json"
        old.write_text(json.dumps(_snapshot_files({})), encoding="utf-8")
        new = tmp_path / "new.json"
        new.write_text(json.dumps(
            _snapshot_files({"a.gd": {"entries": 5}})), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "registry-diff", str(old), str(new)])
        doc = _assert_named_failure(rc, captured, "measure.registry-diff")
        assert "not a list" in doc["failures"][0]["reason"], doc


class TestRiskPerformancePins:
    """risk 性能输入的三个判别力缺口：bool 非数、域级入口自校验、
    报告 performance 块承载文件值。"""

    def test_bool_numeric_field_rejected(self, tmp_path, capsys):
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-bool.json"
        perf.write_text(json.dumps({
            "complexity": {"baseline_median_s": True,
                            "head_median_s": 2.0}}), encoding="utf-8")
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(tmp_path / "r.json"),
            "--performance-file", str(perf), "--skip-measure"])
        doc = _assert_named_failure(rc, captured, "measure.risk")
        reason = doc["failures"][0]["reason"]
        assert "baseline_median_s" in reason, reason
        assert "number" in reason, reason

    def test_run_shadow_from_paths_self_validates(self, tmp_path):
        """域级入口的校验独立于 CLI 层预校验成立：直调域入口的非法输入
        同样具名拒绝。"""
        from godot_qa_toolkit.risk.shadow import PerformanceInputError, \
            run_shadow_from_paths

        project = _make_project(tmp_path / "proj")
        with pytest.raises(PerformanceInputError, match="retired"):
            run_shadow_from_paths(
                paths=[project / "src_game" / "calc.gd"],
                project_root=str(project),
                performance_input={"acceptance_cost": 1.0},
                skip_measure=True)

    def test_report_performance_carries_file_values(self, tmp_path, capsys):
        """risk 的 stdout 是摘要信封，完整报告写 `--report` 文件——
        性能块数值直接对报告文件断言。"""
        project = _make_project(tmp_path / "proj")
        perf = tmp_path / "perf-ok.json"
        perf.write_text(json.dumps({
            "complexity": {"baseline_median_s": 2.0, "head_median_s": 8.0},
            "gherkin_cost": {"median_s": 1.0}}), encoding="utf-8")
        report = tmp_path / "r.json"
        rc, captured = _run_cli(capsys, [
            "measure", "risk", "src_game/calc.gd",
            "--project-root", str(project),
            "--report", str(report),
            "--performance-file", str(perf), "--skip-measure"])
        assert rc == 0
        assert json.loads(captured.out)["ok"] is True
        doc = json.loads(report.read_text(encoding="utf-8"))
        comp = doc["performance"]["complexity"]
        assert comp["baseline_median_s"] == 2.0, comp
        assert comp["head_median_s"] == 8.0, comp
