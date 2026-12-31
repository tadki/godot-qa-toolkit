"""test_see1666_cli_envelope 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1666 — CLI 输出契约统一收口行为钉（写盘失败/非法输入 → 统一信封）。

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

        # P4b（r2.7）：_orch 缝已撤，替身改打 shadowio 同一探针体。
        from godot_qa_toolkit.measurement import shadowio as _shadowio
        monkeypatch.setattr(_shadowio, "_run_one_gut",
                            lambda *a, **k: (_R(), None))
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
    失败前回收刚建的目录（半建的未标记目录不得残留——`cleanup_suite_dir`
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
